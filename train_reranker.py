"""Stage 2: cross-encoder re-ranker on top of the stage-1 retriever (train_occupation_v2.py).

Pipeline:  CV experience --retriever--> top-K ESCO occupations --cross-encoder--> re-ordered top-K

The cross-encoder reads (experience, occupation) *together*, so it can compare details that
a bi-encoder squeezes into one vector. It is trained listwise on the retriever's own hard
candidates (gold + N-1 confusable occupations) and selected on validation; the interpolation
weight between retriever and re-ranker scores is also tuned on validation only.
Test is evaluated once at the end.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import torch
import torch.nn.functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_occupation_v2 as stage1  # noqa: E402

ON_KAGGLE = stage1.ON_KAGGLE


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--retriever", type=Path, required=True, help="stage-1 best_checkpoint folder")
    p.add_argument("--reranker-model", default="cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
                   help="multilingual cross-encoder; on a Kaggle T4 try BAAI/bge-reranker-v2-m3")
    p.add_argument("--data-dir", type=Path, default=None)
    p.add_argument("--occupations-csv", type=Path, default=None)
    p.add_argument("--output-dir", type=Path, default=None)
    p.add_argument("--top-k", type=int, default=20, help="candidates re-ranked at inference")
    p.add_argument("--mine-k", type=int, default=30, help="retriever depth for training negatives")
    p.add_argument("--group-size", type=int, default=16, help="gold + group_size-1 negatives per row")
    p.add_argument("--batch-groups", type=int, default=8)
    p.add_argument("--epochs", type=int, default=3)
    p.add_argument("--learning-rate", type=float, default=3e-5)
    p.add_argument("--weight-decay", type=float, default=0.01)
    p.add_argument("--warmup-ratio", type=float, default=0.1)
    p.add_argument("--max-length", type=int, default=256)
    p.add_argument("--eval-batch-size", type=int, default=256)
    p.add_argument("--freeze-embeddings", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--gradient-checkpointing", action="store_true")
    p.add_argument("--alt-label-prob", type=float, default=0.2)
    p.add_argument("--max-train-rows", type=int, default=None, help="debug: subsample train")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--amp", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--skip-test", action="store_true")
    p.add_argument("--zip-checkpoint", action=argparse.BooleanOptionalAction, default=ON_KAGGLE)
    args = p.parse_args()
    if ON_KAGGLE and not torch.cuda.is_available():
        raise SystemExit("No GPU! In Kaggle: right panel > Session options > Accelerator = GPU T4 x2, then restart.")
    args.amp = args.amp and args.device.startswith("cuda")
    print(f"device: {args.device}"
          + (f" ({torch.cuda.get_device_name(0)})" if args.device.startswith("cuda") else " (CPU - slow!)"),
          flush=True)
    return args


# ------------------------------------------------------------------ retrieval
@torch.no_grad()
def retrieve(model, rows, labels, pool, cfg, depth):
    pool_vec = stage1.encode_all(model, [labels.eval_text(u) for u in pool], cfg.device,
                                 cfg.eval_batch_size, cfg.amp)
    text_vec = stage1.encode_all(model, [r["_input"] for r in rows], cfg.device,
                                 cfg.eval_batch_size, cfg.amp)
    index = {u: i for i, u in enumerate(pool)}
    out = []
    for start in range(0, len(rows), 1024):
        scores = text_vec[start:start + 1024] @ pool_vec.T
        gold = torch.tensor([index[r["occupation_uri"]] for r in rows[start:start + 1024]],
                            device=scores.device)
        ranks = (scores > scores.gather(1, gold[:, None])).sum(1) + 1
        top = scores.topk(depth, dim=1)
        for i in range(len(top.indices)):
            out.append({"cands": [pool[c] for c in top.indices[i].tolist()],
                        "scores": top.values[i].tolist(),
                        "gold_rank": int(ranks[i])})
    return out


# ------------------------------------------------------------------ re-ranker
def load_cross_encoder(name, args):
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForSequenceClassification.from_pretrained(name, num_labels=1,
                                                               ignore_mismatched_sizes=True)
    model.to(args.device)
    base = getattr(model, model.base_model_prefix, model)
    if args.freeze_embeddings and getattr(base, "embeddings", None) is not None:
        for p in base.embeddings.parameters():
            p.requires_grad = False
    if args.gradient_checkpointing:
        model.gradient_checkpointing_enable()
    return tok, model


def score_pairs(tok, model, queries, passages, args):
    enc = tok(queries, passages, truncation="only_first", max_length=args.max_length,
              padding=True, return_tensors="pt").to(args.device)
    with torch.autocast("cuda", dtype=torch.float16, enabled=args.amp):
        logits = model(**enc).logits
    return logits[:, 0].float() if logits.size(1) == 1 else (logits[:, 1] - logits[:, 0]).float()


@torch.no_grad()
def rerank_scores(tok, model, rows, hits, labels, args):
    """Cross-encoder score for each of the top-k candidates of each row."""
    model.eval()
    pairs = [(i, j) for i, h in enumerate(hits) for j in range(args.top_k)]
    pairs.sort(key=lambda ij: len(rows[ij[0]]["_rr_query"]))
    out = np.zeros((len(rows), args.top_k), dtype=np.float32)
    for start in range(0, len(pairs), args.eval_batch_size):
        chunk = pairs[start:start + args.eval_batch_size]
        s = score_pairs(tok, model, [rows[i]["_rr_query"] for i, _ in chunk],
                        [labels.eval_text(hits[i]["cands"][j]) for i, j in chunk], args)
        for (i, j), v in zip(chunk, s.tolist()):
            out[i, j] = v
    return out


def final_ranks(rows, hits, rr, weight, scale, top_k):
    """Rank of the gold occupation after re-ranking the top-k (outside top-k: retriever rank)."""
    ranks, orders = [], []
    for r, h, s in zip(rows, hits, rr):
        combined = s + weight * scale * np.asarray(h["scores"][:top_k])
        order = np.argsort(-combined)
        orders.append(order)
        cands = h["cands"][:top_k]
        if r["occupation_uri"] in cands:
            ranks.append(int(np.where(order == cands.index(r["occupation_uri"]))[0][0]) + 1)
        else:
            ranks.append(h["gold_rank"])
    return np.asarray(ranks), orders


def summarize(ranks, rows=None, labels=None, hits=None, orders=None):
    out = {"n": int(len(ranks)), "mrr": float(np.mean(1 / ranks)),
           **{f"recall_at_{k}": float(np.mean(ranks <= k)) for k in (1, 5, 10)}}
    if rows is not None:
        for digits in (4, 2):
            hit = []
            for r, h, o in zip(rows, hits, orders):
                pred = labels.info[h["cands"][o[0]]].get("isco", "")
                gold = labels.info[r["occupation_uri"]].get("isco", "")
                hit.append(bool(gold) and pred[:digits] == gold[:digits])
            out[f"isco{digits}_at_1"] = float(np.mean(hit))
    return out


def bootstrap(ranks, rows, seed, n_boot=2000):
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(r["profile_id"], []).append(i)
    groups = list(groups.values())
    rng = np.random.default_rng(seed)
    stats = {"mrr": [], "recall_at_1": [], "recall_at_5": [], "recall_at_10": []}
    for _ in range(n_boot):
        idx = np.concatenate([groups[g] for g in rng.integers(0, len(groups), len(groups))])
        rk = ranks[idx]
        stats["mrr"].append(np.mean(1 / rk))
        for k in (1, 5, 10):
            stats[f"recall_at_{k}"].append(np.mean(rk <= k))
    return {k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] for k, v in stats.items()}


WEIGHTS = (0.0, 0.1, 0.25, 0.5, 1.0, 2.0)


def tune_weight(rows, hits, rr, scale, top_k):
    best = max(WEIGHTS, key=lambda w: np.mean(1 / final_ranks(rows, hits, rr, w, scale, top_k)[0]))
    return best, float(np.mean(1 / final_ranks(rows, hits, rr, best, scale, top_k)[0]))


# ----------------------------------------------------------------------- main
def main():
    args = parse_args()
    from sentence_transformers import SentenceTransformer

    run_cfg_path = args.retriever.parent / "config.json"
    rcfg = json.loads(run_cfg_path.read_text(encoding="utf-8")) if run_cfg_path.exists() else {}
    cfg = SimpleNamespace(
        input_format=rcfg.get("input_format", "title_desc"), context=rcfg.get("context", "none"),
        query_prefix=rcfg.get("query_prefix", ""), passage_prefix=rcfg.get("passage_prefix", ""),
        label_format=rcfg.get("label_format", "title_desc"), max_seq_length=rcfg.get("max_seq_length", 192),
        device=args.device, amp=args.amp, eval_batch_size=args.eval_batch_size,
        scale=rcfg.get("scale", 20.0),
    )
    roots = ["/kaggle/input"] if ON_KAGGLE else ["data/processed/anonymous-working-histories"]
    data_dir = args.data_dir or stage1.find_file("train.jsonl", roots).parent
    esco_csv = args.occupations_csv or (stage1.find_file("occupations_slim.csv", [data_dir, *roots])
                                        or stage1.find_file("occupations.csv", [data_dir, *roots, "data/processed"]))
    out_root = args.output_dir or Path("/kaggle/working/reranker" if ON_KAGGLE else "data/experiments/reranker")
    run_dir = out_root / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_seed{args.seed}")
    run_dir.mkdir(parents=True, exist_ok=True)

    stage1.seed_everything(args.seed)
    rng = random.Random(args.seed)
    splits = {s: stage1.load_jsonl(data_dir / f"{s}.jsonl") for s in ("train", "validation", "test")}
    for rows in splits.values():
        stage1.build_inputs(rows, cfg)                       # retriever input (with its prefix)
        for r in rows:
            r["_rr_query"] = r["_input"][len(cfg.query_prefix):]   # re-ranker input (no prefix)
    esco = stage1.load_esco(esco_csv, ("en", "fr"))
    all_rows = splits["train"] + splits["validation"] + splits["test"]
    ret_labels = stage1.Labels(all_rows, esco, cfg.label_format, 0.0, cfg.passage_prefix)
    labels = stage1.Labels(all_rows, esco, cfg.label_format, args.alt_label_prob, "")
    pool = sorted({r["occupation_uri"] for r in all_rows})

    # ---- stage 1 candidates (computed once)
    started = time.perf_counter()
    retriever = SentenceTransformer(str(args.retriever), device=args.device)
    retriever.max_seq_length = cfg.max_seq_length
    hits = {s: retrieve(retriever, rows, ret_labels, pool, cfg, max(args.mine_k, args.top_k))
            for s, rows in splits.items()}
    del retriever
    torch.cuda.empty_cache()
    stage1_val = summarize(np.asarray([h["gold_rank"] for h in hits["validation"]]))
    coverage = {s: float(np.mean([h["gold_rank"] <= args.top_k for h in hits[s]])) for s in hits}
    print(json.dumps({"stage1_validation": stage1_val, f"gold_in_top{args.top_k}": coverage,
                      "retrieval_seconds": time.perf_counter() - started}), flush=True)

    tok, model = load_cross_encoder(args.reranker_model, args)
    train = splits["train"]
    if args.max_train_rows:
        keep = sorted(rng.sample(range(len(train)), min(args.max_train_rows, len(train))))
        train = [train[i] for i in keep]
        hits["train"] = [hits["train"][i] for i in keep]
    steps = ((len(train) + args.batch_groups - 1) // args.batch_groups) * args.epochs
    decay = [p for n, p in model.named_parameters() if p.requires_grad and p.ndim >= 2 and "LayerNorm" not in n]
    no_decay = [p for n, p in model.named_parameters() if p.requires_grad and (p.ndim < 2 or "LayerNorm" in n)]
    optimizer = torch.optim.AdamW([{"params": decay, "weight_decay": args.weight_decay},
                                   {"params": no_decay, "weight_decay": 0.0}], lr=args.learning_rate)
    from transformers import get_linear_schedule_with_warmup
    scheduler = get_linear_schedule_with_warmup(optimizer, int(steps * args.warmup_ratio), steps)
    scaler = torch.amp.GradScaler("cuda", enabled=args.amp)

    val_rows, val_hits = splits["validation"], hits["validation"]
    history, best = [], {"mrr": -1.0}
    best_dir = run_dir / "best_reranker"
    for epoch in range(0, args.epochs + 1):
        t0 = time.perf_counter()
        loss_sum = 0.0
        if epoch > 0:
            model.train()
            order = list(range(len(train)))
            rng.shuffle(order)
            for start in range(0, len(order), args.batch_groups):
                queries, passages = [], []
                for i in order[start:start + args.batch_groups]:
                    gold = train[i]["occupation_uri"]
                    negs = [u for u in hits["train"][i]["cands"][:args.mine_k] if u != gold]
                    group = [gold, *rng.sample(negs, min(args.group_size - 1, len(negs)))]
                    queries += [train[i]["_rr_query"]] * len(group)
                    passages += [labels.train_text(u, rng) for u in group]
                scores = score_pairs(tok, model, queries, passages, args).view(-1, args.group_size)
                loss = F.cross_entropy(scores, torch.zeros(len(scores), dtype=torch.long, device=args.device))
                optimizer.zero_grad(set_to_none=True)
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
                scaler.step(optimizer)
                scaler.update()
                scheduler.step()
                loss_sum += loss.item() * len(scores)
                step = start // args.batch_groups + 1
                if step % 200 == 0:
                    done = min(start + args.batch_groups, len(order))
                    print(f"  epoch {epoch}: {done}/{len(order)} rows, "
                          f"{done / (time.perf_counter() - t0):.0f} rows/s, loss {loss_sum / done:.4f}", flush=True)
        rr = rerank_scores(tok, model, val_rows, val_hits, labels, args)
        weight, _ = tune_weight(val_rows, val_hits, rr, cfg.scale, args.top_k)
        ranks, orders = final_ranks(val_rows, val_hits, rr, weight, cfg.scale, args.top_k)
        val = summarize(ranks, val_rows, labels, val_hits, orders)
        row = {"epoch": epoch, "train_loss": loss_sum / len(train) if epoch else float("nan"),
               "weight": weight, **{f"val_{k}": v for k, v in val.items() if k != "n"},
               "epoch_seconds": time.perf_counter() - t0}
        history.append(row)
        print(json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}), flush=True)
        if epoch > 0 and val["mrr"] > best["mrr"]:
            best = {"mrr": val["mrr"], "epoch": epoch, "weight": weight, "val": val}
            # keep the best weights in CPU RAM (fp16); written to disk once, after training,
            # so a full disk can never kill a multi-hour run mid-way
            best_state = {k: v.detach().to("cpu", dtype=torch.float16 if v.is_floating_point() else v.dtype,
                                           copy=True) for k, v in model.state_dict().items()}
    with (run_dir / "training_history.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(history[-1].keys()))
        writer.writeheader()
        writer.writerows(history)

    model.load_state_dict(best_state)          # fp16 values are upcast into the fp32 model
    model.eval()
    for target in (best_dir, Path(tempfile.gettempdir()) / run_dir.name / "best_reranker"):
        try:
            print(f"free disk at {target.parent}: {shutil.disk_usage(target.parent if target.parent.exists() else '/').free / 2**30:.1f} GiB", flush=True)
            model.save_pretrained(target, state_dict=best_state)   # fp16 on disk: ~half the size
            tok.save_pretrained(target)
            best_dir = target
            print("best re-ranker saved ->", target, flush=True)
            break
        except OSError as exc:
            print(f"WARNING: could not save to {target}: {exc}", flush=True)
            shutil.rmtree(target, ignore_errors=True)
    else:
        best_dir = None
        print("WARNING: checkpoint not saved anywhere; continuing with in-memory weights", flush=True)

    report = {"retriever": str(args.retriever), "reranker_model": args.reranker_model,
              "top_k": args.top_k, "stage1_validation": stage1_val, "gold_in_topk": coverage,
              "best_epoch": best["epoch"], "interpolation_weight": best["weight"],
              "checkpoint": str(best_dir),
              "validation_after_rerank": best["val"], "args": {k: str(v) for k, v in vars(args).items()}}
    if not args.skip_test:  # once, with everything fixed on validation
        test_rows, test_hits = splits["test"], hits["test"]
        rr = rerank_scores(tok, model, test_rows, test_hits, labels, args)
        ranks, orders = final_ranks(test_rows, test_hits, rr, best["weight"], cfg.scale, args.top_k)
        stage1_ranks = np.asarray([h["gold_rank"] for h in test_hits])
        report["test_stage1_only"] = summarize(stage1_ranks)
        report["test_after_rerank"] = summarize(ranks, test_rows, labels, test_hits, orders)
        report["test_after_rerank_95ci"] = bootstrap(ranks, test_rows, args.seed)
        train_uris = {r["occupation_uri"] for r in train}
        unseen = np.asarray([r["occupation_uri"] not in train_uris for r in test_rows])
        report["test_after_rerank_unseen_occupations"] = summarize(ranks[unseen])
        with (run_dir / "test_predictions.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["profile_id", "experience_title", "text", "gold_occupation", "gold_rank",
                             "pred_1", "pred_2", "pred_3", "pred_4", "pred_5",
                             "manual_judgement (acceptable/wrong)"])
            for r, h, o, rk in zip(test_rows, test_hits, orders, ranks):
                writer.writerow([r["profile_id"], r.get("experience_title", ""), r["text"][:500],
                                 r["occupation_title"], int(rk),
                                 *[labels.info[h["cands"][j]]["title"] for j in o[:5]], ""])
    (run_dir / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "args"}, indent=2), flush=True)
    if args.zip_checkpoint and best_dir is not None:
        print("zipped ->", shutil.make_archive(str(best_dir), "zip", best_dir))


if __name__ == "__main__":
    main()
