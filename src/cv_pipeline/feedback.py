"""Students' verdict on the answers: useful or not, and why.

Everything else in the project is measured on held-out data or on CVs written
for the purpose. What no benchmark can say is whether a real student, reading
the advice about their own CV, finds it useful. This collects exactly that --
one click and an optional comment under the advisor's answers and under the
company batches -- so a test session with real students produces a number.

Privacy is by construction rather than by policy: only whitelisted context keys
are stored (the tab, the target job, the département, the question, a few
counts). The CV is never stored, whatever a caller passes in.

    python scripts/summarize_feedback.py
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FEEDBACK = ROOT / "data" / "platform" / "feedback.jsonl"

TABS = ("conseiller", "entreprises", "competences")
# the only context worth keeping; anything else -- the CV first of all -- is dropped
CONTEXT_KEYS = ("target_job", "departement", "question", "companies_shown",
                "invented_skills", "invented_contacts")
MAX_TEXT = 500


def record(tab: str, useful: bool, comment: str = "", context: dict | None = None,
           path=FEEDBACK) -> dict:
    """Append one verdict. Returns what was stored."""
    if tab not in TABS:
        raise ValueError(f"unknown tab {tab!r}; expected one of {TABS}")
    kept = {k: v for k, v in (context or {}).items() if k in CONTEXT_KEYS and v not in (None, "")}
    for key in ("question", "target_job"):
        if isinstance(kept.get(key), str):
            kept[key] = kept[key][:MAX_TEXT]
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "tab": tab, "useful": bool(useful),
           "comment": (comment or "").strip()[:MAX_TEXT], "context": kept}
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def load(path=FEEDBACK) -> list:
    target = Path(path)
    if not target.exists():
        return []
    rows = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue                 # a half-written line must not lose the rest
    return rows


def summarize(rows) -> dict:
    """Per tab: how many verdicts, how many useful, the share, the comments."""
    out = {}
    for tab in TABS:
        mine = [r for r in rows if r.get("tab") == tab]
        useful = sum(1 for r in mine if r.get("useful"))
        out[tab] = {
            "votes": len(mine),
            "useful": useful,
            "share_useful": round(useful / len(mine), 3) if mine else None,
            "comments": [{"useful": r.get("useful"), "comment": r["comment"],
                          "target_job": r.get("context", {}).get("target_job", "")}
                         for r in mine if r.get("comment")],
        }
    total = len(rows)
    useful = sum(1 for r in rows if r.get("useful"))
    out["total"] = {"votes": total, "useful": useful,
                    "share_useful": round(useful / total, 3) if total else None}
    return out
