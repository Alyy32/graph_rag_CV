"""The CV read line by line, like a demanding reviewer would: suggestions the student accepts one by one.

The chat (resume_agent.py) waits to be asked. The review does not: it reads every line
against a grid (an action verb, the concrete what and the tool, a result, use for the
target job, length, keywords) and proposes, for each line worth it, ONE operation of the
chat's own language (set_line, set_profile...). Each is checked by the same code as the
chat before the student sees it:

  * an operation the CV does not support (a figure, a tool, a name it does not have) is
    never shown as a change. If the reviewer saw what was missing, it becomes a question
    ("How many users?"), whose answer goes back through the chat;
  * the student accepts, edits or ignores each card; accepted operations are applied
    together on the CV they were written for (apply(), indexes of that CV).

Scores per section are the reviewer's, out of 10, with one sentence of why.
"""
from __future__ import annotations

import json
import re

from src.cv_pipeline.resume import normalize
from src.cv_pipeline.resume_agent import _for_model, _graph_part, apply, cv_text
from src.cv_pipeline.resume_import import REWORD_STEMS, STOP, Source, _ask_json, _fold, _numbers, _terms

SYSTEM = """Tu es le relecteur CV d'une plateforme d'orientation : exigeant, concret, bienveillant. Tu TUTOIES l'étudiant.
Tu relis CHAQUE ligne du CV avec cette grille :
1. elle commence par une action précise, au style du CV : un nom d'action (« Développement de… », « Mise en place de… »,
   « Accueil de… », « Organisation de… »), jamais « Participation à » ni « Aide à » quand l'étudiant a fait la chose lui-même ;
2. elle dit le QUOI concret et l'OUTIL ou la méthode ;
3. elle donne un RÉSULTAT ou un impact — seulement s'il est déjà dans le CV ;
4. elle sert le métier visé (compétences ESCO ci-dessous) ;
5. elle fait 130 caractères au plus, sans remplissage (« divers », « etc. », « différentes tâches ») ;
6. 1 à 3 mots-clés en gras (**mot**), pas plus ; une ligne finit par un point.
Regarde aussi le titre, le profil (2 lignes qui disent qui est l'étudiant et ce qu'il cherche) et les compétences
(catégories claires, rien de vague).

Propose de 8 à 12 suggestions si le CV le permet (chaque ligne qui manque un critère en mérite une), LES PLUS UTILES
D'ABORD. Sans rien ajouter, tu peux : mettre l'action en tête, mettre en gras les bons mots-clés, couper le remplissage,
remettre en valeur un résultat déjà présent, employer le vocabulaire des compétences ESCO que le CV MONTRE déjà
(liste ci-dessous), rendre le titre et le profil précis. Chacune est UNE opération :
- set_line {section: experience|projects, index, line, value}
- set_profile {value}
- set_header {field: title|specialty|objective, value}
- set_skills {index, value}            (la liste entière de la catégorie, séparée par des virgules)
- remove_line {section: experience|projects, index, line}   (ligne vague ou en double)
avec "why" : la raison en une phrase courte, qui cite le critère (« commence par l'action », « dit l'outil »…).
Les index sont ceux du CV ci-dessous.

RÈGLE ABSOLUE : n'invente RIEN — aucun chiffre, outil, langage, méthode, tâche, durée, nom, résultat. Une ligne
réécrite n'utilise QUE les faits du CV (tu peux changer l'ordre, l'action en tête, le gras, couper). Le code compare
chaque mot à ton CV : un mot technique ou un fait nouveau fait refuser la suggestion. Exemple :
  CV : « Participation au développement d'une application web en Angular pour la gestion des stocks »
  BON : « Développement d'une **application web** en **Angular** pour la gestion des stocks. »   (mêmes faits)
  MAUVAIS : « Développement de modules Angular (TypeScript) : composants réutilisables, services HTTP. »
            (TypeScript, composants, services : absents du CV → refusé)
Si une ligne gagnerait un outil, un chiffre ou un résultat que le CV ne donne pas, ne l'écris pas : mets une
QUESTION dans "questions" (« Combien de personnes utilisaient l'application ? »), avec "about" (la ligne concernée).
Pour 1 ou 2 compétences MANQUANTES du métier visé, pose aussi une question (« As-tu déjà… ? Si oui, où ? »).

Note chaque section sur 10 (header, profile, experience, projects, skills) avec "note" : ce qui manque, en une phrase.
"summary" : ton avis général en 2 phrases, encourageant et précis."""

