"""Check what a letter says about the student against the graph, not against an LLM.

The letter's first gate (letter.unsupported_terms) catches invented names and
numbers. What it cannot see is a claim in ordinary words: "j'ai conçu des
tableaux de bord" when nothing in the CV is about dashboards. Until now a second
LLM judged each sentence; on the 9B it caught 0 of 3 inventions, on the 27B 1 of
3, which is the weakest point the benchmark found.

This module replaces that judge with the same machinery the rest of the project
uses to read a CV:

    1. the sentence is linked to the ESCO competences it claims (the fine-tuned
       retriever proposes, the cross-encoder chooses -- nothing is generated);
    2. the CV's own lines are linked the same way, plus the competences the graph
       already recognised for the student;
    3. a claimed competence is *covered* when the CV holds it, or holds a
       competence ESCO relates to it (RELATED_SKILL), or one under the same
       parent group (HAS_BROADER). Otherwise the claim is not backed by the CV;
    4. a sentence a CV line already says almost word for word (high cosine) is
       never flagged, whatever the linker thinks.

The decision here is plain Python over numbers, so it is tested without a model.
The numbers (linker probabilities, cosines) are computed once on Kaggle by
kaggle_llm/claims.py, because the encoders are too heavy for the author's PC.

What it cannot see, stated rather than hidden: a sentence whose claim ESCO has no
competence for, and a claim that is the right competence at the wrong scale
("stages" when the CV shows one internship). Those stay with the student, who
reads the letter in an editable box before it goes anywhere.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ESCO_EN = ROOT / "data" / "en" / "ESCO_EN"

LEVELS = ("exact", "related", "parent")


class ClaimGraph:
    """The two kinds of edge between competences that widen what counts as held."""

    def __init__(self, related: dict[str, set], parents: dict[str, set]):
        self.related = related
        self.parents = parents
        self._children: dict[str, set] = {}
        for child, groups in parents.items():
            for group in groups:
                self._children.setdefault(group, set()).add(child)

    @classmethod
    def from_esco(cls, folder: Path = ESCO_EN) -> "ClaimGraph":
        related: dict[str, set] = {}
        with (folder / "skillSkillRelations_en.csv").open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                a, b = row["originalSkillUri"], row["relatedSkillUri"]
                related.setdefault(a, set()).add(b)
                related.setdefault(b, set()).add(a)
        parents: dict[str, set] = {}
        with (folder / "broaderRelationsSkillPillar_en.csv").open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                parents.setdefault(row["conceptUri"], set()).add(row["broaderUri"])
        return cls(related, parents)

    def reach(self, uri: str, level: str = "parent") -> set:
        """Competences that count as covering `uri` at the chosen looseness."""
        out = {uri}
        if level in ("related", "parent"):
            out |= self.related.get(uri, set())
        if level == "parent":
            for group in self.parents.get(uri, set()):
                out |= self._children.get(group, set())
        return out


@dataclass
class ClaimVerdict:
    sentence: str
    claimed: list = field(default_factory=list)        # competence URIs the sentence claims
    uncovered: list = field(default_factory=list)      # the ones the CV does not back
    best_line_cosine: float = 0.0
    flagged: bool = False
    reason: str = ""

    def as_dict(self) -> dict:
        return {"sentence": self.sentence, "claimed": self.claimed, "uncovered": self.uncovered,
                "best_line_cosine": round(self.best_line_cosine, 3),
                "flagged": self.flagged, "reason": self.reason}


def check_claim(sentence: str, sentence_skills, cv_skills: set, line_cosines, graph: ClaimGraph,
                min_prob: float = 0.5, level: str = "related", said_cosine: float = 0.9,
                top: int = 1) -> ClaimVerdict:
    """Decide whether one sentence about the student is backed by the CV.

    sentence_skills  [(uri, probability), ...] best first, from the cross-encoder
    cv_skills        competence URIs the CV holds (its lines linked + the graph's own)
    line_cosines     cosine of the sentence against each CV line
    min_prob         a competence is claimed only if the linker is this sure of it
    level            how far from a held competence still counts as covered
    said_cosine      a CV line this close to the sentence already says it
    top              how many of the linker's best picks count as claimed
    """
    verdict = ClaimVerdict(sentence=sentence,
                           best_line_cosine=max(line_cosines, default=0.0))
    claimed = [uri for uri, prob in list(sentence_skills)[:top] if prob >= min_prob]
    verdict.claimed = claimed
    if not claimed:
        verdict.reason = "aucune compétence ESCO reliée : non vérifiable par le graphe"
        return verdict
    if verdict.best_line_cosine >= said_cosine:
        verdict.reason = "une ligne du CV dit déjà presque la même chose"
        return verdict
    held = set()
    for uri in cv_skills:
        held |= graph.reach(uri, level)
    verdict.uncovered = [uri for uri in claimed if uri not in held]
    if verdict.uncovered:
        verdict.flagged = True
        verdict.reason = "compétence revendiquée absente du CV et de son voisinage dans le graphe"
    else:
        verdict.reason = "compétence présente dans le CV ou voisine dans le graphe"
    return verdict
