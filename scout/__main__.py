"""Command line.

  python -m scout run                      # all areas, India and abroad (live; needs CRUSTDATA_API_KEY)
  python -m scout run --areas fpga,neuro --regions India
  python -m scout run --record             # also save every real answer for demo mode and tests
  python -m scout demo                     # a fictional sample run: no API key needed
  python -m scout demo --recorded          # replay your own recorded live run (recordings/, local only)
  python -m scout run --no-claude          # rules only, even when ANTHROPIC_API_KEY is set
  python -m scout ledger RUN_ID            # every call with its credits or Claude tokens and dollars, and agent choices
  python -m scout areas                    # the areas configured in config.toml
  python -m scout labels                   # build the hand-labelling sheet of real lab pages (labels/, local only)
  python -m scout eval                     # precision and recall of openings detection on your labels
"""
import argparse
import os
import sys
from datetime import date, datetime

from .config import ROOT, load_config, load_env
from .report import summary, write_reports
from .scout import Scout
from .store import Store


def claude_ready(no_claude: bool) -> bool:
    """Claude is used when there is a key and the anthropic package is installed; otherwise the rules."""
    if no_claude or not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        print("ANTHROPIC_API_KEY is set but the anthropic package is missing (pip install -r requirements.txt); "
              "using the rules only.", file=sys.stderr)
        return False
    return True


