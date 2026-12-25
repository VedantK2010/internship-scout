"""Offline tests. Run: python -m unittest discover -s tests"""
import json
import tempfile
import unittest
from pathlib import Path

from scout.config import load_config
from scout.evaluate import metrics
from scout.evidence import blocked_reason, get_path, page_links
from scout.llm import verified
from scout.replay import RECORDINGS, SAMPLE, recorded_on, replay_from
from scout.scout import Scout, find_openings, looks_like_menu, posting_filters, researcher_filters, role_of
from scout.sources import claude_cost
from scout.store import Store
from scout.tracker import name_key, tracked


def person(pid, name, title, interests, country="India", citations=500, years=(2025, 2024), website=None):
    return {"crustdata_person_id": pid,
            "basic_profile": {"name": name, "location": {"country": country}},
            "experience": {"employment_details": {"current": [{"title": title, "name": "Some University"}]}},
            "research_profiles": [{"designation": "Some University", "research_interests": interests,
                                   "citations_count": {"recent": citations}, "website": website,
                                   "profile_url": f"https://scholar.example/{pid}",
                                   "articles": [{"title": f"Paper {y}", "publication_year": str(y)} for y in years]}]}


def job(jid, title, company, desc, posted="2026-11-20", country="India"):
    return {"crustdata_job_id": jid, "job_details": {"title": title, "url": f"https://jobs.example/{jid}"},
            "company": {"basic_info": {"name": company}}, "location": {"raw": "Somewhere", "country": country},
            "metadata": {"date_added": posted + "T10:00:00"}, "content": {"description": desc}}


def claude_says(data=None, status=200, tool=None):
    """A fake Claude: a JSON answer, a tool call, or an HTTP error."""
    def answer(payload):
        if status != 200:
            return status, {}, '{"type":"error"}'
        content = ([{"type": "tool_use", "id": "t1", "name": tool[0], "input": tool[1]}] if tool
                   else [{"type": "text", "text": json.dumps(data)}])
        return 200, {}, json.dumps({"content": content, "stop_reason": "tool_use" if tool else "end_turn",
                                    "usage": {"input_tokens": 1000, "output_tokens": 100}})
    return answer


class Fake:
    def __init__(self, profiles=(), jobs=(), pages=None, fail=(), claude=None):
        self.profiles, self.jobs, self.pages, self.fail, self.calls = list(profiles), list(jobs), pages or {}, set(fail), []
        self.claude = claude

    def __call__(self, method, url, headers, body, timeout):
        ep = url.split("crustdata.com")[-1].replace("https://api.anthropic.com", "")
        self.calls.append(ep)
        if ep in self.fail:
            raise TimeoutError("simulated slow source")
        payload = json.loads(body)
        if ep == "/v1/messages":
            return self.claude(payload) if self.claude else (404, {}, "{}")
        if ep == "/person/search":
            return 200, {"x-credits-used": "1"}, json.dumps({"profiles": self.profiles})
        if ep == "/job/search":
            return 200, {"x-credits-used": "0.1"}, json.dumps({"job_listings": self.jobs})
        if ep == "/web/enrich/live":
            u = payload["urls"][0]
            page = self.pages.get(u)
            return 200, {"x-credits-used": "1"}, json.dumps([{"success": page is not None, "url": u, "title": "Lab",
                                                              "content": page}])
        return 404, {}, "{}"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.db")
        self.cfg = load_config()
        self.cfg["as_of"] = "2026-12-01"
        self.areas = {"fpga": self.cfg["profile"]["areas"]["fpga"]}

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def run_scout(self, fake, regions=("India",), use_llm=False):
        self.store.start_run("t", {})
        return Scout(self.store, self.cfg, "t", transport=fake, sleep=lambda s: None, log=lambda m: None,
                     use_llm=use_llm).run(self.areas, list(regions))


class TestRules(Base):
    def test_roles(self):
        self.assertEqual(role_of(["Associate Professor"], self.cfg)[0], "faculty")
        self.assertEqual(role_of(["Principal Researcher"], self.cfg)[0], "industry")
        self.assertEqual(role_of(["Data Scientist"], self.cfg)[0], "none")
        self.assertEqual(role_of(["PhD Student", "Research Intern"], self.cfg)[0], "none")
        self.assertEqual(role_of(["CEO", "Assistant Professor"], self.cfg), ("faculty", "Assistant Professor"))

    def test_menus_are_not_openings(self):
        self.assertTrue(looks_like_menu("Engineering Humanities and Social Sciences Mathematics Physics Students"))
        self.assertEqual(find_openings("Home Research Prospective Students Alumni Contact Gallery", ["prospective students"]), "")
        self.assertIn("prospective students", find_openings(
            "We welcome prospective students with a background in digital design.", ["prospective students"]))

    def test_filters_split_india_and_abroad(self):
        area = self.areas["fpga"]
        india = researcher_filters(self.cfg, area, "India")["conditions"][-1]
        abroad = posting_filters(self.cfg, area, "abroad")["conditions"][-1]
        self.assertEqual((india["type"], india["value"]), ("=", "India"))
        self.assertEqual((abroad["type"], abroad["value"]), ("!=", "India"))


