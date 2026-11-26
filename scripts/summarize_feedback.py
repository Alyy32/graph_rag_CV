"""Summarize what students said about the answers, for the report.

Reads data/platform/feedback.jsonl, written by the 👍 / 👎 buttons under the
Conseiller and Entreprises tabs, and prints the share of answers judged useful
per tab, with a 95% interval -- a test session with ten students gives a few
dozen votes, and a share without its interval would overstate what that shows.

    python scripts/summarize_feedback.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "report" / "metrics" / "feedback_summary.json"


def wilson(successes: int, total: int, z: float = 1.96):
    """95% Wilson interval: honest at small n, unlike the normal approximation."""
    if not total:
        return None
    p = successes / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return round(centre - margin, 3), round(centre + margin, 3)


def main() -> int:
    from src.cv_pipeline.feedback import FEEDBACK, TABS, load, summarize

    rows = load()
    if not rows:
        print(f"aucun avis encore dans {FEEDBACK.relative_to(ROOT)}")
        return 0
    summary = summarize(rows)
    print(f"{summary['total']['votes']} avis\n")
    print(f"{'onglet':<14} {'avis':>5} {'utiles':>7} {'part':>7}   IC 95 %")
    for tab in (*TABS, "total"):
        s = summary[tab]
        if not s["votes"]:
            continue
        interval = wilson(s["useful"], s["votes"])
        summary[tab]["interval_95"] = interval
        print(f"{tab:<14} {s['votes']:>5} {s['useful']:>7} {s['share_useful']:>7.0%}"
              f"   [{interval[0]:.0%} ; {interval[1]:.0%}]")
    for tab in TABS:
        comments = summary[tab]["comments"]
        if comments:
            print(f"\ncommentaires — {tab}")
            for c in comments:
                print(f"  {'👍' if c['useful'] else '👎'} {c['target_job'][:30]:<30} {c['comment'][:90]}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nécrit : {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