def main(argv=None):
    load_env()
    cfg = load_config()
    ap = argparse.ArgumentParser(prog="scout")
    ap.add_argument("--db", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--areas", help="comma-separated area keys from config.toml (default: all)")
    r.add_argument("--regions", help="comma-separated: India,abroad (default: config)")
    r.add_argument("--record", action="store_true", help="save every real answer for demo mode and tests")
    r.add_argument("--no-claude", action="store_true", help="rules only, even with ANTHROPIC_API_KEY set")
    r.add_argument("--tracker", help="your tracker sheet (.xlsx or .csv); people in it are skipped "
                                     "(default: SCOUT_TRACKER in .env)")
    dm = sub.add_parser("demo")
    dm.add_argument("--recorded", action="store_true", help="replay your own recorded live run instead of the sample")
    lg = sub.add_parser("ledger")
    lg.add_argument("run_id")
    sub.add_parser("areas")
    lb = sub.add_parser("labels", help="build the hand-labelling sheet of real lab pages (labels/, local only)")
    lb.add_argument("--target", type=int, default=50, help="how many readable pages to collect")
    lb.add_argument("--max-fetch", type=int, default=40, help="most new pages to fetch (1 credit each)")
    lb.add_argument("--join-pages", action="store_true",
                    help="also add the join / positions page each homepage links to (1 credit each)")
    ev = sub.add_parser("eval", help="precision and recall of openings detection on labels/pages.csv")
    ev.add_argument("--no-claude", action="store_true", help="score the rules only")
    args = ap.parse_args(argv)

    areas_all = cfg["profile"]["areas"]
    if args.cmd == "labels":
        from .labels import SHEET, build_sheet
        if not os.environ.get("CRUSTDATA_API_KEY"):
            print("CRUSTDATA_API_KEY is not set: using only pages your past runs already fetched.", file=sys.stderr)
            args.max_fetch = 0
        s = build_sheet(Store(args.db), cfg, target=args.target, max_fetch=args.max_fetch,
                        log=lambda m: print(m, file=sys.stderr))
        if args.join_pages and os.environ.get("CRUSTDATA_API_KEY"):
            from .labels import add_join_pages
            j = add_join_pages(Store(args.db), cfg, log=lambda m: print(m, file=sys.stderr))
            print(f"Added {j['added']} join / positions pages ({j['fetched']} fetched).")
            s["pages"] = j["pages"]
        print(f"{s['pages']} pages in {SHEET.relative_to(ROOT)} ({s['from_past_runs']} from past runs, "
              f"{s['fetched']} new fetches); {s['labelled']} labelled so far. How to label: labels/HOW_TO_LABEL.md")
        return
    if args.cmd == "eval":
        from .evaluate import evaluate, summary_lines
        use = claude_ready(args.no_claude)
        if not use:
            print("Scoring the rules only (no Claude key, or --no-claude).", file=sys.stderr)
        out = evaluate(Store(args.db), cfg, use, log=lambda m: print(m, file=sys.stderr))
        print("\n".join(summary_lines(out)) + "\n\nPer-page details: labels/eval_report.md")
        return
    if args.cmd == "areas":
        for k, a in areas_all.items():
            print(f"{k:<14} {a['label']:<52} {', '.join(a['keywords'])}")
        return
    if args.cmd == "ledger":
        store = Store(args.db)
        credits = usd = 0.0
        for c in store.ledger(args.run_id):
            credits += c["credits"]
            usd += c["usd"]
            cost = (f"{c['tokens_in']:>6} in {c['tokens_out']:>5} out ${c['usd']:.5f}" if c["endpoint"] == "/v1/messages"
                    else f"{c['credits']:>6} credits")
            print(f"#{c['id']:<4} {c['endpoint']:<18} {c['status']:<14} {cost:<32} {c['attempts']} try  "
                  f"{c['retrieved_at']}  {c['error'] or ''}")
        print(f"total {round(credits, 2)} Crustdata credits, ${usd:.4f} Claude")
        steps = store.steps(args.run_id)
        if steps:
            print("\nAgent choices:")
            for st in steps:
                print(f"  {st['subject']:<22} step {st['step']}  {st['tool']:<11} {st['input_json'][:70]}\n"
                      f"      why: {st['why'] or '-'}\n      outcome: {st['outcome']}")
        return

    from . import replay
    tracker = []
    if args.cmd == "demo":
        folder = replay.RECORDINGS if args.recorded else replay.SAMPLE
        when = replay.recorded_on(folder)
        if not when:
            sys.exit("No recorded run yet: run `python -m scout run --record` once with an API key."
                     if args.recorded else "The sample is missing: run `python scripts/make_sample.py`.")
        cfg["as_of"], cfg["demo"] = when, True
        cfg["limits"]["cache_days"] = 0      # replaying is free; the cache could hold answers from an older sample
        use_claude = True        # replays Claude's recorded answers; one that was not recorded falls back to the rules
        transport, store = replay.replay_from(folder), Store(args.db or ROOT / "data" / "demo.db")
        areas, regions = areas_all, cfg["regions"]["search"]
        what = f"your live run recorded on {when}" if args.recorded else "a FICTIONAL SAMPLE (invented people and postings)"
        print(f"DEMO MODE: replaying {what}; no API key or network used.", file=sys.stderr)
    else:
        if not os.environ.get("CRUSTDATA_API_KEY"):
            sys.exit("CRUSTDATA_API_KEY is not set (copy .env.example to .env), or try: python -m scout demo")
        keys = args.areas.split(",") if args.areas else list(areas_all)
        unknown = [k for k in keys if k not in areas_all]
        if unknown:
            sys.exit(f"unknown area(s): {', '.join(unknown)}. Known: {', '.join(areas_all)}")
        areas = {k: areas_all[k] for k in keys}
        regions = args.regions.split(",") if args.regions else cfg["regions"]["search"]
        use_claude = claude_ready(args.no_claude)
        tracker_path = args.tracker or os.environ.get("SCOUT_TRACKER", "")
        if tracker_path:
            from .tracker import load_cells
            tracker = load_cells(tracker_path)
            print(f"Tracker: {len(tracker)} cells read from {tracker_path}" if tracker else
                  f"Tracker: {tracker_path} not found or empty; nobody is skipped", file=sys.stderr)
        print(f"Claude: {'on (' + cfg['llm']['model'] + ')' if use_claude else 'off, using the rules'}", file=sys.stderr)
        store = Store(args.db)
        transport = (replay.recording_transport(keep_from_year=cfg["researchers"]["recent_year"])
                     if args.record else None)
        if args.record:
            replay.RECORDINGS.mkdir(parents=True, exist_ok=True)
            (replay.RECORDINGS / "RECORDED_ON").write_text(date.today().isoformat())

    run_id = ("demo_" if args.cmd == "demo" else "run_") + datetime.now().strftime("%Y%m%d_%H%M%S")
    store.start_run(run_id, {"areas": list(areas), "regions": regions})
    scout = Scout(store, cfg, run_id, **({"transport": transport} if transport else {}),
                  log=lambda m: print(m, file=sys.stderr), use_llm=use_claude, tracker=tracker)
    result = scout.run(areas, regions)
    store.finish_run(run_id)
    files = write_reports(store, result, cfg)
    print(summary(result))
    print(f"\nReport: {files['markdown']}\nCSV:    {files['researchers_csv']}\n        {files['postings_csv']}")


if __name__ == "__main__":
    main()
