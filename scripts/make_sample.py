"""Generate the FICTIONAL sample used by `python -m scout demo` and the tests.

Every person, institution, company and posting below is invented and marked "(sample)"; lab pages live on
example.org. Claude's answers are scripted too (no model is called): they cover a verified quote, a quote that
fails the verbatim check, a page that is not about the researcher, a join page that rules outside interns out,
a join page that takes interns, a low fit, a dead homepage, and an agent step that follows a "People" link. The scout itself is run against these answers, and each request it makes is
recorded into tests/fixtures/sample/, so the sample always matches what the code asks for. Re-run after
changing queries or prompts:

  python scripts/make_sample.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scout.config import load_config                # noqa: E402
from scout.replay import SAMPLE, recording_transport  # noqa: E402
from scout.scout import Scout                          # noqa: E402
from scout.store import Store                          # noqa: E402

AS_OF = "2026-12-03"

# (id, name, title, employer, country, interests, recent citations, paper years, homepage)
PEOPLE = [
    (1, "Ananya Rao", "Associate Professor", "Deccan Institute of Science", "India",
     ["FPGA", "Hardware Accelerators", "Computer Architecture"], 1450, [2025, 2025, 2024], "https://ananya-rao.example.org"),
    (2, "Vikram Menon", "Professor", "Northbrook Institute of Technology", "India",
     ["EEG", "Brain-Computer Interface", "VLSI"], 980, [2025, 2024], "https://www.northbrook.example.org/"),
    (3, "Kavya Iyer", "Student Researcher", "Deccan Institute of Science", "India", ["FPGA"], 15, [2025], None),
    (4, "Rohan Gupta", "Principal Researcher", "Lakeside Research Labs", "India",
     ["ML Systems", "Mixture of Experts", "Computer Architecture"], 2100, [2025, 2025, 2024, 2024], None),
    (5, "Meera Pillai", "Assistant Professor", "Coastal Institute of Engineering", "India",
     ["Machine Learning Systems", "Efficient Deep Learning"], 120, [2024], "https://meera-pillai.example.org"),
    (6, "Arjun Nair", "Data Scientist", "Indus Analytics", "India", ["Efficient Deep Learning"], 40, [2024], None),
    (7, "Elena Fischer", "Professor", "Alpine Technical University", "Switzerland",
     ["Computer Architecture", "Memory Systems", "RISC-V"], 3400, [2025, 2025, 2024], "https://elena-fischer.example.org"),
    (8, "Daniel Okafor", "Assistant Professor", "Harbourview University", "United States",
     ["FPGA", "High-Level Synthesis", "AI Accelerator"], 640, [2025], "https://okafor-lab.example.org"),
    (9, "Sofia Lindqvist", "Research Scientist", "Nordic Compute Lab", "Sweden",
     ["Computational Neuroscience", "Neural Signal Processing"], 300, [2024], None),
    (10, "Hiro Tanaka", "Professor", "Kansai Institute of Technology", "Japan",
     ["Cognitive Neuroscience", "Brain-Computer Interface"], 1500, [2023], "https://hiro-tanaka.example.org"),
    (11, "Laura Chen", "Associate Professor", "Harbourview University", "United States",
     ["ML Systems", "Systems for Machine Learning", "Mixture of Experts"], 2600, [2025, 2024], None),
    (12, "Priya Shah", "Assistant Professor", "Western Institute of Technology", "India",
     ["FPGA", "Reconfigurable Computing"], 210, [2025], "https://priya-shah.example.org"),
]

# (id, title, company, country, location, posted, description)
JOBS = [
    (101, "Research Intern - FPGA Prototyping", "Lakeside Research Labs", "India", "Bengaluru, India", "2026-11-25",
     "Prototype a hardware accelerator for vision models on an FPGA. Open to undergraduates in ECE or CS."),
    (102, "Research Intern - FPGA Prototyping", "Lakeside Research Labs", "India", "Bengaluru, India", "2026-11-25",
     "Prototype a hardware accelerator for vision models on an FPGA. Open to undergraduates in ECE or CS."),
    (103, "Research Intern - ML Systems", "Indus AI", "India", "Hyderabad, India", "2026-10-02",
     "Work on ML systems for serving large models: efficient deep learning, batching and memory."),
    (104, "PhD Research Intern - Computer Architecture", "Silicon Ridge", "United States", "Austin, TX", "2026-11-28",
     "Study computer architecture and memory systems for accelerators. You are currently enrolled in a PhD program."),
    (105, "Research Intern - EEG Brain-Computer Interfaces", "Nordic Compute Lab", "Sweden", "Lund, Sweden", "2026-11-10",
     "Build EEG-based brain-computer interface demos using event-related potentials. Open to international "
     "students; the internship can be done remotely."),
    (106, "Research Intern - Memory Systems", "Harbour Cloud", "United States", "Seattle, WA", "2026-09-15",
     "Evaluate CXL-attached memory systems for large-model inference."),
]

PAGES = {
    "https://ananya-rao.example.org": ("Ananya Rao (sample) | Reconfigurable Systems Lab", 200,
        "Ananya Rao (sample) leads the Reconfigurable Systems Lab, working on FPGA accelerators for vision and "
        "language models. We welcome prospective students and summer interns with an interest in digital design; "
        "write with a short note on one of our recent papers."),
    "https://elena-fischer.example.org": ("Elena Fischer (sample) group", 200,
        "Elena Fischer (sample) and her group study memory systems and RISC-V processors. Open positions: we have "
        'open positions for research interns in memory systems, starting in summer 2027. <a href="/join">Join us</a>'),
    "https://elena-fischer.example.org/join": ("Join | Elena Fischer (sample) group", 200,
        "Join the Elena Fischer (sample) group. We supervise theses for students of Alpine Technical University "
        "(sample). We do not offer internships for students from other universities."),
    "https://www.northbrook.example.org/": ("Northbrook Institute of Technology (sample)", 200,
        "Northbrook Institute of Technology (sample). News, admissions and events. We are looking for interns "
        "across departments for the campus summer programme."),
    "https://meera-pillai.example.org": ("Meera Pillai (sample)", 200,
        '<nav><a href="/">Home</a> <a href="/research">Research</a> <a href="/join">Prospective Students</a> '
        '<a href="/people">People</a> <a href="/publications">Publications</a> <a href="/teaching">Teaching</a> '
        '<a href="mailto:x@example.org">Contact</a></nav> Meera Pillai Coastal Institute'),
    "https://meera-pillai.example.org/join": ("Prospective students | Meera Pillai (sample)", 200,
        "Prospective students. Meera Pillai (sample) takes two summer interns each year to work on efficient deep "
        "learning. Write with a short note on a recent paper of ours and your CV."),
    "https://okafor-lab.example.org": ("403 Forbidden", 403, "Forbidden"),
    "https://hiro-tanaka.example.org": ("Hiro Tanaka (sample)", 200,
        "Hiro Tanaka (sample), Kansai Institute of Technology (sample). Research on cognitive neuroscience and "
        'brain-computer interfaces. <a href="/people">People</a> <a href="/teaching">Teaching</a>'),
    "https://hiro-tanaka.example.org/people": ("People | Hiro Tanaka (sample)", 200,
        "People in the Hiro Tanaka (sample) lab. Besides PhD students, the lab hosts two visiting undergraduate "
        "students from other universities each summer for EEG projects."),
}


def person(p):
    pid, name, title, employer, country, interests, cites, years, home = p
    return {"crustdata_person_id": 900000 + pid,
            "basic_profile": {"name": f"{name} (sample)", "location": {"country": country}},
            "experience": {"employment_details": {"current": [{"title": title, "name": f"{employer} (sample)"}]}},
            "research_profiles": [{
                "designation": f"{employer} (sample)", "affiliated_organisation": f"{employer} (sample)",
                "research_interests": interests, "citations_count": {"all": cites * 3, "recent": cites},
                "website": home, "profile_url": f"https://scholar.example.org/{pid}",
                "articles": [{"title": f"Sample paper {k + 1} on {interests[k % len(interests)]}",
                              "publication_year": str(y)} for k, y in enumerate(years)]}]}


def job(j):
    jid, title, company, country, loc, posted, desc = j
    return {"crustdata_job_id": 800000 + jid,
            "job_details": {"title": f"{title} (sample)", "url": f"https://jobs.example.org/{jid}"},
            "company": {"basic_info": {"name": f"{company} (sample)"}},
            "location": {"raw": loc, "country": country},
            "metadata": {"date_added": posted + "T09:00:00"}, "content": {"description": desc}}


# ---------------------------------------------------------------- scripted Claude (no model is called)
ELENA_PARAPHRASE = "The group has open intern positions in memory systems for summer 2027."  # not on the page
E = "https://elena-fischer.example.org"
OPENINGS = {   # page URL -> (about the researcher, interns, outside students, quote, conditions, reason)
    "https://ananya-rao.example.org": (True, "yes", "not_stated", "We welcome prospective students and summer "
        "interns with an interest in digital design; write with a short note on one of our recent papers.",
        "Write with a short note on one of the lab's recent papers.", "The lab invites summer interns."),
    E: (True, "yes", "not_stated", ELENA_PARAPHRASE, "", "The group lists open intern positions."),
    E + "/join": (True, "no", "no", "We do not offer internships for students from other universities.", "",
                  "Internships are only for the university's own students."),
    "https://www.northbrook.example.org/": (False, "not_stated", "not_stated", "", "",
                                            "A university home page, not about this researcher."),
    "https://meera-pillai.example.org": (True, "not_stated", "not_stated", "", "",
                                         "Only a menu link mentions prospective students."),
    "https://meera-pillai.example.org/join": (True, "yes", "not_stated", "Meera Pillai (sample) takes two summer "
        "interns each year to work on efficient deep learning.", "Send a short note on a recent paper and a CV.",
        "Her join page says she takes summer interns."),
    "https://hiro-tanaka.example.org": (True, "not_stated", "not_stated", "", "", "Research and teaching only."),
}
FIT = {"Ananya Rao": 9, "Elena Fischer": 9, "Daniel Okafor": 9, "Rohan Gupta": 8, "Laura Chen": 8,
       "Sofia Lindqvist": 3, "Vikram Menon": 7, "Hiro Tanaka": 7, "Meera Pillai": 6, "Priya Shah": 6}
AGENT = {      # researcher -> scripted turns: ("tool", input) ... and a final ("finish", input)
    "Hiro Tanaka": [("open_link", {"url": "https://hiro-tanaka.example.org/people",
                                   "why": "The People page may say whether the lab hosts students."}),
                    ("finish", {"openings_found": True, "page_url": "https://hiro-tanaka.example.org/people",
                                "quote": "the lab hosts two visiting undergraduate students from other universities "
                                         "each summer for EEG projects.",
                                "summary": "His People page says the lab hosts visiting undergraduates each summer."})],
    "Daniel Okafor": [("search_web", {"query": "Daniel Okafor Harbourview University lab",
                                      "why": "The homepage could not be read."}),
                      ("finish", {"openings_found": True, "page_url": "",
                                  "quote": "The lab takes summer interns in high-level synthesis.",
                                  "summary": "A search snippet says his lab takes summer interns; the page could not "
                                             "be opened."})],
    "Vikram Menon": [("finish", {"openings_found": True, "page_url": "https://www.northbrook.example.org/",
                                 "quote": "Vikram Menon is recruiting interns for his EEG lab.",
                                 "summary": "Claims openings, but the quote is not on the page."})],
}


def claude_answer(payload):
    """A Messages API response, scripted for the sample."""
    first = payload["messages"][0]["content"]
    who = first.split("Researcher: ", 1)[1].split(" (sample)")[0] if "Researcher: " in first else ""
    def message(content, stop):
        return 200, {}, json.dumps({"id": "msg_sample", "type": "message", "role": "assistant",
                                    "model": payload["model"], "content": content, "stop_reason": stop,
                                    "usage": {"input_tokens": len(json.dumps(payload)) // 4, "output_tokens": 60}})
    if "tools" in payload:                                    # the agent step
        turn = sum(1 for m in payload["messages"] if m["role"] == "assistant")
        script = AGENT.get(who, [("finish", {"openings_found": False, "page_url": "", "quote": "",
                                             "summary": "Nothing more worth checking."})])
        name, inp = script[min(turn, len(script) - 1)]
        return message([{"type": "tool_use", "id": f"toolu_sample_{turn}", "name": name, "input": inp}], "tool_use")
    props = payload["output_config"]["format"]["schema"]["properties"]
    if "interns" in props:                                    # a lab page: does it take interns?
        page = first.split("Page URL: ", 1)[1].split("\n", 1)[0]
        about, interns, outside, quote, cond, reason = OPENINGS.get(
            page, (True, "not_stated", "not_stated", "", "", "Nothing about interns."))
        data = {"page_is_about_researcher": about, "interns": interns, "outside_students": outside, "quote": quote,
                "conditions": cond, "reason": reason}
    else:                                                     # fit with the student's areas
        titles = [l[2:] for l in first.split("Recent paper titles:\n", 1)[1].splitlines() if l.startswith("- ")]
        about = first.split("Researcher:", 1)[1].lower()
        best = next((a for a in props["best_area"]["enum"] if a.split(" /")[0].split()[0].lower() in about), "none")
        data = {"fit": FIT.get(who, 5), "best_area": best, "key_paper": titles[0] if titles else "",
                "reason": "Recent papers are in this area (sample judgement)."}
    return message([{"type": "text", "text": json.dumps(data)}], "end_turn")


def matches(texts, keywords):
    blob = " ".join(texts).lower()
    return any(k.lower() in blob for k in keywords)


def in_region(country, cond):
    return (country == "India") == (cond["type"] == "=")


def sample_api(method, url, headers, body, timeout):
    payload = json.loads(body) if body else {}
    ep = url.split("crustdata.com")[-1]
    if ep == "/person/search":
        interests, _roles, region = payload["filters"]["conditions"]
        kws = [c["value"] for c in interests["conditions"]]
        hits = [person(p) for p in PEOPLE if matches(p[5], kws) and in_region(p[4], region)]
        hits.sort(key=lambda x: -x["research_profiles"][0]["citations_count"]["recent"])
        return 200, {"x-credits-used": str(round(0.6 * len(hits), 2))}, json.dumps({"profiles": hits})
    if ep == "/job/search":
        _title, desc, _since, region = payload["filters"]["conditions"]
        kws = [c["value"] for c in desc["conditions"]]
        hits = [job(j) for j in JOBS if matches([j[6]], kws) and in_region(j[3], region)]
        return 200, {"x-credits-used": str(round(0.03 * len(hits), 2))}, json.dumps({"job_listings": hits})
    if url.startswith("https://api.anthropic.com/v1/messages"):
        return claude_answer(payload)
    if ep == "/web/search/live":
        return 200, {"x-credits-used": "1"}, json.dumps({"results": [
            {"position": 1, "title": "Harbourview FPGA Lab (sample)", "source": "web",
             "snippet": "Daniel Okafor (sample) leads the Harbourview FPGA Lab. The lab takes summer interns in "
                        "high-level synthesis.",
             "url": "https://www.google.com/goto?url=sample"}]})
    if ep == "/web/enrich/live":
        u = payload["urls"][0]
        title, status, text = PAGES.get(u, ("Not found", 404, ""))
        return 200, {"x-credits-used": "1"}, json.dumps([{"success": True, "url": u, "title": title,
                                                          "http_status": status, "content": text}])
    return 404, {}, "{}"


def main():
    cfg = load_config()
    cfg["as_of"] = AS_OF
    if SAMPLE.exists():
        shutil.rmtree(SAMPLE)
    SAMPLE.mkdir(parents=True)
    (SAMPLE / "RECORDED_ON").write_text(AS_OF)
    (SAMPLE / "README.md").write_text("Fictional sample answers for `python -m scout demo` and the tests. Every person, "
                                      "institution, company and posting is invented. Generated by "
                                      "scripts/make_sample.py.\n")
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "sample.db")
        store.start_run("sample", {})
        transport = recording_transport(inner=sample_api, keep_from_year=cfg["researchers"]["recent_year"], folder=SAMPLE)
        r = Scout(store, cfg, "sample", transport=transport, sleep=lambda s: None, log=lambda m: None,
                  use_llm=True).run(cfg["profile"]["areas"], cfg["regions"]["search"])
        store.db.close()
    print(f"{len(list(SAMPLE.glob('*.json')))} sample answers written to {SAMPLE.relative_to(ROOT)}: "
          f"{len(r['researchers'])} researchers, {len(r['dropped'])} dropped, {len(r['postings'])} postings")


if __name__ == "__main__":
    main()
