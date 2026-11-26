"""Gradio interface for testing the CV -> ESCO occupation matcher.

    python app.py                  # http://127.0.0.1:7860
    python app.py --share          # public link, for showing it to someone remotely
    python app.py --no-reranker    # stage 1 only, to compare

Three tabs:
    Experiences  -- type job titles (one per line) and read the ranked ESCO occupations
    CV (PDF)     -- upload a PDF, check the auto-detected job titles, then match them
    Performance  -- the measured test-set numbers, so the demo can be read honestly
"""
from __future__ import annotations

import argparse
import html
import logging
import os
import re
import sys
import time
from pathlib import Path

import gradio as gr

# pdfplumber is noisy about malformed font descriptors in CVs exported from Canva/Word
logging.getLogger("pdfminer").setLevel(logging.ERROR)

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.cv_parser import parse_cv  # noqa: E402
from src.cv_pipeline.match import ABSTAIN_BELOW, OccupationMatcher  # noqa: E402

_MATCHER: OccupationMatcher | None = None
_USE_RERANKER = True

EXAMPLE = """Chef de cuisine | Élaboration avec le chef exécutif d'une carte renouvelée chaque jour dans un restaurant gastronomique.
Développeuse data stagiaire | Pipeline de nettoyage des données de ventes et modèle de prévision de la demande.
Infirmière | Surveillance post-opératoire des patients et administration des traitements prescrits.
Caissier | Petite épicerie : tenue de la caisse et mise en rayon."""


def get_matcher() -> OccupationMatcher:
    global _MATCHER
    if _MATCHER is None:
        _MATCHER = OccupationMatcher(use_reranker=_USE_RERANKER)
    return _MATCHER


# ------------------------------------------------------------------- rendering
def occupation_fr(uri: str, fallback: str = "") -> str:
    """ESCO's French label for an occupation, for display."""
    info = get_matcher().occupations.get(uri) or {}
    return info.get("title_fr") or info.get("title") or fallback or uri.rsplit("/", 1)[-1]


def skill_fr(label_en: str) -> str:
    """ESCO's French label for a skill given by its English label, for display.

    The pipeline and the models work on English labels -- that is what they
    were trained and measured on -- so the translation happens only here, at
    the last step, from ESCO's own French labels.
    """
    global _SKILL_FR
    if _SKILL_FR is None:
        _SKILL_FR = {info["label"].lower(): info["label_fr"]
                     for info in get_extractor().info.values()
                     if info.get("label") and info.get("label_fr")}
    return _SKILL_FR.get((label_en or "").lower(), label_en)


_SKILL_FR = None


def bar(fraction: float, color: str) -> str:
    width = max(1.0, min(100.0, fraction * 100))
    return (f'<div style="background:var(--border-color-primary);border-radius:3px;'
            f'height:6px;width:100%;overflow:hidden">'
            f'<div style="background:{color};height:6px;width:{width:.1f}%"></div></div>')


def tone(confidence: float) -> str:
    if confidence >= 0.60:
        return "#16a34a"
    if confidence >= 0.30:
        return "#d97706"
    return "#dc2626"


def render(results, show_skills: bool, matcher: OccupationMatcher) -> str:
    if not results:
        return "<p>Rien à analyser : saisis au moins un intitulé de poste.</p>"

    css = ("font-family:var(--font,system-ui);color:var(--body-text-color);"
           "font-size:14px;line-height:1.45")
    out = [f'<div style="{css}">']

    for result in results:
        top = result.matches[0]
        if result.abstain:
            badge, badge_colour = "incertain — prends la liste comme des pistes", "#dc2626"
        elif result.margin < 0.15 and len(result.matches) > 1:
            runner_up = html.escape(result.matches[1].display_title)
            badge, badge_colour = f"ambigu — correspond aussi à « {runner_up} »", "#d97706"
        else:
            badge, badge_colour = "confiant", "#16a34a"

        out.append(
            f'<div style="border:1px solid var(--border-color-primary);border-radius:10px;'
            f'padding:14px 16px;margin-bottom:14px;background:var(--background-fill-secondary)">'
            f'<div style="display:flex;justify-content:space-between;align-items:baseline;'
            f'gap:12px;flex-wrap:wrap">'
            f'<div style="font-weight:600;font-size:15px">'
            f'{html.escape(result.experience or result.title)}</div>'
            f'<div style="font-size:11px;text-transform:uppercase;letter-spacing:.04em;'
            f'color:{badge_colour};font-weight:600">{badge}</div></div>'
            f'<div style="font-size:12px;opacity:.7;margin:4px 0 12px">'
            f'confiance du 1er : {result.confidence:.0%} &nbsp;·&nbsp; '
            f'écart avec le 2e : {result.margin:.0%} &nbsp;·&nbsp; '
            f'familles ISCO concordantes dans le top 5 : {result.isco_consensus:.0%}</div>'
        )

        out.append('<table style="width:100%;border-collapse:collapse">')
        for rank, match in enumerate(result.matches, 1):
            emphasis = "600" if rank == 1 else "400"
            out.append(
                f'<tr>'
                f'<td style="padding:5px 8px 5px 0;vertical-align:top;width:18px;opacity:.5">'
                f'{rank}</td>'
                f'<td style="padding:5px 8px 5px 0;vertical-align:top;font-weight:{emphasis}">'
                f'{html.escape(match.display_title)}'
                f'<div style="font-size:11px;opacity:.6;font-weight:400">'
                f'ISCO {html.escape(match.isco_group)} &nbsp;·&nbsp; '
                f'cos {match.cosine:.3f} &nbsp;·&nbsp; re-ranker {match.reranker_score:+.2f}'
                f'</div></td>'
                f'<td style="padding:5px 0;vertical-align:top;width:150px">'
                f'{bar(match.confidence, tone(match.confidence) if rank == 1 else "#64748b")}'
                f'<div style="font-size:11px;opacity:.7;margin-top:3px">'
                f'{match.confidence:.1%}</div></td>'
                f'</tr>'
            )
        out.append("</table>")

        if top.display_description:
            out.append(f'<div style="font-size:12px;opacity:.65;margin-top:10px;'
                       f'padding-top:10px;border-top:1px solid var(--border-color-primary)">'
                       f'<b>{html.escape(top.display_title)}</b> &mdash; '
                       f'{html.escape(top.display_description)}</div>')

        if show_skills:
            neighbours = matcher.related_occupations(top.uri, limit=5)
            if neighbours:
                items = " &nbsp;·&nbsp; ".join(
                    f'{html.escape(occupation_fr(n["uri"], n["title"]))} '
                    f'<span style="opacity:.55">{n["jaccard"]:.0%}</span>'
                    for n in neighbours)
                out.append(f'<div style="margin-top:10px;font-size:12px">'
                           f'<span style="text-transform:uppercase;letter-spacing:.04em;'
                           f'opacity:.55;font-size:11px">Métiers partageant ses '
                           f'compétences</span><br>{items}</div>')

            names = [s.get("label_fr") or s["label"]
                     for s in matcher.skills(top.uri, limit=12)]
            if names:
                chips = "".join(
                    f'<span style="display:inline-block;border:1px solid '
                    f'var(--border-color-primary);border-radius:999px;padding:2px 9px;'
                    f'margin:2px 4px 2px 0;font-size:11px">{html.escape(n)}</span>'
                    for n in names)
                out.append(f'<div style="margin-top:10px"><div style="font-size:11px;'
                           f'text-transform:uppercase;letter-spacing:.04em;opacity:.55;'
                           f'margin-bottom:5px">Compétences essentielles ESCO — '
                           f'{html.escape(top.display_title)}</div>{chips}</div>')

        out.append("</div>")

    out.append("</div>")
    return "".join(out)


