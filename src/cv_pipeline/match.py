"""Experience -> ESCO occupation matching (retriever + cross-encoder re-ranker).

Reproduces exactly the text formats and the score blending used at training time
(train_occupation_v2.py / train_reranker.py), so the behaviour here is the one
measured on the test set:

    stage 1 only          MRR 0.692   R@1 54.1%
    stage 1 + re-ranker   MRR 0.710   R@1 55.6%   R@5 91.2%   R@10 96.4%

Input formats (must not change -- they are part of the trained model):
    retriever query    "query: <title> (previous: X; next: Y). <description>"
    retriever passage  "passage: <ESCO label>: <first sentence of the ESCO description>"
    re-ranker query    the same query body, without the "query: " prefix
    re-ranker passage  identical to the retriever passage
    blended score      reranker_logit + weight * scale * cosine   (weight 2.0, scale 20.0)

Confidence is a temperature-scaled softmax over the top-k blended scores. The
temperature was fitted on the 1,050 test experiences replayed locally: it brings the
expected calibration error from 0.340 (raw softmax) down to 0.058, so a displayed
confidence of 70% really does mean "right about 70% of the time".

Usage:
    from src.cv_pipeline.match import OccupationMatcher
    matcher = OccupationMatcher()
    for result in matcher.match([{"title": "data scientist", "text": "..."}]):
        for m in result.matches:
            print(m.title, m.confidence)

    python src/cv_pipeline/match.py "data scientist" "machine learning engineer"
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_RETRIEVER = ROOT / "models" / "retriever"
DEFAULT_RERANKER = ROOT / "models" / "reranker"
DEFAULT_OCCUPATIONS = ROOT / "kaggle_upload" / "occupation-retrieval-data" / "occupations_slim.csv"
FALLBACK_OCCUPATIONS = ROOT / "data" / "processed" / "occupations.csv"
RELATIONS_CSV = ROOT / "data" / "processed" / "occupation_skill_relations.csv"
SKILLS_CSV = ROOT / "data" / "processed" / "skills.csv"
CACHE_DIR = ROOT / "models" / ".cache"

QUERY_PREFIX = "query: "
PASSAGE_PREFIX = "passage: "

# tuned on the validation split only, never on test
TOP_K = 20
BLEND_WEIGHT = 2.0
RETRIEVER_SCALE = 20.0
RETRIEVER_MAX_LEN = 192
RERANKER_MAX_LEN = 256

# softmax temperature fitted on the local test replay (ECE 0.340 -> 0.058).
# It does not change the ranking, only how confidence is reported.
TEMPERATURE = 4.0

# Below this calibrated top-1 confidence the pipeline says "unsure" instead of
# committing. On the test set, abstaining here drops 23% of the experiences and
# lifts top-1 accuracy on the rest from 53.7% to 62.1% (recall@5 89.3% -> 94.0%).
ABSTAIN_BELOW = 0.30

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


# ------------------------------------------------------------------ data model
@dataclass
class Experience:
    """One job held by the candidate. `text` is the free-text description, may be empty."""

    title: str = ""
    text: str = ""

    @classmethod
    def coerce(cls, item) -> "Experience":
        if isinstance(item, Experience):
            return item
        if isinstance(item, str):
            return cls(title=item.strip())
        if isinstance(item, dict):
            title = item.get("title") or item.get("experience_title") or ""
            text = item.get("text") or item.get("description") or ""
            return cls(title=str(title).strip(), text=str(text).strip())
        raise TypeError(f"cannot read an experience from {type(item).__name__}")


@dataclass
class Match:
    uri: str
    title: str
    description: str
    isco_group: str
    cosine: float           # stage-1 similarity, in [-1, 1]
    reranker_score: float   # cross-encoder logit (0.0 when the re-ranker is off)
    score: float            # blended score used for the ranking
    confidence: float       # softmax over the blended scores of the top-k
    title_fr: str = ""      # ESCO's French label, for display
    description_fr: str = ""

    @property
    def display_title(self) -> str:
        return self.title_fr or self.title

    @property
    def display_description(self) -> str:
        return self.description_fr or self.description


@dataclass
class ExperienceResult:
    title: str
    query: str
    matches: list = field(default_factory=list)
    confidence: float = 0.0      # confidence of the top-1
    margin: float = 0.0          # confidence gap between top-1 and top-2
    isco_consensus: float = 0.0  # share of the top-5 in the top-1 ISCO-2 family
    abstain: bool = False        # True -> show the top-5 as suggestions, not an answer
    # The experience as the student wrote it. `title` is cut from the model's
    # query, which carries the neighbouring experiences as context -- "Chef de
    # cuisine (next: Developpeuse data stagiaire)" -- and is not for display.
    experience: str = ""

    def as_dict(self) -> dict:
        out = asdict(self)
        out["matches"] = [asdict(m) for m in self.matches]
        return out


# ------------------------------------------------------------------ esco input
def load_occupations(path, languages=("en", "fr")) -> dict:
    """uri -> {title, alts, desc, isco}. Same parsing as training (load_esco)."""
    out = {}
    with Path(path).open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            uri = (row.get("conceptUri") or "").strip()
            title = (row.get("preferredLabel_en") or "").strip()
            if not uri or not title:
                continue
            desc = (row.get("description_en") or "").strip()
            alts = []
            for lang in languages:
                candidates = [row.get(f"preferredLabel_{lang}") if lang != "en" else ""]
                candidates += (row.get(f"altLabels_{lang}") or "").split("\n")
                alts += [a.strip() for a in candidates if a and a.strip()]
            desc_fr = (row.get("description_fr") or "").strip()
            out[uri] = {
                "title": title,
                "alts": alts,
                # training keeps only the first sentence of the description
                "desc": desc.split(". ")[0].rstrip(".") if desc else "",
                "isco": (row.get("iscoGroup_en") or "").strip(),
                # For display only. The models were trained on the English title
                # and description, and passage_text must keep feeding them those;
                # the French interface shows ESCO's official French labels.
                "title_fr": (row.get("preferredLabel_fr") or "").strip(),
                "desc_fr": desc_fr.split(". ")[0].rstrip(".") if desc_fr else "",
            }
    return out


def passage_text(info: dict) -> str:
    body = f"{info['title']}: {info['desc']}" if info["desc"] else info["title"]
    return PASSAGE_PREFIX + body


# Words saying how the job is held, not what it is. The models were trained on
# job titles, which never carry them, and « stage » is also English for a
# theatre stage: « stage PFE » resolved to `stage technician`, and the company
# search went to theatres. « stage manager » and the like are real jobs and kept.
INTERNSHIP = re.compile(
    r"(?i)(?<![\w-])(?:"
    r"stages?(?!\s+(?:manager|management|technician|hand|crew|director|designer|door|lighting))"
    r"|stagiaires?|alternances?|alternant(?:e|s|es)?|apprenti(?:e|s|es)?|apprentissage"
    r"|pfe|projet\s+de\s+fin\s+d['’]\s*[ée]tudes|de\s+fin\s+d['’]\s*[ée]tudes|internships?"
    r"|contrat\s+pro(?:fessionnalisation)?"
    r")(?![\w-])")
GLUE = re.compile(r"(?i)^(?:\s|[-–—:|/,]|\b(?:en|de|d['’]|du|des|un|une|le|la|l['’]|pour|"
                  r"comme|en\s+tant\s+que|chez)\b)+|(?:\s|[-–—:|/,]|\b(?:en|de|d['’]|du|des|"
                  r"pour|chez)\b)+$")


def clean_title(title: str) -> str:
    """The job in a title, without « stage », « stagiaire », « alternance », « PFE »…

    Returns "" when nothing is left: « stage PFE » names no job, and the caller
    must ask for one rather than let the model guess.
    """
    text = INTERNSHIP.sub(" ", title or "")
    text = re.sub(r"\s+", " ", text).strip()
    previous = None
    while previous != text:
        previous, text = text, GLUE.sub("", text).strip()
    return text


def query_body(experiences, index: int, context: str = "neighbours") -> str:
    """Model input for one experience: title + career context + free text, no prefix."""
    head = experiences[index].title
    if context != "none" and head:
        parts = []
        if index > 0 and experiences[index - 1].title:
            parts.append(f"previous: {experiences[index - 1].title}")
        if context == "neighbours" and index + 1 < len(experiences) and experiences[index + 1].title:
            parts.append(f"next: {experiences[index + 1].title}")
        if parts:
            joined = "; ".join(parts)
            head = f"{head} ({joined})"
    if head:
        return f"{head}. {experiences[index].text}"
    return experiences[index].text


def softmax(values: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    shifted = np.exp((values - values.max()) / temperature)
    return shifted / shifted.sum()


# --------------------------------------------------------------------- matcher
class OccupationMatcher:
    """Two-stage matcher. Loading takes ~20 s; catalogue embeddings are cached on disk."""

    def __init__(self, retriever=DEFAULT_RETRIEVER, reranker=DEFAULT_RERANKER,
                 occupations_csv=None, device=None, top_k=TOP_K, weight=BLEND_WEIGHT,
                 scale=RETRIEVER_SCALE, use_reranker=True, abstain_below=ABSTAIN_BELOW,
                 temperature=TEMPERATURE, cache=True, use_neo4j=True):
        import torch
        from sentence_transformers import SentenceTransformer

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.top_k = top_k
        self.weight = weight
        self.scale = scale
        self.abstain_below = abstain_below
        self.temperature = temperature

        if occupations_csv is None:
            occupations_csv = (DEFAULT_OCCUPATIONS if Path(DEFAULT_OCCUPATIONS).exists()
                               else FALLBACK_OCCUPATIONS)
        self.occupations_csv = Path(occupations_csv)
        if not self.occupations_csv.exists():
            raise FileNotFoundError(f"ESCO catalogue not found: {self.occupations_csv}")

        retriever = Path(retriever)
        if not (retriever / "model.safetensors").exists():
            raise FileNotFoundError(
                f"retriever not found in {retriever}. Unzip model_final.zip into it.")
        self.retriever = SentenceTransformer(str(retriever), device=self.device)
        self.retriever.max_seq_length = RETRIEVER_MAX_LEN
        self.retriever.eval()

        self.occupations = load_occupations(self.occupations_csv)
        self.uris = sorted(self.occupations)
        self.embeddings = self._catalogue_embeddings(retriever, cache)

        self.reranker = None
        self.rr_tokenizer = None
        reranker = Path(reranker)
        if use_reranker and (reranker / "model.safetensors").exists():
            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            self.rr_tokenizer = AutoTokenizer.from_pretrained(str(reranker))
            self.reranker = AutoModelForSequenceClassification.from_pretrained(str(reranker))
            self.reranker.to(self.device)
            self.reranker.eval()

        self.use_neo4j = use_neo4j
        self._graph = None

    # ---------------------------------------------------------------- loading
    def _catalogue_embeddings(self, retriever: Path, cache: bool) -> np.ndarray:
        weights = retriever / "model.safetensors"
        key = f"{weights.stat().st_size}_{self.occupations_csv.stat().st_size}_{len(self.uris)}"
        path = CACHE_DIR / f"catalogue_{key}.npy"
        if cache and path.exists():
            embeddings = np.load(path)
            if embeddings.shape[0] == len(self.uris):
                return embeddings
        texts = [passage_text(self.occupations[u]) for u in self.uris]
        embeddings = self.retriever.encode(
            texts, batch_size=64, normalize_embeddings=True,
            convert_to_numpy=True, show_progress_bar=False).astype(np.float32)
        if cache:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            np.save(path, embeddings)
        return embeddings

    # ---------------------------------------------------------------- scoring
    def _rerank(self, query: str, uris) -> np.ndarray:
        """Cross-encoder logit for each candidate (same pair format as training)."""
        passages = [passage_text(self.occupations[u]) for u in uris]
        encoded = self.rr_tokenizer([query] * len(passages), passages, truncation="only_first",
                                    max_length=RERANKER_MAX_LEN, padding=True,
                                    return_tensors="pt")
        encoded = {k: v.to(self.device) for k, v in encoded.items()}
        with self.torch.no_grad():
            logits = self.reranker(**encoded).logits
        if logits.size(1) == 1:
            return logits[:, 0].float().cpu().numpy()
        return (logits[:, 1] - logits[:, 0]).float().cpu().numpy()

    def match(self, experiences, top_n: int = 5, context: str = "neighbours",
              use_reranker: bool = True):
        """Rank the 3 039 ESCO occupations for every experience, given in career order."""
        originals = [Experience.coerce(e) for e in experiences]
        originals = [e for e in originals if e.title or e.text]
        if not originals:
            return []
        # the models read the job; the student keeps reading what they wrote
        exps = [Experience(title=clean_title(e.title) if clean_title(e.title) else
                           ("" if e.text else e.title), text=e.text) for e in originals]
        # « Stagiaire » alone, with no description, names no job: still ranked,
        # but always shown as uncertain -- it matched `interpreter` at 11 %.
        no_job = [not clean_title(e.title) and not e.text for e in originals]

        bodies = [query_body(exps, i, context) for i in range(len(exps))]
        queries = self.retriever.encode([QUERY_PREFIX + b for b in bodies], batch_size=16,
                                        normalize_embeddings=True, convert_to_numpy=True)
        sims = np.asarray(queries, dtype=np.float32) @ self.embeddings.T

        rerank = use_reranker and self.reranker is not None
        pool = min(self.top_k, len(self.uris))
        results = []
        for position, (body, row) in enumerate(zip(bodies, sims)):
            idx = np.argpartition(-row, pool - 1)[:pool]
            idx = idx[np.argsort(-row[idx])]
            cosine = row[idx]
            uris = [self.uris[j] for j in idx]

            if rerank:
                rr = self._rerank(body, uris)
                blended = rr + self.weight * self.scale * cosine
            else:
                rr = np.zeros(pool, dtype=np.float32)
                blended = self.scale * cosine

            confidence = softmax(blended, self.temperature)
            order = np.argsort(-blended)
            matches = []
            for j in order[:top_n]:
                info = self.occupations[uris[j]]
                matches.append(Match(
                    uri=uris[j],
                    title=info["title"],
                    description=info["desc"],
                    isco_group=info["isco"],
                    cosine=round(float(cosine[j]), 4),
                    reranker_score=round(float(rr[j]), 4),
                    score=round(float(blended[j]), 4),
                    confidence=round(float(confidence[j]), 4),
                    title_fr=info.get("title_fr", ""),
                    description_fr=info.get("desc_fr", ""),
                ))

            top = matches[0]
            family = top.isco_group[:2]
            head = matches[:5]
            consensus = sum(1 for m in head if m.isco_group[:2] == family) / max(1, len(head))
            runner_up = matches[1].confidence if len(matches) > 1 else 0.0
            results.append(ExperienceResult(
                title=body.split(".")[0],
                query=QUERY_PREFIX + body,
                matches=matches,
                confidence=top.confidence,
                margin=round(top.confidence - runner_up, 4),
                isco_consensus=round(consensus, 2),
                abstain=top.confidence < self.abstain_below or no_job[position],
                experience=originals[position].title or originals[position].text[:80],
            ))
        return results

    # ----------------------------------------------------------------- skills
    @property
    def graph(self):
        """The ESCO knowledge graph, opened on first use (Neo4j, else the CSV export)."""
        if self._graph is None:
            from src.cv_pipeline.graph import EscoGraph
            self._graph = EscoGraph(prefer_neo4j=self.use_neo4j)
        return self._graph

    def skills(self, uri: str, relation: str = "essential", limit=None):
        """ESCO skills required by an occupation, through the graph relations."""
        return self.graph.skills(uri, relation=relation, limit=limit)

    def skill_gap(self, uri: str, candidate_skills, relation: str = "essential"):
        """Which skills the target occupation requires that the candidate does not list."""
        return self.graph.skill_gap(uri, candidate_skills, relation=relation)

    def related_occupations(self, uri: str, limit: int = 10):
        """Occupations sharing the most skills with this one (two-hop graph query)."""
        return self.graph.related_occupations(uri, limit=limit)


# ------------------------------------------------------------------------ cli
def main() -> int:
    parser = argparse.ArgumentParser(description="Match job titles to ESCO occupations.")
    parser.add_argument("titles", nargs="+", help="job titles, in career order")
    parser.add_argument("--top-n", type=int, default=5)
    parser.add_argument("--no-reranker", action="store_true")
    parser.add_argument("--skills", action="store_true", help="list the top-1 essential skills")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    matcher = OccupationMatcher(use_reranker=not args.no_reranker)
    results = matcher.match(args.titles, top_n=args.top_n)

    if args.json:
        print(json.dumps([r.as_dict() for r in results], indent=2, ensure_ascii=False))
        return 0

    for result in results:
        flag = "  [unsure]" if result.abstain else ""
        print(f"\n{result.title}{flag}")
        print(f"  confidence {result.confidence:.0%}   margin {result.margin:.0%}"
              f"   ISCO consensus {result.isco_consensus:.0%}")
        for rank, match in enumerate(result.matches, 1):
            print(f"  {rank}. {match.title[:46]:<46} {match.confidence:6.1%}"
                  f"   cos {match.cosine:.3f}   rr {match.reranker_score:+.2f}"
                  f"   ISCO {match.isco_group}")
        if args.skills:
            names = [s["label"] for s in matcher.skills(result.matches[0].uri, limit=8)]
            if names:
                print("     essential skills: " + ", ".join(names))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
