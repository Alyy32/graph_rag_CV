"""Can a sentence describing work be linked to the ESCO skill it demonstrates?

A CV's skills section names terms ("Python", "soins palliatifs"); its experience
section describes activities ("Conception du backend Flask, 30 endpoints",
"Surveillance post-opératoire de patients en chirurgie lourde"). ESCO essential
skills are competences -- debug software, analyse software specifications -- that
a CV demonstrates in the second place and almost never lists in the first. Unless
those sentences are read, every such competence is reported as missing.

Reading them needs a threshold, and the one calibrated for terms does not
transfer: sentences are longer and score differently. ESCO supplies a free
benchmark for exactly this shape of query -- each skill carries a one-sentence
description of the activity it is. Use the description as the query, the skill it
belongs to as the gold answer, and retrieve over all 13,939.

    python scripts/bench_sentence_to_skill.py
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SAMPLE = 2000
SEED = 42


def main() -> int:
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skills import SkillExtractor

    matcher = OccupationMatcher()
    extractor = SkillExtractor(encoder=matcher.retriever)
    embeddings = extractor.embeddings
    index = {uri: i for i, uri in enumerate(extractor.uris)}

    pairs = []
    for row in extractor.rows:
        uri = row["conceptUri"].strip()
        description = (row.get("description_en") or "").strip()
        label = (row.get("preferredLabel_en") or "").strip().lower()
        if not description or uri not in index:
            continue
        sentence = description.split(". ")[0].rstrip(".")
        # a description that merely repeats the label is not a real test
        if len(sentence.split()) >= 5 and label not in sentence.lower():
            pairs.append((sentence, uri))
    random.Random(SEED).shuffle(pairs)
    pairs = pairs[:SAMPLE]
    print(f"{len(pairs)} activity sentences, retrieved over "
          f"{len(extractor.uris)} skills", flush=True)

    queries = matcher.retriever.encode(["query: " + s for s, _ in pairs], batch_size=64,
                                       normalize_embeddings=True, convert_to_numpy=True)
    similarity = np.asarray(queries, dtype=np.float32) @ embeddings.T

    best = np.argmax(similarity, axis=1)
    top_score = similarity[np.arange(len(pairs)), best]
    gold = np.array([index[uri] for _, uri in pairs])
    correct = best == gold
    top5 = np.argsort(-similarity, axis=1)[:, :5]
    in_top5 = np.array([g in row for g, row in zip(gold, top5)])

    print("\n=== SENTENCE -> SKILL ===")
    print(f"  top-1 accuracy        {correct.mean():.3f}")
    print(f"  top-5 accuracy        {in_top5.mean():.3f}")
    print(f"  mean score when right {top_score[correct].mean():.3f}")
    print(f"  mean score when wrong {top_score[~correct].mean():.3f}")

    print("\n=== THRESHOLD SWEEP ===")
    print("  threshold  accepted  precision  yield")
    for threshold in (0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85):
        keep = top_score >= threshold
        if keep.sum() == 0:
            print(f"  {threshold:>8.2f}  {0.0:>8.3f}  {'-':>9}  {0.0:>6.3f}")
            continue
        print(f"  {threshold:>8.2f}  {keep.mean():>8.3f}  {correct[keep].mean():>9.3f}"
              f"  {(correct & keep).mean():>6.3f}")

    print("\n=== WRONG TOP-1, HIGHEST SCORING ===")
    wrong = np.where(~correct)[0]
    for i in wrong[np.argsort(-top_score[wrong])][:6]:
        sentence, uri = pairs[i]
        print(f"  {top_score[i]:.3f}  {sentence[:56]}")
        print(f"         got  {extractor.info[extractor.uris[best[i]]]['label'][:48]}")
        print(f"         gold {extractor.info[uri]['label'][:48]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
