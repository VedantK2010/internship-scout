"""The scout: search, classify, read lab pages, rank. Every claim in the output is a stored fact.

Steps
  1. Researchers: one people search per (area, region), on listed research interests, limited to people
     whose current title can supervise research.
  2. Postings:    one job search per (area, region) for "research intern" postings since posted_since whose
     description names an area keyword.
  3. Classify:    faculty / industry researcher / not a supervisor (dropped, reason kept).
  4. Fit:         with a Claude key, Claude scores each researcher's fit with your areas (0-10, one-line
                  reason), shown next to the rule score.
  5. Lab pages:   read the homepages of the top-ranked faculty, and their "join / positions / opportunities"
                  page when the homepage links to one, for whether they take undergraduate interns from
                  outside. Claude reads the pages when there is a key (its quote must be verbatim on the
                  page); the phrase rules are the fallback. A page that rules interns out wins over one
                  that sounds welcoming.
  6. Agent step:  for top researchers whose evidence is still thin, Claude picks a few more lookups.
  7. Rank:        transparent points, each with the reason shown.
Researchers already in your tracker sheet, those Claude scores below min_fit, and those whose homepage is
dead are moved to the dropped list with the reason; PhD-only postings and postings abroad that are not open
to students from India are set aside the same way.
"""
import re
from datetime import date, datetime

import json

from .agent import Agent
from .crustdata import Crustdata
from .evidence import Evidence, blocked_reason, html_to_text, page_links, passage_around
from .llm import Claude
from .sources import CLAUDE_URL, SourceClient, default_transport
from .store import Store
from .tracker import tracked


def _or(field: str, op: str, values: list[str]) -> dict:
    return {"op": "or", "conditions": [{"field": field, "type": op, "value": v} for v in values]}


def _region(field: str, region: str) -> dict:
    return {"field": field, "type": "=" if region == "India" else "!=", "value": "India"}


def researcher_filters(cfg: dict, area: dict, region: str) -> dict:
    r = cfg["researchers"]
    return {"op": "and", "conditions": [
        # "exact" areas match whole phrases: loose matching tolerates typos, so "EEG" would also match "ECG".
        _or("research_profiles.research_interests", "[.]" if area.get("exact") else "(.)", area["keywords"]),
        _or("experience.employment_details.current.title", "(.)", r["faculty_titles"] + r["industry_titles"]),
        _region("basic_profile.location.country", region),
    ]}


def posting_filters(cfg: dict, area: dict, region: str) -> dict:
    p = cfg["postings"]
    return {"op": "and", "conditions": [
        {"field": "job_details.title", "type": "(.)", "value": p["title_words"]},
        _or("content.description", "[.]", area["keywords"]),
        {"field": "metadata.date_added", "type": ">", "value": p["posted_since"]},
        _region("location.country", region),
    ]}


def role_of(titles: list[str], cfg: dict) -> tuple[str, str]:
    """('faculty' | 'industry' | 'none', the title that decided it)."""
    r = cfg["researchers"]
    low = [(t or "").lower() for t in titles]
    for t, orig in zip(low, titles):
        if any(w in t for w in r["faculty_titles"]):
            return "faculty", orig
    for t, orig in zip(low, titles):
        if any(w in t for w in r["not_supervisors"]):
            continue
        if "data scientist" in t:
            continue
        if any(w in t for w in r["industry_titles"]):
            return "industry", orig
    return "none", titles[0] if titles else ""


def keyword_hits(texts: list[str], keywords: list[str]) -> list[str]:
    blob = " | ".join(texts).lower()
    return [k for k in keywords if k.lower() in blob]


def page_names(text: str, name: str | None) -> bool:
    """Does the page name this researcher? Needs the surname (or, when the surname is an initial as in
    "Kala S", the longest part of the name). Bracketed notes are ignored, so a page that only shares a
    common word with the name, such as a university page, does not count."""
    parts = [w for w in re.split(r"[\s.,]+", re.sub(r"\(.*?\)", " ", name or "")) if w]
    if not parts:
        return False
    key = parts[-1] if len(parts[-1]) >= 3 else max(parts, key=len)
    return len(key) >= 3 and re.search(rf"\b{re.escape(key)}\b", text, re.I) is not None


