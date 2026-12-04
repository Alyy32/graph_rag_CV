# %% [markdown]
# # Quel gros modèle tient sur 2 × T4 ? — et que vaut-il sur nos questions ?
#
# Ce notebook fait deux choses, pour chaque modèle de la liste :
# 1. **Capacité** : le modèle tient-il entièrement sur les deux GPU ? à quelle vitesse ?
# 2. **Qualité** : il répond aux questions du projet (déduction, lettres, juge), avec **les
#    mêmes réglages** que sur le PC (température 0, graine 0, contexte 4096, même format de réponse).
#
# **Avant de lancer** (panneau de droite) : *Accelerator* = **GPU T4 x2**, *Internet* = **On**
# (Kaggle demande un téléphone vérifié), et ajouter le fichier `prompts.json` comme *Dataset*
# (Add Input → Upload). Puis *Run All*. Les résultats sont dans `/kaggle/working`.

# %%
import json, os, re, shutil, subprocess, sys, time, glob, pathlib

def sh(cmd, check=False):
    return subprocess.run(cmd, shell=True, text=True, capture_output=True, check=check)

gpus = sh("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader").stdout.strip().splitlines()
print(len(gpus), "GPU :", gpus)
assert len(gpus) >= 1, "Pas de GPU : choisir l'accélérateur « GPU T4 x2 » dans les réglages."
if len(gpus) < 2:
    print("ATTENTION : un seul GPU. Choisir « GPU T4 x2 » pour avoir ~30 Go au lieu de ~15.")
TOTAL_VRAM_MIB = sum(int(re.search(r"(\d+)", g.split(",")[1]).group(1)) for g in gpus)
print(f"Mémoire GPU totale : {TOTAL_VRAM_MIB / 1024:.1f} Go")
print(sh("df -h /tmp /kaggle/working | cat").stdout)

# %%
# Les questions exportées depuis le PC.
found = glob.glob("/kaggle/input/**/prompts.json", recursive=True)
assert found, "prompts.json introuvable : l'ajouter comme Dataset (Add Input → Upload)."
DATA = json.load(open(found[0], encoding="utf-8"))
PROMPTS, OPTIONS = DATA["prompts"], DATA["options"]
kinds = {k: sum(p["kind"] == k for p in PROMPTS) for k in ("deduction", "letter", "judge")}
print(len(PROMPTS), "questions", kinds, "| réglages", OPTIONS)

# %%
# Installer et démarrer Ollama (pas de systemd sur Kaggle : on le lance à la main).
print(sh("apt-get -qq update && apt-get -qq install -y zstd pciutils lshw curl").returncode)
install = sh("curl -fsSL https://ollama.com/install.sh | sh")
print(install.stdout[-400:], install.stderr[-400:])

MODELS_DIR = "/tmp/ollama_models"
os.makedirs(MODELS_DIR, exist_ok=True)
env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_MODELS": MODELS_DIR,
       "OLLAMA_SCHED_SPREAD": "1",        # répartit le modèle sur les deux GPU
       "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_KEEP_ALIVE": "30m"}
server = subprocess.Popen(["ollama", "serve"], env=env, stdout=open("/tmp/ollama.log", "w"), stderr=subprocess.STDOUT)

import requests
BASE = "http://127.0.0.1:11434"
for _ in range(60):
    try:
        requests.get(BASE + "/api/tags", timeout=2); break
    except Exception:
        time.sleep(1)
print("Ollama répond :", requests.get(BASE + "/api/version").json())

# %%
# Les modèles à essayer. Pour chacun, plusieurs étiquettes possibles : la première qui existe est prise.
# Les tailles sont celles annoncées par Ollama ; ce notebook mesure ce qui tient *vraiment*.
CANDIDATES = [
    {"name": "qwen3.5:9b (référence PC)", "tags": ["qwen3.5:9b"]},
    {"name": "qwen3.5:27b", "tags": ["qwen3.5:27b"]},
    {"name": "qwen3.5:35b (MoE, 3 B actifs)", "tags": ["qwen3.5:35b", "qwen3.5:35b-a3b"]},
    {"name": "70B très compressé (limite de la mémoire)", "tags": ["llama3.3:70b-instruct-q2_K"]},
]
SKIP = []                       # ex. ["70B"] pour gagner du temps
FORCE_PARTIAL = False           # True : répondre même si une partie du modèle déborde sur le CPU (très lent)