STR = {"type": "string"}
SCHEMA = {"type": "object", "properties": {
    "summary": STR,
    "scores": {"type": "array", "items": {"type": "object", "properties": {
        "section": STR, "score": {"type": "integer"}, "note": STR}, "required": ["section", "score"]}},
    "suggestions": {"type": "array", "items": {"type": "object", "properties": {
        "op": STR, "section": STR, "index": {"type": "integer"}, "line": {"type": "integer"},
        "field": STR, "value": STR, "why": STR}, "required": ["op", "why"]}},
    "questions": {"type": "array", "items": {"type": "object", "properties": {
        "about": STR, "question": STR}, "required": ["question"]}}},
    "required": ["summary", "scores", "suggestions"]}

ALLOWED = {"set_line", "set_profile", "set_header", "set_skills", "remove_line"}
SECTIONS = {"header": "En-tête", "profile": "Profil", "experience": "Expériences", "projects": "Projets",
            "skills": "Compétences"}
MOST = 12


def _where(op: dict, r: dict) -> tuple[str, str, str]:
    """(section, a label for the student, the text the operation changes)."""
    kind, section = op.get("op"), op.get("section")
    if kind == "set_profile":
        return "profile", "Profil", r["profile"]
    if kind == "set_header":
        field = op.get("field") or ""
        names = {"title": "Titre", "specialty": "Spécialité", "objective": "Objectif"}
        return "header", names.get(field, field), r["header"].get(field, "")
    if kind == "set_skills":
        i = op.get("index")
        if isinstance(i, int) and 0 <= i < len(r["skills"]):
            return "skills", f"Compétences · {r['skills'][i]['category'] or i + 1}", r["skills"][i]["items"]
        return "skills", "Compétences", ""
    if section in ("experience", "projects"):
        i, j = op.get("index"), op.get("line")
        items = r[section]
        if isinstance(i, int) and 0 <= i < len(items):
            item = items[i]
            name = item.get("role") or item.get("title") or f"n° {i + 1}"
            bullets = item.get("bullets") or []
            before = bullets[j] if isinstance(j, int) and 0 <= j < len(bullets) else ""
            label = f"{'Expérience' if section == 'experience' else 'Projet'} · {name}"
            return section, label + (f" · ligne {j + 1}" if isinstance(j, int) else ""), before
    return section or "", "", ""


# words that say how, not what: a profile may say "je recherche", "pratique de", "en environnement…"
NEUTRAL = {w[:5] for w in """recherche rechercher cherche chercher souhaite souhaiter pratique pratiquer environnement
    personne personnes motive motivation interesse interet rigoureux rigueur curieux curiosite autonome autonomie""".split()}


# claims made of short words the word check does not see: the CV must say them itself
CLAIMS = ("fin d'etudes", "fin d etudes", "alternance", "apprentissage", "cdi", "cdd", "temps plein", "temps partiel",
          "freelance", "bilingue", "courant", "langue maternelle", "permis b")


def adds_facts(text: str, source: Source) -> list[str]:
    """The words of `text` that bring something the source does not have: a figure, a name, or a
    word of no family the source uses (rewording words aside). Stricter than Source.supported,
    which also accepts a line by its meaning (made for lines translated from another language):
    a reworded line that slips in "(feature engineering)" keeps the meaning of the original."""
    plain = text.replace("**", "")
    new = [n for n in _numbers(_fold(plain)) if n not in source.compact]
    new += [t for t in _terms(plain) if not source.mentions(t)]
    folded = _fold(plain)
    new += [c for c in CLAIMS if re.search(rf"\b{re.escape(c)}\b", folded)
            and not re.search(rf"\b{re.escape(c)}\b", source.folded)]
    new += [w for w in re.findall(r"[a-z]{4,}", _fold(plain))
            if w not in STOP and w[:4] not in source.roots and w[:5] not in REWORD_STEMS and w[:5] not in NEUTRAL]
    return new


