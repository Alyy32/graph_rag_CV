# Résumé du projet (état au 4 décembre 2026, dernier commit cc28193)

**Titre du PFE :** Moteur de recommandation académique et d'orientation professionnelle par
architecture GraphRAG. Polytech Dijon, filière ILIA. Dépôt privé : `Alyy32/graph_rag_CV`.

## 1. Le concept en 5 phrases

Un étudiant dépose son CV. La plateforme trouve son métier, ses compétences et ce qui lui manque
pour le métier visé. Elle propose ensuite des entreprises de son domaine, avec la raison, écrit une
lettre pour chacune et suit ses candidatures. Tout passe par un **graphe de connaissances** (Neo4j) :
le LLM ne reçoit que ce que le graphe lui donne, et tout ce qu'il écrit est revérifié.
**Aucune réponse n'est inventée : chaque résultat dit d'où il vient.**

## 2. L'architecture GraphRAG

- **Graphe (Neo4j) :** référentiel européen ESCO : 3 039 métiers, 13 939 compétences, 126 051 relations.
  Ajouté par nous : 697 secteurs d'activité (table ESCO–NACE de la Commission européenne, puis NAF de l'Insee)
  et de vraies entreprises (registre SIRENE). Chemin :
  `Compétence ← Métier → Secteur → Code NAF ← Entreprise`.
- **Retrieval :** trois modèles affinés par nous sur Kaggle (retriever multilingual-e5-base, re-ranker et
  cross-encodeur phrase→compétence), puis parcours du graphe (écart de compétences, métier → secteur → entreprise).
- **Génération :** LLM qwen3.5 en local (Ollama). Il fait trois choses : déduire les compétences que le CV
  démontre sans les nommer (réponses oui/non sur des paires proposées par le graphe), répondre comme conseiller
  (agent avec outils), écrire une lettre par entreprise à partir de sources numérotées.
- **Vérification :** chaque compétence, e-mail, URL, nom et chiffre cité est recoupé avec ce que les outils ont renvoyé.

## 3. Ce qui a été construit

| Bloc | Contenu |
|---|---|
| Métier d'une expérience | retriever + re-ranker, confiance calibrée, abstention quand c'est incertain |
| Compétences | lecture du CV, écart avec le métier visé : acquises, probables, **déduites par le LLM avec la phrase-preuve**, manquantes |
| Conseiller | agent à 3 outils (`read_cv`, `skill_gap`, `find_companies`), audit sous chaque réponse |
| Entreprises | lots de 20, adresse publiée par l'entreprise elle-même (jamais devinée), SIREN, adresse, taille, chemin du graphe |
| Lettres | une lettre par entreprise, d'après son site et le CV ; 2 garde-fous (sources numérotées + vérification des noms/chiffres) |
| Objectif du CV | lit « à la recherche d'un stage… » et préremplit le métier visé |
| Offres de stage | offres publiées par les entreprises (page carrières, flux de leur logiciel de recrutement) ; France Travail retiré (accès restreint) |
| Candidatures | suivi, statuts, relance après 10 jours |
| Comptes | MongoDB : mots de passe scrypt, session en cookie HttpOnly, CV gardé seulement si l'étudiant l'accepte, suppression de compte |
| Administration | tableau de bord `/admin` (comptes, activité, candidatures, avis) |
| Plateforme | Angular + FastAPI, fichiers Docker (écrits, **images jamais construites**), `lancer.bat` (double-clic) |
| Gros modèle | Nemotron 3 Ultra (550B) par l'API gratuite de NVIDIA ; ou un 27B sur Kaggle (`kaggle_llm/serve.ipynb`) ; choisi dans `.env` |

## 4. Résultats mesurés

| Étape | Résultat |
|---|---|
| Métier d'une expérience (1 050 exemples tenus à l'écart, 3 039 métiers) | MRR 0,691 ; R@1 53,7 % ; R@5 89,3 % |
| Benchmark externe (12 631 intitulés jamais vus) | MRR 0,475 contre 0,390 pour le meilleur modèle publié |
| Calibration de la confiance | erreur 0,340 → 0,058 |
| Plafond | les étiquettes d'entraînement ne sont cohérentes qu'à 62 % |
| Phrase → compétence | 0,593 → 0,672 après affinage |
| Déduction par le LLM | couverture 0 → 26,7 % (CV data), 13,3 → 26,7 % (développeur), 1,8 → 12,5 % (infirmière) ; identique sur 3 passes |
| Conseiller | 0 compétence inventée (61 citées au premier banc, 3/3 métiers justes ensuite) |
| Lettres (11 réelles) | 0 nom ou chiffre sans source ; affirmations inventées sur l'étudiant 2 → 0 après correction des consignes |
| Requêtes d'étudiants (37) | bon métier en tête dans 34 ; « stage PFE » menait au théâtre (corrigé : il ne mène plus nulle part, on demande un métier) |
| Tests automatiques | 268 |

