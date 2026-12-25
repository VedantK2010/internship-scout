"""Score openings detection against your hand labels: rules vs Claude.

Reads labels/pages.csv (the takes_interns column: rows labelled yes or no; unsure and blank rows are left out)
and the page text the scout saw, then reports precision and recall for "this page says an outside undergraduate
can intern here", for:
  - the phrase rules,
  - Claude alone (an answer whose quote fails the verbatim check counts as "no"),
  - what the scout actually does: Claude, falling back to the rules when its quote fails or it is unavailable.
The per-page table goes to labels/eval_report.md (local only: it names real people).
"""
from datetime import datetime

from .labels import LABELS, load_sheet, page_text
from .scout import Scout
from .store import Store

COLUMN = "takes_interns"


def metrics(pred: list[bool], gold: list[bool]) -> dict:
    tp = sum(p and g for p, g in zip(pred, gold))
    fp = sum(p and not g for p, g in zip(pred, gold))
    fn = sum(g and not p for p, g in zip(pred, gold))
    tn = len(gold) - tp - fp - fn
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else None
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": precision, "recall": recall, "f1": f1,
            "accuracy": (tp + tn) / len(gold) if gold else None}


def _pct(x) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def evaluate(store: Store, cfg: dict, use_llm: bool, transport=None, log=print) -> dict:
    rows = [r for r in load_sheet().values() if (r.get(COLUMN) or "").strip().lower() in ("yes", "no")]
    if not rows:
        raise SystemExit(f"No labelled pages yet: fill in {COLUMN} (yes / no) in labels/pages.csv.")
    run_id = "eval_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    store.start_run(run_id, {"purpose": "openings evaluation", "pages": len(rows)})
    kw = {"transport": transport} if transport else {}
    scout = Scout(store, cfg, run_id, use_llm=use_llm, log=log, **kw)
    gold, rules, alone, scout_pred, table = [], [], [], [], []
    rejected = unavailable = truncated = 0
    for n, row in enumerate(rows, 1):
        text = page_text(row["id"])
        g = row[COLUMN].strip().lower() == "yes"
        rule_status, _ = scout.rules_openings(row["researcher"], text)
        rp = rule_status == "mentioned"
        gold.append(g)
        rules.append(rp)
        verdict, quote = "", ""
        if scout.claude:
            ans = scout.claude.openings(row["researcher"], row.get("institution") or "", row["url"],
                                        row.get("title") or "", text)
            verdict, quote = ans["verdict"], ans["quote"]
            rejected += verdict == "rejected"
            unavailable += verdict == "unavailable"
            truncated += bool(ans["truncated"])
            alone.append(verdict == "yes")
            scout_pred.append(verdict == "yes" if verdict in ("yes", "ruled_out", "no", "not_about") else rp)
            log(f"  {n:>2}/{len(rows)}  label {'yes' if g else 'no ':<3}  rules {'yes' if rp else 'no ':<3}  "
                f"Claude {verdict}")
        table.append((row, g, rp, verdict, quote))
    out = {"run_id": run_id, "pages": len(rows), "positives": sum(gold), "rules": metrics(rules, gold)}
    if scout.claude:
        out.update(claude_alone=metrics(alone, gold), scout=metrics(scout_pred, gold), rejected=rejected,
                   unavailable=unavailable, truncated=truncated, cost=store.claude_totals(run_id),
                   model=cfg["llm"]["model"])
    _write_report(out, table)
    return out


def summary_lines(out: dict) -> list[str]:
    L = [f"{out['pages']} labelled pages, {out['positives']} say an outside undergraduate can intern there.", "",
         f"{'':<36}{'precision':>10}{'recall':>8}{'F1':>6}   TP FP FN TN"]
    named = [("Rules (phrases + page names you)", out["rules"])]
    if "claude_alone" in out:
        named += [(f"Claude alone ({out['model']})", out["claude_alone"]),
                  ("Claude + rule fallback (the scout)", out["scout"])]
    for name, m in named:
        L.append(f"{name:<36}{_pct(m['precision']):>10}{_pct(m['recall']):>8}{_pct(m['f1']):>6}   "
                 f"{m['tp']:>2} {m['fp']:>2} {m['fn']:>2} {m['tn']:>2}")
    if "claude_alone" in out:
        c = out["cost"]
        L += ["", f"Claude quotes rejected by the verbatim check: {out['rejected']} of {out['pages']}",
              f"Claude unavailable: {out['unavailable']}; pages cut to the first part: {out['truncated']}",
              f"Claude cost: {c['calls']} calls, {c['tokens_in']} tokens in, {c['tokens_out']} out, ${c['usd']:.4f} "
              "(0 when answers came from the cache)"]
    return L


def _write_report(out: dict, table: list) -> None:
    L = ["# Openings evaluation (local: names real people)", "", f"Run `{out['run_id']}`", "", "```",
         *summary_lines(out), "```", "", "## Pages where a method disagrees with your label", "",
         "| Label | Rules | Claude | Researcher | URL | Claude's quote |", "|---|---|---|---|---|---|"]
    for row, g, rp, verdict, quote in table:
        claude_yes = verdict == "yes"
        if rp != g or (verdict and claude_yes != g):
            L.append(f"| {'yes' if g else 'no'} | {'yes' if rp else 'no'} | {verdict or '-'} | {row['researcher']} "
                     f"| {row['url']} | {quote[:160].replace('|', '/')} |")
    (LABELS / "eval_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
