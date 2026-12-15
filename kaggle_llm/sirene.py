# %% [markdown]
# # Notre propre base d'entreprises, extraite du répertoire SIRENE (sur Kaggle)
#
# Ce notebook télécharge le **répertoire SIRENE complet** publié par l'INSEE sur data.gouv.fr
# (Licence Ouverte 2.0 : réutilisation libre en citant la source), garde les **établissements actifs
# d'au moins 6 salariés** des entreprises qui acceptent la diffusion de leurs données, ajoute leurs
# **coordonnées GPS**, et produit **un seul fichier compact** : `sirene_entreprises.parquet`.
#
# Ce fichier se télécharge ensuite sur le PC (onglet *Output* à droite) et se range dans
# `data/external/sirene/` du projet : la plateforme y cherche les entreprises **sans quota et sans
# attendre** l'API publique.
#
# **Réglages Kaggle** (panneau de droite) : *Accelerator* = **None** (pas besoin de GPU),
# *Internet* = **On**. Durée : environ 15 à 25 minutes (4 Go à télécharger).
#
# Respect des données : seules les unités au statut de diffusion « O » (diffusibles) sont gardées ;
# les entrepreneurs individuels (catégorie juridique 1000) sont écartés, ce sont des personnes.

# %%
import os, re, subprocess, sys, time

def sh(cmd):
    return subprocess.run(cmd, shell=True, text=True, capture_output=True)

for package in ("duckdb", "requests"):
    try:
        __import__(package)
    except ImportError:
        print(package, sh(f"{sys.executable} -m pip install -q {package}").returncode)

import duckdb, requests

WORK = os.environ.get("SIRENE_WORK") or ("/kaggle/temp" if os.path.isdir("/kaggle") else "/tmp/sirene")
OUT = os.environ.get("SIRENE_OUT") or ("/kaggle/working" if os.path.isdir("/kaggle/working") else ".")
os.makedirs(WORK, exist_ok=True)
# at least 6 employees: the same rule as the platform (someone to read the application)
EMPLOYING = ("03", "11", "12", "21", "22", "31", "32", "41", "42", "51", "52", "53")

# %% [markdown]
# ## 1. Trouver les fichiers du mois sur data.gouv.fr
# Les adresses changent chaque mois : on les lit dans le catalogue de data.gouv.fr.

# %%
def resources(slug):
    for attempt in range(1, 7):
        try:
            response = requests.get(f"https://www.data.gouv.fr/api/1/datasets/{slug}/", timeout=60)
            response.raise_for_status()
            return response.json()["resources"]
        except (requests.RequestException, ValueError) as problem:
            if attempt == 6:
                raise
            print(f"data.gouv.fr ne répond pas ({type(problem).__name__}) : nouvel essai dans {20 * attempt} s")
            time.sleep(20 * attempt)

def pick(items, must, avoid=("historique", "succession", "doublons")):
    for r in items:
        title = r["title"].lower()
        if (r.get("format") or "").lower() == "parquet" and all(m in title for m in must) \
                and not any(a in title for a in avoid):
            return r
    raise RuntimeError(f"fichier introuvable : {must}")

sirene = resources("base-sirene-des-entreprises-et-de-leurs-etablissements-siren-siret")
geo = resources("geolocalisation-des-etablissements-du-repertoire-sirene-pour-les-etudes-statistiques")
FILES = {"unites": pick(sirene, ["stockunitelegale"]), "etablissements": pick(sirene, ["stocketablissement"]),
         "geo": pick(geo, ["géolocalisation"])}
for key, r in FILES.items():
    print(f"{key:15} {round((r.get('filesize') or 0) / 1e6):5} Mo  {r['title']}")

# %% [markdown]
# ## 2. Télécharger (4 Go environ)

# %%
def download(url, path, tries=12):
    """A 4 GB download often gets cut on Kaggle: on a network error it waits and resumes where it stopped
    (HTTP Range), instead of stopping the whole notebook."""
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    started, part = time.time(), path + ".part"
    for attempt in range(1, tries + 1):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        try:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with requests.get(url, stream=True, timeout=(30, 120), headers=headers) as response:
                if response.status_code == 416:           # already complete
                    break
                response.raise_for_status()
                if have and response.status_code != 206:  # the server ignored Range: start over
                    have = 0
                with open(part, "ab" if have else "wb") as out:
                    for chunk in response.iter_content(1 << 22):
                        out.write(chunk)
            break
        except (requests.RequestException, OSError) as problem:
            wait = min(300, 15 * attempt)
            print(f"{os.path.basename(path)} : coupure ({type(problem).__name__}), reprise dans {wait} s "
                  f"[essai {attempt}/{tries}, {os.path.getsize(part) / 1e9 if os.path.exists(part) else 0:.2f} Go déjà là]")
            if attempt == tries:
                raise
            time.sleep(wait)
    os.replace(part, path)
    print(f"{os.path.basename(path)} : {os.path.getsize(path) / 1e9:.2f} Go en {time.time() - started:.0f} s")
    return path

PATHS = {key: download(r["url"], f"{WORK}/{key}.parquet") for key, r in FILES.items()}

# %% [markdown]
# ## 3. Les colonnes disponibles
# Le dessin des fichiers évolue (NAF 2025, par exemple) : on prend les colonnes qui existent.

# %%
con = duckdb.connect()
con.execute("PRAGMA threads=4; SET memory_limit='12GB'; SET preserve_insertion_order=false")
COLUMNS = {key: [row[0] for row in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()]
           for key, path in PATHS.items()}
