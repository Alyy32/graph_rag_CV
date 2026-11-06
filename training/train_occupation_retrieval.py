"""Leakage-safe, multi-positive experience-to-ESCO-occupation retrieval experiment."""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F


TEMPERATURE = 20.0
BASELINE_TEST_FROM_PREVIOUS_RUN = {
    "n": 1050,
    "recall_at_1": 0.12380952380952381,
    "recall_at_5": 0.3304761904761905,
    "recall_at_10": 0.44095238095238093,
    "mrr": 0.22756217576145554,
}


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def load_jsonl(path: Path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def candidates(rows):
    return {r["occupation_uri"]: r["occupation_title"] for r in rows}


def move_features(features, device):
    return [{key: value.to(device) if hasattr(value, "to") else value
             for key, value in feature.items()} for feature in features]


def encode_batch(model, texts, device):
    features = model.tokenize(texts)
    features = {key: value.to(device) if hasattr(value, "to") else value
                for key, value in features.items()}
    return F.normalize(model(features)["sentence_embedding"], dim=1)


def multi_positive_loss(text_vectors, title_vectors, occupation_uris):
    logits = text_vectors @ title_vectors.T * TEMPERATURE
    positive = torch.tensor(
        [[left == right for right in occupation_uris] for left in occupation_uris],
        device=logits.device,
        dtype=torch.bool,
    )
    if not bool(positive.any(dim=1).all()):
        raise RuntimeError("A training batch has no positive occupation target.")
    positive_logits = logits.masked_fill(~positive, -torch.inf)
    return -(torch.logsumexp(positive_logits, dim=1)
             - torch.logsumexp(logits, dim=1)).mean()


def contrastive_eval_loss(model, rows, device, batch_size):
    """Same multi-positive objective as training, deterministic and eval-mode."""
    model.eval()
    total, count = 0.0, 0
    with torch.no_grad():
        for start in range(0, len(rows), batch_size):
            batch = rows[start:start + batch_size]
            text_vectors = encode_batch(model, [r["text"] for r in batch], device)
            title_vectors = encode_batch(
                model, [r["occupation_title"] for r in batch], device
            )
            loss = multi_positive_loss(
                text_vectors, title_vectors, [r["occupation_uri"] for r in batch]
            )
            total += float(loss) * len(batch)
            count += len(batch)
    return total / max(count, 1)


def metrics(model, rows, occupation_titles, device, batch_size):
    from sentence_transformers import util

    if not rows:
        return {"n": 0, "recall_at_1": 0.0, "recall_at_5": 0.0,
                "recall_at_10": 0.0, "mrr": 0.0}
    uris = list(occupation_titles)
    title_vectors = model.encode(
        [occupation_titles[uri] for uri in uris], batch_size=batch_size,
        convert_to_tensor=True, normalize_embeddings=True,
        show_progress_bar=False, device=device,
    )
    text_vectors = model.encode(
        [r["text"] for r in rows], batch_size=batch_size,
        convert_to_tensor=True, normalize_embeddings=True,
        show_progress_bar=False, device=device,
    )
    scores = util.cos_sim(text_vectors, title_vectors)
    uri_index = {uri: index for index, uri in enumerate(uris)}
    ranks = []
    for row_number, row in enumerate(rows):
        order = torch.argsort(scores[row_number], descending=True).tolist()
        ranks.append(order.index(uri_index[row["occupation_uri"]]) + 1
                     if row["occupation_uri"] in uri_index else len(uris) + 1)
    return {
        "n": len(ranks),
        "recall_at_1": float(np.mean([rank <= 1 for rank in ranks])),
        "recall_at_5": float(np.mean([rank <= 5 for rank in ranks])),
        "recall_at_10": float(np.mean([rank <= 10 for rank in ranks])),
        "mrr": float(np.mean([1 / rank if rank <= len(uris) else 0 for rank in ranks])),
    }


def plot_from_csv(history_path: Path, output_dir: Path) -> None:
    import matplotlib.pyplot as plt

    with history_path.open(encoding="utf-8", newline="") as stream:
        history = list(csv.DictReader(stream))
    epochs = [int(row["epoch"]) for row in history]
    plt.figure()
    for key, label in (
        ("online_train_loss", "online train loss"),
        ("train_eval_loss", "train eval loss"),
        ("validation_loss", "validation loss"),
    ):
        plt.plot(epochs, [float(row[key]) for row in history], label=label)
    plt.xlabel("Epoch")
    plt.ylabel("Multi-positive contrastive loss")
    plt.legend()
    plt.tight_layout()
    plt.savefig(output_dir / "loss_curves.png", dpi=150)
    plt.close()
    plt.figure()
    for key in ("val_recall_at_1", "val_recall_at_5", "val_recall_at_10", "val_mrr"):
        plt.plot(epochs, [float(row[key]) for row in history], label=key)
    plt.xlabel("Epoch")
    plt.ylabel("Validation metric")
    plt.ylim(0, 1)
    plt.legend()
    plt.tight_layout()
    plt.savefig(output_dir / "metric_curves.png", dpi=150)
    plt.close()


def write_history(history, run_dir):
    path = run_dir / "training_history.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=history[0].keys())
        writer.writeheader()
        writer.writerows(history)
    plot_from_csv(path, run_dir)


def run_experiment(args, train, validation, all_occupations, run_dir, learning_rate):
    from sentence_transformers import SentenceTransformer

    run_dir.mkdir(parents=True, exist_ok=True)
    seed_everything(args.seed)
    model = SentenceTransformer(args.model, device=args.device)
    model.max_seq_length = args.max_seq_length
    examples = list(train)
    optimizer = torch.optim.AdamW(model.parameters(), lr=learning_rate)
    scheduler = torch.optim.lr_scheduler.LinearLR(
        optimizer, start_factor=1.0, end_factor=0.1, total_iters=args.epochs
    )
    best_mrr, best_epoch, patience_count = -1.0, 0, 0
    history = []
    best_dir = run_dir / "best_checkpoint"
    started_all = time.perf_counter()
    stop_reason = "max_epochs"
    online_loss = float("nan")
    for epoch in range(1, args.epochs + 1):
        started = time.perf_counter()
        model.train()
        online_total, online_count = 0.0, 0
        # Reshuffle every epoch: slicing the file in order gave identical batches
        # built from the same profiles each epoch (a memorisation shortcut).
        random.shuffle(examples)
        try:
            for batch_start in range(0, len(examples), args.batch_size):
                batch = examples[batch_start:batch_start + args.batch_size]
                random.shuffle(batch)
                optimizer.zero_grad(set_to_none=True)
                text_vectors = encode_batch(model, [r["text"] for r in batch], args.device)
                title_vectors = encode_batch(
                    model, [r["occupation_title"] for r in batch], args.device
                )
                loss = multi_positive_loss(
                    text_vectors, title_vectors,
                    [r["occupation_uri"] for r in batch],
                )
                if not torch.isfinite(loss):
                    stop_reason = "non_finite_loss"
                    raise FloatingPointError(f"Non-finite training loss at epoch {epoch}.")
                loss.backward()
                optimizer.step()
                online_total += float(loss.detach()) * len(batch)
                online_count += len(batch)
            online_loss = online_total / max(online_count, 1)
            model.eval()
            train_eval_loss = contrastive_eval_loss(
                model, train, args.device, args.batch_size
            )
            validation_loss = contrastive_eval_loss(
                model, validation, args.device, args.batch_size
            )
            val_metrics = metrics(
                model, validation, all_occupations, args.device, args.batch_size
            )
        except (FloatingPointError, RuntimeError) as error:
            if "out of memory" in str(error).lower():
                stop_reason = "cuda_out_of_memory"
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            else:
                stop_reason = stop_reason if stop_reason != "max_epochs" else "runtime_error"
            raise RuntimeError(f"{stop_reason}: {error}") from error
        scheduler.step()
        peak_memory = (
            torch.cuda.max_memory_allocated() / (1024 ** 3)
            if torch.cuda.is_available() else 0.0
        )
        row = {
            "epoch": epoch,
            "online_train_loss": online_loss,
            "train_eval_loss": train_eval_loss,
            "validation_loss": validation_loss,
            "learning_rate": optimizer.param_groups[0]["lr"],
            "elapsed_seconds": time.perf_counter() - started,
            "gpu_peak_memory_gb": peak_memory,
            **{f"val_{key}": value for key, value in val_metrics.items() if key != "n"},
        }
        history.append(row)
        if row["val_mrr"] > best_mrr + args.min_improvement:
            best_mrr, best_epoch, patience_count = row["val_mrr"], epoch, 0
            if best_dir.exists():
                shutil.rmtree(best_dir)
            model.save(str(best_dir))
        else:
            patience_count += 1
        write_history(history, run_dir)
        print(json.dumps(row), flush=True)
        if patience_count >= args.patience:
            stop_reason = "early_stopping"
            break
    if stop_reason == "max_epochs" and len(history) >= args.epochs:
        stop_reason = "max_epochs"
    selected = SentenceTransformer(str(best_dir), device=args.device)
    selected.max_seq_length = args.max_seq_length
    report = {
        "run_type": run_dir.name,
        "model": args.model,
        "device": args.device,
        "seed": args.seed,
        "learning_rate": learning_rate,
        "optimizer": "AdamW",
        "scheduler": "LinearLR(start_factor=1.0,end_factor=0.1,total_iters=epochs)",
        "batch_size": args.batch_size,
        "max_seq_length": args.max_seq_length,
        "temperature": TEMPERATURE,
        "objective": "multi_positive_in_batch_contrastive",
        "negative_construction": "all other occupation URIs in the batch; same URI is always positive",
        "best_epoch": best_epoch,
        "best_validation_mrr": best_mrr,
        "stop_reason": stop_reason,
        "runtime_seconds": time.perf_counter() - started_all,
        "history_rows": len(history),
        "checkpoint": str(best_dir),
        "history_file": str(run_dir / "training_history.csv"),
        "overfitting_note": (
            "Training loss decreased while validation loss rose after its minimum."
            if history[-1]["train_eval_loss"] < history[0]["train_eval_loss"]
            and history[-1]["validation_loss"] > min(r["validation_loss"] for r in history)
            else "No deterioration signal in comparable train-eval and validation losses."
        ),
    }
    (run_dir / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report, selected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/processed/anonymous-working-histories"))
    parser.add_argument("--output-dir", type=Path, default=Path("data/experiments/occupation_retrieval"))
    parser.add_argument("--model", default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    parser.add_argument("--epochs", type=int, default=15)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--learning-rate", type=float, default=2e-5)
    parser.add_argument("--max-seq-length", type=int, default=256)
    parser.add_argument("--patience", type=int, default=3)
    parser.add_argument("--min-improvement", type=float, default=0.001)
    args = parser.parse_args()
    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA requested but unavailable.")
    if args.epochs > 15 or args.batch_size < 1:
        parser.error("epochs must be <= 15 and batch-size must be positive")
    train = load_jsonl(args.data_dir / "train.jsonl")
    validation = load_jsonl(args.data_dir / "validation.jsonl")
    test = load_jsonl(args.data_dir / "test.jsonl")
    all_occupations = candidates(train + validation + test)
    train_occupations = set(candidates(train))
    unseen_test = [r for r in test if r["occupation_uri"] not in train_occupations]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_seed{args.seed}"
    run_dir = args.output_dir / run_id
    primary_dir = run_dir / "primary_lr_2e-5"
    baseline_model = None
    from sentence_transformers import SentenceTransformer
    baseline_model = SentenceTransformer(args.model, device=args.device)
    baseline_model.max_seq_length = args.max_seq_length
    baseline_validation = metrics(
        baseline_model, validation, all_occupations, args.device, args.batch_size
    )
    primary_report, primary_selected = run_experiment(
        args, train, validation, all_occupations, primary_dir, args.learning_rate
    )
    comparison_report = None
    selected_report, selected_model = primary_report, primary_selected
    if primary_report["stop_reason"] in {"early_stopping", "validation_deteriorated"}:
        comparison_dir = run_dir / "comparison_lr_1e-5"
        comparison_report, comparison_model = run_experiment(
            args, train, validation, all_occupations, comparison_dir, 1e-5
        )
        if comparison_report["best_validation_mrr"] > primary_report["best_validation_mrr"]:
            selected_report, selected_model = comparison_report, comparison_model
    final_test = metrics(selected_model, test, all_occupations, args.device, args.batch_size)
    unseen_metrics = metrics(
        selected_model, unseen_test, all_occupations, args.device, args.batch_size
    )
    final = {
        "run_id": run_id,
        "baseline_validation": baseline_validation,
        "baseline_test_previous_run": BASELINE_TEST_FROM_PREVIOUS_RUN,
        "selected_run": selected_report,
        "primary_run": primary_report,
        "comparison_run": comparison_report,
        "selected_test_evaluated_once_after_selection": final_test,
        "selected_test_unseen_occupations": unseen_metrics,
        "test_limitation": "Test metrics were not used for tuning; the baseline test values are from the prior recorded run.",
        "skill_validation_note": "Occupation retrieval only; production skill validator and manual reviews were unchanged.",
    }
    (run_dir / "metrics.json").write_text(json.dumps(final, indent=2), encoding="utf-8")
    print(json.dumps(final, indent=2))


if __name__ == "__main__":
    main()
