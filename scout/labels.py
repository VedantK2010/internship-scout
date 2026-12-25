"""A hand-labelling sheet of real lab pages, for measuring openings detection (rules vs Claude).

  python -m scout labels       # build or extend labels/pages.csv (keeps any labels already filled in)
  python -m scout eval         # precision and recall on the labelled pages

Everything here is about real people, so it lives in labels/, which is kept out of git.
"""
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

from .config import ROOT
from .crustdata import Crustdata
from .evidence import blocked_reason, html_to_text, page_links
from .sources import SourceClient
from .store import Store

LABELS = ROOT / "labels"
SHEET = LABELS / "pages.csv"
PAGES = LABELS / "pages"
COLUMNS = ["id", "researcher", "institution", "url", "kind", "takes_interns", "notes", "title", "chars", "text_file",
           "invites_students", "page_text"]
MIN_CHARS = 300          # shorter than this is an error or sign-in stub, not a page to judge
SHEET_TEXT_CHARS = 30000  # spreadsheet cells hold ~32k characters; the full text is in pages/<id>.txt

HOW_TO = """# How to label

Open pages.csv in a spreadsheet. For each row, read the page (the page_text column, the full text in
pages/<id>.txt, or the url in a browser) and fill in **takes_interns** with one word. The question is the one
the scout asks: could an undergraduate from another institute in India get a research internship (usually a
summer, possibly remote) with THIS researcher or lab, going by this page alone?

- **yes**: the page says the researcher or lab takes undergraduate, visiting, summer, short-term or project
  interns, and does not limit this to its own students. For example "research with me at any level, including
  internships", "we host visiting students each summer", instructions for students who want an internship.
- **no**: anything else. Including: recruiting only PhD students, postdocs, research assistants or staff; a
  page that rules interns out ("we do not offer internships for students from abroad", only for its own
  students, a minimum stay of a year); a university or department page that is not about this researcher; a
  menu that only lists a "Prospective Students" or "Opportunities" link; an award or fellowship name; a call
  that is closed.
- **unsure**: you cannot tell. Unsure rows are left out of the scores.

kind says whether the row is a researcher's homepage or the join / positions page it links to. Judge the text
the scout saw (page_text), not the live site: sites change. invites_students is the older, broader question
("does the page invite students at all?") and is kept for comparison.
"""


def page_id(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:10]


def normal_url(homepage: str) -> str:
    return homepage if homepage.startswith("http") else "https://" + homepage


def load_sheet(path: Path = SHEET) -> dict[str, dict]:
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {row["id"]: row for row in csv.DictReader(f)}


def page_text(pid: str) -> str:
    return (PAGES / f"{pid}.txt").read_text(encoding="utf-8")


def researchers_from_reports(reports_dir: Path = ROOT / "reports") -> dict[str, dict]:
    """Homepage URL -> who it belongs to, from your past run reports (newest run first)."""
    people: dict[str, dict] = {}
    for f in sorted(reports_dir.glob("run_*.json"), reverse=True):
        try:
            result = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        ranked = sorted(result.get("researchers") or [], key=lambda r: (r.get("role") != "faculty", -(r.get("score") or 0)))
        for r in ranked:
            if r.get("homepage"):
                people.setdefault(normal_url(r["homepage"]), {
                    "researcher": r.get("name") or "", "institution": r.get("affiliation") or r.get("employer") or ""})
    return people


def _title(entry: dict) -> str:
    return (entry.get("title") or "").strip()[:200]


def _readable(entry: dict) -> str:
    """The page text, or "" if the page is blocked, an error, or too short to judge."""
    if not entry or blocked_reason(entry):
        return ""
    text = html_to_text(entry.get("content") or "")
    return text if len(text) >= MIN_CHARS else ""


def _stored_entry(store: Store, url: str) -> dict:
    """The stored Web Fetch answer for exactly this URL (not one that merely starts with it)."""
    for row in store.db.execute("SELECT request_json, response_text FROM calls WHERE endpoint='/web/enrich/live' "
                                "AND status='FOUND' AND request_json LIKE ? ORDER BY id DESC",
                                (f'%{json.dumps(url)[1:-1]}%',)):
        try:
            if (json.loads(row["request_json"]).get("urls") or [""])[0] == url:
                return (json.loads(row["response_text"]) or [{}])[0]
        except (ValueError, IndexError, TypeError):
            continue
    return {}