class TestRun(Base):
    def test_ranks_supervisors_and_drops_students(self):
        fake = Fake(profiles=[person(1, "Asha Rao", "Professor", ["FPGA", "High-Level Synthesis"], citations=1500),
                              person(2, "Ravi Student", "PhD Student", ["FPGA"]),
                              person(3, "Mira Iyer", "Research Scientist", ["AI accelerator"], citations=50, years=(2019,))])
        r = self.run_scout(fake)
        self.assertEqual([x["name"] for x in r["researchers"]], ["Asha Rao", "Mira Iyer"])
        self.assertEqual([d["name"] for d in r["dropped"]], ["Ravi Student"])
        top = r["researchers"][0]
        self.assertGreater(top["score"], r["researchers"][1]["score"])
        self.assertTrue(any("recent citations" in w for w in top["reasons"]))

    def test_every_fact_is_in_the_stored_response(self):
        r = self.run_scout(Fake(profiles=[person(1, "Asha Rao", "Professor", ["FPGA"])]))
        facts = self.store.facts("t", r["researchers"][0]["subject"])
        self.assertTrue(facts)
        for f in facts:
            if f["locator"] != "passage":
                data = json.loads(self.store.call(f["call_id"])["response_text"])
                self.assertEqual(get_path(data, f["locator"]), json.loads(f["value_json"]))

    def test_openings_need_a_page_that_names_the_researcher(self):
        pages = {"https://lab.example/rao": "Asha Rao's lab. We welcome summer interns in FPGA design.",
                 "https://uni.example/": "University news. We are looking for interns across departments."}
        fake = Fake(profiles=[person(1, "Asha Rao", "Professor", ["FPGA"], website="https://lab.example/rao"),
                              person(2, "Kiran Das", "Professor", ["FPGA"], website="https://uni.example/")], pages=pages)
        by = {x["name"]: x for x in self.run_scout(fake)["researchers"]}
        self.assertEqual(by["Asha Rao"]["openings"]["status"], "mentioned")
        self.assertEqual(by["Kiran Das"]["openings"]["status"], "not a personal or lab page")

    def test_postings_deduplicated_and_phd_flagged(self):
        desc = "Work on FPGA prototyping of accelerators."
        fake = Fake(jobs=[job(1, "Research Intern - FPGA", "Acme", desc), job(2, "Research Intern - FPGA", "Acme", desc),
                          job(3, "PhD Research Intern, Accelerators", "Chipco", desc)])
        r = self.run_scout(fake)
        self.assertEqual([j["company"] for j in r["postings"]], ["Acme"])            # two job boards, one posting
        phd = next(j for j in r["postings_set_aside"] if j["company"] == "Chipco")   # PhD-only: set aside
        self.assertTrue(phd["phd_only"] and phd["set_aside"].startswith("PhD only"))

    def test_postings_abroad_need_to_be_open_to_students_from_india(self):
        fake = Fake(jobs=[job(1, "Research Intern - FPGA", "Faraway", "FPGA work on site.", country="United States"),
                          job(2, "Research Intern - FPGA", "Openlab", "FPGA work. Open to international students.",
                              country="United States")])
        r = self.run_scout(fake, regions=("abroad",))
        self.assertEqual([j["company"] for j in r["postings"]], ["Openlab"])
        self.assertIn("abroad", r["postings_set_aside"][0]["set_aside"])

    def test_join_page_that_rules_interns_out_wins(self):
        pages = {"https://lab.example/rao": 'Asha Rao\'s lab welcomes summer interns. <a href="/join">Join us</a>',
                 "https://lab.example/join": "Asha Rao's lab: we do not offer internships to external students."}
        fake = Fake(profiles=[person(1, "Asha Rao", "Professor", ["FPGA"], website="https://lab.example/rao")],
                    pages=pages)
        r = self.run_scout(fake)["researchers"][0]
        self.assertEqual((r["openings"]["status"], r["openings"]["url"]), ("ruled out", "https://lab.example/join"))
        self.assertEqual(r["openings"]["homepage_status"], "mentioned")

    def test_tracker_and_dead_homepages_are_dropped(self):
        fake = Fake(profiles=[person(1, "Asha Rao", "Professor", ["FPGA"]),
                              person(2, "Kiran Das", "Professor", ["FPGA"], website="https://gone.example/")])
        self.store.start_run("t", {})
        res = Scout(self.store, self.cfg, "t", transport=fake, sleep=lambda s: None, log=lambda m: None,
                    tracker=["prof. asha rao (emailed 2 dec)"]).run(self.areas, ["India"])
        why = {d["name"]: d.get("drop_kind") for d in res["dropped"]}
        self.assertEqual(why, {"Asha Rao": "tracker", "Kiran Das": "dead homepage"})
        self.assertEqual(res["researchers"], [])

    def test_silent_source_is_not_checked_not_empty(self):
        r = self.run_scout(Fake(fail={"/person/search"}))
        self.assertFalse(r["researchers"])
        self.assertTrue(any("researchers" in u for u in r["unanswered"]))

    def test_blocked_pages_are_unreadable(self):
        self.assertTrue(blocked_reason({"http_status": 403, "content": "x"}))
        self.assertTrue(blocked_reason({"title": "Just a moment...", "content": "Checking your browser"}))
        self.assertTrue(blocked_reason({"content": "[unreadable: a redirect page] ..."}))
        self.assertFalse(blocked_reason({"title": "Asha Rao", "content": "Our lab works on FPGAs."}))


