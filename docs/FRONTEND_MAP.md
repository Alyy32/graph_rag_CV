# Carte de l'interface (frontend Angular)

Code : `frontend/src/app/`. Compilée dans `frontend/dist/frontend/browser/`, servie par l'API FastAPI.

## Les étapes du menu (dans l'ordre de l'étudiant)

| Étape | Page | Route | Ce qu'on y fait | Appels principaux |
|---|---|---|---|---|
| 1 · Mon CV | `pages/profile/profile` | `/profil` | Dépose le CV (PDF ou texte), le métier visé, la liste des entreprises trouvées en arrière-plan, la garde du CV dans le profil | `/cv/objective`, `/resumes/import/*`, `/me/profile` |
| 1 · Mes CV | `pages/resumes/resumes` | `/cv` | Liste des CV (modifier, dupliquer, supprimer), création d'un CV vide, de l'exemple, à partir de plusieurs sources | `/resumes`, `/resumes/import/mix` |
| 1 · Éditeur de CV | `pages/resumes/resume-editor` | `/cv/:id` | Édition d'un CV, aperçu PDF, photo, relecture ligne par ligne | `/resumes/:id`, `/resumes/render`, `/resumes/review`, `/resumes/chat` |
| 2 · Mes compétences | `pages/skills/skills` | `/competences` | Compétences du CV comparées à celles du métier visé | `/skills` |
| 2 · Métiers | `pages/occupations/occupations` | `/metiers` | Métiers proches des expériences du CV | `/occupations/match`, `/occupations/resolve` |
| 3 · Où postuler | `pages/companies/companies` | `/entreprises` | Liste des entreprises par e-mail ou par site, filtres, fiche, lettre | `/companies/catalogue`, `/companies/search`, `/companies/add`, `/companies/:siren/invalid`, `/letters` |
| 3 · Offres | `pages/offers/offers` | `/offres` | Offres de stage ou d'alternance par métier | `/offers/search` |
| 4 · Mes candidatures | `pages/applications/applications` | `/candidatures` | Suivi des candidatures, statut, relance, préparation d'entretien | `/applications`, `/applications/:id/*` |

## Autres pages

| Page | Route | Rôle |
|---|---|---|
| `pages/home/home` | `/` | Accueil visiteur : présentation, statistiques, inscription |
| `pages/auth/login` | `/connexion` | Connexion (e-mail ou Google) |
| `pages/auth/register` | `/inscription` | Création de compte |
| `pages/auth/forgot` | `/mot-de-passe-oublie` | Demande du code de réinitialisation par e-mail |
| `pages/auth/reset` | `/reinitialiser` | Code à 6 chiffres + nouveau mot de passe |
| `pages/account/account` | `/compte` | Mon profil : photo, nom, mot de passe, suppression du compte |
| `pages/advisor/advisor` | `/conseiller` | Questions de carrière (le conseiller) |
| `pages/legal/privacy` | `/confidentialite` | Données gardées, sources réutilisées |
| `pages/performance/performance` | `/performances` | Chiffres pour le jury |
| `pages/admin/admin` | `/admin` | Administration (comptes, activité), réservée aux admins |

## Composants partagés (`shared/`)

- `copilot-bar` : la bande de conseils en haut de chaque étape (ce que l'étudiant doit faire ensuite).
- `site-help` : le bouton flottant « Copilote » (aide sur le site, liens vers les pages).
- `section-tabs` : les onglets d'une même étape.
- `target-job` : le champ du métier visé, avec ses suggestions ESCO.
- `feedback` : « Cette liste t'est-elle utile ? ».
- `need-profile` : le message « ajoute ton CV d'abord » sur les pages qui en ont besoin.
- `theme-toggle` (clair / sombre) et `lang-switch` (FR / EN / AR).

## Services (`core/`)

- `api.ts` : tous les appels à l'API (une méthode par endpoint).
- `auth.ts` : le compte connecté, sa photo, les gardes des pages.
- `profile.ts` : le CV, le métier visé, le département, gardés dans le navigateur.
- `account-sync.ts` : la synchronisation du profil avec le compte (si « garder mon CV » est coché).
- `scout.ts` : cherche les entreprises pendant que l'étudiant écrit son CV.
- `copilot.ts` : l'envoi des questions au copilote.
- `i18n.ts` : la langue de l'interface (tables FR / EN / AR).
- `theme.ts`, `status.ts`, `markdown.ts` : thème clair/sombre, état de l'API, rendu du texte.
- `cinema.ts`, `scenes.ts` : les transitions animées entre les pages.
- `models.ts` : les types des réponses de l'API.

## Navigation

- La barre latérale (`app.html`) : le logo, les quatre étapes (planètes sur une orbite), le Conseiller, l'administration (admin seulement), la photo et le nom (vers Mon profil), le thème, la langue, la déconnexion.
- Sans compte : seules les pages d'accueil, de connexion, d'inscription, de mot de passe et de confidentialité sont accessibles.
