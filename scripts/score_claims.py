"""Score the graph-based claim check on the 66 judge sentences (runs on the PC, no model).

Input: kaggle_llm/results/claim_features.json, written by the Kaggle notebook
kaggle_llm/claims.py. Output: a table of settings against the LLM judge's results
(9B: 0 of 3 inventions caught, 0 of 63 false alarms; 27B: 1 of 3, 0 of 63), and
report/metrics/claims.json with every row.

    python scripts/score_claims.py

With 3 inventions in 66 sentences, no setting here proves anything alone: a table
of every setting is printed so the choice is visible, not hidden. The setting
should be confirmed on sentences that were not used to pick it.
"""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.claim_check import ClaimGraph, check_claim  # noqa: E402

FEATURES = ROOT / "kaggle_llm" / "results" / "claim_features.json"
OUT = ROOT / "report" / "metrics"
JUDGES = {"qwen3.5 9B (juge LLM)": (0, 3, 0, 63), "qwen3.5 27B (juge LLM)": (1, 3, 0, 63)}


def cv_skills(case: dict, line_prob: float, line_top: int) -> set:
    held = set(case["graph_uris"])
    for linked in case["lines_linked"].values():
        held |= {uri for uri, prob, _ in linked[:line_top] if prob >= line_prob}
    return held


def evaluate(cases: dict, graph: ClaimGraph, *, level, min_prob, said, top, line_prob, line_top):
    caught = false_alarms = invented = sound = 0
    flagged_ids = []
    for cid, case in cases.items():
        verdict = check_claim(case["sentence"], [(u, p) for u, p, _ in case["sentence_linked"]],
                              cv_skills(case, line_prob, line_top), case["line_cosines"], graph,
                              min_prob=min_prob, level=level, said_cosine=said, top=top)
        if case["invented"]:
            invented += 1
            caught += verdict.flagged
        else:
            sound += 1
            false_alarms += verdict.flagged
        if verdict.flagged:
            flagged_ids.append(cid)
    return {"caught": caught, "invented": invented, "false_alarms": false_alarms,
            "sound": sound, "flagged": flagged_ids}


def main() -> int:
    if not FEATURES.exists():
        print(f"Manque {FEATURES.relative_to(ROOT)} : lancer kaggle_llm/claims.ipynb sur Kaggle "
              "et y déposer claim_features.json.")
        return 1
    cases = json.loads(FEATURES.read_text(encoding="utf-8"))["cases"]
    graph = ClaimGraph.from_esco()
    rows = []
    for level, min_prob, said, top, line_prob, line_top in itertools.product(
            ("exact", "related", "parent"), (0.3, 0.5, 0.7), (0.85, 0.92, 2.0),
            (1, 2), (0.3, 0.5), (1, 3)):
        result = evaluate(cases, graph, level=level, min_prob=min_prob, said=said, top=top,
                          line_prob=line_prob, line_top=line_top)
        rows.append({"level": level, "min_prob": min_prob, "said_cosine": said, "top": top,
                     "line_prob": line_prob, "line_top": line_top, **result})
    rows.sort(key=lambda r: (r["false_alarms"] > 3, -r["caught"], r["false_alarms"]))
    print("Juges LLM :", {k: f"{v[0]}/{v[1]} repérées, {v[2]}/{v[3]} fausses alertes"
                          for k, v in JUDGES.items()})
    print(f"\n{len(rows)} réglages ; les 15 meilleurs (peu de fausses alertes d'abord, puis inventions repérées)")
    print(f"{'niveau':8} {'prob':>4} {'cos':>4} {'top':>3} {'lprob':>5} {'ltop':>4}   repérées  fausses alertes")
    for r in rows[:15]:
        print(f"{r['level']:8} {r['min_prob']:4} {r['said_cosine']:4} {r['top']:3} {r['line_prob']:5} "
              f"{r['line_top']:4}   {r['caught']}/{r['invented']}       {r['false_alarms']}/{r['sound']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "claims.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nTous les réglages : {(OUT / 'claims.json').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
