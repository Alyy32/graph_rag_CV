"""Build the folder/zip to upload to Kaggle as a Dataset.

Output: kaggle_upload/occupation-retrieval-data/ and kaggle_upload/occupation-retrieval-data.zip
containing train/validation/test.jsonl, a slim ESCO occupations csv and train_occupation_v2.py.
"""
from __future__ import annotations

import csv
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed/anonymous-working-histories"
ESCO = ROOT / "data/processed/occupations.csv"
JOBBERT = ROOT / "data/external/jobbert"
OUT = ROOT / "kaggle_upload/occupation-retrieval-data"
KEEP = ("conceptUri", "iscoGroup_en", "preferredLabel_en", "altLabels_en", "description_en",
        "preferredLabel_fr", "altLabels_fr", "description_fr")


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for split in ("train", "validation", "test"):
        shutil.copy2(DATA / f"{split}.jsonl", OUT / f"{split}.jsonl")
    with ESCO.open(encoding="utf-8", newline="") as src, \
            (OUT / "occupations_slim.csv").open("w", encoding="utf-8", newline="") as dst:
        reader = csv.DictReader(src)
        writer = csv.DictWriter(dst, fieldnames=KEEP)
        writer.writeheader()
        for row in reader:
            writer.writerow({k: row.get(k, "") for k in KEEP})
    for split in ("val", "test"):  # external JobBERT data (val = extra training, test = external test)
        shutil.copy2(JOBBERT / f"jobbert_ds_{split}.csv", OUT / f"jobbert_ds_{split}.csv")
    for script in ("train_occupation_v2.py", "train_reranker.py", "lenient_eval.py"):
        shutil.copy2(ROOT / "training" / script, OUT / script)
    archive = shutil.make_archive(str(OUT), "zip", OUT)
    for f in sorted(OUT.iterdir()):
        print(f"{f.name:28s} {f.stat().st_size / 1e6:6.2f} MB")
    print(f"\nUpload this to Kaggle -> {archive}")


if __name__ == "__main__":
    main()
