"""A student's CV as data, in one recommended format, rendered to PDF.

The CV is kept as structured data (header, profile, skills, experience,
projects, education, extras), never as free layout. Three pieces act on it:

  * normalize()  -- tidies the text (spaces, dashes, month names, bullets), so
                    every CV written on the platform looks the same;
  * check()      -- the format controller: the rules of the recommended format
                    (one page, 2-3 bullets, short lines...), each broken rule
                    reported with where it is;
  * render_pdf() -- the Typst template, the only place where layout lives.

Whatever edits the data later (the student's form, an import, the language
model), it cannot change the layout: it can only fill the fields, and the
controller says when a field breaks a rule. **bold** in a field is the one
markup allowed, for key words.
"""
from __future__ import annotations

import copy
import json
import re

# The sections of the recommended format, in the order they are printed.
SECTIONS = ("profile", "skills", "experience", "projects", "education", "extras")
# Labels the extras section may use (certifications, languages...).
EXTRA_LABELS = ("Certification", "Certifications", "Langues", "Engagement", "Bénévolat",
                "Centres d'intérêt", "Permis", "Distinctions", "Publications")

LIMITS = {
    "profile_chars": 330,        # two to three lines
    "bullet_chars": 135,         # one line, at most a little more
    "experience_bullets": 3,
    "project_bullets": 2,
    "skill_categories": 5,
    "skill_items": 10,
    "bold_per_line": 4,
    "pages": 1,
}

EMPTY = {
    "header": {"full_name": "", "title": "", "specialty": "", "location": "", "phone": "",
               "email": "", "links": [], "objective": "", "mobility": ""},
    "profile": "",
    "skills": [],
    "experience": [],
    "projects": [],
    "education": [],
    "extras": [],
    "projects_title": "Projets",
}
ITEM_DEFAULTS = {
    "links": {"label": "", "url": ""},
    "skills": {"category": "", "items": ""},
    "experience": {"role": "", "project": "", "dates": "", "organization": "", "place": "", "bullets": []},
    "projects": {"title": "", "tag": "", "dates": "", "bullets": []},
    "education": {"school": "", "degree": "", "dates": "", "details": ""},
    "extras": {"label": "", "text": ""},
}

# A made-up student, to show the format. No real person's CV lives in the repository.
SAMPLE = {
    "header": {"full_name": "Camille Martin", "title": "Étudiante ingénieure Informatique",
               "specialty": "Data et IA", "location": "Dijon, France", "phone": "06 00 00 00 00",
               "email": "camille.martin@exemple.fr",
               "links": [{"label": "LinkedIn", "url": ""}, {"label": "GitHub : cmartin", "url": ""}],
               "objective": "Stage de 6 mois à partir de février 2027", "mobility": "Mobilité France entière"},
    "profile": "Étudiante en dernière année d'école d'ingénieurs. Expérience en **analyse de données** "
               "et en **développement d'API** ; projet de fin d'études sur la **recherche sémantique**.",
    "skills": [
        {"category": "Données et IA", "items": "**Python**, SQL, Pandas, Scikit-learn, **PyTorch**"},
        {"category": "Développement", "items": "**FastAPI**, Angular, Git, Docker"},
        {"category": "Bases de données", "items": "PostgreSQL, **Neo4j**, MongoDB"},
    ],
    "experience": [
        {"role": "Stagiaire Data", "project": "Tableau de bord des ventes", "dates": "juin – août 2026",
         "organization": "Entreprise Exemple", "place": "Lyon, France",
         "bullets": ["Nettoyage et analyse de **50 000 commandes** avec Pandas.",
                     "Création d'un **tableau de bord** des ventes utilisé par l'équipe commerciale."]},
    ],
    "projects": [
        {"title": "Moteur de recherche de documents", "tag": "NLP", "dates": "oct. 2026 – présent",
         "bullets": ["Recherche sémantique sur **2 000 documents** avec des embeddings multilingues."]},
    ],
    "education": [
        {"school": "École d'ingénieurs Exemple", "degree": "Cycle ingénieur en informatique",
         "dates": "2024 – présent", "details": "Diplôme d'ingénieur prévu en **juillet 2027**"},
    ],
    "extras": [
        {"label": "Langues", "text": "Français (langue maternelle) · Anglais B2"},
        {"label": "Engagement", "text": "Bénévole dans une association d'aide aux devoirs (2025 – 2026)."},
    ],
    "projects_title": "Projets",
}

