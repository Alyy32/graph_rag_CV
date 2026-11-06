"""Extract the skills a CV claims, and link them to ESCO.

Objective 2 of the project: read a CV and work out which ESCO skills it
demonstrates, so they can be compared with what a target occupation requires.

Three tiers, reported separately, because they do not deserve equal trust:

  exact      the phrase is an ESCO label or one of its 86k alternative labels.
             "python" -> Python (computer programming), "cybersécurité" -> cyber
             security. High precision, works in English and French.
  semantic   no label matches, so the phrase is embedded and compared with the
             13,939 ESCO skills. Accepted above a similarity threshold.
  unmatched  neither worked. This bucket is kept and shown rather than hidden:
             ESCO has no Docker, Kubernetes, Spring Boot, React or Neo4j, so a
             developer CV will always leave some skills here. Dropping them
             silently would overstate what the system understood.

The lexicon is built from the ESCO export, so it stays in step with the graph.
"""
from __future__ import annotations

import csv
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SKILLS_CSV = ROOT / "data" / "processed" / "skills.csv"
CACHE_DIR = ROOT / "models" / ".cache"

PASSAGE_PREFIX = "passage: "
QUERY_PREFIX = "query: "

# Above this cosine a phrase is linked to an ESCO skill without an exact label.
#
# Measured, not guessed: 2,000 ESCO alternative labels were used as queries
# against all 13,939 skills (scripts/bench_skill_linking.py). Top-1 accuracy is
# 77.5%, top-5 is 89.3%, and the threshold buys precision as follows:
#
#     0.70 -> 62% of queries accepted, 91% precision
#     0.75 -> 39% accepted, 95% precision
#     0.80 -> 15% accepted, 97% precision
#
# 0.75 is deliberate. The benchmark only contains phrases that DO have a correct
# ESCO skill; a CV also lists concepts ESCO simply does not have (Docker,
# Kubernetes, Spring Boot, React, Neo4j), and for those every match is wrong at
# any threshold. A strict cut keeps them in `unmatched`, where they belong.
SEMANTIC_THRESHOLD = 0.75
MAX_NGRAM = 6

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))

SKILL_SECTION_RE = re.compile(
    r"\b(comp[ée]tences?|skills?|technolog|outils?|tools|stack|technical|techniques?"
    r"|langages?|languages?|frameworks?|logiciels?|software|expertise|savoir[- ]faire"
    r"|langues)\b", re.IGNORECASE)
OTHER_SECTION_RE = re.compile(
    r"\b(exp[ée]riences?|experience|formations?|education|dipl[ôo]mes?|projets?"
    r"|projects?|certifications?|contact|profil|profile|summary|int[ée]r[êe]ts"
    r"|hobbies|loisirs|r[ée]f[ée]rences|distinctions|awards)\b", re.IGNORECASE)
SPLIT_RE = re.compile(r"[,;|/•·●▪\t]|\s{3,}|\s[-–—]\s")

# A single word is weak evidence. Outside a skills section it is only taken as a
# skill when the CV capitalises it (technology names are capitalised: Angular,
# Jenkins, TypeScript) or when it is long enough to be a term rather than prose.
# Without this, "Création from scratch" matched Scratch (computer programming).
MIN_BARE_WORD = 8
MAX_ITEM_WORDS = 5

# function words that happen to appear among the 86k ESCO alternative labels;
# "avec" was matching mobile device management
FUNCTION_WORDS = {
    "avec", "pour", "dans", "sans", "sous", "plus", "tout", "tous", "toute",
    "leur", "leurs", "elle", "nous", "vous", "etre", "avoir", "faire", "cette",
    "chez", "entre", "apres", "avant", "selon", "ainsi", "donc", "mais", "comme",
    "with", "from", "into", "over", "under", "after", "before", "between", "such",
    "that", "this", "these", "those", "than", "then", "also", "about", "through",
    "during", "while", "where", "which", "while", "been", "were", "have", "has",
}

# single words that are ESCO labels but fire constantly in ordinary prose
STOPWORDS = {
    "date", "plan", "plans", "support", "service", "services", "team", "teams",
    "project", "projects", "process", "product", "products", "report", "reports",
    "design", "management", "quality", "research", "development", "system",
    "systems", "data", "test", "tests", "work", "client", "clients", "business",
    "contact", "mobile", "web", "information", "communication", "formation",
    "gestion", "equipe", "projet", "projets", "service", "donnees", "qualite",
    "recherche", "developpement", "systeme", "travail", "entreprise", "stage",
    "experience", "competences", "outils", "langues", "profil", "etudes",
}


def fold(text: str) -> str:
    stripped = unicodedata.normalize("NFKD", (text or "").lower())
    bare = "".join(c for c in stripped if not unicodedata.combining(c))
    return " ".join(bare.split())


