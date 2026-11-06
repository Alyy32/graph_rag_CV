# Déploiement

Rien n'est publié. Ce dossier contient ce qu'il faut pour déployer le jour où tu le
décides, et la liste de ce qui reste à faire avant.

## Ce qui doit partir

| Élément | Taille | Où il est |
|---|---|---|
| Retriever (bi-encodeur e5-base affiné) | 1,1 Go | `models/retriever/` |
| Re-ranker (cross-encodeur affiné) | 466 Mo | `models/reranker/` |
| Catalogue ESCO | 3,8 Mo | `kaggle_upload/occupation-retrieval-data/occupations_slim.csv` |
| Embeddings précalculés du catalogue | 9 Mo | `models/.cache/catalogue_*.npy` |
| Compétences ESCO (facultatif) | 35 Mo | `data/processed/skills.csv`, `occupation_skill_relations.csv` |

Les embeddings précalculés comptent : sans eux, le service encode les 3 039
occupations à chaque démarrage à froid.

## Option 1 — Docker, en local ou sur n'importe quel VPS

```bash
docker build -f deploy/Dockerfile -t cv-esco .
```

```bash
docker run --rm -p 7860:7860 -v "$PWD/models:/app/models:ro" cv-esco
```

L'image reste légère parce que les modèles sont montés plutôt que copiés. Pour une
image autonome, retirer le `-v` et ajouter `COPY models/ ./models/` au Dockerfile.

## Option 2 — Hugging Face Spaces

Il faut un compte Hugging Face et un token en écriture. **Crée-les toi-même** : je ne
manipule pas de tokens.

1. Pousser les deux modèles comme dépôts de modèles :

```bash
huggingface-cli login
```

```bash
huggingface-cli upload <ton-compte>/cv-esco-retriever models/retriever .
```

```bash
huggingface-cli upload <ton-compte>/cv-esco-reranker models/reranker .
```

2. Créer un Space Gradio, puis y pousser `app.py`, `src/`, `requirements-app.txt`, le
   CSV ESCO et le cache d'embeddings.

3. Dans le Space, définir `RETRIEVER_REPO` et `RERANKER_REPO` sur les deux dépôts
   ci-dessus. `OccupationMatcher` accepte déjà un chemin local ou un chemin renvoyé
   par `snapshot_download`.

Le tier gratuit (2 vCPU, 16 Go) fait tourner le modèle, mais sur CPU : compter
quelques secondes par expérience à cause du re-ranker. Le bouton « Use the re-ranker »
permet de le couper pour une démo rapide.

## Avant de montrer ça à des utilisateurs réels

À faire, par ordre d'importance :

1. **Mesurer la latence CPU réelle.** Tout a été mesuré sur une RTX 4060. Le chiffre
   CPU n'existe pas encore ; c'est lui qui décide si le tier gratuit suffit.
2. **Plafonner la taille des PDF et le nombre d'expériences** par requête. Aucune
   limite n'est posée aujourd'hui.
3. **Décider du sort des CV téléversés.** Aujourd'hui ils sont lus en mémoire et rien
   n'est écrit, mais ce n'est garanti nulle part et aucune mention RGPD n'est affichée.
4. **Journalisation et quotas.** Un Space public sans limite de débit se fait saturer.
5. **OCR** pour les CV scannés, qui ne renvoient rien aujourd'hui.
