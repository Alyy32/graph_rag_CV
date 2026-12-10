"""The CV chat: the student says how to orient their CV, the model proposes edits.

The model never rewrites the CV freely. It answers with a short message, a list
of *operations* from a closed set (rewrite a line, reorder, remove, add a skill,
change the title...) and questions for the student. Every operation is applied
by code, and every piece of new text is checked against what the student
actually has: their CV as it stands plus what they said in this conversation.

GraphRAG, here: when the student names a target job, the ESCO graph gives that
job's essential skills -- the ones the CV covers, the ones deduced from it, the
ones missing. The model may *emphasise* covered skills and *ask* about missing
ones; it may not add a missing skill until the student says they have it.
"""
from __future__ import annotations

import copy

from src.cv_pipeline.resume import normalize
from src.cv_pipeline.resume_import import Source, _ask_json

SECTIONS = ("experience", "projects", "education", "extras", "skills")
HEADER_FIELDS = ("title", "specialty", "objective", "mobility")

SYSTEM = """Tu es l'assistant CV d'une plateforme d'orientation. L'étudiant te dit comment orienter
son CV (vers un métier, une entreprise, un style). Tu proposes des MODIFICATIONS, tu ne réécris
pas tout le CV.

Ce que tu peux faire :
- reformuler, raccourcir ou réordonner des lignes pour mettre en avant ce qui sert le métier visé ;
- mettre en gras (**mot**) 1 à 3 mots-clés par ligne ;
- changer le titre, la spécialité, le profil, l'objectif ;
- réordonner ou retirer des expériences, projets, compétences ;
- ajouter une compétence SEULEMENT si elle est déjà dans le CV ou si l'étudiant vient de dire qu'il l'a.

Ce que tu ne fais JAMAIS : inventer une expérience, un chiffre, un outil, une entreprise, un diplôme
ou une compétence. Les compétences « manquantes » du graphe ne vont PAS dans le CV : pose une question
à l'étudiant (« As-tu déjà fait X ? Si oui, où ? »).

Format du CV : une page, 3 lignes au plus par expérience, 2 par projet, une ligne ≤ 130 caractères,
5 catégories de compétences au plus.

Opérations possibles (champ "op") :
- set_header {field: title|specialty|objective|mobility, value}
- set_profile {value}
- set_line {section: experience|projects, index, line, value}      (remplace une ligne)
- add_line {section: experience|projects, index, value}
- remove_line {section: experience|projects, index, line}
- move_item {section: experience|projects|education|extras|skills, index, to}
- remove_item {section: experience|projects|education|extras|skills, index}
- set_skills {index, value}            (remplace la liste d'une catégorie, virgules)
- add_skill {category, value}           (ajoute une compétence, catégorie existante ou nouvelle)
- set_projects_title {value}
Les index commencent à 0 et désignent l'état du CV AVANT tes modifications.

Réponds en JSON : {"message": "ce que tu proposes et pourquoi, 2-4 phrases, en français, tutoiement",
"operations": [...], "questions": ["question courte à l'étudiant", ...]}"""

STR, INT = {"type": "string"}, {"type": "integer"}
SCHEMA = {
    "type": "object",
    "properties": {
        "message": STR,
        "operations": {"type": "array", "items": {"type": "object", "properties": {
            "op": STR, "section": STR, "field": STR, "index": INT, "line": INT, "to": INT,
            "category": STR, "value": STR}, "required": ["op"]}},
        "questions": {"type": "array", "items": STR},
    },
    "required": ["message", "operations"],
}


# ---------------------------------------------------------------- the CV as text
def cv_text(cv: dict) -> str:
    """Everything the CV says, flat: the source new text is checked against."""
    r, parts = normalize(cv), []
    h = r["header"]
    parts += [h[k] for k in ("full_name", "title", "specialty", "location", "objective", "mobility") if h[k]]
    parts += [link["label"] for link in h["links"]]
    parts.append(r["profile"])
    parts += [f"{s['category']} : {s['items']}" for s in r["skills"]]
    for e in r["experience"]:
        parts.append(" ".join(x for x in (e["role"], e["project"], e["organization"], e["place"], e["dates"]) if x))
        parts += e["bullets"]
    for p in r["projects"]:
        parts.append(" ".join(x for x in (p["title"], p["tag"], p["dates"]) if x))
        parts += p["bullets"]
    for e in r["education"]:
        parts.append(" ".join(x for x in (e["school"], e["degree"], e["dates"], e["details"]) if x))
    parts += [f"{x['label']} : {x['text']}" for x in r["extras"]]
    return "\n".join(p.replace("**", "") for p in parts if p)


