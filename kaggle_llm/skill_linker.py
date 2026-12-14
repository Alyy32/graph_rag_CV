# %% [markdown]
# # Réentraîner le « choix de compétence » sur des phrases de CV (sur Kaggle, GPU)
#
# Le modèle qui choisit la compétence ESCO d'une phrase de CV (un *cross-encoder*) avait été
# entraîné sur les **définitions** d'ESCO. Sur de vraies lignes de CV, il ne choisit la bonne
# compétence que **15 fois sur 30** (soins 2/5, commerce 1/5 — mesure du 13/12/2026).
# Ce notebook le réentraîne sur les définitions **et** sur ~23 000 **lignes au style CV**,
# dans tous les métiers, puis le note à chaque époque sur :
# - les définitions d'ESCO des compétences mises de côté (il ne doit pas oublier) ;
# - les lignes de CV de ces compétences ;
# - **l'examen** : 30 phrases écrites à la main, jamais vues à l'entraînement.
#
# **Réglages Kaggle** : *Accelerator* = **GPU T4** (un seul suffit), *Internet* = **On**.
# **Entrée** : *Add Input* → *Datasets* → le jeu **skill-linker** (dossier `kaggle_upload/skill-linker`
# du projet : `prepared.npz`, `labels.json`, `baseline.json`).
# Puis **Save Version → Save & Run All** : environ 1 à 2 h.
#
# À la fin : *Output* → télécharger `skill_linker_cv.zip`, et sur le PC le dézipper dans
# `models/skill_linker_cv/` ; `python -m scripts.eval_skills_by_field --model models/skill_linker_cv`
# compare avec l'ancien modèle avant de le mettre en service.

# %%
import os, shutil, subprocess, sys
os.chdir("/kaggle/working" if os.path.isdir("/kaggle/working") else ".")
# @@EMBED training/train_skill_linker_kaggle.py
print(subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                     capture_output=True, text=True).stdout)

# %% [markdown]
# ## L'entraînement
# Une ligne par époque : la note sur les définitions, sur les lignes de CV, et sur l'examen.

# %%
sys.argv = ["train", "--out", "/kaggle/working/run", "--name", "cv"]
sys.path.insert(0, "training")
import train_skill_linker_kaggle as trainer
trainer.main()

# %% [markdown]
# ## Le modèle à télécharger

# %%
import json
best = "/kaggle/working/run/cv/best"
metrics = json.load(open("/kaggle/working/run/cv/metrics.json"))
for row in metrics["history"]:
    print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()})
print("meilleure époque :", metrics["best"])
shutil.make_archive("/kaggle/working/skill_linker_cv", "zip", best)
shutil.copy("/kaggle/working/run/cv/metrics.json", "/kaggle/working/skill_linker_cv_metrics.json")
print("à télécharger : skill_linker_cv.zip (+ skill_linker_cv_metrics.json)")
