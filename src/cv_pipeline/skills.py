"""Extract the skills a CV claims, and link them to ESCO.

Objective 2 of the project: read a CV and work out which ESCO skills it
demonstrates, so they can be compared with what a target occupation requires.

Three tiers, reported separately, because they do not deserve equal trust:

  exact      the phrase is an ESCO label or one of its 86k alternative labels.
             "python" -> Python (computer programming), "cybersécurité" -> cyber
             security. High precision, works in English and French.
  semantic   no label matches, so the phrase is embedded and compared with the
             13,939 ESCO skills. Accepted above a similarity threshold.
  activity   the competence is not listed anywhere, it is described: "Conception
             du backend Flask, 30 endpoints" demonstrates `design software
             architecture` without naming it. The retriever proposes 20
             candidates and a fine-tuned cross-encoder picks among them.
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

# The cosine above is the fallback. When models/skill_linker holds a trained
# cross-encoder, the activity tier re-ranks the retriever's 20 candidates with
# it -- but the gate below needs BOTH signals, and the reason is the most useful
# thing this benchmark found.
#
# The retriever is a good search engine and a poor chooser: it puts the right
# competence in its top 20 for 90.9% of activity sentences but ranks it first
# only 59.3% of the time. scripts/bench_skill_linker.py measures the
# cross-encoder on 2,596 sentences describing 1,363 skills it never trained on:
#
#     retriever   top-1 0.593   top-5 0.811
#     linker      top-1 0.672   top-5 0.865      +7.9 points, 8.6 standard errors
#     ceiling     top-1 0.909                    25% of the gap closed
#
# It overrules the retriever on 42% of sentences and is right to do so 66% of
# those times (430 wrong->right against 225 right->wrong). English gains most
# (0.613 -> 0.719) because the candidate labels are English; French still gains
# (0.576 -> 0.630).
#
# All of which is conditional on the right answer being in the pool. On a real
# CV most lines demonstrate no competence at all -- a company name, a date, a
# degree -- and the linker's probability CANNOT detect that, because a softmax
# only says which of the twenty candidates it prefers, never whether any of them
# belongs. Measured by deleting the correct answer from the pool and re-ranking
# the twenty wrong ones that remain:
#
#     probability >= 0.80 still accepts 44% of answer-less pools
#     probability >= 0.95 still accepts 25% of them
#
# Gating on the probability alone therefore reads nonsense off real CVs: it
# linked "Seasoned SRE/DevOps leader currently on a career sabbatical" to Hadoop
# at 0.86. The retriever's cosine is the only absolute signal in the system --
# it says whether anything in ESCO resembles the sentence at all -- so the gate
# keeps it as a floor and uses the probability only to choose within it.
#
#     floor  p     accept  precision  yield  accepts answer-less pools
#     ----   ----  ------  ---------  -----  ------------------------
#     cosine >= 0.70, retriever picks   0.371   0.816  0.302   0.135   <- old
#     0.00   0.80  0.717      0.813    0.583            0.437
#     0.60   0.95  0.546      0.885    0.483            0.192
#     0.65   0.95  0.449      0.897    0.403            0.123
#
# That table gives the SHAPE of the trade -- precision and refusal both improve
# as the probability rises, and the floor buys refusal cheaply -- but it cannot
# set either number, and assuming it could was a mistake worth recording.
#
# Its sentences are ESCO's own descriptions: dense definitional prose. Neither
# score distribution survives the move to a CV bullet. Measured on the 329
# activity sentences the parser pulls from data/cvs/samples
# (scripts/bench_cv_activity_gate.py):
#
#     best cosine     p25 0.529  p50 0.571  p75 0.613  p90 0.647  p95 0.682
#     probability     p25 0.289  p50 0.512  p75 0.783  p90 0.971
#     (the probability row is over the 106 lines that pass a 0.60 floor)
#
# So on real CV text a 0.65 floor is the 90th percentile and a 0.95 probability
# is roughly the 90th too. Setting both from the proxy stacked two 90th
# percentiles and the tier went nearly silent: on a nurse CV it refused all
# seven sentences, including `follow-up after patients' surgery` (p 0.56),
# `administer prescribed medication` (0.60) and `interpret hematological test
# results` (0.83) -- three correct links thrown away.
#
# Both numbers are therefore set on the distribution above. Floor 0.60 is the
# 75th cosine percentile; probability 0.80 is a little above the 75th. Together
# they read 24 competences from the 11 sample CVs, about two per CV, and those
# 24 were read by eye: roughly 14 right, 4 from fr-aup-guide.pdf (a guide to
# writing CVs, not a CV), 1 from a line the PDF reader garbled, and the rest
# near-misses such as SAS read as SAP R3.
#
# That paragraph is inspection, not measurement. There is no labelled set of
# CV-sentence-to-competence pairs -- which is exactly why ESCO's descriptions
# are used as a proxy -- so both thresholds are judgements made on the input
# distribution and 24 read lines. Building that labelled set is what would
# replace them with numbers.
#
# One consolation from the grid: at floor 0.60 its false-accept column (0.192)
# is an upper bound, because a CV line that demonstrates no competence also
# scores a low cosine, so the floor refuses far more on real text than on the
# proxy.
#
# As with the cosine, this precision is a floor. The confident "errors" are ESCO
# splitting hairs -- liaise with politicians vs liaise with government officials,
# problem gambling vs problem betting -- which are the same requirement.
LINKER_THRESHOLD = 0.80
LINKER_COSINE_FLOOR = 0.60   # the retriever's veto: is this sentence ESCO-like?
LINKER_TOP_K = 20            # candidates re-ranked; training used 20

# Thresholds for the verification tier of the gap (see gap_against). They are
# SEPARATE constants from the three above, even where a value coincides, because
# a threshold is a property of its candidate pool. The activity tier ranks 20
# candidates drawn from all 13,939 skills; verification ranks only what one
# occupation requires. Drawing 20 out of 63 gives weaker candidates on average
# than drawing 20 out of 13,939, so cosines sit lower and the softmax is flatter.
# Carrying a threshold across that change is the mistake that silenced the
# activity tier once already -- see the long note above.
#
# And the division of labour between the two signals flips here, which is worth
# stating because it is the opposite of the activity tier. Measured on a student
# CV against `data scientist`'s 63 requirements:
#
#     cos 0.602  p 0.19   perform data cleansing   <- "pipeline de nettoyage"  RIGHT
#     cos 0.457  p 0.99   draft scientific papers  <- "documentation technique" weak
#
# With 20 candidates drawn from 13,939, the retriever's top pick is usually
# right and the probability is what says whether to trust it. With 20 drawn from
# 63 requirements that are all plausible for the job, the softmax goes flat and
# carries almost no information, while the cosine still separates. So here the
# cosine gates and the cross-encoder only chooses which requirement -- retriever
# decides WHETHER, cross-encoder decides WHICH.
#
# The floor is the one number already calibrated against real CV sentences (the
# 75th percentile of their best cosine). Against a 63-skill subset the best
# cosine can only be lower than against all 13,939, so reusing it here is
# conservative rather than optimistic.
VERIFY_COSINE_FLOOR = 0.60
VERIFY_TOP_K = 20

# Above this many occupations, a required skill is a general workplace
# competence rather than something that defines the job, and it is reported
# apart from the headline coverage.
#
# Not a guess: over the 11,378 ESCO skills that some occupation requires, the
# number of occupations requiring each runs median 2, p75 5, p90 11, p95 22,
# p99 72, max 261. 22 is the 95th percentile -- required by more than one
# occupation in twenty, across the whole labour market.
#
# What it catches is not seniority but boilerplate, and ESCO attaches a lot of
# it. `software developer` essentially requires `perform scientific research`
# (153 occupations), `technical drawings` (106) and `use technical drawing
# software` (104); `data scientist` requires `manage personal professional
# development` (154) and `speak different languages` (153); `nurse responsible
# for general care` requires `have computer literacy` (238). None of those
# distinguishes the job, none will ever be found in a CV by any matcher, and
# counting all of them against a student only inflates the denominator.
#
# The cut is domain-neutral by construction -- it is computed from the graph,
# not from a list of words someone wrote -- which is what makes it safe to apply
# to nurses and developers alike. An earlier hand-built crosswalk in this
# project turned out to be biased towards IT for exactly the opposite reason.
TRANSVERSAL_DEMAND = 22

# Requirements proposed to the deduction model per CV sentence. Three keeps a
# CV of ~10 sentences to ~30 yes/no questions (5-25 s on an 8 GB laptop GPU),
# and is enough to reach the right requirement whenever the retriever ranks it
# near the top -- which is the limit of this stage: a requirement the retriever
# never proposes cannot be deduced, e.g. `debug software` for "je corrige les
# anomalies", where the retriever proposed `ICT debugging tools` instead.
DEDUCE_TOP_K = 3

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
    method: str         # "exact" | "semantic" | "activity"
    score: float        # 1.0 for a label match, cosine for a semantic one
    # How `score` was produced, because the numbers are not comparable: a
    # cosine of 0.72 and a linker probability of 0.72 mean different things, and
    # a report that averaged them would be meaningless.
    scorer: str = "cosine"      # "exact" | "cosine" | "linker"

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
    # The experience sentences, kept so the gap can go back to the CV's own
    # words. A requirement is covered because of something the candidate wrote,
    # and that sentence is the explanation the subject asks for.
    sentences: list = field(default_factory=list)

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
                 linker="auto", linker_threshold: float = LINKER_THRESHOLD,
                 linker_cosine_floor: float = LINKER_COSINE_FLOOR,
                 reasoner=None, cache: bool = True):
        """`linker` is "auto" to use models/skill_linker when it exists, None to
        stay on the cosine, or a SkillLinker instance."""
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
        self.labels_en = [self.info[u]["label"] for u in self.uris]
        self.index = {uri: position for position, uri in enumerate(self.uris)}
        self.threshold = threshold
        self.sentence_threshold = sentence_threshold
        self.linker_threshold = linker_threshold
        self.linker_cosine_floor = linker_cosine_floor
        self.verify_cosine_floor = VERIFY_COSINE_FLOOR
        # off unless a caller supplies one: deduction costs seconds, not
        # milliseconds, so benchmarks and tests must not pay for it by accident
        self.reasoner = reasoner
        self.encoder = encoder
        self._embeddings = None
        self._embeddings_fr = None
        self._cache = cache
        self.linker = self._resolve_linker(linker)

    @staticmethod
    def _resolve_linker(linker):
        """Attach the cross-encoder if there is one, and never fail over it.

        A missing or broken checkpoint drops the activity tier back to the
        cosine, which is worse but correct, rather than taking the whole
        extractor down with it.
        """
        if linker != "auto":
            return linker
        try:
            from .skill_linker import SkillLinker
        except ImportError:          # transformers absent, e.g. a bare test run
            return None
        candidate = SkillLinker()
        return candidate if candidate.present else None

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

    def _accept_bare_word(self, phrase: str, key: str, in_section: bool,
                          whole_item: bool = False) -> bool:
        """Whether a one-word lexicon hit is strong enough to count as a skill.

        Three letters are too few to trust in running text, but CSS, SQL, Git and
        PHP are skills when a skills section lists them: as an item of their own,
        or written in capitals.
        """
        if key in STOPWORDS or key in FUNCTION_WORDS:
            return False
        if len(key) < 4:
            return len(key) == 3 and in_section and (whole_item or phrase.isupper())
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
        items = {fold(item) for item in self.listed_items(text)}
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
                    if size == 1 and not self._accept_bare_word(phrase, key, in_section, key in items):
                        continue
                    if in_esco:
                        found.setdefault(self.lexicon[key], phrase)
                        # ESCO names HTML twice: "HTML" is web programming, "use HTML"
                        # is use markup languages. A listed skill holds both.
                        usage = self.lexicon.get("use " + key) if in_section else None
                        if usage:
                            found.setdefault(usage, phrase)
                    else:
                        tech.setdefault(self.tech_lexicon[key], phrase)
                    hit = size
                    break
                index += hit if hit else 1
        return found, tech

    # ----------------------------------------------------------- activity tier
    def link_sentences(self, sentences):
        """Link sentences describing work to the competences they demonstrate.

        Returns (sentence, uri, score, scorer) for the sentences that pass the
        gate, in the order given. Sentences that pass nothing are dropped: a
        guess below the threshold is worse than silence, because a wrong
        competence is then reported as held and a real gap goes unseen.

        The linker only re-orders what the retriever proposed, so it can return
        a competence ESCO does not define no more than the retriever can.
        """
        if not sentences or self.embeddings is None:
            return []
        similarity = self.similarity(sentences)

        if self.linker is None:
            out = []
            for sentence, row in zip(sentences, similarity):
                best = int(np.argmax(row))
                score = float(row[best])
                if score >= self.sentence_threshold:
                    out.append((sentence, self.uris[best], round(score, 4), "cosine"))
            return out

        width = min(LINKER_TOP_K, similarity.shape[1])
        candidates = np.argsort(-similarity, axis=1)[:, :width]
        # the retriever's own best cosine: its vote on whether this sentence
        # resembles anything in ESCO. Checked before the linker runs, so lines
        # that are plainly not competences cost nothing.
        best_cosine = np.take_along_axis(similarity, candidates[:, :1], axis=1)[:, 0]
        worth_ranking = [i for i, value in enumerate(best_cosine)
                         if value >= self.linker_cosine_floor]
        if not worth_ranking:
            return []

        shortlist = [sentences[i] for i in worth_ranking]
        try:
            logits = self.linker.rank(shortlist, candidates[worth_ranking],
                                      self.labels_en)
        except Exception as problem:            # noqa: BLE001 - degrade, don't die
            print(f"skill linker unavailable ({problem}); falling back to cosine",
                  file=sys.stderr)
            self.linker = None
            return self.link_sentences(sentences)

        from .skill_linker import softmax
        probabilities = softmax(logits, axis=1)
        out = []
        for position, index in enumerate(worth_ranking):
            pick = int(np.argmax(logits[position]))
            confidence = float(probabilities[position][pick])
            if confidence >= self.linker_threshold:
                uri = self.uris[int(candidates[index][pick])]
                out.append((sentences[index], uri, round(confidence, 4), "linker"))
        return out

    # --------------------------------------------------------- deduction pairs
    def deduction_pairs(self, requirements, sentences, per_sentence: int = DEDUCE_TOP_K):
        """The (requirement, sentence) pairs worth asking a model about.

        For each sentence, the `per_sentence` requirements the retriever ranks
        closest. The model never sees a pair the retriever did not propose, so
        what the deduction stage can claim is bounded by the graph twice over:
        the requirements come from the occupation's edges, the pairing from the
        embedding space. Without an encoder there are no pairs, and no claims.
        """
        if not requirements or not sentences or self.embeddings is None:
            return []
        columns = [self.index[r["uri"]] for r in requirements if r["uri"] in self.index]
        known = [r for r in requirements if r["uri"] in self.index]
        if not columns:
            return []
        similarity = self.similarity(sentences)[:, columns]
        pairs = []
        for row, sentence in enumerate(sentences):
            for column in np.argsort(-similarity[row])[:per_sentence]:
                pairs.append((known[int(column)], sentence))
        return pairs

    # ------------------------------------------------------- verification tier
    def verify_requirements(self, requirement_uris, sentences):
        """Which of these requirements does the CV's own text evidence?

        The restriction is the whole point. `link_sentences` asks the open
        question -- which of 13,939 competences does this sentence show? -- and
        has to be timid, because 13,938 answers are wrong. Here the target
        occupation is known, so the question narrows to "does this sentence show
        one of the handful this job needs", which is a far easier question and
        the reason knowing the target job is worth anything at all.

        Returns {requirement_uri: {"sentence", "confidence", "cosine"}} for the
        requirements some sentence evidences, best sentence per requirement.
        """
        if not requirement_uris or not sentences or self.embeddings is None:
            return {}
        columns = [self.index[uri] for uri in requirement_uris if uri in self.index]
        if not columns:
            return {}
        pool = [self.uris[c] for c in columns]

        # one encode of the sentences against the cached catalogue, then keep
        # only the columns this occupation requires
        similarity = self.similarity(sentences)[:, columns]
        width = min(VERIFY_TOP_K, similarity.shape[1])
        order = np.argsort(-similarity, axis=1)[:, :width]
        best_cosine = np.take_along_axis(similarity, order[:, :1], axis=1)[:, 0]

        found: dict[str, dict] = {}

        def remember(position, slot, score):
            uri = pool[int(order[position][slot])]
            cosine = float(similarity[position][int(order[position][slot])])
            previous = found.get(uri)
            if previous is None or score > previous["confidence"]:
                found[uri] = {"sentence": sentences[position],
                              "confidence": round(float(score), 4),
                              "cosine": round(cosine, 4)}

        if self.linker is None:
            for position in range(len(sentences)):
                if best_cosine[position] >= self.verify_cosine_floor:
                    remember(position, 0, best_cosine[position])
            return found

        worth_ranking = [i for i, value in enumerate(best_cosine)
                         if value >= self.verify_cosine_floor]
        if not worth_ranking:
            return {}
        labels = [self.info[uri]["label"] for uri in pool]
        try:
            logits = self.linker.rank([sentences[i] for i in worth_ranking],
                                      order[worth_ranking], labels)
        except Exception as problem:            # noqa: BLE001 - degrade, don't die
            print(f"skill linker unavailable ({problem}); verification skipped",
                  file=sys.stderr)
            self.linker = None
            return self.verify_requirements(requirement_uris, sentences)

        # The floor must hold for the requirement actually chosen, not merely
        # for the best one in the pool. Letting the pool's maximum open the gate
        # and then recording whatever the cross-encoder preferred attributed a
        # sentence to a requirement it scored 0.40 against.
        for position, index in enumerate(worth_ranking):
            slot = int(np.argmax(logits[position]))
            chosen = float(similarity[index][int(order[index][slot])])
            if chosen >= self.verify_cosine_floor:
                remember(index, slot, chosen)
        return found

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
                           method="exact", score=1.0, scorer="exact")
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
        sentences = self.activity_sentences(text)
        if use_semantic and self.embeddings is not None:
            for sentence, uri, score, scorer in self.link_sentences(sentences):
                if uri in matched:
                    continue
                matched[uri] = sentence
                skills.append(ExtractedSkill(
                    uri=uri, label=self.info[uri]["label"],
                    label_fr=self.info[uri]["label_fr"],
                    skill_type=self.info[uri]["type"],
                    evidence=sentence[:120], method="activity",
                    score=score, scorer=scorer))

        order = {"exact": 0, "semantic": 1, "activity": 2}
        skills.sort(key=lambda s: (order.get(s.method, 3), -s.score, s.label))
        return SkillExtraction(skills=skills, technologies=technologies,
                               unmatched=leftovers, sentences=sentences)

    # -------------------------------------------------------------- comparison
    def gap_against(self, graph, occupation_uri: str, extraction: SkillExtraction,
                    relation: str = "essential", hops: int = 1,
                    verify: bool = True, scope: str = "core",
                    reason: bool = True) -> dict:
        """Compare the CV's skills with what an occupation requires, through the graph.

        Three tiers, cheapest first, each recording how the requirement was met
        so a recommendation can be explained rather than asserted.

          direct    the CV holds this exact ESCO node. "cybersécurité" in the CV
                    and "cyber security" in the requirement are one URI, which
                    is the whole point of linking to ESCO rather than matching
                    strings.
          broader   the CV's skills roll up to it through HAS_BROADER. Java and
                    Python both roll up to `computer programming`.
          evidence  neither, but a sentence of the CV demonstrates it, and the
                    cross-encoder says so with the sentence as proof.

        The third tier exists because the first two are structurally unable to
        cover a student. Measured on a 5th-year engineering CV against ESCO's
        `data scientist`: her skills roll up to `computer programming` and
        `database management systems`, while the occupation requires `data
        science`, `query languages` and `mathematical modelling` -- disjoint
        branches of the taxonomy, intersection zero, coverage 0% with the graph
        live. Walking further up does not help; it reaches 399 skills to cover 8
        of 63, so it trades a false negative for a false positive, and a skill
        wrongly marked as held hides a real gap.

        Knowing the target occupation is what rescues it. The graph says which
        competences the job needs; the model then answers, per requirement,
        whether the CV's own words evidence it. That is a far narrower question
        than the activity tier's, which is why it can afford to be less timid.
        """
        everything = graph.skills(occupation_uri, relation=relation)
        demand = {}
        try:
            demand = graph.skill_demand(relation=relation)
        except Exception:                        # older graph, or CSV without it
            demand = {}
        if scope == "core" and demand:
            required = [r for r in everything
                        if demand.get(r["uri"], 0) <= TRANSVERSAL_DEMAND]
            transversal = [r for r in everything
                           if demand.get(r["uri"], 0) > TRANSVERSAL_DEMAND]
        else:
            required, transversal = everything, []

        direct = set(extraction.uris)
        broader = graph.expand_skills(extraction.uris, hops=hops) if hops else {}
        label_of = {s.uri: s.label for s in extraction.skills}

        covered, undecided = [], []
        for requirement in required:
            uri = requirement["uri"]
            if uri in direct:
                covered.append({**requirement, "via": "direct",
                                "because": [label_of.get(uri, requirement["label"])]})
            elif uri in broader:
                covered.append({**requirement, "via": "broader",
                                "because": [label_of.get(s, s) for s in broader[uri]]})
            else:
                undecided.append(requirement)

        evidenced = {}
        if verify and undecided and extraction.sentences:
            evidenced = self.verify_requirements(
                [r["uri"] for r in undecided], extraction.sentences)

        # Kept apart from `covered` on purpose. direct and broader are facts
        # about the graph -- the URI is there or it is not. This tier is a
        # model's reading of a sentence, and its precision is not yet measured
        # for want of labelled CV data, so it is offered to the student to
        # confirm rather than asserted. Reporting it as covered would inflate
        # the headline number with the one error that hides a real gap.
        plausible, missing = [], []
        for requirement in undecided:
            proof = evidenced.get(requirement["uri"])
            if proof:
                plausible.append({**requirement, "via": "evidence",
                                  "because": [proof["sentence"][:160]],
                                  "score": proof["cosine"]})
            else:
                missing.append(requirement)

        # Last and only generative step, over what the first three tiers could
        # not settle. The retriever proposes, for each CV sentence, the few
        # missing requirements closest to it; the model answers yes or no per
        # pair and can return nothing else. A deduction is therefore wrong or
        # absent -- never invented. Kept in its own bucket, like `plausible`.
        deduced = []
        if reason and self.reasoner is not None and missing and extraction.sentences:
            pairs = self.deduction_pairs(missing, extraction.sentences)
            accepted = self.reasoner.deduce_pairs(pairs)
            by_uri = {d.uri: d for d in accepted}
            deduced = [{**r, "via": "deduced",
                        "because": [by_uri[r["uri"]].sentence[:160]]}
                       for r in missing if r["uri"] in by_uri]
            missing = [r for r in missing if r["uri"] not in by_uri]

        total = len(required) or 1
        return {
            "required": len(required),
            "transversal": transversal,
            "required_all": len(everything),
            "covered": covered,
            "plausible": plausible,
            "deduced": deduced,
            "missing": missing,
            "coverage": round(len(covered) / total, 3) if required else 0.0,
            "coverage_with_plausible":
                round((len(covered) + len(plausible)) / total, 3) if required else 0.0,
            "coverage_with_deduced":
                round((len(covered) + len(plausible) + len(deduced)) / total, 3)
                if required else 0.0,
            "expansion_available": bool(broader) or graph.backend == "neo4j",
            "extra": [s for s in extraction.skills
                      if s.uri not in {r["uri"] for r in required}],
        }
