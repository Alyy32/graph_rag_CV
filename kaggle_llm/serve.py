# %% [markdown]
# # Un gros modèle sur Kaggle (2 × T4), pour la plateforme de ton PC
#
# Ce notebook télécharge un gros modèle, le fait tourner sur les deux GPU de Kaggle, et l'ouvre à ta
# plateforme par une adresse internet protégée par **une clé secrète** (sans clé : refus).
# À la fin, il affiche **3 lignes à copier dans ton fichier `.env`**, sur ton PC. Puis on relance la plateforme.
#
# **Réglages Kaggle** (panneau de droite) : *Accelerator* = **GPU T4 x2**, *Internet* = **On**.
# **Laisse l'onglet ouvert** : la session s'arrête si elle reste inactive, et en tout cas après 12 h maximum.
#
# ⚠️ Ce que la plateforme envoie au modèle (extraits du CV, phrases, questions) passe par Kaggle et un
# tunnel Cloudflare. Pour des tests, utilise des CV d'exemple.

# %%
MODEL = "qwen3.5:27b"        # ~17 Go : tient largement sur 2 × T4. Autre choix testé par benchmark.ipynb.
FALLBACK_MODELS = ["qwen3.5:35b", "qwen3.5:9b"]   # essayés dans l'ordre si MODEL n'existe pas

# %%
import json, os, re, secrets, subprocess, sys, threading, time

def sh(cmd):
    return subprocess.run(cmd, shell=True, text=True, capture_output=True)

gpus = sh("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader").stdout.strip().splitlines()
print(len(gpus), "GPU :", gpus)
assert gpus, "Pas de GPU : choisir « GPU T4 x2 » dans les réglages."

# %%
print(sh("apt-get -qq update && apt-get -qq install -y zstd pciutils lshw curl").returncode)
install = sh("curl -fsSL https://ollama.com/install.sh | sh")
print(install.stdout[-300:], install.stderr[-300:])

env = {**os.environ, "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_MODELS": "/tmp/ollama_models",
       "OLLAMA_SCHED_SPREAD": "1", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
       "OLLAMA_KEEP_ALIVE": "24h"}      # le modèle reste en mémoire : pas de rechargement entre deux questions
os.makedirs(env["OLLAMA_MODELS"], exist_ok=True)
ollama = subprocess.Popen(["ollama", "serve"], env=env, stdout=open("/tmp/ollama.log", "w"), stderr=subprocess.STDOUT)

import requests
for _ in range(60):
    try:
        requests.get("http://127.0.0.1:11434/api/tags", timeout=2); break
    except Exception:
        time.sleep(1)
print("Ollama :", requests.get("http://127.0.0.1:11434/api/version").json())

# %%
def pull(tag):
    with requests.post("http://127.0.0.1:11434/api/pull", json={"model": tag, "stream": True}, stream=True, timeout=7200) as r:
        last = 0
        for line in r.iter_lines():
            if not line:
                continue
            msg = json.loads(line)
            if "error" in msg:
                return msg["error"]
            if msg.get("total") and time.time() - last > 20:
                print(f"   {msg.get('status','')[:30]} {msg.get('completed',0)/msg['total']:.0%}", flush=True); last = time.time()
    return None

SERVED = None
for tag in [MODEL, *FALLBACK_MODELS]:
    print("Téléchargement de", tag, "...")
    error = pull(tag)
    if error is None:
        SERVED = tag; break
    print("   indisponible :", error[:120])
assert SERVED, "Aucun modèle n'a pu être téléchargé : vérifier qu'Internet est sur On."

# chargement + test de vitesse + vérification qu'il tient sur les GPU
body = {"model": SERVED, "stream": False, "think": False, "options": {"temperature": 0, "seed": 0, "num_ctx": 8192, "num_predict": 200},
        "messages": [{"role": "user", "content": "Écris un court paragraphe sur le métier d'ingénieur énergie."}]}
