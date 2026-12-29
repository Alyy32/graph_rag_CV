"""Build the folder to upload to Kaggle as the `claims-data` Dataset.

The notebook kaggle_llm/claims.py needs: the 66 judge sentences (prompts.json), the
ESCO skill labels, and the two fine-tuned encoders already used by the platform.

    python scripts/make_claims_dataset.py

Output: kaggle_upload/claims-data/ (about 1.6 GB, almost all of it the retriever).
Upload it with `kaggle datasets create -p kaggle_upload/claims-data` or the web
page "New Dataset". Nothing here leaves the PC by itself.
"""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "kaggle_upload" / "claims-data"
SKIP = {"README.md", "optimizer.pt", "scheduler.pt", "rng_state.pth", "training_args.bin"}


def copy_model(name: str) -> None:
    source, target = ROOT / "models" / name, OUT / name
    shutil.copytree(source, target, ignore=lambda d, names: [n for n in names if n in SKIP])
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"{name:12s} {size / 1e6:8.0f} MB")


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    shutil.copy2(ROOT / "kaggle_llm" / "prompts.json", OUT / "prompts.json")
    skills = []
    with (ROOT / "data" / "processed" / "skills.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            skills.append({"uri": row["conceptUri"].strip(),
                           "en": (row.get("preferredLabel_en") or "").strip(),
                           "fr": (row.get("preferredLabel_fr") or "").strip()})
    (OUT / "skills_slim.json").write_text(json.dumps(skills, ensure_ascii=False), encoding="utf-8")
    print(f"skills_slim  {len(skills)} competences")
    copy_model("retriever")
    copy_model("skill_linker")
    print(f"\nUpload {OUT} as a Kaggle Dataset named claims-data.")


if __name__ == "__main__":
    main()
