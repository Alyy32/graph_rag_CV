"""The student's objective, read from the sentence most CVs open with.

« Étudiante en 5e année d'école d'ingénieurs, à la recherche d'un stage de fin
d'études en data science de 6 mois à partir de février 2027. »

That sentence says what the student wants better than any job title in the
CV: the past jobs are what they did, this is what they are looking for. So
it is read first, and the job it names prefills the target -- which the
student still sees, resolved to an ESCO occupation, and can change.

Rules, not a model: the phrasings are few and regular, a rule is instant and
testable, and a rule that finds nothing says so instead of inventing a goal.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

SEEK = (r"(?:(?:à|a)\s+la\s+recherche\s+d['’]\s*(?:un|une)|en\s+recherche\s+d['’]\s*(?:un|une)|"
        r"je\s+(?:re)?cherche\s+(?:un|une)|(?:re)?cherche\s+(?:un|une)|"
        r"souhaite\s+(?:effectuer|réaliser|realiser|trouver|intégrer|integrer)\s+(?:un|une)|"
        r"disponible\s+pour\s+(?:un|une)|en\s+quête\s+d['’]\s*(?:un|une)|"
        r"looking\s+for\s+(?:an?)|seeking\s+(?:an?)|in\s+search\s+of\s+(?:an?))")
KIND = (r"(?P<kind>stage\s+(?:de\s+fin\s+d['’]\s*études|de\s+fin\s+d['’]\s*etudes|pfe|ingénieur|"
        r"ingenieur|de\s+\d+(?:\s*(?:à|-)\s*\d+)?\s*mois)|stage|pfe|alternance|contrat\s+d['’]\s*apprentissage|"
        r"contrat\s+de\s+professionnalisation|apprentissage|(?:summer\s+)?internship|work\s+placement|"
        r"co-?op|placement)")
# « a 6-month internship », « un stage de 6 mois » : a duration may come first
PRE_DURATION = r"(?:\d+(?:\s*(?:à|-|to)\s*\d+)?[-\s]?(?:months?|mois|weeks?|semaines)\s+)?"
OBJECTIVE = re.compile(SEEK + r"\s+" + PRE_DURATION + KIND + r"(?P<rest>[^.!?\n]{0,220})", re.I)

LEAD = re.compile(r"^(?:\s|,|:|-|–|"
                  r"\b(?:de\s+\d+(?:\s*(?:à|-)\s*\d+)?\s*(?:mois|semaines)|d['’]\s*une\s+durée\s+de\s+\d+\s*mois|"
                  r"en\s+tant\s+que|au\s+poste\s+de|sur\s+un\s+poste\s+de|en|de|d['’]|du|des|dans\s+le\s+domaine\s+(?:de\s+la|de\s+l['’]|du|des|de)|dans\s+le\s+secteur\s+(?:de\s+la|du|de)|"
                  r"dans\s+(?:la|le|l['’])?|comme|en\s+tant\s+que|au\s+poste\s+de|sur\s+un\s+poste\s+de|"
                  r"of|in|as|an?|the)\b)+", re.I)
STOP = re.compile(r"\s*(?:[,;:(]|\s-\s|\bà\s+partir\b|\bdès\b|\bdes\s+(?:le\s+)?(?:janvier|février|mars|avril|mai|juin|"
                  r"juillet|août|septembre|octobre|novembre|décembre)\b|\bd['’]\s*une\s+durée\b|\bpour\s+une\s+durée\b|"
                  r"\bde\s+\d|\b\d+\s*(?:mois|semaines|months|weeks)\b|\bchez\b|\bau\s+sein\b|\bauprès\b|"
                  r"\bafin\b|\bpour\b|\bstarting\b|\bfrom\b|\bfor\b|\bat\b|\bwithin\b|\bwhere\b|\bqui\b|\bavec\b|"
                  r"\bet\s+(?:je|j['’])|\bdans\s+une\b|\bdans\s+un\b|\bà\s+(?=[A-ZÀ-Ý]))", re.I)
DURATION = re.compile(r"(\d+(?:\s*(?:à|-)\s*\d+)?)[-\s]*(mois|semaines|months?|weeks?)", re.I)
START = re.compile(r"(?:à\s+partir\s+(?:de|du|d['’])|dès|starting(?:\s+in|\s+from)?|from)\s+"
                   r"((?:(?:début|mi|fin)[-\s])?(?:janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|"
                   r"septembre|octobre|novembre|décembre|decembre|january|february|march|april|may|june|july|august|"
                   r"september|october|november|december)(?:\s+\d{4})?|\d{1,2}/\d{4}|\d{4})", re.I)
STUDY = re.compile(r"(?:étudiant(?:e)?|etudiant(?:e)?|élève[-\s]ingénieur(?:e)?|eleve[-\s]ingenieur(?:e)?|"
                   r"student)\s+(?:en|in|de|d['’])\s+([^,.;\n]{3,80})", re.I)


@dataclass
class Objective:
    sentence: str          # as written in the CV, for the student to recognise
    kind: str              # stage, alternance, internship…
    job: str               # what to look for: « data science », « développeur web »
    duration: str = ""     # « 6 mois »
    start: str = ""        # « février 2027 »
    studies: str = ""      # « informatique et intelligence artificielle »

    def as_dict(self) -> dict:
        return asdict(self)


def _flat(text: str) -> str:
    """One line: a PDF breaks the objective sentence wherever the column ends."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text or "")
    return re.sub(r"\s+", " ", text)


def find_objective(cv_text: str) -> Objective | None:
    """The internship the CV says the student is looking for, or None."""
    flat = _flat(cv_text)
    match = OBJECTIVE.search(flat)
    if not match:
        return None
    rest = match.group("rest")
    job = LEAD.sub("", rest)
    stop = STOP.search(job)
    if stop:
        job = job[:stop.start()]
    job = re.sub(r"\s+", " ", job).strip(" -–—.,")
    if len(job.split()) > 8:                      # a whole clause, not a job
        job = " ".join(job.split()[:8])
    start_at = max(0, flat.rfind(".", 0, match.start()) + 1)
    end_at = flat.find(".", match.end())
    # a two-column PDF puts the whole side column (contact, skills, languages) in front of it: the quote
    # starts at « Étudiante en… » when that opens a sentence, or at the search itself when too much precedes
    before = flat[start_at: match.start()]
    opening = [m.start() for m in STUDY.finditer(before) if m.group(0)[0].isupper()]
    quote_at = start_at + opening[-1] if opening else match.start() if len(before) > 120 else start_at
    sentence = flat[quote_at: end_at if end_at != -1 else match.end()].strip()
    # the name line runs into the sentence once the lines are joined: « YANIS MARTIN Étudiant… »
    sentence = re.sub(r"^(?:[A-ZÀ-Ý][A-ZÀ-Ý'’-]+\s+){1,4}(?=[A-ZÀ-Ý][a-zà-ÿ])", "", sentence)
    tail = flat[match.start(): (end_at if end_at != -1 else match.end())]
    duration = DURATION.search(tail)
    start = START.search(tail)
    study = STUDY.search(flat[max(0, start_at - 200): end_at if end_at != -1 else match.end()]) or STUDY.search(flat)
    return Objective(
        sentence=sentence[:300],
        kind=re.sub(r"\s+", " ", match.group("kind")).lower(),
        job=job,
        # « 6-month » reads as « 6 months »
        duration=(f"{duration.group(1)} {re.sub(r'^(month|week)$', r'\1s', duration.group(2).lower())}"
                  if duration else ""),
        start=start.group(1) if start else "",
        studies=study.group(1).strip() if study else "",
    )
