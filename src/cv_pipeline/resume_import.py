"""Fill a CV (resume.py's structure) from what the student already has.

Three sources, one rule: **nothing is added that the source does not say.**

  * from_text()     -- an existing CV (PDF text or pasted): the language model
                       sorts it into the sections;
  * from_linkedin() -- the student's own LinkedIn data export (a ZIP of CSV
                       files, downloaded from LinkedIn's settings -- never
                       scraped): fields are read by code, the model only turns
                       descriptions into bullets and groups skills *by number*;
  * from_github()   -- public repositories through GitHub's public API: the
                       model writes one line per project from its description
                       and README.

Every line the model writes is checked against its source by supported():
its numbers must appear in the source, and most of its words too. A line that
fails is dropped and reported -- the student sees what was left out and why.
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
import urllib.parse
import urllib.request
import zipfile

from src.cv_pipeline.resume import EMPTY, normalize

# ------------------------------------------------------------- source check
STOP = set("""avec dans pour sans sous vers chez entre leur leurs mais donc plus moins tres
trop aussi comme cette ceci cela celui celle ceux elles nous vous ils elle etre avoir fait
faire sont etait suis plus tout tous toute toutes autre autres ainsi alors apres avant
depuis pendant lors afin dont quand quoi quel quelle quels quelles their there this that
with from have been were will into over under about which while where what when your
using used based also more most such than then them they these those some each only very
""".split())


DASHES = re.compile(r"[‐-―−-]")
QUOTES = re.compile(r"[‘’ʼ`´]")


def _fold(text: str) -> str:
    text = QUOTES.sub("'", DASHES.sub("-", str(text or "")))
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _numbers(text: str) -> set[str]:
    return {re.sub(r"[\s  .,]", "", n) for n in re.findall(r"\d[\d\s  .,]*\d|\d", text)}


# Cosine of the fine-tuned multilingual retriever between a line and the source
# passage it rephrases. Measured on French lines written from English READMEs:
# faithful translations 0.73-0.84, invented lines 0.31-0.45.
MEANING_THRESHOLD = 0.6
QUERY = "query: "


def _terms(line: str) -> set[str]:
    """Names and tools a line cites: capitalised words after the first,
    acronyms, and words with digits or + # . inside (C++, Node.js, S3)."""
    words = re.findall(r"[\w+#.\-]+", line.replace("**", ""))
    out = set()
    for i, word in enumerate(words):
        word = word.strip(".-")
        if len(word) < 2:
            continue
        if (word.isupper() and len(word) >= 2) or re.search(r"[a-z][A-Z]|[+#]|\w\.\w|\d", word) \
                or (i > 0 and word[0].isupper()):
            out.add(word)
    return out


class Source:
    """What a line may be checked against. With the encoder, a line in another
    language than its source (a French bullet from an English README) is
    checked by meaning instead of by shared words."""

    def __init__(self, text: str, encoder=None):
        self.text = text or ""
        self.folded = _fold(text)
        self.compact = re.sub(r"[\s  .,]", "", self.folded)
        self.stems = {w[:5] for w in re.findall(r"[a-z]{4,}", self.folded)}
        self.alnum = re.sub(r"[^a-z0-9]", "", self.folded)
        self.encoder = encoder
        self._passages = None

    def _meaning(self, line: str) -> float:
        if self.encoder is None or not self.text.strip():
            return 0.0
        if self._passages is None:
            sentences = [s for s in re.split(r"(?<=[.!?;])\s+|\n+", self.text) if len(s.strip()) > 3]
            # a bullet often merges two sentences: compare with pairs as well
            passages = sentences + [f"{a} {b}" for a, b in zip(sentences, sentences[1:])]
            self._passages = self.encoder.encode([QUERY + p for p in passages[:80]] or [QUERY + self.text[:500]],
                                                 normalize_embeddings=True, convert_to_numpy=True)
        vector = self.encoder.encode([QUERY + line.replace("**", "")], normalize_embeddings=True,
                                     convert_to_numpy=True)[0]
        return float((self._passages @ vector).max())

    def supported(self, line: str, share: float = 0.6) -> bool:
        """Its numbers and the names it cites are in the source, and most of its
        words are too -- or, across languages, it means what the source says."""
        plain = line.replace("**", "")
        if any(n not in self.compact for n in _numbers(_fold(plain))):
            return False
        unknown = [term for term in _terms(plain) if not self.mentions(term)]
        words = [w for w in re.findall(r"[a-z]{4,}", _fold(plain)) if w not in STOP]
        if not unknown and (not words or sum(w[:5] in self.stems for w in words) / len(words) >= share):
            return True
        # Across languages (a French line from an English README) words differ and a
        # short acronym may be translated (MRI -> IRM); tool and product names may not.
        if any(not (t.isupper() and len(t) <= 4) for t in unknown):
            return False
        return share > 0 and self._meaning(plain) >= MEANING_THRESHOLD

    def mentions(self, term: str) -> bool:
        """A short item (a skill, a name) is in the source as written."""
        term = _fold(term.replace("**", "")).strip()
        if not term:
            return False
        bare = re.sub(r"[^a-z0-9]", "", term)       # Qwen2.5-Coder = qwen2.5<odd dash>coder
        return term in self.folded or (len(bare) >= 3 and bare in self.alnum)