MONTHS = {
    "janvier": "janv.", "février": "févr.", "fevrier": "févr.", "mars": "mars", "avril": "avr.",
    "mai": "mai", "juin": "juin", "juillet": "juil.", "août": "août", "aout": "août",
    "septembre": "sept.", "octobre": "oct.", "novembre": "nov.", "décembre": "déc.", "decembre": "déc.",
    "janv": "janv.", "fevr": "févr.", "févr": "févr.", "avr": "avr.", "juil": "juil.",
    "sept": "sept.", "oct": "oct.", "nov": "nov.", "déc": "déc.", "dec": "déc.",
}
DATE_PART = (r"(?:(?:janv\.|févr\.|mars|avr\.|mai|juin|juil\.|août|sept\.|oct\.|nov\.|déc\.)"
             r"(?:\s\d{4})?|\d{4})")
DATE_OK = re.compile(rf"^(?:{DATE_PART}(?:\s–\s(?:{DATE_PART}|présent))?|Projet personnel|Projet scolaire)$",
                     re.I)
EMAIL_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


# ------------------------------------------------------------------ tidy
def _text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _dates(value: str) -> str:
    value = _text(value)
    value = re.sub(r"\s*(?:-|–|—|à)\s*", " – ", value) if re.search(r"\d|présent", value, re.I) else value
    value = re.sub(r"\b(aujourd'hui|maintenant|now|present)\b", "présent", value, flags=re.I)

    def month(match):
        word = match.group(0)
        return MONTHS.get(word.lower().rstrip("."), word)
    value = re.sub(r"\b[a-zéèûô]+\.?(?=\s+\d{4}|\s+–)", month, value, flags=re.I)
    return value


def _bullet(value: str) -> str:
    value = _text(value).lstrip("-•*·– ").strip()
    if not value:
        return ""
    if value[0].islower():
        value = value[0].upper() + value[1:]
    if value[-1] not in ".!?:)" and not value.endswith("**"):
        value += "."
    return value


def normalize(resume: dict | None) -> dict:
    """Every field present, text tidied the same way for every CV."""
    resume = resume or {}
    out = copy.deepcopy(EMPTY)
    header = resume.get("header") or {}
    for key in out["header"]:
        if key != "links":
            out["header"][key] = _text(header.get(key))
    out["header"]["links"] = [{"label": _text(link.get("label")), "url": _text(link.get("url"))}
                              for link in (header.get("links") or []) if _text(link.get("label"))][:4]
    out["profile"] = _text(resume.get("profile"))
    out["projects_title"] = _text(resume.get("projects_title")) or "Projets"
    for section in ("skills", "experience", "projects", "education", "extras"):
        rows = []
        for item in resume.get(section) or []:
            row = dict(ITEM_DEFAULTS[section])
            for key in row:
                if key == "bullets":
                    row[key] = [b for b in (_bullet(x) for x in (item.get(key) or [])) if b]
                elif key == "dates":
                    row[key] = _dates(item.get(key))
                else:
                    row[key] = _text(item.get(key))
            if any(v for k, v in row.items() if k != "bullets") or row.get("bullets"):
                rows.append(row)
        out[section] = rows
    return out


# ---------------------------------------------------------- format controller
def _issue(level: str, where: str, message: str) -> dict:
    return {"level": level, "where": where, "message": message}


