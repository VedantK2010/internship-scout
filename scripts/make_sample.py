"""Generate the FICTIONAL sample used by `python -m scout demo` and the tests.

Every person, institution, company and posting below is invented and marked "(sample)"; lab pages live on
example.org. The scout itself is run against these answers, and each request it makes is recorded into
tests/fixtures/sample/, so the sample always matches what the code asks for. Re-run after changing queries:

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
     ["Neuromorphic Computing", "Spiking Neural Networks", "VLSI"], 980, [2025, 2024], "https://www.northbrook.example.org/"),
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
     ["Neuromorphic Engineering", "Computational Neuroscience"], 300, [2024], None),
    (10, "Hiro Tanaka", "Professor", "Kansai Institute of Technology", "Japan",
     ["Spiking Neural Networks", "Brain-Computer Interface"], 1500, [2023], "https://hiro-tanaka.example.org"),
    (11, "Laura Chen", "Associate Professor", "Harbourview University", "United States",
     ["ML Systems", "Systems for Machine Learning", "Mixture of Experts"], 2600, [2025, 2024], None),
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
    (105, "Research Intern - Neuromorphic Computing", "Nordic Compute Lab", "Sweden", "Lund, Sweden", "2026-11-10",
     "Build neuromorphic computing demos with spiking neural networks on event cameras."),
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
        "open positions for research interns in memory systems, starting in summer 2027."),
    "https://www.northbrook.example.org/": ("Northbrook Institute of Technology (sample)", 200,
        "Northbrook Institute of Technology (sample). News, admissions and events. We are looking for interns "
        "across departments for the campus summer programme."),
    "https://meera-pillai.example.org": ("Meera Pillai (sample)", 200,
        "Home Research Prospective Students People Publications Teaching Contact Meera Pillai Coastal Institute"),
    "https://okafor-lab.example.org": ("403 Forbidden", 403, "Forbidden"),
    "https://hiro-tanaka.example.org": ("Hiro Tanaka (sample)", 200,
        "Hiro Tanaka (sample), Kansai Institute of Technology (sample). Research on spiking neural networks and "
        "brain-computer interfaces. Publications and teaching."),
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
        r = Scout(store, cfg, "sample", transport=transport, sleep=lambda s: None, log=lambda m: None).run(
            cfg["profile"]["areas"], cfg["regions"]["search"])
        store.db.close()
    print(f"{len(list(SAMPLE.glob('*.json')))} sample answers written to {SAMPLE.relative_to(ROOT)}: "
          f"{len(r['researchers'])} researchers, {len(r['dropped'])} dropped, {len(r['postings'])} postings")


if __name__ == "__main__":
    main()
