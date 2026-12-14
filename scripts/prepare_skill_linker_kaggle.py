"""Export everything the skill-linker training needs, so Kaggle needs nothing else.

Training the cross-encoder needs the fine-tuned retriever for two things only:
mining hard negatives, and fixing the candidate list the model re-scores. Both
are deterministic, so they can be done here, once, and shipped as integer
arrays. That turns a 1.1 GB model upload into a few megabytes, and the Kaggle
side needs neither the retriever nor Neo4j.

    python scripts/prepare_skill_linker_kaggle.py
    -> kaggle_upload/skill-linker/prepared.npz + labels.json + baseline.json

The split is by skill, so a skill's English and French descriptions never land on
opposite sides -- otherwise validation scores memorisation.

Since 2026-12-13 it also adds the CV-style lines of scripts/make_cv_style_sentences.py
(how students write, in every field), split by the same skills, and exports the 30
hand-written sentences of scripts/eval_skills_by_field.py as an exam that training
never sees.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "kaggle_upload" / "skill-linker"
MINE_K = 40          # pool of hard negatives kept per training sentence
TOP_K = 20           # candidates re-scored at evaluation
VAL_FRACTION = 0.1
EVAL_SIZE = 1200
SEED = 42


def main() -> int:
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skills import SkillExtractor

    matcher = OccupationMatcher(use_reranker=False)
    extractor = SkillExtractor(encoder=matcher.retriever)
    index = {uri: i for i, uri in enumerate(extractor.uris)}

    pairs = []
    for row in extractor.rows:
        uri = row["conceptUri"].strip()
        if uri not in index:
            continue
        label = (row.get("preferredLabel_en") or "").strip().lower()
        for language in ("en", "fr"):
            text = (row.get(f"description_{language}") or "").strip()
            sentence = text.split(". ")[0].rstrip(".")
            if len(sentence.split()) >= 5 and label not in sentence.lower():
                pairs.append((sentence, uri, language))

    cv_lines = []
    cv_file = ROOT / "data" / "experiments" / "cv_style_sentences.jsonl"
    if cv_file.exists():
        for line in cv_file.open(encoding="utf-8"):
            if line.strip():
                row = json.loads(line)
                if row["uri"] in index:
                    cv_lines.append((row["line"], row["uri"], "cv"))
    print(f"{len(cv_lines)} CV-style lines", flush=True)

    skills = sorted({uri for _, uri, _ in pairs} | {uri for _, uri, _ in cv_lines})
    rng = random.Random(SEED)
    rng.shuffle(skills)
    cut = int(len(skills) * (1 - VAL_FRACTION))
    train_skills = set(skills[:cut])

    train = [(s, u, l) for s, u, l in pairs + cv_lines if u in train_skills]
    valcv = [(s, u, l) for s, u, l in cv_lines if u not in train_skills]
    rng.shuffle(valcv)
    valcv = valcv[:EVAL_SIZE]
    validation = [(s, u, l) for s, u, l in pairs if u not in train_skills]
    rng.shuffle(validation)
    validation = validation[:EVAL_SIZE]
    print(f"{len(pairs)} pairs over {len(skills)} skills -> "
          f"{len(train)} train / {len(validation)} val (split by skill)", flush=True)

    print("mining candidates with the bi-encoder (this is the part Kaggle skips)...",
          flush=True)
    train_sentences = [s for s, _, _ in train]
    train_candidates = np.zeros((len(train), MINE_K), dtype=np.int32)
    for start in range(0, len(train_sentences), 2000):
        chunk = train_sentences[start:start + 2000]
        similarity = extractor.similarity(chunk, batch_size=128)
        train_candidates[start:start + len(chunk)] = \
            np.argsort(-similarity, axis=1)[:, :MINE_K].astype(np.int32)
        print(f"    {min(start + 2000, len(train_sentences))}/{len(train_sentences)}",
              flush=True)

    val_sentences = [s for s, _, _ in validation]
    val_similarity = extractor.similarity(val_sentences, batch_size=128)
    val_candidates = np.argsort(-val_similarity, axis=1)[:, :TOP_K].astype(np.int32)

    def candidates_of(sentences):
        if not sentences:
            return np.zeros((0, TOP_K), dtype=np.int32)
        return np.argsort(-extractor.similarity(sentences, batch_size=128), axis=1)[:, :TOP_K].astype(np.int32)

    valcv_sentences = [s for s, _, _ in valcv]
    valcv_candidates = candidates_of(valcv_sentences)
    valcv_gold = np.array([index[u] for _, u, _ in valcv], dtype=np.int32)

    # the exam: hand-written sentences, several acceptable skills each, never trained on
    from scripts.eval_skills_by_field import CASES, gold_uris
    exam = [(sentence, sorted(index[u] for u in gold_uris(extractor, labels)))
            for cases in CASES.values() for sentence, labels in cases]
    exam_sentences = [s for s, _ in exam]
    exam_gold = np.full((len(exam), max(len(g) for _, g in exam)), -1, dtype=np.int32)
    for i, (_, gold) in enumerate(exam):
        exam_gold[i, :len(gold)] = gold
    exam_candidates = candidates_of(exam_sentences)
    leaked = set(exam_sentences) & {s for s, _, _ in train}
    assert not leaked, f"exam sentences in training: {leaked}"

    train_gold = np.array([index[u] for _, u, _ in train], dtype=np.int32)
    val_gold = np.array([index[u] for _, u, _ in validation], dtype=np.int32)

    baseline = {
        "bi_encoder_top1": float(np.mean(val_candidates[:, 0] == val_gold)),
        "bi_encoder_top5": float(np.mean([g in c[:5] for c, g in zip(val_candidates, val_gold)])),
        "retrieval_ceiling": float(np.mean([g in c for c, g in zip(val_candidates, val_gold)])),
        "mine_k": MINE_K, "top_k": TOP_K, "seed": SEED,
        "n_train": len(train), "n_val": len(validation), "n_skills": len(skills),
        "n_cv_lines": len(cv_lines), "n_valcv": len(valcv), "n_exam": len(exam),
        "bi_encoder_cv_top1": float(np.mean(valcv_candidates[:, 0] == valcv_gold)) if len(valcv) else None,
        "local_run_best_top1": 0.654,
        "note": "candidates mined with the fine-tuned retriever; split by skill uri",
    }
    print(f"  baseline top-1 {baseline['bi_encoder_top1']:.3f}  "
          f"top-5 {baseline['bi_encoder_top5']:.3f}  "
          f"ceiling {baseline['retrieval_ceiling']:.3f}")

    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        OUT / "prepared.npz",
        train_candidates=train_candidates, train_gold=train_gold,
        val_candidates=val_candidates, val_gold=val_gold,
        train_sentences=np.array(train_sentences, dtype=object),
        val_sentences=np.array(val_sentences, dtype=object),
        valcv_sentences=np.array(valcv_sentences, dtype=object), valcv_gold=valcv_gold,
        valcv_candidates=valcv_candidates,
        exam_sentences=np.array(exam_sentences, dtype=object), exam_gold=exam_gold,
        exam_candidates=exam_candidates,
        allow_pickle=True)
    (OUT / "labels.json").write_text(json.dumps(
        [extractor.info[u]["label"] for u in extractor.uris], ensure_ascii=False),
        encoding="utf-8")
    (OUT / "baseline.json").write_text(json.dumps(baseline, indent=2), encoding="utf-8")

    total = sum(f.stat().st_size for f in OUT.iterdir() if f.is_file())
    print(f"\nwritten to {OUT}")
    for f in sorted(OUT.iterdir()):
        if f.is_file():
            print(f"  {f.name:<16} {f.stat().st_size / 2**20:6.1f} MB")
    print(f"  {'TOTAL':<16} {total / 2**20:6.1f} MB   (instead of 1.1 GB of model)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
