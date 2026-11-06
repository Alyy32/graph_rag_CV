"""How much does matching French CV text against English ESCO labels cost?

The sentence benchmark used English descriptions against English labels and
reported 62% top-1. Real CVs here are in French, and the catalogue embeddings
are English only, so that number does not transfer. This measures the gap and
whether embedding the French labels as well closes it.

Three configurations, same 2,000 skills:
    EN query -> EN labels          the original benchmark
    FR query -> EN labels          what a French CV gets today
    FR query -> max(EN, FR)        the proposed fix
"""
import random
import sys
from pathlib import Path

import numpy as np

PROJECT = Path(r"C:\Users\MSI\Desktop\PFE_Polytech")
sys.path.insert(0, str(PROJECT))

SAMPLE = 1500
SEED = 42


def first_sentence(text):
    return (text or "").strip().split(". ")[0].rstrip(".")


def evaluate(name, queries, gold, catalogue, encoder):
    vectors = encoder.encode(["query: " + q for q in queries], batch_size=64,
                             normalize_embeddings=True, convert_to_numpy=True)
    similarity = np.asarray(vectors, dtype=np.float32) @ catalogue.T
    best = np.argmax(similarity, axis=1)
    top = similarity[np.arange(len(queries)), best]
    correct = best == gold
    top5 = np.argsort(-similarity, axis=1)[:, :5]
    in5 = np.array([g in row for g, row in zip(gold, top5)])
    print(f"\n  {name}")
    print(f"    top-1 {correct.mean():.3f}   top-5 {in5.mean():.3f}   "
          f"mean score (right) {top[correct].mean():.3f}")
    print("    threshold  accepted  precision")
    for threshold in (0.55, 0.60, 0.65, 0.70, 0.75):
        keep = top >= threshold
        precision = correct[keep].mean() if keep.sum() else float("nan")
        print(f"    {threshold:>9.2f}  {keep.mean():>8.3f}  {precision:>9.3f}")
    return correct.mean()


def main() -> int:
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skills import SkillExtractor

    matcher = OccupationMatcher()
    extractor = SkillExtractor(encoder=matcher.retriever)
    encoder = matcher.retriever
    uris = extractor.uris
    index = {u: i for i, u in enumerate(uris)}

    rows = {r["conceptUri"].strip(): r for r in extractor.rows}
    pairs = []
    for uri in uris:
        row = rows.get(uri)
        if not row:
            continue
        en, fr = first_sentence(row.get("description_en")), first_sentence(row.get("description_fr"))
        label_en = (row.get("preferredLabel_en") or "").strip().lower()
        if (len(en.split()) >= 5 and len(fr.split()) >= 5
                and label_en not in en.lower()):
            pairs.append((uri, en, fr))
    random.Random(SEED).shuffle(pairs)
    pairs = pairs[:SAMPLE]
    gold = np.array([index[u] for u, _, _ in pairs])
    print(f"{len(pairs)} skills with an English and a French description")

    english = extractor.embeddings                       # passage: label_en
    fr_labels = [(rows[u].get("preferredLabel_fr") or rows[u]["preferredLabel_en"]).strip()
                 for u in uris]
    french = encoder.encode(["passage: " + l for l in fr_labels], batch_size=128,
                            normalize_embeddings=True, convert_to_numpy=True).astype(np.float32)

    evaluate("EN query -> EN labels", [en for _, en, _ in pairs], gold, english, encoder)
    evaluate("FR query -> EN labels", [fr for _, _, fr in pairs], gold, english, encoder)

    # bilingual: score against both and keep the better one per skill
    vectors = encoder.encode(["query: " + fr for _, _, fr in pairs], batch_size=64,
                             normalize_embeddings=True, convert_to_numpy=True)
    vectors = np.asarray(vectors, dtype=np.float32)
    both = np.maximum(vectors @ english.T, vectors @ french.T)
    best = np.argmax(both, axis=1)
    top = both[np.arange(len(pairs)), best]
    correct = best == gold
    top5 = np.argsort(-both, axis=1)[:, :5]
    in5 = np.array([g in row for g, row in zip(gold, top5)])
    print("\n  FR query -> max(EN, FR labels)")
    print(f"    top-1 {correct.mean():.3f}   top-5 {in5.mean():.3f}   "
          f"mean score (right) {top[correct].mean():.3f}")
    print("    threshold  accepted  precision")
    for threshold in (0.55, 0.60, 0.65, 0.70, 0.75, 0.80):
        keep = top >= threshold
        precision = correct[keep].mean() if keep.sum() else float("nan")
        print(f"    {threshold:>9.2f}  {keep.mean():>8.3f}  {precision:>9.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
