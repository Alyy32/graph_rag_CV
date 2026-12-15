"""The AI of the mailbox: it suggests the next words, proposes fixes, and reads the companies' replies.

Same rule as the letters and the CV review: nothing the student did not say. A suggestion or a fix
that brings a name, a figure, a tool or a fact absent from the CV, the company and the text itself
is dropped (adds_facts below, a looser cousin of the CV check: plain words are allowed). A reply draft never states a date or a fact for the student:
it leaves placeholders ([tes disponibilités]) for them to fill.
"""
from __future__ import annotations

import re

from src.cv_pipeline.resume_import import Source, _ask_json, _fold, _numbers, _terms
from src.cv_pipeline.resume_review import CLAIMS

STR = {"type": "string"}


def adds_facts(text: str, source: Source) -> list[str]:
    """What `text` states that the source does not: a figure, a name, a tool or acronym, or a claim about the
    contract (alternance, CDI...). Unlike the CV check, ordinary words are free: an e-mail needs "rencontrer",
    "échanger", "disponible" without the CV having said them."""
    plain = text.replace("**", "")
    folded = _fold(plain)
    new = [n for n in _numbers(folded) if n not in source.compact]
    new += [t for t in _terms(plain) if not source.mentions(t)]
    new += [c for c in CLAIMS if re.search(rf"\b{re.escape(c)}\b", folded) and not re.search(rf"\b{re.escape(c)}\b", source.folded)]
    return new

# ------------------------------------------------------------------ the next words
COMPLETE = """Tu aides un étudiant à écrire un e-mail de candidature, en français, au vouvoiement (il écrit à une entreprise).
Propose la SUITE IMMÉDIATE du texte : de 3 à 14 mots, qui continuent exactement là où il s'est arrêté (même phrase s'il
est au milieu d'une phrase). N'invente aucun fait, nom, chiffre ou outil : utilise seulement le CV et ce qu'il a déjà écrit.
Si rien d'utile ne vient, réponds une chaîne vide. JSON : {"continuation": "..."}"""


def _answering(context: str) -> str:
    return f"MESSAGE DE L'ENTREPRISE (auquel il répond) :\n{context[:3000]}\n\n" if context else ""


def complete(reasoner, text: str, cv_text: str, company: str, target_job: str, context: str = "") -> str:
    text = (text or "")[-1500:]
    if len(text.strip()) < 12:
        return ""
    reply = _ask_json(reasoner, COMPLETE, f"ENTREPRISE : {company}\nPOSTE : {target_job}\n\nCV :\n{cv_text[:3000]}\n\n"
                      f"{_answering(context)}TEXTE (continue après) :\n{text}",
                      {"type": "object", "properties": {"continuation": STR}, "required": ["continuation"]})
    out = str((reply or {}).get("continuation") or "").replace("\n", " ").strip()
    out = re.sub(r"^\W*(\.\.\.|…)", "", out).strip()
    if not out or len(out.split()) > 18:
        return ""
    source = Source("\n".join([cv_text, text, company, target_job, context]))
    if adds_facts(out, source):
        return ""
    # glue: a space unless the text ends with one or the suggestion starts with punctuation
    return out if text.endswith((" ", "\n")) or out[:1] in ",.;:!?)" else " " + out


# ------------------------------------------------------------------ fixes
FIX = """Tu relis un e-mail de candidature spontanée d'un étudiant, en français. Propose de 0 à 8 corrections, les plus utiles
d'abord : orthographe, grammaire, accords, ponctuation, formule de politesse, ton (poli, direct, pas servile), phrases
trop longues, répétitions, clarté. Chaque correction remplace un PASSAGE EXACT du texte ("before", copié tel quel) par
une meilleure version ("after"), avec "why" (une raison courte : « accord », « plus direct »...) et "kind" parmi
orthographe | grammaire | ton | clarté | politesse.
N'ajoute AUCUN fait, nom, chiffre, outil ou expérience absent du texte ou du CV. JSON : {"fixes": [...]}"""
KINDS = {"orthographe", "grammaire", "ton", "clarté", "politesse"}


def fix(reasoner, text: str, cv_text: str, company: str, target_job: str, context: str = "") -> list[dict]:
    if len((text or "").strip()) < 20:
        return []
    reply = _ask_json(reasoner, FIX, f"ENTREPRISE : {company}\nPOSTE : {target_job}\n\nCV :\n{cv_text[:3000]}\n\n"
                      f"{_answering(context)}E-MAIL :\n{text[:6000]}",
                      {"type": "object", "properties": {"fixes": {"type": "array", "items": {"type": "object", "properties": {
                          "before": STR, "after": STR, "why": STR, "kind": STR}, "required": ["before", "after"]}}}, "required": ["fixes"]})
    source = Source("\n".join([cv_text, text, company, target_job, context]))
    out, seen = [], set()
    for f in (reply or {}).get("fixes") or []:
        before, after = str(f.get("before") or ""), str(f.get("after") or "")
        if not before or before not in text or before == after or before in seen:
            continue                                   # must point at the text as it is
        if adds_facts(after, source):
            continue
        seen.add(before)
        kind = str(f.get("kind") or "").lower()
        out.append({"id": f"f{len(out) + 1}", "before": before, "after": after,
                    "why": str(f.get("why") or "").strip(), "kind": kind if kind in KINDS else "clarté"})
    return out[:8]


# ------------------------------------------------------------------ reading a company's reply
TRIAGE = """Tu lis la réponse d'une entreprise à la candidature spontanée d'un étudiant. En JSON :
- "intent" : entretien (on lui propose un échange/entretien), refus, information (on lui demande quelque chose),
  offre (on lui propose le poste/stage), accuse (simple accusé de réception), autre ;
- "summary" : ce que dit l'entreprise, en une phrase, en tutoyant l'étudiant (« Ils te proposent un entretien... ») ;
- "status" : entretien | refus | offre | "" (le statut de candidature à proposer, vide si rien ne change) ;
- "todo" : ce que l'étudiant doit faire maintenant, en une phrase courte ;
- "reply" : un brouillon de réponse de l'étudiant (vouvoiement, 40 à 120 mots, poli et direct). N'y invente RIEN : pour
  une date, une disponibilité, un document ou une information que seul l'étudiant connaît, écris un repère entre
  crochets comme [tes disponibilités] ou [ton numéro]. Pour un refus : un remerciement bref."""
INTENTS = {"entretien", "refus", "information", "offre", "accuse", "autre"}


def triage(reasoner, message: str, company: str, target_job: str, student: str) -> dict:
    reply = _ask_json(reasoner, TRIAGE, f"ENTREPRISE : {company}\nPOSTE : {target_job}\nÉTUDIANT : {student}\n\nRÉPONSE REÇUE :\n{message[:6000]}",
                      {"type": "object", "properties": {"intent": STR, "summary": STR, "status": STR, "todo": STR, "reply": STR},
                       "required": ["intent", "summary", "reply"]})
    reply = reply or {}
    intent = str(reply.get("intent") or "autre").lower()
    status = str(reply.get("status") or "").lower()
    draft = str(reply.get("reply") or "").strip()
    source = Source("\n".join([message, company, target_job, student]))
    # a draft that states something the reply and the student's identity do not support is not offered
    if adds_facts(re.sub(r"\[[^\]]*\]", "", draft), source):
        draft = ""
    return {"intent": intent if intent in INTENTS else "autre", "summary": str(reply.get("summary") or "").strip(),
            "status": status if status in ("entretien", "refus", "offre") else "", "todo": str(reply.get("todo") or "").strip(),
            "reply": draft}
