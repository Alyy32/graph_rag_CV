"""Fast, regularized experience -> ESCO occupation retrieval training.

Runs unchanged on a local GPU or on Kaggle (paths are auto-detected).

Fixes compared with train_occupation_retrieval.py / run_occupation_regularization.py:
  * batches are reshuffled every epoch (before: identical consecutive-row batches
    every epoch, built from the same profiles -> memorisation);
  * the 96M-parameter word-embedding table (82% of MiniLM) is frozen by default;
  * the experience job title is part of the input ("Line Cook. - Prepped food...");
  * ESCO alternative labels are used as label-side augmentation and the label
    text can include the first sentence of the ESCO description;
  * symmetric loss, warmup + per-step linear decay, weight decay, grad clipping;
  * mixed precision (fp16) and length-sorted evaluation -> several times faster;
  * train and validation losses are measured the same way (eval mode, full
    candidate pool), so the overfitting curve is actually comparable.

Data additions (v3):
  * --extra-sources esco,jobbert : title-only training pairs from the ESCO alternative
    labels (all 3,039 occupations, expert-curated) and the JobBERT val split (~15k real
    vacancy titles), resampled each epoch and mixed into the TechWolf batches;
  * --filter-false-negatives : an occupation that the same job title is also labelled with
    (label noise) or an ESCO synonym of is never pushed away as a negative;
  * test also reported on the full ESCO pool and on the external JobBERT test split.
Model selection still uses the TechWolf validation split only.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

ON_KAGGLE = Path("/kaggle/input").exists()


# --------------------------------------------------------------------------- io
def find_file(name: str, roots) -> Path | None:
    for root in roots:
        root = Path(root)
        if (root / name).exists():
            return root / name
        if root.exists():
            hits = sorted(root.rglob(name))
            if hits:
                return hits[0]
    return None


def load_jsonl(path: Path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def load_esco(path: Path | None, languages=("en",)):
    """uri -> {title, alts, desc, isco}. Works with the full or the slim occupations.csv.

    alts = English alternative labels + preferred/alternative labels of the other languages.
    """
    if path is None:
        return {}
    out = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            uri = row.get("conceptUri")
            if not uri:
                continue
            desc = (row.get("description_en") or "").strip()
            out[uri] = {
                "title": (row.get("preferredLabel_en") or "").strip(),
                "alts": [a.strip() for lang in languages
                         for a in [row.get(f"preferredLabel_{lang}") if lang != "en" else "",
                                   *(row.get(f"altLabels_{lang}") or "").split("\n")]
                         if a and a.strip()],
                "desc": desc.split(". ")[0].rstrip(".") if desc else "",
                "isco": (row.get("iscoGroup_en") or "").strip(),
            }
    return out


# ----------------------------------------------------------------------- texts
def build_inputs(rows, args) -> None:
    """Attach the model input text to each row (prefix + title + career context + description).

    Rows of a profile are stored in career order, so neighbours are the previous / next jobs.
    Context only uses job titles written in the CV (inputs), never ESCO labels.
    """
    by_profile = {}
    for r in rows:
        by_profile.setdefault(r["profile_id"], []).append(r)
    for experiences in by_profile.values():
        for i, r in enumerate(experiences):
            head = r.get("experience_title", "") if args.input_format == "title_desc" else ""
            if args.context != "none" and head:
                parts = []
                if i > 0:
                    parts.append(f"previous: {experiences[i - 1]['experience_title']}")
                if args.context == "neighbours" and i + 1 < len(experiences):
                    parts.append(f"next: {experiences[i + 1]['experience_title']}")
                if parts:
                    head = f"{head} ({'; '.join(parts)})"
            body = f"{head}. {r['text']}" if head else r["text"]
            r["_input"] = args.query_prefix + body


def input_text(row, fmt: str = "") -> str:
    return row["_input"]


def norm_title(title: str) -> str:
    return " ".join((title or "").lower().split())


def title_rows(pairs, prefix, source):
    """(title, uri, esco_title) -> pseudo experience rows whose input is the title only."""
    return [{"profile_id": f"{source}:{i}", "experience_title": t, "text": "",
             "occupation_uri": u, "occupation_title": et, "_input": prefix + t, "_source": source}
            for i, (t, u, et) in enumerate(pairs)]


def load_jobbert(path: Path | None, esco, prefix, source):
    """TechWolf/JobBERT-evaluation-dataset csv (vacancy title -> ESCO). URIs absent from our ESCO are dropped."""
    if path is None or not esco:
        return []
    with path.open(encoding="utf-8", newline="") as stream:
        pairs = [(r["vacancy_job_title"].strip(), r["esco_URI"], esco[r["esco_URI"]]["title"])
                 for r in csv.DictReader(stream)
                 if r["esco_URI"] in esco and r["vacancy_job_title"].strip()]
    return title_rows(pairs, prefix, source)


def esco_synonym_rows(esco, prefix):
    """Every ESCO alternative label (all loaded languages) -> its occupation. Clean expert labels."""
    pairs = [(a, uri, e["title"]) for uri, e in esco.items() for a in dict.fromkeys(e["alts"])]
    return title_rows(pairs, prefix, "esco")


def confusable_map(rows, esco):
    """normalised job title -> every occupation it is labelled with (data) or is a synonym of (ESCO).

    If one title maps to several occupations, those occupations are not real negatives for
    rows with that title (e.g. 'sales associate' -> sales assistant AND shop assistant).
    """
    out = {}
    for r in rows:
        out.setdefault(norm_title(r.get("experience_title", "")), set()).add(r["occupation_uri"])
    for uri, e in esco.items():
        for a in [e["title"], *e["alts"]]:
            out.setdefault(norm_title(a), set()).add(uri)
    return {t: s for t, s in out.items() if t and len(s) > 1}


def label_text(title: str, desc: str, fmt: str) -> str:
    if fmt == "title_desc" and desc:
        return f"{title}: {desc}"
    return title


class Labels:
    def __init__(self, rows, esco, fmt, alt_prob, prefix=""):
        self.fmt, self.alt_prob, self.prefix = fmt, alt_prob, prefix
        self.info = {}
        for r in rows:
            uri = r["occupation_uri"]
            if uri in self.info:
                continue
            e = esco.get(uri, {})
            self.info[uri] = {
                "title": r["occupation_title"],
                "alts": e.get("alts", []),
                "desc": e.get("desc", ""),
                "isco": e.get("isco", ""),
            }
        for uri, e in esco.items():  # extra candidates for --candidate-pool esco
            self.info.setdefault(uri, {"title": e["title"], "alts": e["alts"],
                                       "desc": e["desc"], "isco": e["isco"]})

    def eval_text(self, uri):
        i = self.info[uri]
        return self.prefix + label_text(i["title"], i["desc"], self.fmt)

    def train_text(self, uri, rng: random.Random):
        i = self.info[uri]
        title = i["title"]
        if i["alts"] and rng.random() < self.alt_prob:
            title = rng.choice(i["alts"])
        return self.prefix + label_text(title, i["desc"], self.fmt)


# ---------------------------------------------------------------------- model
def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def embed(model, texts, device):
    features = (getattr(model, "preprocess", None) or model.tokenize)(texts)
    features = {k: v.to(device) for k, v in features.items() if hasattr(v, "to")}
    return F.normalize(model(features)["sentence_embedding"].float(), dim=1)


@torch.no_grad()
def encode_all(model, texts, device, batch_size, amp):
    model.eval()
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out = torch.empty(len(texts), (getattr(model, "get_embedding_dimension", None)
                                  or model.get_sentence_embedding_dimension)(), device=device)
    for start in range(0, len(order), batch_size):
        idx = order[start:start + batch_size]
        with torch.autocast("cuda", dtype=torch.float16, enabled=amp):
            out[idx] = embed(model, [texts[i] for i in idx], device)
    return out


@torch.no_grad()
def evaluate(model, rows, labels, pool, args):
    """Full-pool retrieval metrics + full-pool cross-entropy (comparable across splits)."""
    if not rows:
        return {"n": 0}
    pool_vec = encode_all(model, [labels.eval_text(u) for u in pool], args.device,
                          args.eval_batch_size, args.amp)
    text_vec = encode_all(model, [input_text(r, args.input_format) for r in rows],
                          args.device, args.eval_batch_size, args.amp)
    index = {u: i for i, u in enumerate(pool)}
    target = torch.tensor([index[r["occupation_uri"]] for r in rows], device=args.device)
    scores = text_vec @ pool_vec.T
    loss = F.cross_entropy(scores * args.scale, target).item()
    gold = scores.gather(1, target[:, None])
    ranks = (scores > gold).sum(1).float() + 1
    result = {
        "n": len(rows),
        "loss": loss,
        "recall_at_1": (ranks <= 1).float().mean().item(),
        "recall_at_5": (ranks <= 5).float().mean().item(),
        "recall_at_10": (ranks <= 10).float().mean().item(),
        "mrr": (1 / ranks).mean().item(),
    }
    # Hierarchy-aware extra metric: is the top-1 occupation in the gold ISCO group?
    isco = [labels.info[u].get("isco", "") for u in pool]
    if any(isco):
        top1 = scores.argmax(1).tolist()
        gold_isco = [labels.info[r["occupation_uri"]].get("isco", "") for r in rows]
        for digits in (4, 2):
            hits = [bool(g) and isco[t][:digits] == g[:digits] for t, g in zip(top1, gold_isco)]
            result[f"isco{digits}_at_1"] = float(np.mean(hits))
    return result


@torch.no_grad()
def test_details(model, rows, labels, pool, args, run_dir, n_boot=2000):
    """Bootstrap 95% CIs (resampling CV profiles, not rows) + predictions CSV for error analysis."""
    pool_vec = encode_all(model, [labels.eval_text(u) for u in pool], args.device,
                          args.eval_batch_size, args.amp)
    text_vec = encode_all(model, [input_text(r) for r in rows], args.device,
                          args.eval_batch_size, args.amp)
    index = {u: i for i, u in enumerate(pool)}
    target = torch.tensor([index[r["occupation_uri"]] for r in rows], device=args.device)
    scores = text_vec @ pool_vec.T
    ranks = ((scores > scores.gather(1, target[:, None])).sum(1) + 1).cpu().numpy()
    top5 = scores.topk(5, dim=1).indices.cpu().tolist()
    with (run_dir / "test_predictions.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["profile_id", "experience_title", "text", "gold_occupation", "gold_rank",
                         "pred_1", "pred_2", "pred_3", "pred_4", "pred_5",
                         "manual_judgement (acceptable/wrong)"])
        for r, rank, top in zip(rows, ranks, top5):
            writer.writerow([r["profile_id"], r.get("experience_title", ""), r["text"][:500],
                             r["occupation_title"], int(rank),
                             *[labels.info[pool[c]]["title"] for c in top], ""])
    profiles = {}
    for i, r in enumerate(rows):  # experiences of one CV are correlated -> resample CVs
        profiles.setdefault(r["profile_id"], []).append(i)
    groups = list(profiles.values())
    rng = np.random.default_rng(args.seed)
    stats = {"mrr": [], "recall_at_1": [], "recall_at_5": [], "recall_at_10": []}
    for _ in range(n_boot):
        idx = np.concatenate([groups[g] for g in rng.integers(0, len(groups), len(groups))])
        rk = ranks[idx]
        stats["mrr"].append(np.mean(1 / rk))
        for k in (1, 5, 10):
            stats[f"recall_at_{k}"].append(np.mean(rk <= k))
    return {k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] for k, v in stats.items()}


@torch.no_grad()
def mine_hard_negatives(model, rows, labels, pool, args):
    """For each row, the top-k most similar *wrong* occupations under the current model."""
    pool_vec = encode_all(model, [labels.eval_text(u) for u in pool], args.device,
                          args.eval_batch_size, args.amp)
    text_vec = encode_all(model, [input_text(r) for r in rows], args.device,
                          args.eval_batch_size, args.amp)
    index = {u: i for i, u in enumerate(pool)}
    target = torch.tensor([index[r["occupation_uri"]] for r in rows], device=args.device)
    hard = {}
    confusable = getattr(args, "_confusable", {}) or {}
    for start in range(0, len(rows), 1024):
        scores = text_vec[start:start + 1024] @ pool_vec.T
        scores.scatter_(1, target[start:start + 1024, None], float("-inf"))
        for offset, r in enumerate(rows[start:start + 1024]):  # false-negative filter
            for u in confusable.get(norm_title(r.get("experience_title", "")), ()):
                if u in index:
                    scores[offset, index[u]] = float("-inf")
        top = scores.topk(args.hard_negatives_k, dim=1).indices.tolist()
        for offset, cols in enumerate(top):
            hard[id(rows[start + offset])] = [pool[c] for c in cols]
    return hard


def batch_loss(text_vec, label_vec, target, scale, symmetric, smoothing, n_positive_cols=None,
               ignore=None):
    logits = text_vec @ label_vec.T * scale  # B x U, labels are unique URIs (+ hard negatives)
    if ignore is not None:  # B x U bool: confusable (not truly wrong) columns are not negatives
        logits = logits.masked_fill(ignore, -1e4)
    loss = F.cross_entropy(logits, target, label_smoothing=smoothing)
    if symmetric:  # label -> texts, only for columns that are someone's positive
        lt = logits.T[:n_positive_cols]
        positive = torch.arange(lt.size(0), device=lt.device)[:, None] == target[None, :]
        loss = 0.5 * loss + 0.5 * -(
            torch.logsumexp(lt.masked_fill(~positive, float("-inf")), 1)
            - torch.logsumexp(lt, 1)
        ).mean()
    return loss


def configure(model, args):
    transformer = model[0].auto_model
    embeddings = getattr(transformer, "embeddings", None) or getattr(transformer, "embed_tokens", None)
    if args.freeze_embeddings and embeddings is not None:
        for p in embeddings.parameters():
            p.requires_grad = False
    encoder = getattr(transformer, "encoder", None)
    layers = list(getattr(encoder, "layer", None) or getattr(transformer, "layers", []))
    if args.gradient_checkpointing and hasattr(transformer, "gradient_checkpointing_enable"):
        transformer.gradient_checkpointing_enable()
    for layer in layers[:args.freeze_layers]:
        for p in layer.parameters():
            p.requires_grad = False
    if args.dropout is not None:
        for m in transformer.modules():
            if isinstance(m, torch.nn.Dropout):
                m.p = args.dropout
    return {
        "trainable_parameters": sum(p.numel() for p in model.parameters() if p.requires_grad),
        "total_parameters": sum(p.numel() for p in model.parameters()),
    }


def make_optimizer(model, args, total_steps):
    from transformers import get_linear_schedule_with_warmup

    decay, no_decay = [], []
    for name, p in model.named_parameters():
        if not p.requires_grad:
            continue
        (no_decay if p.ndim < 2 or "LayerNorm" in name else decay).append(p)
    optimizer = torch.optim.AdamW(
        [{"params": decay, "weight_decay": args.weight_decay},
         {"params": no_decay, "weight_decay": 0.0}],
        lr=args.learning_rate,
    )
    scheduler = get_linear_schedule_with_warmup(
        optimizer, int(total_steps * args.warmup_ratio), total_steps
    )
    return optimizer, scheduler


# ---------------------------------------------------------------------- plots
def save_history(history, run_dir):
    path = run_dir / "training_history.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(history[-1].keys()))
        writer.writeheader()
        writer.writerows(history)
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    epochs = [h["epoch"] for h in history]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    axes[0].plot(epochs, [h["train_loss"] for h in history], marker="o", label="train (eval mode)")
    axes[0].plot(epochs, [h["val_loss"] for h in history], marker="o", label="validation")
    axes[0].set(xlabel="epoch", ylabel="full-pool cross-entropy", title="Loss")
    axes[0].legend()
    for key in ("val_recall_at_1", "val_recall_at_5", "val_recall_at_10", "val_mrr"):
        axes[1].plot(epochs, [h[key] for h in history], marker="o", label=key)
    axes[1].plot(epochs, [h["train_mrr"] for h in history], "--", label="train_mrr")
    axes[1].set(xlabel="epoch", ylim=(0, 1), title="Retrieval metrics")
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(run_dir / "curves.png", dpi=130)
    plt.close(fig)


# ----------------------------------------------------------------------- main
def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=None, help="folder with train/validation/test.jsonl (auto)")
    p.add_argument("--occupations-csv", type=Path, default=None, help="ESCO occupations csv (auto, optional)")
    p.add_argument("--output-dir", type=Path, default=None)
    p.add_argument("--model", default="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    p.add_argument("--epochs", type=int, default=8)
    p.add_argument("--batch-size", type=int, default=64)
    p.add_argument("--eval-batch-size", type=int, default=256)
    p.add_argument("--learning-rate", type=float, default=3e-5)
    p.add_argument("--weight-decay", type=float, default=0.01)
    p.add_argument("--warmup-ratio", type=float, default=0.1)
    p.add_argument("--max-seq-length", type=int, default=192)
    p.add_argument("--scale", type=float, default=20.0, help="1 / temperature")
    p.add_argument("--label-smoothing", type=float, default=0.0)
    p.add_argument("--dropout", type=float, default=None, help="override all dropout p (default: keep 0.1)")
    p.add_argument("--freeze-embeddings", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--freeze-layers", type=int, default=0, help="freeze the N lowest transformer layers")
    p.add_argument("--symmetric", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--input-format", choices=("title_desc", "desc"), default="title_desc")
    p.add_argument("--label-format", choices=("title_desc", "title"), default="title_desc")
    p.add_argument("--label-languages", default="en",
                   help="ESCO languages whose labels are used as train-time synonyms (eval stays English)")
    p.add_argument("--gradient-checkpointing", action="store_true", help="less VRAM for large models")
    p.add_argument("--alt-label-prob", type=float, default=0.3, help="train-time ESCO alt-label augmentation")
    p.add_argument("--context", choices=("none", "previous", "neighbours"), default="neighbours",
                   help="add the previous (and next) job titles of the same CV to the input")
    p.add_argument("--query-prefix", default=None, help="default: 'query: ' for e5 models, else ''")
    p.add_argument("--passage-prefix", default=None, help="default: 'passage: ' for e5 models, else ''")
    p.add_argument("--hard-negatives-k", type=int, default=10,
                   help="mine the top-k wrong occupations per row each epoch (0 = off)")
    p.add_argument("--hard-negatives-per-row", type=int, default=1)
    p.add_argument("--filter-false-negatives", action=argparse.BooleanOptionalAction, default=True,
                   help="never use as a negative an occupation that the same job title is also labelled "
                        "with / an ESCO synonym of (label-noise guard)")
    p.add_argument("--extra-sources", default="",
                   help="comma list of extra title-only training pairs: esco (ESCO alt labels of the "
                        "--label-languages), jobbert (JobBERT val split). Empty = TechWolf only")
    p.add_argument("--extra-per-epoch", type=int, default=4000,
                   help="extra pairs sampled per epoch, split evenly across --extra-sources")
    p.add_argument("--jobbert-dir", type=Path, default=None, help="folder with jobbert_ds_{val,test}.csv (auto)")
    p.add_argument("--external-test", action=argparse.BooleanOptionalAction, default=True,
                   help="also report JobBERT test split (external dataset, full ESCO pool)")
    p.add_argument("--merge-validation", action="store_true",
                   help="FINAL run only: train on train+validation for exactly --epochs "
                        "(pick --epochs from an earlier validated run); no early stopping")
    p.add_argument("--run-name", default="", help="label stored in metrics.json (for sweeps)")
    p.add_argument("--candidate-pool", choices=("dataset", "esco"), default="dataset",
                   help="dataset = occupations seen in train+val+test (as before); esco = all ESCO occupations")
    p.add_argument("--patience", type=int, default=2)
    p.add_argument("--min-delta", type=float, default=0.002)
    p.add_argument("--train-eval-sample", type=int, default=1000)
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
    is_e5 = "e5" in args.model.lower()
    is_qwen = "qwen" in args.model.lower()
    if args.query_prefix is None:
        args.query_prefix = ("query: " if is_e5 else
                             "Instruct: Given a work experience from a CV, retrieve the ESCO occupation it "
                             "corresponds to\nQuery: " if is_qwen else "")
    if args.passage_prefix is None:
        args.passage_prefix = "passage: " if is_e5 else ""
    return args


def main():
    args = parse_args()
    from sentence_transformers import SentenceTransformer

    roots = ["/kaggle/input"] if ON_KAGGLE else ["data/processed/anonymous-working-histories"]
    if args.data_dir is None:
        found = find_file("train.jsonl", roots)
        if found is None:
            raise FileNotFoundError("train.jsonl not found; pass --data-dir")
        args.data_dir = found.parent
    if args.occupations_csv is None:
        args.occupations_csv = (find_file("occupations_slim.csv", [args.data_dir, *roots])
                                or find_file("occupations.csv", [args.data_dir, *roots, "data/processed"]))
    if args.output_dir is None:
        args.output_dir = Path("/kaggle/working/occupation_v2" if ON_KAGGLE
                               else "data/experiments/occupation_v2")

    seed_everything(args.seed)
    rng = random.Random(args.seed)
    train = load_jsonl(args.data_dir / "train.jsonl")
    validation = load_jsonl(args.data_dir / "validation.jsonl")
    test = load_jsonl(args.data_dir / "test.jsonl")
    for rows in (train, validation, test):
        build_inputs(rows, args)  # before any subsampling: needs CV order
    if args.max_train_rows:
        train = rng.sample(train, min(args.max_train_rows, len(train)))
    if args.merge_validation:
        train = train + validation
        args.patience = 10 ** 9
    esco = load_esco(args.occupations_csv, tuple(args.label_languages.split(",")))
    labels = Labels(train + validation + test, esco, args.label_format, args.alt_label_prob,
                    args.passage_prefix)
    if args.candidate_pool == "esco" and esco:
        pool = sorted(labels.info)
    else:
        pool = sorted({r["occupation_uri"] for r in train + validation + test})
    train_uris = {r["occupation_uri"] for r in train}
    train_probe = rng.sample(train, min(args.train_eval_sample, len(train)))

    # ---- extra title-only data (ESCO synonyms, JobBERT) + external test set
    if args.jobbert_dir is None:
        found = find_file("jobbert_ds_val.csv", (["/kaggle/input"] if ON_KAGGLE else ["data/external"]))
        args.jobbert_dir = found.parent if found else None
    jb = lambda split: (args.jobbert_dir / f"jobbert_ds_{split}.csv") if args.jobbert_dir else None
    sources = [s.strip() for s in args.extra_sources.split(",") if s.strip()]
    extra = {}
    if "esco" in sources:
        extra["esco"] = esco_synonym_rows(esco, args.query_prefix)
    if "jobbert" in sources:
        extra["jobbert"] = load_jobbert(jb("val"), esco, args.query_prefix, "jobbert")
    for name, rows in extra.items():
        if not rows:
            raise SystemExit(f"--extra-sources {name}: no rows loaded (missing file or ESCO csv?)")
    ext_test = load_jobbert(jb("test"), esco, args.query_prefix, "jobbert_test") if args.external_test else []
    full_pool = sorted(labels.info)  # every ESCO occupation + any dataset URI missing from the csv
    per_source = args.extra_per_epoch // max(1, len(extra))
    extra_per_epoch = sum(min(per_source, len(v)) for v in extra.values())
    args._confusable = (confusable_map(train + [r for v in extra.values() for r in v], esco)
                        if args.filter_false_negatives else {})

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_seed{args.seed}"
    run_dir = args.output_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    best_dir = run_dir / "best_checkpoint"
    config = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()
              if not k.startswith("_")}
    config.update(extra_rows_available={k: len(v) for k, v in extra.items()},
                  extra_rows_per_epoch=extra_per_epoch, external_test_rows=len(ext_test),
                  ambiguous_titles=len(args._confusable),
                  example_input=train[0]["_input"][:300],
                  example_label=labels.eval_text(train[0]["occupation_uri"]),
                  on_kaggle=ON_KAGGLE, train_rows=len(train), validation_rows=len(validation),
                  test_rows=len(test), candidate_pool_size=len(pool),
                  esco_labels_loaded=len(esco),
                  gpu=torch.cuda.get_device_name(0) if torch.cuda.is_available() else None)
    print(json.dumps(config, indent=2), flush=True)

    model = SentenceTransformer(args.model, device=args.device)
    model.max_seq_length = args.max_seq_length
    config.update(configure(model, args))
    (run_dir / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    print(f"trainable params: {config['trainable_parameters']:,} / {config['total_parameters']:,}", flush=True)

    steps_per_epoch = (len(train) + extra_per_epoch + args.batch_size - 1) // args.batch_size
    optimizer, scheduler = make_optimizer(model, args, steps_per_epoch * args.epochs)
    scaler = torch.amp.GradScaler("cuda", enabled=args.amp)

    def log_epoch(epoch, train_loss_online, seconds):
        tr = evaluate(model, train_probe, labels, pool, args)
        va = evaluate(model, validation, labels, pool, args)
        row = {"epoch": epoch, "online_train_loss": train_loss_online,
               "train_loss": tr["loss"], "val_loss": va["loss"], "train_mrr": tr["mrr"],
               **{f"val_{k}": v for k, v in va.items() if k not in ("n", "loss")},
               "lr": scheduler.get_last_lr()[0], "epoch_seconds": seconds,
               "gpu_peak_gb": torch.cuda.max_memory_allocated() / 1024**3 if torch.cuda.is_available() else 0}
        print(json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}), flush=True)
        return row

    history = [log_epoch(0, float("nan"), 0.0)]  # pretrained baseline
    best_mrr, best_epoch, bad_epochs, stop_reason = history[0]["val_mrr"], 0, 0, "max_epochs"
    model.save(str(best_dir))
    started_all = time.perf_counter()

    for epoch in range(1, args.epochs + 1):
        started = time.perf_counter()
        model.train()
        hard = (mine_hard_negatives(model, train, labels, pool, args)
                if args.hard_negatives_k > 0 else {})
        model.train()
        order = list(train)
        for rows in extra.values():  # fresh sample of the extra pairs every epoch
            order += rng.sample(rows, min(per_source, len(rows)))
        rng.shuffle(order)  # new batches every epoch
        confusable = args._confusable
        total, count = 0.0, 0
        for start in range(0, len(order), args.batch_size):
            batch = order[start:start + args.batch_size]
            uris = list(dict.fromkeys(r["occupation_uri"] for r in batch))
            col = {u: i for i, u in enumerate(uris)}
            target = torch.tensor([col[r["occupation_uri"]] for r in batch], device=args.device)
            n_positive = len(uris)
            negatives = [u for r in batch if id(r) in hard
                         for u in rng.sample(hard[id(r)], min(args.hard_negatives_per_row, len(hard[id(r)])))]
            columns = list(dict.fromkeys(uris + negatives))
            ignore = None
            if confusable:
                cidx = {u: j for j, u in enumerate(columns)}
                cells = [(i, cidx[u]) for i, r in enumerate(batch)
                         for u in confusable.get(norm_title(r.get("experience_title", "")), ())
                         if u in cidx and u != r["occupation_uri"]]
                if cells:
                    ignore = torch.zeros(len(batch), len(columns), dtype=torch.bool, device=args.device)
                    ignore[tuple(torch.tensor(cells, device=args.device).T)] = True
            with torch.autocast("cuda", dtype=torch.float16, enabled=args.amp):
                text_vec = embed(model, [input_text(r) for r in batch], args.device)
                label_vec = embed(model, [labels.train_text(u, rng) for u in columns], args.device)
            loss = batch_loss(text_vec, label_vec, target, args.scale, args.symmetric,
                              args.label_smoothing, n_positive, ignore)
            if not torch.isfinite(loss):
                raise FloatingPointError(f"non-finite loss at epoch {epoch}")
            optimizer.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
            scaler.step(optimizer)
            scaler.update()
            scheduler.step()
            total += loss.item() * len(batch)
            count += len(batch)
        row = log_epoch(epoch, total / count, time.perf_counter() - started)
        history.append(row)
        save_history(history, run_dir)
        if args.merge_validation or row["val_mrr"] > best_mrr + args.min_delta:
            # with --merge-validation the val numbers are not held-out: keep the last epoch
            best_mrr, best_epoch, bad_epochs = row["val_mrr"], epoch, 0
            model.save(str(best_dir))
        else:
            bad_epochs += 1
            if bad_epochs >= args.patience:
                stop_reason = "early_stopping"
                break

    del model, optimizer
    torch.cuda.empty_cache()
    best = SentenceTransformer(str(best_dir), device=args.device)
    best.max_seq_length = args.max_seq_length
    report = {
        "run_id": run_id,
        "run_name": args.run_name,
        "validation_used_for_training": args.merge_validation,
        "best_epoch": best_epoch,
        "best_validation_mrr": best_mrr,
        "baseline_validation": {k.replace("val_", ""): v for k, v in history[0].items() if k.startswith("val_")},
        "stop_reason": stop_reason,
        "train_seconds": time.perf_counter() - started_all,
        "checkpoint": str(best_dir),
        "config": config,
    }
    if not args.skip_test:  # evaluated once, after model selection on validation
        report["test"] = evaluate(best, test, labels, pool, args)
        report["test_unseen_occupations"] = evaluate(
            best, [r for r in test if r["occupation_uri"] not in train_uris], labels, pool, args)
        report["test_95ci"] = test_details(best, test, labels, pool, args, run_dir)
        if len(full_pool) > len(pool):  # harder, realistic setting: all 3,039 ESCO occupations
            report["test_full_esco_pool"] = evaluate(best, test, labels, full_pool, args)
    if ext_test and not args.skip_test:  # external dataset (different source), titles only, full ESCO pool
        seen = {norm_title(r.get("experience_title", "")) for r in train}
        seen |= {norm_title(r["experience_title"]) for v in extra.values() for r in v}
        report["external_jobbert_test"] = evaluate(best, ext_test, labels, full_pool, args)
        report["external_jobbert_test_unseen_titles"] = evaluate(
            best, [r for r in ext_test if norm_title(r["experience_title"]) not in seen],
            labels, full_pool, args)
    (run_dir / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "config"}, indent=2), flush=True)
    if args.zip_checkpoint:
        archive = shutil.make_archive(str(run_dir / "best_checkpoint"), "zip", best_dir)
        print(f"checkpoint zipped -> {archive}")


if __name__ == "__main__":
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    main()