**Trois tailles de modèle (mêmes 119 questions, mêmes réglages, mesuré le 4 et le 8 décembre 2026) :**

| | qwen3.5 9B (PC) | qwen3.5 27B (Kaggle 2×T4) | **Nemotron 3 Ultra 550B (API NVIDIA gratuite)** |
|---|---|---|---|
| Couverture après déduction | 22,0 % | 23,1 % | 22,0 % |
| Réponses mal formées | 0/42 | 0/42 | 0/42 |
| Juge : inventions repérées (3 existent) | 0/3 | 1/3 | **2/3** |
| Juge : fausses alertes | 0/63 | 0/63 | 0/63 |
| Lettres : termes sans source / genre faux | 0 / 0 sur 8 | 0 / 0 sur 8 | 0 / 0 sur 8 |
| Lettres relues : déformation « emploi → stage » | non | **oui** | non |
| Conseiller : bon métier / compétences citées / inventées | 3/3 / 61 / 0 | 3/3 / 73 / 0 | 3/3 / 73 / 0 |
| Conseiller : secondes par scénario | 70, 35, 38 | 95, 76, 97 | **47, 20, 48** |
| Secondes par réponse (questions courtes) | 0,9 | 3,6 | 1,5 |

**Lecture :** la taille du modèle change peu la déduction (le LLM est borné par le graphe : oui/non sur des
paires proposées, sources numérotées, vérification après coup), mais elle aide là où il faut raisonner :
le juge (0 → 1 → 2 inventions repérées sur 3, sans fausse alerte) et le conseiller (plus de compétences
citées, toujours sans invention). Nemotron 3 Ultra est le meilleur des trois et, même à distance, plus rapide
que le 27B. Limites : seulement 3 inventions dans le test du juge ; un modèle hébergé ne garantit pas des
réponses identiques d'une fois sur l'autre (non mesuré) ; les extraits de CV partent chez NVIDIA.

**Modèle utilisé par la plateforme :** Nemotron 3 Ultra par l'API NVIDIA (3 lignes `REASONER_*` dans `.env`,
voir le README). Sans ces lignes, la plateforme revient au 9B local.

## 5. Limites à dire honnêtement

- **Aucun vrai étudiant n'a encore utilisé la plateforme** (les boutons d'avis sont en place).
- Hors informatique, peu d'entreprises exploitables : cuisinier 4/125 examinées, comptable 4/82, infirmière 0/64.
- La plupart des petites entreprises ne publient qu'une adresse générale.
- Offres : 0 sur les 50 entreprises du graphe (elles n'utilisent pas de logiciel de recrutement lisible).
- Le français n'est pas évalué formellement.
- Le test du juge est petit (3 inventions sur 66 phrases) ; les lettres ont été relues par l'assistant, à refaire par l'auteur.
- Le gros modèle sur Kaggle n'est pas un serveur permanent (session de 12 h au plus, adresse qui change).
- Les images Docker n'ont pas été construites.

## 6. Ce qui reste à faire (par ordre conseillé)

1. **Remplacer le juge LLM par un contrôle fondé sur le graphe** : relier chaque phrase de la lettre aux compétences ESCO
   (avec le modèle déjà entraîné) et vérifier qu'elles figurent dans les compétences du CV. À mesurer sur les 66 phrases.
2. **Test avec 15 à 20 étudiants** (avis 👍/👎 déjà en place, plus un petit questionnaire).
3. **CV réécrit pour le métier visé** (sans rien inventer, même vérification que pour les lettres).
4. **Cours gratuits pour les compétences manquantes** (couvre le « cours » du sujet d'origine).
5. Éventuellement : tester le 35B et un 70B compressé avec `kaggle_llm/benchmark.ipynb`.

## 7. Comment le relancer

1. Démarrer **Neo4j Desktop** (bouton Start).
2. Double-cliquer sur **`lancer.bat`** (démarre Ollama si besoin, compile l'interface, ouvre le navigateur).
3. Compte administrateur : `ADMIN_EMAILS` dans `.env` ; créer un compte avec `scripts/create_account.py`.
4. Gros modèle (facultatif) : lancer `kaggle_llm/serve.ipynb` sur Kaggle (GPU T4 ×2, Internet On), copier les 3 lignes
   `REASONER_*` dans `.env`. Pour revenir au 9B local : supprimer ces 3 lignes.

## 8. Où sont les choses

- Rapport détaillé et mesures : `report/RESULTATS.md` et `report/metrics/` (non versionnés).
- Code : `src/cv_pipeline/` (pipeline), `backend/` (API FastAPI), `frontend/` (Angular), `scripts/` (imports, bancs d'essai).
- Comparaison de modèles : `kaggle_llm/`, `scripts/kaggle_export.py`, `scripts/kaggle_score.py`.
- La recherche de stage personnelle (avec ta copine) est hors du projet : `Desktop\Recherche_stage_perso`.
