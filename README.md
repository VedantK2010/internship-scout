# Internship Scout

**Find research internships that fit what you actually work on.** Give it your research areas; it finds
professors and industry researchers who work in them (in India and abroad), checks that they are active,
reads their lab pages for openings, and finds recent research-intern postings at companies. Everything is
ranked with the reasons shown, and every claim links to the record it came from.

Output of the built-in sample (every person and posting in it is fictional):

```
9 researchers, 5 postings, 2 dropped

Top researchers:
   1. 100  Ananya Rao (sample)      Deccan Institute of Science (sample)    India        FPGA, Computer architecture  [openings]
   2.  90  Elena Fischer (sample)   Alpine Technical University (sample)    Switzerland  Computer architecture / RISC-V  [openings]
   3.  90  Rohan Gupta (sample)     Lakeside Research Labs (sample)         India        Computer architecture, ML systems
Top postings:
   1.  80  Research Intern - EEG Brain-Computer Interfaces (sample)  Nordic Compute Lab (sample)      2026-11-10
   2.  65  Research Intern - FPGA Prototyping (sample)               Lakeside Research Labs (sample)  2026-11-25
```

Scores measure **fit with your interests and evidence of activity**, not the quality of anyone's work.

**First real run** (4 areas, India and abroad, 3 Dec 2026): 191 researchers and 65 research-intern postings
for 141 Crustdata credits, in about 8 minutes.

## Quickstart

**Try it with no API key.** Demo mode runs the whole scout on a small **fictional sample**: invented
researchers, labs and postings that cover every case it handles (a lab page inviting students, a university
page that does not count, a menu-only page, a blocked page, a student who is dropped, a posting listed on two
job boards, a PhD-only posting):

```bash
git clone https://github.com/VedantK2010/internship-scout.git && cd internship-scout
python -m scout demo          # a few seconds; writes reports/demo_*.md and two CSV files
```

**Live**, with a [Crustdata](https://crustdata.com) API key:

```bash
cp .env.example .env                                   # add CRUSTDATA_API_KEY
python -m scout areas                                  # the research areas in config.toml
python -m scout run                                    # all areas, India and abroad (~140 credits)
python -m scout run --areas fpga,eeg --regions India   # a narrower run
python -m scout run --record                           # also keep the answers in recordings/ (local only)
python -m scout demo --recorded                        # replay that recorded run later, with no key
python -m scout ledger RUN_ID                          # every call, its status and cost
python -m unittest discover -s tests                   # offline tests
```

Python 3.11+, standard library only. Change the areas, keywords, regions and budget in `config.toml`.

## What you get

- **`reports/RUN.md`**: a ranked table of researchers and postings, then the top 20 of each in detail: why
  each one ranks where it does, their recent papers, any openings passage quoted from their lab page, and
  every fact with its source (field or verbatim passage, and when it was retrieved).
- **`reports/RUN_researchers.csv`** and **`RUN_postings.csv`**: the same lists, ready for a tracker sheet.

## How it works

| Step | Source | What it does |
|---|---|---|
| Researchers | Crustdata People Search on research-profile fields | One search per (area, region) on listed research interests, most-cited first, limited to people whose **current title can supervise research** (professor, faculty, research scientist, ...). Students and non-research roles are dropped, with the reason listed. |
| Activity | The same research profiles | Recent citations and papers since 2024, each cited by title and year. |
| Lab pages | Crustdata Web Fetch | The top faculty's homepages are read for an openings passage ("prospective students", "open positions", ...). It only counts if the page names the researcher and the passage reads like a sentence, not a menu. |
| Postings | Crustdata Job Search | "Research intern" postings since September whose description names an area keyword. The same posting on several job boards is merged; "PhD" in the title or "currently enrolled in a PhD" in the text is flagged. |
| Ranking | Rules | Points for areas matched, interest keywords, recent citations, recent papers, role and openings; for postings, keywords, areas and how recent. Each point is shown with its reason. |

Every outside call goes through one client that retries, caches answers for 7 days (a re-run is free),
enforces a credit limit per run, and logs the cost of each call. A search that times out is reported as
**not checked**, never as "nothing found".

## What real data taught me

- **Two of the obvious sources did not work.** Crustdata's academic paper search was disabled, and its
  author search returned nothing, even for a famous name. Searching people on their *research-profile*
  fields (interests, citations, recent papers) turned out to be better anyway.
- **The default order hides the leading researchers.** Without sorting, the first 25 FPGA researchers in
  India included no IIT or IISc faculty. Sorting by recent citations brought in IIT Madras, IIT Indore and IISc.
- **"Openings" is easy to fake-detect.** The first version flagged a university officials page ("join our
  vibrant…"), a college navigation menu with an "Internship" link, and an award called the "Summer Research
  Fellowship". Now the page must name the researcher, the passage must read like a sentence, and ambiguous
  phrases are not used.
- **The same posting appears on several job boards** with different IDs, so postings are merged on title and company.
- **One research profile listed 2,112 papers.** Recordings keep only the recent ones the scout uses, which
  cut the recorded data from 13 MB to 3 MB without changing any result.

## Privacy

Only public research and professional profiles and public job postings are used. No email addresses or
phone numbers are collected: you reach a researcher through their homepage.

Nothing about real people is in this repository. The demo and tests use a fictional sample
(`tests/fixtures/sample/`, made by `scripts/make_sample.py`). Your own reports, recorded answers
(`recordings/`) and database stay on your machine and are kept out of git.

## Author

[Vedant Kabra](https://github.com/VedantK2010)
