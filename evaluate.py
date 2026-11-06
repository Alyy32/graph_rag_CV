"""Replay the 1,050 test rows locally: verify the pipeline, then calibrate confidence.

Goals
  1. reproduce the Kaggle test metrics (MRR 0.7096, R@1 0.5562, R@5 0.9124, R@10 0.9638)
     -> proves match.py formats inputs and blends scores exactly like training did;
  2. fit a softmax temperature so that the confidence shown in the UI is honest
     (a 70% confidence should mean "right about 70% of the time");
  3. pick an abstention threshold from the calibrated confidence.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[0]
PROJECT = Path(r"C:\Users\MSI\Desktop\PFE_Polytech")
sys.path.insert(0, str(PROJECT))

from src.cv_pipeline.match import OccupationMatcher  # noqa: E402

TEST = PROJECT / "data/processed/anonymous-working-histories/test.jsonl"
TOP_K = 20


def load_rows():
    with TEST.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def metrics(ranks, n_pool=TOP_K):
    ranks = np.asarray(ranks, dtype=float)
    present = ranks > 0
    rr = np.where(present, 1.0 / np.maximum(ranks, 1), 0.0)
    return {
        "n": int(len(ranks)),
        "mrr": float(rr.mean()),
        "recall_at_1": float((present & (ranks <= 1)).mean()),
        "recall_at_5": float((present & (ranks <= 5)).mean()),
        "recall_at_10": float((present & (ranks <= 10)).mean()),
        "recall_at_20": float((present & (ranks <= 20)).mean()),
    }


def fit_temperature(scores, correct):
    """Grid-search the temperature minimising negative log-likelihood of the top-1 label."""
    best = (None, float("inf"))
    for temperature in np.concatenate([np.arange(0.5, 20.1, 0.1), np.arange(21, 201, 1.0)]):
        probs = []
        for row in scores:
            shifted = np.exp((row - row.max()) / temperature)
            probs.append(shifted[0] / shifted.sum())
        probs = np.clip(np.asarray(probs), 1e-9, 1 - 1e-9)
        nll = -np.mean(np.where(correct, np.log(probs), np.log1p(-probs)))
        if nll < best[1]:
            best = (float(temperature), float(nll))
    return best


def reliability(confidence, correct, bins=10):
    confidence = np.asarray(confidence)
    correct = np.asarray(correct, dtype=float)
    edges = np.linspace(0, 1, bins + 1)
    out, ece = [], 0.0
    for low, high in zip(edges[:-1], edges[1:]):
        mask = (confidence >= low) & (confidence < high if high < 1 else confidence <= 1)
        if mask.sum() == 0:
            continue
        acc, conf = correct[mask].mean(), confidence[mask].mean()
        out.append((low, high, int(mask.sum()), conf, acc))
        ece += mask.mean() * abs(acc - conf)
    return out, ece


def main():
    rows = load_rows()
    by_profile = defaultdict(list)
    for row in rows:
        by_profile[row["profile_id"]].append(row)
    print(f"{len(rows)} experiences / {len(by_profile)} profiles", flush=True)

    matcher = OccupationMatcher()
    print(f"device={matcher.device}  catalogue={len(matcher.uris)} occupations", flush=True)

    ranks, scores, correct, gold_in_pool = [], [], [], []
    for done, (profile, experiences) in enumerate(by_profile.items(), 1):
        results = matcher.match(experiences, top_n=TOP_K)
        for row, result in zip(experiences, results):
            uris = [m.uri for m in result.matches]
            gold = row["occupation_uri"]
            rank = uris.index(gold) + 1 if gold in uris else 0
            ranks.append(rank)
            scores.append(np.array([m.score for m in result.matches], dtype=np.float64))
            correct.append(rank == 1)
            gold_in_pool.append(gold in matcher.occupations)
        if done % 50 == 0:
            print(f"  {done}/{len(by_profile)} profiles", flush=True)

    print("\n=== LOCAL TEST METRICS (full 3,039-occupation ESCO pool) ===")
    local = metrics(ranks)
    for key, value in local.items():
        print(f"  {key:<14} {value:.4f}" if key != "n" else f"  {key:<14} {value}")
    print(f"  gold present in catalogue: {np.mean(gold_in_pool):.4f}")

    print("\n=== KAGGLE REFERENCE (stage 1 + re-ranker, same test set) ===")
    print("  mrr            0.7096\n  recall_at_1    0.5562"
          "\n  recall_at_5    0.9124\n  recall_at_10   0.9638")

    correct = np.asarray(correct)
    temperature, nll = fit_temperature(scores, correct)
    print(f"\n=== CALIBRATION ===\n  accuracy (R@1)       {correct.mean():.4f}")
    print(f"  best temperature     {temperature:.1f}   (NLL {nll:.4f})")

    raw = np.array([np.exp(s - s.max())[0] / np.exp(s - s.max()).sum() for s in scores])
    cal = np.array([np.exp((s - s.max()) / temperature)[0]
                    / np.exp((s - s.max()) / temperature).sum() for s in scores])
    for name, conf in (("raw (T=1)", raw), (f"calibrated (T={temperature:.1f})", cal)):
        table, ece = reliability(conf, correct)
        print(f"\n  {name}: mean confidence {conf.mean():.3f}  ECE {ece:.4f}")
        for low, high, count, mean_conf, acc in table:
            print(f"    [{low:.1f},{high:.1f})  n={count:<5} confidence {mean_conf:.3f}"
                  f"  accuracy {acc:.3f}")

    print("\n=== ABSTENTION (calibrated confidence) ===")
    print("  threshold  kept   accuracy_kept  recall@5_kept  abstained")
    ranks_array = np.asarray(ranks, dtype=float)
    for threshold in (0.0, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        keep = cal >= threshold
        if keep.sum() == 0:
            continue
        kept_ranks = ranks_array[keep]
        acc = float(((kept_ranks > 0) & (kept_ranks <= 1)).mean())
        r5 = float(((kept_ranks > 0) & (kept_ranks <= 5)).mean())
        print(f"  {threshold:>6.2f}   {keep.mean():.3f}      {acc:.3f}"
              f"          {r5:.3f}         {1 - keep.mean():.3f}")

    out = {
        "local_test_metrics": local,
        "accuracy_at_1": float(correct.mean()),
        "temperature": temperature,
        "nll": nll,
        "ece_raw": reliability(raw, correct)[1],
        "ece_calibrated": reliability(cal, correct)[1],
    }
    (ROOT / "calibration.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nwritten: {ROOT / 'calibration.json'}")


if __name__ == "__main__":
    main()
