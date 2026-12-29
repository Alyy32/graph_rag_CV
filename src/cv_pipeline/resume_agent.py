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

The reserve: what the student has done that is NOT in this CV -- the projects
and experiences of their other CVs, their public GitHub repositories. Asked for
a "CV orienté développement", the model looks there, brings in the relevant
items (add_item) and drops the less relevant ones to stay on one page. A
reserve item is the student's own material, so it is copied as it is; only
the lines the model rewrites for it are checked.
"""
from __future__ import annotations

import copy
import re

from src.cv_pipeline.resume import ITEM_DEFAULTS, SPACING_CHOICES, normalize
from src.cv_pipeline.resume_import import (QUERY, SAME_PROJECT, Source, _ask_json, _duplicate,
                                           _project_text)

SECTIONS = ("experience", "projects", "education", "extras", "skills", "links")
PATH = re.compile(r"^(?:header\.(full_name|title|specialty|location|phone|email|objective|mobility)"
                  r"|header\.links\[(\d+)\]\.(label|url)"
                  r"|(experience|projects|education|extras|skills)\[(\d+)\]\.(\w+))$")
# personal facts: only exactly what the student wrote (in the CV or the chat)
EXACT = {"full_name", "location", "phone", "email", "url", "school", "organization"}
# most entries per section that still fit one page
MOST = {"experience": 4, "projects": 5, "education": 3, "extras": 5}
# labels of the layout, not facts about the student
FREE = {"category", "label"}
# titles the model words from what the student said ("un stage, je faisais les vidanges" ->
# "Stagiaire mécanicien"): only their numbers and proper names must come from the student
WORDED = {"role", "degree", "title", "project"}
HEADER_FIELDS = ("title", "specialty", "objective", "mobility")

SYSTEM = """Tu es l'assistant CV d'une plateforme d'orientation. L'étudiant te dit comment orienter
son CV (vers un métier, une entreprise, un style). Tu proposes des MODIFICATIONS, tu ne réécris
pas tout le CV.

Ce que tu peux faire :
- reformuler, raccourcir ou réordonner des lignes pour mettre en avant ce qui sert le métier visé ;
- mettre en gras (**mot**) 1 à 3 mots-clés par ligne ;
- changer le titre, la spécialité, le profil, l'objectif ;
- réordonner ou retirer des expériences, projets, compétences ;
- ajouter une compétence SEULEMENT si elle est déjà dans le CV, dans la RÉSERVE, ou si l'étudiant vient de dire qu'il l'a ;
- puiser dans la RÉSERVE (ce que l'étudiant a fait ailleurs : ses autres CV, ses dépôts GitHub) : quand il
  demande d'orienter le CV vers un domaine (développement, data, IA...), cherche-y les projets et expériences
  de ce domaine, ajoute-les avec add_item, et retire du CV ce qui sert moins ce domaine pour tenir sur une page.

Ce que tu ne fais JAMAIS : inventer une expérience, un chiffre, un outil, une entreprise, un diplôme
ou une compétence. Les compétences « manquantes » du graphe ne vont PAS dans le CV : pose une question
à l'étudiant (« As-tu déjà fait X ? Si oui, où ? »).

Format du CV : une page, 4 expériences et 5 projets au plus (retire avant d'ajouter), 3 lignes au plus par expérience, 2 par projet, une ligne ≤ 130 caractères,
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
- set_field {path, value}   n'importe quel champ : "header.full_name|location|phone|email",
  "header.links[0].label|url", "experience[1].role|project|organization|place|dates",
  "projects[0].title|tag|dates", "education[0].school|degree|dates|details",
  "extras[0].label|text", "skills[0].category"
- new_item {section: experience|projects|education|extras, fields: {...}, to}
  (un élément que l'étudiant vient de décrire dans la conversation ; "bullets" : liste de lignes)
- add_link {label, url}     (lien donné par l'étudiant : GitHub, LinkedIn, portfolio...)
- set_spacing {value: auto|aeree|normale|serree|tres_serree}   (espacement de la mise en page ;
  le CV reste toujours sur une page)
remove_item et move_item acceptent aussi la section "links".
- add_item {from: "R1", to, lines: ["ligne", ...]}   (copie un élément de la RÉSERVE à la position `to` ;
  `lines` facultatif : 1 à 3 lignes reformulées à partir de ce que la réserve en dit)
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
            "category": STR, "value": STR, "from": STR, "lines": {"type": "array", "items": STR},
            "path": STR, "label": STR, "url": STR, "fields": {"type": "object"}},
            "required": ["op"]}},
        "questions": {"type": "array", "items": STR},
    },
    "required": ["message", "operations"],
}