data = requests.post("http://127.0.0.1:11434/api/chat", json=body, timeout=1800).json()
speed = data["eval_count"] / (data["eval_duration"] / 1e9)
loaded = requests.get("http://127.0.0.1:11434/api/ps").json()["models"][0]
share = round(100 * loaded["size_vram"] / loaded["size"])
print(f"{SERVED} : {loaded['size']/1e9:.1f} Go, {share} % sur les GPU, {speed:.1f} jetons/s")
assert share >= 95, "Le modèle déborde sur le CPU : choisir un modèle plus petit (FALLBACK_MODELS)."

# %%
# Le verrou : un petit relais qui refuse toute requête sans la clé, avant qu'elle n'atteigne Ollama.
# (Ollama n'a pas d'authentification ; sans ce relais, quiconque aurait l'adresse pourrait s'en servir.)
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = secrets.token_urlsafe(32)
STATS = {"ok": 0, "refused": 0, "last": None}

class Relay(BaseHTTPRequestHandler):
    def _handle(self):
        given = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        if not hmac.compare_digest(given.encode(), TOKEN.encode()):
            STATS["refused"] += 1
            self.send_response(401); self.send_header("Content-Length", "0"); self.end_headers(); return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or None
        try:
            r = requests.request(self.command, "http://127.0.0.1:11434" + self.path, data=body, timeout=1800,
                                 headers={"Content-Type": self.headers.get("Content-Type", "application/json")})
            payload, status = r.content, r.status_code
        except Exception as problem:
            payload, status = str(problem).encode(), 502
        STATS["ok"] += 1; STATS["last"] = time.strftime("%H:%M:%S")
        self.send_response(status); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload)
    do_GET = do_POST = _handle
    def log_message(self, *args):
        pass

relay = ThreadingHTTPServer(("127.0.0.1", 11435), Relay)
threading.Thread(target=relay.serve_forever, daemon=True).start()
print("Relais protégé prêt sur le port 11435")

# %%
# Le tunnel : une adresse https publique temporaire (Cloudflare, sans compte), qui mène au relais.
print(sh("curl -fsSL -o /tmp/cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 && chmod +x /tmp/cloudflared").stderr[-200:])
tunnel = subprocess.Popen(["/tmp/cloudflared", "tunnel", "--url", "http://127.0.0.1:11435", "--no-autoupdate"],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
URL = None
started = time.time()
while time.time() - started < 90 and not URL:
    line = tunnel.stdout.readline()
    found = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line or "")
    if found:
        URL = found.group(0)
assert URL, "Le tunnel n'a pas démarré : relancer cette cellule."
threading.Thread(target=lambda: [None for _ in tunnel.stdout], daemon=True).start()   # vide le tuyau

# %%
# Deux vérifications : sans clé → refusé ; avec la clé → le modèle répond.
time.sleep(5)
no_key = requests.get(URL + "/api/tags", timeout=30).status_code
with_key = requests.get(URL + "/api/tags", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=30)
print("sans clé :", no_key, "(attendu 401)  |  avec la clé :", with_key.status_code, [m["name"] for m in with_key.json().get("models", [])])
assert no_key == 401 and with_key.status_code == 200, "La protection ne fonctionne pas : ne rien copier."

print("\n" + "=" * 62)
print("À COPIER DANS LE FICHIER .env DE TON PC (puis relancer lancer.bat) :\n")
print(f"REASONER_URL={URL}/api/chat")
print(f"REASONER_MODEL={SERVED}")
print(f"REASONER_API_KEY={TOKEN}")
print("=" * 62)
print("\nNe partage pas ces lignes : la clé donne accès au modèle.")

# %%
# Garder la session vivante. Arrêter cette cellule (■) coupe le modèle et l'adresse.
try:
    while True:
        time.sleep(300)
        print(time.strftime("%H:%M"), "| requêtes servies :", STATS["ok"], "| refusées (sans clé) :", STATS["refused"],
              "| dernière :", STATS["last"], "| tunnel", "actif" if tunnel.poll() is None else "ARRÊTÉ — relancer la cellule du tunnel", flush=True)
finally:
    relay.shutdown(); tunnel.terminate(); ollama.terminate()
