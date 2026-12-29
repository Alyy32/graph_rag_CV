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
           "Onglet « Mes CV mis en forme » de l'étape 1. Pas de CV ? Le bouton « Crée-le en parlant » ouvre une "
           "conversation : l'étudiant raconte son parcours (au micro ou au clavier) et l'assistant écrit le CV. Ses CV au format recommandé (une page, jusqu'à 20 CV par étudiant, par exemple un par type de poste). "
           "« Assemble ton CV » crée un CV à partir de plusieurs sources à la fois : CV en PDF (le sien, celui "
           "qu'Indeed ou Europass laisse télécharger), un nom GitHub, "
           "du texte libre. On peut aussi dupliquer un CV ou repartir du CV analysé."),
    "cv_editor": ("/cv", "Éditeur de CV",
                  "Ouvrir un CV depuis l'étape 1, onglet « Mes CV mis en forme ». À gauche les champs (en-tête, photo facultative, profil, compétences, "
                  "expériences, projets, formation, autres), l'espacement, le métier visé ; à droite l'aperçu PDF, "
                  "le bouton PDF pour télécharger, Enregistrer pour garder. Le panneau « Assistant » (on peut y joindre photos, PDF, présentations, Word, Excel) "
                  "oriente le CV vers un métier : il propose des modifications (Appliquer / Ignorer), peut modifier "
                  "tous les champs, les liens et l'espacement, va chercher les projets des autres CV et de GitHub, "
                  "construit un CV vide à partir de ce que l'étudiant raconte (bouton micro pour parler), "
                  "et refuse ce qui n'est ni dans le CV ni dans ce que l'étudiant a dit."),
    "metiers": ("/metiers", "Étape 2 · Mes compétences (expériences en métiers)",
                "Onglet de l'étape 2. Chaque expérience du CV reliée à un métier du référentiel européen ESCO (3 039 métiers)."),
    "competences": ("/competences", "Étape 2 · Mes compétences (ce que tu as, ce qui manque)",
                    "Étape 2 du menu. Les compétences du CV comparées aux compétences essentielles du métier visé : couvertes, "
                    "déduites de l'expérience (avec la phrase qui le prouve) et à acquérir. Bouton Analyser."),
    "conseiller": ("/conseiller", "Conseiller",
                   "Un agent qui répond aux questions sur le parcours : il lit le CV, compare au métier visé, "
                   "cherche des entreprises dans le graphe ; l'audit sous chaque réponse montre ce qu'il a consulté."),
    "entreprises": ("/entreprises", "Étape 3 · Où postuler",
                    "Étape 3 du menu. La liste de toutes les entreprises du domaine du métier visé (registre SIRENE, "
                    "6 salariés et plus), les plus proches du département d'abord, en deux niveaux : « par e-mail » "
                    "(adresse publiée sur leur site, jamais devinée), « sur leur site » (site vérifié, postuler sur leur "
                    "page carrières). Cliquer une entreprise ouvre ses détails et "
                    "les boutons : Écrire mon e-mail, E-mail standard, J'ai postulé. Le CV n'est joint tout seul que si la boîte est connectée dans la Messagerie ; sinon l'étudiant le joint lui-même et clique J'ai postulé. « Trouver plus d'adresses » vérifie "
                    "d'autres sites ; « Ajouter une entreprise » en ajoute une connue ; un menu Pays pour l'étranger."),
    "candidatures": ("/candidatures", "Étape 4 · Mes candidatures",
                     "Étape 4 du menu. Le suivi des candidatures envoyées depuis l'étape 3 : statut (envoyée, relancée, entretien, "
                     "offre, refus), relance proposée après 10 jours sans réponse (deux au plus), taux de réponse. "
                     "Recherche, filtre par période et tri en haut de la liste."),
    "messagerie": ("/messagerie", "Messagerie",
                   "Lien sous les étapes dans le menu. L'étudiant connecte sa propre boîte mail sans quitter le site : "
                   "Gmail (connexion Google), Outlook / Hotmail / Office 365 (connexion Microsoft), ou « Une autre boîte » "
                   "(boîte de l'école, Yahoo, Orange, Free, iCloud) avec son adresse et un mot de passe d'application. Ensuite ses "
                   "e-mails partent de son adresse avec son CV en PDF, et la boîte ne montre que ses candidatures et les "
                   "réponses des entreprises : dossiers (réponses reçues, sans réponse, à relancer, entretiens et offres), "
                   "recherche et période. L'assistant lit chaque réponse (ce qu'ils veulent, quoi faire, un brouillon), "
                   "propose la suite pendant qu'il écrit (touche Tab) et corrige l'e-mail (« Améliorer »). Déconnexion à tout moment."),
    "performances": ("/performances", "Pour le jury",
                     "Lien en bas du menu. Le fonctionnement et les chiffres mesurés de la plateforme (qualité de la recherche, du modèle, temps de réponse)."),
}
EXTERNAL = {
    "esco": ("https://esco.ec.europa.eu/fr", "Le référentiel ESCO",
             "Le référentiel européen des métiers et compétences utilisé par la plateforme."),
    "annuaire_entreprises": ("https://annuaire-entreprises.data.gouv.fr", "Annuaire des entreprises (État)",
                             "Le registre public pour vérifier une entreprise (SIREN, adresse)."),
    "github": ("https://github.com", "GitHub", "Pour créer ou retrouver son compte GitHub."),
}

