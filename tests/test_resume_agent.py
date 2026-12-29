"""The CV chat: the model proposes operations, code applies only what the student's material supports."""
from __future__ import annotations

import copy

import pytest

from src.cv_pipeline.resume import SAMPLE
from src.cv_pipeline.resume_agent import apply, cv_text, propose
from src.cv_pipeline.resume_import import Source


def source(said: str = "") -> Source:
    return Source(cv_text(SAMPLE) + "\n" + said)


def test_rewording_with_the_cvs_own_facts_is_applied():
    cv, applied, rejected = apply(SAMPLE, [
        {"op": "set_line", "section": "experience", "index": 0, "line": 0,
         "value": "Analyse de **50 000 commandes** avec **Pandas** après nettoyage."},
        {"op": "set_header", "field": "title", "value": "Étudiante ingénieure Data"}], source())
    assert cv["experience"][0]["bullets"][0].startswith("Analyse de **50 000 commandes**")
    assert cv["header"]["title"] == "Étudiante ingénieure Data"
    assert len(applied) == 2 and rejected == []


def test_an_invented_number_tool_or_skill_is_refused():
    cv, applied, rejected = apply(SAMPLE, [
        {"op": "set_line", "section": "experience", "index": 0, "line": 0,
         "value": "Analyse de **80 000 commandes** avec Pandas."},
        {"op": "add_skill", "category": "Cloud", "value": "Kubernetes"},
        {"op": "set_skills", "index": 0, "value": "Python, SQL, Spark"}], source())
    assert cv["experience"][0]["bullets"] == SAMPLE["experience"][0]["bullets"]
    assert "Kubernetes" not in str(cv["skills"]) and "Spark" not in str(cv["skills"])
    assert applied == [] and len(rejected) == 3


def test_what_the_student_says_in_the_chat_becomes_usable():
    said = "Oui, j'ai déjà utilisé Tableau pour visualiser les ventes."
    cv, applied, _ = apply(SAMPLE, [{"op": "add_skill", "category": "Visualisation", "value": "Tableau"}],
                           source(said))
    assert {"category": "Visualisation", "items": "Tableau"} in cv["skills"] and applied


def test_removals_and_moves_use_the_original_indexes():
    cv = copy.deepcopy(SAMPLE)
    cv["projects"] = [{"title": f"Projet {i}", "bullets": [f"Ligne {i}."]} for i in range(4)]
    out, applied, rejected = apply(cv, [
        {"op": "remove_item", "section": "projects", "index": 1},
        {"op": "remove_item", "section": "projects", "index": 3},
        {"op": "move_item", "section": "projects", "index": 2, "to": 0}], Source(cv_text(cv)))
    assert [p["title"] for p in out["projects"]] == ["Projet 2", "Projet 0"]
    assert len(applied) == 3 and rejected == []


def test_malformed_operations_are_reported_not_applied():
    out, applied, rejected = apply(SAMPLE, [{"op": "rewrite_everything"},
                                            {"op": "set_line", "section": "experience", "index": 7, "line": 0,
                                             "value": "x"}, "pas un objet"], source())
    assert out == apply(SAMPLE, [], source())[0] and applied == [] and len(rejected) == 2


class FakeModel:
    def __init__(self, reply):
        self.reply, self._format, self.think, self.model, self.asked = reply, None, None, "fake", []

    def generate(self, system, user):
        import json
        self.asked.append(user)
        return json.dumps(self.reply, ensure_ascii=False)


