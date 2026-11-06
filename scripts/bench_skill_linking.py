"""Measure the semantic tier of skill linking, and pick its threshold honestly.

Benchmark: every ESCO skill has alternative labels. Take an alternative label as
the query, hide it from the lexicon, and ask the encoder to retrieve the skill it
belongs to among all 13,939. That is exactly the job of the semantic tier -- link
a phrase that is not literally the preferred label -- and ESCO gives us 86k
labelled pairs for free.

Also sweeps the similarity threshold to see what precision it would buy.
"""
import random
import sys
from pathlib import Path

import numpy as np

PROJECT = Path(r"C:\Users\MSI\Desktop\PFE_Polytech")
sys.path.insert(0, str(PROJECT))

from sentence_transformers import SentenceTransformer  # noqa: E402

from src.cv_pipeline.skills import SkillExtractor  # noqa: E402

SAMPLE = 2000
SEED = 42


def main() -> int:
    encoder = SentenceTransformer(str(PROJECT / "models" / "retriever"))
    extractor = SkillExtractor(encoder=encoder)
    embeddings = extractor.embeddings          # preferred labels, normalised
    index = {uri: i for i, uri in enumerate(extractor.uris)}
    print(f"{len(extractor.uris)} skills, catalogue {embeddings.shape}", flush=True)

    pairs = []
    for row in extractor.rows:
        uri = row["conceptUri"].strip()
        preferred = (row.get("preferredLabel_en") or "").strip().lower()
        for alt in (row.get("altLabels_en") or "").split("\n"):
            alt = alt.strip()
            if alt and alt.lower() != preferred and uri in index:
                pairs.append((alt, uri))
    random.Random(SEED).shuffle(pairs)
    pairs = pairs[:SAMPLE]
    print(f"{len(pairs)} alternative-label queries", flush=True)

    queries = encoder.encode(["query: " + alt for alt, _ in pairs], batch_size=128,
                             normalize_embeddings=True, convert_to_numpy=True)
    similarity = np.asarray(queries, dtype=np.float32) @ embeddings.T

    best = np.argmax(similarity, axis=1)
    top_score = similarity[np.arange(len(pairs)), best]
    gold = np.array([index[uri] for _, uri in pairs])
    correct = best == gold

    order = np.argsort(-similarity, axis=1)[:, :5]
    in_top5 = np.array([g in row for g, row in zip(gold, order)])

    print(f"\n=== RETRIEVAL OVER ALL 13,939 SKILLS ===")
    print(f"  top-1 accuracy  {correct.mean():.3f}")
    print(f"  top-5 accuracy  {in_top5.mean():.3f}")
    print(f"  mean score when right  {top_score[correct].mean():.3f}")
    print(f"  mean score when wrong  {top_score[~correct].mean():.3f}")

    print(f"\n=== THRESHOLD SWEEP ===")
    print("  threshold  accepted  precision  recall_of_all")
    for threshold in (0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95):
        keep = top_score >= threshold
        if keep.sum() == 0:
            print(f"  {threshold:>8.2f}  {0:>8.3f}  {'-':>9}  {0.0:>13.3f}")
            continue
        precision = correct[keep].mean()
        print(f"  {threshold:>8.2f}  {keep.mean():>8.3f}  {precision:>9.3f}"
              f"  {(correct & keep).mean():>13.3f}")

    print("\n=== EXAMPLES OF WRONG TOP-1 ===")
    wrong = np.where(~correct)[0][:8]
    for i in wrong:
        alt, uri = pairs[i]
        print(f"  {alt[:34]:<34} -> {extractor.info[extractor.uris[best[i]]]['label'][:32]:<32}"
              f" {top_score[i]:.3f}   (gold: {extractor.info[uri]['label'][:28]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
