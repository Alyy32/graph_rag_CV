"""Prepare TechWolf anonymous working histories without touching MongoDB."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path


EXPECTED = {
    "train": "train.downloaded.csv",
    "validation": "validation.official.csv",
    "test": "test.downloaded.csv",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_split(path: Path, split: str):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if len(reader.fieldnames or []) != 122:
            raise ValueError(f"{path} has {len(reader.fieldnames or [])} columns, expected 122")
        for row_number, row in enumerate(reader, 2):
            for index in range(17):
                text = (row.get(f"description_{index}") or "").strip()
                if not text or text == "#NAME?":
                    continue
                uri = (row.get(f"ESCO_uri_{index}") or "").strip()
                title = (row.get(f"ESCO_title_{index}") or "").strip()
                if not uri or not title:
                    continue
                yield {
                    "profile_id": row["identifier"],
                    "experience_id": (row.get(f"uuid_{index}") or "").strip(),
                    "experience_title": (row.get(f"title_{index}") or "").strip(),
                    "text": text,
                    "occupation_uri": uri,
                    "occupation_title": title,
                    "industry": (row.get("industry") or "").strip(),
                    "source_split": split,
                    "source_file": path.name,
                    "source_row": row_number,
                }


def source_quality(path: Path):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        rows = missing = name_errors = 0
        errors = []
        for row_number, row in enumerate(reader, 2):
            rows += 1
            for index in range(17):
                value = row.get(f"description_{index}")
                if value is None:
                    errors.append({"row": row_number, "field": f"description_{index}",
                                   "error": "missing_column"})
                elif value.strip() == "#NAME?":
                    name_errors += 1
                elif not value.strip():
                    missing += 1
        return {"rows": rows, "missing_text_cells": missing,
                "name_error_cells": name_errors, "parse_errors": errors[:20],
                "parse_error_count": len(errors)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/anonymous-working-histories"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/anonymous-working-histories"))
    parser.add_argument("--report", type=Path, default=Path("data/processed/anonymous-working-histories/audit.json"))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    all_rows = []
    audit = {"source": "TechWolf/anonymous-working-histories", "license": "CC BY 4.0",
             "esco_version": "1.1.1", "files": {}, "splits": {}, "leakage": {}}
    for split, filename in EXPECTED.items():
        path = args.raw_dir / filename
        if not path.exists():
            raise FileNotFoundError(path)
        audit["files"][split] = {"path": str(path), "sha256": sha256(path), "bytes": path.stat().st_size,
                                 "quality": source_quality(path)}
        rows = list(read_split(path, split))
        all_rows.extend(rows)
        audit["splits"][split] = {
            "experiences": len(rows),
            "profiles": len({r["profile_id"] for r in rows}),
            "missing_or_invalid_experiences_are_excluded": True,
            "occupation_labels": len({r["occupation_uri"] for r in rows}),
            "duplicate_texts": len(rows) - len({r["text"] for r in rows}),
        }
        with (args.output_dir / f"{split}.jsonl").open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    by_split = {
        split: {r["profile_id"] for r in all_rows if r["source_split"] == split}
        for split in EXPECTED
    }
    text_by_split = {
        split: {r["text"] for r in all_rows if r["source_split"] == split}
        for split in EXPECTED
    }
    audit["leakage"]["profile_overlap"] = {
        f"{a}_vs_{b}": len(by_split[a] & by_split[b])
        for a, b in (("train", "validation"), ("train", "test"), ("validation", "test"))
    }
    audit["leakage"]["text_overlap"] = {
        f"{a}_vs_{b}": len(text_by_split[a] & text_by_split[b])
        for a, b in (("train", "validation"), ("train", "test"), ("validation", "test"))
    }
    audit["label_note"] = (
        "ESCO labels are occupations. They are not skill-evidence annotations and are "
        "never used as skill-validator ground truth."
    )
    preserved = args.raw_dir / "validation.downloaded.csv"
    if preserved.exists():
        audit["preserved_local_corrupt_copy"] = {
            "path": str(preserved),
            "sha256": sha256(preserved),
            "bytes": preserved.stat().st_size,
            "quality": source_quality(preserved),
            "used_for_processing": False,
        }
    args.report.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(audit, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
