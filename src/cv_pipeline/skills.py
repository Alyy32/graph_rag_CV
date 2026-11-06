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
ONET_TECH = ROOT / "data" / "external" / "onet" / "technology_skills.txt"
ONET_CROSSWALK = ROOT / "data" / "external" / "onet" / "category_to_esco.csv"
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

# Threshold for linking a whole sentence of a CV's experience section to an ESCO
# competence. Measured separately because sentences score differently from terms
# (scripts/bench_sentence_to_skill.py, 2,000 ESCO activity descriptions used as
# queries over all 13,939 skills): top-1 62.0%, top-5 82.9%, and
#
#     0.65 -> 68% accepted, 74% precision
#     0.70 -> 42% accepted, 83% precision
#     0.75 -> 17% accepted, 92% precision
#
# Those figures are English text against English labels. French CVs pay for the
# mismatch, so the catalogue is embedded in both languages and a query is scored
# against the better of the two (scripts/bench_crosslingual.py, 1,500 skills):
#
#     EN query -> EN labels            top-1 0.610, top-5 0.825
#     FR query -> EN labels            top-1 0.479, top-5 0.718
#     FR query -> max(EN, FR labels)   top-1 0.562, top-5 0.788
#
# French costs 13 points of top-1; the French labels win 8 of them back. At 0.70
# the bilingual catalogue accepts 30% of sentences at 83% precision, against 12%
# at 86% for English alone -- two and a half times the yield for the same
# precision, which is why the threshold is 0.70 and not 0.75.
#
# The measured precision is a floor: the best-scoring "errors" are ESCO splitting
# hairs (disinfect surfaces vs clean surfaces, oversee maintenance work vs manage
# maintenance operations), which count as right for a skill gap.
SENTENCE_THRESHOLD = 0.70
MIN_SENTENCE_WORDS = 5
MAX_SENTENCES = 60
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
CONTACT_LINE_RE = re.compile(r"@|https?://|www\.|\+\d{2}[\s\d]{6}", re.IGNORECASE)
# lines that look like sentences but describe the CV's structure, not the work
NON_DUTY_RE = re.compile(
    r"\b(certifications?|dipl[ôo]mes?|licence|master|baccalaur[ée]at|bachelor"
    r"|cycle\s+ing[ée]nieur|[ée]change\s+acad[ée]mique|recherche\s+(un\s+)?stage"
    r"|mobilit[ée]|disponible|r[ée]f[ée]rences\s+disponibles)\b", re.IGNORECASE)
DATE_RANGE_RE = re.compile(
    r"(?:jan|f[ée]v|feb|mar|avr|apr|mai|may|juin|jun|juil|jul|ao[ûu]t|aug|sep|oct"
    r"|nov|d[ée]c|dec)\w*\.?\s*(?:(?:19|20)[\dxX]{2})?\s*[-–—/]"
    r"|\b(?:19|20)[\dxX]{2}\s*[-–—/]\s*(?:(?:19|20)[\dxX]{2}|present"
    r"|pr[ée]sent|aujourd[’']hui|current|ongoing)", re.IGNORECASE)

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
class RecognisedTech:
    """A named technology from O*NET: a tool, not an ESCO competence.

    ESCO has no Docker or Kubernetes by design -- it classifies competences, not
    software products. O*NET does, with the UNSPSC category each belongs to, and
    that category is what bridges back to an ESCO skill.
    """
    name: str
    category: str
    unspsc: str
    hot: bool
    onet_occupations: int
    evidence: str
    esco_uri: str = ""      # filled once the category crosswalk is validated
    esco_label: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class SkillExtraction:
    skills: list = field(default_factory=list)
    technologies: list = field(default_factory=list)
    unmatched: list = field(default_factory=list)

    @property
    def uris(self):
        """ESCO skill URIs, including those reached through a technology."""
        out = [s.uri for s in self.skills]
        out += [t.esco_uri for t in self.technologies if t.esco_uri]
        return list(dict.fromkeys(out))

    @property
    def labels(self):
        return [s.label for s in self.skills]

    def as_dict(self) -> dict:
        return {"skills": [s.as_dict() for s in self.skills],
                "technologies": [t.as_dict() for t in self.technologies],
                "unmatched": list(self.unmatched)}


# --------------------------------------------------------------------- lexicon
def load_skill_rows(path=SKILLS_CSV):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return [row for row in csv.DictReader(stream)
                if (row.get("conceptUri") or "").strip()
                and (row.get("preferredLabel_en") or "").strip()]