def test_a_turn_sends_the_graph_context_and_returns_a_checked_proposal():
    model = FakeModel({"message": "Je mets en avant l'analyse de données.",
                       "operations": [{"op": "set_projects_title", "value": "Projets data"},
                                      {"op": "add_skill", "category": "Données", "value": "Hadoop"}],
                       "questions": ["As-tu déjà construit un système de recommandation ?"]})
    graph = {"occupation": "scientifique des données", "covered": ["Python"], "deduced": [],
             "missing": ["construire des systèmes de recommandation"]}
    out = propose(SAMPLE, [{"role": "user", "content": "Oriente vers data scientist"}], model, graph, "data scientist")
    assert "MANQUANTES" in model.asked[0] and "construire des systèmes de recommandation" in model.asked[0]
    assert out["data"]["projects_title"] == "Projets data"
    assert [r["value"] for r in out["rejected"]] == ["Hadoop"]
    assert out["questions"] == ["As-tu déjà construit un système de recommandation ?"]


def test_an_unreadable_reply_is_an_error():
    class Broken(FakeModel):
        def generate(self, system, user):
            return "désolé"
    with pytest.raises(ValueError):
        propose(SAMPLE, [{"role": "user", "content": "x"}], Broken({}))


# ------------------------------------------------------------------ reserve
OTHER = {"projects": [{"title": "Portail client ERP", "tag": "Full-stack", "dates": "2026",
                       "bullets": ["Backend **Flask** de **30 endpoints REST** et interface **Angular**."]},
                      SAMPLE["projects"][0]]}
REPOS = [{"name": "todo-api", "language": "TypeScript", "description": "API REST de tâches en NestJS",
          "created_at": "2025-01-01", "pushed_at": "2026-03-01", "topics": ["nestjs"],
          "readme": "Une API REST avec NestJS, tests Jest et une base SQLite."},
         {"name": "fork-de-quelqu-un", "fork": True, "description": "pas à moi"}]


def test_the_reserve_holds_what_is_not_in_this_cv_once():
    from src.cv_pipeline.resume_agent import reserve
    pool = reserve(SAMPLE, [("CV dev", OTHER)], REPOS)
    assert [r["item"]["title"] for r in pool] == ["Portail client ERP", "Todo api"]
    assert pool[1]["origin"] == "ton GitHub" and pool[1]["item"]["bullets"] == ["API REST de tâches en NestJS."]


def test_a_reserve_item_is_added_with_lines_checked_against_its_source():
    from src.cv_pipeline.resume_agent import reserve
    pool = reserve(SAMPLE, [("CV dev", OTHER)], REPOS)
    cv, applied, rejected = apply(SAMPLE, [
        {"op": "add_item", "from": "R2", "to": 0,
         "lines": ["API REST en **NestJS** testée avec **Jest**.", "Déployée sur **Kubernetes** pour 10 000 utilisateurs."]},
        {"op": "add_item", "from": "R1"},
        {"op": "add_item", "from": "R9"}], source(), pool)
    assert [p["title"] for p in cv["projects"]][:1] == ["Todo api"]
    assert cv["projects"][0]["bullets"] == ["API REST en **NestJS** testée avec **Jest**."]
    assert cv["projects"][-1]["title"] == "Portail client ERP"
    assert len(applied) == 2 and {r["why"][:8] for r in rejected} == {"absent d", "élément "}


def test_the_chat_shows_the_reserve_to_the_model():
    from src.cv_pipeline.resume_agent import reserve
    pool = reserve(SAMPLE, [("CV dev", OTHER)], REPOS)
    model = FakeModel({"message": "J'ajoute ton portail ERP.", "operations": [
        {"op": "add_item", "from": "R1", "to": 0}, {"op": "add_skill", "category": "Développement", "value": "Flask"}]})
    out = propose(SAMPLE, [{"role": "user", "content": "CV orienté développement"}], model, reserve_items=pool)
    assert "RÉSERVE" in model.asked[0] and "R1 [projects, ton CV « CV dev »]" in model.asked[0]
    assert out["data"]["projects"][0]["title"] == "Portail client ERP" and out["rejected"] == []
    assert "Flask" in str(out["data"]["skills"])


