# graph_rag_CV — Orientation professionnelle par GraphRAG

Projet de fin d'études, Polytech Dijon (ILIA). L'étudiant importe son CV ; la plateforme
reconnaît le métier de chaque expérience, lit ses compétences, mesure l'écart avec le
métier qu'il vise, et lui propose des entreprises de son domaine auxquelles envoyer une
candidature spontanée. **Chaque réponse dit d'où elle vient.**

| Objectif du sujet | Réalisation |
|---|---|
| 1. Graphe des métiers et compétences (ESCO) dans Neo4j | 3 039 métiers, 13 939 compétences, hiérarchie et relations ESCO ; + secteurs d'activité et entreprises |
| 2. Extraire les compétences d'un CV | libellés, sens, et compétences démontrées dans le récit des missions |
| 3. Compétences manquantes pour un métier visé | écart calculé dans le graphe, compétences déduites avec la phrase qui les prouve |
| 4. Recommander et expliquer | entreprises du domaine, chacune avec le chemin du graphe qui la justifie |

Le sujet écrit « recommander des cours » pour l'objectif 4 ; le projet recommande des
entreprises pour une candidature spontanée — même principe (graphe → recommandation
expliquée), cible plus utile en fin de cycle.

## Architecture

```
                 ┌──────────────── Graph (Neo4j) ─────────────────┐
  (:Skill)<-[:REQUIRES_SKILL]-(:Occupation)-[:IN_SECTOR]->(:Sector)-[:INCLUDES]->(:NAF)<-[:CODED_AS]-(:Company)
                 └─────────────────────────────────────────────────┘
        ▲ Retrieval : bi-encodeur e5 + cross-encodeurs affinés, parcours du graphe
        ▲ Generation : qwen3.5:9b en local (Ollama) — déduit et explique
        ▲ Vérification : tout ce que le modèle cite est recoupé avec les outils
```

Le principe, tenu partout : **le graphe propose, le modèle choisit ou explique, le graphe
vérifie.** Le modèle génératif ne nomme jamais rien lui-même : il répond oui/non sur des
paires proposées par le graphe, ou appelle des outils dont il ne peut citer que le résultat.

## Installation

Testé sous Windows 11, Python 3.12, carte graphique 8 Go (RTX 4060 portable).

**1. Environnement Python**

```bash
python -m venv .venv312
```

```bash
.venv312\Scripts\python.exe -m pip install -r requirements-app.txt -r requirements-api.txt
```

**2. Modèles entraînés** (non versionnés, produits par les notebooks Kaggle de `kaggle/`) :
décompresser dans `models/retriever/`, `models/reranker/` et `models/skill_linker/`.

**3. Neo4j.** Créer une base locale dans Neo4j Desktop, copier `.env.example` en `.env`
et y mettre le mot de passe. Puis charger le graphe — les fichiers ESCO (EN et FR) sont
dans le dépôt, sous `data/en/` et `data/fr/` :

```bash
.venv312\Scripts\python.exe scripts\check_connection.py
.venv312\Scripts\python.exe scripts\prepare_esco.py
.venv312\Scripts\python.exe scripts\import_esco.py
.venv312\Scripts\python.exe scripts\import_esco_relations.py
.venv312\Scripts\python.exe scripts\import_esco_groups.py
.venv312\Scripts\python.exe scripts\import_sectors.py
```

