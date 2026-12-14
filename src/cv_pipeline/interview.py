"""Prepare a job interview: likely questions, answers drawn from the CV, the company in a few facts.

Same rule as the letter (letter.py): nothing about the student or the company that
the CV or the company's own site does not say. The model never writes a fact: it
points at numbered sentences --

  * the company's facts are sentences of its own site (site_facts), quoted as they are;
  * an answer idea rests on one numbered line of the CV, quoted under it; its own
    wording may not cite a name, a tool or a figure that neither source has
    (unsupported_terms), or the idea is dropped;
  * the questions themselves, and the questions to ask the recruiter, are advice,
    not facts: they are free.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from src.cv_pipeline.letter import cv_lines, read_company_site, site_facts, unsupported_terms
from src.cv_pipeline.resume_import import _ask_json

SYSTEM = """Tu aides un étudiant à préparer un entretien de stage ou d'emploi, en français. Tu le TUTOIES partout
(« tu », « ton stage »), jamais « vous » — sauf dans les questions du recruteur, posées comme il les posera.
Tu reçois des PHRASES DU SITE de l'entreprise et des LIGNES DE SON CV, numérotées.

Réponds en JSON :
- "company" : les numéros de 2 à 4 phrases du site les plus utiles à connaître avant l'entretien ;
- "questions" : 5 à 7 questions que le recruteur posera probablement, pour CE métier et CETTE entreprise.
  Pour chacune : "question", "why" (ce que le recruteur cherche, une phrase), et si une ligne du CV
  permet d'y répondre : "cv_line" (son numéro) et "hint" (comment s'en servir, 1-2 phrases, sans
  ajouter de fait, d'outil, de chiffre ou de nom qui ne sont pas dans cette ligne) ;
- "ask_them" : 3 questions intelligentes que l'étudiant peut poser au recruteur ;
- "tips" : 2 ou 3 conseils pratiques courts pour CE type de poste.
N'invente rien sur l'entreprise ni sur l'étudiant. N'écris jamais les numéros S ou C dans les textes."""

# the model sometimes cites its sources by number inside the text: "(S7)", "(S3, S8)", "C2"
REFERENCES = re.compile(r"\s*\((?:[SC]\d+(?:\s*[,;et]+\s*[SC]?\d+)*)\)")     # "(S7)", "(S3, S8)" -- not "anglais C1"


def _clean(text) -> str:
    return re.sub(r"\s{2,}", " ", REFERENCES.sub("", str(text or ""))).strip()

SCHEMA = {"type": "object", "properties": {
    "company": {"type": "array", "items": {"type": "integer"}},
    "questions": {"type": "array", "items": {"type": "object", "properties": {
        "question": {"type": "string"}, "why": {"type": "string"}, "cv_line": {"type": "integer"},
        "hint": {"type": "string"}}, "required": ["question", "why"]}},
    "ask_them": {"type": "array", "items": {"type": "string"}},
    "tips": {"type": "array", "items": {"type": "string"}}},
    "required": ["company", "questions", "ask_them"]}


@dataclass
class Preparation:
    company: list = field(default_factory=list)        # sentences of the company's site
    questions: list = field(default_factory=list)      # {question, why, hint?, from_cv?}
    ask_them: list = field(default_factory=list)
    tips: list = field(default_factory=list)
    dropped: list = field(default_factory=list)        # answer ideas refused, with why
    site_read: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def prepare(reasoner, company: dict, target_job: str, cv_text: str, fetcher=None) -> Preparation:
    facts = site_facts(read_company_site(company.get("website", ""), fetcher)) if fetcher and company.get("website") else []
    lines = cv_lines(cv_text)
    if not lines:
        raise ValueError("Ton CV est vide : ajoute-le à l'étape 1 pour préparer l'entretien.")
    listing = "\n".join(f"S{i}. {f}" for i, f in enumerate(facts, 1)) or "(site non lu)"
    cv = "\n".join(f"C{i}. {line}" for i, line in enumerate(lines, 1))
    user = (f"ENTREPRISE : {company.get('name', '')} ({company.get('city', '')})\nPOSTE VISÉ : {target_job}\n\n"
            f"PHRASES DU SITE :\n{listing}\n\nLIGNES DU CV :\n{cv}\n\n"
            "Les numéros « company » renvoient aux phrases S, « cv_line » aux lignes C (le nombre seul).")
    reply = _ask_json(reasoner, SYSTEM, user, SCHEMA)
    if not isinstance(reply, dict):
        raise ValueError("Préparation illisible : réessaie.")
    out = Preparation(site_read=bool(facts))
    out.company = [facts[i - 1] for i in (reply.get("company") or []) if isinstance(i, int) and 1 <= i <= len(facts)][:4]
    sources = lines + facts + [company.get("name", ""), company.get("city", ""), target_job]
    for item in (reply.get("questions") or [])[:8]:
        question = _clean(item.get("question"))
        if not question:
            continue
        row = {"question": question, "why": _clean(item.get("why"))}
        line, hint = item.get("cv_line"), _clean(item.get("hint"))
        if isinstance(line, int) and 1 <= line <= len(lines) and hint:
            invented = unsupported_terms(hint, sources)
            if invented:
                out.dropped.append({"question": question, "hint": hint, "why": "cite " + ", ".join(invented)})
            else:
                row.update({"hint": hint, "from_cv": lines[line - 1]})
        out.questions.append(row)
    # questions to ask and tips are advice, but a product, a name or a figure in them must be the site's or the CV's
    for key, most in (("ask_them", 4), ("tips", 3)):
        kept = []
        for text in (_clean(x) for x in (reply.get(key) or [])):
            invented = unsupported_terms(text, sources) if text else []
            if invented:
                out.dropped.append({"question": key, "hint": text, "why": "cite " + ", ".join(invented)})
            elif text:
                kept.append(text)
        setattr(out, key, kept[:most])
    return out


__all__ = ["prepare", "Preparation"]