# -------------------------------------------------------- every field, spacing
def test_every_field_can_be_edited_but_personal_facts_only_as_the_student_gave_them():
    said = "Mon nouveau numéro est 06 11 22 33 44 et j'habite à Lyon. Mon portfolio : https://camille.dev"
    cv, applied, rejected = apply(SAMPLE, [
        {"op": "set_field", "path": "header.phone", "value": "06 11 22 33 44"},
        {"op": "set_field", "path": "header.location", "value": "Lyon, France"},
        {"op": "set_field", "path": "header.email", "value": "camille@autre.fr"},
        {"op": "set_field", "path": "skills[0].category", "value": "Data"},
        {"op": "set_field", "path": "education[0].details", "value": "Diplôme prévu en juillet 2027"},
        {"op": "set_field", "path": "experience[0].bullets", "value": "x"},
        {"op": "add_link", "label": "Portfolio", "url": "https://camille.dev"},
        {"op": "add_link", "label": "Blog", "url": "https://invente.example"},
        {"op": "remove_item", "section": "links", "index": 0}], source(said))
    h = cv["header"]
    assert h["phone"] == "06 11 22 33 44" and h["email"] == SAMPLE["header"]["email"]
    assert cv["skills"][0]["category"] == "Data"
    assert [link["label"] for link in h["links"]] == ["GitHub : cmartin", "Portfolio"]
    assert {r["why"][:6] for r in rejected} == {"absent", "champ ", "adress"} and len(rejected) == 3
    assert h["location"] == "Lyon, France"


def test_the_student_can_describe_a_new_entry_in_the_chat():
    said = ("J'ai fait un hackathon chez Capgemini en mars 2026 : une application de covoiturage "
            "en React Native, 2e place sur 30 équipes.")
    cv, applied, rejected = apply(SAMPLE, [{"op": "new_item", "section": "projects", "to": 0, "fields": {
        "title": "Application de covoiturage", "tag": "React Native", "dates": "mars 2026",
        "bullets": ["Application de covoiturage en **React Native** : **2e place** sur **30 équipes**.",
                    "Utilisée par 5 000 personnes."]}}], source(said))
    first = cv["projects"][0]
    assert first["title"] == "Application de covoiturage" and first["tag"] == "React Native"
    assert len(first["bullets"]) == 1 and [r["value"] for r in rejected] == ["Utilisée par 5 000 personnes."]


def test_the_spacing_is_a_choice_and_the_cv_stays_on_one_page():
    from src.cv_pipeline.resume import fit
    cv, applied, _ = apply(SAMPLE, [{"op": "set_spacing", "value": "serree"}], source())
    assert cv["layout"]["spacing"] == "serree" and applied
    assert fit(cv)[1] == 0.8 and fit(SAMPLE)[1] == 1.3
    assert apply(SAMPLE, [{"op": "set_spacing", "value": "énorme"}], source())[2]


def test_adding_beyond_what_fits_one_page_is_refused():
    from src.cv_pipeline.resume_agent import reserve
    cv = copy.deepcopy(SAMPLE)
    cv["projects"] = [{"title": f"Projet {i}", "bullets": [f"Ligne {i}."]} for i in range(5)]
    pool = reserve(cv, [("CV dev", OTHER)], REPOS)
    out, applied, rejected = apply(cv, [{"op": "add_item", "from": "R1"},
                                        {"op": "remove_item", "section": "projects", "index": 4},
                                        {"op": "add_item", "from": "R2"}], Source(cv_text(cv)), pool)
    assert len(out["projects"]) == 5 and out["projects"][-1]["title"] == "Portail client ERP"
    assert "une page" in rejected[0]["why"]


def test_the_same_removal_asked_twice_removes_one_item():
    cv = copy.deepcopy(SAMPLE)
    cv["projects"] = [{"title": f"Projet {i}", "bullets": [f"Ligne {i}."]} for i in range(3)]
    out, applied, _ = apply(cv, [{"op": "remove_item", "section": "projects", "index": 0}] * 3, Source(cv_text(cv)))
    assert [p["title"] for p in out["projects"]] == ["Projet 1", "Projet 2"] and len(applied) == 1


