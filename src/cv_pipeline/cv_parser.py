"""Read a CV PDF and pull out the job titles the candidate held.

This is a rule-based parser, not a trained one. It is deliberately conservative:
it would rather return four clean titles the user can check than twenty noisy
lines. The interface always shows the result as editable text.

Two things make real CVs hard, and both are handled here:

  * **Extraction quality.** Some PDFs, especially LaTeX ones with tight kerning,
    come out with the spaces missing ("AmazonWebServices"). Three extractors are
    tried and the least glued output wins.
  * **Two-column layouts.** Reading such a page line by line interleaves the two
    columns, so a "CERTIFICATIONS" heading from the right column lands in the
    middle of the left column's job list. Columns are detected from the word
    coordinates and read one after the other.

Then each line is scored on how much it looks like a job title: which section it
sits in, whether it carries a date range, and whether it contains a role noun.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

# --------------------------------------------------------------------- lexicon
ROLE_WORDS = {
    # french
    "developpeur", "developpeuse", "ingenieur", "ingenieure", "technicien",
    "technicienne", "consultant", "consultante", "analyste", "chef", "cheffe",
    "responsable", "directeur", "directrice", "assistant", "assistante", "charge",
    "chargee", "stagiaire", "stage", "alternant", "alternante", "apprenti", "apprentie",
    "architecte", "administrateur", "concepteur", "gestionnaire", "vendeur", "vendeuse",
    "serveur", "serveuse", "cuisinier", "commercial", "formateur", "enseignant",
    "professeur", "comptable", "juriste", "infirmier", "infirmiere", "chauffeur",
    "caissier", "caissiere", "agent", "operateur", "secretaire", "redacteur",
    "graphiste", "integrateur", "scientifique", "eleve", "coordinateur", "coordinatrice",
    "auditeur", "auditrice", "animateur", "animatrice", "conseiller", "conseillere",
    "adjoint", "adjointe", "superviseur", "controleur", "acheteur", "logisticien",
    "electricien", "mecanicien", "magasinier", "preparateur", "manutentionnaire",
    "employe", "employee", "ouvrier", "surveillant", "educateur", "moniteur",
    "entraineur", "pilote", "infographiste", "webmaster", "chercheur", "chercheuse",
    "doctorant", "tuteur", "bibliothecaire", "archiviste", "traducteur", "interprete",
    "journaliste", "photographe", "musicien", "artiste", "psychologue", "medecin",
    "pharmacien", "veterinaire", "ambulancier", "pompier", "policier", "avocat",
    "notaire", "banquier", "courtier", "tresorier", "fiscaliste", "recruteur",
    "benevole", "testeur",
    # english
    "developer", "engineer", "intern", "internship", "analyst", "manager", "lead",
    "head", "architect", "administrator", "designer", "scientist", "specialist",
    "officer", "director", "coordinator", "supervisor", "associate", "trainee",
    "apprentice", "programmer", "researcher", "teacher", "instructor", "operator",
    "clerk", "cashier", "cook", "nurse", "driver", "accountant", "auditor", "recruiter",
    "buyer", "planner", "writer", "editor", "technician", "consultant", "assistant",
    "student", "freelance", "tester", "volunteer", "fellow", "advisor", "agent",
}

# CV bullets open with an action verb; job titles never do.
BULLET_VERBS = {
    "assumed", "developed", "created", "managed", "led", "designed", "implemented",
    "worked", "planned", "oversaw", "oversee", "performed", "perform", "optimized",
    "optimize", "conducted", "conduct", "built", "build", "maintained", "maintain",
    "collaborated", "assisted", "assist", "supported", "support", "coordinated",
    "analyzed", "analysed", "provided", "provide", "delivered", "deliver",
    "established", "achieved", "increased", "reduced", "participated", "currently",
    "responsible", "selected", "awarded", "trained", "taught", "wrote", "presented",
    "researched", "organized", "organised", "improved", "ensured", "ensure",
    "concu", "developpe", "cree", "gere", "realise", "mis", "participe", "assure",
    "encadre", "redige", "integre", "connexion", "refonte", "creation", "conception",
    "mise", "elaboration", "utilisation", "travail",
}

# ---------------------------------------------------------------------- regexes
_MONTHS = (r"(?:jan|f[ée]v|feb|mar|avr|apr|mai|may|juin|jun|juil|jul|ao[ûu]t|aug|"
           r"sep|oct|nov|d[ée]c|dec)")
# sample and anonymised CVs write the year as 20xx / 20XX, so x counts as a digit
_YEAR = r"(?:19|20)[\dxX]{2}"
_UNTIL = r"(?:present|pr[ée]sent|aujourd[’']hui|current|now|ongoing|today|date)"

DATE_RANGE_RE = re.compile(
    rf"(?:{_MONTHS})\w*\.?\s*(?:{_YEAR})?\s*[-–—/]\s*(?:{_MONTHS})?\w*\.?\s*"
    rf"(?:{_YEAR}|{_UNTIL})?"
    rf"|{_YEAR}\s*[-–—/]\s*(?:{_YEAR}|{_UNTIL})",
    re.IGNORECASE)
DATE_ANY_RE = re.compile(
    rf"(?:{_MONTHS})\w*\.?\s*{_YEAR}|\b{_YEAR}\b|\b{_UNTIL}\b", re.IGNORECASE)
CONTACT_RE = re.compile(
    r"@|https?://|www\.|linkedin|github|\+\d{2}[\s\d]{6}|\b\d{5}\b", re.IGNORECASE)

# Headers are matched anywhere in a short line: real CVs write "Research
# Experience", "ELEMENTARY TEACHING EXPERIENCE", "Work history".
EXPERIENCE_HEADER_RE = re.compile(
    r"\b(exp[ée]riences?|experience|parcours|employment|emplois?|carri[èe]re"
    r"|work\s+history|internships?|stages?)\b", re.IGNORECASE)
EDUCATION_HEADER_RE = re.compile(
    r"\b(formations?|education|dipl[ôo]mes?|[ée]tudes|scolarit[ée]|academics?"
    r"|coursework)\b", re.IGNORECASE)
OTHER_HEADER_RE = re.compile(
    r"\b(comp[ée]tences|skills|langues|languages|projets?|projects?|certifications?"
    r"|centres?\s+d|int[ée]r[êe]ts|hobbies|loisirs|profil|profile|summary|objective"
    r"|contact|r[ée]f[ée]rences|references|about|publications|awards|honors"
    r"|distinctions|b[ée]n[ée]volat|associatif|engagements?|activities|leadership"
    r"|strengths|philosophy)\b", re.IGNORECASE)
MAX_HEADER_LEN = 55

SEEKING_RE = re.compile(
    r"\b(recherche|cherche|[àa]\s+la\s+recherche|looking\s+for|seeking|disponible"
    r"|available|mobilit[ée]|stage\s+(?:pfe\s+)?de\s+\d+|d[èe]s\s+(?:janvier|f[ée]vrier"
    r"|mars|avril|mai|juin|juillet|ao[ûu]t|septembre|octobre|novembre|d[ée]cembre))\b",
    re.IGNORECASE)
DEGREE_RE = re.compile(
    r"\b(cycle\s+ing[ée]nieur|[ée]change\s+acad[ée]mique|licence|master|baccalaur[ée]at"
    r"|bachelor|dipl[ôo]me|pr[ée]pa|classe\s+pr[ée]paratoire|bts|dut|phd|doctorat)\b",
    re.IGNORECASE)
PDF_ARTEFACT_RE = re.compile(r"^\(?cid:\d+\)?", re.IGNORECASE)
BULLET_RE = re.compile(r"^[•●▪◦‣⁃·*–—-]\s")


# ------------------------------------------------------------------ extraction
def fold(text: str) -> str:
    """Lowercase and strip accents, so 'Développeur' matches 'developpeur'."""
    stripped = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in stripped if not unicodedata.combining(c))


def role_hits(line: str) -> int:
    return sum(1 for word in re.findall(r"[a-z]+", fold(line)) if word in ROLE_WORDS)


def space_ratio(text: str) -> float:
    """Running prose sits around 0.15. Far lower means the extractor lost the
    inter-word spacing, which happens on tightly kerned LaTeX PDFs."""
    return text.count(" ") / max(1, len(text))


GUTTER_BINS = 120
GUTTER_QUIET = 0.35   # a gutter carries under this share of the typical column density


def find_gutter(page):
    """x of the vertical band splitting a two-column page, or None.

    Measured on characters rather than words: on tightly kerned PDFs a "word" can
    be a whole glued line that straddles both columns and hides the gap. The band
    is not required to be perfectly empty, only far quieter than the page's
    typical density, and it must sit in the middle of the page.
    """
    chars = page.chars
    width = page.width
    if len(chars) < 200 or not width:
        return None

    occupancy = [0] * GUTTER_BINS
    for char in chars:
        index = min(GUTTER_BINS - 1, max(0, int(char["x0"] / width * GUTTER_BINS)))
        occupancy[index] += 1

    filled = sorted(value for value in occupancy if value)
    if len(filled) < GUTTER_BINS // 4:
        return None
    median = filled[len(filled) // 2]

    low, high = int(0.35 * GUTTER_BINS), int(0.70 * GUTTER_BINS)
    quietest = min(range(low, high), key=lambda i: occupancy[i])
    if occupancy[quietest] > GUTTER_QUIET * median:
        return None
    return (quietest + 0.5) * width / GUTTER_BINS


def _best_text(region) -> str:
    """Text of a page or crop, trying both spacing tolerances and keeping the best."""
    best = ""
    for kwargs in ({}, {"x_tolerance": 1.0}):
        try:
            text = region.extract_text(**kwargs) or ""
        except Exception:
            continue
        if space_ratio(text) > space_ratio(best):
            best = text
    return best


def extract_by_column(path):
    """Read a two-column CV one column at a time instead of across both.

    Returns (text, found_columns). The page is cropped at the gutter and each half
    goes through the ordinary extractor, so the reading order is fixed without
    giving up extraction quality.
    """
    import pdfplumber

    out, found = [], False
    with pdfplumber.open(str(path)) as document:
        for page in document.pages:
            gutter = find_gutter(page)
            if gutter is None:
                out.append(_best_text(page))
                continue
            found = True
            height = page.height
            for box in ((0, 0, gutter, height), (gutter, 0, page.width, height)):
                try:
                    column = _best_text(page.crop(box))
                except Exception:
                    column = ""
                if column.strip():
                    out.append(column)
    return "\n".join(out).strip(), found


def repair_hyphens(text: str) -> str:
    """Turn the hyphens a PDF font hid into ordinary ones.

    Some CV templates encode a plain hyphen as U+00AD SOFT HYPHEN, which is
    invisible to every regex and splits words silently: one sample CV carried 46
    of them, giving "start<ad>up", "hands<ad>on", "open<ad>source", and a job
    header reading "DevOps Engineer Sep. 2023 <ad> Mar. 2024" -- so the date
    range did not match, the header was mistaken for a duty, and the activity
    tier linked a job title to a code editor.

    Replacing with "-" rather than deleting is deliberate: at a line break the
    character is a hyphenation hint and should vanish, but these sit mid-line
    where the author wrote a real hyphen, and "hands-on" beats "handson".
    U+2011 is the non-breaking hyphen, which has the same problem.
    """
    return text.replace("­", "-").replace("‑", "-")


def pdf_text(path) -> str:
    """Extract text, trying several readers, and keep the most usable output.

    When columns are found, that reading wins outright: its ordering is
    structurally right, and reading a two-column page across both columns
    scrambles the sections no matter how clean the spacing looks.
    """
    path = Path(path)
    column_text, found_columns = "", False
    try:
        column_text, found_columns = extract_by_column(path)
    except Exception:
        pass
    if found_columns and column_text:
        return repair_hyphens(column_text)

    plain = []
    try:
        import pdfplumber
        with pdfplumber.open(str(path)) as document:
            for tolerance in (None, 1.0):
                kwargs = {} if tolerance is None else {"x_tolerance": tolerance}
                pages = [page.extract_text(**kwargs) or "" for page in document.pages]
                plain.append("\n".join(pages).strip())
    except Exception:
        pass

    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        plain.append(
            "\n".join((page.extract_text() or "") for page in reader.pages).strip())
    except Exception:
        pass

    plain = [c for c in plain if c]
    best_plain = max(plain, key=space_ratio) if plain else ""
    if column_text and space_ratio(column_text) >= 0.8 * space_ratio(best_plain):
        return repair_hyphens(column_text)
    return repair_hyphens(best_plain)


# ------------------------------------------------------------------ title rules
def clean_title(line: str, strip_leading_name: bool = False) -> str:
    """Strip dates, bullets and the project/company half; keep the role itself."""
    line = DATE_RANGE_RE.sub(" ", line)
    line = DATE_ANY_RE.sub(" ", line)
    line = line.strip().lstrip("-*•●▪> ").strip()

    if strip_leading_name:
        # "Najjar Élève-ingénieur Data" -> "Élève-ingénieur Data": drop the words
        # before the first role noun, which in the banner line is the person's name
        words = line.split()
        for position, word in enumerate(words):
            if role_hits(word):
                line = " ".join(words[position:])
                break

    # Strong separators always split the role from the project or company. A dash
    # is weak: "Stagiaire Cybersécurité - Audit Conformité ICT" is a single title,
    # so only split on one when the line is long enough to hold two real parts.
    pattern = r"[|•·]|\s{3,}"
    if len(line) > 55:
        pattern += r"|[–—]|\s-\s"
    segments = [s.strip(" –-—,;:") for s in re.split(pattern, line)]
    segments = [s for s in segments if len(s) >= 3]
    if not segments:
        return ""

    best = max(segments, key=lambda s: (role_hits(s), -len(s)))
    if role_hits(best) == 0:
        best = segments[0]

    # US resumes write "Researcher, Undergraduate Lab, Cal Poly, San Luis Obispo, CA":
    # once the separators above have been tried, fall back to the comma list
    if len(best) > 45 and "," in best:
        parts = [p.strip() for p in best.split(",") if len(p.strip()) >= 3]
        if parts:
            with_role = [p for p in parts if role_hits(p)]
            best = with_role[0] if with_role else parts[0]

    best = re.sub(r"\s{2,}", " ", best).strip(" ,;:.–-()")
    words = best.split()
    if len(words) > 10:
        best = " ".join(words[:10])
    return best if 3 <= len(best) <= 70 else ""


def section_of(line: str):
    """Which section a line opens, or None if it is not a section header."""
    bare = line.strip(" :•-*")
    if len(bare) > MAX_HEADER_LEN or DATE_RANGE_RE.search(bare):
        return None
    if EXPERIENCE_HEADER_RE.search(bare):
        return "experience"
    if EDUCATION_HEADER_RE.search(bare):
        return "education"
    if OTHER_HEADER_RE.search(bare):
        return "other"
    return None


def is_body_text(line: str) -> bool:
    """True for duty descriptions, wrapped continuations and PDF artefacts."""
    if PDF_ARTEFACT_RE.match(line) or BULLET_RE.match(line):
        return True
    if line.endswith((".", "!", "?")) and len(line.split()) > 10:
        return True
    words = fold(line).split()
    if not words or words[0] in BULLET_VERBS:
        return True
    return line[:1].islower()


def detect_experiences(text: str):
    """Return the job titles the CV says the candidate held, in reading order."""
    lines = [line.strip() for line in text.splitlines()]
    non_empty = [i for i, line in enumerate(lines) if line]
    header_zone = set(non_empty[:6])  # the banner under the name is often the role

    section = "other"
    found, seen = [], set()
    for index, line in enumerate(lines):
        if not line:
            continue

        opened = section_of(line)
        if opened:
            section = opened
            continue

        if section == "education" or DEGREE_RE.search(line):
            continue   # a degree is not a job held
        if CONTACT_RE.search(line) or SEEKING_RE.search(line) or len(line) > 160:
            continue
        if is_body_text(line):
            continue

        hits = role_hits(line)
        if hits == 0:
            continue

        score = 2
        if section == "experience":
            score += 1
        if DATE_RANGE_RE.search(line):
            score += 2
        elif DATE_ANY_RE.search(line):
            score += 1
        in_header = index in header_zone
        if in_header:
            score += 2
        # outside the experience section the bar is higher, so certifications
        # and volunteering sections do not leak in
        if score < (3 if section == "experience" or in_header else 4):
            continue

        title = clean_title(line, strip_leading_name=in_header)
        key = fold(title)
        if title and key not in seen:
            seen.add(key)
            found.append(title)
    return found


def parse_cv(path):
    """Read a CV PDF and return (job titles, note describing what happened)."""
    try:
        text = pdf_text(path)
    except Exception as error:
        return [], f"Impossible de lire le PDF : {type(error).__name__}: {error}"
    if not text.strip():
        return [], ("Ce PDF n'a pas de couche texte : c'est sans doute un scan. La "
                    "reconnaissance de caractères (OCR) n'est pas branchée, saisis les "
                    "intitulés de poste à la main.")
    titles = detect_experiences(text)
    if not titles:
        return [], (f"{len(text.splitlines())} lignes lues, mais aucun intitulé de poste "
                    f"reconnu. Saisis-les à la main, un par ligne.")
    return titles, (f"{len(text.splitlines())} lignes lues, **{len(titles)} intitulés de "
                    f"poste détectés** et analysés ci-dessous. Le repérage se fait par "
                    f"règles : vérifie la liste, corrige-la si besoin, puis relance "
                    f"l'analyse.")
