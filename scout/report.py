"""Write a run's results: a Markdown report with sources, CSV files for a tracker, and a terminal summary."""
import csv
import json
from pathlib import Path

from .config import ROOT
from .store import Store


def _md(s) -> str:
    return str(s if s is not None else "").replace("|", "/").replace("\n", " ")


def _sources(store: Store, run_id: str, subject: str) -> list[str]:
    out = []
    for f in store.facts(run_id, subject):
        value = json.loads(f["value_json"])
        shown = value if isinstance(value, (str, int, float)) else ", ".join(map(str, value))[:160]
        if f["locator"].startswith("claude:"):      # a judgement, not a fact: say whose and which call
            out.append(f"  - {f['claim']}: {_md(shown)[:200]} — judgement by {f['locator'][7:]}, "
                       f"ledger call #{f['call_id']} · {f['retrieved_at'][:10]}")
            continue
        out.append(f"  - {f['claim']}: {_md(shown)[:200]} — [{_md(f['source_url'])[:60]}]({f['source_url']}) · "
                   f"`{f['locator']}` · retrieved {f['retrieved_at'][:10]}")
    return out


LAB = {"mentioned": "**takes interns**", "ruled out": "rules interns out", "not mentioned": "no mention of interns",
       "could not read": "unreadable", "not a personal or lab page": "not a lab page"}


def _cost(result: dict) -> str:
    c = result.get("claude") or {}
    crust = (f"{result['credits']} Crustdata credits when recorded; nothing spent (demo mode, replayed answers)"
             if result.get("demo") else f"{result['credits']} Crustdata credits")
    if not c.get("model"):
        return crust + " · Claude off (rules only)"
    return crust + f" · Claude {c['model']}: {c['calls']} calls, ${c['usd']:.4f}" + (" when recorded" if result.get("demo") else "")


def _steps(store: Store, run_id: str, subject: str) -> list[str]:
    return [f"  {st['step']}. `{st['tool']}` {_md(st['input_json'])[:120]} — why: {_md(st['why'] or '-')[:160]} — "
            f"**{_md(st['outcome'])}**" for st in store.steps(run_id, subject)]