# ---------------------------------------------------------------------- inputs
def parse_experiences(raw: str):
    """One experience per line: "job title" or "job title | free-text description"."""
    experiences = []
    for line in (raw or "").splitlines():
        line = line.strip().lstrip("-*• ").strip()
        if not line:
            continue
        title, _, text = line.partition("|")
        experiences.append({"title": title.strip(), "text": text.strip()})
    return experiences


def analyse(raw: str, top_n: int, use_reranker: bool, threshold: float, show_skills: bool):
    experiences = parse_experiences(raw)
    if not experiences:
        return "<p>Saisis au moins un intitulé de poste, un par ligne.</p>"
    matcher = get_matcher()
    matcher.abstain_below = float(threshold)
    results = matcher.match(experiences, top_n=int(top_n), use_reranker=use_reranker)
    return render(results, show_skills, matcher)


_EXTRACTOR = None
_LAST_CV_TEXT = ""


def get_extractor():
    global _EXTRACTOR
    if _EXTRACTOR is None:
        from src.cv_pipeline.skills import SkillExtractor
        reasoner = None
        # On when the local model is reachable. It was kept off while the only
        # model available (qwen2.5:7b) was measured as unfit; qwen3.5:9b was
        # measured as fit (scripts/bench_deduction.py). REASONER_ENABLED=0
        # turns it off, and without Ollama running the app simply carries on
        # without the deduction stage.
        if os.environ.get("REASONER_ENABLED", "1") not in ("0", "false", "no"):
            from src.cv_pipeline.reasoner import Reasoner
            reasoner = Reasoner()
            if not reasoner.available():
                logging.warning("deduction off: %s is not reachable through Ollama",
                                reasoner.model)
                reasoner = None
        _EXTRACTOR = SkillExtractor(encoder=get_matcher().retriever,
                                    reasoner=reasoner)
    return _EXTRACTOR


_AGENT = None


def get_agent():
    """The career advisor, sharing the extractor and its local model."""
    global _AGENT
    if _AGENT is None:
        from src.cv_pipeline.agent import CareerAgent
        matcher = get_matcher()
        _AGENT = CareerAgent(get_extractor(), matcher.graph, matcher,
                             recommender=get_recommender())
    return _AGENT


def ask_agent(question: str, pasted: str = ""):
    """Answer a student's question, then show how the answer was built.

    The audit is shown with every answer, not hidden behind a debug flag: which
    tools ran, which job the request resolved to, which skills were deduced and
    from what sentence, and whether the answer names any skill no tool
    returned. A student -- or a jury -- should be able to check the advice.
    """
    source = pasted if (pasted or "").strip() else _LAST_CV_TEXT
    question = (question or "").strip()
    if not source.strip():
        return ("Colle ton CV ci-dessous, ou importe-le dans l'onglet **CV (PDF)**.", "")
    if not question:
        return ("Pose une question, par exemple : *Quelles compétences me manquent "
                "pour devenir data scientist ?*", "")

    agent = get_agent()
    from src.cv_pipeline.reasoner import Reasoner
    if not Reasoner(model=agent.model).available():
        return (f"Le modèle local `{agent.model}` n'est pas joignable. Lance Ollama, "
                f"puis `ollama pull {agent.model}` s'il n'est pas installé.", "")
    try:
        run = agent.run(source, question)
    except Exception as problem:                 # noqa: BLE001 - shown, not raised
        logging.exception("agent failed")
        return (f"L'agent a échoué : `{type(problem).__name__}: {problem}`", "")

    rows = []
    calls = ", ".join(
        html.escape(c["tool"] + (f" ({c['args'].get('target_job', '')})"
                                 if c.get("args") else ""))
        for c in run.calls) or "aucun"
    rows.append(f"<b>Outils appelés :</b> {calls}")
    if run.resolved_job:
        rows.append(f"<b>Métier ESCO retenu :</b> {html.escape(run.resolved_job)}")
    rows.append(f"<b>Temps :</b> {run.seconds:.0f} s, {run.steps} étapes")
    if run.deduced:
        items = "".join(
            f'<li><b>{html.escape(skill_fr(d["label"]))}</b> — '
            f'<span style="opacity:.7">« {html.escape(d["because"])} »</span></li>'
            for d in run.deduced)
        rows.append(f"<b>Déduites par le modèle, avec leur preuve :</b><ul>{items}</ul>")
    if run.companies:
        rows.append(f"<b>Entreprises lues dans le graphe :</b> {len(run.companies)}")
    if run.invented:
        rows.append(
            '<span style="color:#b42318"><b>Attention :</b> la réponse cite des '
            "compétences qu'aucun outil n'a renvoyées : "
            + html.escape(", ".join(run.invented)) + ". Ne t'y fie pas.</span>")
    else:
        rows.append(f"<b>Vérification :</b> les {len(run.grounded)} compétences ESCO "
                    "citées viennent toutes des outils ; aucune n'est inventée.")
    if run.invented_contacts:
        rows.append(
            '<span style="color:#b42318"><b>Attention :</b> la réponse donne des adresses '
            "ou des sites qu'aucun outil n'a renvoyés : "
            + html.escape(", ".join(run.invented_contacts))
            + ". N'écris pas à ces adresses.</span>")
    elif run.companies:
        rows.append("<b>Vérification :</b> chaque adresse et chaque site cités viennent "
                    "du graphe.")
    audit = ('<div style="font-size:13px;line-height:1.6;color:var(--body-text-color)">'
             + "<br>".join(rows) + "</div>")
    return (run.answer or "_Le modèle n'a pas produit de réponse._", audit)


_RECOMMENDER = None
_PREFETCH = None            # background thread filling the graph with the next batch


def get_recommender():
    global _RECOMMENDER
    if _RECOMMENDER is None:
        from src.cv_pipeline.companies import CompanyRecommender
        _RECOMMENDER = CompanyRecommender(get_matcher().graph)
    return _RECOMMENDER


