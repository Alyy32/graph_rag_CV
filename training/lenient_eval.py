"""Human-in-the-loop "lenient" accuracy from a test_predictions.csv.

The TechWolf labels are noisy (one job title often carries 2-3 different, all-plausible
ESCO labels), so strict Recall@1 under-states real quality. This tool:

  1) export : picks N top-1 errors at random and writes errors_to_review.csv
              -> open it in Excel, put  acceptable  or  wrong  in the 'judgement' column;
  2) score  : reads the reviewed file and reports strict R@1, the share of errors judged
              acceptable, and the estimated lenient R@1 with a 95% confidence interval.

    python lenient_eval.py export path/to/test_predictions.csv --n 150
    python lenient_eval.py score  path/to/errors_to_review.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from pathlib import Path


def read(path: Path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def export(args) -> None:
    rows = read(args.predictions)
    errors = [r for r in rows if int(r["gold_rank"]) > 1]
    random.Random(args.seed).shuffle(errors)
    sample = errors[:args.n]
    out = args.out or args.predictions.with_name("errors_to_review.csv")
    with out.open("w", newline="", encoding="utf-8-sig") as stream:  # utf-8-sig: opens fine in Excel
        writer = csv.writer(stream)
        writer.writerow(["experience_title", "text", "gold_occupation", "model_top1", "model_top2",
                         "gold_rank", "judgement (acceptable/wrong)"])
        for r in sample:
            writer.writerow([r["experience_title"], r["text"][:400], r["gold_occupation"],
                             r["pred_1"], r["pred_2"], r["gold_rank"], ""])
    meta = {"total_rows": len(rows), "top1_errors": len(errors), "sampled": len(sample),
            "strict_recall_at_1": 1 - len(errors) / len(rows)}
    out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))
    print(f"\nReview this file, then run: python lenient_eval.py score {out}")


def score(args) -> None:
    meta = json.loads(args.reviewed.with_suffix(".meta.json").read_text(encoding="utf-8"))
    with args.reviewed.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    col = next(c for c in rows[0] if c.startswith("judgement"))
    judged = [r[col].strip().lower() for r in rows if r[col].strip()]
    bad = [j for j in judged if j not in ("acceptable", "wrong", "a", "w")]
    if bad:
        raise SystemExit(f"unknown judgements: {sorted(set(bad))} (use acceptable / wrong)")
    n = len(judged)
    p = sum(j in ("acceptable", "a") for j in judged) / n
    half = 1.96 * math.sqrt(p * (1 - p) / n)          # normal approx. on the reviewed sample
    strict = meta["strict_recall_at_1"]
    err = 1 - strict
    result = {
        "reviewed_errors": n,
        "strict_recall_at_1": round(strict, 4),
        "errors_judged_acceptable": round(p, 4),
        "lenient_recall_at_1": round(strict + err * p, 4),
        "lenient_recall_at_1_95ci": [round(strict + err * max(0, p - half), 4),
                                     round(strict + err * min(1, p + half), 4)],
    }
    print(json.dumps(result, indent=2))
    args.reviewed.with_name("lenient_metrics.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("predictions", type=Path)
    e.add_argument("--n", type=int, default=150)
    e.add_argument("--seed", type=int, default=42)
    e.add_argument("--out", type=Path, default=None)
    s = sub.add_parser("score")
    s.add_argument("reviewed", type=Path)
    args = p.parse_args()
    export(args) if args.cmd == "export" else score(args)


if __name__ == "__main__":
    main()
