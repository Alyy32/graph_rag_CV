"""The mailbox copilot may write ordinary words, never a fact the student did not give."""
from src.cv_pipeline.mail_ai import adds_facts
from src.cv_pipeline.resume_import import Source

CV = Source("Étudiant en informatique, stage de développement web avec Angular et Python chez Sopra Steria.\nNexia\nDéveloppeur web")


def test_plain_words_are_free():
    assert adds_facts("vous rencontrer lors d'un entretien pour discuter de mon profil.", CV) == []


def test_names_figures_and_tools_are_caught():
    assert set(adds_facts("j'ai 3 ans d'expérience en React chez Capgemini", CV)) >= {"3", "React", "Capgemini"}


def test_contract_claims_are_caught():
    assert adds_facts("je cherche un stage en alternance", CV) == ["alternance"]


def test_what_the_cv_or_the_answered_message_says_is_allowed():
    assert adds_facts("mon stage chez Sopra Steria avec Angular", CV) == []
    with_reply = Source(CV.text + "\nSeriez-vous disponible le 12 janvier ?")
    assert adds_facts("je suis disponible le 12 janvier", with_reply) == []