for key, cols in COLUMNS.items():
    print(key, len(cols), cols[:60])

def has(key, name):
    return name in COLUMNS[key]

def col(table, key, name, alias):
    """`table.name AS alias`, or NULL when this month's file has no such column."""
    return f"{table}.{name} AS {alias}" if has(key, name) else f"NULL AS {alias}"

# %% [markdown]
# ## 4. Filtrer et joindre
# Unités : actives, diffusibles, pas des entrepreneurs individuels.
# Établissements : actifs, diffusibles, au moins 6 salariés (ou le siège d'une entreprise qui en a 6).

# %%
employing = ", ".join(f"'{c}'" for c in EMPLOYING)
diffusion_u = "AND u.statutDiffusionUniteLegale = 'O'" if has("unites", "statutDiffusionUniteLegale") else ""
diffusion_e = "AND e.statutDiffusionEtablissement = 'O'" if has("etablissements", "statutDiffusionEtablissement") else ""
naf25_e = col("e", "etablissements", "activitePrincipaleNAF25Etablissement", "naf25")

con.execute(f"""
CREATE TABLE companies AS
SELECT
  e.siret, e.siren,
  u.denominationUniteLegale AS name,
  {col('u', 'unites', 'sigleUniteLegale', 'acronym')},
  {col('u', 'unites', 'denominationUsuelle1UniteLegale', 'usual_name')},
  concat_ws(' | ', NULLIF(e.enseigne1Etablissement, ''), NULLIF(e.denominationUsuelleEtablissement, '')) AS trade_names,
  e.activitePrincipaleEtablissement AS naf,
  {naf25_e},
  u.activitePrincipaleUniteLegale AS naf_company,
  e.trancheEffectifsEtablissement AS headcount_code,
  u.trancheEffectifsUniteLegale AS company_headcount_code,
  {col('u', 'unites', 'categorieEntreprise', 'category')},
  e.etablissementSiege AS is_head_office,
  trim(concat_ws(' ', e.numeroVoieEtablissement, e.typeVoieEtablissement, e.libelleVoieEtablissement)) AS street,
  e.codePostalEtablissement AS postcode,
  e.libelleCommuneEtablissement AS town,
  e.codeCommuneEtablissement AS commune
FROM read_parquet('{PATHS["etablissements"]}') e
JOIN read_parquet('{PATHS["unites"]}') u USING (siren)
WHERE u.etatAdministratifUniteLegale = 'A' {diffusion_u}
  AND coalesce(CAST(u.categorieJuridiqueUniteLegale AS VARCHAR), '') <> '1000'
  AND u.denominationUniteLegale IS NOT NULL
  AND e.etatAdministratifEtablissement = 'A' {diffusion_e}
  AND (e.trancheEffectifsEtablissement IN ({employing})
       OR (e.etablissementSiege AND u.trancheEffectifsUniteLegale IN ({employing})))
""")
print(con.execute("SELECT count(*), count(DISTINCT siren) FROM companies").fetchone(), "établissements, entreprises")

# %% [markdown]
# ## 5. Coordonnées GPS
# Le fichier de géolocalisation de l'INSEE donne directement latitude et longitude (WGS 84).

# %%
gcols = COLUMNS["geo"]
lat = "y_latitude" if "y_latitude" in gcols else None
lon = "x_longitude" if "x_longitude" in gcols else None
assert lat and lon, f"colonnes GPS introuvables : {gcols}"
con.execute(f"""
CREATE TABLE located AS
SELECT c.*, CAST(g.{lat} AS DOUBLE) AS lat, CAST(g.{lon} AS DOUBLE) AS lon
FROM companies c LEFT JOIN read_parquet('{PATHS["geo"]}') g USING (siret)""")
print(con.execute("SELECT count(*), count(lat) FROM located").fetchone(), "établissements, dont géolocalisés")

# %% [markdown]
# ## 6. Département, région, et le fichier final

# %%
con.execute("""
CREATE TABLE final AS SELECT *,
  CASE WHEN commune LIKE '97%' THEN substr(commune, 1, 3)
       WHEN commune LIKE '2A%' OR commune LIKE '2B%' THEN substr(commune, 1, 2)
       ELSE substr(commune, 1, 2) END AS departement
FROM located""")
con.execute(f"COPY final TO '{OUT}/sirene_entreprises.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)")
size = os.path.getsize(f"{OUT}/sirene_entreprises.parquet") / 1e6
n, firms, located = con.execute("SELECT count(*), count(DISTINCT siren), count(lat) FROM final").fetchone()
print(f"sirene_entreprises.parquet : {size:.0f} Mo, {n} établissements de {firms} entreprises, {located} géolocalisés")
print(con.execute("""SELECT substr(naf, 1, 2) AS division, count(*) AS n FROM final
                     GROUP BY 1 ORDER BY n DESC LIMIT 10""").fetchall())
print(con.execute("SELECT departement, count(*) FROM final WHERE departement IN ('21','75','69','13') GROUP BY 1").fetchall())

# %% [markdown]
# ## 7. À faire ensuite, sur le PC
# 1. Onglet **Output** (à droite) → télécharger `sirene_entreprises.parquet`.
# 2. Le ranger dans `PFE_Polytech/data/external/sirene/sirene_entreprises.parquet`.
# 3. Relancer la plateforme : la page Entreprises utilise alors cette base (sans quota).
#
# Source à citer : « Base Sirene des entreprises et de leurs établissements, INSEE, Licence Ouverte 2.0 ».