def _company_card(row, target_title: str) -> str:
    from src.cv_pipeline.companies import display_name, mailto, official_page
    company, path = row["company"], row["path"]
    facts = []
    if company.get("address"):
        facts.append(f"📍 {html.escape(company['address'])}")
    if company.get("headcount"):
        facts.append(f"👥 {html.escape(company['headcount'])}")
    if company.get("siren"):
        facts.append(f'SIREN <a href="{html.escape(official_page(company["siren"]), quote=True)}" '
                     f'target="_blank">{html.escape(company["siren"])}</a> (fiche officielle)')
    facts_line = (f'<div style="font-size:12px;opacity:.8;margin-top:4px">'
                  f'{" &nbsp;·&nbsp; ".join(facts)}</div>') if facts else ""
    skills = path.get("shared_skills") or []
    because = (", ".join(html.escape(skill_fr(s)) for s in skills[:4])
               + (" …" if len(skills) > 4 else "")) or "ton profil"
    verified = ('<span style="color:#067647">✓ SIREN vérifié sur le site</span>'
                if company.get("siren_on_site") else
                '<span style="opacity:.6">site confirmé par le nom et l’adresse '
                '(SIREN non affiché)</span>')
    kind = {"recrutement": "adresse de recrutement", "nominative": "contact recrutement nominatif",
            "generale": "adresse générale"}.get(company.get("email_kind"), "")
    link = html.escape(mailto(company, target_title or path.get("occupation", "")), quote=True)
    return f"""
<div style="border:1px solid var(--border-color-primary);border-radius:10px;padding:12px 14px;margin:10px 0">
  <div style="display:flex;justify-content:space-between;gap:12px;align-items:flex-start;flex-wrap:wrap">
    <div>
      <b style="font-size:15px">{html.escape(display_name(company.get('name', '')))}</b>
      <span style="opacity:.65"> — {html.escape(company.get('city', '') or '')}</span><br>
      <a href="{html.escape(company.get('website', ''), quote=True)}" target="_blank">{html.escape(company.get('website', ''))}</a>
      &nbsp;·&nbsp; <span style="font-size:12px">{verified}</span>
      <div style="font-size:13px;margin-top:4px">✉️ <a href="{link}">{html.escape(company.get('email', ''))}</a></div>
      {facts_line}
    </div>
    <a href="{link}" style="background:var(--button-primary-background-fill);color:var(--button-primary-text-color);
       padding:8px 14px;border-radius:8px;text-decoration:none;font-weight:600;white-space:nowrap">
       Candidature spontanée</a>
  </div>
  <div style="font-size:12px;margin-top:8px;line-height:1.6">
    <b>Pourquoi cette entreprise :</b> {because} → <i>{html.escape(occupation_fr(path.get('occupation_uri', ''), path.get('occupation', '')))}</i>
    → secteur {html.escape(path.get('sector', ''))} « {html.escape(path.get('sector_label', '') or '')} »
    → code NAF {html.escape(path.get('naf', ''))} de l'entreprise<br>
    <span style="opacity:.7">{kind} : {html.escape(company.get('email', ''))},
    publiée sur <a href="{html.escape(company.get('source_page', ''), quote=True)}" target="_blank">cette page</a></span>
  </div>
</div>"""


def find_companies(target_title: str, departement: str, pasted: str = ""):
    """A batch of 20 companies for a spontaneous application, streamed.

    Yields HTML: first a progress line while companies are collected, then the
    batch. Each click gives the next 20 -- the ledger keeps the ones already
    shown, and the previous batch's page cache is cleared.
    """
    import threading
    global _PREFETCH, _LAST_COMPANIES
    source = pasted if (pasted or "").strip() else _LAST_CV_TEXT
    target_title = (target_title or "").strip()
    departement = (departement or "").strip().upper() or None
    if not target_title:
        yield "<p>Indique le métier visé, par exemple <i>data scientist</i> ou <i>infirmière</i>.</p>"
        return
    graph = get_matcher().graph
    if graph.backend != "neo4j":
        yield ("<p>Neo4j n'est pas joignable : les entreprises vivent dans le graphe, "
               "lance Neo4j puis réessaie.</p>")
        return

    matcher, extractor = get_matcher(), get_extractor()
    top = matcher.match([target_title], top_n=1)[0].matches[0]
    found = extractor.extract(source) if source.strip() else None
    skill_uris = found.uris if found else []
    evidence = []
    if found:
        gap = extractor.gap_against(graph, top.uri, found)
        evidence = ([c["label"] for c in gap["covered"]] + [p["label"] for p in gap["plausible"]]
                    + [d["label"] for d in gap.get("deduced", [])])
    target = {"uri": top.uri, "title": top.title, "evidence": evidence}

    if _PREFETCH is not None and _PREFETCH.is_alive():
        yield "<p>Je termine la préparation du lot suivant…</p>"
        _PREFETCH.join()

    state = {"found": 0, "tried": 0, "done": False, "result": None, "error": None}

    def work():
        try:
            state["result"] = get_recommender().next_batch(
                skill_uris, target, departement=departement,
                progress=lambda f, t: state.update(found=f, tried=t))
        except Exception as problem:               # noqa: BLE001 - shown, not raised
            logging.exception("company batch failed")
            state["error"] = f"{type(problem).__name__}: {problem}"
        state["done"] = True

    # what the graph already holds is shown at once; the crawl only tops it up
    ready = get_recommender().in_graph(skill_uris, target, departement=departement)
    _LAST_COMPANIES = {"target": target_title, "rows": list(ready)}
    # the letter names the job as the student wrote it
    ready_cards = "".join(_company_card(r, target_title) for r in ready)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    started = time.time()
    while not state["done"]:
        yield (f"<p>Métier : <b>{html.escape(top.display_title)}</b>. "
               f"{len(ready)} entreprises déjà dans le graphe, ci-dessous. Je complète le lot "
               f"en cherchant sur les sites des entreprises du secteur"
               f"{' (dép. ' + departement + ')' if departement else ''} : "
               f"{state['found']} nouvelles sur {state['tried']} examinées, "
               f"{time.time() - started:.0f} s. Seules les adresses publiées par "
               f"l'entreprise elle-même sont retenues.</p>" + ready_cards)
        time.sleep(2)
    if state["error"]:
        yield f"<p>La recherche a échoué : <code>{html.escape(state['error'])}</code></p>"
        return

    batch = state["result"]
    rows = batch["companies"]
    _LAST_COMPANIES = {"target": target_title, "rows": list(rows) or list(ready)}
    used_up = ""
    if batch.get("exhausted"):
        used_up = ("<p style=\"font-size:13px\">Toutes les entreprises de ce secteur"
                   + (" dans ce département" if departement else "")
                   + " ont été examinées. Pour en voir d'autres, essaie un département "
                   "voisin, aucun département, ou un intitulé de métier voisin.</p>")
    if not rows:
        yield ("<p>Aucune nouvelle entreprise pour ce métier"
               + (" dans ce département" if departement else "")
               + ". Essaie sans département, ou un intitulé de métier voisin.</p>" + used_up)
        return
    sectors = sorted({r["path"]["sector"] + " " + (r["path"].get("sector_label") or "")
                      for r in rows})
    head = (f'<div style="font-size:13px;margin-bottom:6px">{len(rows)} entreprises pour '
            f'<b>{html.escape(top.display_title)}</b>'
            f'{" en " + html.escape(departement) if departement else ""} — '
            f'{batch["collected"]} nouvelles ajoutées au graphe. Secteurs : '
            f'{html.escape("; ".join(sectors))}.<br><span style="opacity:.7">Le bouton ouvre '
            f'ta messagerie avec la lettre pré-remplie ; ajoute ton CV en pièce jointe. '
            f'Quand tu as fini, demande les 20 suivantes.</span></div>')
    yield head + used_up + "".join(_company_card(r, target_title) for r in rows)

    # fill the graph with the next batch while the student works on this one
    def prefetch():
        try:
            get_recommender().prefetch(skill_uris, target, departement=departement)
        except Exception:                          # noqa: BLE001 - best effort
            logging.exception("prefetch failed")
    _PREFETCH = threading.Thread(target=prefetch, daemon=True)
    _PREFETCH.start()


def send_feedback(tab: str, useful: bool, comment: str, **context):
    """Store a student's verdict; the CV is never part of it (see feedback.py)."""
    from src.cv_pipeline.feedback import record
    try:
        record(tab, useful, comment, context)
    except Exception:                              # noqa: BLE001 - never block the UI
        logging.exception("feedback not stored")
        return "Avis non enregistré, désolé.", comment
    return ("Merci, avis enregistré." if useful
            else "Merci : dis-nous ce qui ne va pas, ça aide à améliorer."), ""


