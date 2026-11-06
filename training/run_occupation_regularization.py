"""Controlled regularization comparison for occupation retrieval; never evaluates test."""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import random
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch

import train_occupation_retrieval as base


VARIANTS = {
    "reference": {
        "description": "Full fine-tuning with the preserved reference settings.",
        "learning_rate": 1e-5,
        "weight_decay": 0.0,
        "dropout": None,
    },
    "freeze_bottom_half": {
        "description": "Freeze embeddings and bottom half of transformer layers.",
        "learning_rate": 1e-5,
        "weight_decay": 0.0,
        "dropout": None,
    },
    "weight_decay": {
        "description": "Full fine-tuning with weight decay 0.01.",
        "learning_rate": 1e-5,
        "weight_decay": 0.01,
        "dropout": None,
    },
    "dropout": {
        "description": "Full fine-tuning with dropout p=0.2.",
        "learning_rate": 1e-5,
        "weight_decay": 0.0,
        "dropout": 0.2,
    },
}


def audit_data(train, validation, test):
    result = {"truncation": {}, "occupation_frequency": {}, "near_duplicate_text": {}}
    for name, rows in (("train", train), ("validation", validation), ("test", test)):
        result["occupation_frequency"][name] = {
            "experiences": len(rows),
            "unique_occupations": len({r["occupation_uri"] for r in rows}),
            "top_20": Counter(r["occupation_uri"] for r in rows).most_common(20),
        }
        result["truncation"][name] = {
            "empty_text": sum(not r["text"].strip() for r in rows),
            "characters_over_256_tokens_approx": sum(
                len(r["text"].split()) > 256 for r in rows
            ),
        }
    for left, right in (("train", "validation"), ("train", "test"),
                        ("validation", "test")):
        left_rows = train if left == "train" else validation if left == "validation" else test
        right_rows = train if right == "train" else validation if right == "validation" else test
        exact = len({r["text"] for r in left_rows} & {r["text"] for r in right_rows})
        near = 0
        # Avoid an unbounded all-pairs SequenceMatcher audit while retaining
        # high-recall candidates with comparable lengths and shared prefixes.
        right_by_bucket = {}
        for other in right_rows:
            text = other["text"]
            bucket = max(1, len(text) // 64)
            right_by_bucket.setdefault(bucket, []).append(text)
        for row in left_rows:
            text = row["text"]
            bucket = max(1, len(text) // 64)
            candidates = [
                other
                for candidate_bucket in (bucket - 1, bucket, bucket + 1)
                for other in right_by_bucket.get(candidate_bucket, [])
                if abs(len(other) - len(text)) <= max(64, int(len(text) * 0.1))
                and (other[:32] == text[:32] or other[-32:] == text[-32:])
            ]
            if any(difflib.SequenceMatcher(None, text, other).ratio() >= 0.98
                   for other in candidates):
                near += 1
        result["near_duplicate_text"][f"{left}_vs_{right}"] = {
            "exact": exact, "near_duplicate_ratio_ge_0.98": near
        }
    return result


def configure_model(model, variant, max_seq_length):
    model.max_seq_length = max_seq_length
    transformer = model[0].auto_model
    if variant == "dropout":
        changed = 0
        for module in transformer.modules():
            if isinstance(module, torch.nn.Dropout):
                module.p = 0.2
                changed += 1
        actual = sorted({module.p for module in transformer.modules()
                          if isinstance(module, torch.nn.Dropout)})
        if actual != [0.2] or changed == 0:
            raise RuntimeError(f"Dropout configuration was not applied: {actual}")
        return {"dropout_modules_changed": changed, "actual_dropout_values": actual}
    if variant == "freeze_bottom_half":
        base_model = transformer.base_model
        layers = list(base_model.encoder.layer)
        frozen_layers = len(layers) // 2
        for parameter in base_model.embeddings.parameters():
            parameter.requires_grad = False
        for layer in layers[:frozen_layers]:
            for parameter in layer.parameters():
                parameter.requires_grad = False
        return {"total_transformer_layers": len(layers),
                "frozen_transformer_layers": frozen_layers,
                "embeddings_frozen": True}
    return {}


def trainable_parameters(model):
    return sum(parameter.numel() for parameter in model.parameters()
               if parameter.requires_grad)


def run_variant(args, variant, train, validation, occupations, run_dir):
    from sentence_transformers import SentenceTransformer

    base.seed_everything(args.seed)
    model = SentenceTransformer(args.model, device=args.device)
    variant_config = configure_model(model, variant, args.max_seq_length)
    optimizer = torch.optim.AdamW(
        (p for p in model.parameters() if p.requires_grad),
        lr=1e-5, weight_decay=VARIANTS[variant]["weight_decay"],
    )
    scheduler = torch.optim.lr_scheduler.LinearLR(
        optimizer, start_factor=1.0, end_factor=0.1, total_iters=args.epochs
    )
    best_mrr, best_epoch = -1.0, 0
    patience_best_mrr, patience = -1.0, 0
    history = []
    best_dir = run_dir / "best_checkpoint"
    started_all = time.perf_counter()
    stop_reason = "max_epochs"
    for epoch in range(1, args.epochs + 1):
        started = time.perf_counter()
        model.train()
        online_total = online_count = 0
        order = list(train)
        random.shuffle(order)  # new batches every epoch (was: same batches every epoch)
        for start in range(0, len(order), args.batch_size):
            batch = order[start:start + args.batch_size]
            random.shuffle(batch)
            optimizer.zero_grad(set_to_none=True)
            text = base.encode_batch(model, [r["text"] for r in batch], args.device)
            titles = base.encode_batch(model, [r["occupation_title"] for r in batch], args.device)
            loss = base.multi_positive_loss(text, titles, [r["occupation_uri"] for r in batch])
            if not torch.isfinite(loss):
                stop_reason = "non_finite_loss"
                raise FloatingPointError(f"Non-finite loss in {variant}, epoch {epoch}")
            loss.backward()
            optimizer.step()
            online_total += float(loss.detach()) * len(batch)
            online_count += len(batch)
        model.eval()
        train_loss = base.contrastive_eval_loss(model, train, args.device, args.batch_size)
        validation_loss = base.contrastive_eval_loss(
            model, validation, args.device, args.batch_size
        )
        val_metrics = base.metrics(
            model, validation, occupations, args.device, args.batch_size
        )
        scheduler.step()
        peak_memory = (torch.cuda.max_memory_allocated() / 1024**3
                       if torch.cuda.is_available() else 0.0)
        row = {
            "epoch": epoch,
            "online_train_loss": online_total / max(online_count, 1),
            "train_eval_loss": train_loss,
            "validation_loss": validation_loss,
            "learning_rate": optimizer.param_groups[0]["lr"],
            "elapsed_seconds": time.perf_counter() - started,
            "gpu_peak_memory_gb": peak_memory,
            "trainable_parameters": trainable_parameters(model),
            **{f"val_{key}": value for key, value in val_metrics.items() if key != "n"},
        }
        history.append(row)
        if row["val_mrr"] > best_mrr:
            best_mrr, best_epoch = row["val_mrr"], epoch
            model.save(str(best_dir))
        if row["val_mrr"] > patience_best_mrr + args.min_delta:
            patience_best_mrr, patience = row["val_mrr"], 0
        else:
            patience += 1
        base.write_history(history, run_dir)
        print(json.dumps({"variant": variant, **row}), flush=True)
        if patience >= args.patience:
            stop_reason = "early_stopping"
            break
    selected = SentenceTransformer(str(best_dir), device=args.device)
    report = {
        "variant": variant,
        "description": VARIANTS[variant]["description"],
        "learning_rate": 1e-5,
        "weight_decay": VARIANTS[variant]["weight_decay"],
        "dropout": VARIANTS[variant]["dropout"],
        "optimizer": "AdamW",
        "scheduler": (
            "LinearLR(start_factor=1.0,end_factor=0.1,"
            f"total_iters={args.epochs})"
        ),
        "batch_size": args.batch_size,
        "seed": args.seed,
        "max_seq_length": args.max_seq_length,
        "patience": args.patience,
        "min_delta": args.min_delta,
        "objective": "multi_positive_in_batch_contrastive",
        "best_epoch": best_epoch,
        "best_validation_mrr": best_mrr,
        "stop_reason": stop_reason,
        "runtime_seconds": time.perf_counter() - started_all,
        "trainable_parameters": trainable_parameters(model),
        "variant_config": variant_config,
        "checkpoint": str(best_dir),
        "overfitting_note": (
            "Train evaluation loss decreased while validation loss rose after its minimum."
            if history[-1]["train_eval_loss"] < history[0]["train_eval_loss"]
            and history[-1]["validation_loss"] > min(r["validation_loss"] for r in history)
            else "No deterioration signal in comparable losses."
        ),
    }
    (run_dir / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report, selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/processed/anonymous-working-histories"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/experiments/occupation_regularization"))
    parser.add_argument("--model", default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    parser.add_argument("--epochs", type=int, default=15)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--max-seq-length", type=int, default=256)
    parser.add_argument("--patience", type=int, default=3)
    parser.add_argument("--min-delta", type=float, default=0.001)
    parser.add_argument(
        "--variants",
        default="freeze_bottom_half,weight_decay,dropout",
        help="Comma-separated variants to run.",
    )
    args = parser.parse_args()
    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but unavailable")
    if args.epochs > 15:
        parser.error("--epochs cannot exceed 15")
    train = base.load_jsonl(args.data_dir / "train.jsonl")
    validation = base.load_jsonl(args.data_dir / "validation.jsonl")
    test = base.load_jsonl(args.data_dir / "test.jsonl")
    occupations = base.candidates(train + validation + test)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_seed{args.seed}"
    root = args.output_dir / run_id
    root.mkdir(parents=True, exist_ok=False)
    diagnostics = audit_data(train, validation, test)
    (root / "data_diagnostics.json").write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")
    rows = []
    selected = []
    variants = [name.strip() for name in args.variants.split(",") if name.strip()]
    unknown = sorted(set(variants) - set(VARIANTS))
    if not variants or unknown:
        parser.error(f"--variants must name known variants; unknown: {unknown}")
    for variant in variants:
        report, model = run_variant(args, variant, train, validation, occupations, root / variant)
        rows.append(report)
        selected.append((report, model))
    reference = {
        "source": "data/experiments/occupation_retrieval/20261026T224918Z_seed42/comparison_lr_1e-5",
        "best_validation_mrr": 0.3831971760740005,
        "learning_rate": 1e-5,
        "checkpoint_preserved": True,
    }
    comparison = []
    for report in rows:
        comparison.append({
            "variant": report["variant"],
            "best_validation_mrr": report["best_validation_mrr"],
            "delta_vs_reference": report["best_validation_mrr"] - reference["best_validation_mrr"],
            "best_epoch": report["best_epoch"],
            "stop_reason": report["stop_reason"],
            "trainable_parameters": report["trainable_parameters"],
            "runtime_seconds": report["runtime_seconds"],
        })
    with (root / "comparison.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=comparison[0].keys())
        writer.writeheader()
        writer.writerows(comparison)
    final = {"run_id": run_id, "reference": reference, "data_diagnostics": diagnostics,
             "experiments": rows, "comparison": comparison,
             "test_evaluation": "Not run; test remains frozen during this comparison."}
    (root / "comparison_metrics.json").write_text(json.dumps(final, indent=2), encoding="utf-8")
    print(json.dumps(final, indent=2))


if __name__ == "__main__":
    main()
