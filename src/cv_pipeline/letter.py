"""A spontaneous-application letter written for one company, from facts only.

The generic letter behind the "Candidature spontanée" button says nothing a
recruiter could not read in any other letter. This one is written by the local
model from three sources, and nothing else:

    the company's own site     what it says it does, in its own sentences
    the student's CV           the lines that show what the student has done
    the graph path             why this company: job -> sector -> NAF code,
                               and the CV skills that lead to that job

This is the generation half of GraphRAG: retrieval chose the company and the
evidence, the model only writes. The same rule as everywhere else in the
project applies -- the model may not add a fact -- and it is enforced the same
way, in two gates:

  * Sources are numbered and the model must say which ones it used; the JSON
    schema only admits numbers that exist, so it cannot cite a fact it was not
    given.
  * The prose is checked afterwards. Every name, acronym, number, email and URL
    in the letter must appear in one of the sources; anything else is returned
    in `unsupported` and shown to the student, highlighted, before sending.

What the check cannot see: a claim in ordinary lowercase words ("j'ai encadré
une équipe") that no source supports. That limit is stated, and the student
reads the letter in an editable box before it goes anywhere.
"""
from __future__ import annotations

import html
import json
import re
import time
import unicodedata
import urllib.parse
from dataclasses import asdict, dataclass, field

MAX_SITE_FACTS = 10
MAX_CV_LINES = 28
MAX_WORDS = 130
# Beyond about 2,000 characters some mail apps cut a mailto: link short, so the
# letter is also given as text the student can copy.
MAILTO_SAFE_LENGTH = 1900
ABOUT_PAGES = ["", "/qui-sommes-nous", "/a-propos", "/about", "/notre-entreprise",
               "/l-entreprise", "/entreprise", "/societe", "/presentation"]

SYSTEM = """Tu rédiges, à la première personne, l'e-mail de candidature spontanée
d'un étudiant à une entreprise, pour un stage. C'est l'e-mail lui-même qui fait
la candidature : il n'y a pas de lettre de motivation à côté, le CV est en pièce jointe.

On te donne des FAITS SUR L'ENTREPRISE (tirés de son site) et des LIGNES DU CV,
numérotés.

Règles absolues :
- N'utilise QUE ces faits et ces lignes. N'invente aucun chiffre, aucun nom,
  aucun outil, aucune expérience, aucun diplôme, aucune date.
- Cite dans "faits_entreprise" les numéros des faits utilisés (1 ou 2), et dans
  "lignes_cv" les numéros des lignes du CV utilisées (2 à 4).
- Si aucun fait sur l'entreprise n'est fourni, parle seulement de son secteur.
- Un e-mail, pas une lettre : 80 à 130 mots, trois courts paragraphes. Vouvoiement.
  Commence par « Bonjour, ». 1) pourquoi cette entreprise, 2) ce que le candidat apporte,
  tiré du CV, 3) une phrase qui dit que le CV est en pièce jointe et propose un échange.
  Termine par « Bien cordialement, », sans signature ni crochets à remplir, sans
  « Je vous prie d'agréer » ni aucune formule de lettre.
- Pas d'adresse e-mail, pas de téléphone, pas de lien.
- N'attribue jamais au candidat ce que dit le site de l'entreprise : les faits
  sur l'entreprise décrivent l'entreprise, pas l'expérience du candidat.
Réponds uniquement par l'objet JSON demandé."""

# The second gate, for what the first cannot see: a claim about the student in
# ordinary words. Each sentence the letter says about the student is put to the
# same model as a yes/no question against the CV -- the framing measured as
# reliable for deduction (one pair, no chain of thought, schema-constrained).
JUDGE_SYSTEM = """Tu vérifies un e-mail de candidature.
On te donne les LIGNES DU CV d'un candidat et UNE PHRASE de son e-mail.

1. "nature" : la phrase affirme-t-elle un FAIT sur le parcours du candidat
   (une expérience, une mission, un poste, un stage, un outil, une compétence
   précise, un diplôme, un chiffre) ? Alors "fait". Sinon -- envie de rejoindre
   l'entreprise, éloge de l'entreprise, intérêt, ambition, qualité générale
   (« rigoureuse », « motivé »), formule de politesse -- alors "motivation".
2. "justifiee" : pour un "fait", true si chaque élément du fait figure dans les
   lignes du CV ou en découle directement, false si la phrase ajoute une
   expérience, un outil, une compétence ou un type de poste absent du CV (par
   exemple « stages » quand le CV décrit un emploi). Pour "motivation", true."""