ABOUT = re.compile(r"(experience|projects|skills)\[(\d+)\](?:\.?\s*line\s*(\d+))?")


def _about(about, r: dict) -> str:
    """'experience[0].line 1' said the way the student reads it: 'Stagiaire Data · ligne 2'."""
    text = str(about or "").replace("**", "").strip()
    named = {"header.title": "Titre", "header.specialty": "Spécialité", "header.objective": "Objectif",
             "header.mobility": "Mobilité", "header": "En-tête", "profile": "Profil", "skills": "Compétences"}
    if text.lower() in named:
        return named[text.lower()]
    found = ABOUT.search(text)
    if not found:
        return text
    section, i, line = found.group(1), int(found.group(2)), found.group(3)
    items = r.get(section) or []
    if i >= len(items):
        return text
    item = items[i]
    name = item.get("role") or item.get("title") or item.get("category") or f"n° {i + 1}"
    return name + (f" · ligne {int(line) + 1}" if line is not None else "")


def _line_text(about, r: dict) -> str:
    """The exact line a question is about: the assistant is told the words, not a number it could count from 0."""
    found = ABOUT.search(str(about or ""))
    if not found or found.group(3) is None:
        return ""
    section, i, line = found.group(1), int(found.group(2)), int(found.group(3))
    try:
        return r[section][i]["bullets"][line]
    except (KeyError, IndexError, TypeError):
        return ""


def _after(op: dict, data: dict) -> str:
    kind = op.get("op")
    if kind == "remove_line":
        return ""
    if kind == "set_profile":
        return data["profile"]
    if kind == "set_header":
        return data["header"].get(op.get("field") or "", "")
    if kind == "set_skills":
        i = op.get("index")
        return data["skills"][i]["items"] if isinstance(i, int) and i < len(data["skills"]) else ""
    section, i, j = op.get("section"), op.get("index"), op.get("line")
    try:
        return data[section][i]["bullets"][j]
    except (KeyError, IndexError, TypeError):
        return ""


REPAIR = """Tu es le relecteur CV. Le code a refusé ces propositions : elles contiennent des mots ou des faits ABSENTS du CV
(listés pour chacune). Pour chaque proposition, deux possibilités :
- la réécrire avec SEULEMENT les faits et les mots du CV (même opération, mêmes index ; garde l'amélioration : action
  en tête, gras, remplissage coupé) ;
- ou, si l'amélioration dépend de ce fait nouveau, la transformer en QUESTION à l'étudiant (« As-tu utilisé TypeScript ? »),
  avec "about" (la ligne concernée).
Ne réintroduis aucun des mots refusés. Réponds en JSON : {"suggestions": [...], "questions": [...]}"""
REPAIR_SCHEMA = {"type": "object", "properties": {"suggestions": SCHEMA["properties"]["suggestions"],
                                                  "questions": SCHEMA["properties"]["questions"]},
                 "required": ["suggestions"]}


def _screen(raws, cv: dict, r: dict, source: Source, seen: set) -> tuple[list, list, int]:
    """(kept, refused, dropped): what may reach the student, what added a fact (with the words), the rest."""
    kept, refused, dropped = [], [], 0
    for raw in raws or []:
        if not isinstance(raw, dict) or raw.get("op") not in ALLOWED:
            continue
        op = {k: raw[k] for k in ("op", "section", "index", "line", "field", "value") if k in raw}
        section, label, before = _where(op, r)
        if not label or (op["op"] in ("set_line", "remove_line") and not before):
            dropped += 1
            continue
        extra = adds_facts(str(op.get("value") or ""), source) if op["op"] != "remove_line" else []
        if extra:                                        # a figure, a tool or a fact the CV does not have
            refused.append({"where": label, "value": str(op.get("value") or ""), "new": extra[:6], "raw": raw})
            continue
        data, applied, _ = apply(cv, [op], source)
        after = _after(op, data)
        key = (op.get("op"), op.get("section"), op.get("index"), op.get("line"), op.get("field"))
        if not applied or key in seen or (op["op"] != "remove_line" and after.strip() == before.strip()):
            dropped += 1                                 # refused by apply(), a duplicate or no change
            continue
        seen.add(key)
        kept.append({"section": section, "where": label, "before": before, "after": after,
                     "why": str(raw.get("why") or "").strip(), "operation": op})
    return kept, refused, dropped


