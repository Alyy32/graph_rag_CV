"""Does the trained cross-encoder choose better than the retriever? Measured.

The retriever finds; the cross-encoder chooses. This measures only the choosing,
on skills the cross-encoder never saw, and answers five questions:

  1. does the local engine reproduce the Kaggle validation number?
     A mismatch means the inference formats drifted from the training ones,
     which is silent and expensive, so it is checked first.
  2. how much does re-ranking buy on every held-out pair, not just the 1,200
     Kaggle sampled, and does it survive in French?
  3. when it overrules the retriever, how often is it right to?
  4. DOES IT KNOW WHEN TO REFUSE? Every accuracy above is conditional on the
     right answer existing in the candidate list. On a real CV most lines
     demonstrate no ESCO competence at all -- a company name, a date, a degree
     -- and a model that always picks something will link them to nonsense.
     This is measured by taking the same sentences and removing the correct
     answer from the pool: a gate worth using refuses those.
  5. what gate does the extractor need, given 4?

The split is reproduced here exactly as scripts/prepare_skill_linker_kaggle.py
drew it -- same seed, same call order -- so "held out" means held out.

    python scripts/bench_skill_linker.py
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# these three must match prepare_skill_linker_kaggle.py or the split is not the
# split the model was trained against
SEED = 42
VAL_FRACTION = 0.1
EVAL_SIZE = 1200
TOP_K = 20

COSINE_FLOORS = (0.0, 0.50, 0.55, 0.60, 0.65, 0.70)
PROBABILITIES = (0.50, 0.70, 0.80, 0.90, 0.95)

OUT = ROOT / "report" / "metrics" / "skill_linker_bench.json"


def build_pairs(extractor, index):
    """Rebuild the (sentence, skill, language) pairs, in prepare's own order."""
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
    return pairs


def accuracy(name, gold, candidates, order, out):
    """Accuracy of a ranking, where `order` re-orders each candidate row."""
    ranked = np.take_along_axis(candidates, order, axis=1)
    top1 = float(np.mean(ranked[:, 0] == gold))
    top5 = float(np.mean([g in row[:5] for g, row in zip(gold, ranked)]))
    print(f"  {name:<34} top-1 {top1:.4f}   top-5 {top5:.4f}")
    out[name] = {"top1": round(top1, 4), "top5": round(top5, 4), "n": len(gold)}
    return top1


