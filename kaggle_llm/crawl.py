# %% [markdown]
# # Vérifier les sites des entreprises à grande échelle (sur Kaggle)
#
# La plateforme classe les entreprises en trois niveaux : **1** une adresse de candidature publiée
# sur leur site, **2** leur site vérifié (sans adresse), **3** seulement le registre. Sur le PC, la
# vérification avance d'environ 20 entreprises toutes les 9 minutes. Ce notebook fait **le même
# travail, avec le même code** (`companies.py` de la plateforme, embarqué ci-dessous), mais avec
# 200 sites vérifiés en même temps, pendant 11 h au plus (sur la machine de Kaggle : ton PC peut être éteint).
#
# Les règles ne changent pas : le site doit montrer le SIREN ou l'adresse de l'entreprise ;
# seules les adresses publiées par l'entreprise sur son propre domaine sont gardées (jamais devinées) ;
# `robots.txt` est respecté ; une dizaine de pages au plus par site.
#
# **Avant de lancer** (panneau de droite) : *Accelerator* = **None**, *Internet* = **On**.
#
# ## ⚠️ Lancer avec **Save Version → Save & Run All (Commit)**, pas avec « Run All »
# Avec « Run All », les fichiers produits **disparaissent** quand la session se ferme. Avec
# *Save & Run All*, Kaggle tourne seul (onglet fermé, PC éteint) et **garde** `crawl_results.jsonl`
# dans l'onglet *Output* de la version. Durée : jusqu'à 11 h.
#
# Rien d'autre à ajouter : le notebook télécharge lui-même le registre SIRENE (15-20 minutes).
# *Facultatif* : si tu as déjà une base (sortie du notebook **sirene**, ou une session précédente de
# celui-ci avec `crawl_results.jsonl`), l'ajouter en **Add Input** évite de refaire le travail.
#
# À la fin : **Output** → télécharger `crawl_results.jsonl`, puis sur le PC :
# `python -m scripts.import_crawl chemin\vers\crawl_results.jsonl`

# %%
import os
HOURS = float(os.environ.get("CRAWL_HOURS", 11))     # Kaggle stops a version at 12 h: 11 leaves time to write
WORKERS = int(os.environ.get("CRAWL_WORKERS", 200))  # sites checked at once: the time is spent waiting for them
# Several notebooks at once: each takes the companies whose SIREN falls in its part
# (crawl_part1/2/3.ipynb set these); one notebook alone checks everything.
PART = int(os.environ.get("CRAWL_PART", 1))
PARTS = int(os.environ.get("CRAWL_PARTS", 1))
CHUNK = int(os.environ.get("CRAWL_CHUNK", 2000))    # companies per batch (results saved after each)
# Tous les secteurs avancent au même rythme (informatique, commerce, santé, mécanique, restauration…) :
# à tout moment, chaque secteur d'activité a la même part de ses entreprises vérifiée, pour que chaque
# métier ait des entreprises même si la session s'arrête tôt.

# %%
import base64, glob, json, os, subprocess, sys, threading, time, traceback
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeout
from dataclasses import asdict

for package, module in (("httpx", "httpx"), ("dnspython", "dns"), ("duckdb", "duckdb")):
    for attempt in range(1, 6):                          # pip also needs the network: retried
        try:
            __import__(module)
            break
        except ImportError:
            code = subprocess.run([sys.executable, "-m", "pip", "install", "-q", package]).returncode
            print(package, "installé" if code == 0 else f"échec d'installation (essai {attempt}/5)")
            if code:
                time.sleep(20 * attempt)
    else:
        raise RuntimeError(f"{package} ne s'installe pas : vérifie que Internet = On (panneau de droite).")

# %% [markdown]
# ## Le code de la plateforme
# Les fichiers ci-dessous sont ceux du projet, recopiés tels quels au moment où le notebook a été généré.

# %%
os.chdir("/kaggle/working" if os.path.isdir("/kaggle/working") else ".")
# @@EMBED src/cv_pipeline/__init__.py
# @@EMBED src/cv_pipeline/companies.py
# @@EMBED src/cv_pipeline/company_base.py
# @@EMBED kaggle_llm/sirene.py
assert os.path.exists("src/cv_pipeline/companies.py"), (
    "Le code de la plateforme manque : importe sur Kaggle le fichier crawl.ipynb (pas crawl.py).")
open("src/__init__.py", "a").close()
sys.path.insert(0, os.getcwd())
from src.cv_pipeline import companies as co
from src.cv_pipeline.company_base import CompanyBase, _as_api
print("companies.py chargé :", co.USER_AGENT)

# %% [markdown]
# ## Les entrées : la base SIRENE, et ce qui a déjà été vérifié

# %%
INPUT = os.environ.get("CRAWL_INPUT", "/kaggle/input")      # another folder to try it on a PC
found = sorted(glob.glob(f"{INPUT}/**/sirene_entreprises.parquet", recursive=True))
if found:
    BASE = found[0]
