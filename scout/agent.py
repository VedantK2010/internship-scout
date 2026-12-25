"""The agent step: when the evidence for a top researcher is thin, Claude chooses the next lookup.

It has three tools: open a link from a page already seen for this researcher, search the web (titles and
snippets only), or finish. Every choice is logged with Claude's reason and what happened, every lookup goes
through the same budgets as the rest of the run, and an openings claim counts only if its quote is really on
a page that was fetched. A quote found only in a search snippet (whose link cannot be opened) is kept as an
unconfirmed hint: shown, sourced, but never counted as openings.
"""
import json

from .evidence import blocked_reason, html_to_text, norm, page_links
from .llm import AGENT_SYSTEM, AGENT_TOOLS, clean, verified

PAGE_CHARS = 20_000     # how much of an opened page the agent reads
HOME_CHARS = 6_000      # how much of the homepage text goes in the first message


class Agent:
    def __init__(self, scout):
        self.s = scout
        self.cfg = scout.cfg.get("agent", {})
        self.max_steps = int(self.cfg.get("max_steps", 3))

    def _log(self, r, step, tool, inp, why, outcome, call_id):
        self.s.store.add_step(run_id=self.s.run_id, subject=r["subject"], step=step, tool=tool,
                              input_json=clean(json.dumps(inp, ensure_ascii=False)), why=clean(why), outcome=outcome,
                              call_id=call_id)
        self.s.log(f"    agent {r['name'][:28]:<28} {tool:<11} {outcome[:70]}")

    def run(self, r: dict, home: dict | None) -> dict:
        self.snippets: list[tuple] = []       # (Result, title, snippet, link) from searches in this session
        seen: dict[str, tuple] = {}           # url -> (Result, page text)
        allowed: set[str] = set()
        o = r.get("openings") or {}
        lines = [f"Researcher: {r['name']}, {r['title']}, {r['affiliation'] or r['employer'] or ''} ({r['country']})",
                 f"Listed research interests: {', '.join(r['interests']) or 'none listed'}",
                 "Recent paper titles: " + ("; ".join(p["title"] for p in r["recent_papers"][:5]) or "none on the profile")]
        if home and home.get("text"):
            seen[home["url"]] = (home["res"], home["text"])
            allowed |= {link["url"] for link in home["links"]}
            lines += [f"\nHomepage {home['url']} was read: {o.get('status', 'no openings found')}.",
                      f"Homepage text (first part):\n{home['text'][:HOME_CHARS]}",
                      "\nLinks on the homepage:\n" + ("\n".join(f"- {l['text'] or '(no text)'}: {l['url']}"
                                                              for l in home["links"][:40]) or "- none")]
        else:
            why = o.get("why") or o.get("status") or "no homepage on the research profile"
            lines.append(f"\nHomepage: {r.get('homepage') or 'none listed'} ({why}).")
        messages = [{"role": "user", "content": "\n".join(lines)}]
        system = AGENT_SYSTEM.format(max_steps=self.max_steps)
        steps = 0
        for _turn in range(self.max_steps + 2):
            res = self.s.claude.message(system, messages, int(self.s.cfg["llm"].get("agent_max_tokens", 4000)),
                                        tools=AGENT_TOOLS)
            why = self.s.claude.usable(res)
            if why:
                self._log(r, steps + 1, "(none)", {}, "", why, res.call_id)
                return {"steps": steps, "outcome": why, "summary": ""}
            content = res.data.get("content") or []
            messages.append({"role": "assistant", "content": content})
            uses = [b for b in content if b.get("type") == "tool_use"]
            if not uses:
                self._log(r, steps + 1, "(none)", {}, "", "stopped without calling finish", res.call_id)
                return {"steps": steps, "outcome": "stopped without calling finish", "summary": ""}
            fin = next((b for b in uses if b["name"] == "finish"), None)
            if fin:
                return self._finish(r, fin.get("input") or {}, seen, steps, res.call_id)
            results = []
            for b in uses:
                inp = b.get("input") or {}
                if steps >= self.max_steps:
                    text, err, outcome = "Step limit reached. Call finish now.", True, "refused: step limit reached"
                elif b["name"] == "open_link":
                    steps += 1
                    text, err, outcome = self._open(inp.get("url") or "", seen, allowed)
                elif b["name"] == "search_web":
                    steps += 1
                    text, err, outcome = self._search(inp.get("query") or "")
                else:
                    text, err, outcome = f"Unknown tool {b['name']}.", True, "refused: unknown tool"
                self._log(r, steps, b["name"], {k: v for k, v in inp.items() if k != "why"}, inp.get("why", ""),
                          outcome, res.call_id)
                results.append({"type": "tool_result", "tool_use_id": b["id"], "content": text,
                                **({"is_error": True} if err else {})})
            messages.append({"role": "user", "content": results})
        self._log(r, steps, "(none)", {}, "", "turn limit reached without finish", None)
        return {"steps": steps, "outcome": "turn limit reached without finish", "summary": ""}

    def _open(self, url: str, seen: dict, allowed: set) -> tuple[str, bool, str]:
        if url in seen:
            return "You already have this page.", True, "refused: already read"
        if url not in allowed:
            return "Not a link from this researcher's pages. Only links shown to you can be opened.", True, \
                "refused: not a link from this researcher's pages"
        res = self.s.cd.fetch(url)
        entry = (res.data or [{}])[0] if res.ok and isinstance(res.data, list) else {}
        blocked = blocked_reason(entry) if entry else (res.error or res.status)
        if blocked:
            return f"Could not read the page ({blocked}).", True, f"could not read: {blocked}"
        text = html_to_text(entry.get("content") or "")
        links = page_links({**entry, "url": entry.get("url") or url})
        allowed |= {l["url"] for l in links}
        seen[url] = (res, text)
        body = (f"Title: {entry.get('title') or ''}\nText:\n{text[:PAGE_CHARS]}\n\nLinks on this page:\n"
                + ("\n".join(f"- {l['text'] or '(no text)'}: {l['url']}" for l in links[:30]) or "- none"))
        return body, False, f"read '{(entry.get('title') or url)[:40]}' ({len(text)} chars, {len(links)} links)"

    def _search(self, query: str) -> tuple[str, bool, str]:
        res = self.s.cd.search(query)
        if not res.ok:
            return f"No results ({res.status}).", res.status != "NOT_FOUND", f"no results ({res.status})"
        items = (res.data or {}).get("results") or []
        self.snippets += [(res, x.get("title") or "", x.get("snippet") or "", x.get("url") or "") for x in items[:8]]
        body = "\n".join(f"{i}. {x.get('title') or ''}: {x.get('snippet') or ''}" for i, x in enumerate(items[:8], 1))
        return body or "No results.", False, f"{len(items)} results"

    def _finish(self, r: dict, inp: dict, seen: dict, steps: int, call_id) -> dict:
        summary = clean(inp.get("summary") or "")
        if not inp.get("openings_found"):
            self._log(r, steps + 1, "finish", {"openings_found": False}, summary, "no openings found", call_id)
            return {"steps": steps, "outcome": "no openings found", "summary": summary}
        url, quote = inp.get("page_url") or "", inp.get("quote") or ""
        page = seen.get(url)
        if page and verified(quote, page[1]):
            self.s.ev.passage(r["subject"], "Openings (found by the agent step)", page[0], page[1], norm(quote), url)
            r["openings"] = {"status": "mentioned", "passage": norm(quote), "url": url,
                             "method": "agent step (quote verified)", "reason": summary}
            self._log(r, steps + 1, "finish", {"openings_found": True, "page_url": url}, summary,
                      "openings quote verified on the page", call_id)
            return {"steps": steps, "outcome": "openings found (quote verified)", "summary": summary}
        hit = next((sn for sn in self.snippets if verified(quote, f"{sn[1]} {sn[2]}")), None)
        if hit:
            res, title, snippet, link = hit
            self.s.ev.passage(r["subject"], f"Hint from a web search result ('{title[:60]}'), not confirmed on a page",
                              res, f"{title} {snippet}", norm(quote), link or res.url)
            r["openings_hint"] = {"quote": norm(quote), "title": title, "url": link}
            self._log(r, steps + 1, "finish", {"openings_found": True, "quote": quote[:200]}, summary,
                      "quote found in a search snippet: kept as an unconfirmed hint", call_id)
            return {"steps": steps, "outcome": "a search snippet hints at openings (unconfirmed)", "summary": summary}
        self._log(r, steps + 1, "finish", {"openings_found": True, "page_url": url, "quote": quote[:200]}, summary,
                  "quote rejected: not found on a page that was read", call_id)
        return {"steps": steps, "outcome": "claimed openings, but the quote was not on the page (rejected)",
                "summary": summary}
