"""Offline tests. Run: python -m unittest discover -s tests"""
import json
import tempfile
import unittest
from pathlib import Path

from scout.config import load_config
from scout.evidence import blocked_reason, get_path
from scout.replay import RECORDINGS, SAMPLE, recorded_on, replay_from
from scout.scout import Scout, find_openings, looks_like_menu, posting_filters, researcher_filters, role_of
from scout.store import Store


def person(pid, name, title, interests, country="India", citations=500, years=(2025, 2024), website=None):
    return {"crustdata_person_id": pid,
            "basic_profile": {"name": name, "location": {"country": country}},
            "experience": {"employment_details": {"current": [{"title": title, "name": "Some University"}]}},
            "research_profiles": [{"designation": "Some University", "research_interests": interests,
                                   "citations_count": {"recent": citations}, "website": website,
                                   "profile_url": f"https://scholar.example/{pid}",
                                   "articles": [{"title": f"Paper {y}", "publication_year": str(y)} for y in years]}]}


def job(jid, title, company, desc, posted="2026-11-20"):
    return {"crustdata_job_id": jid, "job_details": {"title": title, "url": f"https://jobs.example/{jid}"},
            "company": {"basic_info": {"name": company}}, "location": {"raw": "Bengaluru", "country": "India"},
            "metadata": {"date_added": posted + "T10:00:00"}, "content": {"description": desc}}


class Fake:
    def __init__(self, profiles=(), jobs=(), pages=None, fail=()):
        self.profiles, self.jobs, self.pages, self.fail, self.calls = list(profiles), list(jobs), pages or {}, set(fail), []

    def __call__(self, method, url, headers, body, timeout):
        ep = url.split("crustdata.com")[-1]
        self.calls.append(ep)
        if ep in self.fail:
            raise TimeoutError("simulated slow source")
        payload = json.loads(body)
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

    def run_scout(self, fake, regions=("India",)):
        self.store.start_run("t", {})
        return Scout(self.store, self.cfg, "t", transport=fake, sleep=lambda s: None, log=lambda m: None).run(
            self.areas, list(regions))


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
        pages = {"https://lab.example/rao": "Asha Rao's lab. We welcome prospective students in FPGA design.",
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
        self.assertEqual(len(r["postings"]), 2)
        phd = next(j for j in r["postings"] if j["company"] == "Chipco")
        self.assertTrue(phd["phd_only"])
        self.assertLess(phd["score"], next(j for j in r["postings"] if j["company"] == "Acme")["score"])

    def test_silent_source_is_not_checked_not_empty(self):
        r = self.run_scout(Fake(fail={"/person/search"}))
        self.assertFalse(r["researchers"])
        self.assertTrue(any("researchers" in u for u in r["unanswered"]))

    def test_blocked_pages_are_unreadable(self):
        self.assertTrue(blocked_reason({"http_status": 403, "content": "x"}))
        self.assertTrue(blocked_reason({"title": "Just a moment...", "content": "Checking your browser"}))
        self.assertTrue(blocked_reason({"content": "[unreadable: a redirect page] ..."}))
        self.assertFalse(blocked_reason({"title": "Asha Rao", "content": "Our lab works on FPGAs."}))


class TestSample(Base):
    """The fictional sample (scripts/make_sample.py) replays fully, and each built-in case comes out as intended."""

    def replay(self, folder):
        self.cfg["as_of"] = recorded_on(folder)
        self.store.start_run("t", {})
        return Scout(self.store, self.cfg, "t", transport=replay_from(folder), sleep=lambda s: None,
                     log=lambda m: None).run(self.cfg["profile"]["areas"], self.cfg["regions"]["search"])

    def test_sample_cases(self):
        r = self.replay(SAMPLE)
        self.assertEqual(r["unanswered"], [])
        lab = {x["name"].replace(" (sample)", ""): (x.get("openings") or {}).get("status") for x in r["researchers"]}
        self.assertEqual(lab["Ananya Rao"], "mentioned")                     # lab page invites students
        self.assertEqual(lab["Elena Fischer"], "mentioned")                  # "open positions"
        self.assertEqual(lab["Vikram Menon"], "not a personal or lab page")  # university page, does not name him
        self.assertEqual(lab["Meera Pillai"], "not mentioned")               # only a menu says "Prospective Students"
        self.assertEqual(lab["Daniel Okafor"], "could not read")             # 403
        self.assertEqual(sorted(d["title"] for d in r["dropped"]), ["Data Scientist", "Student Researcher"])
        titles = [j["title"] for j in r["postings"]]
        self.assertEqual(titles.count("Research Intern - FPGA Prototyping (sample)"), 1)   # two job boards, one posting
        self.assertTrue(next(j for j in r["postings"] if j["title"].startswith("PhD"))["phd_only"])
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
