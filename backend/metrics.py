"""The measured figures shown on the Performances page.

Every number here is measured (report/RESULTATS.md has the method, the
confidence intervals and the limits); none is estimated. Kept as data so the
interface can lay them out, and so a figure changes in one place.
"""

METRICS = {
    "sections": [
        {
            "title": "Reconnaître le métier d'une expérience",
            "intro": ("Jeu de test tenu à l'écart : 1 050 expériences issues de 227 CV, découpé "
                      "par CV. Candidats : les 3 039 métiers ESCO."),
            "kpis": [
                {"label": "MRR", "value": "0,691", "note": "retriever + re-ranker"},
                {"label": "R@1", "value": "53,7 %", "note": "plafond ≈ 62 % (cohérence des étiquettes)"},
                {"label": "R@5", "value": "89,3 %", "note": "le bon métier dans les 5 premiers"},
                {"label": "Calibration (ECE)", "value": "0,058", "note": "0,340 avant calibration"},
            ],
            "table": {
                "caption": "Benchmark externe : 12 631 intitulés jamais vus (TechWolf/JobBERT)",
                "headers": ["Modèle", "MRR"],
                "rows": [["JobBERT", "0,326"], ["JobBERT V2 (meilleur publié)", "0,390"],
                         ["Ce modèle", "0,475"]],
                "highlight": 2,
            },
        },
        {
            "title": "Lire les compétences du CV",
            "kpis": [
                {"label": "Terme → compétence", "value": "77,5 %", "note": "top-1 ; 95 % de précision au seuil 0,75"},
                {"label": "Phrase → compétence", "value": "0,672", "note": "top-1, contre 0,593 avant affinage"},
            ],
        },
        {
            "title": "Déduire ce que le CV démontre sans le nommer (qwen3.5:9b, local)",
            "intro": "Une question oui/non par paire (phrase, exigence) proposée par le graphe.",
            "table": {
                "headers": ["CV → métier visé", "sans déduction", "avec déduction"],
                "rows": [["étudiante en IA → data scientist", "0 %", "26,7 %"],
                         ["développeur → software developer", "13,3 %", "26,7 %"],
                         ["infirmière → soins généraux", "1,8 %", "12,5 %"]],
            },
            "kpis": [
                {"label": "Stabilité", "value": "3/3", "note": "passes identiques, 0 réponse mal formée"},
                {"label": "Conseiller", "value": "0 inventée", "note": "61 compétences citées, toutes issues des outils"},
            ],
        },
        {
            "title": "Entreprises et lettres",
            "kpis": [
                {"label": "Dans le département", "value": "20/20", "note": "data scientist, Côte-d'Or"},
                {"label": "SIREN vérifié sur le site", "value": "16/20", "note": "le site trouvé est le bon"},
                {"label": "Lettres : termes sans source", "value": "0", "note": "11 lettres réelles"},
                {"label": "Lettres : affirmations inventées", "value": "2 → 0", "note": "après correction des consignes"},
            ],
        },
    ],
    "architecture": [
        {"step": "Graphe", "text": "Neo4j : 3 039 métiers, 13 939 compétences ESCO, secteurs (ESCO–NACE, NAF Insee) et entreprises."},
        {"step": "Retrieval", "text": "bi-encodeur multilingual-e5-base affiné, cross-encodeurs affinés, parcours du graphe."},
        {"step": "Génération", "text": "Nemotron 3 Ultra (API NVIDIA) ou qwen3.5:9b en local : questions oui/non sur des paires du graphe, lettres à partir de sources numérotées."},
        {"step": "Vérification", "text": "chaque compétence, adresse, nom et chiffre cité est recoupé avec ce que les outils ont renvoyé."},
    ],
}