else:
    # No base given as input: build it here, with the code of kaggle_llm/sirene.ipynb
    # (downloads the register from data.gouv.fr, about 15-20 minutes).
    scratch = "/kaggle/temp" if os.path.isdir("/kaggle/temp") else "/tmp"
    os.environ["SIRENE_WORK"] = f"{scratch}/sirene_raw"
    os.environ["SIRENE_OUT"] = f"{scratch}/sirene_base"
    os.makedirs(os.environ["SIRENE_OUT"], exist_ok=True)
    print("Pas de base SIRENE en entrée : construction ici (15 à 20 minutes)…")
    exec(compile(open("kaggle_llm/sirene.py", encoding="utf-8").read(), "sirene.py", "exec"), {"__name__": "sirene"})
    BASE = f"{os.environ['SIRENE_OUT']}/sirene_entreprises.parquet"
    import shutil
    shutil.rmtree(os.environ["SIRENE_WORK"], ignore_errors=True)    # the 4 GB of raw files
    shutil.rmtree("kaggle_llm", ignore_errors=True)                  # keep Output to the results
assert os.path.exists(BASE), "La base SIRENE n'a pas pu être construite : voir les messages ci-dessus."
OUT = f"crawl_results_part{PART}.jsonl" if PARTS > 1 else "crawl_results.jsonl"
done = set()
def finished(row):
    """A company cut off by the time limit is tried again next session."""
    return bool(row.get("lead")) or not row.get("timeout")

for previous in glob.glob(f"{INPUT}/**/crawl_results*.jsonl", recursive=True):
    with open(previous, encoding="utf-8") as source, open(OUT, "a", encoding="utf-8") as target:
        for line in source:
            row = json.loads(line)
            if finished(row):
                done.add(row["siren"])
            target.write(line)
if os.path.exists(OUT) and not done:                  # same session, cell run again
    done = {r["siren"] for r in map(json.loads, open(OUT, encoding="utf-8")) if finished(r)}
print("base :", BASE, "| déjà vérifiées :", len(done))

# %%
base = CompanyBase(BASE)
con = base.con
con.execute("""
CREATE TABLE queue AS
SELECT siren, min(substr(naf, 1, 2)) AS division FROM sirene GROUP BY siren""")
if done:
    import pyarrow as pa
    con.register("done_df", pa.table({"siren": sorted(done)}))
    con.execute("DELETE FROM queue WHERE siren IN (SELECT siren FROM done_df)")
if PARTS > 1:                                            # this notebook's part only
    con.execute(f"DELETE FROM queue WHERE CAST(siren AS BIGINT) % {PARTS} <> {PART - 1}")
    print(f"partie {PART} sur {PARTS}")
# every sector at the same pace: a company's place is its rank within its sector divided by the
# sector's size, so at any moment each sector has the same share done (retail as much as chemistry)
queue = [r[0] for r in con.execute("""
    SELECT siren FROM (SELECT siren, division,
                              row_number() OVER (PARTITION BY division ORDER BY hash(siren)) AS turn,
                              count(*) OVER (PARTITION BY division) AS size FROM queue)
    ORDER BY turn::DOUBLE / size, division""").fetchall()]
if os.environ.get("CRAWL_LIMIT"):                       # a short trial run
    queue = queue[:int(os.environ["CRAWL_LIMIT"])]
print(len(queue), "entreprises à vérifier, dans",
      con.execute("SELECT count(DISTINCT division) FROM queue").fetchone()[0], "secteurs d'activité, qui avancent au même rythme")

# %% [markdown]
# ## La vérification
# Chaque lot affiche : entreprises vues, niveau 1 (adresse), niveau 2 (site seul), débit.

# %%
# Lookups spread over public resolvers -- Kaggle's own one seemed to slow down after tens of
# thousands -- but only if they answer from here (some networks block them).
if "DNS_SERVERS" not in os.environ:
    os.environ["DNS_SERVERS"] = "1.1.1.1,8.8.8.8,9.9.9.9,1.0.0.1,8.8.4.4,149.112.112.112"
    if not (co.resolves("google.com") and co.resolves("data.gouv.fr")):
        del os.environ["DNS_SERVERS"]
print("DNS :", os.environ.get("DNS_SERVERS") or "résolveur de la machine")
deadline = time.time() + HOURS * 3600
started, seen, emails, sites = time.time(), 0, 0, 0
from collections import Counter


def firms_of(sirens):
    rows = base._rows("SELECT *, NULL AS km, NULL AS firm_km FROM sirene WHERE siren IN (SELECT unnest(?)) "
                      "ORDER BY siren, is_head_office DESC", [list(sirens)])
    return _as_api(rows)


def online() -> bool:
    """Can this machine reach the web at all? A Kaggle network outage would otherwise record a whole
    batch as 'no site' and never try those companies again."""
    import httpx
    for url in ("https://www.google.com", "https://www.data.gouv.fr", "https://1.1.1.1"):
        try:
            httpx.get(url, timeout=10)
            return True
        except Exception:
            continue
    return False


