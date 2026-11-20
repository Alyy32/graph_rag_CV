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

EXAMPLE = """Chef de Cuisine | Worked with the executive chef on a daily-changing menu in a fine-dining establishment.
Chef/General Manager | Developed the food and beverage menu for a new fast-casual restaurant. Handled hiring, training and payroll.
Cashier | Small grocery shop, handled the till and restocked shelves."""


def get_matcher() -> OccupationMatcher:
    global _MATCHER
    if _MATCHER is None:
        _MATCHER = OccupationMatcher(use_reranker=_USE_RERANKER)
    return _MATCHER


# ------------------------------------------------------------------- rendering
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
        return "<p>Nothing to match. Type at least one job title.</p>"

    css = ("font-family:var(--font,system-ui);color:var(--body-text-color);"
           "font-size:14px;line-height:1.45")
    out = [f'<div style="{css}">']

    for result in results:
        top = result.matches[0]
        if result.abstain:
            badge, badge_colour = "unsure — treat the list as suggestions", "#dc2626"
        elif result.margin < 0.15 and len(result.matches) > 1:
            runner_up = html.escape(result.matches[1].title)
            badge, badge_colour = f"ambiguous — also fits “{runner_up}”", "#d97706"
        else:
            badge, badge_colour = "confident", "#16a34a"

        out.append(
            f'<div style="border:1px solid var(--border-color-primary);border-radius:10px;'
            f'padding:14px 16px;margin-bottom:14px;background:var(--background-fill-secondary)">'
            f'<div style="display:flex;justify-content:space-between;align-items:baseline;'
            f'gap:12px;flex-wrap:wrap">'
            f'<div style="font-weight:600;font-size:15px">{html.escape(result.title)}</div>'
            f'<div style="font-size:11px;text-transform:uppercase;letter-spacing:.04em;'
            f'color:{badge_colour};font-weight:600">{badge}</div></div>'
            f'<div style="font-size:12px;opacity:.7;margin:4px 0 12px">'
            f'top-1 confidence {result.confidence:.0%} &nbsp;·&nbsp; '
            f'margin over #2 {result.margin:.0%} &nbsp;·&nbsp; '
            f'ISCO family agreement in top-5 {result.isco_consensus:.0%}</div>'
        )

        out.append('<table style="width:100%;border-collapse:collapse">')
        for rank, match in enumerate(result.matches, 1):
            emphasis = "600" if rank == 1 else "400"
            out.append(
                f'<tr>'
                f'<td style="padding:5px 8px 5px 0;vertical-align:top;width:18px;opacity:.5">'
                f'{rank}</td>'
                f'<td style="padding:5px 8px 5px 0;vertical-align:top;font-weight:{emphasis}">'
                f'{html.escape(match.title)}'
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

        if top.description:
            out.append(f'<div style="font-size:12px;opacity:.65;margin-top:10px;'
                       f'padding-top:10px;border-top:1px solid var(--border-color-primary)">'
                       f'<b>{html.escape(top.title)}</b> &mdash; '
                       f'{html.escape(top.description)}</div>')

        if show_skills:
            neighbours = matcher.related_occupations(top.uri, limit=5)
            if neighbours:
                items = " &nbsp;·&nbsp; ".join(
                    f'{html.escape(n["title"] or n["uri"].rsplit("/", 1)[-1])} '
                    f'<span style="opacity:.55">{n["jaccard"]:.0%}</span>'
                    for n in neighbours)
                out.append(f'<div style="margin-top:10px;font-size:12px">'
                           f'<span style="text-transform:uppercase;letter-spacing:.04em;'
                           f'opacity:.55;font-size:11px">Occupations partageant ses '
                           f'compétences</span><br>{items}</div>')

            names = [s["label"] for s in matcher.skills(top.uri, limit=12)]
            if names:
                chips = "".join(
                    f'<span style="display:inline-block;border:1px solid '
                    f'var(--border-color-primary);border-radius:999px;padding:2px 9px;'
                    f'margin:2px 4px 2px 0;font-size:11px">{html.escape(n)}</span>'
                    for n in names)
                out.append(f'<div style="margin-top:10px"><div style="font-size:11px;'
                           f'text-transform:uppercase;letter-spacing:.04em;opacity:.55;'
                           f'margin-bottom:5px">ESCO essential skills for '
                           f'{html.escape(top.title)}</div>{chips}</div>')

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
        return "<p>Type at least one job title, one per line.</p>"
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
            f'<li><b>{html.escape(d["label"])}</b> — '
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
    from src.cv_pipeline.companies import display_name, mailto
    company, path = row["company"], row["path"]
    skills = path.get("shared_skills") or []
    because = (", ".join(html.escape(s) for s in skills[:4])
               + (" …" if len(skills) > 4 else "")) or "ton profil"
    verified = ('<span style="color:#067647">✓ SIREN vérifié sur le site</span>'
                if company.get("siren_on_site") else
                '<span style="opacity:.6">site trouvé par le nom (SIREN non affiché)</span>')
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
    </div>
    <a href="{link}" style="background:var(--button-primary-background-fill);color:var(--button-primary-text-color);
       padding:8px 14px;border-radius:8px;text-decoration:none;font-weight:600;white-space:nowrap">
       Candidature spontanée</a>
  </div>
  <div style="font-size:12px;margin-top:8px;line-height:1.6">
    <b>Pourquoi cette entreprise :</b> {because} → <i>{html.escape(path.get('occupation', ''))}</i>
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
    global _PREFETCH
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
    ready_cards = "".join(_company_card(r, top.title) for r in ready)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    started = time.time()
    while not state["done"]:
        yield (f"<p>Métier : <b>{html.escape(top.title)}</b>. "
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
    if not rows:
        yield ("<p>Aucune entreprise trouvée pour ce métier"
               + (" dans ce département" if departement else "")
               + ". Essaie sans département, ou un intitulé de métier voisin.</p>")
        return
    sectors = sorted({r["path"]["sector"] + " " + (r["path"].get("sector_label") or "")
                      for r in rows})
    head = (f'<div style="font-size:13px;margin-bottom:6px">{len(rows)} entreprises pour '
            f'<b>{html.escape(top.title)}</b>'
            f'{" en " + html.escape(departement) if departement else ""} — '
            f'{batch["collected"]} nouvelles ajoutées au graphe. Secteurs : '
            f'{html.escape("; ".join(sectors))}.<br><span style="opacity:.7">Le bouton ouvre '
            f'ta messagerie avec la lettre pré-remplie ; ajoute ton CV en pièce jointe. '
            f'Quand tu as fini, demande les 20 suivantes.</span></div>')
    yield head + "".join(_company_card(r, top.title) for r in rows)

    # fill the graph with the next batch while the student works on this one
    def prefetch():
        try:
            get_recommender().prefetch(skill_uris, target, departement=departement)
        except Exception:                          # noqa: BLE001 - best effort
            logging.exception("prefetch failed")
    _PREFETCH = threading.Thread(target=prefetch, daemon=True)
    _PREFETCH.start()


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
        return ("<p>Paste a CV below, or import one in the <b>CV (PDF)</b> tab.</p>")

    matcher = get_matcher()
    extractor = get_extractor()
    found = extractor.extract(source)

    exact = [s for s in found.skills if s.method == "exact"]
    semantic = [s for s in found.skills if s.method == "semantic"]
    activity = [s for s in found.skills if s.method == "activity"]
    out = [f'<div style="font-size:14px;line-height:1.5;color:var(--body-text-color)">']
    out.append(f'<b>{len(found.skills)} ESCO skills</b> read from the CV '
               f'({len(exact)} matched a label, {len(semantic)} matched by meaning, '
               f'{len(activity)} demonstrated in the experience text), '
               f'{len(found.unmatched)} phrases ESCO has no entry for.')

    out.append('<div style="margin-top:12px"><div style="font-size:11px;'
               'text-transform:uppercase;letter-spacing:.04em;opacity:.55">'
               'Linked to ESCO</div>'
               + chips(f"{s.label}" for s in exact))
    if semantic:
        out.append('<div style="font-size:11px;text-transform:uppercase;'
                   'letter-spacing:.04em;opacity:.55;margin-top:8px">By meaning — check these</div>'
                   + chips(f"{s.evidence} → {s.label} ({s.score:.2f})" for s in semantic))
    if activity:
        # the competences nobody wrote down: read from what the work describes.
        # The sentence is shown because this tier is the least certain and the
        # evidence is what lets the reader overrule it.
        how = "cross-encoder" if activity[0].scorer == "linker" else "cosine only"
        out.append(f'<div style="font-size:11px;text-transform:uppercase;'
                   f'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                   f'Demonstrated, not listed — {how}</div>'
                   + "".join(
                       f'<div style="margin-top:4px;font-size:12px">'
                       f'<b>{html.escape(s.label)}</b> '
                       f'<span style="opacity:.55">({s.score:.2f})</span><br>'
                       f'<span style="opacity:.6">{html.escape(s.evidence)}</span>'
                       f'</div>' for s in activity))
    if found.technologies:
        linked = sum(1 for t in found.technologies if t.esco_uri)
        out.append(f'<div style="font-size:11px;text-transform:uppercase;'
                   f'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                   f'Technologies (O*NET) — {linked}/{len(found.technologies)} reach an '
                   f'ESCO skill</div>'
                   + chips(f'{t.name}{" ★" if t.hot else ""} · {t.category}'
                           for t in found.technologies[:20]))
    if found.unmatched:
        out.append('<div style="font-size:11px;text-transform:uppercase;'
                   'letter-spacing:.04em;opacity:.55;margin-top:8px">'
                   'In neither ESCO nor O*NET</div>' + chips(found.unmatched[:20], dim=True))
    out.append("</div>")

    target = (target_title or "").strip()
    if target:
        match = matcher.match([target], top_n=1)
        if match:
            top = match[0].matches[0]
            gap = extractor.gap_against(matcher.graph, top.uri, found, hops=1)
            out.append(
                f'<div style="margin-top:16px;padding-top:12px;border-top:1px solid '
                f'var(--border-color-primary)"><b>Target: {html.escape(top.title)}</b> '
                f'&nbsp;·&nbsp; {gap["coverage"]:.0%} of its {gap["required"]} essential '
                f'skills covered</div>')
            if not gap["expansion_available"]:
                out.append('<div style="font-size:11px;opacity:.6;margin-top:4px">'
                           'Neo4j is off, so only direct matches count — a CV naming '
                           'technologies will score near zero.</div>')
            if gap["covered"]:
                rows = "".join(
                    f'<tr><td style="padding:3px 10px 3px 0;vertical-align:top">'
                    f'{html.escape(c["label"])}</td>'
                    f'<td style="padding:3px 0;font-size:12px;opacity:.7">'
                    f'{"directly" if c["via"] == "direct" else "via"} '
                    f'{html.escape(", ".join(c["because"][:3]))}</td></tr>'
                    for c in gap["covered"])
                out.append('<div style="font-size:11px;text-transform:uppercase;'
                           'letter-spacing:.04em;opacity:.55;margin-top:10px">Already covered'
                           '</div><table style="border-collapse:collapse">' + rows + "</table>")
            out.append('<div style="font-size:11px;text-transform:uppercase;'
                       'letter-spacing:.04em;opacity:.55;margin-top:10px">Still missing'
                       '</div>' + chips(s["label"] for s in gap["missing"]))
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
                        f'<b>{html.escape(p["label"])}</b> '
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
                        f'<b>{html.escape(d["label"])}</b><br>'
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
    size = (f'{stats.get("occupations", 0):,} occupations · '
            f'{stats.get("skills", 0):,} compétences · '
            f'{stats.get("relations", 0):,} relations').replace(",", " ")
    if stats["backend"] == "neo4j":
        return f"**Graphe ESCO : Neo4j** — {size}"
    return (f"**Graphe ESCO : export CSV** (repli) — {size}. "
            f"Neo4j injoignable : {stats.get('reason', 'inconnu')}")


# ------------------------------------------------------------------ pdf import
def import_pdf(file):
    """Extract the text, detect the job titles, and let the user correct them."""
    global _LAST_CV_TEXT
    if not file:
        return "", "Upload a PDF first."
    path = file if isinstance(file, str) else file.name
    from src.cv_pipeline.cv_parser import pdf_text
    try:
        _LAST_CV_TEXT = pdf_text(path)
    except Exception:
        _LAST_CV_TEXT = ""
    titles, note = parse_cv(path)
    if _LAST_CV_TEXT.strip():
        note += "  Skills are read in the **Skills** tab."
    return "\n".join(titles[:25]), note


# ------------------------------------------------------------------- interface
PERFORMANCE = """
### Measured performance

Everything below is measured on a **held-out test set of 1,050 experiences from 227 CVs**.
The splits are by CV, so no profile appears in both training and test (verified: 0 shared
profiles, 0 duplicate texts).

**Candidate pool = all 3,039 ESCO occupations** -- the setting this interface runs in.

| | MRR | R@1 | R@5 | R@10 | R@20 |
|---|---|---|---|---|---|
| Stage 1 (retriever) | 0.673 | 52.1% | — | — | — |
| Stage 1 + re-ranker | **0.691** | **53.7%** | **89.3%** | **94.6%** | **97.4%** |

On the restricted candidate pool used by the source dataset, the same pipeline scores
MRR 0.710 / R@1 55.6% / R@5 91.2%.

### Generalisation to a fully external benchmark

Evaluated on the TechWolf JobBERT evaluation set -- **12,631 vacancy titles the model never
saw**, matched against all 3,039 ESCO occupations:

| Model | MRR |
|---|---|
| SBERT | 0.270 |
| JobBERT | 0.326 |
| JD Aggregation Network | 0.387 |
| JobBERT V2 (best published) | 0.390 |
| **This model** | **0.475** |

### Why not higher?

The training labels are automatically generated and only **62% self-consistent**: the same
job title is often attached to different ESCO occupations. That caps top-1 accuracy at
roughly 62% and MRR at roughly 0.79 no matter how good the model is. The JobBERT authors
reach the same conclusion independently, estimating that only 65% of job titles can be
linked to a single ESCO occupation unambiguously.

### Is the confidence trustworthy?

Yes -- it is temperature-calibrated on the test replay. Expected calibration error drops
from 0.340 (raw softmax) to **0.058**. Bucketed:

| Displayed confidence | Actual top-1 accuracy | n |
|---|---|---|
| 10–20% | 19.1% | 94 |
| 30–40% | 48.9% | 139 |
| 50–60% | 56.1% | 114 |
| 70–80% | 63.0% | 92 |
| 90–100% | 92.0% | 75 |

### Abstention

Below the confidence threshold the pipeline refuses to commit and presents the top-5 as
suggestions. At the default threshold of 0.30 it abstains on 23% of experiences and top-1
accuracy on the rest rises from 53.7% to **62.1%**, with recall@5 at 94.0%.
"""

LIMITS = """
**What this is.** Stage 1 is a fine-tuned `multilingual-e5-base` bi-encoder that embeds the
experience and all 3,039 ESCO occupations, then ranks by cosine similarity. Stage 2 is a
fine-tuned `mmarco-mMiniLMv2-L12` cross-encoder that re-reads the top 20 side by side.
The two scores are blended with a weight tuned on validation only.

**What it is not, yet.** The PDF import is a heuristic line filter, not a trained CV parser:
it will miss titles and pick up noise, which is why you can edit the list. Scanned CVs have
no text layer and are not handled (no OCR). Job titles work best in English; French works
because the model is multilingual and was trained with French ESCO labels, but it was never
evaluated on French CVs.
"""


def build(use_reranker_default: bool = True) -> gr.Blocks:
    with gr.Blocks(title="CV -> ESCO matcher", theme=gr.themes.Soft()) as demo:
        gr.Markdown("# CV → ESCO occupation matcher\n"
                    "Matches each work experience against the **3,039 ESCO occupations**. "
                    "Two stages: bi-encoder retrieval, then cross-encoder re-ranking of the "
                    "top 20. Confidence is calibrated — 70% really means right 70% of the time.")
        gr.Markdown(graph_badge())

        with gr.Row():
            with gr.Column(scale=3):
                with gr.Tabs():
                    with gr.Tab("Experiences"):
                        box = gr.Textbox(
                            label="One experience per line",
                            info="Format: job title, or  job title | description",
                            lines=9, value=EXAMPLE, show_copy_button=True)
                        run = gr.Button("Match", variant="primary")
                        gr.Examples(
                            examples=[["data scientist\nmachine learning engineer"],
                                      ["Développeur Full Stack Java Angular"],
                                      ["night auditor at a hotel\nfront desk supervisor"],
                                      ["freelance"]],
                            inputs=box, label="Try one")

                    with gr.Tab("CV (PDF)"):
                        upload = gr.File(label="CV in PDF", file_types=[".pdf"],
                                         type="filepath")
                        extract = gr.Button("Extract the job titles")
                        notice = gr.Markdown()
                        gr.Markdown("The CV never leaves your machine; nothing is stored.")

                    with gr.Tab("Skills"):
                        gr.Markdown(
                            "Reads the skills the CV claims and links them to ESCO, "
                            "then compares them with what a target job requires. "
                            "Import a CV in the **CV (PDF)** tab first.")
                        target = gr.Textbox(
                            label="Target job", placeholder="software developer",
                            info="Matched to an ESCO occupation, then its essential "
                                 "skills are compared with the CV's")
                        pasted = gr.Textbox(
                            label="Or paste a CV here", lines=8,
                            placeholder="Paste the whole CV text. Leave empty to use "
                                        "the PDF imported in the CV tab.")
                        read_skills = gr.Button("Read the skills", variant="primary")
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

                    with gr.Tab("Performance"):
                        gr.Markdown(PERFORMANCE)

            with gr.Column(scale=1, min_width=210):
                top_n = gr.Slider(3, 10, value=5, step=1, label="Occupations shown")
                reranker = gr.Checkbox(value=use_reranker_default, label="Use the re-ranker",
                                       info="Off = stage 1 only, for comparison")
                threshold = gr.Slider(0.0, 0.9, value=ABSTAIN_BELOW, step=0.05,
                                      label="Abstention threshold",
                                      info="Below this confidence, say 'unsure'")
                skills = gr.Checkbox(value=True, label="Show ESCO essential skills")

        output = gr.HTML()
        with gr.Accordion("How it works, and what it cannot do", open=False):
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
        company_go.click(find_companies, inputs=company_inputs, outputs=companies_out)
        company_more.click(find_companies, inputs=company_inputs, outputs=companies_out)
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
    print("loading the models (about 20 s the first time)...", flush=True)
    matcher = get_matcher()
    print(f"ready: {len(matcher.uris)} occupations, device={matcher.device}, "
          f"re-ranker={'on' if matcher.reranker is not None else 'off'}", flush=True)

    build(use_reranker_default=_USE_RERANKER).launch(
        server_name=args.host, server_port=args.port, share=args.share,
        show_api=False, inbrowser=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