def write_reports(store: Store, result: dict, cfg: dict, out_dir: Path | None = None, details: int = 20) -> dict:
    out_dir = out_dir or ROOT / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    rid = result["run_id"]
    R, P = result["researchers"], result["postings"]
    L = [f"# Internship Scout: {cfg['profile']['season']}",
         "",
         f"Run `{rid}` on {result['as_of']} · areas: {', '.join(result['areas'])} · regions: "
         f"{', '.join(result['regions'])} · cost: " + _cost(result),
         "",
         f"**{len(R)} researchers** to look at ({len(result['dropped'])} more matched your areas but were dropped; "
         f"reasons at the end) and **{len(P)} research-intern postings** you can apply to since "
         f"{cfg['postings']['posted_since']} ({len(result.get('postings_set_aside') or [])} more set aside: PhD-only, "
         "or abroad without saying they take students from India). Every claim below links to the record it came "
         "from. \"Takes interns\" means a lab page says it takes undergraduate or visiting interns, quoted word for word.",
         "",
         "## Researchers",
         "",
         "Ranked by Claude's fit with your areas (0-10) when Claude is on, then by the rule score (keyword and "
         "activity points). Both are shown so they can be compared.",
         "",
         "| # | Claude fit | Rule score | Name | Role | Institution | Country | Areas | Recent paper | Recent citations | Lab page | Links |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in enumerate(R, 1):
        paper = f"{r['recent_papers'][0]['title'][:70]} ({r['recent_papers'][0]['year']})" if r["recent_papers"] else "—"
        o = r.get("openings") or {}
        lab = LAB.get(o.get("status"), "not read")
        links = " ".join(f"[{t}]({u})" for t, u in (("profile", r["profile_url"]), ("homepage", r["homepage"])) if u)
        fit = f"{r['fit']}/10" if r.get("fit") is not None else "—"
        L.append(f"| {n} | {fit} | {r['score']} | {_md(r['name'])} | {r['role']}: {_md(r['title'])} | {_md(r['affiliation'] or r['employer'])} "
                 f"| {_md(r['country'])} | {_md(', '.join(r['areas']))} | {_md(paper)} | {r.get('citations_recent') or '—'} "
                 f"| {lab} | {links} |")
    L += ["", f"## Top {min(details, len(R))} researchers in detail", ""]
    for n, r in enumerate(R[:details], 1):
        fit = f"Claude fit {r['fit']}/10, " if r.get("fit") is not None else ""
        L += [f"### {n}. {r['name']} ({fit}rule score {r['score']})", "",
              f"{r['role'].capitalize()}: {r['title']}, {r['affiliation'] or r['employer']} ({r['country']})", ""]
        if r.get("fit") is not None:
            L += [f"Claude's fit judgement: **{r['fit']}/10** ({r.get('fit_area') or 'no area'}): {r.get('fit_reason')}"
                  + (f" Most relevant paper: *{r['key_paper']}*." if r.get("key_paper") else ""), ""]
        elif r.get("fit_note"):
            L += [f"Claude's fit judgement: not available ({r['fit_note']}).", ""]
        L += ["Rule score:", *[f"- {w}" for w in r["reasons"]], ""]
        if r["recent_papers"]:
            L += ["Recent papers:", *[f"- {a['title']} ({a['year']})" for a in r["recent_papers"][:3]], ""]
        o = r.get("openings") or {}
        how = f" Decided by: {o['method']}." if o.get("method") else ""
        extra = "".join([f" Students from other universities: {o['outside'].replace('_', ' ')}." if o.get("outside") else "",
                         f" Conditions: {o['conditions']}" if o.get("conditions") else ""])
        if o.get("status") in ("mentioned", "ruled out") and o.get("passage"):
            head = "Takes interns" if o["status"] == "mentioned" else "**Rules interns out**"
            L += [f"{head} ([{o['url']}]({o['url']})): \"{o['passage']}\"{how}{extra}", ""]
        elif o.get("status") == "could not read":
            L += [f"Lab page could not be read: {o.get('why')}.", ""]
        elif o.get("status"):
            L += [f"Lab page ([{o['url']}]({o['url']})): {o['status']}.{how}"
                  + (f" Claude: {o['reason']}" if o.get("reason") else "") + extra
                  + (f" (Claude's rejected quote: \"{o['rejected_quote'][:160]}\")" if o.get("rejected_quote") else ""), ""]
        jp = r.get("join_page")
        if jp and jp.get("url") != o.get("url"):
            L += [f"Also read ([{jp['url']}]({jp['url']})): {LAB.get(jp.get('status'), jp.get('status'))}"
                  + (f" ({jp['why']})" if jp.get("why") else "") + ".", ""]
        if r.get("openings_hint"):
            h = r["openings_hint"]
            L += [f"Hint from a web search, **not confirmed** on the lab's own page: \"{h['quote']}\" "
                  f"([{_md(h['title'])[:60] or 'search result'}]({h['url']}))", ""]
        if r.get("agent"):
            a = r["agent"]
            L += [f"Agent step ({a['steps']} lookups): {a['outcome']}." + (f" {a['summary']}" if a.get("summary") else ""),
                  *_steps(store, rid, r["subject"]), ""]
        L += ["Sources:", *_sources(store, rid, r["subject"]), ""]

    L += ["## Research-intern postings", "",
          "| # | Score | Title | Company | Location | Posted | Areas | Note | Link |",
          "|---|---|---|---|---|---|---|---|---|"]
    for n, j in enumerate(P, 1):
        note = "may require a PhD" if j["phd_only"] else ""
        L.append(f"| {n} | {j['score']} | {_md(j['title'])} | {_md(j['company'])} | {_md(j['location'])} | {j['posted']} "
                 f"| {_md(', '.join(j['areas']))} | {note} | [posting]({j['url']}) |")
    L += ["", "### Postings in detail", ""]
    for n, j in enumerate(P[:details], 1):
        L += [f"**{n}. {j['title']}**, {j['company']} ({j['location']}), posted {j['posted']}", "",
              *[f"- {w}" for w in j["reasons"]], *[f"- \"…{q}…\"" for q in j["quotes"]],
              "", "Sources:", *_sources(store, rid, j["subject"]), ""]

    if result["unanswered"]:
        L += ["## Not checked", "", "These searches got no answer (timeout, error or budget), so their results are "
              "missing, not empty:", *[f"- {u}" for u in result["unanswered"]], ""]
    aside = result.get("postings_set_aside") or []
    if aside:
        L += ["## Postings set aside", "", "Not for you as listed: check one only if you know otherwise.", "",
              *[f"- {_md(j['title'])}, {_md(j['company'])} ({_md(j['location'])}, {j['posted']}): {j['set_aside']} "
                f"[posting]({j['url']})" for j in aside], ""]
    if result["dropped"]:
        groups = [("tracker", "Already in your tracker"), ("low fit", "Low fit (Claude)"),
                  ("dead homepage", "Dead homepage"), (None, "Not research supervisors")]
        L += ["## Dropped researchers", ""]
        for kind, title in groups:
            rows = [d for d in result["dropped"] if d.get("drop_kind") == kind]
            if rows:
                L += [f"**{title}** ({len(rows)})", "", *[f"- {_md(d['name'])}: {_md(d['dropped'])}" for d in rows[:60]], ""]
    L += ["## Notes", "",
          "- Data comes from public research and professional profiles and public job postings, via Crustdata. "
          "No email addresses or phone numbers are collected: reach researchers through their homepage.",
          "- Rule scores are simple points, shown per entry. Claude's fit is a judgement from listed interests and "
          "recent paper titles, not a fact: check the papers yourself. Any openings quote, from the rules, Claude "
          "or the agent step, was checked to appear word for word on the page it links to.",
          "- Read the papers before writing to anyone: mention one specific paper and what you would like to work on."]

    md = out_dir / f"{rid}.md"
    md.write_text("\n".join(L) + "\n", encoding="utf-8")
    rcsv, pcsv = out_dir / f"{rid}_researchers.csv", out_dir / f"{rid}_postings.csv"
    with open(rcsv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["rank", "claude_fit", "claude_fit_reason", "rule_score", "name", "role", "title", "institution",
                    "country", "areas", "recent_paper", "recent_citations", "lab_page", "lab_page_decided_by",
                    "homepage", "profile"])
        for n, r in enumerate(R, 1):
            o = r.get("openings") or {}
            w.writerow([n, "" if r.get("fit") is None else r["fit"], r.get("fit_reason") or "", r["score"], r["name"],
                        r["role"], r["title"], r["affiliation"] or r["employer"], r["country"],
                        "; ".join(r["areas"]), r["recent_papers"][0]["title"] if r["recent_papers"] else "",
                        r.get("citations_recent") or "", o.get("status", "not read"), o.get("method", ""),
                        r["homepage"] or "", r["profile_url"] or ""])
    with open(pcsv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["rank", "score", "title", "company", "location", "posted", "areas", "may_require_phd", "url", "set_aside"])
        P = P + (result.get("postings_set_aside") or [])
        for n, j in enumerate(P, 1):
            w.writerow([n, j["score"], j["title"], j["company"], j["location"], j["posted"], "; ".join(j["areas"]),
                        "yes" if j["phd_only"] else "", j["url"], j.get("set_aside", "")])
    (out_dir / f"{rid}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return {"markdown": md, "researchers_csv": rcsv, "postings_csv": pcsv}


def summary(result: dict, top: int = 10) -> str:
    c = result.get("claude") or {}
    kinds = {}
    for d in result["dropped"]:
        kinds[d.get("drop_kind") or "not supervisors"] = kinds.get(d.get("drop_kind") or "not supervisors", 0) + 1
    L = [f"\n{len(result['researchers'])} researchers, {len(result['postings'])} postings "
         f"({len(result.get('postings_set_aside') or [])} set aside), {len(result['dropped'])} dropped "
         f"({', '.join(f'{v} {k}' for k, v in kinds.items()) or 'none'}). Cost: {_cost(result)}"]
    if c.get("model"):
        L.append(f"Claude: fit judged for {c['fit']}, {c['openings_claude']} lab pages read by Claude "
                 f"({c['openings_rejected']} answers discarded: quote not on the page), agent step for "
                 f"{c['agent_people']} researchers ({c['agent_found']} openings found, "
                 f"{c.get('agent_hints', 0)} unconfirmed hints)")
    L += ["", "Top researchers (Claude fit /10, rule score):" if c.get("model") else "Top researchers (rule score):"]
    for n, r in enumerate(result["researchers"][:top], 1):
        o = (r.get("openings") or {}).get("status")
        fit = f"{r['fit']:>2}/10 " if r.get("fit") is not None else ("  -/10 " if c.get("model") else "")
        L.append(f"  {n:>2}. {fit}{r['score']:>3}  {(r['name'] or '')[:26]:<26} {(r['affiliation'] or r['employer'] or '')[:34]:<34} "
                 f"{(r['country'] or '')[:12]:<12} {', '.join(r['areas'])[:40]}" + ("  [takes interns]" if o == "mentioned" else "  [no interns]" if o == "ruled out" else
                                                                                   "  [hint]" if r.get("openings_hint") else ""))
    L.append("Top postings:")
    for n, j in enumerate(result["postings"][:top], 1):
        L.append(f"  {n:>2}. {j['score']:>3}  {(j['title'] or '')[:44]:<44} {(j['company'] or '')[:22]:<22} {j['posted']}"
                 + ("  [PhD?]" if j["phd_only"] else ""))
    if result["unanswered"]:
        L.append(f"Not checked ({len(result['unanswered'])}): " + "; ".join(result["unanswered"][:3]))
    return "\n".join(L)
