"""What the activity tier actually reads off real CVs, and where the floor goes.

scripts/bench_skill_linker.py measures the cross-encoder on ESCO's own
descriptions, because that is the only labelled data this task has. Those are
definitional sentences, and they do not score like a CV bullet: that benchmark
can set the linker's probability threshold but it cannot set the retriever's
cosine floor, because the two inputs have different score distributions.

This measures the distribution the floor actually has to work on -- the activity
sentences the parser pulls from data/cvs/samples -- and prints every sentence a
candidate gate would admit, so the choice can be read rather than trusted.

It reports no precision, because there is no labelled CV data to compute one
against. That is the honest limit of this script and the reason the floor in
skills.py is documented as a judgement.

    python scripts/bench_cv_activity_gate.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CVS = ROOT / "data" / "cvs" / "samples"
OUT = ROOT / "report" / "metrics" / "cv_activity_gate.json"
FLOORS = (0.50, 0.55, 0.60, 0.65, 0.70)
PROBABILITIES = (0.50, 0.60, 0.70, 0.80, 0.90, 0.95)
PROBABILITY = 0.80       # only for the detailed listing at the end


def main() -> int:
    from src.cv_pipeline.cv_parser import pdf_text
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skill_linker import SkillLinker, softmax
    from src.cv_pipeline.skills import SkillExtractor

    linker = SkillLinker()
    if not linker.present:
        print(f"no checkpoint at {linker.model_dir} -- nothing to measure")
        return 1
    pdfs = sorted(CVS.glob("*.pdf"))
    if not pdfs:
        print(f"no CVs in {CVS}")
        return 1

    matcher = OccupationMatcher(use_reranker=False)
    extractor = SkillExtractor(encoder=matcher.retriever, linker=None)

    rows = []
    for pdf in pdfs:
        sentences = extractor.activity_sentences(pdf_text(pdf))
        if not sentences:
            continue
        similarity = extractor.similarity(sentences)
        candidates = np.argsort(-similarity, axis=1)[:, :20]
        cosine = np.take_along_axis(similarity, candidates[:, :1], axis=1)[:, 0]
        logits = linker.rank(sentences, candidates, extractor.labels_en)
        probabilities = softmax(logits, axis=1)
        for position, sentence in enumerate(sentences):
            pick = int(np.argmax(logits[position]))
            rows.append({
                "cv": pdf.name,
                "sentence": sentence,
                "cosine": float(cosine[position]),
                "probability": float(probabilities[position][pick]),
                "retriever_pick": extractor.labels_en[int(candidates[position][0])],
                "linker_pick": extractor.labels_en[int(candidates[position][pick])],
            })

    cosines = np.array([r["cosine"] for r in rows])
    print(f"{len(rows)} activity sentences from {len(pdfs)} CVs\n")
    print("best cosine against the 13,939 ESCO skills, on real CV lines")
    percentiles = {}
    for quantile in (10, 25, 50, 75, 90, 95, 99):
        value = float(np.percentile(cosines, quantile))
        percentiles[f"p{quantile}"] = round(value, 3)
        print(f"  p{quantile:<3} {value:.3f}")

    # The probability distribution does not survive the move from ESCO's
    # descriptions to CV text either, so it has to be read here too and not
    # carried over from scripts/bench_skill_linker.py.
    probabilities = np.array([r["probability"] for r in rows])
    print("\nlinker probability on the lines that pass a 0.60 floor")
    past_floor = probabilities[cosines >= 0.60]
    for quantile in (25, 50, 75, 90):
        print(f"  p{quantile:<3} {float(np.percentile(past_floor, quantile)):.3f}")
    print(f"  ({len(past_floor)} lines)")

    print("\ncompetences read, floor (rows) x probability (columns)")
    header = "  ".join(f"{p:>5.2f}" for p in PROBABILITIES)
    print(f"  {'floor':>6} {'past':>5}  {header}")
    summary = {}
    for floor in FLOORS:
        past = int(np.sum(cosines >= floor))
        counts = [sum(1 for r in rows if r["cosine"] >= floor
                      and r["probability"] >= p) for p in PROBABILITIES]
        summary[f"{floor:.2f}"] = {
            "lines_past_floor": past,
            "competences_read": dict(zip((f"{p:.2f}" for p in PROBABILITIES),
                                         counts))}
        cells = "  ".join(f"{c:>5}" for c in counts)
        print(f"  {floor:>6.2f} {past:>5}  {cells}")

    from src.cv_pipeline.skills import LINKER_COSINE_FLOOR, LINKER_THRESHOLD
    print(f"\nchosen: cosine >= {LINKER_COSINE_FLOOR:.2f} and probability >= "
          f"{LINKER_THRESHOLD:.2f}. Everything it admits, to be read by eye:")
    admitted = [r for r in rows if r["cosine"] >= LINKER_COSINE_FLOOR
                and r["probability"] >= LINKER_THRESHOLD]
    for row in sorted(admitted, key=lambda r: -r["cosine"]):
        print(f"  cos {row['cosine']:.3f}  p {row['probability']:.2f}  "
              f"{row['linker_pick'][:34]:<34} | {row['cv'][:16]:<16} "
              f"| {row['sentence'][:50]}")

    print(f"\n{len(admitted)} competences from {len(pdfs)} CVs. The activity tier "
          "is deliberately quiet:")
    print("a competence it reads wrong is reported as held, which hides a real gap.")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "n_cvs": len(pdfs), "n_sentences": len(rows),
        "cosine_percentiles": percentiles,
        "probabilities": list(PROBABILITIES),
        "by_floor": summary,
        "chosen": {"cosine_floor": LINKER_COSINE_FLOOR,
                   "probability": LINKER_THRESHOLD,
                   "competences_read": len(admitted)},
        "admitted": sorted(admitted, key=lambda r: -r["cosine"]),
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwritten: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