def main() -> int:
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skill_linker import SkillLinker, softmax
    from src.cv_pipeline.skills import SkillExtractor

    linker = SkillLinker()
    if not linker.present:
        print(f"no checkpoint at {linker.model_dir} -- nothing to measure")
        return 1

    matcher = OccupationMatcher(use_reranker=False)
    extractor = SkillExtractor(encoder=matcher.retriever, linker=None)
    index = {uri: i for i, uri in enumerate(extractor.uris)}
    labels = extractor.labels_en

    pairs = build_pairs(extractor, index)
    skills = sorted({uri for _, uri, _ in pairs})
    rng = random.Random(SEED)
    rng.shuffle(skills)
    train_skills = set(skills[:int(len(skills) * (1 - VAL_FRACTION))])

    held_out = [p for p in pairs if p[1] not in train_skills]
    # the same rng, used in the same order, so this is literally Kaggle's set
    kaggle_val = list(held_out)
    rng.shuffle(kaggle_val)
    kaggle_val = kaggle_val[:EVAL_SIZE]

    print(f"{len(pairs)} pairs over {len(skills)} skills")
    print(f"{len(held_out)} pairs on {len(skills) - len(train_skills)} held-out "
          f"skills; Kaggle validated on {len(kaggle_val)} of them")
    print(f"linker: {linker.model_dir.name} on {linker.device}\n")

    sentences = [s for s, _, _ in held_out]
    gold = np.array([index[u] for _, u, _ in held_out])
    languages = np.array([lang for _, _, lang in held_out])

    # TOP_K + 1 candidates, so removing the gold one still leaves TOP_K
    print("retrieving candidates...", flush=True)
    width = TOP_K + 1
    pool = np.zeros((len(sentences), width), dtype=np.int32)
    pool_cosine = np.zeros((len(sentences), width), dtype=np.float32)
    for start in range(0, len(sentences), 2000):
        chunk = sentences[start:start + 2000]
        similarity = extractor.similarity(chunk, batch_size=128)
        order = np.argsort(-similarity, axis=1)[:, :width]
        pool[start:start + len(chunk)] = order.astype(np.int32)
        pool_cosine[start:start + len(chunk)] = np.take_along_axis(
            similarity, order, axis=1)

    candidates, cosine = pool[:, :TOP_K], pool_cosine[:, :TOP_K]

    print("re-ranking...", flush=True)
    started = time.time()
    logits = linker.rank(sentences, candidates, labels)
    elapsed = time.time() - started
    probabilities = softmax(logits, axis=1)
    confidence = np.max(probabilities, axis=1)

    bi_order = np.tile(np.arange(TOP_K), (len(sentences), 1))
    ce_order = np.argsort(-logits, axis=1)

    results = {
        "checkpoint": linker.model_dir.name,
        "n_pairs": len(pairs), "n_skills": len(skills),
        "n_held_out_pairs": len(held_out),
        "n_held_out_skills": len(skills) - len(train_skills),
        "top_k": TOP_K, "seed": SEED,
        "seconds_per_1000_sentences": round(elapsed / len(sentences) * 1000, 2),
    }

    # ---------------------------------------------------- 1. Kaggle parity
    print("=== 1. PARITY WITH KAGGLE (same 1,200 pairs) ===")
    keys = set(kaggle_val)
    mask = np.array([p in keys for p in held_out])
    parity = {}
    accuracy("bi-encoder", gold[mask], candidates[mask], bi_order[mask], parity)
    kaggle_local = accuracy("cross-encoder", gold[mask], candidates[mask],
                            ce_order[mask], parity)
    print("  kaggle reported                    top-1 0.6667   top-5 0.8633")
    drift = abs(kaggle_local - 0.6667)
    print(f"  drift {drift:.4f} " +
          ("(formats match)" if drift < 0.01 else "<-- FORMATS HAVE DRIFTED"))
    parity.update({"kaggle_top1": 0.6667, "drift": round(drift, 4)})
    results["parity"] = parity

    # ------------------------------------------- 2. every held-out pair
    print(f"\n=== 2. ALL {len(held_out)} HELD-OUT PAIRS ===")
    allp = {}
    bi_top1 = accuracy("bi-encoder", gold, candidates, bi_order, allp)
    ce_top1 = accuracy("cross-encoder", gold, candidates, ce_order, allp)
    ceiling = float(np.mean([g in row for g, row in zip(gold, candidates)]))
    closed = (ce_top1 - bi_top1) / (ceiling - bi_top1)
    standard_error = (ce_top1 * (1 - ce_top1) / len(held_out)) ** 0.5
    print(f"  retrieval ceiling                  top-1 {ceiling:.4f}")
    print(f"  gap closed                         {closed:.1%}")
    print(f"  gain +{ce_top1 - bi_top1:.4f}  (standard error {standard_error:.4f}, "
          f"{(ce_top1 - bi_top1) / standard_error:.1f} SE)")
    allp.update({"ceiling": round(ceiling, 4), "gap_closed": round(closed, 3),
                 "gain": round(ce_top1 - bi_top1, 4),
                 "standard_error": round(standard_error, 4)})
    results["all_held_out"] = allp

    # --------------------------------- 2b. the pairs no selection ever touched
    #
    # Everything above is reported on a pool that includes the 1,200 Kaggle
    # validated on -- and those 1,200 chose the early-stopping epoch AND the
    # winning configuration out of four. Taking the best of four noisy numbers
    # on one set biases that number upward: the winner's curse. The only way to
    # know by how much is to score pairs that no decision was ever made on.
    #
    # Two cuts, because they answer different questions:
    #   untouched pairs   never scored during selection, but a skill's English
    #                     description may have been in the 1,200 while its
    #                     French one landed here
    #   untouched skills  the stricter cut: no pair of this skill was in the
    #                     1,200 at all, so the skill itself is new to selection
    print("\n=== 2b. PAIRS NO SELECTION EVER TOUCHED ===")
    print(f"  selection used {int(mask.sum())} pairs (early stopping + picking "
          "group32 out of four)")
    selected_skills = {held_out[i][1] for i in np.where(mask)[0]}
    untouched_skill = np.array([p[1] not in selected_skills for p in held_out])
    cuts = {}
    for name, where in (("untouched pairs", ~mask),
                        ("untouched skills", untouched_skill)):
        if where.sum() < 50:
            print(f"  {name}: only {int(where.sum())} pairs, too few to report")
            continue
        sub = {}
        base = accuracy(f"{name}: bi-encoder ({int(where.sum())})", gold[where],
                        candidates[where], bi_order[where], sub)
        here = accuracy(f"{name}: cross-encoder", gold[where], candidates[where],
                        ce_order[where], sub)
        error = (here * (1 - here) / int(where.sum())) ** 0.5
        sub["gain"] = round(here - base, 4)
        sub["standard_error"] = round(error, 4)
        sub["vs_selection_set"] = round(here - parity["cross-encoder"]["top1"], 4)
        print(f"    gain +{here - base:.4f}   vs the 1,200 used for selection "
              f"{here - parity['cross-encoder']['top1']:+.4f} "
              f"(standard error {error:.4f})")
        cuts[name] = sub
    results["untouched_by_selection"] = cuts

    print("\n  by language")
    per_language = {}
    for language in ("en", "fr"):
        where = languages == language
        sub = {}
        accuracy(f"{language}: bi-encoder ({where.sum()})", gold[where],
                 candidates[where], bi_order[where], sub)
        accuracy(f"{language}: cross-encoder", gold[where], candidates[where],
                 ce_order[where], sub)
        per_language[language] = sub
    results["by_language"] = per_language

    # --------------------------------------------- 3. overruling the retriever
    print("\n=== 3. WHEN IT OVERRULES THE RETRIEVER ===")
    bi_top = candidates[:, 0]
    ce_top = np.take_along_axis(candidates, ce_order[:, :1], axis=1)[:, 0]
    changed = bi_top != ce_top
    fixed = int(np.sum(changed & (ce_top == gold)))
    broken = int(np.sum(changed & (bi_top == gold)))
    print(f"  changed its mind on {changed.sum()} of {len(held_out)} sentences "
          f"({changed.mean():.1%})")
    print(f"    wrong -> right   {fixed}")
    print(f"    right -> wrong   {broken}")
    print(f"    wrong -> wrong   {int(changed.sum()) - fixed - broken}")
    print(f"    net              {fixed - broken:+d}  "
          f"({fixed / max(1, fixed + broken):.1%} of its swaps are good)")
    results["overrules"] = {"changed": int(changed.sum()), "fixed": fixed,
                            "broken": broken, "net": fixed - broken}

    # ------------------------------------------------ 4. does it know to refuse
    #
    # The same sentences, with the right answer deleted from the pool. A CV line
    # that demonstrates no competence looks like this to the model: twenty
    # plausible-ish candidates, none correct. Whatever it does here is what it
    # will do on "DevOps Engineer Sep. 2023 - Mar. 2024".
    print("\n=== 4. WITH THE CORRECT ANSWER REMOVED ===")
    reachable = np.array([g in row for g, row in zip(gold, candidates)])
    absent = np.zeros((len(sentences), TOP_K), dtype=np.int32)
    absent_cosine = np.zeros((len(sentences), TOP_K), dtype=np.float32)
    for i in range(len(sentences)):
        keep = pool[i] != gold[i]
        absent[i] = pool[i][keep][:TOP_K]
        absent_cosine[i] = pool_cosine[i][keep][:TOP_K]
    print(f"  {reachable.sum()} sentences whose answer was reachable at all; "
          "their pools now hold 20 wrong candidates", flush=True)
    absent_logits = linker.rank(sentences, absent, labels)
    absent_confidence = np.max(softmax(absent_logits, axis=1), axis=1)

    for threshold in PROBABILITIES:
        rate = float(np.mean(absent_confidence[reachable] >= threshold))
        print(f"    probability >= {threshold:.2f}  still accepts {rate:.1%} "
              "of them")
    print("  a probability is relative to the other 19 candidates, so a pool with")
    print("  no right answer in it can still produce a confident winner. The")
    print("  retriever's cosine is the only absolute signal available.")
    results["absent_gold"] = {
        f"{t:.2f}": round(float(np.mean(absent_confidence[reachable] >= t)), 3)
        for t in PROBABILITIES}

    # --------------------------------------------------------- 5. the gate
    print("\n=== 5. THE GATE: cosine floor x linker probability ===")
    print("  accept = retriever's best cosine >= floor AND linker probability >= p")
    print("  precision on the pairs it accepts, and the share of answer-less")
    print("  pools it wrongly accepts (lower is better)\n")
    correct_ce = ce_top == gold
    correct_bi = bi_top == gold

    def sweep(where, title):
        """The grid, restricted to a subset of the pairs."""
        print(f"\n  {title} ({int(where.sum())} pairs)")
        print(f"  {'floor':>6} {'p':>5} | {'accept':>7} {'prec':>6} {'yield':>6} "
              f"| {'false accept':>12}")
        print("  " + "-" * 56)
        out = {}
        for floor in COSINE_FLOORS:
            for probability in PROBABILITIES:
                keep = where & (cosine[:, 0] >= floor) & (confidence >= probability)
                bad = (where & reachable & (absent_cosine[:, 0] >= floor)
                       & (absent_confidence >= probability))
                scale = max(1, int(where.sum()))
                reach = max(1, int((where & reachable).sum()))
                row = {"accepted": round(float(keep.sum() / scale), 3),
                       "precision": round(float(correct_ce[keep].mean())
                                          if keep.sum() else 0.0, 3),
                       "yield": round(float((correct_ce & keep).sum() / scale), 3),
                       "false_accept": round(float(bad.sum() / reach), 3)}
                out[f"{floor:.2f}/{probability:.2f}"] = row
                print(f"  {floor:>6.2f} {probability:>5.2f} | {row['accepted']:>7.3f} "
                      f"{row['precision']:>6.3f} {row['yield']:>6.3f} "
                      f"| {row['false_accept']:>12.3f}")
        return out

    everything = np.ones(len(held_out), dtype=bool)
    results["gate_grid"] = sweep(everything, "all pairs")

    # One threshold cannot serve both languages. The candidate labels are
    # English, so a French query has to cross a language gap that an English one
    # does not, and the margin it wins by is smaller -- which is exactly what the
    # probability measures. Swept separately, or the French half is silently
    # starved by a threshold tuned on the English half.
    print("\n  --- the same grid, per language ---")
    results["gate_grid_by_language"] = {
        language: sweep(languages == language, f"{language} only")
        for language in ("en", "fr")}

    old = {"accepted": round(float((cosine[:, 0] >= 0.70).mean()), 3),
           "precision": round(float(correct_bi[cosine[:, 0] >= 0.70].mean()), 3),
           "yield": round(float((correct_bi & (cosine[:, 0] >= 0.70)).mean()), 3),
           "false_accept": round(float(np.mean(
               absent_cosine[reachable][:, 0] >= 0.70)), 3)}
    print(f"\n  old gate (cosine >= 0.70, retriever's own pick): "
          f"accept {old['accepted']:.3f} prec {old['precision']:.3f} "
          f"yield {old['yield']:.3f} false accept {old['false_accept']:.3f}")
    results["gate_old_cosine_070"] = old

    print("\n=== 6. WHAT IT FIXED (highest confidence swaps) ===")
    where = np.where(changed & (ce_top == gold))[0]
    for i in where[np.argsort(-confidence[where])][:5]:
        print(f"  {confidence[i]:.2f}  {held_out[i][0][:58]}")
        print(f"        retriever {labels[bi_top[i]][:44]}")
        print(f"        linker    {labels[ce_top[i]][:44]}  <- correct")

    print("\n=== 7. WHAT IT BROKE (highest confidence) ===")
    where = np.where(changed & (bi_top == gold))[0]
    for i in where[np.argsort(-confidence[where])][:4]:
        print(f"  {confidence[i]:.2f}  {held_out[i][0][:58]}")
        print(f"        retriever {labels[bi_top[i]][:44]}  <- correct")
        print(f"        linker    {labels[ce_top[i]][:44]}")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nwritten: {OUT.relative_to(ROOT)}")
    print(f"re-ranking cost: {results['seconds_per_1000_sentences']} s "
          "per 1000 sentences")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