@dataclass
class ExtractedSkill:
    uri: str
    label: str
    label_fr: str
    skill_type: str
    evidence: str       # the words in the CV this came from
    method: str         # "exact" | "semantic"
    score: float        # 1.0 for a label match, cosine for a semantic one

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class SkillExtraction:
    skills: list = field(default_factory=list)
    unmatched: list = field(default_factory=list)

    @property
    def uris(self):
        return [s.uri for s in self.skills]

    @property
    def labels(self):
        return [s.label for s in self.skills]

    def as_dict(self) -> dict:
        return {"skills": [s.as_dict() for s in self.skills],
                "unmatched": list(self.unmatched)}


# --------------------------------------------------------------------- lexicon
def load_skill_rows(path=SKILLS_CSV):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return [row for row in csv.DictReader(stream)
                if (row.get("conceptUri") or "").strip()
                and (row.get("preferredLabel_en") or "").strip()]


def build_lexicon(rows, languages=("en", "fr")):
    """Every ESCO label and alternative label -> the skill it names."""
    lexicon: dict[str, str] = {}
    for row in rows:
        uri = row["conceptUri"].strip()
        for language in languages:
            forms = [row.get(f"preferredLabel_{language}")]
            forms += (row.get(f"altLabels_{language}") or "").split("\n")
            for form in forms:
                key = fold(form)
                if len(key) >= 3:
                    lexicon.setdefault(key, uri)
    return lexicon