def pull(tag):
    started = time.time()
    with requests.post(BASE + "/api/pull", json={"model": tag, "stream": True}, stream=True, timeout=3600) as r:
        if r.status_code != 200:
            return False, f"HTTP {r.status_code} : {r.text[:200]}", 0
        last = 0
        for line in r.iter_lines():
            if not line:
                continue
            msg = json.loads(line)
            if "error" in msg:
                return False, msg["error"], 0
            if msg.get("total") and time.time() - last > 20:
                print(f"   {msg.get('status','')[:30]} {msg.get('completed',0)/msg['total']:.0%}", flush=True); last = time.time()
    return True, "", time.time() - started

def chat(tag, system, user, fmt=None, num_predict=None):
    body = {"model": tag, "stream": False, "think": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {**OPTIONS, **({"num_predict": num_predict} if num_predict else {})}}
    if fmt:
        body["format"] = fmt
    started = time.time()
    r = requests.post(BASE + "/api/chat", json=body, timeout=1800)
    r.raise_for_status()
    data = r.json()
    return data, time.time() - started

def placement(tag):
    """(total size, part held in GPU memory) of the model currently loaded."""
    for m in requests.get(BASE + "/api/ps").json().get("models", []):
        return m.get("size", 0), m.get("size_vram", 0)      # only one model is loaded at a time
    return 0, 0

def gpu_usage():
    out = sh("nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits").stdout.split()
    return [int(x) for x in out]

# %%
capacity, answers_files = [], []
for candidate in CANDIDATES:
    name = candidate["name"]
    row = {"name": name, "tag": None, "status": "", "download_s": None, "size_gb": None,
           "on_gpu_pct": None, "gpu_used_mib": None, "tokens_per_s": None, "answered": 0}
    capacity.append(row)
    if any(s in name for s in SKIP):
        row["status"] = "ignoré"; continue
    print(f"\n=== {name}")
    tag, error = None, ""
    for t in candidate["tags"]:
        ok, error, seconds = pull(t)
        if ok:
            tag, row["download_s"] = t, round(seconds); break
        print("   étiquette", t, "indisponible :", error[:120])
    if not tag:
        row["status"] = "introuvable chez Ollama : " + error[:80]; continue
    row["tag"] = tag
    try:
        # chargement + mesure de la vitesse sur une génération de ~200 jetons
        data, _ = chat(tag, "Tu es un assistant.", "Écris un paragraphe d'environ 150 mots sur le métier d'ingénieur énergie.", num_predict=220)
        speed = data["eval_count"] / (data["eval_duration"] / 1e9)
        size, vram = placement(tag)
        row.update(size_gb=round(size / 1e9, 1), on_gpu_pct=round(100 * vram / size) if size else None,
                   gpu_used_mib=gpu_usage(), tokens_per_s=round(speed, 1))
        print(f"   taille {row['size_gb']} Go, {row['on_gpu_pct']} % sur GPU, {row['gpu_used_mib']} MiB utilisés, {row['tokens_per_s']} jetons/s")
        if (row["on_gpu_pct"] or 0) < 95 and not FORCE_PARTIAL:
            row["status"] = f"trop gros : {row['on_gpu_pct']} % seulement sur les GPU"; continue
        results = []
        for i, p in enumerate(PROMPTS):
            data, seconds = chat(tag, p["system"], p["user"], p.get("format"))
            results.append({"id": p["id"], "content": data["message"]["content"], "seconds": round(seconds, 2),
                            "tokens": data.get("eval_count")})
            if i % 25 == 0:
                print(f"   {i}/{len(PROMPTS)}", flush=True)
        safe = re.sub(r"[^a-z0-9]+", "_", tag.lower())
        path = f"/kaggle/working/answers_{safe}.json"
        json.dump({"model": tag, "name": name, "options": OPTIONS, "answers": results}, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        row["answered"], row["status"] = len(results), "ok"
        answers_files.append(path)
    except Exception as problem:
        row["status"] = f"erreur : {type(problem).__name__}: {str(problem)[:100]}"
    finally:
        sh(f"ollama stop {tag}"); sh(f"ollama rm {tag}")       # libère le disque pour le suivant
        json.dump(capacity, open("/kaggle/working/capacity.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# %%
import pandas as pd
table = pd.DataFrame(capacity)[["name", "status", "size_gb", "on_gpu_pct", "tokens_per_s", "answered", "download_s"]]
display(table)
print("\nFichiers à télécharger (onglet Output, ou panneau de fichiers à droite) :")
for f in sorted(glob.glob("/kaggle/working/*.json")):
    print("  ", f, round(os.path.getsize(f) / 1024), "Ko")
server.terminate()