JUDGE_SCHEMA = {"type": "object",
                "properties": {"nature": {"type": "string", "enum": ["fait", "motivation"]},
                               "justifiee": {"type": "boolean"}},
                "required": ["nature", "justifiee"]}
FIRST_PERSON = re.compile(r"(?i)(?<![\w-])(?:(?:je|mon|ma|mes|moi)(?!\w)|[jm]['’])")
POLITENESS = re.compile(r"(?i)agréer|salutations|disposition|entretien|dans l['’]attente|"
                        r"candidature spontanée|cordialement")
FEMININE = re.compile(r"(?i)\b(ingénieure|développeuse|étudiante|diplômée|infirmière|"
                      r"technicienne|assistante|apprentie|consultante|cheffe|"
                      r"commerciale|comptable diplômée|cuisinière|serveuse)\b")


def writes_in_feminine(cv_text: str) -> bool:
    """The CV's own wording, not the name, says how its author writes of herself."""
    return bool(FEMININE.search(cv_text or ""))


def student_sentences(letter: str) -> list[str]:
    """Sentences in which the letter speaks about the student, minus courtesy."""
    body = re.sub(r"(?i)^\s*madame, monsieur,?", "", letter.strip())
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", body):
        sentence = sentence.strip()
        if len(sentence.split()) >= 5 and FIRST_PERSON.search(sentence) \
                and not POLITENESS.search(sentence):
            out.append(sentence)
    return out


def judge_claims(reasoner, sentences: list[str], lines: list[str], skills: list[str]) -> list[str]:
    """The sentences the model, asked one at a time, finds unsupported by the CV."""
    cv = "\n".join(f"- {line}" for line in
                   lines + [f"(compétence reconnue par le graphe) {s}" for s in skills])
    flagged = []
    previous = (reasoner._format, reasoner.think)
    reasoner._format, reasoner.think = JUDGE_SCHEMA, False
    try:
        for sentence in sentences:
            try:
                verdict = json.loads(reasoner.generate(
                    JUDGE_SYSTEM, f"LIGNES DU CV :\n{cv}\n\nPHRASE : {sentence}"))
            except Exception:                            # noqa: BLE001 - unjudged = shown
                flagged.append(sentence)
                continue
            if verdict.get("nature") != "motivation" and verdict.get("justifiee") is not True:
                flagged.append(sentence)
    finally:
        reasoner._format, reasoner.think = previous
    return flagged


# ------------------------------------------------------------------ sources
def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower()).strip()


def visible_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form)\b.*?</\1>", " ", page)
    page = re.sub(r"(?s)<!--.*?-->", " ", page)
    page = re.sub(r"(?i)<(br|/p|/div|/li|/h\d|/section|/article)\b[^>]*>", "\n", page)
    page = re.sub(r"<[^>]+>", " ", page)
    return html.unescape(page)


def meta_description(page: str) -> str:
    for pattern in (r'<meta[^>]+(?:name|property)=["\'](?:og:)?description["\'][^>]*content=["\']([^"\']{30,400})',
                    r'<meta[^>]+content=["\']([^"\']{30,400})["\'][^>]*(?:name|property)=["\'](?:og:)?description'):
        match = re.search(pattern, page, re.I)
        if match:
            return html.unescape(match.group(1)).strip()
    return ""


NOISE = re.compile(r"cookie|javascript|©|copyright|mentions l[ée]gales|tous droits|"
                   r"newsletter|panier|connexion|mot de passe|captcha|rgpd|"
                   r"politique de confidentialit", re.I)


def site_facts(pages: list[str], limit: int = MAX_SITE_FACTS) -> list[str]:
    """Sentences in which the company describes itself, in its own words."""
    out, seen = [], set()

    def keep(sentence: str):
        sentence = re.sub(r"\s+", " ", sentence).strip(" -•|·\t")
        words = sentence.split()
        if not (6 <= len(words) <= 60) or NOISE.search(sentence):
            return
        if "@" in sentence or "http" in sentence or not re.search(r"[a-zà-ÿ]{3}", sentence):
            return
        key = fold(sentence)[:80]
        if key not in seen:
            seen.add(key)
            out.append(sentence)

    for page in pages:
        if page:
            keep(meta_description(page))
    for page in pages:
        if not page:
            continue
        for block in visible_text(page).split("\n"):
            for sentence in re.split(r"(?<=[.!?])\s+", block):
                keep(sentence)
                if len(out) >= limit:
                    return out
    return out