# ---------------------------------------------------------------- the CV as text
def cv_text(cv: dict) -> str:
    """Everything the CV says, flat: the source new text is checked against."""
    r, parts = normalize(cv), []
    h = r["header"]
    parts += [h[k] for k in ("full_name", "title", "specialty", "location", "phone", "email",
                             "objective", "mobility") if h[k]]
    parts += [f"{link['label']} {link['url']}" for link in h["links"]]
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
    h = r["header"]
    lines = [f"EN-TÊTE : nom « {h['full_name']} », titre « {h['title']} », spécialité « {h['specialty']} », "
             f"ville « {h['location']} », téléphone {'renseigné' if h['phone'] else 'vide'}, "
             f"e-mail {'renseigné' if h['email'] else 'vide'}, objectif « {h['objective']} », "
             f"mobilité « {h['mobility']} », photo {'oui' if h.get('photo') else 'non'}",
             "LIENS :"]
    lines += [f"  links[{i}] {link['label']} -> {link['url']}" for i, link in enumerate(h["links"])]
    lines += [f"ESPACEMENT : {r['layout']['spacing']}", f"PROFIL : {r['profile']}", "COMPÉTENCES :"]
    lines += [f"  skills[{i}] {s['category']} : {s['items']}" for i, s in enumerate(r["skills"])]
    lines.append("EXPÉRIENCE :")
    for i, e in enumerate(r["experience"]):
        lines.append(f"  experience[{i}] {e['role']} – {e['project']} | {e['organization']} | {e['place']} | {e['dates']}")
        lines += [f"    line {j}: {b}" for j, b in enumerate(e["bullets"])]
    lines.append(f"PROJETS (titre de section : {r['projects_title']}) :")
    for i, p in enumerate(r["projects"]):
        lines.append(f"  projects[{i}] {p['title']} – {p['tag']} | {p['dates']}")
        lines += [f"    line {j}: {b}" for j, b in enumerate(p["bullets"])]
    lines.append("FORMATION :")
    lines += [f"  education[{i}] {e['school']} – {e['degree']} | {e['dates']} | {e['details']}"
              for i, e in enumerate(r["education"])]
    lines.append("AUTRES :")
    lines += [f"  extras[{i}] {x['label']} : {x['text']}" for i, x in enumerate(r["extras"])]
    return "\n".join(lines)


# ------------------------------------------------------------------ reserve
RESERVE_SIZE = 14


def _twin(section: str, item: dict, items: list, encoder=None) -> bool:
    """Is `item` already among `items` (same entry, maybe in another language)?"""
    if any(_duplicate(section, x, item) for x in items):
        return True
    if section != "projects" or encoder is None or not items:
        return False
    vectors = encoder.encode([QUERY + _project_text(x) for x in [item, *items]],
                             normalize_embeddings=True, convert_to_numpy=True)
    return float((vectors[1:] @ vectors[0]).max()) >= SAME_PROJECT


def _repo_years(repo: dict) -> str:
    a, b = (repo.get("created_at") or "")[:4], (repo.get("pushed_at") or "")[:4]
    return f"{a} – {b}" if a and b and a != b else a


