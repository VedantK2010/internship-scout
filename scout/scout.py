"""The scout: search, classify, read lab pages, rank. Every claim in the output is a stored fact.

Steps
  1. Researchers: one people search per (area, region), on listed research interests, limited to people
     whose current title can supervise research.
  2. Postings:    one job search per (area, region) for "research intern" postings since posted_since whose
     description names an area keyword.
  3. Classify:    faculty / industry researcher / not a supervisor (dropped, reason kept).
  4. Lab pages:   read the homepages of the top-ranked faculty and quote any "openings" passage.
  5. Rank:        transparent points, each with the reason shown.
"""
import re
from datetime import date, datetime

from .crustdata import Crustdata
from .evidence import Evidence, blocked_reason, html_to_text, passage_around
from .sources import FOUND, SourceClient, urllib_transport
from .store import Store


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
    def __init__(self, store: Store, cfg: dict, run_id: str, transport=urllib_transport, sleep=None, log=print):
        import time
        self.store, self.cfg, self.run_id, self.log = store, cfg, run_id, log
        self.client = SourceClient(store, run_id, cfg, transport, sleep or time.sleep)
        self.cd = Crustdata(self.client, cfg)
        self.ev = Evidence(store, run_id)
        self.today = date.fromisoformat(cfg.get("as_of", date.today().isoformat()))
        self.unanswered: list[str] = []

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

    def read_lab_pages(self, ranked: list[dict]) -> None:
        cfg = self.cfg["researchers"]
        candidates = [r for r in ranked if r["role"] == "faculty" and r.get("homepage")][: cfg["lab_pages"]]
        for r in candidates:
            url = r["homepage"] if r["homepage"].startswith("http") else "https://" + r["homepage"]
            res = self.cd.fetch(url)
            if not res.ok:
                r["openings"] = {"status": "could not read", "why": res.error or res.status, "url": url}
                continue
            entry = (res.data or [{}])[0] or {}
            blocked = blocked_reason(entry)
            if blocked:
                r["openings"] = {"status": "could not read", "why": blocked, "url": url}
                continue
            text = html_to_text(entry.get("content") or "")
            if not page_names(text, r["name"]):
                # e.g. a university or department page: an "openings" phrase there is not about this lab
                r["openings"] = {"status": "not a personal or lab page", "url": url}
                continue
            passage = find_openings(text, cfg["openings_phrases"])
            if passage:
                self.ev.passage(r["subject"], "Lab page mentions openings", res, text, passage, url)
                r["openings"] = {"status": "mentioned", "passage": passage, "url": url}
            else:
                r["openings"] = {"status": "not mentioned", "url": url}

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
                    phd = next((ph for ph in pcfg["phd_only_phrases"] if ph in desc.lower()), None)
                    if not phd and re.search(r"\bph\.?d\b", (d.get("title") or "").lower()):
                        phd = "PhD in the title"
                    jobs[jid] = {"id": jid, "subject": subject, "title": d.get("title"),
                                 "company": (job.get("company") or {}).get("basic_info", {}).get("name"),
                                 "location": (job.get("location") or {}).get("raw"),
                                 "posted": ((job.get("metadata") or {}).get("date_added") or "")[:10],
                                 "url": d.get("url"), "areas": [area["label"]], "keywords": hits, "quotes": quotes,
                                 "phd_only": phd}
        return list(jobs.values())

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
        if (r.get("openings") or {}).get("status") == "mentioned":
            pts += 15; why.append("+15 lab page mentions openings")
        r["score"], r["reasons"] = min(100, pts), why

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
    def run(self, areas: dict, regions: list[str]) -> dict:
        self.log("Searching researchers...")
        people = self.find_researchers(areas, regions)
        described = [self.describe(p) for p in people.values()]
        kept = [r for r in described if r["role"] != "none"]
        dropped = [r for r in described if r["role"] == "none"]
        for r in kept:
            self.score_researcher(r)
        kept.sort(key=lambda r: -r["score"])
        self.log(f"Reading up to {self.cfg['researchers']['lab_pages']} lab pages...")
        self.read_lab_pages(kept)
        for r in kept:
            self.score_researcher(r)
        kept.sort(key=lambda r: (-r["score"], -(r.get("citations_recent") or 0)))
        self.log("Searching postings...")
        postings = self.find_postings(areas, regions)
        for j in postings:
            self.score_posting(j)
        postings.sort(key=lambda j: j["posted"] or "", reverse=True)    # newest first ...
        postings.sort(key=lambda j: -j["score"])                         # ... within each score
        return {"run_id": self.run_id, "as_of": self.today.isoformat(), "areas": [a["label"] for a in areas.values()],
                "regions": regions, "researchers": kept, "dropped": dropped, "postings": postings,
                "unanswered": self.unanswered, "credits": round(self.store.credits_spent(self.run_id), 2),
                "demo": bool(self.cfg.get("demo"))}