def add_join_pages(store: Store, cfg: dict, transport=None, max_fetch: int = 50, log=print) -> dict:
    """For each homepage in the sheet, add the join / positions page it links to (1 credit each), so the
    labels include the pages where internship wording actually appears."""
    from .scout import join_link
    sheet = load_sheet()
    run_id = "labels_join_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    store.start_run(run_id, {"purpose": "labelling sheet: join pages"})
    kw = {"transport": transport} if transport else {}
    cd = Crustdata(SourceClient(store, run_id, cfg, **kw), cfg)
    added = fetched = 0
    for row in list(sheet.values()):
        if (row.get("kind") or "homepage") != "homepage" or fetched >= max_fetch:
            continue
        entry = _stored_entry(store, row["url"])
        sub = join_link(page_links({**entry, "url": entry.get("url") or row["url"]})) if entry else ""
        if not sub or page_id(sub) in sheet:
            continue
        res = cd.fetch(sub)
        fetched += 1
        e = (res.data or [{}])[0] if res.ok and isinstance(res.data, list) else {}
        text = _readable(e)
        log(f"  join page {fetched:>2}  {'ok      ' if text else 'skipped '} {sub[:90]}")
        if not text:
            continue
        pid = page_id(sub)
        (PAGES / f"{pid}.txt").write_text(text, encoding="utf-8")
        sheet[pid] = {"id": pid, "researcher": row["researcher"], "institution": row["institution"], "url": sub,
                      "kind": "join page", "title": _title(e), "chars": len(text), "text_file": f"pages/{pid}.txt",
                      "page_text": text[:SHEET_TEXT_CHARS]}
        added += 1
    store.finish_run(run_id)
    _write(sheet)
    return {"pages": len(sheet), "added": added, "fetched": fetched}


def _write(sheet: dict) -> None:
    with open(SHEET, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for row in sheet.values():
            w.writerow({c: row.get(c, "") for c in COLUMNS})


def build_sheet(store: Store, cfg: dict, transport=None, target: int = 50, max_fetch: int = 40, log=print) -> dict:
    LABELS.mkdir(exist_ok=True)
    PAGES.mkdir(exist_ok=True)
    (LABELS / "HOW_TO_LABEL.md").write_text(HOW_TO, encoding="utf-8")
    people = researchers_from_reports()
    sheet = load_sheet()
    tried, found = set(), {}
    # 1. Pages your past runs already fetched (no new cost).
    for row in store.db.execute("SELECT request_json, response_text FROM calls WHERE endpoint='/web/enrich/live' "
                                "AND status='FOUND' ORDER BY id"):
        url = (json.loads(row["request_json"]).get("urls") or [""])[0]
        tried.add(url)
        try:
            entry = (json.loads(row["response_text"]) or [{}])[0]
        except (ValueError, IndexError, TypeError):
            continue
        text = _readable(entry)
        if text and url in people:
            found[url] = (text, _title(entry))
    already = len(found)
    # 2. Fetch more homepages of researchers from your past runs, until there are `target` readable pages.
    fetched = 0
    if len({page_id(u) for u in found} | set(sheet)) < target:
        run_id = "labels_" + datetime.now().strftime("%Y%m%d_%H%M%S")
        store.start_run(run_id, {"purpose": "labelling sheet"})
        kw = {"transport": transport} if transport else {}
        cd = Crustdata(SourceClient(store, run_id, cfg, **kw), cfg)
        for url in people:
            if len({page_id(u) for u in found} | set(sheet)) >= target or fetched >= max_fetch:
                break
            if url in tried:
                continue
            res = cd.fetch(url)
            fetched += 1
            entry = (res.data or [{}])[0] if res.ok and isinstance(res.data, list) else {}
            text = _readable(entry)
            log(f"  fetch {fetched:>2}  {'ok      ' if text else 'skipped '} {url[:90]}")
            if text:
                found[url] = (text, _title(entry))
        store.finish_run(run_id)
    # 3. Write the sheet, keeping every label already filled in.
    for url, (text, title) in found.items():
        pid = page_id(url)
        (PAGES / f"{pid}.txt").write_text(text, encoding="utf-8")
        old = sheet.get(pid, {})
        sheet[pid] = {"id": pid, **people[url], "url": url, "kind": "homepage",
                      "takes_interns": old.get("takes_interns", ""),
                      "invites_students": old.get("invites_students", ""), "notes": old.get("notes", ""),
                      "title": title, "chars": len(text), "text_file": f"pages/{pid}.txt",
                      "page_text": text[:SHEET_TEXT_CHARS] + (" [...cut here; full text in text_file]"
                                                               if len(text) > SHEET_TEXT_CHARS else "")}
    _write(sheet)
    labelled = sum(1 for r in sheet.values() if (r.get("takes_interns") or "").strip())
    return {"pages": len(sheet), "from_past_runs": already, "fetched": fetched, "labelled": labelled}
