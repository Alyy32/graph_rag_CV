"""The ESCO names in English, for the interface in English: {French label: English label}.

    python scripts/make_esco_labels.py      -> frontend/public/i18n/esco_en.json

ESCO publishes every job and skill in both languages under the same identifier (conceptUri): the French
label shown by the platform is paired with the official English one. No translation is made here, and
none is guessed: a concept without an English label is left out (it stays in French on screen).
Arabic has no official ESCO version: in Arabic these names stay in French.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FR, EN = ROOT / "data" / "fr" / "ESCO_FR", ROOT / "data" / "en" / "ESCO_EN"
OUT = ROOT / "frontend" / "public" / "i18n" / "esco_en.json"
FILES = ["occupations", "skills", "skillGroups", "ISCOGroups"]


def labels(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8", newline="") as f:
        return {row["conceptUri"]: row["preferredLabel"].strip() for row in csv.DictReader(f) if row.get("preferredLabel")}


def main():
    table: dict[str, str] = {}
    clashes = 0
    for name in FILES:
        fr, en = labels(FR / f"{name}_fr.csv"), labels(EN / f"{name}_en.csv")
        for uri, french in fr.items():
            english = en.get(uri)
            if not english or english == french:
                continue
            if french in table and table[french] != english:
                clashes += 1                              # two concepts, one French name: the first is kept
                continue
            table[french] = english
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(table, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(table)} noms ESCO -> {OUT.relative_to(ROOT)} ({OUT.stat().st_size // 1024} Ko) ; homonymes ignorés : {clashes}")


if __name__ == "__main__":
    main()