def _bold_count(text: str) -> int:
    return text.count("**") // 2


def check(resume: dict, pages: int | None = None) -> list[dict]:
    """The rules of the recommended format. 'error' blocks nothing but is shown
    in red; 'warning' is advice. `pages` is the page count of the rendered PDF."""
    r = normalize(resume)
    h, issues = r["header"], []
    if not h["full_name"]:
        issues.append(_issue("error", "header.full_name", "Le nom est obligatoire."))
    if not h["title"]:
        issues.append(_issue("warning", "header.title", "Ajoute un titre (ex. « Étudiant ingénieur Data »)."))
    if not h["email"]:
        issues.append(_issue("warning", "header.email", "Ajoute une adresse e-mail."))
    elif not EMAIL_OK.match(h["email"]):
        issues.append(_issue("error", "header.email", "L'adresse e-mail n'est pas valide."))
    if not h["objective"]:
        issues.append(_issue("warning", "header.objective",
                             "Indique ce que tu cherches (ex. « Stage de 6 mois dès février 2027 »)."))
    if not r["profile"]:
        issues.append(_issue("warning", "profile", "Ajoute un profil de deux lignes."))
    elif len(r["profile"].replace("**", "")) > LIMITS["profile_chars"]:
        issues.append(_issue("warning", "profile",
                             f"Profil trop long ({len(r['profile'].replace('**', ''))} caractères, "
                             f"{LIMITS['profile_chars']} au plus) : deux à trois lignes."))
    if len(r["skills"]) > LIMITS["skill_categories"]:
        issues.append(_issue("warning", "skills", f"{len(r['skills'])} catégories de compétences : "
                             f"{LIMITS['skill_categories']} au plus, regroupe-les."))
    for i, skill in enumerate(r["skills"]):
        items = [x for x in skill["items"].split(",") if x.strip()]
        if not skill["category"]:
            issues.append(_issue("warning", f"skills.{i}.category", "Donne un nom à cette catégorie."))
        if len(items) > LIMITS["skill_items"]:
            issues.append(_issue("warning", f"skills.{i}.items", f"« {skill['category']} » : {len(items)} "
                                 f"compétences, {LIMITS['skill_items']} au plus."))
    if not r["experience"] and not r["projects"]:
        issues.append(_issue("warning", "experience", "Ajoute au moins une expérience ou un projet."))
    for section, limit, name in (("experience", LIMITS["experience_bullets"], "expérience"),
                                 ("projects", LIMITS["project_bullets"], "projet")):
        for i, item in enumerate(r[section]):
            label = item.get("role") or item.get("title") or f"{name} {i + 1}"
            if section == "experience":
                for key, what in (("role", "l'intitulé du poste"), ("organization", "l'entreprise"),
                                  ("dates", "les dates")):
                    if not item[key]:
                        issues.append(_issue("warning", f"{section}.{i}.{key}", f"« {label} » : ajoute {what}."))
            elif not item["title"]:
                issues.append(_issue("warning", f"{section}.{i}.title", "Ce projet n'a pas de titre."))
            if item["dates"] and not DATE_OK.match(item["dates"]):
                issues.append(_issue("warning", f"{section}.{i}.dates",
                                     f"« {label} » : écris les dates comme « juil. – août 2026 » "
                                     "ou « 2024 – présent »."))
            if not item["bullets"]:
                issues.append(_issue("warning", f"{section}.{i}.bullets",
                                     f"« {label} » : ajoute une ligne sur ce que tu as fait."))
            if len(item["bullets"]) > limit:
                issues.append(_issue("warning", f"{section}.{i}.bullets",
                                     f"« {label} » : {len(item['bullets'])} lignes, {limit} au plus."))
            for j, bullet in enumerate(item["bullets"]):
                plain = bullet.replace("**", "")
                if len(plain) > LIMITS["bullet_chars"]:
                    issues.append(_issue("warning", f"{section}.{i}.bullets.{j}",
                                         f"« {label} », ligne {j + 1} : trop longue ({len(plain)} caractères, "
                                         f"{LIMITS['bullet_chars']} au plus)."))
                if _bold_count(bullet) > LIMITS["bold_per_line"]:
                    issues.append(_issue("warning", f"{section}.{i}.bullets.{j}",
                                         f"« {label} », ligne {j + 1} : trop de mots en gras."))
                if bullet.count("**") % 2:
                    issues.append(_issue("error", f"{section}.{i}.bullets.{j}",
                                         f"« {label} », ligne {j + 1} : un ** de gras n'est pas fermé."))
    for i, item in enumerate(r["education"]):
        if not item["school"]:
            issues.append(_issue("warning", f"education.{i}.school", "Indique l'établissement."))
        if item["dates"] and not DATE_OK.match(item["dates"]):
            issues.append(_issue("warning", f"education.{i}.dates",
                                 f"« {item['school'] or 'formation'} » : écris les dates comme « 2024 – présent »."))
    if not r["education"]:
        issues.append(_issue("warning", "education", "Ajoute ta formation."))
    for i, item in enumerate(r["extras"]):
        if item["label"] and item["label"] not in EXTRA_LABELS:
            issues.append(_issue("warning", f"extras.{i}.label",
                                 f"« {item['label']} » : utilise une rubrique du format "
                                 f"({', '.join(EXTRA_LABELS[1:5])}…)."))
    if pages is not None and pages > LIMITS["pages"]:
        issues.append(_issue("error", "pages", f"Le CV fait {pages} pages : le format recommandé tient sur une "
                             "page. Raccourcis des lignes ou retire un élément ancien."))
    return issues