def cv_lines(cv_text: str, limit: int = MAX_CV_LINES) -> list[str]:
    """The CV's lines minus contact details: what the letter may draw on."""
    from src.cv_pipeline.skills import CONTACT_LINE_RE
    out = []
    for raw in (cv_text or "").splitlines():
        line = raw.strip().lstrip("-*•●▪◦> ").strip()
        if len(line) < 4 or len(line) > 220 or CONTACT_LINE_RE.search(line):
            continue
        if line.isupper() and len(line.split()) <= 4:
            continue                       # a heading (COMPÉTENCES) or the name line
        out.append(line)
        if len(out) >= limit:
            break
    return out


def read_company_site(website: str, fetcher) -> list[str]:
    """The homepage and the 'about' pages that exist, as raw HTML."""
    pages = []
    for path in ABOUT_PAGES:
        page = fetcher.get(website.rstrip("/") + path)
        if page:
            pages.append(page)
        if len(pages) >= 3:
            break
    return pages


# ------------------------------------------------------------------- checks
NAMED = re.compile(
    r"[\w.+#-]*\d[\w.+#/-]*"                       # anything with a digit
    r"|\b[A-ZÀ-Ý]{2,}[\w+#.-]*"                    # acronyms: SQL, ESCO, IA
    r"|\b[A-Za-zÀ-ÿ]+[A-Z][\w]*"                   # inner capitals: PyTorch
    r"|\b[A-Za-z]+(?:\+\+|#|\.js|\.NET)"           # C++, C#, Node.js
    r"|(?<=[a-zà-ÿ,;:] )[A-ZÀ-Ý][a-zà-ÿ][\w'-]*"   # a capital inside a sentence
)
EMAIL_OR_URL = re.compile(r"\S+@\S+\.\w+|https?://\S+|www\.\S+", re.I)
ALWAYS_FINE = {"madame", "monsieur", "je", "j", "stage", "cv", "e-mail"}


def unsupported_terms(letter: str, sources: list[str]) -> list[str]:
    """Names, acronyms, numbers, emails and URLs no source contains."""
    corpus = " " + fold(" ".join(sources)) + " "
    corpus_squashed = re.sub(r"[\s.\-]", "", corpus)
    found = []
    for term in EMAIL_OR_URL.findall(letter) + NAMED.findall(letter):
        term = term.strip(".,;:!?()«»\"'’")
        if not term or fold(term) in ALWAYS_FINE:
            continue
        folded = fold(term)
        if re.search(rf"(?<![a-z0-9]){re.escape(folded)}(?![a-z0-9])", corpus):
            continue
        if re.sub(r"[\s.\-]", "", folded) in corpus_squashed and len(folded) >= 4:
            continue                                  # "PowerBI" vs "Power BI"
        if term not in found:
            found.append(term)
    return found


def schema(n_facts: int, n_lines: int) -> dict:
    facts = {"type": "array", "maxItems": 2,
             "items": {"type": "integer", "enum": list(range(1, n_facts + 1))}} if n_facts else \
            {"type": "array", "maxItems": 0, "items": {"type": "integer"}}
    return {"type": "object",
            "properties": {
                "faits_entreprise": facts,
                "lignes_cv": {"type": "array", "minItems": 1, "maxItems": 4,
                              "items": {"type": "integer", "enum": list(range(1, n_lines + 1))}},
                "lettre": {"type": "string"}},
            "required": ["faits_entreprise", "lignes_cv", "lettre"]}


# ------------------------------------------------------------------- letter
@dataclass
class Letter:
    text: str
    company: str
    target_job: str
    site_facts_used: list = field(default_factory=list)
    cv_lines_used: list = field(default_factory=list)
    unsupported: list = field(default_factory=list)
    unsupported_claims: list = field(default_factory=list)   # sentences the judge refused
    claims_checked: int = 0
    site_facts_offered: int = 0
    seconds: float = 0.0
    generic: bool = False          # the model failed; the plain letter is used
    error: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def generic_body(company_name: str, target_job: str) -> str:
    return (f"Bonjour,\n\n"
            f"Intéressé(e) par l'activité de {company_name}, je vous adresse ma candidature "
            f"spontanée pour un stage en tant que {target_job}.\n\n"
            f"Mon CV est en pièce jointe. Je serais heureux(se) d'échanger avec vous sur les "
            f"besoins de votre équipe.\n\n"
            f"Bien cordialement,\n")


