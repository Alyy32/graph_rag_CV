"""The agent loop and its grounding check, with a scripted model.

Nothing here starts Ollama or loads a model. The model is replaced by a script
of replies, the pipeline by small fakes, so what is tested is the loop itself:
tools are dispatched, the step cap holds, and an answer naming a skill no tool
returned is caught.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.cv_pipeline.agent import MAX_STEPS, CareerAgent, longest_matches  # noqa: E402

CATALOGUE = ["data science", "perform data cleansing", "manage data",
             "manage data collection systems", "cook pasta dishes"]


class FakeExtractor:
    def __init__(self, reasoner=None):
        self.labels_en = CATALOGUE
        self.reasoner = reasoner
        self.gap_calls = []

    def extract(self, text):
        return SimpleNamespace(
            skills=[SimpleNamespace(label="perform data cleansing")],
            technologies=[SimpleNamespace(name="pandas")],
            uris=["skill:perform-data-cleansing"])

    def gap_against(self, graph, uri, found, reason=False):
        self.gap_calls.append(reason)
        return {"covered": [{"label": "perform data cleansing"}],
                "plausible": [],
                "deduced": [{"label": "data science",
                             "because": ["J'ai entraîné un modèle"]}],
                "missing": [{"label": "manage data collection systems"}]}


class FakeMatcher:
    def match(self, titles, top_n=1):
        hit = SimpleNamespace(title="data scientist", uri="occ:ds")
        return [SimpleNamespace(matches=[hit])]


def scripted(*replies):
    queue = list(replies)

    def chat(messages):
        return queue.pop(0)
    return chat


def tool(name, **args):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def say(text):
    return {"role": "assistant", "content": text}


def agent_with(*replies, reasoner=None):
    extractor = FakeExtractor(reasoner)
    return CareerAgent(extractor, graph=None, matcher=FakeMatcher(),
                       chat=scripted(*replies)), extractor


def test_tools_are_dispatched_and_the_answer_is_grounded():
    agent, extractor = agent_with(
        tool("read_cv"), tool("skill_gap", target_job="Data Scientist"),
        say("Acquis : perform data cleansing. Probable : data science. "
            "Manque : manage data collection systems."))
    run = agent.run("cv", "question")
    assert [c["tool"] for c in run.calls] == ["read_cv", "skill_gap"]
    assert run.resolved_job == "data scientist"
    assert run.steps == 3
    assert run.invented == []
    assert set(run.grounded) == {"perform data cleansing", "data science",
                                 "manage data collection systems"}
    assert [d["label"] for d in run.deduced] == ["data science"]


def test_a_skill_no_tool_returned_is_reported_as_invented():
    agent, _ = agent_with(tool("read_cv"),
                          say("Tu maîtrises perform data cleansing et cook pasta dishes."))
    run = agent.run("cv", "question")
    assert run.invented == ["cook pasta dishes"]
    assert run.grounded == ["perform data cleansing"]


def test_a_nested_label_is_not_counted_as_invented():
    """The real false positive from the qwen3.5:9b run."""
    assert longest_matches({"manage data", "manage data collection systems"}) == \
        {"manage data collection systems"}
    agent, _ = agent_with(tool("skill_gap", target_job="data scientist"),
                          say("Il manque : manage data collection systems."))
    assert agent.run("cv", "q").invented == []


def test_the_step_cap_holds_when_the_model_never_stops_calling_tools():
    agent, _ = agent_with(*[tool("read_cv") for _ in range(MAX_STEPS)])
    run = agent.run("cv", "question")
    assert run.steps == MAX_STEPS
    assert run.answer == ""


def test_an_unknown_tool_returns_an_error_instead_of_raising():
    agent, _ = agent_with(tool("search_offers", city="Dijon"), say("Désolé."))
    run = agent.run("cv", "question")
    assert run.calls[0]["tool"] == "search_offers"
    assert run.answer == "Désolé."


def test_skill_gap_with_no_job_does_not_call_the_graph():
    agent, extractor = agent_with(tool("skill_gap", target_job="  "), say("ok"))
    agent.run("cv", "q")
    assert extractor.gap_calls == []


def test_deduction_runs_inside_skill_gap_only_when_a_reasoner_exists():
    agent, extractor = agent_with(tool("skill_gap", target_job="ds"), say("ok"))
    agent.run("cv", "q")
    assert extractor.gap_calls == [False]

    reasoner = SimpleNamespace(num_ctx=4096)
    agent, extractor = agent_with(tool("skill_gap", target_job="ds"), say("ok"),
                                  reasoner=reasoner)
    agent.run("cv", "q")
    assert extractor.gap_calls == [True]


def test_deduction_shares_the_agents_context_size():
    """Ollama reloads the model when num_ctx changes; both must ask for the same."""
    reasoner = SimpleNamespace(num_ctx=4096)
    agent, _ = agent_with(reasoner=reasoner)
    assert reasoner.num_ctx == agent.num_ctx


def test_string_arguments_from_the_model_are_parsed():
    reply = {"role": "assistant", "content": "",
             "tool_calls": [{"function": {"name": "skill_gap",
                                          "arguments": '{"target_job": "ds"}'}}]}
    agent, extractor = agent_with(reply, say("ok"))
    run = agent.run("cv", "q")
    assert run.calls[0]["args"] == {"target_job": "ds"}
    assert extractor.gap_calls == [False]


# ------------------------------------------------------------ find_companies
class FakeRecommender:
    def occupations(self, skill_uris, target=None):
        return [{"uri": target["uri"], "title": target["title"], "weight": 1.0,
                 "shared_skills": ["data science"], "chosen": True}]


class CompanyGraph:
    def __init__(self, rows):
        self.rows = rows
        self.asked = []

    def recommend_companies(self, query, limit=10, departement=None, exclude=()):
        self.asked.append(departement)
        return self.rows


ROW = {"company": {"name": "ACME", "city": "DIJON", "website": "https://acme.fr",
                   "email": "recrutement@acme.fr"},
       "path": {"occupation": "data scientist", "sector": "K62.1",
                "sector_label": "programmation", "naf": "62.01Z"}}


def company_agent(*replies, rows=(ROW,)):
    graph = CompanyGraph(list(rows))
    agent = CareerAgent(FakeExtractor(), graph=graph, matcher=FakeMatcher(),
                        chat=scripted(*replies), recommender=FakeRecommender())
    return agent, graph


def test_find_companies_reads_the_graph_and_grounds_the_contacts():
    agent, graph = company_agent(
        tool("find_companies", target_job="data scientist", departement="21"),
        say("Écris à ACME : recrutement@acme.fr (https://acme.fr)."))
    run = agent.run("cv", "Quelles entreprises à Dijon ?")
    assert graph.asked == ["21"]
    assert [c["name"] for c in run.companies] == ["ACME"]
    assert run.invented_contacts == []


def test_an_address_no_tool_returned_is_flagged():
    """A made-up recruitment address is worse than a made-up skill: a student
    would send a real application to it."""
    agent, _ = company_agent(
        tool("find_companies", target_job="data scientist"),
        say("Écris à jobs@acme.fr ou à rh@inconnue.fr."))
    run = agent.run("cv", "q")
    assert run.invented_contacts == ["jobs@acme.fr", "rh@inconnue.fr"]


def test_find_companies_without_a_recommender_says_so():
    agent, _ = agent_with(tool("find_companies", target_job="ds"), say("ok"))
    run = agent.run("cv", "q")
    assert run.companies == []


class FrenchExtractor(FakeExtractor):
    """ESCO gives every skill a French name: the model must get it, not the English one."""
    def __init__(self):
        super().__init__()
        self.info = {"s1": {"label": "perform data cleansing", "label_fr": "procéder au nettoyage de données",
                            "type": "skill/competence"},
                     "s2": {"label": "manage data collection systems", "label_fr": "gérer des systèmes de collecte de données",
                            "type": "skill/competence"},
                     "k1": {"label": "databases", "label_fr": "base de données", "type": "knowledge"}}

    def extract(self, text):
        return SimpleNamespace(
            skills=[SimpleNamespace(label="perform data cleansing", label_fr="procéder au nettoyage de données")],
            technologies=[SimpleNamespace(name="pandas")], uris=["s1"])

    def gap_against(self, graph, uri, found, reason=False):
        return {"covered": [{"label": "perform data cleansing", "label_fr": "procéder au nettoyage de données"}],
                "plausible": [], "deduced": [],
                "missing": [{"label": "manage data collection systems",
                             "label_fr": "gérer des systèmes de collecte de données"}]}


def test_the_model_gets_french_skill_names_and_citing_them_is_grounded():
    seen = []
    replies = [tool("read_cv"), tool("skill_gap", target_job="Data Scientist"),
               say("Acquis : procéder au nettoyage de données. Manque : gérer des systèmes de collecte de données.")]

    def chat(messages):
        seen.append(messages)
        return replies.pop(0)
    agent = CareerAgent(FrenchExtractor(), graph=None, matcher=FakeMatcher(), chat=chat)
    run = agent.run("cv", "question")
    told = " ".join(str(m.get("content")) for m in seen[-1] if m.get("role") == "tool")
    assert "procéder au nettoyage de données" in told and "perform data cleansing" not in told
    assert "gérer des systèmes de collecte de données" in told
    assert run.invented == []
    assert set(run.grounded) == {"procéder au nettoyage de données", "gérer des systèmes de collecte de données"}


def test_a_french_skill_no_tool_returned_is_still_caught():
    agent = CareerAgent(FrenchExtractor(), graph=None, matcher=FakeMatcher(),
                        chat=scripted(tool("read_cv"), say("Tu sais gérer des systèmes de collecte de données.")))
    run = agent.run("cv", "question")
    assert run.invented == ["gérer des systèmes de collecte de données"]


def test_a_subject_mentioned_in_advice_is_not_called_invented():
    agent = CareerAgent(FrenchExtractor(), graph=None, matcher=FakeMatcher(),
                        chat=scripted(say("Ajoute un projet : API, base de données PostgreSQL et tests.")))
    assert agent.run("cv", "question").invented == []


# ------------------------------------------------------------ current address
def test_a_company_that_moved_gets_its_current_address(monkeypatch):
    from src.cv_pipeline import company_base

    class Base:
        def by_siren(self, siren):
            return {"matching_etablissements": [
                {"adresse": "1 RUE NEUVE 75001 PARIS", "code_postal": "75001", "libelle_commune": "PARIS"},
                {"adresse": "20 RUE NEUVE 21000 DIJON", "code_postal": "21000", "libelle_commune": "DIJON"}]}

    monkeypatch.setattr(company_base, "default_base", lambda: Base())
    company = {"siren": "123456789", "departement": "21", "city": "DIJON", "address": "33 RUE ANCIENNE 21000 DIJON"}
    assert CareerAgent._office_now(company) == ("20 RUE NEUVE 21000 DIJON", "DIJON")
    elsewhere = {**company, "departement": "69", "city": "LYON", "address": "5 QUAI 69001 LYON"}
    assert CareerAgent._office_now(elsewhere) == ("5 QUAI 69001 LYON", "LYON")
