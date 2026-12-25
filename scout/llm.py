"""Claude, used only where the rules are weak: reading lab pages, judging fit, and one agent step.

Every Claude call goes through SourceClient like any other source (cache, retries, budget, ledger with tokens
and dollars, recording and replay). Nothing Claude says is shown as a fact unless code can check it:
  - an openings quote must appear verbatim in the page text, or the answer is thrown away;
  - a "most relevant paper" must be one of the titles Claude was given;
  - a fit score is shown as Claude's judgement, next to the rule score, never as a fact.
"""
import json
import re

from .evidence import norm
from .sources import CLAUDE, CLAUDE_URL, Result, SourceClient

OPENINGS_SYSTEM = """You read one web page for an undergraduate engineering student from another institute in
India who wants a research internship (usually 2-6 months, often in the summer; remote is fine). Decide:

1. page_is_about_researcher: is this the named researcher's own page, their lab or group's page (including
   its join, positions or opportunities page), or a page mainly about them? A university, department or news
   page that is not mainly about them is false.
2. interns: does the page say THIS researcher or their lab takes undergraduate, visiting, summer, short-term
   or project interns?
   - "yes": it invites them, e.g. "research with me at any level, including internships", "we take summer
     interns", "visiting students may apply", instructions for students who want an internship.
   - "no": it rules them out, e.g. "we do not offer internships", internships only for its own students,
     a minimum stay that rules out a summer internship (such as one year), or a call that has closed.
   - "not_stated": anything else. Recruiting only PhD students, postdocs, research assistants, project
     staff or engineers is "not_stated", as is a list of current or past interns or students (that shows
     who was there, not that more are wanted), a menu that only lists a "Prospective Students" or
     "Opportunities" link, an award or fellowship name, or a university-wide programme.
3. outside_students: can students from other universities apply? "yes" if the page says so, "no" if it
   limits openings to its own or local students, otherwise "not_stated".

quote is the sentence that supports a "yes" or "no" in interns, copied character for character from the
page (at most 300 characters, no ellipses, no paraphrase), or "" when interns is "not_stated". conditions
lists anything a student must know from the page (duration, fee, deadline, how to apply), or "". reason is
one short sentence."""

OPENINGS_SCHEMA = {"type": "object", "additionalProperties": False,
                   "required": ["page_is_about_researcher", "interns", "outside_students", "quote", "conditions",
                                "reason"],
                   "properties": {"page_is_about_researcher": {"type": "boolean"},
                                  "interns": {"type": "string", "enum": ["yes", "no", "not_stated"]},
                                  "outside_students": {"type": "string", "enum": ["yes", "no", "not_stated"]},
                                  "quote": {"type": "string"}, "conditions": {"type": "string"},
                                  "reason": {"type": "string"}}}

FIT_SYSTEM = """You judge how well a researcher's current work fits a student's research areas, from their
listed interests and recent paper titles only. Score fit from 0 to 10:
10 = their recent papers are squarely in one of the student's areas; 7 = clearly in an area but not all
recent work is; 4 = adjacent (shared methods or applications); 1 = a keyword overlaps but the work is
unrelated (for example clinical medicine or physics using the same word); 0 = unrelated.
best_area is the student's area it fits best, or "none". key_paper is the one title from the list that best
shows the fit, copied exactly, or "" if none does. reason is one line, at most 25 words."""

AGENT_SYSTEM = """You help an undergraduate from another institute in India decide whether a researcher might take
them as a research intern. The evidence so far is thin: their homepage says nothing about interns, or it
could not be read. Use the tools to look a
little further, then call finish.

- open_link opens a link from a page you have already seen for this researcher (their homepage or a page you
  opened). Prefer links whose text suggests joining, openings, prospective students, positions or people.
- search_web returns titles and snippets only; its links cannot be opened. Use it for clues, such as the
  name of their lab or whether they have moved.
- You may use at most {max_steps} tools. Each one costs money, so stop as soon as more looking is unlikely
  to help.
- In finish, openings_found is true only if a page you saw says this researcher or their lab takes
  undergraduate, visiting, summer or project interns. Recruiting only PhD students, postdocs or staff does
  not count. quote is then the sentence that shows it, copied character for character from
  that page, and page_url is that page's URL. If the only evidence is a search result snippet, set
  openings_found to true, copy the snippet's words exactly as quote, and leave page_url "": it is reported as
  an unconfirmed hint. Otherwise quote and page_url are "". summary is one or two
  sentences on what you found, including useful clues such as a lab name or a move. Do not include email
  addresses or phone numbers anywhere: the student reaches researchers through their pages."""


def _tool(name, description, props, required):
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "additionalProperties": False, "required": required,
                             "properties": props}}


AGENT_TOOLS = [
    _tool("open_link", "Open a link that appears on a page already seen for this researcher.",
          {"url": {"type": "string"}, "why": {"type": "string", "description": "one short sentence"}},
          ["url", "why"]),
    _tool("search_web", "Search the web. Returns titles and snippets; the result links cannot be opened.",
          {"query": {"type": "string"}, "why": {"type": "string", "description": "one short sentence"}},
          ["query", "why"]),
    _tool("finish", "Stop looking and report what you found.",
          {"openings_found": {"type": "boolean"}, "quote": {"type": "string"}, "page_url": {"type": "string"},
           "summary": {"type": "string"}}, ["openings_found", "quote", "page_url", "summary"]),
]


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE = re.compile(r"\+?\d[\d\s().-]{8,}\d")


def clean(text: str) -> str:
    """Claude's free text, as shown in reports: no email addresses or phone numbers (the scout never collects
    them), and no stray markup."""
    text = EMAIL.sub("[email removed]", text or "")
    text = PHONE.sub("[phone removed]", text)
    return re.sub(r"\]\([^)]*\)|[{}]", "", text).strip()