def looks_like_menu(passage: str) -> bool:
    """Navigation menus are runs of Capitalised Words with no sentence punctuation."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", passage)
    if len(words) < 6:
        return False
    caps = sum(w[0].isupper() for w in words) / len(words)
    return caps > 0.55 and not re.search(r"[.,;:!?]", passage)


# Words in a link that point to "how to join this lab", most telling first. Whole words only: "intern" must
# not match "international" or "internal", nor "position" match "composition".
JOIN_WORDS = ["join", "joining", "openings", "opening", "open positions", "positions", "position", "vacancies",
              "vacancy", "opportunities", "prospective", "internships", "internship", "interns", "recruiting", "hiring"]


def join_link(links: list[dict]) -> str:
    """The homepage link most likely to say whether the lab takes interns ("Join us", "Open positions", ...)."""
    from urllib.parse import urlparse
    best, best_rank = "", len(JOIN_WORDS)
    for link in links:
        words = re.sub(r"[^a-z]+", " ", f"{link['text']} {urlparse(link['url']).path}".lower())
        rank = next((i for i, w in enumerate(JOIN_WORDS) if re.search(rf"\b{w}\b", words)), None)
        if rank is not None and rank < best_rank:
            best, best_rank = link["url"], rank
    return best


def find_openings(text: str, phrases: list[str]) -> str:
    """The first passage around an openings phrase that reads like a sentence, not a menu."""
    low = text.lower()
    for ph in phrases:
        start = 0
        while (i := low.find(ph, start)) >= 0:
            passage = passage_around(text[max(0, i - 400): i + 400], ph)
            if passage and not looks_like_menu(passage):
                return passage
            start = i + len(ph)
    return ""


class Scout:
    def __init__(self, store: Store, cfg: dict, run_id: str, transport=default_transport, sleep=None, log=print,
                 use_llm: bool = False, tracker: list[str] | None = None):
        import time
        self.store, self.cfg, self.run_id, self.log = store, cfg, run_id, log
        self.client = SourceClient(store, run_id, cfg, transport, sleep or time.sleep)
        self.cd = Crustdata(self.client, cfg)
        self.ev = Evidence(store, run_id)
        self.claude = Claude(self.client, cfg) if use_llm else None
        self.today = date.fromisoformat(cfg.get("as_of", date.today().isoformat()))
        self.unanswered: list[str] = []
        self.homes: dict[str, dict] = {}       # subject -> the lab page that was read (for the agent step)
        self.tracker = tracker or []           # cells of your tracker sheet (see tracker.py)
        self.counts = {"openings_claude": 0, "openings_rejected": 0, "openings_rules": 0, "fit": 0,
                       "agent_people": 0, "agent_found": 0, "agent_hints": 0}

    # ------------------------------------------------------------------ researchers
    def find_researchers(self, areas: dict, regions: list[str]) -> dict:
        people: dict[str, dict] = {}
        for akey, area in areas.items():
            for region in regions:
                res = self.cd.people(researcher_filters(self.cfg, area, region), self.cfg["researchers"]["per_query"])
                self.log(f"  researchers  {area['label']:<52} {region:<7} {res.status}"
                         + (f" ({len(res.data.get('profiles') or [])})" if res.ok else f" {res.error}"))
                if not res.ok:
                    if res.status != "NOT_FOUND":
                        self.unanswered.append(f"researchers, {area['label']}, {region}: {res.status} {res.error}")
                    continue
                for i, prof in enumerate(res.data.get("profiles") or []):
                    pid = str(prof.get("crustdata_person_id") or prof.get("basic_profile", {}).get("name"))
                    p = people.setdefault(pid, {"id": pid, "areas": {}, "hits": [], "res": res, "i": i, "prof": prof})
                    p["areas"][akey] = area["label"]
                    rp = (prof.get("research_profiles") or [{}])[0]
                    p["hits"] = sorted(set(p["hits"]) | set(keyword_hits(rp.get("research_interests") or [],
                                                                          area["keywords"])))
        return people

    def describe(self, p: dict) -> dict:
        prof, res, i, cfg = p["prof"], p["res"], p["i"], self.cfg
        subject, base = f"person:{p['id']}", f"profiles[{i}]"
        rp = (prof.get("research_profiles") or [{}])[0]
        current = (prof.get("experience") or {}).get("employment_details", {}).get("current") or []
        titles = [c.get("title") or "" for c in current]
        role, deciding = role_of(titles, cfg)
        j = titles.index(deciding) if deciding in titles else 0
        name = (prof.get("basic_profile") or {}).get("name")
        profile_url = rp.get("profile_url") or ((prof.get("social_handles") or {}).get(
            "professional_network_identifier") or {}).get("profile_url")
        out = {"id": p["id"], "subject": subject, "name": name, "role": role, "title": deciding,
               "employer": (current[j].get("name") if current else None),
               "affiliation": rp.get("affiliated_organisation") or rp.get("designation"),
               "country": (prof.get("basic_profile") or {}).get("location", {}).get("country"),
               "areas": list(p["areas"].values()), "keywords": p["hits"],
               "interests": rp.get("research_interests") or [],
               "citations_recent": (rp.get("citations_count") or {}).get("recent"),
               "homepage": rp.get("website"), "profile_url": profile_url, "recent_papers": [],
               "openings": None, "reasons": [], "score": 0}
        if role == "none":
            out["dropped"] = f"current title '{deciding or 'unknown'}' does not show they supervise research"
            return out
        url = profile_url or res.url
        self.ev.field(subject, "Name", res, f"{base}.basic_profile.name", url)
        if current:
            self.ev.field(subject, "Current title", res, f"{base}.experience.employment_details.current[{j}].title", url)
            self.ev.field(subject, "Current employer", res, f"{base}.experience.employment_details.current[{j}].name", url)
        self.ev.field(subject, "Listed research interests", res, f"{base}.research_profiles[0].research_interests", url)
        self.ev.field(subject, "Affiliation on the research profile", res, f"{base}.research_profiles[0].designation", url)
        self.ev.field(subject, "Citations (recent)", res, f"{base}.research_profiles[0].citations_count.recent", url)
        recent_year = cfg["researchers"]["recent_year"]
        for k, a in enumerate(rp.get("articles") or []):
            try:
                year = int(str(a.get("publication_year") or "0")[:4])
            except ValueError:
                continue
            if year >= recent_year and a.get("title"):
                self.ev.field(subject, f"Recent paper ({year})", res, f"{base}.research_profiles[0].articles[{k}].title", url)
                out["recent_papers"].append({"title": a["title"], "year": year})
        out["recent_papers"].sort(key=lambda a: -a["year"])
        return out

    def rules_openings(self, name: str, text: str) -> tuple[str, str]:
        """The phrase rules: (status, passage). A phrase that rules interns out wins."""
        if not page_names(text, name):
            # e.g. a university or department page: an "openings" phrase there is not about this lab
            return "not a personal or lab page", ""
        cfg = self.cfg["researchers"]
        no = find_openings(text, cfg.get("ruled_out_phrases", []))
        if no:
            return "ruled out", no
        passage = find_openings(text, cfg["openings_phrases"])
        return ("mentioned", passage) if passage else ("not mentioned", "")

    def read_page(self, r: dict, url: str) -> tuple[dict, dict | None]:
        """Read one page for whether this researcher takes interns: (openings dict, page) where page is
        {url, res, text, links}, or None if it could not be read."""
        res = self.cd.fetch(url)
        if not res.ok:
            return {"status": "could not read", "why": res.error or res.status, "url": url}, None
        entry = (res.data or [{}])[0] or {}
        blocked = blocked_reason(entry)
        if blocked:
            return {"status": "could not read", "why": blocked, "url": url}, None
        text = html_to_text(entry.get("content") or "")
        page = {"url": url, "res": res, "text": text, "links": page_links({**entry, "url": entry.get("url") or url})}
        rule_status, rule_passage = self.rules_openings(r["name"], text)
        o = {"url": url, "rules_status": rule_status}
        ans = self.claude.openings(r["name"], r["affiliation"] or r["employer"] or "", url,
                                   entry.get("title") or "", text) if self.claude else None
        if ans and ans["verdict"] in ("yes", "ruled_out", "no", "not_about"):
            self.counts["openings_claude"] += 1
            status = {"yes": "mentioned", "ruled_out": "ruled out", "no": "not mentioned",
                      "not_about": "not a personal or lab page"}[ans["verdict"]]
            passage = ans["quote"]
            o.update(method="Claude (quote verified)" if passage else "Claude", reason=ans["reason"],
                     truncated=ans["truncated"], conditions=ans["conditions"], outside=ans["outside"])
        else:
            self.counts["openings_rules"] += 1
            status, passage = rule_status, rule_passage
            if ans and ans["verdict"] == "rejected":
                self.counts["openings_rejected"] += 1
                o.update(method="rules (Claude's quote was not on the page, so its answer was discarded)",
                         rejected_quote=ans["quote"][:300])
            else:
                o.update(method="rules" + (f" ({ans['reason']})" if ans else ""))
        if status in ("mentioned", "ruled out") and passage:
            by = " (read by Claude)" if o["method"].startswith("Claude") else ""
            claim = ("Lab page says it takes interns" if status == "mentioned" else "Lab page rules interns out") + by
            self.ev.passage(r["subject"], claim, res, text, passage, url)
            o["passage"] = passage
        o["status"] = status
        return o, page

    def read_lab_pages(self, ranked: list[dict]) -> None:
        cfg = self.cfg["researchers"]
        candidates = [r for r in ranked if r["role"] == "faculty" and r.get("homepage")][: cfg["lab_pages"]]
        for r in candidates:
            url = r["homepage"] if r["homepage"].startswith("http") else "https://" + r["homepage"]
            o, home = self.read_page(r, url)
            r["openings"] = o
            if not home:
                continue
            self.homes[r["subject"]] = home
            # The homepage's own "join / positions" page often says more, and sometimes the opposite.
            sub = join_link(home["links"]) if cfg.get("read_join_page", True) and o["status"] != "not a personal or lab page" else ""
            if not sub:
                continue
            o2, page2 = self.read_page(r, sub)
            r["join_page"] = o2
            if page2:
                home["links"] = home["links"] + [l for l in page2["links"] if l not in home["links"]]
            rank = {"ruled out": 3, "mentioned": 2}
            if rank.get(o2["status"], 0) > rank.get(o["status"], 0):
                r["openings"] = {**o2, "homepage_status": o["status"]}

    # ------------------------------------------------------------------ Claude: fit, agent step
    def judge_fit(self, kept: list[dict], areas: dict) -> None:
        for r in kept:
            f = self.claude.fit(r, areas)
            r["fit"] = f["fit"]
            if f["fit"] is None:
                r["fit_note"] = f["why_not"]
                continue
            self.counts["fit"] += 1
            r.update(fit_area=f["area"], fit_reason=f["reason"], key_paper=f["key_paper"])
            res = f["res"]
            self.store.add_fact(run_id=self.run_id, subject=r["subject"], claim="Claude's fit judgement (0-10)",
                                value_json=json.dumps(f"{f['fit']}/10: {f['reason']}"), source_url=CLAUDE_URL,
                                locator=f"claude:{self.cfg['llm']['model']}", retrieved_at=res.retrieved_at,
                                call_id=res.call_id)

    def agent_step(self, kept: list[dict]) -> None:
        a = self.cfg.get("agent", {})
        thin = [r for r in kept[: int(a.get("look_at_top", 15))]
                if r["role"] == "faculty" and (r.get("openings") or {}).get("status") not in ("mentioned", "ruled out")]
        agent = Agent(self)
        for r in thin[: int(a.get("max_people", 6))]:
            self.counts["agent_people"] += 1
            r["agent"] = agent.run(r, self.homes.get(r["subject"]))
            if (r.get("openings") or {}).get("method", "").startswith("agent"):
                self.counts["agent_found"] += 1
            self.counts["agent_hints"] += bool(r.get("openings_hint"))

    # ------------------------------------------------------------------ postings
    def find_postings(self, areas: dict, regions: list[str]) -> list[dict]:
        jobs: dict[str, dict] = {}
        pcfg = self.cfg["postings"]
        for akey, area in areas.items():
            for region in regions:
                res = self.cd.jobs(posting_filters(self.cfg, area, region), pcfg["per_query"])
                self.log(f"  postings     {area['label']:<52} {region:<7} {res.status}"
                         + (f" ({len(res.data.get('job_listings') or [])})" if res.ok else f" {res.error}"))
                if not res.ok:
                    if res.status != "NOT_FOUND":
                        self.unanswered.append(f"postings, {area['label']}, {region}: {res.status} {res.error}")
                    continue
                for i, job in enumerate(res.data.get("job_listings") or []):
                    d = job.get("job_details") or {}
                    company = (job.get("company") or {}).get("basic_info", {}).get("name")
                    # The same posting often appears on several job boards with different IDs.
                    jid = re.sub(r"\W+", " ", f"{d.get('title')} {company}".lower()).strip()
                    if jid in jobs:
                        if area["label"] not in jobs[jid]["areas"]:
                            jobs[jid]["areas"].append(area["label"])
                        continue
                    desc = html_to_text((job.get("content") or {}).get("description") or "")
                    hits = keyword_hits([desc, d.get("title") or ""], area["keywords"])
                    subject, base, url = f"job:{jid}", f"job_listings[{i}]", d.get("url") or res.url
                    self.ev.field(subject, "Title", res, f"{base}.job_details.title", url)
                    self.ev.field(subject, "Company", res, f"{base}.company.basic_info.name", url)
                    self.ev.field(subject, "Location", res, f"{base}.location.raw", url)
                    self.ev.field(subject, "Posted", res, f"{base}.metadata.date_added", url)
                    quotes = []
                    for k in hits[:2]:
                        q = passage_around(desc, k, 100)
                        if q and self.ev.passage(subject, f"Description mentions '{k}'", res, desc, q, url):
                            quotes.append(q)
                    low = desc.lower()
                    phd = next((ph for ph in pcfg["phd_only_phrases"] if ph in low), None)
                    remote = (d.get("workplace_type") or "").lower() == "remote"
                    intl = next((ph for ph in pcfg.get("open_to_international_phrases", []) if ph in low), None)
                    if not phd and re.search(r"\bph\.?d\b", (d.get("title") or "").lower()):
                        phd = "PhD in the title"
                    jobs[jid] = {"id": jid, "subject": subject, "title": d.get("title"),
                                 "company": (job.get("company") or {}).get("basic_info", {}).get("name"),
                                 "location": (job.get("location") or {}).get("raw"),
                                 "posted": ((job.get("metadata") or {}).get("date_added") or "")[:10],
                                 "url": d.get("url"), "areas": [area["label"]], "keywords": hits, "quotes": quotes,
                                 "phd_only": phd, "region": region, "remote": remote, "open_to_international": intl}
        return list(jobs.values())

    def eligible(self, j: dict) -> str:
        """'' if a student from India can apply, else why not."""
        p = self.cfg["postings"]
        if p.get("drop_phd_only", True) and j["phd_only"]:
            return f"PhD only (\"{j['phd_only']}\")"
        if p.get("abroad_only_if_open", True) and j.get("region") == "abroad" and not (j.get("remote") or j.get("open_to_international")):
            return "abroad, and does not say it is remote or open to international students"
        return ""

    # ------------------------------------------------------------------ ranking
    @staticmethod
    def score_researcher(r: dict) -> None:
        pts, why = 0, []
        a = min(40, 20 * len(r["areas"]))
        pts += a; why.append(f"+{a} matches {len(r['areas'])} of your areas ({', '.join(r['areas'])})")
        k = min(15, 5 * len(r["keywords"]))
        if k:
            pts += k; why.append(f"+{k} interests include {', '.join(r['keywords'])}")
        c = r.get("citations_recent") or 0
        cp = 15 if c >= 1000 else 10 if c >= 200 else 5 if c >= 20 else 0
        if cp:
            pts += cp; why.append(f"+{cp} {c} recent citations")
        n = len(r["recent_papers"])
        rp = 15 if n >= 3 else 10 if n >= 1 else 0
        if rp:
            pts += rp; why.append(f"+{rp} {n} paper(s) since {r['recent_papers'][-1]['year']}")
        else:
            why.append("+0 no recent paper on the profile")
        role = {"faculty": 10, "industry": 5}[r["role"]]
        pts += role; why.append(f"+{role} {r['role']} ({r['title']})")
        status = (r.get("openings") or {}).get("status")
        if status == "mentioned":
            pts += 15; why.append("+15 lab page says it takes interns")
        elif status == "ruled out":
            pts -= 15; why.append("-15 lab page rules interns out")
        r["score"], r["reasons"] = max(0, min(100, pts)), why

    def score_posting(self, j: dict) -> None:
        pts, why = 0, []
        k = min(45, 15 * len(j["keywords"]))
        pts += k; why.append(f"+{k} description names {', '.join(j['keywords']) or 'an area keyword'}")
        a = min(20, 10 * len(j["areas"]))
        pts += a; why.append(f"+{a} fits {len(j['areas'])} area(s)")
        try:
            age = (self.today - datetime.fromisoformat(j["posted"]).date()).days
        except ValueError:
            age = None
        fresh = 25 if age is not None and age <= 30 else 15 if age is not None and age <= 60 else 5
        pts += fresh; why.append(f"+{fresh} posted {j['posted'] or '?'}" + (f" ({age} days ago)" if age is not None else ""))
        if j["phd_only"]:
            pts -= 20; why.append(f"-20 may require a PhD (\"{j['phd_only']}\")")
        j["score"], j["reasons"] = max(0, min(100, pts)), why

    # ------------------------------------------------------------------ run
    DEAD = ("HTTP 404", "HTTP 410", "NOT_FOUND", "sign in")

    def run(self, areas: dict, regions: list[str]) -> dict:
        rcfg = self.cfg["researchers"]
        self.log("Searching researchers...")
        people = self.find_researchers(areas, regions)
        described = [self.describe(p) for p in people.values()]
        kept = [r for r in described if r["role"] != "none"]
        dropped = [r for r in described if r["role"] == "none"]
        if self.tracker:
            for r in kept:
                cell = tracked(r["name"], self.tracker)
                if cell:
                    r["dropped"] = f"already in your tracker (\"{cell[:80]}\")"
                    r["drop_kind"] = "tracker"
            dropped += [r for r in kept if r.get("dropped")]
            kept = [r for r in kept if not r.get("dropped")]
        for r in kept:
            self.score_researcher(r)
        if self.claude:
            self.log(f"Claude is judging fit for {len(kept)} researchers...")
            self.judge_fit(kept, areas)
            low = int(rcfg.get("min_fit", 4))
            for r in kept:
                if r.get("fit") is not None and r["fit"] < low:
                    r["dropped"] = f"Claude fit {r['fit']}/10 is below {low}: {r.get('fit_reason') or ''}"
                    r["drop_kind"] = "low fit"
            dropped += [r for r in kept if r.get("dropped")]
            kept = [r for r in kept if not r.get("dropped")]
        self.rank(kept)
        self.log(f"Reading up to {rcfg['lab_pages']} lab pages...")
        self.read_lab_pages(kept)
        if self.claude and self.cfg.get("agent", {}).get("max_people", 0):
            self.log("Agent step for researchers with thin evidence...")
            self.agent_step(kept)
        if rcfg.get("drop_dead_homepages", True):
            for r in kept:
                o = r.get("openings") or {}
                why = str(o.get("why") or "")
                if o.get("status") == "could not read" and any(d.lower() in why.lower() for d in self.DEAD) \
                        and not r.get("openings_hint"):
                    r["dropped"] = f"homepage is dead ({why}) and no other page was found"
                    r["drop_kind"] = "dead homepage"
            dropped += [r for r in kept if r.get("dropped")]
            kept = [r for r in kept if not r.get("dropped")]
        for r in kept:
            self.score_researcher(r)
        self.rank(kept)
        self.log("Searching postings...")
        found = self.find_postings(areas, regions)
        postings, set_aside = [], []
        for j in found:
            self.score_posting(j)
            why = self.eligible(j)
            if why:
                j["set_aside"] = why
                set_aside.append(j)
            else:
                postings.append(j)
        for lst in (postings, set_aside):
            lst.sort(key=lambda j: j["posted"] or "", reverse=True)    # newest first ...
            lst.sort(key=lambda j: -j["score"])                         # ... within each score
        return {"run_id": self.run_id, "as_of": self.today.isoformat(), "areas": [a["label"] for a in areas.values()],
                "regions": regions, "researchers": kept, "dropped": dropped, "postings": postings,
                "postings_set_aside": set_aside,
                "unanswered": self.unanswered, "credits": round(self.store.credits_spent(self.run_id), 2),
                "claude": {**self.store.claude_totals(self.run_id), **self.counts,
                           "model": self.cfg["llm"]["model"] if self.claude else None},
                "tracker": bool(self.tracker), "demo": bool(self.cfg.get("demo"))}

    @staticmethod
    def rank(kept: list[dict]) -> None:
        """By Claude's fit when it judged fit (a researcher it could not judge counts as a middling 5), then by
        the rule score; without Claude, by the rule score alone. Labs whose page rules interns out go last."""
        out = lambda r: (r.get("openings") or {}).get("status") == "ruled out"
        if any(r.get("fit") is not None for r in kept):
            kept.sort(key=lambda r: (out(r), -(r["fit"] if r.get("fit") is not None else 5), -r["score"],
                                     -(r.get("citations_recent") or 0)))
        else:
            kept.sort(key=lambda r: (out(r), -r["score"], -(r.get("citations_recent") or 0)))
