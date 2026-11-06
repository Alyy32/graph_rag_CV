"""Propose a crosswalk from O*NET technology categories to ESCO skills.

ESCO is a taxonomy of occupational competences and deliberately does not track
software products: Docker, Kubernetes, Spring Boot, React and Terraform are
absent from ESCO v1.2.1, the current version. O*NET Technology Skills has them,
with the UNSPSC commodity category each belongs to.

Rather than map 8,768 products one by one, map the 135 UNSPSC categories. Each
product then reaches ESCO through its category:

    Docker -> "Application server software" -> <an ESCO skill>

This script writes the top candidates for each category, ranked by the bi-encoder,
into a CSV for a human to validate. Automatic acceptance is not offered on
purpose: the measured scores cross two taxonomies and sit far below the 0.75
threshold calibrated inside ESCO, so a threshold here would be guesswork.

    python scripts/propose_onet_crosswalk.py
    -> data/external/onet/category_to_esco_proposed.csv

Fill the `chosen_esco_uri` column (copy one of the candidate URIs, or paste
another, or write SKIP) and feed it to scripts/import_onet.py.

Data: O*NET 29.1 Database, U.S. Department of Labor / Employment and Training
Administration, used under CC BY 4.0.
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ONET = ROOT / "data" / "external" / "onet" / "technology_skills.txt"
OUT = ROOT / "data" / "external" / "onet" / "category_to_esco_proposed.csv"
CANDIDATES = 5


def read_onet(path=ONET):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def categories(rows):
    """UNSPSC category -> {code, technologies, hot, occupations}."""
    out = defaultdict(lambda: {"code": "", "techs": set(), "hot": set(), "occupations": set()})
    for row in rows:
        title = (row.get("Commodity Title") or "").strip()
        example = (row.get("Example") or "").strip()
        if not title or not example:
            continue
        entry = out[title]
        entry["code"] = entry["code"] or (row.get("Commodity Code") or "").strip()
        entry["techs"].add(example)
        entry["occupations"].add((row.get("O*NET-SOC Code") or "").strip())
        if (row.get("Hot Technology") or "") == "Y":
            entry["hot"].add(example)
    return out


def main() -> int:
    if not ONET.exists():
        print(f"missing {ONET}; download Technology Skills.txt from onetcenter.org")
        return 1

    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skills import SkillExtractor

    matcher = OccupationMatcher()
    extractor = SkillExtractor(encoder=matcher.retriever)

    groups = categories(read_onet())
    names = sorted(groups)
    print(f"{len(names)} UNSPSC categories covering "
          f"{sum(len(g['techs']) for g in groups.values())} technology entries", flush=True)

    vectors = matcher.retriever.encode(["query: " + name for name in names], batch_size=64,
                                       normalize_embeddings=True, convert_to_numpy=True)
    similarity = np.asarray(vectors, dtype=np.float32) @ extractor.embeddings.T
    ranked = np.argsort(-similarity, axis=1)[:, :CANDIDATES]

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        header = ["unspsc_code", "category", "n_technologies", "n_hot", "n_onet_occupations",
                  "sample_technologies", "chosen_esco_uri"]
        for i in range(1, CANDIDATES + 1):
            header += [f"candidate_{i}", f"score_{i}", f"uri_{i}"]
        writer.writerow(header)

        for position, name in enumerate(names):
            group = groups[name]
            sample = sorted(group["hot"]) or sorted(group["techs"])
            row = [group["code"], name, len(group["techs"]), len(group["hot"]),
                   len(group["occupations"]), "; ".join(sample[:6]), ""]
            for rank in ranked[position]:
                uri = extractor.uris[rank]
                row += [extractor.info[uri]["label"],
                        round(float(similarity[position, rank]), 4), uri]
            writer.writerow(row)

    top = similarity[np.arange(len(names)), ranked[:, 0]]
    print(f"written: {OUT}")
    print(f"  top-1 score: median {np.median(top):.3f}, "
          f"{(top >= 0.70).sum()} categories at 0.70 or above")
    print("  fill chosen_esco_uri (a candidate URI, another URI, or SKIP), then run "
          "scripts/import_onet.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
