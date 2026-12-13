"""The site assistant: "how do I...?" on any page, answered with links.

The model knows the platform only through PAGES below (what each page does and
how to use it) and the student's state (CV given or not, target job, number of
CVs). It answers in a few sentences and names the links that help, by their id
from a closed list: code turns the ids into real links, so no address can be
invented. External links are official pages only (the student's own data
export, public registers).
"""
from __future__ import annotations

from src.cv_pipeline.resume_import import _ask_json

PAGES = {
    "profil": ("/profil", "Étape 1 · Mon CV (CV analysé)",
               "Point de départ, étape 1 du menu. L'étudiant dépose son CV en PDF (lu puis supprimé du serveur) ou colle son texte, "
               "et écrit son métier visé. Tout le reste de la plateforme part de ce CV et de ce métier."),
    "cv": ("/cv", "Étape 1 · Mon CV (Mes CV mis en forme)",
           "Onglet « Mes CV mis en forme » de l'étape 1. Ses CV au format recommandé (une page, jusqu'à 20 CV par étudiant, par exemple un par type de poste). "
           "« Assemble ton CV » crée un CV à partir de plusieurs sources à la fois : CV en PDF (le sien, celui "
           "qu'Indeed ou Europass laisse télécharger), LinkedIn (le plus simple : sur son profil LinkedIn, "
           "« Plus » → « Enregistrer au format PDF », puis ajouter ce PDF ; coller l'adresse du profil donne un bouton "
           "pour l'ouvrir et met le lien dans le CV ; la plateforme ne lit jamais LinkedIn en ligne ; l'archive ZIP des données marche aussi), un nom GitHub, "
           "du texte libre. On peut aussi dupliquer un CV ou repartir du CV analysé."),
    "cv_editor": ("/cv", "Éditeur de CV",
                  "Ouvrir un CV depuis l'étape 1, onglet « Mes CV mis en forme ». À gauche les champs (en-tête, photo facultative, profil, compétences, "
                  "expériences, projets, formation, autres), l'espacement, le métier visé ; à droite l'aperçu PDF, "
                  "le bouton PDF pour télécharger, Enregistrer pour garder. Le panneau « Discuter avec Nemotron » "
                  "oriente le CV vers un métier : il propose des modifications (Appliquer / Ignorer), peut modifier "
                  "tous les champs, les liens et l'espacement, va chercher les projets des autres CV et de GitHub, "
                  "et refuse ce qui n'est ni dans le CV ni dans ce que l'étudiant a dit."),
    "metiers": ("/metiers", "Étape 2 · Mes atouts (expériences en métiers)",
                "Onglet de l'étape 2. Chaque expérience du CV reliée à un métier du référentiel européen ESCO (3 039 métiers)."),
    "competences": ("/competences", "Étape 2 · Mes atouts (compétences et manques)",
                    "Étape 2 du menu. Les compétences du CV comparées aux compétences essentielles du métier visé : couvertes, "
                    "déduites de l'expérience (avec la phrase qui le prouve) et à acquérir. Bouton Analyser."),
    "conseiller": ("/conseiller", "Conseiller",
                   "Un agent qui répond aux questions sur le parcours : il lit le CV, compare au métier visé, "
                   "cherche des entreprises dans le graphe ; l'audit sous chaque réponse montre ce qu'il a consulté."),
    "entreprises": ("/entreprises", "Étape 3 · Où postuler",
                    "Étape 3 du menu. La liste de toutes les entreprises du domaine du métier visé (registre SIRENE, "
                    "6 salariés et plus), les plus proches du département d'abord, en trois niveaux : « par e-mail » "
                    "(adresse publiée sur leur site, jamais devinée), « sur leur site » (site vérifié, postuler sur leur "
                    "page carrières), « du registre » (pas encore vérifiée). Cliquer une entreprise ouvre ses détails et "
                    "les boutons : Rédiger ma lettre, Lettre standard, J'ai postulé. « Trouver plus d'adresses » vérifie "
                    "d'autres sites ; « Ajouter une entreprise » en ajoute une connue ; un menu Pays pour l'étranger."),
    "candidatures": ("/candidatures", "Étape 4 · Mes candidatures",
                     "Étape 4 du menu. Le suivi des candidatures envoyées depuis l'étape 3 : statut (envoyée, relancée, entretien, "
                     "offre, refus), relance proposée après 10 jours sans réponse (deux au plus), taux de réponse."),
    "performances": ("/performances", "Pour le jury",
                     "Lien en bas du menu. Le fonctionnement et les chiffres mesurés de la plateforme (qualité de la recherche, du modèle, temps de réponse)."),
}
EXTERNAL = {
    "linkedin_export": ("https://www.linkedin.com/mypreferences/d/download-my-data",
                        "LinkedIn : télécharger tes données",
                        "La page LinkedIn où demander l'archive ZIP de ses données (plus long que le PDF du profil)."),
    "esco": ("https://esco.ec.europa.eu/fr", "Le référentiel ESCO",
             "Le référentiel européen des métiers et compétences utilisé par la plateforme."),
    "annuaire_entreprises": ("https://annuaire-entreprises.data.gouv.fr", "Annuaire des entreprises (État)",
                             "Le registre public pour vérifier une entreprise (SIREN, adresse)."),
    "github": ("https://github.com", "GitHub", "Pour créer ou retrouver son compte GitHub."),
}

