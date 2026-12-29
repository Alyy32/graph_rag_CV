"""The objective sentence: the job the student is looking for, read from the CV."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.cv_pipeline.objective import find_objective  # noqa: E402

CASES = [
    ("Étudiante en 5e année d'école d'ingénieurs, à la recherche d'un stage de fin d'études "
     "en data science de 6 mois à partir de février 2027.",
     "data science", "6 mois", "février 2027"),
    ("Étudiant en Master informatique, je recherche un stage de 4 à 6 mois en développement web "
     "dès avril 2027.", "développement web", "4 à 6 mois", "avril 2027"),
    ("Élève-ingénieur ILIA à la recherche d'un stage PFE en intelligence artificielle.",
     "intelligence artificielle", "", ""),
    ("Actuellement en BTS, je suis à la recherche d'une alternance en tant que développeur full stack "
     "pour septembre 2027.", "développeur full stack", "", ""),
    ("Passionné de cuisine, à la recherche d'un stage de 8 semaines comme commis de cuisine "
     "dans un restaurant gastronomique.", "commis de cuisine", "8 semaines", ""),
    ("Je souhaite effectuer un stage dans le domaine de la cybersécurité au sein d'une PME.",
     "cybersécurité", "", ""),
    ("Computer science student looking for a 6-month internship as a data analyst starting February 2027.",
     "data analyst", "6 months", "February 2027"),
    ("En recherche d'un stage ingénieur en mécanique, d'une durée de 6 mois.",
     "mécanique", "6 mois", ""),
]


@pytest.mark.parametrize("text, job, duration, start", CASES)
def test_the_job_duration_and_start_are_read(text, job, duration, start):
    objective = find_objective(text)
    assert objective is not None
    assert objective.job == job
    assert objective.duration == duration
    assert objective.start == start


def test_a_line_break_inside_the_sentence_does_not_cut_it():
    text = "MARIE DUBOIS\nÉtudiante en informatique, à la recherche d'un\nstage de fin d'études en\ndata science à partir de mars 2027.\nCOMPÉTENCES"
    objective = find_objective(text)
    assert objective.job == "data science" and objective.start == "mars 2027"
    assert objective.studies.startswith("informatique")


def test_no_objective_sentence_gives_nothing_rather_than_a_guess():
    assert find_objective("Stage développeuse data - Groupe Seb, juin 2025 - août 2025\n"
                          "J'ai construit un pipeline de nettoyage de données") is None
    assert find_objective("") is None


def test_the_name_line_is_not_part_of_the_quoted_sentence():
    objective = find_objective("YANIS MARTIN\nÉtudiant en génie énergétique, à la recherche d'un stage de 6 mois en génie énergétique.")
    assert objective.sentence.startswith("Étudiant en génie énergétique")
    assert objective.job == "génie énergétique"


def test_the_side_column_of_a_pdf_is_not_quoted():
    side = "CONTACT\nDijon (21)\nlina@test.localhost\nCOMPÉTENCES\nHTML, CSS, JavaScript\nTypeScript, Angular\nPython, FastAPI\nLANGUES\nFrançais : langue maternelle\nAnglais : B2\nLina Exemple\n"
    seek = "À la recherche d'un stage de développeuse web de 4 mois à\npartir d'avril 2027."
    with_studies = find_objective(side + "Étudiante en 4e année d'école d'ingénieurs, informatique\n" + seek)
    assert with_studies.sentence.startswith("Étudiante en 4e année")
    assert with_studies.sentence.endswith("avril 2027")
    assert find_objective(side + seek).sentence.startswith("À la recherche d'un stage")