class TestClaude(Base):
    """Claude is trusted only as far as code can check it, and the rules take over when it fails."""
    PAGE = "Asha Rao's lab works on FPGA design. We welcome summer interns who enjoy digital design."

    @staticmethod
    def says(interns="yes", quote="We welcome summer interns who enjoy digital design.", fit=5, about=True,
             key_paper="Paper 2025", outside="not_stated"):
        return {"page_is_about_researcher": about, "interns": interns, "outside_students": outside, "quote": quote,
                "conditions": "", "reason": "", "fit": fit, "best_area": "none", "key_paper": key_paper}

    def setUp(self):
        super().setUp()
        self.cfg["agent"]["max_people"] = 0          # the agent step has its own test

    def lab(self, claude):
        fake = Fake(profiles=[person(1, "Asha Rao", "Professor", ["FPGA"], website="https://lab.example/rao")],
                    pages={"https://lab.example/rao": self.PAGE}, claude=claude)
        return self.run_scout(fake, use_llm=True)

    def test_verified_quote_is_used(self):
        r = self.lab(claude_says(self.says(fit=9)))["researchers"][0]
        self.assertEqual((r["openings"]["status"], r["openings"]["method"]), ("mentioned", "Claude (quote verified)"))

    def test_phd_recruiting_or_own_students_only_is_not_an_internship(self):
        r = self.lab(claude_says(self.says(outside="no")))["researchers"][0]
        self.assertEqual(r["openings"]["status"], "ruled out")       # interns, but only the university's own

    def test_recruiting_only_phd_students_is_not_an_internship(self):
        r = self.lab(claude_says(self.says(interns="not_stated", quote="")))["researchers"][0]
        self.assertEqual(r["openings"]["status"], "not mentioned")

    def test_low_fit_is_dropped(self):
        res = self.lab(claude_says(self.says(fit=2)))
        self.assertEqual(res["researchers"], [])
        self.assertEqual(res["dropped"][0]["drop_kind"], "low fit")

    def test_quote_not_on_the_page_is_discarded(self):
        res = self.lab(claude_says(self.says(quote="The lab is hiring five interns this summer.",
                                             key_paper="not a real title")))
        o = res["researchers"][0]["openings"]
        self.assertIn("discarded", o["method"])
        self.assertEqual(o["status"], "mentioned")        # the rules still find "summer interns"
        self.assertEqual(res["claude"]["openings_rejected"], 1)
        self.assertEqual(res["researchers"][0]["key_paper"], "")   # a paper title must be one Claude was given

    def test_claude_down_falls_back_to_rules(self):
        res = self.lab(claude_says(status=500))
        r = res["researchers"][0]
        self.assertTrue(r["openings"]["method"].startswith("rules"))
        self.assertIsNone(r["fit"])
        self.assertEqual(res["unanswered"], [])            # Claude being down is not a missing search

    def test_budget_stops_claude(self):
        self.cfg["limits"]["max_llm_usd_per_run"] = 0.0
        res = self.lab(claude_says({"fit": 9}))
        self.assertEqual(res["claude"]["calls"], 2)        # recorded as skipped, never sent
        self.assertTrue(all(c["status"] == "SKIPPED_BUDGET" for c in self.store.ledger("t")
                            if c["endpoint"] == "/v1/messages"))

    def test_every_claude_call_is_costed(self):
        self.lab(claude_says(self.says(interns="not_stated", quote="", fit=7, key_paper="")))
        calls = [c for c in self.store.ledger("t") if c["endpoint"] == "/v1/messages"]
        self.assertTrue(calls and all(c["tokens_in"] == 1000 and c["usd"] > 0 for c in calls))
        self.assertEqual(claude_cost({"usage": {"input_tokens": 200_000, "output_tokens": 0}}, self.cfg)[2], 0.1)

    def test_agent_only_opens_links_it_was_shown(self):
        self.cfg["agent"]["max_people"] = 1
        page = '<p>Asha Rao, FPGA lab.</p><a href="/notes">Notes</a>'
        fake = Fake(profiles=[person(1, "Asha Rao", "Professor", ["FPGA"], website="https://lab.example/rao")],
                    pages={"https://lab.example/rao": page},
                    claude=lambda p: claude_says(tool=("open_link", {"url": "https://evil.example/", "why": "x"}))(p)
                    if "tools" in p else claude_says(self.says(interns="not_stated", quote="", key_paper=""))(p))
        self.run_scout(fake, use_llm=True)
        outcomes = [s["outcome"] for s in self.store.steps("t")]
        # every attempt is refused and logged, and a model that never finishes is stopped by the turn limit
        self.assertTrue(outcomes[:-1] and all(o.startswith("refused") for o in outcomes[:-1]))
        self.assertIn("turn limit", outcomes[-1])
        self.assertLessEqual(len(outcomes), self.cfg["agent"]["max_steps"] + 3)
        self.assertEqual(sum(c == "/web/enrich/live" for c in fake.calls), 1)   # only the homepage was fetched


