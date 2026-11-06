"""Train a cross-encoder to say which ESCO competence a sentence of work demonstrates.

Why this exists. A CV's experience section describes activities; ESCO essential
skills are competences. The bi-encoder retrieves the right competence inside its
top 20 for 92.1% of sentences but picks it first only 62.4% of the time, so
thirty points sit in the choosing, not in the search
(scripts/bench_sentence_reranker.py). The existing occupation re-ranker makes it
worse, because it was trained on a different task.

Nothing here generates text. The model reads a (sentence, competence) pair and
returns a number; its candidates come from the ESCO graph, so it cannot invent a
skill that does not exist.

Supervision is free: every ESCO skill carries a one-sentence description of the
activity it is, in English and in French, which gives 27k labelled pairs without
annotating anything.

    python training/train_skill_linker.py
    python training/train_skill_linker.py --epochs 5 --patience 2

The split is by SKILL, never by pair: a skill's English and French descriptions
must not land on opposite sides, or validation would be scoring memorisation.
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BASE_MODEL = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
OUT_DIR = ROOT / "data" / "experiments" / "skill_linker"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", default=BASE_MODEL,
                   help="starting checkpoint, or models/reranker for the local one")
    p.add_argument("--epochs", type=int, default=20, help="ceiling, not a target")
    # The learning rate must reach zero within the window early stopping actually
    # uses. Decaying it over the full ceiling is what made the 20-epoch retriever
    # run score 0.6989 against 0.7103 for the 8-epoch one: it stopped while the
    # rate was still high and never settled. Horizon and ceiling are separate.
    p.add_argument("--decay-epochs", type=int, default=6,
                   help="epochs the LR decays over, independent of --epochs")
    p.add_argument("--patience", type=int, default=3)
    p.add_argument("--min-delta", type=float, default=0.002)
    p.add_argument("--group-size", type=int, default=16, help="1 positive + negatives")
    p.add_argument("--batch-groups", type=int, default=8)
    p.add_argument("--mine-k", type=int, default=40, help="pool of hard negatives")
    p.add_argument("--top-k", type=int, default=20, help="candidates re-scored at eval")
    p.add_argument("--learning-rate", type=float, default=3e-5)
    p.add_argument("--weight-decay", type=float, default=0.01)
    p.add_argument("--warmup-ratio", type=float, default=0.1)
    p.add_argument("--max-length", type=int, default=256)
    p.add_argument("--val-fraction", type=float, default=0.1)
    p.add_argument("--eval-size", type=int, default=1200, help="val sentences scored")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--output-dir", default=str(OUT_DIR))
    return p.parse_args()


def build_pairs(extractor):
    """(sentence, skill uri) from the English and French activity descriptions."""
    pairs = []
    for row in extractor.rows:
        uri = row["conceptUri"].strip()
        if uri not in extractor.info:
            continue
        label = (row.get("preferredLabel_en") or "").strip().lower()
        for language in ("en", "fr"):
            text = (row.get(f"description_{language}") or "").strip()
            sentence = text.split(". ")[0].rstrip(".")
            # a description that just repeats the label teaches nothing
            if len(sentence.split()) >= 5 and label not in sentence.lower():
                pairs.append((sentence, uri))
    return pairs


def score_pairs(tok, model, queries, passages, args, train: bool):
    encoded = tok(queries, passages, truncation="only_first", max_length=args.max_length,
                  padding=True, return_tensors="pt").to(args.device)
    with torch.autocast("cuda", dtype=torch.float16, enabled=args.device == "cuda"):
        logits = model(**encoded).logits
    return logits[:, 0].float() if logits.size(1) == 1 else (logits[:, 1] - logits[:, 0]).float()


@torch.no_grad()
def evaluate(tok, model, extractor, sentences, gold, candidates, args):
    """top-1 / top-5 after re-scoring the retrieved candidates."""
    model.eval()
    top1 = top5 = 0
    for start in range(0, len(sentences), args.batch_groups):
        chunk = list(range(start, min(start + args.batch_groups, len(sentences))))
        queries, passages = [], []
        for i in chunk:
            for j in candidates[i]:
                queries.append(sentences[i])
                passages.append(extractor.passage_of(j))
        scores = score_pairs(tok, model, queries, passages, args, train=False)
        scores = scores.view(len(chunk), args.top_k).cpu().numpy()
        for position, i in enumerate(chunk):
            order = np.argsort(-scores[position])
            ranked = [candidates[i][j] for j in order]
            top1 += ranked[0] == gold[i]
            top5 += gold[i] in ranked[:5]
    return top1 / len(sentences), top5 / len(sentences)


def main() -> int:
    args = parse_args()
    args.device = "cuda" if torch.cuda.is_available() else "cpu"
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)

    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    from src.cv_pipeline.match import OccupationMatcher
    from src.cv_pipeline.skills import PASSAGE_PREFIX, SkillExtractor

    matcher = OccupationMatcher(use_reranker=False)
    extractor = SkillExtractor(encoder=matcher.retriever)
    extractor.passage_of = lambda i: PASSAGE_PREFIX + extractor.info[extractor.uris[i]]["label"]
    index = {uri: i for i, uri in enumerate(extractor.uris)}

    pairs = build_pairs(extractor)
    # split by SKILL so a skill's two languages never straddle the split
    skills = sorted({uri for _, uri in pairs})
    rng = random.Random(args.seed)
    rng.shuffle(skills)
    cut = int(len(skills) * (1 - args.val_fraction))
    train_skills, val_skills = set(skills[:cut]), set(skills[cut:])
    train_pairs = [p for p in pairs if p[1] in train_skills]
    val_pairs = [p for p in pairs if p[1] in val_skills]
    rng.shuffle(val_pairs)
    val_pairs = val_pairs[:args.eval_size]
    print(f"{len(pairs)} pairs over {len(skills)} skills -> "
          f"{len(train_pairs)} train / {len(val_pairs)} val (split by skill)", flush=True)

    print("retrieving candidates with the bi-encoder...", flush=True)
    train_sim = extractor.similarity([s for s, _ in train_pairs], batch_size=128)
    train_pool = np.argsort(-train_sim, axis=1)[:, :args.mine_k]
    del train_sim

    val_sentences = [s for s, _ in val_pairs]
    val_gold = [index[u] for _, u in val_pairs]
    val_sim = extractor.similarity(val_sentences, batch_size=128)
    val_candidates = np.argsort(-val_sim, axis=1)[:, :args.top_k]
    del val_sim

    base_top1 = float(np.mean([c[0] == g for c, g in zip(val_candidates, val_gold)]))
    base_top5 = float(np.mean([g in c[:5] for c, g in zip(val_candidates, val_gold)]))
    ceiling = float(np.mean([g in c for c, g in zip(val_candidates, val_gold)]))
    print(f"  bi-encoder baseline: top-1 {base_top1:.3f}  top-5 {base_top5:.3f}")
    print(f"  gold inside top-{args.top_k}: {ceiling:.3f}  (ceiling)", flush=True)

    tok = AutoTokenizer.from_pretrained(args.base)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.base, num_labels=1, ignore_mismatched_sizes=True).to(args.device)

    decay, no_decay = [], []
    for name, parameter in model.named_parameters():
        if not parameter.requires_grad:
            continue
        (no_decay if parameter.ndim == 1 or name.endswith(".bias") else decay).append(parameter)
    optimizer = torch.optim.AdamW(
        [{"params": decay, "weight_decay": args.weight_decay},
         {"params": no_decay, "weight_decay": 0.0}], lr=args.learning_rate)
    steps_per_epoch = len(train_pairs) // args.batch_groups
    # decay horizon, not the ceiling: the rate reaches zero inside the window
    # early stopping is likely to use, and stays there if training runs longer
    horizon = steps_per_epoch * min(args.decay_epochs, args.epochs)
    warmup = int(horizon * args.warmup_ratio)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda s: s / max(1, warmup) if s < warmup
        else max(0.0, (horizon - s) / max(1, horizon - warmup)))
    print(f"  LR: warmup {warmup} steps, decays to zero by epoch "
          f"{min(args.decay_epochs, args.epochs)}, ceiling {args.epochs} epochs",
          flush=True)
    scaler = torch.amp.GradScaler("cuda", enabled=args.device == "cuda")
    labels = torch.zeros(args.batch_groups, dtype=torch.long, device=args.device)

    run_dir = Path(args.output_dir) / (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_seed{args.seed}")
    run_dir.mkdir(parents=True, exist_ok=True)
    history, best = [], {"top1": -1.0, "epoch": -1}
    order = list(range(len(train_pairs)))

    for epoch in range(args.epochs):
        model.train()
        rng.shuffle(order)
        started, running, seen = time.time(), 0.0, 0
        for start in range(0, len(order) - args.batch_groups + 1, args.batch_groups):
            queries, passages = [], []
            for i in order[start:start + args.batch_groups]:
                sentence, uri = train_pairs[i]
                gold = index[uri]
                negatives = [int(j) for j in train_pool[i] if int(j) != gold]
                chosen = rng.sample(negatives, min(args.group_size - 1, len(negatives)))
                for j in [gold, *chosen]:
                    queries.append(sentence)
                    passages.append(extractor.passage_of(j))
            scores = score_pairs(tok, model, queries, passages, args, True)
            loss = F.cross_entropy(scores.view(args.batch_groups, args.group_size), labels)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
            schedule.step()
            optimizer.zero_grad(set_to_none=True)
            running += float(loss.detach())
            seen += 1
            if seen % 400 == 0:
                print(f"    epoch {epoch} step {seen}/{steps_per_epoch} "
                      f"loss {running / seen:.4f}", flush=True)

        top1, top5 = evaluate(tok, model, extractor, val_sentences, val_gold,
                              val_candidates, args)
        row = {"epoch": epoch, "train_loss": running / max(1, seen),
               "val_top1": top1, "val_top5": top5,
               "epoch_seconds": round(time.time() - started, 1)}
        history.append(row)
        print(f"  epoch {epoch}: loss {row['train_loss']:.4f}  "
              f"val top-1 {top1:.3f} (baseline {base_top1:.3f})  top-5 {top5:.3f}  "
              f"{row['epoch_seconds'] / 60:.1f} min", flush=True)

        if top1 > best["top1"] + args.min_delta:
            best = {"top1": top1, "top5": top5, "epoch": epoch}
            if (run_dir / "best").exists():
                shutil.rmtree(run_dir / "best")
            model.save_pretrained(run_dir / "best")
            tok.save_pretrained(run_dir / "best")
            print(f"    saved (best so far)", flush=True)
        elif epoch - best["epoch"] >= args.patience:
            print(f"  early stopping: no gain above {args.min_delta} "
                  f"for {args.patience} epochs", flush=True)
            break

    report = {
        "base_model": args.base,
        "pairs": len(pairs), "train_pairs": len(train_pairs), "val_pairs": len(val_pairs),
        "split": "by skill uri",
        "bi_encoder_baseline": {"top1": base_top1, "top5": base_top5},
        "retrieval_ceiling": ceiling,
        "best": best, "history": history,
        "args": {k: v for k, v in vars(args).items()},
    }
    (run_dir / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nbest: epoch {best['epoch']}, top-1 {best['top1']:.3f} "
          f"(baseline {base_top1:.3f}, ceiling {ceiling:.3f})")
    print(f"written: {run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