def _check(resume: dict, source: Source, dropped: list) -> dict:
    """Drop every field of `resume` the source does not support."""
    r = normalize(resume)
    h = r["header"]
    for key in ("full_name", "email", "phone"):
        if h[key] and not source.mentions(h[key]) and not (key == "phone" and _numbers(h[key]) <= _numbers(source.folded)):
            dropped.append({"where": f"header.{key}", "text": h[key]})
            h[key] = ""
    for key in ("title", "specialty", "location", "objective", "mobility"):
        if h[key] and not source.supported(h[key], 0.5):
            dropped.append({"where": f"header.{key}", "text": h[key]})
            h[key] = ""
    h["links"] = [link for link in h["links"] if source.supported(link["label"], 0.5)]
    if r["profile"] and not source.supported(r["profile"], 0.5):
        dropped.append({"where": "profile", "text": r["profile"]})
        r["profile"] = ""
    for skill in r["skills"]:
        kept = []
        for item in (x.strip() for x in skill["items"].split(",")):
            if item and source.mentions(item):
                kept.append(item)
            elif item:
                dropped.append({"where": "skills", "text": item.replace("**", "")})
        skill["items"] = ", ".join(kept)
    r["skills"] = [s for s in r["skills"] if s["items"]]
    for section in ("experience", "projects"):
        for item in r[section]:
            kept = []
            for line in item["bullets"]:
                if source.supported(line):
                    kept.append(line)
                else:
                    dropped.append({"where": section, "text": line})
            item["bullets"] = kept
            if item["dates"] and not source.supported(item["dates"], 0):
                dropped.append({"where": section, "text": item["dates"]})
                item["dates"] = ""
    for item in r["education"]:
        if item["details"] and not source.supported(item["details"], 0.5):
            dropped.append({"where": "education", "text": item["details"]})
            item["details"] = ""
    for item in r["extras"]:
        if item["text"] and not source.supported(item["text"], 0.5):
            dropped.append({"where": "extras", "text": item["text"]})
            item["text"] = ""
    r["extras"] = [x for x in r["extras"] if x["text"]]
    return r


# ---------------------------------------------------------- the model call
def _ask_json(reasoner, system: str, user: str, schema: dict) -> dict | None:
    previous = (reasoner._format, reasoner.think)
    reasoner._format, reasoner.think = schema, False
    try:
        raw = reasoner.generate(system, user)
    finally:
        reasoner._format, reasoner.think = previous
    block = re.search(r"\{.*\}", raw or "", re.S)
    try:
        return json.loads(block.group(0)) if block else None
    except ValueError:
        return None


RULES = """Règles :
- N'utilise QUE ce que dit la source. N'invente rien : aucun chiffre, outil, entreprise,
  diplôme ou compétence absent de la source. Dans le doute, laisse le champ vide.
- Écris en français. Une puce = une ligne d'au plus 130 caractères, qui commence par un nom
  d'action (« Développement de… », « Analyse de… »), et finit par un point.
- 3 puces au plus par expérience, 2 par projet. Garde les chiffres exacts de la source.
- Mets en gras 1 à 3 mots-clés par puce avec **mot**.
- Dates au format « juil. 2026 », « juil. – août 2026 », « 2024 – présent »."""