SYSTEM = """Tu es l'assistant du site d'une plateforme d'orientation professionnelle (stages et emplois,
pas de formations). Tu aides l'étudiant à utiliser le site : où aller, quoi cliquer, dans quel ordre.

D'abord, classe la question dans "scope" :
- "site" : comment utiliser la plateforme (pages, boutons, étapes, CV, compétences, entreprises, candidatures,
  messagerie, compte, confidentialité) ;
- "carriere" : un conseil de carrière ou de candidature sur le fond (quel métier, comment réussir un entretien,
  quoi mettre dans un e-mail de candidature) : c'est le rôle du Conseiller, pas le tien ;
- "hors_sujet" : tout le reste (culture générale, devoirs, calculs, code, actualité, blagues, poèmes, santé...).
Pour "carriere" et "hors_sujet", laisse "message" vide : la plateforme répond elle-même.

Règles (pour "site") :
- Ne parle QUE des pages et fonctions décrites ci-dessous ; si quelque chose n'existe pas, dis-le simplement.
- La plateforme ne lit pas LinkedIn : sans CV, l'étudiant crée le sien en parlant à l'assistant (étape 1).
- Réponds en français, tutoiement, 2 à 5 phrases, concrètes (« va dans Mes CV, clique sur… »).
- Tiens compte de l'état de l'étudiant (s'il n'a pas encore donné son CV, commence par Mon profil).
- Donne les liens utiles par leur identifiant dans "links" (1 à 3), pris dans la liste ; jamais d'adresse inventée.

Réponds en JSON : {"scope": "site|carriere|hors_sujet", "message": "...", "links": ["identifiant", ...]}"""

SCHEMA = {"type": "object", "properties": {"scope": {"type": "string", "enum": ["site", "carriere", "hors_sujet"]},
                                           "message": {"type": "string"},
                                           "links": {"type": "array", "items": {"type": "string"}}},
          "required": ["scope", "message", "links"]}

# what the copilot says outside its role: written here, never by the model
OFF_TOPIC = "Je ne peux pas répondre à ce genre de questions : je suis là uniquement pour te guider sur le site."
CAREER = ("Je suis là uniquement pour te guider sur le site. Pour un conseil de carrière comme celui-ci, "
          "pose ta question au Conseiller : il s'appuie sur ton CV.")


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
    if not isinstance(reply, dict):
        raise ValueError("Pas de réponse lisible ; reformule ta question.")
    scope = str(reply.get("scope") or "").strip().lower()
    if scope == "hors_sujet":
        return {"message": OFF_TOPIC, "links": [], "scope": "hors_sujet"}
    if scope == "carriere":
        return {"message": CAREER, "links": links(["conseiller"]), "scope": "carriere"}
    if not str(reply.get("message") or "").strip():
        raise ValueError("Pas de réponse lisible ; reformule ta question.")
    return {"message": str(reply["message"]).strip(), "links": links(reply.get("links")), "scope": "site"}


__all__ = ["answer", "links", "PAGES", "EXTERNAL"]

# LinkedIn is not a source (removed 2026-12-13): the assistant must not send students there.