def _feedback_row(tab: str, inputs: dict):
    """👍 / 👎 + comment under a tab's answer, wired to send_feedback."""
    with gr.Row():
        good = gr.Button("👍 Utile", size="sm")
        bad = gr.Button("👎 Pas utile", size="sm")
        comment = gr.Textbox(placeholder="Un commentaire ? (facultatif)", show_label=False,
                             scale=3, max_lines=2)
    status = gr.Markdown()
    names = list(inputs)

    def handler(useful):
        def run(comment_text, *values):
            return send_feedback(tab, useful, comment_text, **dict(zip(names, values)))
        return run
    for button, useful in ((good, True), (bad, False)):
        button.click(handler(useful), inputs=[comment, *inputs.values()],
                     outputs=[status, comment])


_LAST_COMPANIES: dict = {"target": "", "rows": []}


def letter_choices():
    """The companies of the batch on screen, for the letter's dropdown."""
    from src.cv_pipeline.companies import display_name
    choices = [(f"{display_name(r['company'].get('name', ''))} — {r['company'].get('city', '')}",
                r["company"]["siren"]) for r in _LAST_COMPANIES["rows"]]
    return gr.update(choices=choices, value=choices[0][1] if choices else None)


def _letter_reasoner():
    reasoner = getattr(get_extractor(), "reasoner", None)
    if reasoner is None:
        from src.cv_pipeline.reasoner import Reasoner
        reasoner = Reasoner()
        if not reasoner.available():
            return None
    return reasoner


def _send_button(email: str, target_title: str, text: str) -> tuple[str, str]:
    """(the line above the Envoyer button, the mailto: link it opens)."""
    from src.cv_pipeline.letter import MAILTO_SAFE_LENGTH, mailto_with
    if not email or not (text or "").strip():
        return "", ""
    link = mailto_with(email, target_title or "stage", text)
    warning = ("" if len(link) <= MAILTO_SAFE_LENGTH else
               '<div style="font-size:12px;color:#b54708;margin-top:4px">Lettre longue : '
               "certaines messageries la coupent. Si elle arrive tronquée, copie-la depuis "
               "le cadre ci-dessus.</div>")
    return (f'<div style="font-size:13px">Destinataire : <b>{html.escape(email)}</b>. '
            "« Envoyer » ouvre ta messagerie avec cette lettre et l'ajoute à ton suivi ; "
            "ajoute ton CV en pièce jointe.</div>" + warning), link


def compose_letter(siren: str, target_title: str, pasted: str = ""):
    """Write the letter for one company of the batch; streamed (info, text, send)."""
    from src.cv_pipeline.letter import write_letter
    row = next((r for r in _LAST_COMPANIES["rows"] if r["company"]["siren"] == siren), None)
    if row is None:
        yield "<p>Cherche d'abord des entreprises, puis choisis-en une.</p>", "", "", ""
        return
    target_title = (target_title or _LAST_COMPANIES["target"] or "").strip()
    source = pasted if (pasted or "").strip() else _LAST_CV_TEXT
    if not source.strip():
        yield ("<p>Il me faut ton CV (colle-le ci-dessus ou importe le PDF) : la lettre "
               "ne s'écrit qu'à partir de ce que tu as fait.</p>", "", "", "")
        return
    reasoner = _letter_reasoner()
    if reasoner is None:
        yield ("<p>Le modèle local n'est pas joignable (lance Ollama). Le bouton "
               "« Candidature spontanée » de la fiche garde la lettre standard.</p>", "", "", "")
        return
    company, path = row["company"], row["path"]
    yield (f"<p>Je lis le site de {html.escape(company.get('website', ''))} et j'écris la "
           "lettre avec le modèle local (30 à 60 s)…</p>", "", "", "")
    skills = [skill_fr(label) for label in (path.get("shared_skills") or [])][:6]
    letter = write_letter(reasoner, company, path, target_title, source,
                          fetcher=get_recommender().finder.fetcher, skills=skills)
    if letter.generic:
        info = (f"<p>Le modèle n'a pas pu écrire la lettre ({html.escape(letter.error)}) : "
                "voici la lettre standard.</p>")
    else:
        facts = "".join(f"<li>{html.escape(f)}</li>" for f in letter.site_facts_used) or \
            "<li><i>aucun : le site ne se décrit pas en phrases lisibles, la lettre parle du secteur</i></li>"
        lines = "".join(f"<li>{html.escape(l)}</li>" for l in letter.cv_lines_used)
        if letter.unsupported:
            check = ('<div style="color:#b54708"><b>À vérifier avant d’envoyer :</b> '
                     + ", ".join(f"<mark>{html.escape(t)}</mark>" for t in letter.unsupported)
                     + " — ces mots ne figurent ni dans ton CV ni sur le site de l'entreprise. "
                     "Corrige-les dans le cadre si besoin.</div>")
        else:
            check = ('<div style="color:#067647">✓ Chaque nom, sigle et chiffre de la lettre '
                     "vient de ton CV ou du site de l'entreprise.</div>")
        info = (f'<div style="font-size:13px;line-height:1.5">{check}'
                f"<details><summary>Sources utilisées par le modèle</summary>"
                f"<b>Sur le site de l'entreprise :</b><ul>{facts}</ul>"
                f"<b>Dans ton CV :</b><ul>{lines}</ul></details>"
                f'<span style="opacity:.7">{letter.seconds:.0f} s, modèle local. Relis et '
                "modifie la lettre ci-dessous ; le bouton reprend ta version.</span></div>")
    _MODEL_LETTERS[siren] = not letter.generic
    yield (info, letter.text,
           *_send_button(company.get("email", ""), target_title, letter.text))


def letter_link(text: str, siren: str, target_title: str):
    row = _batch_row(siren)
    email = row["company"].get("email", "") if row else ""
    return _send_button(email, (target_title or _LAST_COMPANIES["target"]).strip(), text)


# --------------------------------------------------------------- the tracker
_TRACKER = None
_MODEL_LETTERS: dict = {}      # siren -> the letter on screen was written by the model
TRACKER_HEADERS = ["Entreprise", "Ville", "Métier", "Envoyée le", "Statut", "Relances",
                   "À relancer le", "Lettre"]


def get_tracker():
    global _TRACKER
    if _TRACKER is None:
        from src.cv_pipeline.tracker import Tracker
        _TRACKER = Tracker()
    return _TRACKER


def _batch_row(siren: str):
    return next((r for r in _LAST_COMPANIES["rows"] if r["company"]["siren"] == siren), None)


def _fr_date(value) -> str:
    from datetime import date
    return date.fromisoformat(str(value)).strftime("%d/%m/%Y") if value else ""


def tracker_view(selected: str | None = None):
    """(summary, table, application dropdown) -- everything the Suivi tab shows."""
    from datetime import date
    from src.cv_pipeline.companies import display_name
    tracker = get_tracker()
    items = tracker.all()
    today = date.today()
    rows = []
    for item in items:
        follow = tracker.follow_up_on(item)
        when = ("" if follow is None else
                "aujourd'hui" if follow <= today else _fr_date(follow))
        rows.append([display_name(item["name"]), item["city"], item["target_job"],
                     _fr_date(item["sent"]), item["status"], item.get("follow_ups", 0), when,
                     "personnalisée" if item.get("personalised") else "standard"])
    summary = tracker.summary(today)
    due = tracker.due(today)
    if not items:
        head = ("<p>Aucune candidature suivie pour l'instant. Elles s'ajoutent ici quand tu "
                "envoies une lettre depuis l'onglet Entreprises, ou quand tu marques une "
                "entreprise comme contactée.</p>")
    else:
        counts = " · ".join(f"{n} {status}" for status, n in summary["by_status"].items() if n)
        rate = (f" — {summary['answered']} réponse(s), soit "
                f"{summary['answer_rate']:.0%}" if summary["answered"] else " — aucune réponse encore")
        due_line = ("" if not due else
                    '<div style="color:#b54708;margin-top:4px"><b>À relancer aujourd’hui :</b> '
                    + ", ".join(html.escape(display_name(i["name"])) for i in due) + "</div>")
        head = (f'<div style="font-size:14px"><b>{summary["total"]} candidature(s)</b> : '
                f"{html.escape(counts)}{rate}.{due_line}</div>")
    choices = [(f"{display_name(i['name'])} — {i['target_job']} ({i['status']})", i["id"])
               for i in items]
    keep = selected if any(c[1] == selected for c in choices) else (choices[0][1] if choices else None)
    return head, rows, gr.update(choices=choices, value=keep)