def reserve(cv: dict, others: list | None = None, repos: list | None = None, encoder=None) -> list[dict]:
    """What the student has done outside this CV, each item once.

    others -- [(title, data)] of the student's other CVs;
    repos  -- their public GitHub repositories (API fields, plus "readme": text).
    Returns [{id, section, item, origin, about}]: `item` is ready to go in the CV,
    `about` is what the source says of it (the text new lines are checked against)."""
    current = normalize(cv)
    seen = {"experience": list(current["experience"]), "projects": list(current["projects"])}
    out = []

    def keep(section, item, origin, about):
        if len(out) >= RESERVE_SIZE or _twin(section, item, seen[section], encoder):
            return
        seen[section].append(item)
        out.append({"id": f"R{len(out) + 1}", "section": section, "item": item, "origin": origin, "about": about})

    for title, data in others or []:
        other = normalize(data)
        for section in ("experience", "projects"):
            for item in other[section]:
                keep(section, item, f"ton CV « {title} »", " ".join(item["bullets"]).replace("**", ""))
    for repo in repos or []:
        if repo.get("fork") or repo.get("archived"):
            continue
        description = (repo.get("description") or "").strip()
        item = normalize({"projects": [{
            "title": re.sub(r"[-_]+", " ", repo.get("name") or "").strip().capitalize(),
            "tag": repo.get("language") or "", "dates": _repo_years(repo),
            "bullets": [description] if 0 < len(description) <= 130 else []}]})["projects"]
        if item:
            about = " ".join(x for x in (description, " ".join(repo.get("topics") or []),
                                         (repo.get("readme") or "")[:900]) if x)
            keep("projects", item[0], "ton GitHub", about)
    return out


def _reserve_part(items: list | None) -> str:
    if not items:
        return ""
    lines = ["\nRÉSERVE (fait par l'étudiant, absent de ce CV ; à ajouter avec add_item si utile) :"]
    for r in items:
        x = r["item"]
        head = (f"{x['role']} – {x['organization']}" if r["section"] == "experience" else f"{x['title']} – {x['tag']}")
        lines.append(f"  {r['id']} [{r['section']}, {r['origin']}] {head} | {x['dates']}")
        lines += [f"    · {b}" for b in x["bullets"]]
        if r["about"] and r["about"] not in " ".join(x["bullets"]):
            lines.append(f"    ce qu'en dit la source : {r['about'][:400]}")
    return "\n".join(lines)


BUILD_FROM_TALK = """
LE CV EST (PRESQUE) VIDE : l'étudiant le construit en te parlant, sans fichier. Construis-le avec ce qu'il dit :
new_item pour chaque expérience, stage, job, formation ou projet qu'il raconte (dates, lieu, entreprise, ce qu'il
y faisait en lignes courtes), set_profile pour 2 lignes de profil, add_skill pour les savoir-faire qu'il nomme,
set_header pour le titre et ce qu'il cherche. Il n'est peut-être pas à l'aise avec l'informatique : écris simple,
et pose 1 ou 2 questions courtes à la fois pour compléter (« En quelle année ? », « Dans quelle ville ? »,
« Quel diplôme prépares-tu ? », « Qu'est-ce que tu faisais concrètement ? »). N'invente aucune date ni aucun nom."""


def _is_empty(cv: dict) -> bool:
    r = normalize(cv)
    return not (r["experience"] or r["projects"] or r["education"] or r["profile"])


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
    names = {"experience": "role", "projects": "title", "education": "school", "extras": "label",
             "skills": "category", "links": "label"}
    cv = {**cv, "links": cv["header"]["links"]}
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
        "set_field": f"{op.get('path', '')} : « {op.get('value', '')} »",
        "new_item": f"Nouvel élément dans {section} : « {op.get('_title', '')} »",
        "add_link": f"Lien ajouté : {op.get('label', '')}",
        "set_spacing": f"Espacement : {op.get('value', '')}",
        "add_item": f"Ajouté depuis la réserve : « {op.get('_title', op.get('from', ''))} »",
    }.get(kind, kind or "?")


