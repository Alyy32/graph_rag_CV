"""Neo4j started after the server: the graph leaves its CSV fallback on its own (src/cv_pipeline/graph.py)."""
from src.cv_pipeline import graph as graph_module
from src.cv_pipeline.graph import EscoGraph


def test_reconnects_once_neo4j_is_up(monkeypatch):
    calls = []
    up = {"now": False}

    def connect(self, *args):
        calls.append(args)
        self._driver = object() if up["now"] else None
    monkeypatch.setattr(EscoGraph, "_connect", connect)
    clock = {"t": 1000.0}
    monkeypatch.setattr(graph_module.time, "monotonic", lambda: clock["t"])

    g = EscoGraph()                       # Neo4j still starting: CSV
    assert g.backend == "csv" and len(calls) == 1

    clock["t"] += 10                      # too soon: no new attempt
    assert g.backend == "csv" and len(calls) == 1

    up["now"] = True
    clock["t"] += EscoGraph.RETRY         # Neo4j is up now: the next look connects
    assert g.backend == "neo4j" and len(calls) == 2

    clock["t"] += 1000                    # connected: no more attempts
    assert g.backend == "neo4j" and len(calls) == 2


def test_csv_only_graph_never_tries(monkeypatch):
    calls = []
    monkeypatch.setattr(EscoGraph, "_connect", lambda self, *a: calls.append(a))
    g = EscoGraph(prefer_neo4j=False)
    monkeypatch.setattr(graph_module.time, "monotonic", lambda: 10 ** 9)
    assert g.backend == "csv" and calls == []