# ------------------------------------------------------------------ render
TEMPLATE = r"""
#let d = json(bytes(sys.inputs.data))
#let hd = d.header
#let blue = rgb("#24508f")
#let grey = rgb("#5b616e")
#let ink = rgb("#1b2230")
#let rule = rgb("#c3c8d1")
#set page(paper: "a4", margin: (x: 1.45cm, top: 1.25cm, bottom: 1.1cm))
#set text(font: ("Inter", "Segoe UI", "Arial"), size: 9.4pt, fill: ink, lang: "fr")
#set par(leading: 0.48em, spacing: 0.55em, justify: false)

#let rich(s) = {
  let parts = s.split("**")
  for (i, p) in parts.enumerate() { if calc.odd(i) { strong(p) } else { p } }
}
#let bar = text(fill: rule)[#h(0.4em)|#h(0.4em)]
#let section(title) = {
  v(0.75em)
  text(fill: blue, weight: "bold", size: 10.6pt, tracking: 0.05em, upper(title))
  v(0.25em)
}
#let bullets(items) = if items.len() > 0 {
  v(0.1em)
  list(marker: text(fill: blue)[•], indent: 0.15em, body-indent: 0.45em, spacing: 0.38em,
       ..items.map(rich))
}
#let entry(left, right, sub, items) = block(breakable: false, below: 0.75em, {
  grid(columns: (1fr, auto), column-gutter: 1em, left, text(fill: grey, size: 8.9pt, right))
  if sub != "" { v(-0.25em); text(fill: grey, style: "italic", size: 8.8pt, sub) }
  bullets(items)
})
#let labelled(rows) = grid(columns: (3.9cm, 1fr), row-gutter: 0.5em,
  ..rows.map(r => (text(fill: blue, weight: "semibold", r.at(0)), rich(r.at(1)))).flatten())

// ---------------------------------------------------------------- header
#text(size: 25pt, weight: "bold", hd.full_name)
#v(-0.3em)
#if hd.title != "" or hd.specialty != "" {
  text(size: 12.5pt, {
    hd.title
    if hd.title != "" and hd.specialty != "" { bar }
    if hd.specialty != "" { text(fill: blue, weight: "semibold", hd.specialty) }
  })
}
#let contact = (hd.location, hd.phone, hd.email).filter(x => x != "")
#if contact.len() > 0 { v(0.1em); text(size: 9pt, contact.join(h(1.6em))) }
#if hd.links.len() > 0 { linebreak(); text(size: 9pt, hd.links.map(l =>
  if l.url != "" { link(l.url, l.label) } else { l.label }).join(h(1.6em))) }
#if hd.objective != "" or hd.mobility != "" {
  v(0.15em)
  text(fill: blue, weight: "semibold", size: 9.4pt, {
    hd.objective
    if hd.objective != "" and hd.mobility != "" { bar }
    hd.mobility
  })
}
#v(0.1em)
#line(length: 100%, stroke: 1.6pt + blue)

// -------------------------------------------------------------- sections
#if d.profile != "" { section("Profil"); rich(d.profile) }

#if d.skills.len() > 0 {
  section("Compétences techniques")
  labelled(d.skills.map(s => (s.category, s.items)))
}

#if d.experience.len() > 0 {
  section("Expérience professionnelle")
  for e in d.experience {
    let left = {
      strong(e.role)
      if e.project != "" { text(fill: grey)[ – ]; text(fill: blue, weight: "semibold", e.project) }
    }
    let sub = (e.organization, e.place).filter(x => x != "").join(" · ")
    entry(left, e.dates, sub, e.bullets)
  }
}

#if d.projects.len() > 0 {
  section(d.projects_title)
  for p in d.projects {
    let left = {
      strong(p.title)
      if p.tag != "" { text(fill: grey)[ – ]; text(fill: blue, weight: "semibold", p.tag) }
    }
    entry(left, p.dates, "", p.bullets)
  }
}

#if d.education.len() > 0 {
  section("Formation")
  for e in d.education {
    block(breakable: false, below: 0.7em, {
      grid(columns: (1fr, auto), column-gutter: 1em,
        { strong(e.school); if e.degree != "" { text(fill: grey)[ – ]; e.degree } },
        text(fill: grey, size: 8.9pt, e.dates))
      if e.details != "" { v(-0.2em); text(size: 9pt, rich(e.details)) }
    })
  }
}

#if d.extras.len() > 0 {
  let labels = d.extras.map(x => lower(x.label))
  let title = if labels.all(l => l == "langues") { "Langues" } else { "Certifications, engagement et langues" }
  section(title)
  labelled(d.extras.map(x => (x.label, x.text)))
}
"""


