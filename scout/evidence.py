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
                 "attention required", "enable javascript and cookies", "are you a robot", "captcha")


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
