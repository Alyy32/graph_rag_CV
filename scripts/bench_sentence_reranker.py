"""Can the cross-encoder read a mission sentence and pick the competence it shows?

The bi-encoder cannot: "Création d'un tableau de bord Angular permettant aux
clients de suivre leurs commandes" and "debug software" share no words, and
similarity search only brings together things that look alike. Going from one to
the other is a judgement about what the work implies.

A cross-encoder reads the sentence and the candidate competence together and
scores the pair, which is that judgement -- and it is discriminative, not
generative: its output is a number over candidates the graph supplied, so it
cannot invent a skill that does not exist.

Protocol: the bi-encoder retrieves the top 20 of the 13,939 ESCO skills for each
sentence, the cross-encoder re-scores those 20, and both are measured against
the gold skill. Queries are ESCO activity descriptions, as in
bench_sentence_to_skill.py, with an ICT-only breakdown because that is the
audience.

    python scripts/bench_sentence_reranker.py
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SAMPLE = 800
TOP_K = 20
SEED = 42
ICT_WORDS = ("ict", "software", "computer", "programming", "database", "network",
             "web", "digital", "data", "cyber", "algorithm", "cloud")


def main() -> int:
    import torch
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skills import PASSAGE_PREFIX, SkillExtractor

    matcher = OccupationMatcher()
    if matcher.reranker is None:
        print("no re-ranker in models/reranker")
        return 1
    extractor = SkillExtractor(encoder=matcher.retriever)
    uris = extractor.uris
    index = {u: i for i, u in enumerate(uris)}

    rows = {r["conceptUri"].strip(): r for r in extractor.rows}
    pairs = []
    for uri in uris:
        row = rows.get(uri)
        if not row:
            continue
        description = (row.get("description_en") or "").strip().split(". ")[0].rstrip(".")
        label = (row.get("preferredLabel_en") or "").strip().lower()
        if len(description.split()) >= 5 and label not in description.lower():
            pairs.append((description, uri))
    random.Random(SEED).shuffle(pairs)
    pairs = pairs[:SAMPLE]
    print(f"{len(pairs)} activity sentences, top-{TOP_K} re-scored", flush=True)

    sentences = [s for s, _ in pairs]
    gold = np.array([index[u] for _, u in pairs])
    similarity = extractor.similarity(sentences, batch_size=64)
    candidates = np.argsort(-similarity, axis=1)[:, :TOP_K]

    bi_top1 = (candidates[:, 0] == gold)
    bi_top5 = np.array([g in row[:5] for g, row in zip(gold, candidates)])
    in_pool = np.array([g in row for g, row in zip(gold, candidates)])
    print(f"  gold inside the retrieved top-{TOP_K}: {in_pool.mean():.3f}"
          f"   (ceiling for the re-ranker)")

    tok, model, device = matcher.rr_tokenizer, matcher.reranker, matcher.device
    reranked = np.zeros((len(pairs), TOP_K), dtype=np.float32)
    for start in range(0, len(pairs), 8):
        chunk = range(start, min(start + 8, len(pairs)))
        queries, passages = [], []
        for i in chunk:
            for j in candidates[i]:
                queries.append(sentences[i])
                passages.append(PASSAGE_PREFIX + extractor.info[uris[j]]["label"])
        encoded = tok(queries, passages, truncation="only_first", max_length=256,
                      padding=True, return_tensors="pt").to(device)
        with torch.no_grad():
            logits = model(**encoded).logits
        scores = (logits[:, 0] if logits.size(1) == 1
                  else logits[:, 1] - logits[:, 0]).float().cpu().numpy()
        reranked[list(chunk)] = scores.reshape(len(list(chunk)), TOP_K)
        if start % 160 == 0:
            print(f"    {start}/{len(pairs)}", flush=True)

    order = np.argsort(-reranked, axis=1)
    picked = np.array([candidates[i][order[i][0]] for i in range(len(pairs))])
    rr_top1 = picked == gold
    rr_top5 = np.array([gold[i] in candidates[i][order[i][:5]] for i in range(len(pairs))])

    is_ict = np.array([
        any(w in extractor.info[uris[g]]["label"].lower() for w in ICT_WORDS)
        for g in gold])

    print("\n=== SENTENCE -> COMPETENCE ===")
    print(f"  {'':22}{'top-1':>8}{'top-5':>8}")
    print(f"  {'bi-encoder':22}{bi_top1.mean():>8.3f}{bi_top5.mean():>8.3f}")
    print(f"  {'+ cross-encoder':22}{rr_top1.mean():>8.3f}{rr_top5.mean():>8.3f}")
    print(f"\n  ICT competences only (n={is_ict.sum()})")
    print(f"  {'bi-encoder':22}{bi_top1[is_ict].mean():>8.3f}{bi_top5[is_ict].mean():>8.3f}")
    print(f"  {'+ cross-encoder':22}{rr_top1[is_ict].mean():>8.3f}{rr_top5[is_ict].mean():>8.3f}")

    best = reranked[np.arange(len(pairs)), order[:, 0]]
    print("\n=== CROSS-ENCODER THRESHOLD ===")
    print("  logit  accepted  precision")
    for threshold in (-6, -4, -2, 0, 2, 4):
        keep = best >= threshold
        precision = rr_top1[keep].mean() if keep.sum() else float("nan")
        print(f"  {threshold:>5}  {keep.mean():>8.3f}  {precision:>9.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
