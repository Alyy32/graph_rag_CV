"""Is the pipeline equally good outside IT?

Breaks the 1,050 test experiences down by ISCO major group, which is the closest
thing to "field of work" the data has. If the model were an IT model wearing a
general-purpose coat, group 2 (professionals, where ICT sits) would carry the
score and the service, trade and care groups would collapse.

Also checks the O*NET crosswalk for the same bias: which categories I marked
SKIP, and how many technologies that cost each domain.
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

PROJECT = Path(r"C:\Users\MSI\Desktop\PFE_Polytech")
sys.path.insert(0, str(PROJECT))
csv.field_size_limit(2 ** 31 - 1)

PRED = PROJECT / "report/metrics/data/experiments/v4_kaggle/pipeline_test_predictions.csv"
STAGE1 = PROJECT / "report/metrics/data/experiments/v4_kaggle/test_predictions.csv"
CROSSWALK = PROJECT / "data/external/onet/category_to_esco.csv"

ISCO_MAJOR = {
    "1": "Managers",
    "2": "Professionals (incl. ICT)",
    "3": "Technicians / associate prof.",
    "4": "Clerical support",
    "5": "Service and sales",
    "6": "Agriculture / forestry / fishing",
    "7": "Craft and trades",
    "8": "Plant and machine operators",
    "9": "Elementary occupations",
    "0": "Armed forces",
}


def esco_isco_by_title():
    from src.cv_pipeline.match import (DEFAULT_OCCUPATIONS, FALLBACK_OCCUPATIONS,
                                       load_occupations)
    path = DEFAULT_OCCUPATIONS if DEFAULT_OCCUPATIONS.exists() else FALLBACK_OCCUPATIONS
    out = {}
    for info in load_occupations(path).values():
        if info["title"] and info["isco"]:
            out.setdefault(info["title"].lower(), info["isco"])
    return out


def report(path, isco_of, label):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    groups = defaultdict(list)
    unknown = 0
    for row in rows:
        gold = (row.get("gold_occupation") or "").strip().lower()
        isco = isco_of.get(gold)
        if not isco:
            unknown += 1
            continue
        try:
            rank = int(row.get("gold_rank") or 0)
        except ValueError:
            continue
        groups[isco[:1]].append(rank)

    print(f"\n=== {label} ({len(rows)} experiences, {unknown} without an ISCO code) ===")
    print(f"  {'ISCO major group':<34}{'n':>5}{'MRR':>8}{'R@1':>8}{'R@5':>8}")
    overall = []
    for key in sorted(groups):
        ranks = np.array([r for r in groups[key] if r > 0], dtype=float)
        if len(groups[key]) < 10:
            continue
        overall += list(ranks)
        mrr = np.mean(np.where(ranks > 0, 1.0 / np.maximum(ranks, 1), 0.0))
        print(f"  {ISCO_MAJOR.get(key, key):<34}{len(groups[key]):>5}"
              f"{mrr:>8.3f}{(ranks <= 1).mean():>8.1%}{(ranks <= 5).mean():>8.1%}")
    allr = np.array(overall)
    print(f"  {'ALL':<34}{len(allr):>5}{np.mean(1.0 / allr):>8.3f}"
          f"{(allr <= 1).mean():>8.1%}{(allr <= 5).mean():>8.1%}")


def crosswalk_bias():
    if not CROSSWALK.exists():
        return
    with CROSSWALK.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    skipped = [r for r in rows if r["chosen_esco_uri"] == "SKIP"]
    skipped.sort(key=lambda r: -int(r["n_technologies"]))
    cost = sum(int(r["n_technologies"]) for r in skipped)
    print(f"\n=== O*NET categories I marked SKIP: {len(skipped)}, "
          f"costing {cost} technologies ===")
    for row in skipped[:14]:
        print(f"  {int(row['n_technologies']):>4}  {row['category'][:52]:<52}"
              f"  {row['sample_technologies'][:46]}")


def main() -> int:
    isco_of = esco_isco_by_title()
    print(f"{len(isco_of)} ESCO titles with an ISCO code")
    if STAGE1.exists():
        report(STAGE1, isco_of, "STAGE 1 ONLY")
    if PRED.exists():
        report(PRED, isco_of, "STAGE 1 + RE-RANKER")
    crosswalk_bias()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
