# %% [markdown]
# # Contrôle des lettres par le graphe : calcul des chiffres (un seul passage)
#
# Ce notebook **ne génère aucun texte**. Pour chacune des 66 phrases de lettre du banc d'essai
# et pour chaque ligne de CV qui les accompagne, il calcule :
# - les 3 compétences ESCO que le modèle affiné juge les plus proches (retriever → cross-encodeur) ;
# - le cosinus entre la phrase et chaque ligne du CV.
#
# La décision (la phrase est-elle appuyée par le CV ?) est prise **sur le PC**, sur ces chiffres,
# par `scripts/score_claims.py` : le notebook n'a donc besoin de tourner qu'une fois.
#
# **Avant de lancer** : *Accelerator* = **GPU T4 x1** (suffit), *Internet* = Off (rien à télécharger),
# et ajouter le dataset `claims-data` (voir `scripts/make_claims_dataset.py`). Puis *Run All* (~3 min).
# Le résultat est `/kaggle/working/claim_features.json` : le télécharger dans `kaggle_llm/results/`.

# %%
import glob, json, os, re
import numpy as np
import torch

found = glob.glob("/kaggle/input/**/prompts.json", recursive=True)
assert found, "Dataset claims-data introuvable (Add Input)."
DATA_DIR = os.path.dirname(found[0])
print("données :", DATA_DIR, os.listdir(DATA_DIR))
device = "cuda" if torch.cuda.is_available() else "cpu"
print("appareil :", device)

PROMPTS = [p for p in json.load(open(found[0], encoding="utf-8"))["prompts"] if p["kind"] == "judge"]
SKILLS = json.load(open(os.path.join(DATA_DIR, "skills_slim.json"), encoding="utf-8"))
URIS = [s["uri"] for s in SKILLS]
LABELS_EN = [s["en"] for s in SKILLS]
LABELS_FR = [s["fr"] or s["en"] for s in SKILLS]
print(len(PROMPTS), "phrases ;", len(URIS), "compétences ESCO")

# %%
# Les lignes de CV et les compétences « reconnues par le graphe » de chaque question.
GRAPH_TAG = "(compétence reconnue par le graphe) "

def parse(user: str):
    lines, graph = [], []
    block = user.split("LIGNES DU CV :\n", 1)[1].split("\n\nPHRASE :", 1)[0]
    for raw in block.splitlines():
        text = raw[2:].strip() if raw.startswith("- ") else raw.strip()
        if text.startswith(GRAPH_TAG):
            graph.append(text[len(GRAPH_TAG):].strip())
        elif text:
            lines.append(text)
    return lines, graph

CASES = {}
for p in PROMPTS:
    lines, graph = parse(p["user"])
    CASES[p["id"]] = {"sentence": p["sentence"], "invented": p["invented"],
                      "company": p["company"], "lines": lines, "graph_labels": graph}
texts = sorted({t for c in CASES.values() for t in [c["sentence"], *c["lines"]]})
print(len(CASES), "cas,", len(texts), "textes à relier")

# %%
# 1) Le retriever affiné : 20 candidats par texte, exactement comme dans la plateforme.
from sentence_transformers import SentenceTransformer
encoder = SentenceTransformer(os.path.join(DATA_DIR, "retriever"), device=device)

def encode(items, prefix):
    return np.asarray(encoder.encode([prefix + t for t in items], batch_size=64,
                                     normalize_embeddings=True, convert_to_numpy=True),
                      dtype=np.float32)

emb_en = encode(LABELS_EN, "passage: ")
emb_fr = encode(LABELS_FR, "passage: ")
vec = encode(texts, "query: ")
similarity = np.maximum(vec @ emb_en.T, vec @ emb_fr.T)
TOP_K = 20
candidates = np.argsort(-similarity, axis=1)[:, :TOP_K]
print("candidats :", candidates.shape)

# %%
# 2) Le cross-encodeur affiné choisit parmi ces 20 (mêmes formats que skill_linker.py).
from transformers import AutoModelForSequenceClassification, AutoTokenizer
tok = AutoTokenizer.from_pretrained(os.path.join(DATA_DIR, "skill_linker"))
linker = AutoModelForSequenceClassification.from_pretrained(
    os.path.join(DATA_DIR, "skill_linker")).to(device).eval()

flat_s, flat_l = [], []
for text, row in zip(texts, candidates):
    for j in row:
        flat_s.append(text); flat_l.append("passage: " + LABELS_EN[int(j)])
scores = np.empty(len(flat_s), dtype=np.float32)
for start in range(0, len(flat_s), 128):
    enc = tok(flat_s[start:start + 128], flat_l[start:start + 128], truncation="only_first",
              max_length=256, padding=True, return_tensors="pt").to(device)
    with torch.no_grad(), torch.autocast("cuda", dtype=torch.float16, enabled=device == "cuda"):
        logits = linker(**enc).logits
    col = logits[:, 0] if logits.size(1) == 1 else logits[:, 1] - logits[:, 0]
    scores[start:start + 128] = col.float().cpu().numpy()
scores = scores.reshape(len(texts), TOP_K)
shifted = np.exp(scores - scores.max(axis=1, keepdims=True))
prob = shifted / shifted.sum(axis=1, keepdims=True)

LINKED = {}
for i, text in enumerate(texts):
    order = np.argsort(-prob[i])[:3]
    LINKED[text] = [[URIS[int(candidates[i][k])], round(float(prob[i][k]), 4),
                     LABELS_EN[int(candidates[i][k])]] for k in order]
print("exemple :", texts[0][:80], "→", LINKED[texts[0]][0])

# %%
# 3) Cosinus phrase ↔ lignes du CV, et étiquettes « graphe » → URI.
index = {t: i for i, t in enumerate(texts)}
by_label = {s["en"].lower(): s["uri"] for s in SKILLS}
out = {"cases": {}}
for cid, c in CASES.items():
    s_vec = vec[index[c["sentence"]]]
    cos = [round(float(s_vec @ vec[index[line]]), 4) for line in c["lines"]]
    out["cases"][cid] = {**c, "sentence_linked": LINKED[c["sentence"]], "line_cosines": cos,
                         "lines_linked": {line: LINKED[line] for line in c["lines"]},
                         "graph_uris": [by_label[g.lower()] for g in c["graph_labels"]
                                        if g.lower() in by_label]}
json.dump(out, open("/kaggle/working/claim_features.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print("écrit :", len(out["cases"]), "cas →  /kaggle/working/claim_features.json")
