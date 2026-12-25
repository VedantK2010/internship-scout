# Internship Scout

**Find research internships that fit what you actually work on.** Give it your research areas; it finds
professors and industry researchers who work in them (in India and abroad), checks that they are active,
reads their lab pages to see whether **an undergraduate from another institute could intern there**, and
finds recent research-intern postings you are eligible for. People already in your own tracker sheet are
skipped. Everything is ranked with the reasons shown, and every claim links to the record it came from.

With an Anthropic API key, Claude (Haiku 5.5) is used in three places where the rules are weak: reading lab
pages for internships, judging how well a researcher's recent papers fit your areas, and one small agent step
that looks a little further when the evidence for a researcher is thin. Code checks everything Claude says
that can be checked, and without a key the scout runs on rules alone.

Output of the built-in sample (every person and posting in it is fictional):

```
8 researchers, 3 postings (2 set aside), 4 dropped (2 not supervisors, 1 low fit, 1 dead homepage)
Claude: fit judged for 10, 6 lab pages read by Claude (1 answers discarded: quote not on the page),
        agent step for 5 researchers (1 openings found, 1 unconfirmed hints)

Top researchers (Claude fit /10, rule score):
   1.  9/10 100  Ananya Rao (sample)      Deccan Institute of Science (sample)  India          FPGA, Computer architecture  [takes interns]
   2.  9/10  65  Daniel Okafor (sample)   Harbourview University (sample)       United States  FPGA / hardware accelerators  [hint]
   ...
   8.  9/10  60  Elena Fischer (sample)   Alpine Technical University (sample)  Switzerland    Computer architecture / RISC-V  [no interns]
```

Scores measure **fit with your interests and evidence of activity**, not the quality of anyone's work. The
Claude fit score is a judgement, shown next to the rule score so the two can be compared; it is never
presented as a fact.

**First real run** (4 areas, India and abroad, 3 Dec 2026): 191 researchers and 65 research-intern postings
for 141 Crustdata credits. **After the rework** (25 Dec 2026, with Claude and my tracker): 67 researchers
worth a look and 4 postings I can actually apply to, for 132 credits and $0.04 of Claude.

## Quickstart

**Try it with no API key.** Demo mode runs the whole scout on a small **fictional sample**: invented
researchers, labs and postings that cover every case it handles: a lab that takes summer interns, a lab
whose homepage sounds welcoming but whose join page says it takes no interns from other universities, a
university page that does not count, a menu-only page, a blocked page, a dead homepage, a student who is
dropped, a posting listed on two job boards, a PhD-only posting, and a posting abroad that is not open to
international students. Claude's answers in the sample are scripted, not generated, and include a
paraphrased quote that the verbatim check throws out and an agent step that follows a "People" link to a
page saying the lab hosts visiting undergraduates:

```bash
git clone https://github.com/VedantK2010/internship-scout.git && cd internship-scout
python -m scout demo          # a few seconds; writes reports/demo_*.md and two CSV files
```

