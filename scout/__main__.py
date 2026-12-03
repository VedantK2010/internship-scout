"""Command line.

  python -m scout run                      # all areas, India and abroad (live; needs CRUSTDATA_API_KEY)
  python -m scout run --areas fpga,neuro --regions India
  python -m scout run --record             # also save every real answer for demo mode and tests
  python -m scout demo                     # a fictional sample run: no API key needed
  python -m scout demo --recorded          # replay your own recorded live run (recordings/, local only)
  python -m scout ledger RUN_ID            # every call, status and credits
  python -m scout areas                    # the areas configured in config.toml
"""
import argparse
import os
import sys
from datetime import date, datetime

from .config import ROOT, load_config, load_env
from .report import summary, write_reports
from .scout import Scout
from .store import Store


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
    dm = sub.add_parser("demo")
    dm.add_argument("--recorded", action="store_true", help="replay your own recorded live run instead of the sample")
    lg = sub.add_parser("ledger")
    lg.add_argument("run_id")
    sub.add_parser("areas")
    args = ap.parse_args(argv)

    areas_all = cfg["profile"]["areas"]
    if args.cmd == "areas":
        for k, a in areas_all.items():
            print(f"{k:<14} {a['label']:<52} {', '.join(a['keywords'])}")
        return
    if args.cmd == "ledger":
        store = Store(args.db)
        total = 0.0
        for c in store.ledger(args.run_id):
            total += c["credits"]
            print(f"#{c['id']:<4} {c['endpoint']:<18} {c['status']:<14} {c['credits']:>6} cr  {c['attempts']} try  "
                  f"{c['retrieved_at']}  {c['error'] or ''}")
        print(f"total {round(total, 2)} credits")
        return

    from . import replay
    if args.cmd == "demo":
        folder = replay.RECORDINGS if args.recorded else replay.SAMPLE
        when = replay.recorded_on(folder)
        if not when:
            sys.exit("No recorded run yet: run `python -m scout run --record` once with an API key."
                     if args.recorded else "The sample is missing: run `python scripts/make_sample.py`.")
        cfg["as_of"], cfg["demo"] = when, True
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
        store = Store(args.db)
        transport = (replay.recording_transport(keep_from_year=cfg["researchers"]["recent_year"])
                     if args.record else None)
        if args.record:
            replay.RECORDINGS.mkdir(parents=True, exist_ok=True)
            (replay.RECORDINGS / "RECORDED_ON").write_text(date.today().isoformat())

    run_id = ("demo_" if args.cmd == "demo" else "run_") + datetime.now().strftime("%Y%m%d_%H%M%S")
    store.start_run(run_id, {"areas": list(areas), "regions": regions})
    scout = Scout(store, cfg, run_id, **({"transport": transport} if transport else {}),
                  log=lambda m: print(m, file=sys.stderr))
    result = scout.run(areas, regions)
    store.finish_run(run_id)
    files = write_reports(store, result, cfg)
    print(summary(result))
    print(f"\nReport: {files['markdown']}\nCSV:    {files['researchers_csv']}\n        {files['postings_csv']}")


if __name__ == "__main__":
    main()