STR = {"type": "string"}
LINES = {"type": "array", "items": STR}
RESUME_SCHEMA = {
    "type": "object",
    "properties": {
        "header": {"type": "object", "properties": {k: STR for k in (
            "full_name", "title", "specialty", "location", "phone", "email", "objective", "mobility")}},
        "profile": STR,
        "skills": {"type": "array", "items": {"type": "object", "properties": {"category": STR, "items": STR}}},
        "experience": {"type": "array", "items": {"type": "object", "properties": {
            "role": STR, "project": STR, "dates": STR, "organization": STR, "place": STR, "bullets": LINES}}},
        "projects": {"type": "array", "items": {"type": "object", "properties": {
            "title": STR, "tag": STR, "dates": STR, "bullets": LINES}}},
        "education": {"type": "array", "items": {"type": "object", "properties": {
            "school": STR, "degree": STR, "dates": STR, "details": STR}}},
        "extras": {"type": "array", "items": {"type": "object", "properties": {"label": STR, "text": STR}}},
    },
    "required": ["header", "experience", "education"],
}
TEXT_SYSTEM = f"""Tu ranges un CV existant dans une structure fixe (JSON). Tu ne rédiges pas un
nouveau CV : tu reprends ce que dit la source, en le reformulant au plus près.
{RULES}
- skills : 3 à 5 catégories (ex. « Données et IA », « Développement »), compétences
  séparées par des virgules, telles qu'écrites dans la source.
- extras : rubriques parmi Certification, Langues, Engagement, Bénévolat, Centres d'intérêt, Permis.
- title : le titre de la personne (ex. « Étudiant ingénieur en informatique ») ; specialty :
  son domaine en quelques mots ; objective : ce qu'elle cherche, si la source le dit."""