def load_onet(path=ONET_TECH, crosswalk=ONET_CROSSWALK):
    """O*NET technology name -> {category, unspsc, hot, occupations, esco_uri}.

    The crosswalk file is optional: without it technologies are still recognised
    and reported, they just do not yet reach an ESCO skill.
    """
    path = Path(path)
    if not path.exists():
        return {}

    bridge = {}
    crosswalk = Path(crosswalk)
    if crosswalk.exists():
        with crosswalk.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                chosen = (row.get("chosen_esco_uri") or "").strip()
                category = (row.get("category") or "").strip()
                if category and chosen and chosen.upper() != "SKIP":
                    bridge[category] = chosen

    out: dict[str, dict] = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            name = (row.get("Example") or "").strip()
            category = (row.get("Commodity Title") or "").strip()
            if not name:
                continue
            entry = out.setdefault(name, {
                "category": category, "unspsc": (row.get("Commodity Code") or "").strip(),
                "hot": False, "occupations": 0, "esco_uri": bridge.get(category, ""),
            })
            entry["occupations"] += 1
            if (row.get("Hot Technology") or "") == "Y":
                entry["hot"] = True
    return out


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
                 threshold: float = SEMANTIC_THRESHOLD,
                 sentence_threshold: float = SENTENCE_THRESHOLD,
                 cache: bool = True):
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
        self.onet = load_onet()
        self.tech_lexicon = {fold(name): name for name in self.onet}
        self.threshold = threshold
        self.sentence_threshold = sentence_threshold
        self.encoder = encoder
        self._embeddings = None
        self._embeddings_fr = None
        self._cache = cache

    # ------------------------------------------------------------- embeddings
    def _encode_labels(self, language: str):
        """Embed every ESCO skill label in one language, cached on disk (43 MB)."""
        path = CACHE_DIR / f"skills_{language}_{len(self.uris)}.npy"
        if self._cache and path.exists():
            loaded = np.load(path)
            if loaded.shape[0] == len(self.uris):
                return loaded
        key = "label" if language == "en" else "label_fr"
        texts = [PASSAGE_PREFIX + (self.info[u][key] or self.info[u]["label"])
                 for u in self.uris]
        out = self.encoder.encode(texts, batch_size=128, normalize_embeddings=True,
                                  convert_to_numpy=True,
                                  show_progress_bar=False).astype(np.float32)
        if self._cache:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            np.save(path, out)
        return out

    @property
    def embeddings(self):
        """English skill embeddings."""
        if self._embeddings is None and self.encoder is not None:
            self._embeddings = self._encode_labels("en")
        return self._embeddings

    @property
    def embeddings_fr(self):
        """French skill embeddings, so French CV text is not matched across a
        language gap it does not need to cross."""
        if self._embeddings_fr is None and self.encoder is not None:
            self._embeddings_fr = self._encode_labels("fr")
        return self._embeddings_fr

    def similarity(self, texts, batch_size: int = 32):
        """Cosine of each text against every skill, taking the better language."""
        vectors = self.encoder.encode([QUERY_PREFIX + t for t in texts],
                                      batch_size=batch_size, normalize_embeddings=True,
                                      convert_to_numpy=True)
        vectors = np.asarray(vectors, dtype=np.float32)
        scores = vectors @ self.embeddings.T
        french = self.embeddings_fr
        if french is not None:
            scores = np.maximum(scores, vectors @ french.T)
        return scores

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

    def activity_sentences(self, text: str):
        """Sentences describing what the candidate did, from outside the skills lists.

        ESCO essential skills are competences -- debug software, analyse software
        specifications -- that a CV demonstrates in its experience bullets and
        almost never names in its skills section. Reading only the skills section
        reports every one of them as missing.
        """
        listed = {fold(line) for line in self.skill_section_lines(text)}
        out, seen = [], set()
        for raw in text.splitlines():
            line = raw.strip().lstrip("-*•●▪◦> ").strip()
            if not line or fold(line) in listed:
                continue
            if CONTACT_LINE_RE.search(line) or len(line) > 300:
                continue
            words = line.split()
            if len(words) < MIN_SENTENCE_WORDS:
                continue           # a short line is a heading or a job title
            if SKILL_SECTION_RE.search(line) and len(line) <= 55:
                continue
            # a job header carries a date range and often a pipe; it names the
            # post, it does not describe the work
            if DATE_RANGE_RE.search(line) or NON_DUTY_RE.search(line):
                continue
            # "Langues : Français B2, Anglais C1" is a list, not an activity
            head, sep, _ = line.partition(":")
            if sep and len(head.split()) <= 3:
                continue
            key = fold(line)
            if key in seen:
                continue
            seen.add(key)
            out.append(line)
            if len(out) >= MAX_SENTENCES:
                break
        return out

    def sweep_lexicon(self, text: str):
        """Longest-match n-gram sweep of the CV against ESCO, then against O*NET.

        Returns (esco_uri -> evidence, technology_name -> evidence). ESCO wins
        when both know a phrase, because an ESCO link is worth more than a tool
        name: it connects to the occupation requirements.
        """
        section_lines = {fold(line) for line in self.skill_section_lines(text)}
        found: dict[str, str] = {}
        tech: dict[str, str] = {}
        for raw_line in text.splitlines():
            # the contact line names LinkedIn and GitHub as links, not as skills
            if CONTACT_LINE_RE.search(raw_line):
                continue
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
                    in_esco, in_tech = key in self.lexicon, key in self.tech_lexicon
                    if not (in_esco or in_tech):
                        continue
                    if size == 1 and not self._accept_bare_word(phrase, key, in_section):
                        continue
                    if in_esco:
                        found.setdefault(self.lexicon[key], phrase)
                    else:
                        tech.setdefault(self.tech_lexicon[key], phrase)
                    hit = size
                    break
                index += hit if hit else 1
        return found, tech

    # ----------------------------------------------------------------- extract
    def extract(self, text: str, use_semantic: bool = True) -> SkillExtraction:
        """Read a CV and return the ESCO skills it demonstrates."""
        if not (text or "").strip():
            return SkillExtraction()

        matched, tech_hits = self.sweep_lexicon(text)
        skills = [
            ExtractedSkill(uri=uri, **{k: self.info[uri][k2] for k, k2 in
                                       (("label", "label"), ("label_fr", "label_fr"))},
                           skill_type=self.info[uri]["type"], evidence=evidence,
                           method="exact", score=1.0)
            for uri, evidence in matched.items()
        ]

        technologies = []
        for name, evidence in tech_hits.items():
            entry = self.onet[name]
            uri = entry["esco_uri"]
            technologies.append(RecognisedTech(
                name=name, category=entry["category"], unspsc=entry["unspsc"],
                hot=entry["hot"], onet_occupations=entry["occupations"],
                evidence=evidence, esco_uri=uri,
                esco_label=self.info.get(uri, {}).get("label", "")))
        technologies.sort(key=lambda t: (not t.hot, -t.onet_occupations, t.name))

        # items declared in a skills section that no label matched
        known = {fold(t.evidence) for t in technologies} | {fold(t.name) for t in technologies}
        leftovers, seen = [], set()
        for item in self.listed_items(text):
            key = fold(item)
            if not key or key in seen or key in self.lexicon or key in STOPWORDS:
                continue
            if key in self.tech_lexicon or key in known:
                continue
            if any(key in fold(evidence) or fold(evidence) in key
                   for evidence in matched.values()):
                continue
            seen.add(key)
            leftovers.append(item)

        if leftovers and use_semantic and self.embeddings is not None:
            similarity = self.similarity(leftovers)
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

        # competences demonstrated in the experience text rather than listed
        if use_semantic and self.embeddings is not None:
            sentences = self.activity_sentences(text)
            if sentences:
                similarity = self.similarity(sentences)
                for sentence, row in zip(sentences, similarity):
                    best = int(np.argmax(row))
                    score = float(row[best])
                    uri = self.uris[best]
                    if score >= self.sentence_threshold and uri not in matched:
                        matched[uri] = sentence
                        skills.append(ExtractedSkill(
                            uri=uri, label=self.info[uri]["label"],
                            label_fr=self.info[uri]["label_fr"],
                            skill_type=self.info[uri]["type"],
                            evidence=sentence[:120], method="activity",
                            score=round(score, 4)))

        order = {"exact": 0, "semantic": 1, "activity": 2}
        skills.sort(key=lambda s: (order.get(s.method, 3), -s.score, s.label))
        return SkillExtraction(skills=skills, technologies=technologies,
                               unmatched=leftovers)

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