SYSTEM = """Tu es l'assistant du site d'une plateforme d'orientation professionnelle (stages et emplois,
pas de formations). Tu aides l'étudiant à utiliser le site : où aller, quoi cliquer, dans quel ordre.

Règles :
- Ne parle QUE des pages et fonctions décrites ci-dessous ; si quelque chose n'existe pas, dis-le simplement.
- Réponds en français, tutoiement, 2 à 5 phrases, concrètes (« va dans Mes CV, clique sur… »).
- Tiens compte de l'état de l'étudiant (s'il n'a pas encore donné son CV, commence par Mon profil).
- Donne les liens utiles par leur identifiant dans "links" (1 à 3), pris dans la liste ; jamais d'adresse inventée.

Réponds en JSON : {"message": "...", "links": ["identifiant", ...]}"""

SCHEMA = {"type": "object", "properties": {"message": {"type": "string"},
                                           "links": {"type": "array", "items": {"type": "string"}}},
          "required": ["message", "links"]}


def _site() -> str:
    lines = ["PAGES DU SITE (identifiant : nom — ce qu'on y fait) :"]
    lines += [f"- {key} : {title} — {what}" for key, (_, title, what) in PAGES.items()]
    lines.append("LIENS EXTERNES :")
    lines += [f"- {key} : {title} — {what}" for key, (_, title, what) in EXTERNAL.items()]
    return "\n".join(lines)


def _state(state: dict) -> str:
    page = next((title for key, (path, title, _) in PAGES.items() if state.get("page") == path), state.get("page", ""))
    return (f"ÉTAT DE L'ÉTUDIANT : page actuelle « {page} » ; CV dans Mon profil : "
            f"{'oui' if state.get('has_cv') else 'non'} ; métier visé : « {state.get('target_job') or 'aucun'} » ; "
            f"CV au format recommandé : {state.get('resumes', 0)}.")


def links(ids) -> list[dict]:
    """Ids from the model -> real links; unknown ids are dropped."""
    out, seen = [], set()
    for key in ids if isinstance(ids, list) else []:
        key = str(key).strip()
        if key in seen:
            continue
        if key in PAGES:
            out.append({"label": PAGES[key][1], "path": PAGES[key][0]})
        elif key in EXTERNAL:
            out.append({"label": EXTERNAL[key][1], "url": EXTERNAL[key][0]})
        else:
            continue
        seen.add(key)
    return out[:3]


def answer(question: str, history: list[dict], state: dict, reasoner) -> dict:
    conversation = "\n".join(f"{'Étudiant' if m.get('role') == 'user' else 'Assistant'} : {m.get('content', '')}"
                             for m in (history or [])[-6:])
    user = f"{_site()}\n\n{_state(state)}\n\nCONVERSATION :\n{conversation}\nÉtudiant : {question}"
    reply = _ask_json(reasoner, SYSTEM, user, SCHEMA)
    if not isinstance(reply, dict) or not str(reply.get("message") or "").strip():
        raise ValueError("Pas de réponse lisible ; reformule ta question.")
    return {"message": str(reply["message"]).strip(), "links": links(reply.get("links"))}


__all__ = ["answer", "links", "PAGES", "EXTERNAL"]