def test_an_empty_cv_is_built_from_what_the_student_tells():
    said = ("J'ai fait un stage de deux mois chez Garage Martin à Dijon en juillet 2026, "
            "je faisais les vidanges et le changement des pneus. Je prépare un bac pro maintenance des véhicules.")
    model = FakeModel({"message": "J'ai ajouté ton stage et ta formation.", "operations": [
        {"op": "new_item", "section": "experience", "fields": {
            "role": "Stagiaire mécanicien", "organization": "Garage Martin", "place": "Dijon", "dates": "juillet 2026",
            "bullets": ["Vidanges et changement des pneus."]}},
        {"op": "new_item", "section": "education", "fields": {"school": "", "degree": "Bac pro maintenance des véhicules"}}],
        "questions": ["Dans quel lycée prépares-tu ton bac pro ?"]})
    empty = {"header": {"full_name": "Sam Exemple", "email": "sam@exemple.fr"}}
    out = propose(empty, [{"role": "user", "content": said}], model)
    assert "LE CV EST (PRESQUE) VIDE" in model.asked[0]
    assert out["data"]["experience"][0]["organization"] == "Garage Martin"
    assert out["data"]["experience"][0]["bullets"] == ["Vidanges et changement des pneus."]
    assert out["questions"] == ["Dans quel lycée prépares-tu ton bac pro ?"]
    filled = propose(out["data"], [{"role": "user", "content": "ok"}], FakeModel({"message": "", "operations": []}))
    assert filled is not None


def test_a_worded_title_passes_but_an_invented_company_in_it_does_not():
    said = "J'ai fait un stage de deux mois dans un garage à Dijon, je faisais les vidanges."
    cv, applied, rejected = apply({}, [
        {"op": "new_item", "section": "experience", "fields": {"role": "Stagiaire mécanicien", "place": "Dijon",
                                                               "bullets": ["Vidanges."]}},
        {"op": "new_item", "section": "experience", "fields": {"role": "Stagiaire chez Renault", "place": "Dijon"}}],
        Source(said))
    assert [e["role"] for e in cv["experience"]] == ["Stagiaire mécanicien"]
    assert len(rejected) == 1


def test_skills_said_are_kept_even_when_others_in_the_same_value_are_not():
    said = "Je faisais les vidanges et je changeais les plaquettes de frein."
    cv, applied, rejected = apply({}, [{"op": "add_skill", "category": "Maintenance",
                                        "value": "Vidange, pneumatiques, plaquettes de frein"}], Source(said))
    assert cv["skills"] == [{"category": "Maintenance", "items": "Vidange, plaquettes de frein"}]
    assert [r["value"] for r in rejected] == ["pneumatiques"] and applied


def test_a_proposal_refused_whole_gets_one_more_try_with_the_same_checks():
    invented = {"message": "Voici.", "operations": [{"op": "set_profile", "value": "Expert Kubernetes avec 12 ans de pratique."}]}
    honest = {"message": "Refait.", "operations": [{"op": "set_profile", "value": SAMPLE["experience"][0]["bullets"][0]}]}

    class Model(FakeModel):
        def __init__(self, *replies):
            super().__init__(replies[0])
            self.replies, self.asked = list(replies), []

        def generate(self, system, user):
            self.asked.append(user)
            import json
            return json.dumps(self.replies.pop(0))

    model = Model(invented, honest)
    out = propose(SAMPLE, [{"role": "user", "content": "Ajoute un profil"}], model)
    assert out["applied"] and out["message"] == "Refait." and "Kubernetes" in model.asked[1]
    model = Model(invented, invented)                  # it insists: refused again, and never a third call
    out = propose(SAMPLE, [{"role": "user", "content": "Ajoute un profil"}], model)
    assert not out["applied"] and out["rejected"] and len(model.asked) == 2