def _for_model(cv: dict) -> str:
    """The CV with the indexes the operations refer to."""
    r = normalize(cv)
    lines = [f"EN-TÊTE : titre « {r['header']['title']} », spécialité « {r['header']['specialty']} », "
             f"objectif « {r['header']['objective']} », mobilité « {r['header']['mobility']} »",
             f"PROFIL : {r['profile']}", "COMPÉTENCES :"]
    lines += [f"  skills[{i}] {s['category']} : {s['items']}" for i, s in enumerate(r["skills"])]
    lines.append("EXPÉRIENCE :")
    for i, e in enumerate(r["experience"]):
        lines.append(f"  experience[{i}] {e['role']} – {e['project']} | {e['organization']} | {e['dates']}")
        lines += [f"    line {j}: {b}" for j, b in enumerate(e["bullets"])]
    lines.append(f"PROJETS (titre de section : {r['projects_title']}) :")
    for i, p in enumerate(r["projects"]):
        lines.append(f"  projects[{i}] {p['title']} – {p['tag']} | {p['dates']}")
        lines += [f"    line {j}: {b}" for j, b in enumerate(p["bullets"])]
    lines.append("FORMATION :")
    lines += [f"  education[{i}] {e['school']} – {e['degree']} | {e['dates']}" for i, e in enumerate(r["education"])]
    lines.append("AUTRES :")
    lines += [f"  extras[{i}] {x['label']} : {x['text']}" for i, x in enumerate(r["extras"])]
    return "\n".join(lines)


def _graph_part(graph: dict | None) -> str:
    if not graph:
        return ""
    out = [f"\nMÉTIER VISÉ (graphe ESCO) : {graph['occupation']}"]
    if graph.get("covered"):
        out.append("Compétences essentielles que le CV couvre (à mettre en avant) : " + ", ".join(graph["covered"][:15]))
    if graph.get("deduced"):
        out.append("Compétences démontrées par le CV sans être nommées : " + ", ".join(graph["deduced"][:10]))
    if graph.get("missing"):
        out.append("Compétences essentielles MANQUANTES (ne pas ajouter ; poser une question) : "
                   + ", ".join(graph["missing"][:12]))
    return "\n".join(out)


# ------------------------------------------------------------------- apply
def _describe(op: dict, cv: dict) -> str:
    kind, section, i = op.get("op"), op.get("section", ""), op.get("index")
    names = {"experience": "role", "projects": "title", "education": "school", "extras": "label", "skills": "category"}
    item = ""
    if section in names and isinstance(i, int) and 0 <= i < len(cv[section]):
        item = f"« {cv[section][i][names[section]]} »"
    return {
        "set_header": f"En-tête, {op.get('field')} : « {op.get('value', '')} »",
        "set_profile": "Nouveau profil",
        "set_line": f"{item}, ligne {(op.get('line') or 0) + 1} reformulée",
        "add_line": f"{item} : ligne ajoutée",
        "remove_line": f"{item} : ligne {(op.get('line') or 0) + 1} retirée",
        "move_item": f"{item} déplacé en position {(op.get('to') or 0) + 1}",
        "remove_item": f"{item} retiré du CV",
        "set_skills": f"Compétences {item} réordonnées",
        "add_skill": f"Compétence ajoutée : {op.get('value', '')} ({op.get('category', '')})",
        "set_projects_title": f"Titre de la section projets : « {op.get('value', '')} »",
    }.get(kind, kind or "?")


