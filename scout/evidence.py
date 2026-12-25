"""Facts with sources. A fact is recorded only if its value really is in the stored response:
a JSON field path, or a passage that appears verbatim in a fetched page."""
import json
import re
from html.parser import HTMLParser

from .sources import Result
from .store import Store


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, norm(" ".join(self._text))))
            self._href = None


LINK_HINTS = ("join", "opening", "position", "prospective", "student", "intern", "vacanc", "opportunit",
              "recruit", "hiring", "people", "team", "group", "lab", "member", "research")
SKIP_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".zip", ".ppt", ".pptx", ".doc", ".docx", ".mp4", ".bib")


def page_links(entry: dict, limit: int = 60) -> list[dict]:
    """Links on a fetched page that stay on the same site, most promising first ("Join us", "Openings",
    "People", ...). A recorded page already carries its links; a live page's links are read from its HTML."""
    from urllib.parse import urljoin, urlparse
    if isinstance(entry.get("links"), list):
        return entry["links"][:limit]
    base = entry.get("url") or ""
    html = entry.get("content") or ""
    if "<a" not in html:
        return []
    p = _Links()
    try:
        p.feed(html)
    except Exception:
        return []
    host = urlparse(base).netloc.lower().removeprefix("www.")
    site = ".".join(host.split(".")[-3:]) if host.count(".") >= 2 else host
    out, seen = [], {base.rstrip("/")}
    for href, text in p.links:
        if not href or href.startswith(("#", "mailto:", "javascript:", "tel:")):
            continue
        url = urljoin(base, href).split("#")[0]
        u = urlparse(url)
        if u.scheme not in ("http", "https") or url.lower().endswith(SKIP_EXT) or url.rstrip("/") in seen:
            continue
        h = u.netloc.lower().removeprefix("www.")
        if not (h == host or h.endswith("." + site) or h == site):
            continue
        seen.add(url.rstrip("/"))
        out.append({"url": url, "text": text[:80]})
    hint = lambda d: any(k in (d["text"] + " " + urlparse(d["url"]).path).lower() for k in LINK_HINTS)
    return (sorted(out, key=lambda d: not hint(d)))[:limit]


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def html_to_text(html: str) -> str:
    if "<" not in (html or ""):
        return norm(html)
    p = _Text()
    try:
        p.feed(html)
    except Exception:
        return norm(re.sub(r"<[^>]+>", " ", html))
    return norm(" ".join(p.parts))


def get_path(obj, path: str):
    for idx, key in re.findall(r"\[(\d+)\]|\.?([^.\[\]]+)", path):
        obj = obj[int(idx)] if idx else obj[key]
    return obj


def passage_around(text: str, needle: str, width: int = 140) -> str:
    i = text.lower().find(needle.lower())
    if i < 0:
        return ""
    start, end = max(0, i - width), min(len(text), i + len(needle) + width)
    while start > 0 and text[start - 1] != " " and start < i:
        start += 1
    while end < len(text) and text[end] != " " and end > i + len(needle):
        end -= 1
    return text[start:end].strip()


BLOCK_MARKERS = ("checking your browser", "request could not be satisfied", "access denied", "just a moment",
                 "attention required", "enable javascript and cookies", "are you a robot", "captcha",
                 "sign in to continue")


def blocked_reason(entry: dict) -> str:
    """Web fetch can report success for a 403, a bot-check page or a redirect page: those are not the page."""
    status = entry.get("http_status")
    if isinstance(status, int) and status >= 400:
        return f"HTTP {status}"
    content = entry.get("content") or ""
    if content.startswith("[unreadable: "):              # a recorded page that was unreadable when recorded
        return content[len("[unreadable: "): content.index("]")] if "]" in content else "unreadable"
    if (entry.get("title") or "").strip().lower() == "google" or "url=/goto?" in content[:3000]:
        return "a redirect page"
    head = f"{entry.get('title') or ''} {content[:600]}".lower()
    hit = next((m for m in BLOCK_MARKERS if m in head), None)
    return f"a block page ('{hit}')" if hit else ""


class Evidence:
    def __init__(self, store: Store, run_id: str):
        self.store, self.run_id = store, run_id

    def field(self, subject: str, claim: str, res: Result, path: str, source_url: str | None = None):
        try:
            value = get_path(res.data, path)
        except (KeyError, IndexError, TypeError):
            return None
        if value in (None, "", [], {}):
            return None
        self.store.add_fact(run_id=self.run_id, subject=subject, claim=claim, value_json=json.dumps(value),
                            source_url=source_url or res.url, locator=path, retrieved_at=res.retrieved_at,
                            call_id=res.call_id)
        return value

    def passage(self, subject: str, claim: str, res: Result, page_text: str, passage: str, source_url: str) -> bool:
        passage = norm(passage)
        if not passage or passage.lower() not in page_text.lower():
            return False
        self.store.add_fact(run_id=self.run_id, subject=subject, claim=claim, value_json=json.dumps(passage[:400]),
                            source_url=source_url, locator="passage", retrieved_at=res.retrieved_at,
                            call_id=res.call_id)
        return True
