"""Train the sentence -> ESCO competence cross-encoder. Standalone, for Kaggle.

Reads only what scripts/prepare_skill_linker_kaggle.py exported:

    prepared.npz   sentences, gold indices, and the candidate lists already
                   mined with the fine-tuned retriever
    labels.json    the 13,939 ESCO skill labels
    baseline.json  the bi-encoder scores this has to beat

So it needs neither the 1.1 GB retriever nor Neo4j: mining negatives and fixing
the candidate list are deterministic and were done once, locally.

Nothing generates text. The model scores a (sentence, competence) pair and
returns a number, over candidates the ESCO graph supplied, so it cannot invent a
skill that does not exist.

    python train_skill_linker_kaggle.py --data /kaggle/input/skill-linker \
        --out /kaggle/working/run --name ref
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from transformers import AutoModelForSequenceClassification, AutoTokenizer

PASSAGE_PREFIX = "passage: "


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", default=None,
                   help="folder holding prepared.npz; found automatically if omitted")
    p.add_argument("--out", default="/kaggle/working/run")
    p.add_argument("--name", default="ref")
    p.add_argument("--base", default="cross-encoder/mmarco-mMiniLMv2-L12-H384-v1")
    p.add_argument("--epochs", type=int, default=8, help="ceiling, not a target")
    # The rate must reach zero inside the window early stopping will use.
    # Decaying over the ceiling is what made the 20-epoch retriever run lose to
    # the 8-epoch one: it stopped while the rate was still high.
    p.add_argument("--decay-epochs", type=int, default=5)
    p.add_argument("--patience", type=int, default=2)
    p.add_argument("--min-delta", type=float, default=0.002)
    p.add_argument("--group-size", type=int, default=16)
    p.add_argument("--batch-groups", type=int, default=8)
    p.add_argument("--learning-rate", type=float, default=3e-5)
    p.add_argument("--weight-decay", type=float, default=0.01)
    p.add_argument("--warmup-ratio", type=float, default=0.1)
    p.add_argument("--max-length", type=int, default=256)
    p.add_argument("--seed", type=int, default=42)
    # parse_known_args, so pasting this file into a notebook cell still works:
    # a Jupyter kernel passes itself "-f /.../kernel-xxxx.json", which plain
    # parse_args rejects with SystemExit: 2.
    args, unknown = p.parse_known_args()
    if unknown:
        print(f"ignoring unrecognised arguments: {unknown}", flush=True)
    return args


def find_data():
    """Locate prepared.npz without being told where it is.

    A Kaggle dataset mounts under a folder named after the dataset, and often
    one level deeper if it was uploaded as a folder, so the path is not
    predictable. Searching for the file is more reliable than guessing it.
    """
    roots = [Path("/kaggle/input"), Path("/content"), Path.cwd(), Path.cwd().parent]
    for root in roots:
        if not root.exists():
            continue
        for found in sorted(root.glob("**/prepared.npz")):
            if (found.parent / "labels.json").exists():
                return found.parent
    searched = ", ".join(str(r) for r in roots if r.exists())
    listing = []
    if Path("/kaggle/input").exists():
        listing = [str(p) for p in Path("/kaggle/input").glob("*")]
    raise SystemExit(
        "prepared.npz not found.\n"
        f"  searched: {searched}\n"
        f"  /kaggle/input holds: {listing or 'nothing — add the dataset as an Input'}\n"
        "  pass --data /kaggle/input/<your-dataset> if it is somewhere else")


def score(tok, model, queries, passages, args):
    encoded = tok(queries, passages, truncation="only_first", max_length=args.max_length,
                  padding=True, return_tensors="pt").to(args.device)
    with torch.autocast("cuda", dtype=torch.float16, enabled=args.device == "cuda"):
        logits = model(**encoded).logits
    return (logits[:, 0] if logits.size(1) == 1 else logits[:, 1] - logits[:, 0]).float()


@torch.no_grad()
def evaluate(tok, model, labels, sentences, gold, candidates, args):
    model.eval()
    top1 = top5 = 0
    for start in range(0, len(sentences), args.batch_groups):
        chunk = list(range(start, min(start + args.batch_groups, len(sentences))))
        queries, passages = [], []
        for i in chunk:
            for j in candidates[i]:
                queries.append(sentences[i])
                passages.append(PASSAGE_PREFIX + labels[j])
        scores = score(tok, model, queries, passages, args)
        scores = scores.view(len(chunk), candidates.shape[1]).cpu().numpy()
        for position, i in enumerate(chunk):
            ranked = [candidates[i][j] for j in np.argsort(-scores[position])]
            top1 += ranked[0] == gold[i]
            top5 += gold[i] in ranked[:5]
    return top1 / len(sentences), top5 / len(sentences)


@torch.no_grad()
def evaluate_any(tok, model, labels, sentences, gold_sets, candidates, args):
    """Top-1 when several skills are acceptable (the hand-written exam): gold_sets
    is (n, m) with -1 padding."""
    model.eval()
    hits = 0
    for i, sentence in enumerate(sentences):
        scores = score(tok, model, [sentence] * len(candidates[i]),
                       [PASSAGE_PREFIX + labels[j] for j in candidates[i]], args).cpu().numpy()
        hits += int(candidates[i][int(np.argmax(scores))]) in {int(g) for g in gold_sets[i] if g >= 0}
    return hits / max(1, len(sentences))


def main() -> int:
    args = parse_args()
    args.device = "cuda" if torch.cuda.is_available() else "cpu"
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)

    data = Path(args.data) if args.data else find_data()
    print(f"[{args.name}] data: {data}", flush=True)
    blob = np.load(data / "prepared.npz", allow_pickle=True)
    labels = json.loads((data / "labels.json").read_text(encoding="utf-8"))
    baseline = json.loads((data / "baseline.json").read_text(encoding="utf-8"))

    train_sentences = list(blob["train_sentences"])
    train_gold = blob["train_gold"]
    train_candidates = blob["train_candidates"]
    val_sentences = list(blob["val_sentences"])
    val_gold = blob["val_gold"]
    val_candidates = blob["val_candidates"]
    # CV-style lines of the validation skills, and the hand-written exam (never trained on)
    has_cv = "valcv_sentences" in blob.files
    if has_cv:
        valcv_sentences, valcv_gold, valcv_candidates = (list(blob["valcv_sentences"]), blob["valcv_gold"],
                                                         blob["valcv_candidates"])
    has_exam = "exam_sentences" in blob.files
    if has_exam:
        exam_sentences, exam_gold, exam_candidates = (list(blob["exam_sentences"]), blob["exam_gold"],
                                                      blob["exam_candidates"])

    run = Path(args.out) / args.name
    run.mkdir(parents=True, exist_ok=True)
    print(f"[{args.name}] {len(train_sentences)} train / {len(val_sentences)} val "
          f"on {args.device}", flush=True)
    print(f"[{args.name}] baseline top-1 {baseline['bi_encoder_top1']:.3f}  "
          f"ceiling {baseline['retrieval_ceiling']:.3f}", flush=True)

    tok = AutoTokenizer.from_pretrained(args.base)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.base, num_labels=1, ignore_mismatched_sizes=True).to(args.device)

    decay, no_decay = [], []
    for name, parameter in model.named_parameters():
        if parameter.requires_grad:
            (no_decay if parameter.ndim == 1 or name.endswith(".bias")
             else decay).append(parameter)
    optimizer = torch.optim.AdamW(
        [{"params": decay, "weight_decay": args.weight_decay},
         {"params": no_decay, "weight_decay": 0.0}], lr=args.learning_rate)

    steps_per_epoch = len(train_sentences) // args.batch_groups
    horizon = steps_per_epoch * min(args.decay_epochs, args.epochs)
    warmup = int(horizon * args.warmup_ratio)
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda s: s / max(1, warmup) if s < warmup
        else max(0.0, (horizon - s) / max(1, horizon - warmup)))
    scaler = torch.amp.GradScaler("cuda", enabled=args.device == "cuda")
    targets = torch.zeros(args.batch_groups, dtype=torch.long, device=args.device)

    rng = random.Random(args.seed)
    order = list(range(len(train_sentences)))
    history, best = [], {"top1": -1.0, "epoch": -1}

    for epoch in range(args.epochs):
        model.train()
        rng.shuffle(order)
        started, running, seen = time.time(), 0.0, 0
        for start in range(0, len(order) - args.batch_groups + 1, args.batch_groups):
            queries, passages = [], []
            for i in order[start:start + args.batch_groups]:
                gold = int(train_gold[i])
                negatives = [int(j) for j in train_candidates[i] if int(j) != gold]
                chosen = rng.sample(negatives, min(args.group_size - 1, len(negatives)))
                for j in [gold, *chosen]:
                    queries.append(train_sentences[i])
                    passages.append(PASSAGE_PREFIX + labels[j])
            scores = score(tok, model, queries, passages, args)
            loss = F.cross_entropy(scores.view(args.batch_groups, args.group_size), targets)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
            schedule.step()
            optimizer.zero_grad(set_to_none=True)
            running += float(loss.detach())
            seen += 1
            if seen % 500 == 0:
                print(f"[{args.name}] epoch {epoch} step {seen}/{steps_per_epoch} "
                      f"loss {running / seen:.4f}", flush=True)

        top1, top5 = evaluate(tok, model, labels, val_sentences, val_gold,
                              val_candidates, args)
        row = {"epoch": epoch, "train_loss": running / max(1, seen),
               "val_top1": top1, "val_top5": top5,
               "epoch_minutes": round((time.time() - started) / 60, 1)}
        if has_cv:
            row["cv_top1"], row["cv_top5"] = evaluate(tok, model, labels, valcv_sentences, valcv_gold,
                                                      valcv_candidates, args)
        if has_exam:
            row["exam_top1"] = evaluate_any(tok, model, labels, exam_sentences, exam_gold, exam_candidates, args)
        print(f"[{args.name}]   CV-style top-1 {row.get('cv_top1', float('nan')):.3f}  "
              f"exam (30 hand-written) {row.get('exam_top1', float('nan')):.3f}", flush=True)
        # kept on both: the definitions (do not forget them) and the CV-style lines (the goal)
        top1 = (top1 + row["cv_top1"]) / 2 if has_cv else top1
        history.append(row)
        print(f"[{args.name}] epoch {epoch}: loss {row['train_loss']:.4f}  "
              f"top-1 {top1:.3f} (base {baseline['bi_encoder_top1']:.3f})  "
              f"top-5 {top5:.3f}  {row['epoch_minutes']} min", flush=True)

        # written every epoch, so a session that times out still leaves results
        (run / "metrics.json").write_text(json.dumps({
            "name": args.name, "baseline": baseline, "best": best,
            "history": history, "args": vars(args)}, indent=2, default=str),
            encoding="utf-8")

        if top1 > best["top1"] + args.min_delta:
            best = {"top1": top1, "top5": top5, "epoch": epoch}
            if (run / "best").exists():
                shutil.rmtree(run / "best")
            model.save_pretrained(run / "best")
            tok.save_pretrained(run / "best")
            print(f"[{args.name}]   saved", flush=True)
        elif epoch - best["epoch"] >= args.patience:
            print(f"[{args.name}] early stopping", flush=True)
            break

    gap = baseline["retrieval_ceiling"] - baseline["bi_encoder_top1"]
    closed = (best["top1"] - baseline["bi_encoder_top1"]) / gap if gap else 0.0
    (run / "metrics.json").write_text(json.dumps({
        "name": args.name, "baseline": baseline, "best": best,
        "gap_closed": round(closed, 3), "history": history,
        "args": vars(args)}, indent=2, default=str), encoding="utf-8")
    print(f"[{args.name}] BEST top-1 {best['top1']:.3f} at epoch {best['epoch']}, "
          f"{closed:.0%} of the gap to the ceiling", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
