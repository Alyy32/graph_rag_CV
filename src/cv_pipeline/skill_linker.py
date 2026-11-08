"""Choose which ESCO competence a sentence of work demonstrates.

The bi-encoder is a good search engine and a poor chooser: over the 13,939 ESCO
skills it puts the right competence somewhere in its top 20 for 90.6% of
activity sentences, but ranks it first only 59.8% of the time. Those thirty
points are a choosing problem, so a cross-encoder reads the sentence and the
candidate label together and scores the pair.

Nothing here generates text. The model returns a number for a (sentence,
competence) pair, over candidates the retriever supplied, so it cannot invent a
skill ESCO does not have. That is the whole reason this is a cross-encoder and
not a prompt.

Trained by training/train_skill_linker_kaggle.py on the ESCO descriptions
themselves: every skill carries a one-sentence definition of the activity it
is, in English and French, which makes 25,876 labelled pairs that nobody had to
write. The split is by skill, so a skill's English and French descriptions never
land on opposite sides of it.

The formats below are the ones training used, and they have to stay identical:

    query    the raw sentence, no prefix
    passage  "passage: " + the English preferred label, no description
    pairing  truncation on the query only, max_length 256

Getting any of those wrong silently costs accuracy, which is why the benchmark
and the extractor both come through this module instead of each writing its own.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = ROOT / "models" / "skill_linker"

PASSAGE_PREFIX = "passage: "
TOP_K = 20          # candidates the retriever hands over; training used 20
MAX_LENGTH = 256
BATCH_PAIRS = 256   # pairs per forward pass


class SkillLinker:
    """Re-score retriever candidates with the fine-tuned cross-encoder.

    Loading is lazy: the 470 MB checkpoint is only read when a sentence actually
    needs ranking, so importing this costs nothing and a missing checkpoint
    degrades to the retriever's own order rather than crashing.
    """

    def __init__(self, model_dir=MODEL_DIR, device: str | None = None,
                 max_length: int = MAX_LENGTH, batch_pairs: int = BATCH_PAIRS):
        self.model_dir = Path(model_dir)
        self.max_length = max_length
        self.batch_pairs = batch_pairs
        self._device = device
        self._model = None
        self._tokenizer = None

    @property
    def present(self) -> bool:
        """Is there a checkpoint to load? Checked without loading it."""
        return (self.model_dir / "config.json").exists()

    @property
    def device(self) -> str:
        if self._device is None:
            import torch
            self._device = "cuda" if torch.cuda.is_available() else "cpu"
        return self._device

    def _load(self):
        if self._model is not None:
            return
        if not self.present:
            raise FileNotFoundError(
                f"no skill linker at {self.model_dir}. Train one with "
                "training/train_skill_linker_kaggle.py, or unzip the Kaggle "
                "output there.")
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        self._tokenizer = AutoTokenizer.from_pretrained(str(self.model_dir))
        self._model = AutoModelForSequenceClassification.from_pretrained(
            str(self.model_dir)).to(self.device)
        self._model.eval()

    def score_pairs(self, sentences, labels) -> np.ndarray:
        """Score len(sentences) (sentence, label) pairs, one score each.

        `labels` are bare ESCO labels; the passage prefix is added here so no
        caller has to remember it.
        """
        import torch

        self._load()
        out = np.empty(len(sentences), dtype=np.float32)
        for start in range(0, len(sentences), self.batch_pairs):
            stop = min(start + self.batch_pairs, len(sentences))
            encoded = self._tokenizer(
                list(sentences[start:stop]),
                [PASSAGE_PREFIX + text for text in labels[start:stop]],
                truncation="only_first", max_length=self.max_length,
                padding=True, return_tensors="pt").to(self.device)
            with torch.no_grad():
                with torch.autocast("cuda", dtype=torch.float16,
                                    enabled=self.device == "cuda"):
                    logits = self._model(**encoded).logits
            # num_labels=1 during training, but a 2-logit checkpoint would also
            # be meaningful as the margin between the two classes
            column = (logits[:, 0] if logits.size(1) == 1
                      else logits[:, 1] - logits[:, 0])
            out[start:stop] = column.float().cpu().numpy()
        return out

    def rank(self, sentences, candidates, labels) -> np.ndarray:
        """Score a candidate list per sentence.

        candidates  (n, k) indices into `labels`, as the retriever ranked them
        returns     (n, k) scores in the same positions, so argmax picks the
                    competence the cross-encoder believes in most
        """
        candidates = np.asarray(candidates)
        if candidates.ndim != 2:
            raise ValueError("candidates must be (n_sentences, k)")
        flat_sentences, flat_labels = [], []
        for sentence, row in zip(sentences, candidates):
            for j in row:
                flat_sentences.append(sentence)
                flat_labels.append(labels[int(j)])
        scores = self.score_pairs(flat_sentences, flat_labels)
        return scores.reshape(candidates.shape)


def softmax(scores: np.ndarray, axis: int = -1) -> np.ndarray:
    """Turn a row of logits into probabilities that sum to one.

    Used for the acceptance gate: a raw logit says nothing on its own, while a
    probability over the candidate list says how much the model prefers its
    first choice to the other nineteen.
    """
    shifted = scores - np.max(scores, axis=axis, keepdims=True)
    exponentiated = np.exp(shifted)
    return exponentiated / np.sum(exponentiated, axis=axis, keepdims=True)