def from_text(text: str, reasoner, encoder=None) -> tuple[dict, list]:
    """An existing CV's text, sorted into the sections. Returns (resume, dropped)."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Le CV est vide.")
    reply = _ask_json(reasoner, TEXT_SYSTEM, f"Source (CV) :\n{text[:14000]}", RESUME_SCHEMA)
    if not isinstance(reply, dict):
        raise ValueError("Le modèle n'a pas renvoyé de CV lisible ; réessaie.")
    dropped: list = []
    return _check(reply, Source(text, encoder), dropped), dropped


# ------------------------------------------------------------- polishing
POLISH_SYSTEM = f"""Tu mets en forme des éléments de CV déjà connus. Pour chaque description
numérotée, écris des puces fidèles à la description. Pour les compétences, regroupe-les par
leur NUMÉRO dans 2 à 5 catégories nommées en français.
{RULES}"""
POLISH_SCHEMA = {
    "type": "object",
    "properties": {
        "bullets": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "integer"}, "lines": LINES}}},
        "skill_groups": {"type": "array", "items": {"type": "object", "properties": {
            "category": STR, "items": {"type": "array", "items": {"type": "integer"}}}}},
        "profile": STR,
    },
    "required": ["bullets"],
}


def polish(reasoner, descriptions: list[str], limits: list[int], skills: list[str],
           summary: str, dropped: list, encoder=None,
           fallbacks: list[str] | None = None) -> tuple[list[list[str]], list[dict], str]:
    """Bullets for each description, skills grouped by number, a short profile.
    Every bullet is checked against its own description; a skill can only be
    one of `skills`. Without a model: the description itself, one group."""
    shorts = fallbacks if fallbacks is not None else descriptions
    fallback = ([[d[:200]] if d else [] for d in shorts],
                [{"category": "Compétences", "items": ", ".join(skills)}] if skills else [], "")
    if reasoner is None or not (any(descriptions) or skills or summary):
        return fallback
    parts = [f"Description {i}: {d}" for i, d in enumerate(descriptions, 1) if d]
    if skills:
        parts.append("Compétences : " + " ; ".join(f"{i}. {s}" for i, s in enumerate(skills, 1)))
    if summary:
        parts.append(f"Résumé de la personne (pour « profile », 2 lignes au plus) : {summary}")
    try:
        reply = _ask_json(reasoner, POLISH_SYSTEM, "\n".join(parts), POLISH_SCHEMA)
    except Exception:                                    # noqa: BLE001 - the fallback is faithful
        reply = None
    if not isinstance(reply, dict):
        return fallback
    bullets = [[] for _ in descriptions]
    for row in reply.get("bullets") or []:
        index = row.get("id") if isinstance(row, dict) else None
        if not isinstance(index, int) or not 1 <= index <= len(descriptions) or not descriptions[index - 1]:
            continue
        source = Source(descriptions[index - 1], encoder)
        for line in (row.get("lines") or [])[:limits[index - 1]]:
            if isinstance(line, str) and source.supported(line):
                bullets[index - 1].append(line)
            elif isinstance(line, str):
                dropped.append({"where": "bullets", "text": line})
    for i, d in enumerate(descriptions):
        if d and not bullets[i]:                         # nothing usable: keep the student's own words
            words = (fallbacks[i] if fallbacks else d)[:200]
            bullets[i] = [words] if words else []
    groups, used = [], set()
    for row in reply.get("skill_groups") or []:
        if not isinstance(row, dict):
            continue
        numbers = []
        for n in row.get("items") or []:                 # some models nest: [[1, 2]]
            numbers += n if isinstance(n, list) else [n]
        items = [skills[n - 1] for n in numbers
                 if isinstance(n, int) and 1 <= n <= len(skills) and n not in used and not used.add(n)]
        if items and str(row.get("category") or "").strip():
            groups.append({"category": str(row["category"]).strip()[:40], "items": ", ".join(items)})
    rest = [s for n, s in enumerate(skills, 1) if n not in used]
    if rest:
        groups.append({"category": "Autres compétences", "items": ", ".join(rest)})
    profile = str(reply.get("profile") or "").strip()
    if profile and not Source(summary, encoder).supported(profile, 0.5):
        dropped.append({"where": "profile", "text": profile})
        profile = ""
    return bullets, groups, profile


# --------------------------------------------------------------- LinkedIn
EN_MONTHS = {"jan": "janv.", "feb": "févr.", "mar": "mars", "apr": "avr.", "may": "mai", "jun": "juin",
             "jul": "juil.", "aug": "août", "sep": "sept.", "oct": "oct.", "nov": "nov.", "dec": "déc."}
LANGUAGES = {"french": "Français", "english": "Anglais", "arabic": "Arabe", "spanish": "Espagnol",
             "german": "Allemand", "italian": "Italien", "portuguese": "Portugais", "chinese": "Chinois"}
LEVELS = {"native": "langue maternelle", "bilingual": "bilingue", "full professional": "courant",
          "professional working": "professionnel", "limited working": "intermédiaire",
          "elementary": "notions"}


# ------------------------------------------------- LinkedIn profile PDF
LI_URL = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([A-Za-z0-9%_-]+)")
LI_PDF_LEVELS = {"native or bilingual": "langue maternelle ou bilingue", "full professional": "courant",
                 "professional working": "professionnel", "limited working": "intermédiaire",
                 "elementary": "notions"}


def is_linkedin_pdf(text: str) -> bool:
    """The PDF LinkedIn makes of a profile ("Plus" -> "Enregistrer au format PDF")."""
    return bool(LI_URL.search(_rejoin_url(text))) and "(LinkedIn)" in text


def _rejoin_url(text: str) -> str:
    # a long profile address is wrapped in the sidebar: "linkedin.com/in/camille-" + "martin"
    return re.sub(r"(linkedin\.com/in/[A-Za-z0-9%_-]*-)\s*\n\s*([A-Za-z0-9%_-])", r"\1\2", text or "")


def from_linkedin_pdf(text: str, reasoner, encoder=None) -> tuple[dict, list]:
    """A LinkedIn profile PDF: read like any CV, then the two things it says its
    own way -- the profile address (added as a link) and English language levels."""
    text = _rejoin_url(text)
    resume, dropped = from_text(text, reasoner, encoder)
    found = LI_URL.search(text)
    links = resume["header"]["links"]
    if found and not any("linkedin.com" in link["url"] for link in links) and len(links) < 4:
        links.append({"label": "LinkedIn", "url": f"https://www.linkedin.com/in/{found.group(1)}"})
    for extra in resume["extras"]:
        if _fold(extra["label"]) == "langues":
            for english, french in LI_PDF_LEVELS.items():
                extra["text"] = re.sub(rf"\(\s*{english}\s*\)", f"({french})", extra["text"], flags=re.I)
    return normalize(resume), dropped


def _li_date(value: str) -> str:
    value = (value or "").strip()
    m = re.match(r"([A-Za-z]{3})[a-z]*\.? (\d{4})", value)
    if m:
        return f"{EN_MONTHS.get(m.group(1).lower(), m.group(1))} {m.group(2)}"
    m = re.search(r"\d{4}", value)
    return m.group(0) if m else ""


def _li_range(start: str, end: str) -> str:
    a, b = _li_date(start), _li_date(end) or ("présent" if _li_date(start) else "")
    return f"{a} – {b}" if a and b and a != b else a


def _csv(archive: zipfile.ZipFile, name: str, key: str) -> list[dict]:
    """Rows of one CSV of the export. Some files start with notes before the header."""
    match = next((n for n in archive.namelist() if n.lower().endswith(name.lower())), None)
    if not match:
        return []
    text = archive.read(match).decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if key in line), None)
    if start is None:
        return []
    return [{k.strip(): (v or "").strip() for k, v in row.items() if k}
            for row in csv.DictReader(io.StringIO("\n".join(lines[start:])))]


def from_linkedin(data: bytes, reasoner=None, encoder=None) -> tuple[dict, list]:
    """The student's LinkedIn export (ZIP). Fields come from the CSV files;
    the model only writes bullets from each description and groups skills."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("Ce fichier n'est pas une archive ZIP.") from None
    profile = (_csv(archive, "Profile.csv", "First Name") or [{}])[0]
    positions = _csv(archive, "Positions.csv", "Company Name")
    education = _csv(archive, "Education.csv", "School Name")
    skills = [r["Name"] for r in _csv(archive, "Skills.csv", "Name") if r.get("Name")][:40]
    languages = _csv(archive, "Languages.csv", "Name")
    certifications = _csv(archive, "Certifications.csv", "Name")
    projects = _csv(archive, "Projects.csv", "Title")
    emails = _csv(archive, "Email Addresses.csv", "Email Address")
    phones = _csv(archive, "PhoneNumbers.csv", "Number")
    if not (profile or positions or education):
        raise ValueError("Aucun fichier LinkedIn reconnu (Profile.csv, Positions.csv…) dans cette archive.")

    positions, projects = positions[:4], projects[:4]
    descriptions = [p.get("Description", "") for p in positions] + [p.get("Description", "") for p in projects]
    limits = [3] * len(positions) + [2] * len(projects)
    dropped: list = []
    bullets, groups, summary = polish(reasoner, descriptions, limits, skills, profile.get("Summary", ""), dropped,
                                      encoder)

    primary = next((e for e in emails if e.get("Primary", "").lower() == "yes"), emails[0] if emails else {})
    headline = profile.get("Headline", "")
    title, _, specialty = headline.partition("|")
    resume = {
        "header": {"full_name": f"{profile.get('First Name', '')} {profile.get('Last Name', '')}".strip(),
                   "title": title.strip(), "specialty": specialty.strip(),
                   "location": profile.get("Geo Location", ""), "email": primary.get("Email Address", ""),
                   "phone": (phones[0].get("Number", "") if phones else ""),
                   "links": [{"label": "LinkedIn", "url": ""}]},
        "profile": summary,
        "skills": groups,
        "experience": [{"role": p.get("Title", ""), "organization": p.get("Company Name", ""),
                        "place": p.get("Location", ""), "dates": _li_range(p.get("Started On"), p.get("Finished On")),
                        "bullets": bullets[i]} for i, p in enumerate(positions)],
        "projects": [{"title": p.get("Title", ""), "dates": _li_range(p.get("Started On"), p.get("Finished On")),
                      "bullets": bullets[len(positions) + i]} for i, p in enumerate(projects)],
        "education": [{"school": e.get("School Name", ""), "degree": e.get("Degree Name", ""),
                       "dates": _li_range(e.get("Start Date"), e.get("End Date")),
                       "details": e.get("Notes", "")[:160]} for e in education[:3]],
        "extras": [],
    }
    if certifications:
        resume["extras"].append({"label": "Certifications" if len(certifications) > 1 else "Certification",
                                 "text": " · ".join(f"{c['Name']}" + (f" ({c['Authority']})" if c.get("Authority") else "")
                                                    for c in certifications[:3])})
    if languages:
        def level(text):
            text = (text or "").lower()
            return next((v for k, v in LEVELS.items() if k in text), "")
        resume["extras"].append({"label": "Langues", "text": " · ".join(
            LANGUAGES.get(l["Name"].lower(), l["Name"]) + (f" ({level(l.get('Proficiency'))})" if level(l.get("Proficiency")) else "")
            for l in languages[:5])})
    return normalize(resume), dropped