def wait_online(limit_minutes=45) -> bool:
    started = time.time()
    while not online():
        if time.time() - started > limit_minutes * 60:
            return False
        print(f"réseau coupé : j'attends qu'il revienne ({(time.time() - started) / 60:.0f} min)…", flush=True)
        time.sleep(60)
    return True


def check(firm, fetcher):
    trace = {}
    try:
        return co.find_contact(firm, fetcher, None, keep_site=True, trace=trace), trace
    except Exception as problem:                         # one broken site never stops the run
        return None, {"why": f"error:{type(problem).__name__}"}


def run_batch(firms):
    # a fresh web client every batch, its pool sized for every worker: a slow
    # site of the previous batch can no longer hold connections the next one needs
    fetcher = co.Fetcher(cache_dir="/tmp/pages", connections=WORKERS * 2)
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    futures = {pool.submit(check, firm, fetcher): firm for firm in firms}
    results = {}
    try:
        # each worker has CHUNK / WORKERS sites; most answer in seconds, none takes over 45 s
        for future in as_completed(futures, timeout=CHUNK / WORKERS * 30 + 60):
            results[futures[future]["siren"]] = future.result()
    except FuturesTimeout:
        pass                                             # the slowest sites: tried again next session
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        fetcher.close()                                  # stragglers fail fast instead of lingering
        try:
            fetcher.clear()
        except Exception:
            pass
    return results


skipped = 0
with open(OUT, "a", encoding="utf-8") as out:
    for start in range(0, len(queue), CHUNK):
        if time.time() > deadline:
            print("durée atteinte : arrêt propre")
            break
        # sites stuck past a batch's time limit keep their threads; piling up for hours they end in
        # "can't start new thread" / "too many open files": let them drain before starting more
        drained = time.time()
        while threading.active_count() > WORKERS * 2 and time.time() - drained < 600:
            time.sleep(10)
        firms, results = [], None
        for attempt in range(1, 4):
            try:
                if not wait_online():
                    break
                firms = firms_of(queue[start:start + CHUNK])
                results = run_batch(firms)
                found = sum(1 for lead, _ in results.values() if lead)
                # nothing found in a big batch while the network is gone: the batch is redone, not saved
                if len(firms) >= 200 and found == 0 and not online():
                    print(f"lot {start // CHUNK + 1} : réseau perdu pendant le lot, je le refais (essai {attempt}/3)", flush=True)
                    results = None
                    continue
                break
            except Exception:                            # never lose the whole run for one batch
                print(f"lot {start // CHUNK + 1} : erreur, nouvel essai ({attempt}/3)\n{traceback.format_exc(limit=3)}", flush=True)
                results = None
                time.sleep(30)
        if results is None:
            skipped += len(queue[start:start + CHUNK])
            print(f"lot {start // CHUNK + 1} laissé de côté (repris à la prochaine session)", flush=True)
            continue
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        why = Counter()
        for firm in firms:
            lead, trace = results.get(firm["siren"], (None, {"why": "timeout"}))
            level = 1 if lead and lead.email else 2 if lead else 3
            emails += level == 1
            sites += level == 2
            if level == 3:
                why[trace.get("why", "?")] += 1
            row = {"siren": firm["siren"], "level": level, "at": now, "timeout": firm["siren"] not in results,
                   "why": trace.get("why", ""), "lead": None}
            try:
                row["lead"] = asdict(lead) if lead else None
                line = json.dumps(row, ensure_ascii=False, default=str)
                line.encode("utf-8")                     # a site's broken characters (lone surrogates) fail here, not in the file
            except Exception:
                line = json.dumps(row, ensure_ascii=True, default=str)   # \u escapes: always writable
            out.write(line + "\n")
        out.flush()
        seen += len(firms)
        rate = seen / max(1, time.time() - started) * 3600
        print(f"{seen:7} vues | niveau 1 : {emails:6} | niveau 2 : {sites:6} | {rate:,.0f} entreprises/h"
              f" | pas trouvées : {dict(why.most_common(5))} | fils : {threading.active_count()}", flush=True)
if skipped:
    print(f"{skipped} entreprises laissées de côté à cause du réseau : relance ce notebook avec sa sortie en entrée.")

print(f"fin : {seen} entreprises vérifiées en {(time.time() - started) / 3600:.1f} h — "
      f"{emails} avec adresse, {sites} avec site seul. Résultat : {os.path.abspath(OUT)}")

# %% [markdown]
# ## Ensuite, sur le PC
# 1. **Output** → télécharger `crawl_results.jsonl`.
# 2. `python -m scripts.import_crawl C:\Users\...\Downloads\crawl_results.jsonl`
#    (les entreprises vérifiées entrent dans le graphe Neo4j, niveaux 1 et 2).
# 3. Pour continuer demain : nouvelle session de ce notebook avec sa propre sortie en entrée.
