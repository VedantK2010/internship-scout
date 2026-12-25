"""Record answers during a live run, and replay them later with no API key.

Two folders of answers (Crustdata and Claude alike), one file per request, named by a hash of the request:
  recordings/            your real live runs (`run --record`). Gitignored: it holds real people's profiles.
  tests/fixtures/sample/ a fictional sample (scripts/make_sample.py), used by `demo` and the tests.
A request with no answer in the folder is an unavailable source, so it shows up as "not checked", never as
"nothing found".
"""
import json

from .config import ROOT
from .sources import NotRecorded, default_transport, request_key

RECORDINGS = ROOT / "recordings"
SAMPLE = ROOT / "tests" / "fixtures" / "sample"


def trim(url: str, text: str, keep_from_year: int) -> str:
    """Recordings keep only what the scout reads: a research profile can list 2,000+ papers, and only recent
    ones are used. Trimming is applied before replay too, so a replayed run sees exactly the recorded data."""
    if "/web/enrich/live" in url:          # lab pages: keep the visible text, links, title and status, not the HTML
        from .evidence import blocked_reason, html_to_text, page_links
        try:
            pages = json.loads(text)
        except ValueError:
            return text
        for page in pages if isinstance(pages, list) else []:
            if isinstance(page, dict) and page.get("content"):
                if blocked_reason(page):         # keep the reason a page was unreadable, in plain words
                    page["content"] = f"[unreadable: {blocked_reason(page)}] " + html_to_text(page["content"])[:500]
                else:
                    page["links"] = page_links(page)   # the agent step follows these
                    page["content"] = html_to_text(page["content"])
        return json.dumps(pages, ensure_ascii=False)
    if "/person/search" not in url:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text
    for prof in data.get("profiles") or []:
        # Keep only the academic facts the scout uses; drop professional-network URLs, headlines and cities.
        prof.pop("social_handles", None)
        for k in ("headline",):
            (prof.get("basic_profile") or {}).pop(k, None)
        ((prof.get("basic_profile") or {}).get("location") or {}).pop("city", None)
        for rp in prof.get("research_profiles") or []:
            if "linkedin.com" in (rp.get("website") or ""):
                rp["website"] = None
            rp["articles"] = [a for a in rp.get("articles") or []
                              if str(a.get("publication_year") or "")[:4].isdigit()
                              and int(str(a["publication_year"])[:4]) >= keep_from_year]
    return json.dumps(data, ensure_ascii=False)


def recording_transport(inner=default_transport, keep_from_year: int = 2024, folder=RECORDINGS):
    """Calls the API (or `inner`) and saves each answer (HTTP status, credits, body) in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)

    def transport(method, url, headers, body, timeout):
        status, rh, text = inner(method, url, headers, body, timeout)
        if status < 500 and status != 429:
            (folder / f"{request_key(method, url, body)}.json").write_text(json.dumps(
                {"url": url, "request": json.loads(body) if body else None, "http_status": status,
                 "credits": rh.get("x-credits-used"), "text": trim(url, text, keep_from_year)}, ensure_ascii=False))
        return status, rh, text
    return transport


def replay_from(folder):
    def transport(method, url, headers, body, timeout):
        path = folder / f"{request_key(method, url, body)}.json"
        if not path.exists():
            raise NotRecorded("no recorded answer for this request")
        rec = json.loads(path.read_text())
        return rec["http_status"], {"x-credits-used": str(rec.get("credits") or 0)}, rec["text"]
    return transport


def recorded_on(folder=RECORDINGS) -> str | None:
    p = folder / "RECORDED_ON"
    return p.read_text().strip() if p.exists() else None