def apply(cv: dict, operations: list, source: Source, reserve_items: list | None = None) -> tuple[dict, list, list]:
    """Apply the operations that are valid and supported; return (cv, applied, rejected).
    Indexes refer to the CV before any operation, so removals and moves are done
    last, from the highest index down."""
    before = normalize(cv)
    out = copy.deepcopy(before)
    applied, rejected, structural = [], [], []
    pool = {r["id"]: r for r in reserve_items or []}
    added = []                                         # (section, to, item), inserted last

    def refuse(op, why):
        rejected.append({"operation": _describe(op, before), "why": why, "value": op.get("value", "")})

    def checked(op, value, share=0.5):
        if not isinstance(value, str) or not value.strip():
            refuse(op, "texte vide")
            return False
        if not source.supported(value, share):
            refuse(op, "absent de ton CV, de tes documents et de ce que tu as dit")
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
        if kind == "set_field":
            found = PATH.match(str(op.get("path") or "").strip())
            if not found or not isinstance(value, str):
                refuse(op, "champ inconnu")
                continue
            head, link_i, link_key, section_name, item_i, key = found.groups()
            if head:
                target, key = out["header"], head
            elif link_key:
                links = out["header"]["links"]
                target = links[int(link_i)] if int(link_i) < len(links) else None
                key = link_key
            else:
                rows = out[section_name]
                target = rows[int(item_i)] if int(item_i) < len(rows) else None
                if key not in ITEM_DEFAULTS[section_name] or key == "bullets":
                    target = None
            if target is None:
                refuse(op, "champ inexistant (pour les lignes, utilise set_line)")
                continue
            value = value.strip()
            ok = (not value) if not value else (
                len(value) <= 40 if key in FREE else
                source.mentions(value) if key in EXACT or key == "tag" else
                source.supported(value, 0.0 if key in WORDED else 0.5))
            if value and not ok:
                refuse(op, "absent de ton CV, de tes documents et de ce que tu as dit" if key not in FREE else "libellé trop long")
                continue
            target[key] = value
            applied.append(_describe(op, before))
            continue
        if kind == "new_item":
            section, fields = op.get("section"), op.get("fields")
            if section not in ("experience", "projects", "education", "extras") or not isinstance(fields, dict):
                refuse(op, "élément mal formé")
                continue
            item = dict(ITEM_DEFAULTS[section])
            bad = []
            for key in item:
                given = fields.get(key)
                if key == "bullets":
                    lines = [x for x in (given or []) if isinstance(x, str) and x.strip()][:3]
                    item[key] = [x for x in lines if source.supported(x, 0.6)]
                    bad += [x for x in lines if x not in item[key]]
                elif isinstance(given, str) and given.strip():
                    given = given.strip()
                    if key in FREE or (source.mentions(given) if key in EXACT or key == "tag"
                                       else source.supported(given, 0.0 if key in WORDED else 0.5)):
                        item[key] = given
                    else:
                        bad.append(given)
            op["_title"] = item.get("title") or item.get("role") or item.get("school") or item.get("label") or ""
            main = {"experience": "role", "projects": "title", "education": "school", "extras": "text"}[section]
            if not item[main]:
                refuse(op, "absent de ton CV, de tes documents et de ce que tu as dit")
                continue
            for x in bad:
                rejected.append({"operation": f"Champ de « {op['_title']} »", "value": x,
                                 "why": "absent de ton CV, de tes documents et de ce que tu as dit"})
            added.append((section, op.get("to"), item))
            applied.append(_describe(op, before))
            continue
        if kind == "add_link":
            label, url = str(op.get("label") or "").strip(), str(op.get("url") or "").strip()
            if not label or not re.match(r"^https?://\S+$", url) or len(out["header"]["links"]) >= 4:
                refuse(op, "lien mal formé (ou déjà 4 liens)")
            elif not source.mentions(url):
                refuse(op, "adresse que tu n'as pas donnée")
            else:
                out["header"]["links"].append({"label": label, "url": url})
                applied.append(_describe(op, before))
            continue
        if kind == "set_spacing":
            if value in SPACING_CHOICES:
                out["layout"]["spacing"] = value
                applied.append(_describe(op, before))
            else:
                refuse(op, "espacement inconnu")
            continue
        if kind == "add_item":
            found = pool.pop(str(op.get("from") or "").strip(), None)
            if found is None:
                refuse(op, "élément absent de la réserve (ou déjà ajouté)")
                continue
            item = copy.deepcopy(found["item"])
            op["_title"] = item.get("title") or item.get("role")
            most = 3 if found["section"] == "experience" else 2
            lines = [x for x in (op.get("lines") or []) if isinstance(x, str) and x.strip()][:most]
            local = Source(source.text + "\n" + found["about"] + "\n" + " ".join(item["bullets"]), source.encoder)
            good = [x for x in lines if local.supported(x, 0.6)]
            for bad in (x for x in lines if x not in good):
                rejected.append({"operation": f"Ligne pour « {op['_title']} »", "value": bad,
                                 "why": "absent de ce que la source dit de ce projet"})
            if good:
                item["bullets"] = good
            added.append((found["section"], op.get("to"), item))
            applied.append(_describe(op, before) + f" ({found['origin']})")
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
                refuse(op, f"ajouterait {', '.join(extra)}, absent de ton CV, de tes documents et de ce que tu as dit")
            elif new:
                out["skills"][i]["items"] = ", ".join(new)
                applied.append(_describe(op, before))
        elif kind == "add_skill" and isinstance(value, str) and value.strip():
            # several skills in one value ("Vidange, pneumatiques, freinage"): each is checked
            # on its own, so one the student did not say does not drop the others
            items = [x.strip() for x in re.split(r"[,;/]| et ", value) if x.strip()]
            kept = [x for x in items if source.mentions(x)]
            for x in items:
                if x not in kept:
                    rejected.append({"operation": f"Compétence : {x}", "value": x,
                                     "why": "compétence absente de ton CV et de ce que tu as dit"})
            if not kept:
                continue
            category = (op.get("category") or "Autres compétences").strip()
            same = next((s for s in out["skills"] if s["category"].lower() == category.lower()), None)
            if same is None:
                same = {"category": category, "items": ""}
                out["skills"].append(same)
            for x in kept:
                if x.lower() not in same["items"].lower():
                    same["items"] = f"{same['items']}, {x}" if same["items"] else x
            applied.append(f"Compétence(s) ajoutée(s) : {', '.join(kept)} ({category})")
        else:
            refuse(op, "opération inconnue ou mal formée")

    # removals and moves, by the original indexes
    removals = sorted((op for op in structural if op.get("op") in ("remove_item", "remove_line")),
                      key=lambda op: (op.get("index", -1), op.get("line", -1)), reverse=True)
    out["links"] = out["header"]["links"]
    before["links"] = before["header"]["links"]
    done = set()
    for op in removals:
        section, i, line = op.get("section"), op.get("index"), op.get("line")
        key = (op["op"], section, i, line if op["op"] == "remove_line" else None)
        if key in done:                                  # the same removal asked twice: once
            continue
        done.add(key)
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
            name = {"experience": "role", "projects": "title", "education": "school", "extras": "label",
                    "skills": "category", "links": "label"}[section]
            current = next((k for k, x in enumerate(out[section]) if x == item), None)
            if current is None:                          # edited by another operation: find it by name
                current = next((k for k, x in enumerate(out[section]) if x.get(name) == item.get(name)), None)
            if current is not None:
                moved = out[section].pop(current)
                out[section].insert(max(0, min(to, len(out[section]))), moved)
                applied.append(_describe(op, before))
                continue
        refuse(op, "déplacement impossible")
    out.pop("links", None)
    before.pop("links", None)
    for section, to, item in added:
        if len(out[section]) >= MOST[section]:
            rejected.append({"operation": f"Ajout de « {item.get('title') or item.get('role') or item.get('school') or ''} »",
                             "value": "", "why": f"le CV a déjà {MOST[section]} éléments dans cette section : "
                                                 "il ne tiendrait plus sur une page (retire d'abord quelque chose)"})
            continue
        to = to if isinstance(to, int) else len(out[section])
        out[section].insert(max(0, min(to, len(out[section]))), item)
    return normalize(out), applied, rejected