`import_sectors.py` télécharge seul les deux tables officielles dont il a besoin (le
référentiel ESCO–NACE de la Commission européenne et la table NAF de l'Insee).
Facultatif, pour les technologies : télécharger *Technology Skills* depuis la base O\*NET
(onetcenter.org, licence CC BY 4.0) dans `data/external/onet/technology_skills.txt`, puis
lancer `scripts\import_onet.py`.

**4. Modèle local** : installer [Ollama](https://ollama.com), puis

```bash
ollama pull qwen3.5:9b
```

Il tient entièrement dans 8 Go de VRAM. Sans Ollama, la plateforme fonctionne sans
l'étage de déduction ni l'onglet Conseiller.

**5. Lancer la plateforme**

Le plus simple : démarrer la base dans **Neo4j Desktop**, puis double-cliquer sur
**`lancer.bat`**. Le script vérifie Python, attend Neo4j, démarre Ollama s'il ne tourne
pas, compile l'interface si besoin, lance le serveur et ouvre le navigateur quand tout est
prêt. Fermer sa fenêtre arrête la plateforme. Options : `lancer.bat -Port 8001`,
`lancer.bat -Rebuild` (recompiler l'interface).

À la main, étape par étape :

L'interface est une application Angular servie par l'API FastAPI. La compiler une fois
(Node 22 ou plus) :

```bash
npm --prefix frontend ci
```

```bash
npm --prefix frontend run build
```

Puis lancer l'API, qui sert aussi l'interface :

```bash
.venv312\Scripts\python.exe -m backend
```

Puis http://127.0.0.1:8000 (documentation de l'API : http://127.0.0.1:8000/api/docs).
Pour développer l'interface avec rechargement à chaud, lancer en plus
`npm --prefix frontend start` et ouvrir http://localhost:4200.

**Avec Docker** (Neo4j Desktop et Ollama restent sur la machine, les modèles et les
données sont montés en volumes) :

```bash
docker compose up --build
```

Puis http://localhost:8080. L'ancienne interface Gradio reste disponible
(`python app.py`, port 7860) pour une démonstration sans Node.

## Un gros modèle sur Kaggle (2 × T4)

Le PC (8 Go) ne tient pas plus de ~9 milliards de paramètres. Le notebook
`kaggle_llm/serve.ipynb` fait tourner un modèle bien plus gros (qwen3.5:27b par défaut, ~17 Go)
sur les deux GPU de Kaggle et l'ouvre à la plateforme par une adresse https temporaire,
**protégée par une clé** (un relais refuse toute requête sans elle ; Ollama n'a pas
d'authentification). La plateforme reste sur le PC, seules les questions au modèle partent.

1. Kaggle : importer `serve.ipynb`, *Accelerator* = GPU T4 x2, *Internet* = On, puis *Run All*
   (téléphone vérifié requis). Laisser l'onglet ouvert : la session s'arrête au bout de 12 h au plus.
2. Le notebook affiche trois lignes (`REASONER_URL`, `REASONER_MODEL`, `REASONER_API_KEY`) :
   les copier dans `.env`, puis relancer `lancer.bat`. La barre latérale indique « Modèle distant ».
3. Pour revenir au modèle local : enlever ces trois lignes.

L'adresse change à chaque session. Les extraits de CV envoyés au modèle transitent par Kaggle et
Cloudflare : avec de vrais étudiants, le dire sur la page. Si le modèle distant ne répond pas,
la déduction et le conseiller sont simplement indisponibles, rien n'est inventé.

Pour **mesurer** ce que gagne un gros modèle (et lequel tient sur 2 × T4), voir
`kaggle_llm/benchmark.ipynb`, `scripts/kaggle_export.py` et `scripts/kaggle_score.py`.

## Un modèle hébergé gratuitement : Nemotron 3 Ultra (NVIDIA)

Nemotron 3 Ultra (550 milliards de paramètres, 55 actifs) est proposé gratuitement par NVIDIA
(https://build.nvidia.com). La plateforme parle aussi le format OpenAI (`src/cv_pipeline/llm_http.py`) :
l'adresse qui finit par `/chat/completions` suffit à la choisir. Dans `.env` :

```
REASONER_URL=https://integrate.api.nvidia.com/v1/chat/completions
REASONER_MODEL=nvidia/nemotron-3-ultra-550b-a55b
REASONER_API_KEY=nvapi-...
```

Ce qui change avec un service gratuit hébergé : la limite de requêtes est respectée et les refus 429
sont rejoués (`REASONER_MAX_RPM`) ; le raisonnement du modèle est coupé par défaut (tâches courtes) ;
la forme de la réponse n'est pas imposée par le serveur, elle est demandée dans la consigne puis
**vérifiée**, et une réponse mal formée compte comme « non ». Un modèle hébergé ne garantit pas deux
réponses identiques : la reproductibilité se mesure avec des passes répétées. **Les extraits de CV
envoyés au modèle quittent l'ordinateur et sont soumis aux conditions d'essai de NVIDIA** : le dire
aux étudiants, et ne tester qu'avec des CV d'exemple.

## Comptes et administration

Chaque étudiant crée un compte (e-mail + mot de passe) : son profil et ses candidatures le
suivent d'un ordinateur à l'autre, dans MongoDB (`MONGODB_URI`, `MONGODB_DATABASE` dans `.env`).

- Mots de passe hachés (scrypt, sel aléatoire), jamais stockés ni journalisés ; session dans un
  cookie HttpOnly dont seule l'empreinte est en base ; expiration après 14 jours ; 5 essais
  ratés bloquent l'adresse 15 minutes.
- Le CV n'est gardé dans le compte que si l'étudiant coche « Garder mon CV » ; décocher l'efface.
  « Supprimer mon compte » efface tout ce que la plateforme détient sur lui.
- **Administration** (`/admin`) : réservée aux adresses listées dans `ADMIN_EMAILS` (`.env`),
  qui deviennent admin à l'inscription. Comptes, activité par jour, actions les plus faites,
  candidatures de l'envoi à la réponse, métiers et départements les plus visés, avis des
  étudiants, dernières actions. Le tableau compte les actions, il ne lit jamais un CV.

## Les pages

| Page | Ce qu'elle fait |
|---|---|
| **Mon profil** | le CV (PDF déposé ou texte collé), le métier visé et le département, saisis une fois pour toutes les pages ; le CV reste dans le navigateur, le serveur le lit puis le supprime |
| **Métiers** | reconnaît le métier ESCO de chaque expérience, avec une confiance calibrée et l'abstention quand c'est incertain |
| **Compétences** | lit les compétences du CV et l'écart avec un métier visé : acquises, probables, déduites (avec la phrase), manquantes |
| **Conseiller** | un agent local répond en français à partir des outils, avec sous chaque réponse un audit de ce qu'il a consulté et cité |
| **Entreprises** | 20 entreprises du domaine par lot, chacune avec son chemin dans le graphe, son adresse, sa taille, son SIREN et l'e-mail qu'elle publie elle-même ; une lettre écrite pour l'entreprise choisie par le modèle local, à partir de son site et du CV, que l'étudiant relit avant « Envoyer » |
| **Offres de stage** | les offres publiées par les entreprises du secteur elles-mêmes (page carrières, flux public de leur logiciel de recrutement) ; seuls les stages et alternances dont le métier est le tien ou proche (ESCO) sont gardés, avec la raison |
| **Candidatures** | les candidatures envoyées, leur statut (envoyée, relancée, entretien, offre, refus), l'historique, et une relance proposée après 10 jours sans réponse |
| **Performances** | les chiffres mesurés de chaque étape |

## Résultats

Tous mesurés ; le détail (intervalles de confiance, calibration, limites) est dans
`report/RESULTATS.md` (non versionné).

| Étape | Mesure |
|---|---|
| Métier d'une expérience (1 050 expériences tenues à l'écart, 3 039 métiers) | MRR **0,691**, R@1 53,7 %, R@5 **89,3 %** |
| Même tâche, benchmark externe (12 631 intitulés jamais vus) | MRR **0,475** contre 0,390 pour le meilleur modèle publié |
| Confiance | erreur de calibration 0,340 → **0,058** |
| Terme → compétence ESCO | top-1 77,5 % ; 95 % de précision au seuil retenu |
| Phrase → compétence (cross-encodeur, 1 363 compétences jamais vues) | top-1 0,593 → **0,672** |
| Déduction (qwen3.5:9b) | couverture de 0 % → **26,7 %** (data), 1,8 % → **12,5 %** (soins) ; identique sur 3 passes, 0 réponse mal formée |
| Conseiller | 61 compétences citées, toutes issues des outils, **0 inventée** |
| Entreprises (data scientist, Côte-d'Or) | 20/20 dans le département, 16/20 avec le SIREN vérifié sur le site |
| Lettres (11 entreprises réelles) | 0 nom, sigle ou chiffre sans source ; 0 affirmation inventée sur l'étudiant après correction des consignes (2 avant) |

Le R@1 plafonne vers 62 % parce que les étiquettes d'entraînement ne sont cohérentes
qu'à 62 % : la marge restante est d'environ huit points, pas quarante.

## Structure

```
backend/                    API FastAPI : routes, tâches longues, sert l'interface
frontend/                   interface Angular (Angular Material)
app.py                      ancienne interface Gradio (démonstration sans Node)
docker-compose.yml          backend + interface (+ Neo4j facultatif)
evaluate.py                 rejoue le test set, vérifie les métriques, calibre la confiance
src/cv_pipeline/
    match.py                métier : retriever + re-ranker + abstention
    cv_parser.py            lecture PDF (colonnes) et repérage des postes
    skills.py               compétences du CV, écart avec un métier
    skill_linker.py         cross-encodeur phrase → compétence
    reasoner.py             étage de déduction (oui/non par paire), backends Ollama et API
    agent.py                le Conseiller : boucle d'outils et vérification
    companies.py            secteurs, collecte des entreprises, recommandation
    letter.py               lettre de candidature écrite pour une entreprise, et sa vérification
    tracker.py              suivi des candidatures et relances
    feedback.py             avis des étudiants (sans jamais garder le CV)
    graph.py                accès Neo4j, avec repli sur l'export CSV
    ingest.py               stockage facultatif des CV dans MongoDB/GridFS
    pdf.py, language.py     extraction PDF simple et détection de langue
scripts/                    imports Neo4j, benchmarks (bench_*.py), préparation des données
training/                   scripts d'entraînement
kaggle/                     notebooks d'entraînement exécutés sur Kaggle
tests/                      suite pytest (178 tests, sans réseau)
deploy/                     Dockerfile et marche à suivre de déploiement
report/                     rapport et métriques, non versionnés
```

## Tests

```bash
.venv312\Scripts\python.exe -m pytest tests/ -q
```

La suite tourne sans réseau ni modèle génératif. Les tests qui ont besoin de Neo4j ou
des modèles entraînés sont ignorés automatiquement s'ils sont absents.

Les benchmarks qui produisent les chiffres ci-dessus :

```bash
.venv312\Scripts\python.exe scripts\bench_skill_linker.py
.venv312\Scripts\python.exe scripts\bench_deduction.py
.venv312\Scripts\python.exe scripts\bench_agent_tools.py
```

## Données et éthique

- Aucune donnée personnelle n'est versionnée : CV, `.env`, rapport et historique des
  entreprises proposées restent locaux.
- Les entreprises viennent du registre public SIRENE et de **leur propre site**. LinkedIn
  et Indeed ne sont pas utilisés : connexion obligatoire et protections anti-robots, que
  le projet ne contourne pas.
- Une adresse n'est retenue que si l'entreprise l'a **publiée elle-même** sur son domaine ;
  aucune adresse n'est devinée. robots.txt est respecté.

## Entraînement

### Préparation et expérience occupation séparée

Les fichiers `TechWolf/anonymous-working-histories` sont annotés avec des
occupations ESCO v1.1.1, pas avec des compétences démontrées dans un CV.
L'expérience ci-dessous mesure donc uniquement le retrieval
`experience -> occupation`; elle ne remplace pas le validateur de compétences
ni les reviews manuelles.

Depuis PowerShell, dans la racine du projet :

```powershell
.\.venv312\Scripts\python.exe .\scripts\prepare_occupation_dataset.py
.\.venv312\Scripts\python.exe .\training\train_occupation_retrieval.py --device cuda --epochs 15 --batch-size 32
```

Le pipeline conserve les sources dans `data/raw/anonymous-working-histories`,
écrit les expériences aplaties dans `data/processed/anonymous-working-histories`
et crée un dossier UTC unique par exécution dans
`data/experiments/occupation_retrieval`. Chaque run contient son propre
`training_history.csv`, `metrics.json`, `loss_curves.png`,
`metric_curves.png` et checkpoint. L'objectif d'entraînement est
multi-positif : deux expériences avec la même occupation ESCO ne sont jamais
des négatifs l'une pour l'autre.

### Version 2 (recommandée) : `training/train_occupation_v2.py`

Corrige les causes d'overfitting des scripts précédents : batches identiques à
chaque époque (pas de shuffle), table d'embeddings (82 % des paramètres)
entraînée sur 8k exemples, titre du poste ignoré en entrée, label réduit au
seul titre ESCO. Ajoute aussi fp16, warmup et une évaluation triée par
longueur (époques bien plus rapides).

```powershell
.\.venv312\Scripts\python.exe .\training\train_occupation_v2.py
```

Options principales : hard negatives minés à chaque époque (`--hard-negatives-k 10`),
contexte de carrière (titres du poste précédent / suivant, `--context neighbours`),
synonymes ESCO multilingues (`--label-languages en,fr`), modèles e5 / bge-m3 /
Qwen3-Embedding (préfixes automatiques), IC à 95 % par bootstrap sur les CV et
`test_predictions.csv` pour l'analyse d'erreurs manuelle.

Étape 2 (re-ranking) : un cross-encoder ré-ordonne le top-20 du retriever.

```powershell
.\.venv312\Scripts\python.exe .\training\train_reranker.py --retriever <run>\best_checkpoint
```

Protocole : sélection de l'époque et du poids de mélange retriever / re-ranker
sur la validation uniquement ; le test est évalué une seule fois.

Données supplémentaires (v3) : `--extra-sources esco,jobbert` ajoute des paires
titre → occupation issues des synonymes ESCO (46k, les 3 039 occupations, en + fr)
et du split *val* de [TechWolf/JobBERT-evaluation-dataset](https://huggingface.co/datasets/TechWolf/JobBERT-evaluation-dataset)
(MIT, ~15k titres d'offres, `data/external/jobbert/`). Le split *test* de JobBERT
sert de **test externe** (source différente). `--filter-false-negatives` (activé
par défaut) n'utilise jamais comme négatif une occupation portée par le même titre
de poste (bruit d'annotation) ou synonyme ESCO. Le test est aussi rapporté sur les
3 039 occupations ESCO. Notebook : `kaggle/occupation_training_v3.ipynb`.

Exactitude « tolérante » (revue manuelle des erreurs) :

```powershell
.\.venv312\Scripts\python.exe .\training\lenient_eval.py export <run>\test_predictions.csv --n 150
.\.venv312\Scripts\python.exe .\training\lenient_eval.py score <run>\errors_to_review.csv
```

Kaggle : `python scripts/make_kaggle_dataset.py` crée
`kaggle_upload/occupation-retrieval-data.zip` (données + script) à téléverser
comme Dataset, puis importer `kaggle/occupation_training.ipynb`.

Pour le contrôle d'overfitting, lancer les trois interventions contrôlées
(gel des couches basses, weight decay et dropout) depuis le modèle pré-entraîné :

```powershell
.\.venv312\Scripts\python.exe .\training\run_occupation_regularization.py --device cuda --epochs 15 --batch-size 32
```

Cette commande crée un nouveau dossier UTC par exécution sous
`data/experiments/occupation_regularization`. La sélection se fait uniquement
sur le MRR de validation, avec patience 3 et `min_delta=0.001`; le test n'est
pas évalué. Les courbes sont régénérées depuis le `training_history.csv` de
chaque variante. Après une amélioration prometteuse, une stabilité multi-seed
peut être exécutée uniquement pour la référence et le dropout :

```powershell
.\.venv312\Scripts\python.exe .\training\run_occupation_regularization.py --device cuda --epochs 15 --batch-size 32 --seed 43 --variants reference,dropout
.\.venv312\Scripts\python.exe .\training\run_occupation_regularization.py --device cuda --epochs 15 --batch-size 32 --seed 44 --variants reference,dropout
```

Les résultats CUDA exécutés sont conservés dans
`data/experiments/occupation_regularization`; ils ne remplacent pas le
checkpoint de référence et ne modifient ni le validateur de compétences ni les
reviews manuelles. Cette expérience reste un retrieval
`experience -> occupation`, et ne constitue pas un entraînement de validation
d'évidence de compétences.

Si l'environnement n'a pas Matplotlib :

```powershell
.\.venv312\Scripts\python.exe -m pip install -r .\requirements-occupation.txt
```

La validation `validation.official.csv` est téléchargée depuis le dépôt officiel
Hugging Face lorsque la copie locale contient `#NAME?`. Les fichiers téléchargés
et leurs SHA-256 sont conservés; aucune donnée MongoDB n'est modifiée.

## Ingestion MongoDB

```powershell
python -m src.cv_pipeline.ingest path\to\cv.pdf --owner owner-id
```