def sentence_like(quote: str) -> bool:
    """A quote that states something has ordinary lower-case words ("we", "take", "for"); a run of names and
    headings such as "Interns Asha Sample Intern" does not, so it cannot show that a lab takes interns."""
    return any(len(w) >= 2 and w.islower() for w in re.findall(r"[A-Za-z]+", quote or ""))


def verified(quote: str, page_text: str, min_words: int = 4) -> bool:
    """The hard check: the quote must appear in the page text (spacing and letter case aside)."""
    q = norm(quote)
    return len(q.split()) >= min_words and q.lower() in norm(page_text).lower()


class Claude:
    def __init__(self, client: SourceClient, cfg: dict):
        self.client, self.cfg = client, cfg
        self.llm = cfg["llm"]

    # ---- one request
    def message(self, system: str, messages: list, max_tokens: int, schema: dict | None = None,
                tools: list | None = None) -> Result:
        payload = {"model": self.llm["model"], "max_tokens": max_tokens, "system": system, "messages": messages,
                   "output_config": {"effort": self.llm.get("effort", "low")}}
        if schema:
            payload["output_config"]["format"] = {"type": "json_schema", "schema": schema}
        if tools:
            payload["tools"] = tools
        return self.client.call(CLAUDE, "POST", CLAUDE_URL, payload)

    @staticmethod
    def usable(res: Result) -> str:
        """'' if the response can be read, else why not."""
        if not res.ok or not isinstance(res.data, dict):
            return f"Claude unavailable ({res.status}{': ' + res.error[:80] if res.error else ''})"
        if res.data.get("stop_reason") in ("refusal", "max_tokens"):
            return f"Claude stopped early ({res.data['stop_reason']})"
        return ""

    def _json(self, system: str, user: str, schema: dict, max_tokens: int) -> tuple[dict | None, Result, str]:
        res = self.message(system, [{"role": "user", "content": user}], max_tokens, schema=schema)
        why = self.usable(res)
        if why:
            return None, res, why
        text = next((b.get("text") for b in res.data.get("content") or [] if b.get("type") == "text"), "")
        try:
            return json.loads(text), res, ""
        except (ValueError, TypeError):
            return None, res, "Claude's answer was not valid JSON"

    # ---- openings on a lab page
    def openings(self, name: str, institution: str, url: str, title: str, text: str) -> dict:
        """verdict: yes (takes interns) | ruled_out (says it does not) | no (says nothing) | not_about (usable
        answers), rejected (its quote is not on the page) or unavailable. A yes whose page limits openings
        to its own students counts as ruled_out."""
        cap = int(self.llm.get("max_page_chars", 100_000))
        shown, truncated = text[:cap], len(text) > cap
        user = (f"Researcher: {name}" + (f", {institution}" if institution else "") + f"\nPage URL: {url}\n"
                f"Page title: {title}\n" + ("(The page is long; only its first part is shown.)\n" if truncated else "")
                + f"\nPage text:\n{shown}")
        data, res, why = self._json(OPENINGS_SYSTEM, user, OPENINGS_SCHEMA, int(self.llm.get("max_tokens", 2000)))
        out = {"res": res, "truncated": truncated, "quote": "", "reason": "", "conditions": "", "outside": ""}
        if data is None:
            return {**out, "verdict": "unavailable", "reason": why}
        out.update(reason=clean(data.get("reason") or ""), conditions=clean(data.get("conditions") or ""),
                   outside=data.get("outside_students") or "not_stated")
        if not data.get("page_is_about_researcher"):
            return {**out, "verdict": "not_about"}
        interns = data.get("interns") or "not_stated"
        if interns == "not_stated":
            return {**out, "verdict": "no"}
        if not verified(data.get("quote") or "", shown) or not sentence_like(data.get("quote") or ""):
            return {**out, "verdict": "rejected", "quote": data.get("quote") or ""}
        ruled_out = interns == "no" or out["outside"] == "no"
        return {**out, "verdict": "ruled_out" if ruled_out else "yes", "quote": norm(data["quote"])}

    # ---- fit with the student's areas
    def fit(self, r: dict, areas: dict) -> dict | None:
        titles = [p["title"] for p in r["recent_papers"][:12]]
        labels = [a["label"] for a in areas.values()]
        schema = {"type": "object", "additionalProperties": False,
                  "required": ["fit", "best_area", "key_paper", "reason"],
                  "properties": {"fit": {"type": "integer"}, "best_area": {"type": "string", "enum": labels + ["none"]},
                                 "key_paper": {"type": "string"}, "reason": {"type": "string"}}}
        user = ("Student's areas:\n" + "\n".join(f"- {a['label']} (e.g. {', '.join(a['keywords'][:6])})"
                                                for a in areas.values())
                + f"\n\nResearcher: {r['name']}, {r['title']}, {r['affiliation'] or r['employer'] or ''}\n"
                f"Listed research interests: {', '.join(r['interests']) or 'none listed'}\n"
                "Recent paper titles:\n" + ("\n".join(f"- {t}" for t in titles) or "- none on the profile"))
        data, res, why = self._json(FIT_SYSTEM, user, schema, int(self.llm.get("max_tokens", 2000)))
        if data is None:
            return {"fit": None, "why_not": why, "res": res}
        key = data.get("key_paper") or ""
        return {"fit": max(0, min(10, int(data.get("fit") or 0))), "area": data.get("best_area"),
                "reason": clean(data.get("reason") or ""), "key_paper": key if key in titles else "", "res": res}