def application_details(key: str):
    """(details, follow-up mailto link, status preselected) for one application."""
    from src.cv_pipeline.companies import display_name, official_page
    from src.cv_pipeline.tracker import follow_up_mailto
    item = get_tracker().items.get(key or "")
    if item is None:
        return "", "", gr.update(value=None)
    follow = get_tracker().follow_up_on(item)
    history = "".join(f"<li>{_fr_date(h['date'])} — {html.escape(h['status'])}"
                      f"{' : ' + html.escape(h['note']) if h.get('note') else ''}</li>"
                      for h in item["history"])
    letter = (f"<details><summary>Lettre envoyée</summary><pre style=\"white-space:pre-wrap;"
              f"font-size:12px\">{html.escape(item['letter'])}</pre></details>"
              if item.get("letter") else "")
    can_follow = follow is not None
    details = (f'<div style="font-size:13px;line-height:1.6"><b>{html.escape(display_name(item["name"]))}</b>'
               f" — {html.escape(item['city'])} · "
               f'<a href="{html.escape(item["website"], quote=True)}" target="_blank">site</a> · '
               f'<a href="{html.escape(official_page(item["siren"]), quote=True)}" target="_blank">fiche officielle</a>'
               f" · {html.escape(item['email'])}<ul>{history}</ul>"
               + (f"Relance possible à partir du {_fr_date(follow)}. " if can_follow else
                  "Pas de relance prévue (réponse reçue, ou déjà relancée deux fois). ")
               + letter + "</div>")
    return details, follow_up_mailto(item) if can_follow else "", gr.update(value=item["status"])


def record_application(url: str, siren: str, target_title: str, text: str):
    """Called when « Envoyer » opens the mail app: the application joins the tracker."""
    from src.cv_pipeline.companies import display_name
    row = _batch_row(siren)
    if row is None or not url:
        return ("<p>Rédige d'abord la lettre pour une entreprise du lot.</p>",
                *tracker_view())
    item = get_tracker().record(row["company"], (target_title or _LAST_COMPANIES["target"]).strip(),
                                text, personalised=_MODEL_LETTERS.get(siren, False))
    notice = (f'<p style="color:#067647">Ajoutée au suivi : {html.escape(display_name(item["name"]))}, '
              f"envoyée le {_fr_date(item['sent'])}. Relance proposée dans 10 jours sans réponse.</p>")
    return (notice, *tracker_view(item["id"]))


def mark_sent(siren: str, target_title: str):
    """For an application sent with the card's standard letter."""
    from src.cv_pipeline.companies import display_name
    row = _batch_row(siren)
    if row is None:
        return ("<p>Choisis d'abord une entreprise du lot.</p>", *tracker_view())
    item = get_tracker().record(row["company"], (target_title or _LAST_COMPANIES["target"]).strip())
    return (f'<p style="color:#067647">Ajoutée au suivi : {html.escape(display_name(item["name"]))}.</p>',
            *tracker_view(item["id"]))


def update_application(key: str, status: str, note: str):
    if not key or not status:
        return ("<p>Choisis une candidature et un statut.</p>", *tracker_view(key), "")
    get_tracker().update(key, status, note)
    return (f"<p>Statut mis à jour : {html.escape(status)}.</p>", *tracker_view(key), "")


def record_follow_up(url: str, key: str):
    """Called when « Relancer » opens the mail app with the follow-up."""
    if not url or not key:
        return ("<p>Pas de relance à envoyer pour cette candidature.</p>", *tracker_view(key))
    get_tracker().update(key, "relancée", "relance envoyée")
    return ("<p>Relance notée.</p>", *tracker_view(key))


def remove_application(key: str):
    if key:
        get_tracker().remove(key)
    return ("<p>Retirée du suivi.</p>", *tracker_view())


def reset_company_history():
    get_recommender().ledger.reset()
    return "<p>Historique effacé : les prochaines recherches peuvent reproposer les mêmes entreprises.</p>"


def chips(labels, dim: bool = False) -> str:
    opacity = ";opacity:.6" if dim else ""
    return "".join(
        f'<span style="display:inline-block;border:1px solid var(--border-color-primary);'
        f'border-radius:999px;padding:2px 9px;margin:2px 4px 2px 0;font-size:11px{opacity}">'
        f'{html.escape(str(label))}</span>' for label in labels)