# -------------------------------------------------------------------- chat
def propose(cv: dict, history: list[dict], reasoner, graph: dict | None = None,
            target_job: str = "", encoder=None, reserve_items: list | None = None,
            files: list | None = None) -> dict:
    """One turn: the student's last message (in `history`) -> a proposal.

    Returns {message, questions, applied, rejected, data}: `data` is the CV with
    the accepted operations applied; nothing is saved until the student accepts."""
    said = "\n".join(m.get("content", "") for m in history if m.get("role") == "user")
    source = Source("\n".join([cv_text(cv), said, target_job, (graph or {}).get("occupation", "")]), encoder)
    conversation = "\n".join(f"{'Étudiant' if m.get('role') == 'user' else 'Assistant'} : {m.get('content', '')}"
                             for m in history[-8:])
    # skills of the reserve are the student's own: they may be listed once their item is in
    reserve_text = "\n".join(f"{r['item'].get('title') or r['item'].get('role')} {r['item'].get('tag', '')} "
                              f"{' '.join(r['item']['bullets'])} {r['about']}" for r in reserve_items or [])
    # the files the student attached (photo, slides, report...) are their own words too
    attached = "\n\n".join(f"[{f.get('name', 'fichier')}]\n{f.get('text', '')}" for f in files or [] if f.get("text"))
    source = Source(source.text + "\n" + reserve_text + "\n" + attached, encoder)
    user = (f"CV ACTUEL :\n{_for_model(cv)}{_graph_part(graph)}{_reserve_part(reserve_items)}"
            f"{_files_part(attached)}"
            f"{BUILD_FROM_TALK if _is_empty(cv) else ''}\n\nCONVERSATION :\n{conversation}")
    reply = _ask_json(reasoner, SYSTEM, user, SCHEMA)
    if not isinstance(reply, dict):
        raise ValueError("Le modèle n'a pas renvoyé de proposition lisible ; reformule ta demande.")
    data, applied, rejected = apply(cv, reply.get("operations") or [], source, reserve_items)
    if rejected and not applied:                   # everything refused: one more try, told why; same checks
        again = _ask_json(reasoner, SYSTEM, user + RETRY + "\n".join(f"- {r['operation']} : {r['value']} ({r['why']})" for r in rejected), SCHEMA)
        if isinstance(again, dict):
            retried = apply(cv, again.get("operations") or [], source, reserve_items)
            if retried[1]:
                reply, (data, applied, rejected) = again, retried
    questions = [q for q in (reply.get("questions") or []) if isinstance(q, str) and q.strip()][:4]
    return {"message": str(reply.get("message") or "").strip(), "questions": questions,
            "applied": applied, "rejected": rejected, "data": data}


RETRY = ("\n\nTA PROPOSITION PRÉCÉDENTE A ÉTÉ REFUSÉE par la vérification : elle contient des mots ou des faits absents du "
         "CV et de la conversation. Refais-la en reprenant UNIQUEMENT les mots et les faits du CV, sans adjectif ni niveau "
         "de maîtrise ajouté :\n")


def _files_part(attached: str, limit: int = 12_000) -> str:
    """The files the student attached, read as text: facts the CV may take from."""
    if not attached.strip():
        return ""
    return ("\n\nDOCUMENTS FOURNIS PAR L'ÉTUDIANT (photos, présentations, rapports… lus en texte ; "
            "ce sont ses propres documents : tu peux en reprendre les faits, sans rien y ajouter ; "
            "pour les mettre dans le CV, utilise new_item, add_line, set_line ou set_field — jamais add_item, "
            "qui ne sert qu'à la RÉSERVE ; reprends leurs mots, leurs chiffres et leurs noms tels quels ; "
            "une certification ou une langue va dans extras) :\n"
            + attached[:limit])


__all__ = ["propose", "apply", "reserve", "cv_text", "SYSTEM"]