def apply(cv: dict, operations: list, source: Source) -> tuple[dict, list, list]:
    """Apply the operations that are valid and supported; return (cv, applied, rejected).
    Indexes refer to the CV before any operation, so removals and moves are done
    last, from the highest index down."""
    before = normalize(cv)
    out = copy.deepcopy(before)
    applied, rejected, structural = [], [], []

    def refuse(op, why):
        rejected.append({"operation": _describe(op, before), "why": why, "value": op.get("value", "")})

    def checked(op, value, share=0.5):
        if not isinstance(value, str) or not value.strip():
            refuse(op, "texte vide")
            return False
        if not source.supported(value, share):
            refuse(op, "absent de ton CV et de ce que tu as dit")
            return False
        return True

    for op in operations if isinstance(operations, list) else []:
        if not isinstance(op, dict):
            continue
        kind, section, i, line = op.get("op"), op.get("section"), op.get("index"), op.get("line")
        value = op.get("value")
        if kind in ("move_item", "remove_item", "remove_line"):
            structural.append(op)
            continue
        if kind == "set_header" and op.get("field") in HEADER_FIELDS:
            if checked(op, value):
                out["header"][op["field"]] = value
                applied.append(_describe(op, before))
        elif kind == "set_profile":
            if checked(op, value):
                out["profile"] = value
                applied.append(_describe(op, before))
        elif kind == "set_projects_title":
            if isinstance(value, str) and 0 < len(value) <= 40:
                out["projects_title"] = value
                applied.append(_describe(op, before))
        elif kind in ("set_line", "add_line") and section in ("experience", "projects") \
                and isinstance(i, int) and 0 <= i < len(out[section]):
            bullets = out[section][i]["bullets"]
            if kind == "set_line" and not (isinstance(line, int) and 0 <= line < len(bullets)):
                refuse(op, "ligne inexistante")
            elif checked(op, value, 0.6):
                if kind == "set_line":
                    bullets[line] = value
                else:
                    bullets.append(value)
                applied.append(_describe(op, before))
        elif kind == "set_skills" and isinstance(i, int) and 0 <= i < len(out["skills"]):
            old = {x.strip().lower().replace("**", "") for x in before["skills"][i]["items"].split(",")}
            new = [x.strip() for x in str(value or "").split(",") if x.strip()]
            extra = [x for x in new if x.lower().replace("**", "") not in old and not source.mentions(x)]
            if extra:
                refuse(op, f"ajouterait {', '.join(extra)}, absent de ton CV et de ce que tu as dit")
            elif new:
                out["skills"][i]["items"] = ", ".join(new)
                applied.append(_describe(op, before))
        elif kind == "add_skill" and isinstance(value, str) and value.strip():
            if not source.mentions(value):
                refuse(op, "compétence absente de ton CV et de ce que tu as dit")
                continue
            category = (op.get("category") or "Autres compétences").strip()
            same = next((s for s in out["skills"] if s["category"].lower() == category.lower()), None)
            if same is None:
                out["skills"].append({"category": category, "items": value.strip()})
            elif value.strip().lower() not in same["items"].lower():
                same["items"] += f", {value.strip()}"
            applied.append(_describe(op, before))
        else:
            refuse(op, "opération inconnue ou mal formée")

    # removals and moves, by the original indexes
    removals = sorted((op for op in structural if op.get("op") in ("remove_item", "remove_line")),
                      key=lambda op: (op.get("index", -1), op.get("line", -1)), reverse=True)
    for op in removals:
        section, i, line = op.get("section"), op.get("index"), op.get("line")
        if section not in SECTIONS or not isinstance(i, int) or not 0 <= i < len(out[section]):
            refuse(op, "élément inexistant")
        elif op["op"] == "remove_item":
            out[section].pop(i)
            applied.append(_describe(op, before))
        elif section in ("experience", "projects") and isinstance(line, int) \
                and 0 <= line < len(out[section][i]["bullets"]):
            out[section][i]["bullets"].pop(line)
            applied.append(_describe(op, before))
        else:
            refuse(op, "ligne inexistante")
    for op in (op for op in structural if op.get("op") == "move_item"):
        section, i, to = op.get("section"), op.get("index"), op.get("to")
        if section in SECTIONS and isinstance(i, int) and isinstance(to, int) and 0 <= i < len(before[section]):
            item = before[section][i]
            current = next((k for k, x in enumerate(out[section]) if x == item or x.get("role", x.get("title"))
                            == item.get("role", item.get("title"))), None)
            if current is not None:
                moved = out[section].pop(current)
                out[section].insert(max(0, min(to, len(out[section]))), moved)
                applied.append(_describe(op, before))
                continue
        refuse(op, "déplacement impossible")
    return normalize(out), applied, rejected


# -------------------------------------------------------------------- chat
def propose(cv: dict, history: list[dict], reasoner, graph: dict | None = None,
            target_job: str = "", encoder=None) -> dict:
    """One turn: the student's last message (in `history`) -> a proposal.

    Returns {message, questions, applied, rejected, data}: `data` is the CV with
    the accepted operations applied; nothing is saved until the student accepts."""
    said = "\n".join(m.get("content", "") for m in history if m.get("role") == "user")
    source = Source("\n".join([cv_text(cv), said, target_job, (graph or {}).get("occupation", "")]), encoder)
    conversation = "\n".join(f"{'Étudiant' if m.get('role') == 'user' else 'Assistant'} : {m.get('content', '')}"
                             for m in history[-8:])
    user = f"CV ACTUEL :\n{_for_model(cv)}{_graph_part(graph)}\n\nCONVERSATION :\n{conversation}"
    reply = _ask_json(reasoner, SYSTEM, user, SCHEMA)
    if not isinstance(reply, dict):
        raise ValueError("Le modèle n'a pas renvoyé de proposition lisible ; reformule ta demande.")
    data, applied, rejected = apply(cv, reply.get("operations") or [], source)
    questions = [q for q in (reply.get("questions") or []) if isinstance(q, str) and q.strip()][:4]
    return {"message": str(reply.get("message") or "").strip(), "questions": questions,
            "applied": applied, "rejected": rejected, "data": data}


__all__ = ["propose", "apply", "cv_text", "SYSTEM"]