def render_skills(target_title: str, pasted: str = "") -> str:
    """Skills read from pasted text, or from the last imported CV, and the gap
    against a target job."""
    source = pasted if (pasted or "").strip() else _LAST_CV_TEXT
    if not source.strip():
        return ("<p>Colle un CV ci-dessous, ou importe-le dans l'onglet <b>CV (PDF)</b>.</p>")

    matcher = get_matcher()
    extractor = get_extractor()
    found = extractor.extract(source)

    exact = [s for s in found.skills if s.method == "exact"]
    semantic = [s for s in found.skills if s.method == "semantic"]
    activity = [s for s in found.skills if s.method == "activity"]
    out = [f'<div style="font-size:14px;line-height:1.5;color:var(--body-text-color)">']
    out.append(f'<b>{len(found.skills)} compétences ESCO</b> lues dans le CV '
               f'({len(exact)} par leur libellé, {len(semantic)} par le sens, '
               f'{len(activity)} démontrées dans le récit des expériences) ; '
               f'{len(found.unmatched)} expressions absentes d\'ESCO.')

    out.append('<div style="margin-top:12px"><div style="font-size:11px;'
               'text-transform:uppercase;letter-spacing:.04em;opacity:.55">'
               'Reliées à ESCO</div>'
               + chips(s.label_fr or s.label for s in exact))
    if semantic:
        out.append('<div style="font-size:11px;text-transform:uppercase;'
                   'letter-spacing:.04em;opacity:.55;margin-top:8px">Par le sens — à vérifier</div>'
                   + chips(f"{s.evidence} → {s.label_fr or s.label} ({s.score:.2f})" for s in semantic))
    if activity:
        # the competences nobody wrote down: read from what the work describes.
        # The sentence is shown because this tier is the least certain and the
        # evidence is what lets the reader overrule it.
        how = "cross-encodeur" if activity[0].scorer == "linker" else "similarité seule"
        out.append(f'<div style="font-size:11px;text-transform:uppercase;'
                   f'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                   f'Démontrées, sans être listées — {how}</div>'
                   + "".join(
                       f'<div style="margin-top:4px;font-size:12px">'
                       f'<b>{html.escape(s.label_fr or s.label)}</b> '
                       f'<span style="opacity:.55">({s.score:.2f})</span><br>'
                       f'<span style="opacity:.6">{html.escape(s.evidence)}</span>'
                       f'</div>' for s in activity))
    if found.technologies:
        linked = sum(1 for t in found.technologies if t.esco_uri)
        out.append(f'<div style="font-size:11px;text-transform:uppercase;'
                   f'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                   f'Technologies (O*NET) — {linked}/{len(found.technologies)} reliées à '
                   f'une compétence ESCO</div>'
                   + chips(f'{t.name}{" ★" if t.hot else ""} · {t.category}'
                           for t in found.technologies[:20]))
    if found.unmatched:
        out.append('<div style="font-size:11px;text-transform:uppercase;'
                   'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                   'Ni dans ESCO ni dans O*NET</div>' + chips(found.unmatched[:20], dim=True))
    out.append("</div>")

    target = (target_title or "").strip()
    if target:
        match = matcher.match([target], top_n=1)
        if match:
            top = match[0].matches[0]
            gap = extractor.gap_against(matcher.graph, top.uri, found, hops=1)
            out.append(
                f'<div style="margin-top:16px;padding-top:12px;border-top:1px solid '
                f'var(--border-color-primary)"><b>Métier visé : {html.escape(top.display_title)}</b> '
                f'&nbsp;·&nbsp; {gap["coverage"]:.0%} de ses {gap["required"]} compétences '
                f'essentielles couvertes</div>')
            if gap.get("transversal"):
                out.append(f'<div style="font-size:11px;opacity:.6;margin-top:4px">'
                           f'{len(gap["transversal"])} compétences générales exigées par plus de '
                           f'22 métiers (savoir parler une langue, gérer son développement '
                           f'professionnel…) sont mises à part : elles ne distinguent pas ce '
                           f'métier.</div>')
            if not gap["expansion_available"]:
                out.append('<div style="font-size:11px;opacity:.6;margin-top:4px">'
                           'Neo4j est éteint : seules les correspondances directes comptent, '
                           'et un CV qui cite des technologies obtiendra un score proche de '
                           'zéro.</div>')
            if gap["covered"]:
                rows = "".join(
                    f'<tr><td style="padding:3px 10px 3px 0;vertical-align:top">'
                    f'{html.escape(c.get("label_fr") or c["label"])}</td>'
                    f'<td style="padding:3px 0;font-size:12px;opacity:.7">'
                    f'{"directement" if c["via"] == "direct" else "via"} '
                    f'{html.escape(", ".join(c["because"][:3]))}</td></tr>'
                    for c in gap["covered"])
                out.append('<div style="font-size:11px;text-transform:uppercase;'
                           'letter-spacing:.04em;opacity:.55;margin-top:10px">Déjà acquises'
                           '</div><table style="border-collapse:collapse">' + rows + "</table>")
            out.append('<div style="font-size:11px;text-transform:uppercase;'
                       'letter-spacing:.04em;opacity:.55;margin-top:10px">Encore à acquérir'
                       '</div>' + chips(s.get("label_fr") or s["label"] for s in gap["missing"]))
            if gap.get("plausible"):
                # shown apart from `covered`: these come from a model reading a
                # sentence, not from an edge in the graph, so the student is
                # asked to confirm rather than told
                out.append(
                    f'<div style="font-size:11px;text-transform:uppercase;'
                    f'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                    f'Probablement acquises — à confirmer '
                    f'({gap["coverage_with_plausible"]:.0%} au total)</div>'
                    + "".join(
                        f'<div style="margin-top:4px;font-size:12px">'
                        f'<b>{html.escape(p.get("label_fr") or p["label"])}</b> '
                        f'<span style="opacity:.55">({p["score"]:.2f})</span><br>'
                        f'<span style="opacity:.6">{html.escape(p["because"][0])}</span>'
                        f'</div>' for p in gap["plausible"][:8]))
            if gap.get("deduced"):
                # The only generative step in the pipeline. Marked as such, and
                # shown with the sentence it rests on, because a student should
                # be able to tell a graph fact from a model's inference and
                # overrule the second.
                out.append(
                    f'<div style="font-size:11px;text-transform:uppercase;'
                    f'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                    f'Déduites de ton expérience — relis la phrase '
                    f'({gap["coverage_with_deduced"]:.0%} au total)</div>'
                    + "".join(
                        f'<div style="margin-top:4px;font-size:12px">'
                        f'<b>{html.escape(d.get("label_fr") or d["label"])}</b><br>'
                        f'<span style="opacity:.6">{html.escape(d["because"][0])}</span>'
                        f'</div>' for d in gap["deduced"][:8]))
    out.append("</div>")
    return "".join(out)


def graph_badge() -> str:
    """One line saying which ESCO backend answered, so the demo is never ambiguous."""
    try:
        stats = get_matcher().graph.stats()
    except Exception as error:
        return f"*Graphe ESCO indisponible : {type(error).__name__}*"
    size = (f'{stats.get("occupations", 0):,} métiers · '
            f'{stats.get("skills", 0):,} compétences · '
            f'{stats.get("relations", 0):,} relations').replace(",", " ")
    if stats["backend"] == "neo4j":
        return f"**Graphe ESCO : Neo4j** — {size}"
    # The raw driver error ("Unable to retrieve routing information") tells a
    # student nothing; what to do does. The detail stays in the server log.
    logging.warning("Neo4j unreachable: %s", stats.get("reason", "unknown"))
    return (f"**Graphe ESCO : copie de secours** — {size}. Neo4j ne répond pas : "
            f"lance Neo4j Desktop puis recharge la page. En attendant, l'écart de "
            f"compétences est approximatif et l'onglet Entreprises est indisponible.")


# ------------------------------------------------------------------ pdf import
def import_pdf(file):
    """Extract the text, detect the job titles, and let the user correct them."""
    global _LAST_CV_TEXT
    if not file:
        return "", "Importe d'abord un PDF."
    path = file if isinstance(file, str) else file.name
    from src.cv_pipeline.cv_parser import pdf_text
    try:
        _LAST_CV_TEXT = pdf_text(path)
    except Exception:
        _LAST_CV_TEXT = ""
    titles, note = parse_cv(path)
    if _LAST_CV_TEXT.strip():
        note += "  Les compétences se lisent dans l'onglet **Compétences**."
    return "\n".join(titles[:25]), note


# ------------------------------------------------------------------- interface
PERFORMANCE = """
### Performances mesurées

Tous les chiffres ci-dessous sont mesurés, jamais estimés. Le détail, les intervalles de
confiance et les limites sont dans le rapport.

#### 1. Reconnaître le métier d'une expérience

Jeu de test tenu à l'écart : **1 050 expériences issues de 227 CV**, découpé par CV
(aucun profil à la fois en entraînement et en test). Candidats : **les 3 039 métiers ESCO**.

| | MRR | R@1 | R@5 | R@10 | R@20 |
|---|---|---|---|---|---|
| Étape 1 (retriever) | 0,673 | 52,1 % | — | — | — |
| Étape 1 + re-ranker | **0,691** | **53,7 %** | **89,3 %** | **94,6 %** | **97,4 %** |

Sur un benchmark entièrement externe (**12 631 intitulés jamais vus**, TechWolf/JobBERT) :

| Modèle | MRR |
|---|---|
| JobBERT | 0,326 |
| JobBERT V2 (meilleur publié) | 0,390 |
| **Ce modèle** | **0,475** |

**Pourquoi pas plus ?** Les étiquettes d'entraînement ne sont cohérentes qu'à **62 %** : un même
intitulé est souvent rattaché à des métiers ESCO différents. Cela plafonne le R@1 vers 62 %,
quel que soit le modèle.

**La confiance est-elle fiable ?** Oui : calibrée par température, l'erreur de calibration
tombe de 0,340 à **0,058**. Une confiance affichée de 90–100 % est juste 92 % du temps.

#### 2. Lire les compétences du CV

| | |
|---|---|
| Terme → compétence ESCO | top-1 **77,5 %**, top-5 89,3 % ; au seuil 0,75 : **95 % de précision** |
| Phrase d'expérience → compétence (cross-encodeur) | top-1 0,593 → **0,672** sur 1 363 compétences jamais vues (+7,9 points) |

#### 3. Déduire ce que le CV démontre sans le nommer (qwen3.5:9b, en local)

Une question oui/non par paire (phrase, exigence) proposée par le graphe :

| CV → métier visé | sans déduction | avec déduction |
|---|---|---|
| étudiante en IA → data scientist | 0 % | **26,7 %** |
| développeur → software developer | 13,3 % | **26,7 %** |
| infirmière → soins généraux | 1,8 % | **12,5 %** |

Résultats identiques sur 3 passes, 0 réponse mal formée. Le conseiller cite **61 compétences,
toutes renvoyées par les outils, 0 inventée**.

#### 4. Entreprises du domaine (Côte-d'Or, data scientist)

20 entreprises livrées, **toutes dans le département**, **16 sur 20** dont le site affiche le
SIREN de l'entreprise (vérification que le site trouvé est le bon).
"""

LIMITS = """
**Comment ça marche.** Une architecture GraphRAG : le **graphe** Neo4j relie les 3 039 métiers
et 13 939 compétences ESCO, leurs secteurs d'activité (référentiel ESCO–NACE de la Commission
européenne, table NAF de l'Insee) et les entreprises. Le **retrieval** trouve ce qui est
pertinent : un bi-encodeur `multilingual-e5-base` affiné classe les métiers, un cross-encodeur
`mmarco-mMiniLMv2-L12` affiné relit les 20 premiers et relie les phrases du CV aux compétences,
puis le graphe est parcouru (écart de compétences, métier → secteur → entreprise). La
**génération** est faite par qwen3.5:9b en local : elle ne nomme jamais rien elle-même, elle
répond oui/non sur des paires proposées par le graphe, et tout ce qu'elle cite est recoupé avec
ce que les outils ont renvoyé.

**Ce que ce n'est pas.** L'import PDF repère les intitulés par règles, pas par un modèle
entraîné : il en manque ou en ajoute, d'où la liste modifiable. Les CV scannés (sans couche
texte) ne sont pas lus. La reconnaissance du métier a été évaluée sur des intitulés anglais ;
le français fonctionne (modèle multilingue, libellés ESCO français) sans avoir été évalué sur
des CV français. Les entreprises viennent de leur propre site : la plupart ne publient qu'une
adresse générale, et LinkedIn ou Indeed ne sont pas utilisés.
"""


def build(use_reranker_default: bool = True) -> gr.Blocks:
    with gr.Blocks(title="Orientation GraphRAG", theme=gr.themes.Soft()) as demo:
        gr.Markdown("# Orientation professionnelle par GraphRAG\n"
                    "Ton CV relu par un graphe de **3 039 métiers et 13 939 compétences** "
                    "(référentiel européen ESCO) : quel métier correspond à tes expériences, "
                    "quelles compétences tu as déjà, lesquelles te manquent, et à quelles "
                    "entreprises de ton domaine envoyer une candidature spontanée. Chaque "
                    "réponse indique d'où elle vient.")
        gr.Markdown(graph_badge())

        with gr.Row():
            with gr.Column(scale=3):
                with gr.Tabs():
                    with gr.Tab("Expériences"):
                        box = gr.Textbox(
                            label="Une expérience par ligne",
                            info="Format : intitulé du poste, ou  intitulé | description",
                            lines=9, value=EXAMPLE, show_copy_button=True)
                        run = gr.Button("Analyser", variant="primary")
                        gr.Examples(
                            examples=[["data scientist\nmachine learning engineer"],
                                      ["Développeur Full Stack Java Angular"],
                                      ["Aide-soignante en EHPAD | Toilettes, repas, "
                                       "transmissions à l'équipe infirmière"],
                                      ["Comptable | Saisie, rapprochements bancaires, "
                                       "déclarations de TVA"],
                                      ["freelance"]],
                            inputs=box, label="Exemples")

                    with gr.Tab("CV (PDF)"):
                        upload = gr.File(label="CV au format PDF", file_types=[".pdf"],
                                         type="filepath")
                        extract = gr.Button("Extraire les intitulés de poste")
                        notice = gr.Markdown()
                        gr.Markdown("Le CV ne quitte pas ta machine ; rien n'est conservé.")

                    with gr.Tab("Compétences"):
                        gr.Markdown(
                            "Lit les compétences de ton CV, les relie à ESCO, puis les "
                            "compare à celles qu'exige le métier visé. Importe d'abord un "
                            "CV dans l'onglet **CV (PDF)**, ou colle-le ci-dessous.")
                        target = gr.Textbox(
                            label="Métier visé", placeholder="développeur logiciel",
                            info="Rattaché à un métier ESCO, dont les compétences "
                                 "essentielles sont comparées aux tiennes")
                        pasted = gr.Textbox(
                            label="Ou colle ton CV ici", lines=8,
                            placeholder="Colle le texte complet du CV. Laisse vide pour "
                                        "utiliser le PDF importé dans l'onglet CV.")
                        read_skills = gr.Button("Lire les compétences", variant="primary")
                        skills_out = gr.HTML()

                    with gr.Tab("Conseiller"):
                        gr.Markdown(
                            "Pose une question sur ton orientation. Un modèle local "
                            "(qwen3.5, via Ollama) lit ton CV et le compare au métier "
                            "visé à travers le graphe ESCO. Il ne peut citer que ce "
                            "que les outils lui renvoient, et chaque réponse est "
                            "vérifiée — l'audit est affiché en dessous. "
                            "Compte 30 à 70 secondes.")
                        question = gr.Textbox(
                            label="Ta question",
                            placeholder="Quelles compétences me manquent pour "
                                        "devenir data scientist ?")
                        agent_cv = gr.Textbox(
                            label="Ton CV", lines=8,
                            placeholder="Colle le texte du CV, ou laisse vide pour "
                                        "utiliser le PDF importé dans l'onglet CV.")
                        ask = gr.Button("Demander", variant="primary")
                        agent_answer = gr.Markdown()
                        with gr.Accordion("Comment cette réponse a été construite",
                                          open=True):
                            agent_audit = gr.HTML()
                        gr.Markdown("**Cette réponse t'a-t-elle aidé ?**")
                        _feedback_row("conseiller", {"question": question})

                    with gr.Tab("Entreprises"):
                        gr.Markdown(
                            "Des entreprises de ton domaine, par lots de 20, chacune avec "
                            "l'adresse que l'entreprise publie elle-même sur son site pour "
                            "postuler. Le lien entre ton profil et chaque entreprise vient du "
                            "graphe : ton métier visé → son secteur d'activité (référentiel "
                            "ESCO–NACE de la Commission européenne) → les entreprises de ce "
                            "secteur (registre SIRENE). Aucune adresse n'est devinée.")
                        with gr.Row():
                            company_target = gr.Textbox(label="Métier visé",
                                                        placeholder="data scientist")
                            company_dep = gr.Textbox(label="Département (facultatif)",
                                                     placeholder="21", max_lines=1)
                        company_cv = gr.Textbox(
                            label="Ton CV (facultatif)", lines=4,
                            placeholder="Colle ton CV pour que chaque entreprise soit reliée "
                                        "à tes compétences, ou laisse vide pour utiliser le "
                                        "PDF importé.")
                        with gr.Row():
                            company_go = gr.Button("Trouver 20 entreprises", variant="primary")
                            company_more = gr.Button("20 de plus")
                            company_reset = gr.Button("Effacer l'historique", size="sm")
                        companies_out = gr.HTML()
                        gr.Markdown(
                            "### Lettre personnalisée\n"
                            "Choisis une entreprise du lot : le modèle local lit son site et "
                            "ton CV, et écrit une lettre pour elle. Chaque nom, sigle et "
                            "chiffre est vérifié contre ces deux sources ; ce qui n'y figure "
                            "pas est surligné.")
                        with gr.Row():
                            letter_pick = gr.Dropdown(label="Entreprise", choices=[], scale=3)
                            letter_go = gr.Button("Rédiger la lettre", variant="primary", scale=1)
                        letter_info = gr.HTML()
                        letter_box = gr.Textbox(label="Ta lettre (modifiable)", lines=12,
                                                show_copy_button=True)
                        letter_send = gr.HTML()
                        letter_url = gr.Textbox(visible=False)
                        with gr.Row():
                            send_go = gr.Button("Envoyer", variant="primary")
                            mark_go = gr.Button("J'ai postulé avec la lettre standard",
                                                size="sm")
                        sent_notice = gr.HTML()
                        gr.Markdown("**Ces entreprises te sont-elles utiles ?**")
                        _feedback_row("entreprises", {"target_job": company_target,
                                                      "departement": company_dep})

                    with gr.Tab("Suivi") as tracker_tab:
                        gr.Markdown(
                            "Tes candidatures, de l'envoi à la réponse. Sans réponse 10 jours "
                            "après ton dernier e-mail, une relance t'est proposée (deux au "
                            "plus). Quand une entreprise répond, note-le ici. Ce suivi reste "
                            "sur ton ordinateur (`data/platform/applications.json`).")
                        tracker_summary = gr.HTML()
                        tracker_table = gr.Dataframe(headers=TRACKER_HEADERS, interactive=False,
                                                     wrap=True)
                        with gr.Row():
                            tracker_pick = gr.Dropdown(label="Candidature", choices=[], scale=3)
                            tracker_status = gr.Dropdown(
                                label="Nouveau statut",
                                choices=["envoyée", "relancée", "entretien", "offre", "refus",
                                         "abandonnée"], scale=1)
                        tracker_note = gr.Textbox(label="Note (facultatif)",
                                                  placeholder="entretien jeudi 10 h, refus poli…",
                                                  max_lines=1)
                        with gr.Row():
                            tracker_save = gr.Button("Mettre à jour", variant="primary")
                            tracker_follow = gr.Button("Relancer")
                            tracker_remove = gr.Button("Retirer du suivi", size="sm")
                        tracker_url = gr.Textbox(visible=False)
                        tracker_notice = gr.HTML()
                        tracker_details = gr.HTML()

                    with gr.Tab("Performances"):
                        gr.Markdown(PERFORMANCE)

            with gr.Column(scale=1, min_width=210):
                gr.Markdown("**Réglages de l'onglet Expériences**")
                top_n = gr.Slider(3, 10, value=5, step=1, label="Métiers affichés")
                reranker = gr.Checkbox(value=use_reranker_default, label="Utiliser le re-ranker",
                                       info="Désactivé = étape 1 seule, pour comparer")
                threshold = gr.Slider(0.0, 0.9, value=ABSTAIN_BELOW, step=0.05,
                                      label="Seuil d'abstention",
                                      info="Sous cette confiance, répondre « incertain »")
                skills = gr.Checkbox(value=True, label="Afficher les compétences ESCO du métier")

        output = gr.HTML()
        with gr.Accordion("Comment ça marche, et ce que ça ne fait pas", open=False):
            gr.Markdown(LIMITS)

        inputs = [box, top_n, reranker, threshold, skills]
        run.click(analyse, inputs=inputs, outputs=output)
        box.submit(analyse, inputs=inputs, outputs=output)
        for control in (top_n, reranker, threshold, skills):
            control.change(analyse, inputs=inputs, outputs=output)
        # the import must re-run the matching, otherwise the panel keeps showing
        # the previous CV's results and the user reads them as the new answer
        extract.click(import_pdf, inputs=upload, outputs=[box, notice]).then(
            analyse, inputs=inputs, outputs=output)
        read_skills.click(render_skills, inputs=[target, pasted], outputs=skills_out)
        target.submit(render_skills, inputs=[target, pasted], outputs=skills_out)
        upload.change(lambda: ("", "", ""), outputs=[box, notice, output])
        ask.click(ask_agent, inputs=[question, agent_cv],
                  outputs=[agent_answer, agent_audit])
        company_inputs = [company_target, company_dep, company_cv]
        company_go.click(find_companies, inputs=company_inputs, outputs=companies_out).then(
            letter_choices, outputs=letter_pick)
        company_more.click(find_companies, inputs=company_inputs, outputs=companies_out).then(
            letter_choices, outputs=letter_pick)
        letter_go.click(compose_letter, inputs=[letter_pick, company_target, company_cv],
                        outputs=[letter_info, letter_box, letter_send, letter_url])
        letter_box.input(letter_link, inputs=[letter_box, letter_pick, company_target],
                         outputs=[letter_send, letter_url])
        # A mailto: link opens the mail app in the browser, so the click cannot
        # be seen by Python. The button does both: the JS opens the mail app,
        # then the Python handler records the application.
        open_mail = ("(url, ...rest) => { if (url) { window.location.href = url; } "
                     "return [url, ...rest]; }")
        tracker_outputs = [tracker_summary, tracker_table, tracker_pick]
        send_go.click(record_application,
                      inputs=[letter_url, letter_pick, company_target, letter_box],
                      outputs=[sent_notice, *tracker_outputs], js=open_mail)
        mark_go.click(mark_sent, inputs=[letter_pick, company_target],
                      outputs=[sent_notice, *tracker_outputs])
        tracker_tab.select(tracker_view, outputs=tracker_outputs)
        tracker_pick.change(application_details, inputs=tracker_pick,
                            outputs=[tracker_details, tracker_url, tracker_status])
        tracker_save.click(update_application, inputs=[tracker_pick, tracker_status, tracker_note],
                           outputs=[tracker_notice, *tracker_outputs, tracker_note]).then(
            application_details, inputs=tracker_pick,
            outputs=[tracker_details, tracker_url, tracker_status])
        tracker_follow.click(record_follow_up, inputs=[tracker_url, tracker_pick],
                             outputs=[tracker_notice, *tracker_outputs], js=open_mail).then(
            application_details, inputs=tracker_pick,
            outputs=[tracker_details, tracker_url, tracker_status])
        tracker_remove.click(remove_application, inputs=tracker_pick,
                             outputs=[tracker_notice, *tracker_outputs])
        company_reset.click(reset_company_history, outputs=companies_out)
        question.submit(ask_agent, inputs=[question, agent_cv],
                        outputs=[agent_answer, agent_audit])
    return demo


def main() -> int:
    global _USE_RERANKER
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--share", action="store_true", help="create a public gradio link")
    parser.add_argument("--no-reranker", action="store_true", help="load stage 1 only")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    _USE_RERANKER = not args.no_reranker
    print("chargement des modèles (environ 20 s la première fois)...", flush=True)
    matcher = get_matcher()
    print(f"prêt : {len(matcher.uris)} métiers, device={matcher.device}, "
          f"re-ranker={'actif' if matcher.reranker is not None else 'inactif'}", flush=True)

    build(use_reranker_default=_USE_RERANKER).launch(
        server_name=args.host, server_port=args.port, share=args.share,
        show_api=False, inbrowser=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