**Live**, with a [Crustdata](https://crustdata.com) API key:

```bash
cp .env.example .env                                   # add CRUSTDATA_API_KEY (and ANTHROPIC_API_KEY for Claude)
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # only needed for Claude; then use .venv/bin/python
python -m scout areas                                  # the research areas in config.toml
python -m scout run                                    # all areas, India and abroad (~130-140 credits, plus ~$0.04 of Claude)
python -m scout run --areas fpga,eeg --regions India   # a narrower run
python -m scout run --no-claude                        # rules only, even with an Anthropic key
python -m scout run --tracker ~/my_tracker.xlsx        # skip people already in your tracker (or SCOUT_TRACKER in .env)
python -m scout run --record                           # also keep the answers in recordings/ (local only)
python -m scout demo --recorded                        # replay that recorded run later, with no key
python -m scout ledger RUN_ID                          # every call, its cost (credits, or tokens and $), agent choices
python -m scout labels --join-pages                    # build the labelling sheet (labels/, local only)
python -m scout eval                                   # precision and recall: rules vs Claude
python -m unittest discover -s tests                   # offline tests
```

Python 3.11+. The scout itself uses only the standard library; the `anthropic` package (in
`requirements.txt`) is needed only for live Claude calls. Demo mode and the tests need no keys and no
packages. Change the areas, keywords, regions, budgets and Claude model in `config.toml`.

## What you get

- **`reports/RUN.md`**: a ranked table of researchers and postings, then the top 20 of each in detail: why
  each one ranks where it does, their recent papers, what their lab pages say about interns (quoted, with
  any conditions such as duration or how to apply), and every fact with its source. At the end: postings set
  aside and researchers dropped, each with the reason (already in your tracker, low fit, dead homepage, not
  a supervisor).
- **`reports/RUN_researchers.csv`** and **`RUN_postings.csv`**: the same lists, ready for a tracker sheet.

## How it works

| Step | Source | What it does |
|---|---|---|
| Researchers | Crustdata People Search on research-profile fields | One search per (area, region) on listed research interests, most-cited first, limited to people whose **current title can supervise research** (professor, faculty, research scientist, ...). Students and non-research roles are dropped, with the reason listed. |
| Activity | The same research profiles | Recent citations and papers since 2024, each cited by title and year. |
| Fit | Claude, from listed interests and recent paper titles | A 0–10 fit score with your areas and a one-line reason, next to the rule score. The "most relevant paper" it names must be one of the titles it was given. |
| Your tracker | Your own .xlsx or .csv | Anyone named in it (first and last name in the same cell) is dropped before any page is read, so you are not sent back to people you have already emailed or set aside. |
| Lab pages | Crustdata Web Fetch, then Claude | The top faculty's homepages are read, and the "Join us / Open positions / Opportunities" page they link to. The question is narrow: **does this page say the lab takes undergraduate, visiting or summer interns, and can students from other universities apply?** Recruiting only PhD students or postdocs does not count, and a page that rules interns out (no internships for students from abroad, a minimum stay of a year) wins over one that sounds welcoming; such labs are ranked last. Claude quotes the sentence and lists any conditions. **Code checks that the quote really is in the page text and reads like a sentence**; if not, Claude's answer is discarded and the rules decide. Without a key, the rules decide: an internship phrase, or a phrase that rules interns out, on a page that names the researcher. Researchers whose homepage is dead (404, sign-in wall) and for whom nothing else was found are dropped. |
| Agent step | Claude with two tools: open a link, search the web | For top faculty with no openings found (no lab page, unreadable page, or nothing on it), Claude picks up to 3 lookups: open a link that appears on a page already seen for that researcher, or run one more web search (titles and snippets only). Every choice is logged with its reason and outcome. An openings claim counts only if its quote is on a page that was fetched; a quote found only in a search snippet is shown as an unconfirmed hint. |
| Postings | Crustdata Job Search | "Research intern" postings since September whose description names an area keyword. The same posting on several job boards is merged. **PhD-only postings are set aside, and so are postings abroad unless they are remote or say they are open to international students** (most need local enrolment or a work permit). Set-aside postings are still listed, with the reason. |
| Ranking | Claude fit, then rules | With Claude: researchers it scores below 4/10 are dropped (wrong field, keyword overlap only), the rest ranked by Claude fit, ties broken by rule score. Rule points for areas matched, interest keywords, recent citations, recent papers, role and openings; for postings, keywords, areas and how recent. Each point is shown with its reason. |

Every outside call, Claude included, goes through one client that retries, caches answers for 7 days (a
re-run is free), enforces a limit per run (Crustdata credits, and a separate dollar limit for Claude), and
logs the cost of each call in the same ledger: credits for Crustdata, tokens and dollars for Claude. A search
that times out is reported as **not checked**, never as "nothing found"; if Claude is down or over budget,
the rules take over.

**Model and cost.** Claude Haiku 5.5 ($0.10 per million input tokens, $0.50 per million output), with low
effort. It is cheap enough to read hundreds of pages: a first run on one area in India (25 researchers, 48
Claude calls) cost **$0.025** of Claude and 35 Crustdata credits; a re-run, mostly from the cache, under a
cent. The agent loop runs locally on the Messages API rather than as a hosted agent, so its calls go
through the same cache, budgets, ledger and recordings as everything else, and replay offline.

## How good is Claude at spotting internships?

To measure rather than guess, `python -m scout labels --join-pages` builds a sheet of real lab pages from
your past runs in `labels/`: about 50 homepages plus the join / positions pages they link to, each with the
exact text the scout saw, to be labelled `takes_interns`: yes / no / unsure (see `labels/HOW_TO_LABEL.md`).
`python -m scout eval` then reports precision and recall for the rules, for Claude alone, and for the scout
(Claude with the rule fallback), and how many Claude quotes were thrown out. The per-page disagreements go to
`labels/eval_report.md`. The sheet names real people, so `labels/` stays local and out of git.

**The labels were not made by hand.** I asked Claude Opus 5.5 to label the pages rather than do it myself.
It read keyword passages from every page and the full text of the borderline ones, and fixed each set of
labels before the rules or Haiku were run on them. A larger model from the same family may share Haiku's
blind spots, so agreement here can overstate how good Haiku is; checking the labels by hand would make these
results stronger.

### Round 1: the wrong question

The first version asked whether a page **invites students at all**. On 49 homepages (6 yes), Claude matched
every label (precision and recall 100%), while the rules found 2 of 6 with 2 false alarms. That looked
like a clear win, but it answered the wrong question. I gave the resulting leads to a separate Claude chat,
which opened every link: of the 6 pages that "invite students", **only one would take an undergraduate
intern from another institute**. The rest wanted PhD students or postdocs, and one lab's join page said "We
currently do not offer internships for students from abroad", which the scout never read because it only
read homepages. I opened three of the pages it cited myself, and all three claims held. The review also
found that 24 of 70 suggested researchers were people I had already emailed or set aside, and that most
postings were PhD-only or US-only.

### Round 2: "could an outside undergraduate intern here?"

So the question, the pages read (join pages too) and the filters changed (see How it works), and the
pages were relabelled: 63 pages (50 homepages, 13 join pages), 1 unsure, so 62 scored, of which **1** says
an outside undergraduate can intern there. Two more rule interns out explicitly.

```
                                   first run                    after two fixes
                              precision recall  TP FP FN TN   precision recall  TP FP FN TN
Rules (phrases)                     0%     0%    0  2  1 59         0%     0%    0  1  1 60
Claude alone (claude-haiku-5-5)    50%   100%    1  1  0 60       100%   100%    1  0  0 61
Claude + rule fallback             50%   100%    1  1  0 60       100%   100%    1  0  0 61

Claude quotes thrown out: 0 of 62 (first run), 1 of 62 (after the fixes)
Claude cost: 62 calls, about 500,000 tokens in, $0.053 per evaluation run
```

- **Where Claude was wrong.** On a lab's People page it quoted a list of current interns' names
  (a heading followed by a name and "Intern") as evidence that the lab takes interns. Telling it in the prompt that
  a list of names is not an offer did not help. A check in code did: a quote must read like a sentence (it
  must contain ordinary lower-case words), or Claude's answer is discarded. **Both fixes were made after
  seeing this error, on the same pages, so the second table is not an independent test.** In a full run
  the same lab's Opportunities page ("Interns (Min 1 year)", no short-term internships) would have overridden
  the mistake anyway.
- **Pages that say no.** Claude marked both explicit refusals as ruled out, quoting "We currently do not
  offer internships for students from abroad" and "Interns (Min 1 year)" with the conditions. These are
  not scored separately.
- **Where the rules failed.** They found nothing: the one real offer is worded "research with me at any
  level ... internship", which no phrase covers, and they flagged a department page.
- **What this set can and cannot show.** One positive in 62 pages says nothing about recall: a 1 of 1
  could be luck. What it does show is false alarms: Claude called one page of 61 an internship when it was
  not, and none after the fixes. It also shows how rare real offers are: **1 page in 62**. Most lab pages
  say nothing about undergraduate interns, so for most researchers a short, specific email is still the
  way in.

### What a full live run does now

All four areas, India and abroad, with my tracker, on 25 Dec 2026: **132 Crustdata credits and $0.037 of
Claude** (159 calls), about 15 minutes.

```
67 researchers, 4 postings (67 set aside), 129 dropped
   (4 not supervisors, 54 already in my tracker, 70 low fit, 1 dead homepage)
```

- **The tracker removed 54 people** I had already emailed or set aside, before any page was fetched.
- **Fit removed 70 more**, scored 0–3 with reasons such as "recent titles are agriculture, packaging and
  case reports" or "MRI neuroimaging, not EEG". In the run before this rework, people like these filled
  much of the list (CERN particle physicists matched on "FPGA", for example).
- **Postings: 4 left of 71.** 42 were PhD-only and 25 were abroad without saying they take international
  students. The 4 include the IBM Research intern role in Bengaluru, the one posting the manual review
  found worth applying to. One is a Meta internship in Zürich that the job data marks as remote; it is
  probably not for undergraduates, and the filter cannot tell.
- **Lab pages: no confirmed internship.** Of the 10 faculty pages read, none said the lab takes outside
  undergraduate interns. Several said why not in so many words: only MS/PhD recruiting, project students
  only from the lab's own university, PhD positions only. The agent step ran for 6 researchers and found
  only one unconfirmed hint, from a search snippet about a US-only undergraduate programme, which is no use
  to a student in India.

**So what does it do for me?** It turns a few hundred names into about 70 that fit, are not already in my
tracker, and are not obviously out of reach, each with recent papers and a reason. It says honestly
that almost none of them advertise internships, so the next step is still a short, specific email. It no
longer sends me back to people I have contacted, to dead pages, or to PhD-only postings. It is a
shortlist tool, not an internship finder.

### Earlier live runs (before the rework)

- **Fit.** Claude separated EEG work from keyword overlap that the rules cannot: researchers whose recent
  papers are on EEG and brain-computer interfaces got 7–9, while a neuroradiologist and a cellular
  neuron-modelling researcher, both with a rule score of 65 from matching interest keywords, got 2.
- **Agent step.** It ran for 6 researchers per run and found **no confirmed openings**. Its choices were
  sensible (searching for a lab after a 404, opening a department's internships page), but most lab sites
  it learned about came from search results, whose links cannot be opened. Twice the checks mattered: once
  it tried to open a link that was not on any page it had seen (refused), and once it claimed openings
  with a quote that was not on any page it had read (rejected). That is why snippet-only quotes are now
  kept as unconfirmed hints rather than counted.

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
- **Measure the question you actually have.** An evaluation can be perfect and still useless: "does this
  page invite students?" scored 100%, but for an undergraduate it found one usable lab in six. Having
  another chat check every lead by hand, link by link, was what exposed it.
- **The homepage is not the whole story.** A lab's own join page can say the opposite of its homepage, so
  the scout now reads both and lets the stricter one win.
- **The same posting appears on several job boards** with different IDs, so postings are merged on title and company.
- **One research profile listed 2,112 papers.** Recordings keep only the recent ones the scout uses, which
  cut the recorded data from 13 MB to 3 MB without changing any result.

## Privacy

Only public research and professional profiles and public job postings are used. No email addresses or
phone numbers are collected: you reach a researcher through their homepage. Claude is told not to include
contact details, and any email address or phone number in its text is removed before it reaches a report.
Page text sent to Claude goes to Anthropic's API under your key.

Nothing about real people is in this repository. The demo and tests use a fictional sample
(`tests/fixtures/sample/`, made by `scripts/make_sample.py`, with scripted Claude answers). Your own
reports, recorded answers (`recordings/`), labelling sheet (`labels/`) and database stay on your machine and
are kept out of git.

## Author

[Vedant Kabra](https://github.com/VedantK2010)