# ----------------------------------------------------------------- GitHub
GITHUB_API = "https://api.github.com"
USERNAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")


def _get(url: str, raw: bool = False):
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json",
        "User-Agent": "orientation-graphrag"})
    with urllib.request.urlopen(request, timeout=15) as response:
        body = response.read()
    return body.decode("utf-8", errors="replace") if raw else json.loads(body)


def _readme_text(markdown: str) -> str:
    text = re.sub(r"```.*?```", " ", markdown, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>|\[!\[.*?\]\(.*?\)\]\(.*?\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"^[#>\-*\s|=]+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()[:1800]


def from_github(username: str, reasoner=None, fetch=None, top: int = 4, encoder=None) -> tuple[dict, list]:
    """The student's public repositories as projects, their languages as skills."""
    fetch = fetch or _get
    username = (username or "").strip().lstrip("@")
    if not USERNAME.match(username):
        raise ValueError("Nom d'utilisateur GitHub invalide.")
    try:
        repos = fetch(f"{GITHUB_API}/users/{urllib.parse.quote(username)}/repos?per_page=100&sort=pushed")
    except urllib.error.HTTPError as problem:
        raise ValueError("Compte GitHub introuvable." if problem.code == 404
                         else f"GitHub a refusé la demande ({problem.code}) ; réessaie plus tard.") from None
    own = [r for r in repos if not r.get("fork") and not r.get("archived")]
    if not own:
        raise ValueError("Aucun dépôt public (hors forks) sur ce compte.")
    own.sort(key=lambda r: (r.get("stargazers_count", 0) * 3 + bool(r.get("description")) * 2
                            + (r.get("pushed_at") or "")[:4].isdigit() * int((r.get("pushed_at") or "0")[:4]) / 1000),
             reverse=True)
    chosen = own[:top]
    descriptions = []
    for repo in chosen:
        readme = ""
        try:
            readme = _readme_text(fetch(f"{GITHUB_API}/repos/{urllib.parse.quote(username)}/"
                                        f"{urllib.parse.quote(repo['name'])}/readme", raw=True))
        except Exception:                                # noqa: BLE001 - a README is optional
            pass
        descriptions.append(" ".join(x for x in (repo.get("description") or "", readme) if x).strip())
    languages = []
    for repo in own:
        if repo.get("language") and repo["language"] not in languages:
            languages.append(repo["language"])
    dropped: list = []
    short = [(r.get("description") or "").strip() for r in chosen]
    short = [d if len(d) <= 130 else "" for d in short]
    bullets, _, _ = polish(reasoner, descriptions, [1] * len(chosen), [], "", dropped, encoder, short)

    def years(repo):
        a, b = (repo.get("created_at") or "")[:4], (repo.get("pushed_at") or "")[:4]
        return f"{a} – {b}" if a and b and a != b else a

    resume = {
        "header": {"links": [{"label": f"GitHub : {username}", "url": f"https://github.com/{username}"}]},
        "skills": [{"category": "Langages", "items": ", ".join(languages[:8])}] if languages else [],
        "projects": [{"title": re.sub(r"[-_]+", " ", r["name"]).strip().capitalize(), "tag": r.get("language") or "",
                      "dates": years(r), "bullets": bullets[i]} for i, r in enumerate(chosen)],
    }
    return normalize(resume), dropped


# ------------------------------------------------------------------ merge
GENERIC = {"sas", "sarl", "inc", "ltd", "gmbh", "group", "groupe", "france", "the", "les", "des", "and"}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{2,}", _fold(str(text or "").replace("**", "")))
            if w not in STOP and w not in GENERIC}


def _same(a: str, b: str) -> bool:
    """Two spellings of one thing: 'Entreprise Exemple' / 'ENTREPRISE EXEMPLE SAS'."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    return wa <= wb or wb <= wa or len(wa & wb) / len(wa | wb) >= 0.6


def _years(dates: str) -> set[str]:
    years = set(re.findall(r"\d{4}", dates or ""))
    if "présent" in (dates or "") and years:
        years |= {str(y) for y in range(int(min(years)), int(min(years)) + 6)}
    return years


def _duplicate(section: str, a: dict, b: dict) -> bool:
    if section == "experience":
        if a["organization"] and b["organization"]:
            return _same(a["organization"], b["organization"]) and (
                _same(a["role"], b["role"]) or bool(_years(a["dates"]) & _years(b["dates"])))
        return _same(a["role"], b["role"]) and bool(_years(a["dates"]) & _years(b["dates"]))
    if section == "projects":
        return _same(a["title"], b["title"])
    if section == "education":
        return _same(a["school"], b["school"])
    if section == "extras":
        return _fold(a["label"]) == _fold(b["label"])
    return False


# Cosine of the fine-tuned retriever between two projects (title, tag, first line).
# The same project in French and English: 0.77-0.82; different ones: 0.24-0.55,
# including two medical-imaging projects.
SAME_PROJECT = 0.68


def _project_text(item: dict) -> str:
    return " ".join(x for x in (item["title"], item.get("tag", ""), (item.get("bullets") or [""])[0]) if x)


def merge(base: dict | None, extra: dict, encoder=None) -> dict:
    """Add an import to a CV without overwriting what is already there.

    The same entry seen in two sources (an internship in the PDF and on
    LinkedIn) is kept once: the first source wins, the second only fills the
    fields the first left empty. A skill already listed in any category is not
    listed again."""
    out, extra = normalize(base), normalize(extra)
    for key, value in extra["header"].items():
        if key == "links":
            have = {_fold(link["label"]).split(":")[0].strip() for link in out["header"]["links"]}
            out["header"]["links"] += [link for link in value
                                       if _fold(link["label"]).split(":")[0].strip() not in have]
            out["header"]["links"] = out["header"]["links"][:4]
        elif value and not out["header"][key]:
            out["header"][key] = value
    if extra["profile"] and not out["profile"]:
        out["profile"] = extra["profile"]

    listed = {_fold(x.replace("**", "").strip()) for s in out["skills"] for x in s["items"].split(",") if x.strip()}
    for skill in extra["skills"]:
        new = []
        for item in (x.strip() for x in skill["items"].split(",")):
            folded = _fold(item.replace("**", ""))
            if item and folded not in listed:
                listed.add(folded)
                new.append(item)
        if not new:
            continue
        same = next((s for s in out["skills"] if _fold(s["category"]) == _fold(skill["category"])), None)
        if same is None:
            out["skills"].append({"category": skill["category"], "items": ", ".join(new)})
        else:
            same["items"] = ", ".join(x for x in [same["items"], *new] if x)

    for section in ("experience", "projects", "education", "extras"):
        for item in extra[section]:
            twin = next((x for x in out[section] if _duplicate(section, x, item)), None)
            if twin is None and section == "projects" and encoder is not None and out[section]:
                vectors = encoder.encode([QUERY + _project_text(x) for x in [item, *out[section]]],
                                         normalize_embeddings=True, convert_to_numpy=True)
                scores = vectors[1:] @ vectors[0]
                if float(scores.max()) >= SAME_PROJECT:
                    twin = out[section][int(scores.argmax())]
            if twin is None:
                out[section].append(item)
                continue
            for key, value in item.items():          # complete, never replace
                if value and not twin.get(key):
                    twin[key] = value
    return out


def tidy_skills(resume: dict, most: int = 5) -> dict:
    """After a merge: languages go to their own line, and the smallest skill
    categories are folded into "Autres compétences" until the format's limit."""
    out = normalize(resume)
    keep = []
    for skill in out["skills"]:
        if _fold(skill["category"]) in ("langues", "languages", "langue"):
            if not any(_fold(x["label"]) == "langues" for x in out["extras"]):
                out["extras"].append({"label": "Langues", "text": skill["items"].replace(", ", " · ")})
        else:
            keep.append(skill)
    def size(skill):
        return len([x for x in skill["items"].split(",") if x.strip()])
    while len(keep) > most:
        rest = next((s for s in keep if _fold(s["category"]) == "autres competences"), None)
        smallest = min((s for s in keep if s is not rest), key=size)
        keep.remove(smallest)
        if rest is None:
            rest = {"category": "Autres compétences", "items": ""}
            keep.append(rest)
        rest["items"] = ", ".join(x for x in (rest["items"], smallest["items"]) if x)
    out["skills"] = keep
    return out


__all__ = ["from_text", "from_linkedin", "from_github", "merge", "tidy_skills", "Source", "EMPTY"]
