# graph_rag_CV
L'étudiant importe son CV : ses compétences sont extraites et comparées à celles requises par le métier choisi. Le système identifie les compétences manquantes, propose les cours correspondants et explique chaque recommandation. Durée du projet : 4 mois (préparation des données, modélisation du graphe, entraînement de l'IA, puis tests).

## Structure

```
app.py                      interface Gradio de test (3 onglets)
evaluate.py                 rejoue le test set, verifie les metriques, calibre la confiance
src/cv_pipeline/
    match.py                moteur de matching : retriever + re-ranker + abstention
    cv_parser.py            lecture PDF (colonnes, OCR absent) et detection des postes
    pdf.py                  extraction PDF simple, partagee par les anciens flux
    ingest.py               ingestion du CV vers MongoDB/GridFS
    language.py             detection de langue
training/                   scripts d'entrainement (etage 1, re-ranker, ablations)
scripts/                    preparation ESCO, jeux de donnees, analyses ponctuelles
tests/                      suite pytest (66 tests)
deploy/                     Dockerfile et marche a suivre de deploiement
kaggle/                     notebooks d'entrainement executes sur Kaggle
data/                       sources ESCO et sorties generees (non versionne)
report/                     metriques conservees pour la redaction (non versionne)
```

## Interface de test

```bash
pip install -r requirements-app.txt
```

```bash
python app.py
```

Puis http://127.0.0.1:7860. Trois onglets : saisie d'intitules, import d'un CV PDF,
et un onglet Performance qui affiche les chiffres mesures.

Les modeles entraines sont attendus dans `models/retriever/` et `models/reranker/`.
Ils ne sont pas versionnes : decompresser `model_final.zip` et `reranker_final.zip`
produits par le notebook Kaggle.

## Resultats

Mesures sur 1 050 experiences de test tenues a l'ecart, decoupage par CV, pool de
candidats = les 3 039 occupations ESCO.

| | MRR | R@1 | R@5 | R@10 |
|---|---|---|---|---|
| Etage 1 (retriever) | 0,673 | 52,1 % | - | - |
| Etage 1 + re-ranker | **0,691** | **53,7 %** | **89,3 %** | **94,6 %** |

Sur un benchmark externe (12 631 intitules jamais vus, TechWolf/JobBERT) : **MRR
0,475**, contre 0,390 pour le meilleur modele publie sur ce jeu.

Les etiquettes d'entrainement n'etant coherentes qu'a 62 %, le R@1 atteignable
plafonne vers 62 % : la marge restante est d'environ huit points, pas quarante.

Le detail complet, les intervalles de confiance, la calibration et les limites sont
dans `report/RESULTATS.md` (non versionne). Pour tout reproduire :

```bash
python evaluate.py
```

## Tests

```bash
pip install -r requirements-dev.txt && python -m pytest tests/ -q
```

Les tests qui ont besoin des modeles entraines sont ignores automatiquement s'ils
sont absents, donc la suite tourne sur un clone neuf.

## Préparation et expérience occupation séparée

Les fichiers `TechWolf/anonymous-working-histories` sont annotés avec des
occupations ESCO v1.1.1, pas avec des compétences démontrées dans un CV.
L'expérience ci-dessous mesure donc uniquement le retrieval
`experience -> occupation`; elle ne remplace pas le validateur de compétences
ni les reviews manuelles.

Depuis PowerShell, dans la racine du projet :

```powershell
.\.venv312\Scripts\python.exe .\scripts\prepare_occupation_dataset.py
.\.venv312\Scripts\python.exe .	raining\train_occupation_retrieval.py --device cuda --epochs 15 --batch-size 32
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
.\.venv312\Scripts\python.exe .	raining\train_occupation_v2.py
```

Options principales : hard negatives minés à chaque époque (`--hard-negatives-k 10`),
contexte de carrière (titres du poste précédent / suivant, `--context neighbours`),
synonymes ESCO multilingues (`--label-languages en,fr`), modèles e5 / bge-m3 /
Qwen3-Embedding (préfixes automatiques), IC à 95 % par bootstrap sur les CV et
`test_predictions.csv` pour l'analyse d'erreurs manuelle.

Étape 2 (re-ranking) : un cross-encoder ré-ordonne le top-20 du retriever.

```powershell
.\.venv312\Scripts\python.exe .	raining\train_reranker.py --retriever <run>\best_checkpoint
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
.\.venv312\Scripts\python.exe .	raining\lenient_eval.py export <run>\test_predictions.csv --n 150
.\.venv312\Scripts\python.exe .	raining\lenient_eval.py score <run>\errors_to_review.csv
```

Kaggle : `python scripts/make_kaggle_dataset.py` crée
`kaggle_upload/occupation-retrieval-data.zip` (données + script) à téléverser
comme Dataset, puis importer `kaggle/occupation_training.ipynb`.

Pour le contrôle d'overfitting, lancer les trois interventions contrôlées
(gel des couches basses, weight decay et dropout) depuis le modèle pré-entraîné :

```powershell
.\.venv312\Scripts\python.exe .	raining\run_occupation_regularization.py --device cuda --epochs 15 --batch-size 32
```

Cette commande crée un nouveau dossier UTC par exécution sous
`data/experiments/occupation_regularization`. La sélection se fait uniquement
sur le MRR de validation, avec patience 3 et `min_delta=0.001`; le test n'est
pas évalué. Les courbes sont régénérées depuis le `training_history.csv` de
chaque variante. Après une amélioration prometteuse, une stabilité multi-seed
peut être exécutée uniquement pour la référence et le dropout :

```powershell
.\.venv312\Scripts\python.exe .	raining\run_occupation_regularization.py --device cuda --epochs 15 --batch-size 32 --seed 43 --variants reference,dropout
.\.venv312\Scripts\python.exe .	raining\run_occupation_regularization.py --device cuda --epochs 15 --batch-size 32 --seed 44 --variants reference,dropout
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