class TestHelpers(unittest.TestCase):
    def test_verbatim_check(self):
        page = "Prospective   students should email me with a CV."
        self.assertTrue(verified("prospective students should email me", page))   # spacing and case aside
        self.assertFalse(verified("students should write to me", page))
        self.assertFalse(verified("students", page))                              # too short to mean anything

    def test_a_list_of_names_is_not_a_statement(self):
        from scout.llm import sentence_like
        self.assertFalse(sentence_like("Interns Asha Sample Intern"))
        self.assertTrue(sentence_like("We do not offer internships for students from abroad."))

    def test_no_contact_details_from_claude(self):
        from scout.llm import clean
        self.assertEqual(clean("Write to a.b@iit.ac.in or +91 98765 43210.}"), "Write to [email removed] or [phone removed].")

    def test_tracker_names(self):
        cells = ["prof. meera iyer (sample) - emailed", "v. ravi shankar", "lata k, sample institute"]
        self.assertTrue(tracked("Meera Iyer", cells))
        self.assertTrue(tracked("Ravi Shankar", cells))            # an initial in the tracker is fine
        self.assertTrue(tracked("Lata K", cells))                  # a surname that is only an initial
        self.assertFalse(tracked("Meera Kapoor", cells))           # first name alone is not enough
        self.assertEqual(name_key("Dr. Asha Rao (IISc)"), ("asha", "rao"))

    def test_links_stay_on_site_and_promising_first(self):
        links = page_links({"url": "https://lab.example/", "content":
                            '<a href="/pubs">Papers</a><a href="/join">Join us</a><a href="https://x.com/">X</a>'
                            '<a href="/cv.pdf">CV</a>'})
        self.assertEqual([l["url"] for l in links], ["https://lab.example/join", "https://lab.example/pubs"])

    def test_metrics(self):
        m = metrics([True, True, False, False], [True, False, True, False])
        self.assertEqual((m["precision"], m["recall"], m["tp"], m["fp"], m["fn"], m["tn"]), (0.5, 0.5, 1, 1, 1, 1))