# ------------------------------------------------------------------- extractor
class SkillExtractor:
    """Link the skills written in a CV to ESCO skills."""

    def __init__(self, encoder=None, skills_csv=SKILLS_CSV,
                 threshold: float = SEMANTIC_THRESHOLD, cache: bool = True):
        self.rows = load_skill_rows(skills_csv)
        self.info = {
            row["conceptUri"].strip(): {
                "label": (row.get("preferredLabel_en") or "").strip(),
                "label_fr": (row.get("preferredLabel_fr") or "").strip(),
                "type": (row.get("skillType_en") or "").strip(),
            }
            for row in self.rows
        }
        self.lexicon = build_lexicon(self.rows)
        self.uris = sorted(self.info)
        self.threshold = threshold
        self.encoder = encoder
        self._embeddings = None
        self._cache = cache

    # ------------------------------------------------------------- embeddings
    @property
    def embeddings(self):
        """ESCO skill embeddings, computed once and cached on disk (43 MB)."""
        if self._embeddings is None:
            if self.encoder is None:
                return None
            path = CACHE_DIR / f"skills_{len(self.uris)}.npy"
            if self._cache and path.exists():
                loaded = np.load(path)
                if loaded.shape[0] == len(self.uris):
                    self._embeddings = loaded
                    return self._embeddings
            texts = [PASSAGE_PREFIX + self.info[u]["label"] for u in self.uris]
            self._embeddings = self.encoder.encode(
                texts, batch_size=128, normalize_embeddings=True,
                convert_to_numpy=True, show_progress_bar=False).astype(np.float32)
            if self._cache:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                np.save(path, self._embeddings)
        return self._embeddings

    # -------------------------------------------------------------- candidates
    @staticmethod
    def skill_section_lines(text: str):
        """Lines sitting under a skills/tools/languages heading."""
        inside, out = False, []
        for line in text.splitlines():
            bare = line.strip(" :•-*")
            if not bare:
                continue
            if len(bare) <= 55:
                if SKILL_SECTION_RE.search(bare) and not OTHER_SECTION_RE.search(bare):
                    inside = True
                    # "Frontend & Web : Angular, HTML5" carries items on the same line
                    _, sep, tail = bare.partition(":")
                    if sep and tail.strip():
                        out.append(tail.strip())
                    continue
                if OTHER_SECTION_RE.search(bare):
                    inside = False
                    continue
            if inside:
                out.append(line.strip())
        return out

    @classmethod
    def listed_items(cls, text: str):
        """Comma/bullet separated items from the skills sections."""
        items = []
        for line in cls.skill_section_lines(text):
            _, sep, tail = line.partition(":")
            body = tail if sep and len(tail.strip()) > 2 else line
            for piece in SPLIT_RE.split(body):
                piece = piece.strip(" .:;()[]")
                # a skill is a term, not a sentence: "Outil interactif d'audit de
                # conformité NIS2 pour PME" is a project description
                if (2 <= len(piece) <= 60 and not piece.isdigit()
                        and len(piece.split()) <= MAX_ITEM_WORDS):
                    items.append(piece)
        return items

    def _accept_bare_word(self, phrase: str, key: str, in_section: bool) -> bool:
        """Whether a one-word lexicon hit is strong enough to count as a skill."""
        if key in STOPWORDS or key in FUNCTION_WORDS or len(key) < 4:
            return False
        if in_section:
            return True
        # outside a skills section: capitalised (Angular, Jenkins) or a long term
        return phrase[:1].isupper() or phrase.isupper() or len(key) >= MIN_BARE_WORD

    def sweep_lexicon(self, text: str):
        """Longest-match n-gram sweep of the whole CV against the ESCO lexicon."""
        section_lines = {fold(line) for line in self.skill_section_lines(text)}
        found: dict[str, str] = {}
        for raw_line in text.splitlines():
            in_section = fold(raw_line) in section_lines
            words = re.findall(r"[0-9A-Za-zÀ-ÿ#+.&'-]+", raw_line)
            if not words:
                continue
            index = 0
            while index < len(words):
                hit = None
                for size in range(min(MAX_NGRAM, len(words) - index), 0, -1):
                    phrase = " ".join(words[index:index + size])
                    key = fold(phrase)
                    if key not in self.lexicon:
                        continue
                    if size == 1 and not self._accept_bare_word(phrase, key, in_section):
                        continue
                    hit = (self.lexicon[key], phrase, size)
                    break
                if hit:
                    found.setdefault(hit[0], hit[1])
                    index += hit[2]
                else:
                    index += 1
        return found

    # ----------------------------------------------------------------- extract
    def extract(self, text: str, use_semantic: bool = True) -> SkillExtraction:
        """Read a CV and return the ESCO skills it demonstrates."""
        if not (text or "").strip():
            return SkillExtraction()

        matched = self.sweep_lexicon(text)
        skills = [
            ExtractedSkill(uri=uri, **{k: self.info[uri][k2] for k, k2 in
                                       (("label", "label"), ("label_fr", "label_fr"))},
                           skill_type=self.info[uri]["type"], evidence=evidence,
                           method="exact", score=1.0)
            for uri, evidence in matched.items()
        ]

        # items declared in a skills section that no label matched
        leftovers, seen = [], set()
        for item in self.listed_items(text):
            key = fold(item)
            if not key or key in seen or key in self.lexicon or key in STOPWORDS:
                continue
            if any(key in fold(evidence) or fold(evidence) in key
                   for evidence in matched.values()):
                continue
            seen.add(key)
            leftovers.append(item)

        if leftovers and use_semantic and self.embeddings is not None:
            vectors = self.encoder.encode([QUERY_PREFIX + item for item in leftovers],
                                          batch_size=32, normalize_embeddings=True,
                                          convert_to_numpy=True)
            similarity = np.asarray(vectors, dtype=np.float32) @ self.embeddings.T
            still_unmatched = []
            for item, row in zip(leftovers, similarity):
                best = int(np.argmax(row))
                score = float(row[best])
                uri = self.uris[best]
                if score >= self.threshold and uri not in matched:
                    matched[uri] = item
                    skills.append(ExtractedSkill(
                        uri=uri, label=self.info[uri]["label"],
                        label_fr=self.info[uri]["label_fr"],
                        skill_type=self.info[uri]["type"], evidence=item,
                        method="semantic", score=round(score, 4)))
                else:
                    still_unmatched.append(item)
            leftovers = still_unmatched

        skills.sort(key=lambda s: (s.method != "exact", -s.score, s.label))
        return SkillExtraction(skills=skills, unmatched=leftovers)

    # -------------------------------------------------------------- comparison
    def gap_against(self, graph, occupation_uri: str, extraction: SkillExtraction,
                    relation: str = "essential", hops: int = 1) -> dict:
        """Compare the CV's skills with what an occupation requires, through the graph.

        Matching on URIs rather than strings is the point of linking to ESCO:
        "cybersécurité" in the CV and "cyber security" in the requirement are one
        node. But CVs name technologies while occupations require competences, so
        direct URI matching alone scores a developer CV at 0% against `software
        developer`. Walking HAS_BROADER up from the CV's skills bridges the two --
        Java and Python both roll up to `computer programming`, which is required.

        Each covered requirement records how it was met, so a recommendation can
        be explained rather than asserted.
        """
        required = graph.skills(occupation_uri, relation=relation)
        direct = set(extraction.uris)
        broader = graph.expand_skills(extraction.uris, hops=hops) if hops else {}
        label_of = {s.uri: s.label for s in extraction.skills}

        covered, missing = [], []
        for requirement in required:
            uri = requirement["uri"]
            if uri in direct:
                covered.append({**requirement, "via": "direct",
                                "because": [label_of.get(uri, requirement["label"])]})
            elif uri in broader:
                covered.append({**requirement, "via": "broader",
                                "because": [label_of.get(s, s) for s in broader[uri]]})
            else:
                missing.append(requirement)

        return {
            "required": len(required),
            "covered": covered,
            "missing": missing,
            "coverage": round(len(covered) / len(required), 3) if required else 0.0,
            "expansion_available": bool(broader) or graph.backend == "neo4j",
            "extra": [s for s in extraction.skills
                      if s.uri not in {r["uri"] for r in required}],
        }