def build_prompt(company: dict, path: dict, target_job: str, facts: list, lines: list,
                 skills: list, feminine: bool = False) -> str:
    from src.cv_pipeline.companies import display_name
    parts = [f"Stage visé : {target_job}",
             f"Entreprise : {display_name(company.get('name', ''))}, {company.get('city', '')}",
             f"Son secteur : {path.get('sector_label') or path.get('sector', '')}"]
    if skills:
        parts.append("Compétences du CV qui mènent à ce métier : " + ", ".join(skills[:6]))
    if feminine:
        parts.append("Le CV est écrit au féminin : accorde au féminin "
                     "(convaincue, ravie, honorée).")
    parts.append("\nFAITS SUR L'ENTREPRISE :")
    parts += [f"{i}. {fact}" for i, fact in enumerate(facts, 1)] or ["(aucun)"]
    parts.append("\nLIGNES DU CV :")
    parts += [f"{i}. {line}" for i, line in enumerate(lines, 1)]
    return "\n".join(parts)


def write_letter(reasoner, company: dict, path: dict, target_job: str, cv_text: str,
                 fetcher=None, pages: list | None = None, skills: list | None = None,
                 judge: bool = False) -> Letter:
    """Ask the model for the letter, then check it. Never raises: on failure the
    student gets the generic letter and the reason."""
    from src.cv_pipeline.companies import display_name
    name = display_name(company.get("name", ""))
    started = time.time()
    if pages is None:
        pages = read_company_site(company.get("website", ""), fetcher) if fetcher else []
    facts = site_facts(pages)
    lines = cv_lines(cv_text)
    letter = Letter(text=generic_body(name, target_job), company=name, target_job=target_job,
                    site_facts_offered=len(facts), generic=True)
    if not lines:
        letter.error = "CV vide : l'e-mail standard est utilisé"
        return letter
    skills = skills or []
    prompt = build_prompt(company, path, target_job, facts, lines, skills,
                          writes_in_feminine(cv_text))
    previous = (reasoner._format, reasoner.think)
    reasoner._format, reasoner.think = schema(len(facts), len(lines)), False
    try:
        raw = reasoner.generate(SYSTEM, prompt)
        block = re.search(r"\{.*\}", raw or "", re.S)       # a hosted model may wrap the JSON in text
        reply = json.loads(block.group(0) if block else raw)
    except Exception as problem:                      # noqa: BLE001 - shown, not raised
        letter.error = f"{type(problem).__name__}: {problem}"[:200]
        letter.seconds = time.time() - started
        return letter
    finally:
        reasoner._format, reasoner.think = previous
    text = str(reply.get("lettre", "")).strip()
    if len(text.split()) < 40:
        letter.error = "réponse trop courte : l'e-mail standard est utilisé"
        letter.seconds = time.time() - started
        return letter
    words = text.split()
    if len(words) > MAX_WORDS + 40:
        letter.error = f"e-mail trop long ({len(words)} mots)"
    used_facts = sorted({i for i in reply.get("faits_entreprise", []) if 1 <= i <= len(facts)})
    used_lines = sorted({i for i in reply.get("lignes_cv", []) if 1 <= i <= len(lines)})
    sources = facts + lines + [name, company.get("name", ""), company.get("city", ""), target_job,
                               path.get("sector_label", "") or "", *skills]
    letter.text = text
    letter.generic = False
    letter.site_facts_used = [facts[i - 1] for i in used_facts]
    letter.cv_lines_used = [lines[i - 1] for i in used_lines]
    letter.unsupported = unsupported_terms(text, sources)
    if judge:
        claims = student_sentences(text)
        letter.claims_checked = len(claims)
        letter.unsupported_claims = judge_claims(reasoner, claims, lines, skills)
    letter.seconds = time.time() - started
    return letter


def mailto_with(email: str, target_job: str, body: str) -> str:
    query = urllib.parse.urlencode({"subject": f"Candidature spontanée — {target_job}",
                                    "body": body}, quote_via=urllib.parse.quote)
    return f"mailto:{email}?{query}"