class TestSample(Base):
    """The fictional sample (scripts/make_sample.py) replays fully, and each built-in case comes out as intended."""

    def replay(self, folder, use_llm=False):
        self.cfg["as_of"] = recorded_on(folder)
        self.store.start_run("t", {})
        return Scout(self.store, self.cfg, "t", transport=replay_from(folder), sleep=lambda s: None,
                     log=lambda m: None, use_llm=use_llm).run(self.cfg["profile"]["areas"], self.cfg["regions"]["search"])

    def test_sample_with_claude(self):
        r = self.replay(SAMPLE, use_llm=True)
        self.assertEqual(r["unanswered"], [])
        by = {x["name"].replace(" (sample)", ""): x for x in r["researchers"]}
        o = lambda n: by[n]["openings"]
        self.assertEqual((o("Ananya Rao")["status"], o("Ananya Rao")["method"]), ("mentioned", "Claude (quote verified)"))
        # Elena's homepage answer had a paraphrased quote (discarded); her join page rules outside interns out
        self.assertEqual((o("Elena Fischer")["status"], o("Elena Fischer")["outside"]), ("ruled out", "no"))
        self.assertEqual(r["researchers"][-1]["name"], "Elena Fischer (sample)")   # ruled out: ranked last
        self.assertEqual(r["claude"]["openings_rejected"], 1)
        self.assertEqual(o("Vikram Menon")["status"], "not a personal or lab page")
        self.assertIn("rejected", by["Vikram Menon"]["agent"]["outcome"])   # the agent's made-up quote too
        self.assertEqual((o("Meera Pillai")["status"], o("Meera Pillai")["url"]),
                         ("mentioned", "https://meera-pillai.example.org/join"))   # found on her join page
        self.assertEqual(o("Hiro Tanaka")["method"], "agent step (quote verified)")
        self.assertEqual(o("Hiro Tanaka")["url"], "https://hiro-tanaka.example.org/people")
        kinds = {d["name"].replace(" (sample)", ""): d.get("drop_kind") for d in r["dropped"]}
        self.assertEqual(kinds["Sofia Lindqvist"], "low fit")
        self.assertEqual(kinds["Priya Shah"], "dead homepage")
        # a snippet-only quote is a hint: shown with its source, but not counted as openings
        self.assertEqual(o("Daniel Okafor")["status"], "could not read")
        self.assertIn("summer interns", by["Daniel Okafor"]["openings_hint"]["quote"])
        steps = self.store.steps("t")
        self.assertTrue(all(s["why"] for s in steps))                        # every choice says why
        self.assertTrue(all(x.get("fit") is not None for x in r["researchers"]))
        self.assertEqual(r["claude"]["calls"], sum(1 for c in self.store.ledger("t") if c["endpoint"] == "/v1/messages"))
        hiro = [f for f in self.store.facts("t", by["Hiro Tanaka"]["subject"]) if f["locator"] == "passage"]
        self.assertEqual(hiro[0]["source_url"], "https://hiro-tanaka.example.org/people")

    def test_sample_cases(self):
        r = self.replay(SAMPLE)
        self.assertEqual(r["unanswered"], [])
        lab = {x["name"].replace(" (sample)", ""): (x.get("openings") or {}).get("status") for x in r["researchers"]}
        # rules only (no Claude)
        self.assertEqual(lab["Ananya Rao"], "mentioned")                     # "summer interns"
        self.assertEqual(lab["Elena Fischer"], "ruled out")                  # join page: "do not offer internships"
        self.assertEqual(lab["Vikram Menon"], "not a personal or lab page")  # university page, does not name him
        self.assertEqual(lab["Meera Pillai"], "mentioned")                   # menu link -> join page says so
        self.assertEqual(lab["Hiro Tanaka"], "not mentioned")                # no agent step without Claude
        self.assertEqual(lab["Daniel Okafor"], "could not read")             # 403: blocked, not dead
        kinds = sorted((d.get("drop_kind") or "-", d["title"]) for d in r["dropped"])
        self.assertEqual(kinds, [("-", "Data Scientist"), ("-", "Student Researcher"),
                                 ("dead homepage", "Assistant Professor")])
        titles = [j["title"] for j in r["postings"]]
        self.assertEqual(titles.count("Research Intern - FPGA Prototyping (sample)"), 1)   # two job boards, one posting
        aside = {j["title"].split(" (")[0]: j["set_aside"] for j in r["postings_set_aside"]}
        self.assertTrue(aside["PhD Research Intern - Computer Architecture"].startswith("PhD only"))
        self.assertIn("abroad", aside["Research Intern - Memory Systems"])
        self.assertIn("Research Intern - EEG Brain-Computer Interfaces (sample)", titles)   # open to international
        self.assertEqual(r["researchers"][0]["name"], "Ananya Rao (sample)")

    @unittest.skipUnless(recorded_on(RECORDINGS), "no local recordings of a live run")
    def test_local_recorded_run(self):
        r = self.replay(RECORDINGS)
        self.assertEqual(r["unanswered"], [])
        self.assertTrue(all(x["role"] in ("faculty", "industry") for x in r["researchers"]))
        keys = [(j["title"], j["company"]) for j in r["postings"]]
        self.assertEqual(len(keys), len(set(keys)))

if __name__ == "__main__":
    unittest.main()