def page_count(pdf: bytes) -> int:
    counts = [int(n) for n in re.findall(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", pdf)]
    counts += [int(n) for n in re.findall(rb"/Count\s+(\d+)[^>]*?/Type\s*/Pages\b", pdf)]
    if counts:
        return max(counts)
    return max(1, len(re.findall(rb"/Type\s*/Page\b", pdf)))


def render_pdf(resume: dict) -> bytes:
    """The CV in the recommended format, as PDF bytes."""
    import typst
    data = normalize(resume)
    return typst.compile(TEMPLATE.encode("utf-8"), format="pdf",
                         sys_inputs={"data": json.dumps(data, ensure_ascii=False)})


def render_images(resume: dict, ppi: int = 130) -> list[bytes]:
    """Each page as a PNG, for the preview: an image shows in every browser,
    an embedded PDF does not."""
    import typst
    pages = typst.compile(TEMPLATE.encode("utf-8"), format="png", ppi=ppi,
                          sys_inputs={"data": json.dumps(normalize(resume), ensure_ascii=False)})
    return pages if isinstance(pages, list) else [pages]


def render_checked(resume: dict) -> tuple[bytes, list[dict]]:
    """The PDF and the format controller's report, page count included."""
    pdf = render_pdf(resume)
    return pdf, check(resume, pages=page_count(pdf))
