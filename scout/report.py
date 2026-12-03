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
        out.append(f"  - {f['claim']}: {_md(shown)[:200]} — [{_md(f['source_url'])[:60]}]({f['source_url']}) · "
                   f"`{f['locator']}` · retrieved {f['retrieved_at'][:10]}")
    return out


def write_reports(store: Store, result: dict, cfg: dict, out_dir: Path | None = None, details: int = 20) -> dict:
    out_dir = out_dir or ROOT / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    rid = result["run_id"]
    R, P = result["researchers"], result["postings"]
    L = [f"# Internship Scout: {cfg['profile']['season']}",
         "",
         f"Run `{rid}` on {result['as_of']} · areas: {', '.join(result['areas'])} · regions: "
         f"{', '.join(result['regions'])} · cost: " + (f"{result['credits']} Crustdata credits when recorded; nothing spent "
         "(demo mode, replayed answers)" if result.get("demo") else f"{result['credits']} Crustdata credits"),
         "",
         f"**{len(R)} researchers** who can supervise research ({len(result['dropped'])} more matched your areas but "
         f"were dropped: students or non-research roles) and **{len(P)} research-intern postings** since "
         f"{cfg['postings']['posted_since']}. Every claim below links to the record it came from.",
         "",
         "## Researchers",
         "",
         "| # | Score | Name | Role | Institution | Country | Areas | Recent paper | Recent citations | Lab page | Links |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in enumerate(R, 1):
        paper = f"{r['recent_papers'][0]['title'][:70]} ({r['recent_papers'][0]['year']})" if r["recent_papers"] else "—"
        o = r.get("openings") or {}
        lab = {"mentioned": "**openings mentioned**", "not mentioned": "no mention", "could not read": "unreadable",
               "not a personal or lab page": "not a lab page"}.get(
            o.get("status"), "not read")
        links = " ".join(f"[{t}]({u})" for t, u in (("profile", r["profile_url"]), ("homepage", r["homepage"])) if u)
        L.append(f"| {n} | {r['score']} | {_md(r['name'])} | {r['role']}: {_md(r['title'])} | {_md(r['affiliation'] or r['employer'])} "
                 f"| {_md(r['country'])} | {_md(', '.join(r['areas']))} | {_md(paper)} | {r.get('citations_recent') or '—'} "
                 f"| {lab} | {links} |")
    L += ["", f"## Top {min(details, len(R))} researchers in detail", ""]
    for n, r in enumerate(R[:details], 1):
        L += [f"### {n}. {r['name']} ({r['score']})", "",
              f"{r['role'].capitalize()}: {r['title']}, {r['affiliation'] or r['employer']} ({r['country']})", "",
              "Why this rank:", *[f"- {w}" for w in r["reasons"]], ""]
        if r["recent_papers"]:
            L += ["Recent papers:", *[f"- {a['title']} ({a['year']})" for a in r["recent_papers"][:3]], ""]
        o = r.get("openings") or {}
        if o.get("status") == "mentioned":
            L += [f"Lab page ([{o['url']}]({o['url']})): \"{o['passage']}\"", ""]
        elif o.get("status") == "could not read":
            L += [f"Lab page could not be read: {o.get('why')}.", ""]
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
    if result["dropped"]:
        L += ["## Dropped (not research supervisors)", "",
              *[f"- {_md(d['name'])}: {d['dropped']}" for d in result["dropped"][:40]], ""]
    L += ["## Notes", "",
          "- Data comes from public research and professional profiles and public job postings, via Crustdata. "
          "No email addresses or phone numbers are collected: reach researchers through their homepage.",
          "- Scores are simple points, shown per entry. Read the papers before writing to anyone: mention one "
          "specific paper and what you would like to work on."]

    md = out_dir / f"{rid}.md"
    md.write_text("\n".join(L) + "\n", encoding="utf-8")
    rcsv, pcsv = out_dir / f"{rid}_researchers.csv", out_dir / f"{rid}_postings.csv"
    with open(rcsv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["rank", "score", "name", "role", "title", "institution", "country", "areas", "recent_paper",
                    "recent_citations", "lab_page", "homepage", "profile"])
        for n, r in enumerate(R, 1):
            w.writerow([n, r["score"], r["name"], r["role"], r["title"], r["affiliation"] or r["employer"], r["country"],
                        "; ".join(r["areas"]), r["recent_papers"][0]["title"] if r["recent_papers"] else "",
                        r.get("citations_recent") or "", (r.get("openings") or {}).get("status", "not read"),
                        r["homepage"] or "", r["profile_url"] or ""])
    with open(pcsv, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["rank", "score", "title", "company", "location", "posted", "areas", "may_require_phd", "url"])
        for n, j in enumerate(P, 1):
            w.writerow([n, j["score"], j["title"], j["company"], j["location"], j["posted"], "; ".join(j["areas"]),
                        "yes" if j["phd_only"] else "", j["url"]])
    (out_dir / f"{rid}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return {"markdown": md, "researchers_csv": rcsv, "postings_csv": pcsv}


def summary(result: dict, top: int = 10) -> str:
    L = [f"\n{len(result['researchers'])} researchers, {len(result['postings'])} postings, "
         f"{len(result['dropped'])} dropped, " + (f"{result['credits']} credits when recorded, 0 spent (demo)"
         if result.get("demo") else f"{result['credits']} credits") + "\n", "Top researchers:"]
    for n, r in enumerate(result["researchers"][:top], 1):
        o = (r.get("openings") or {}).get("status")
        L.append(f"  {n:>2}. {r['score']:>3}  {(r['name'] or '')[:26]:<26} {(r['affiliation'] or r['employer'] or '')[:34]:<34} "
                 f"{(r['country'] or '')[:12]:<12} {', '.join(r['areas'])[:40]}" + ("  [openings]" if o == "mentioned" else ""))
    L.append("Top postings:")
    for n, j in enumerate(result["postings"][:top], 1):
        L.append(f"  {n:>2}. {j['score']:>3}  {(j['title'] or '')[:44]:<44} {(j['company'] or '')[:22]:<22} {j['posted']}"
                 + ("  [PhD?]" if j["phd_only"] else ""))
    if result["unanswered"]:
        L.append(f"Not checked ({len(result['unanswered'])}): " + "; ".join(result["unanswered"][:3]))
    return "\n".join(L)