def _questions(raws, r: dict) -> list[dict]:
    return [{"about": _about(raw.get("about"), r), "line": _line_text(raw.get("about"), r),
             "question": str(raw["question"]).replace("**", "").strip()}
            for raw in raws or [] if isinstance(raw, dict) and str(raw.get("question") or "").strip()]


def review(cv: dict, reasoner, target_job: str = "", graph: dict | None = None, encoder=None, report=None) -> dict:
    """Read the CV, return {summary, scores, suggestions, questions, dropped, refused} -- nothing applied.

    Two rounds: the reviewer proposes; what adds a fact goes back to it once, with the words
    the CV does not have, to be rewritten from the CV alone or turned into a question."""
    report = report or (lambda *_: None)
    r = normalize(cv)
    if not (r["experience"] or r["projects"] or r["profile"]):
        raise ValueError("Ton CV est encore vide : remplis-le (ou raconte ton parcours à l'assistant) avant la relecture.")
    user = (f"MÉTIER VISÉ : {target_job or 'non précisé'}\n\nCV :\n{_for_model(cv)}{_graph_part(graph)}")
    reply = _ask_json(reasoner, SYSTEM, user, SCHEMA)
    if not isinstance(reply, dict):
        raise ValueError("La relecture n'a pas abouti : réessaie.")
    # what the CV shows, in ESCO's words too: the skills it covers or demonstrates may name a line
    shown = (graph or {}).get("covered", []) + (graph or {}).get("deduced", [])
    source = Source("\n".join([cv_text(cv), target_job, (graph or {}).get("occupation", ""), *shown]), encoder)

    seen: set = set()
    kept, refused, dropped = _screen(reply.get("suggestions"), cv, r, source, seen)
    questions = _questions(reply.get("questions"), r)[:5]
    if refused:
        report({"step": f"Correction de {len(refused)} proposition(s) qui ajoutaient un fait absent de ton CV"})
        listing = "\n".join(f"- {json.dumps(x['raw'], ensure_ascii=False)}\n  MOTS ABSENTS DU CV : {', '.join(x['new'])}"
                            for x in refused)
        fixed = _ask_json(reasoner, REPAIR, f"CV :\n{_for_model(cv)}\n\nPROPOSITIONS REFUSÉES :\n{listing}", REPAIR_SCHEMA)
        if isinstance(fixed, dict):
            more, refused, extra_dropped = _screen(fixed.get("suggestions"), cv, r, source, seen)
            kept += more
            dropped += extra_dropped
            questions += _questions(fixed.get("questions"), r)
    dropped += len(refused)
    suggestions = [{"id": f"s{i + 1}", **s} for i, s in enumerate(kept[:MOST])]
    unique, asked = [], set()
    for q in questions:
        if q["question"].lower() not in asked:
            asked.add(q["question"].lower())
            unique.append(q)
    questions = [{"id": f"q{i + 1}", **q} for i, q in enumerate(unique[:7])]
    refused = [{k: v for k, v in x.items() if k != "raw"} for x in refused]

    scores = []
    for raw in reply.get("scores") or []:
        if isinstance(raw, dict) and raw.get("section") in SECTIONS and isinstance(raw.get("score"), int):
            scores.append({"section": raw["section"], "label": SECTIONS[raw["section"]],
                           "score": max(0, min(10, raw["score"])), "note": str(raw.get("note") or "").strip()})
    order = list(SECTIONS)
    scores.sort(key=lambda s: order.index(s["section"]))
    return {"summary": str(reply.get("summary") or "").strip(), "scores": scores, "suggestions": suggestions,
            "questions": questions, "dropped": dropped, "refused": refused}


def accept(cv: dict, operations: list) -> dict:
    """Apply the operations the student accepted (written for this CV), together.
    They were checked at review time, or edited by the student: their words are theirs."""
    said = "\n".join(str(op.get("value") or "") for op in operations if isinstance(op, dict))
    data, _, _ = apply(cv, [op for op in operations if isinstance(op, dict) and op.get("op") in ALLOWED],
                       Source(cv_text(cv) + "\n" + said))
    return data


__all__ = ["review", "accept"]
