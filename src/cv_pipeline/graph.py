"""Access to the ESCO knowledge graph.

The graph lives in Neo4j, built by `scripts/import_esco*.py`:

    (o:ESCO:Occupation {uri, preferredLabel_en, preferredLabel_fr})
        -[:REQUIRES_SKILL {importance: "essential" | "optional"}]->
    (s:ESCO:Skill {uri, preferredLabel_en, preferredLabel_fr})

    (:ESCO)-[:HAS_BROADER]->(:ESCO)          ISCO / concept hierarchy
    (:ESCO:Skill)-[:RELATED_SKILL]->(:ESCO:Skill)

Neo4j is used whenever it answers. When it does not -- database stopped, no
credentials, driver missing -- the same questions are answered from the CSV
export of the very same graph, so the interface and the tests never depend on a
database being up. `backend` says which one is live, and the interface shows it.

Queries that need traversal (neighbouring occupations through shared skills) are
real Cypher on Neo4j and a Jaccard computation over the edge list on CSV, so both
backends return the same thing.
"""
from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS_CSV = ROOT / "data" / "processed" / "skills.csv"
RELATIONS_CSV = ROOT / "data" / "processed" / "occupation_skill_relations.csv"
ENV_FILE = ROOT / ".env"

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


def _load_env() -> None:
    """Read .env without requiring python-dotenv; never overwrite a real env var."""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class EscoGraph:
    """ESCO occupations, skills and their relations, from Neo4j or the CSV export."""

    def __init__(self, prefer_neo4j: bool = True, uri=None, user=None,
                 password=None, database=None, timeout: float = 5.0):
        self._driver = None
        self._demand: dict = {}
        self._database = None
        self._skills_by_occupation = None
        self._skill_labels = None
        self._occupation_titles = None
        self.neo4j_error = None

        if prefer_neo4j:
            self._connect(uri, user, password, database, timeout)

    # -------------------------------------------------------------- lifecycle
    def _connect(self, uri, user, password, database, timeout) -> None:
        _load_env()
        uri = uri or os.getenv("NEO4J_URI")
        user = user or os.getenv("NEO4J_USERNAME")
        password = password or os.getenv("NEO4J_PASSWORD")
        self._database = database or os.getenv("NEO4J_DATABASE", "neo4j")
        if not (uri and user and password):
            self.neo4j_error = "no NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD"
            return
        try:
            from neo4j import GraphDatabase
            driver = GraphDatabase.driver(
                uri, auth=(user, password), connection_timeout=timeout)
            driver.verify_connectivity()
            self._driver = driver
        except Exception as error:                       # database down, bad auth, no driver
            self.neo4j_error = f"{type(error).__name__}: {str(error).splitlines()[0][:120]}"
            self._driver = None

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @property
    def backend(self) -> str:
        return "neo4j" if self._driver is not None else "csv"

    def _run(self, query: str, **params):
        with self._driver.session(database=self._database) as session:
            return session.run(query, **params).data()

    # ------------------------------------------------------------- csv backing
    def _load_csv(self) -> None:
        if self._skills_by_occupation is not None:
            return
        self._skills_by_occupation, self._skill_labels = {}, {}
        if SKILLS_CSV.exists():
            with SKILLS_CSV.open(encoding="utf-8", newline="") as stream:
                for row in csv.DictReader(stream):
                    uri = (row.get("conceptUri") or "").strip()
                    if uri:
                        self._skill_labels[uri] = {
                            "label": (row.get("preferredLabel_en") or "").strip(),
                            "label_fr": (row.get("preferredLabel_fr") or "").strip(),
                            "type": (row.get("skillType_en") or "").strip(),
                        }
        if RELATIONS_CSV.exists():
            with RELATIONS_CSV.open(encoding="utf-8", newline="") as stream:
                for row in csv.DictReader(stream):
                    occupation = (row.get("occupationUri") or "").strip()
                    self._skills_by_occupation.setdefault(occupation, []).append(
                        ((row.get("skillUri") or "").strip(),
                         (row.get("relationType") or "").strip()))

    def _occupation_title(self, uri: str) -> str:
        """Occupation label for the CSV backend, so both backends return titles."""
        if self._occupation_titles is None:
            from src.cv_pipeline.match import (DEFAULT_OCCUPATIONS,
                                               FALLBACK_OCCUPATIONS, load_occupations)
            path = (DEFAULT_OCCUPATIONS if DEFAULT_OCCUPATIONS.exists()
                    else FALLBACK_OCCUPATIONS)
            self._occupation_titles = (
                {u: info["title"] for u, info in load_occupations(path).items()}
                if path.exists() else {})
        return self._occupation_titles.get(uri, "")

    # ----------------------------------------------------------------- queries
    def skills(self, occupation_uri: str, relation: str = "essential", limit=None):
        """Skills attached to an occupation, as {uri, relation, label, label_fr}."""
        if self._driver is not None:
            where = "" if relation in ("", "all") else "WHERE r.importance = $relation"
            rows = self._run(
                f"""
                MATCH (o:ESCO:Occupation {{uri: $uri}})-[r:REQUIRES_SKILL]->(s:ESCO:Skill)
                {where}
                RETURN s.uri AS uri, r.importance AS relation,
                       s.preferredLabel_en AS label, s.preferredLabel_fr AS label_fr
                ORDER BY label
                """,
                uri=occupation_uri, relation=relation)
            out = [{**row, "type": ""} for row in rows if row.get("label")]
        else:
            self._load_csv()
            out = []
            for skill_uri, importance in self._skills_by_occupation.get(occupation_uri, []):
                if relation not in ("", "all") and importance != relation:
                    continue
                info = self._skill_labels.get(skill_uri)
                if info and info["label"]:
                    out.append({"uri": skill_uri, "relation": importance, **info})
            out.sort(key=lambda skill: skill["label"])
        return out[:limit] if limit else out

    def skill_demand(self, relation: str = "essential") -> dict:
        """How many occupations require each skill. Computed once, then cached.

        This is the inverse-document-frequency of the occupation/skill bipartite
        graph, and it separates what defines a job from what the labour market
        asks of everyone. Measured over the 11,378 skills some occupation
        requires: median 2, p75 5, p90 11, p95 22, max 261.

        The long tail is ESCO's transversal boilerplate, and it is attached
        liberally -- `perform scientific research` (153 occupations) and
        `technical drawings` (106) are both essential requirements of
        `software developer`. Counting those against a student's CV inflates the
        denominator with skills that do not distinguish the job and that no CV
        matcher will ever find.
        """
        if self._demand.get(relation) is None:
            if self._driver is not None:
                where = ("" if relation in ("", "all")
                         else "{importance: $relation}")
                rows = self._run(
                    f"""
                    MATCH (s:ESCO:Skill)
                    OPTIONAL MATCH (s)<-[:REQUIRES_SKILL {where}]-(o:ESCO:Occupation)
                    RETURN s.uri AS uri, count(DISTINCT o) AS demand
                    """,
                    relation=relation)
                self._demand[relation] = {row["uri"]: row["demand"] for row in rows}
            else:
                self._load_csv()
                counts: dict[str, int] = {}
                for occupation, pairs in self._skills_by_occupation.items():
                    for skill_uri, importance in pairs:
                        if relation in ("", "all") or importance == relation:
                            counts[skill_uri] = counts.get(skill_uri, 0) + 1
                self._demand[relation] = counts
        return self._demand[relation]

    def skill_gap(self, occupation_uri: str, candidate_skills, relation="essential"):
        """Which skills the occupation requires that the candidate does not have."""
        have = {s.strip().lower() for s in candidate_skills if s and s.strip()}
        required = self.skills(occupation_uri, relation=relation)
        covered = [s for s in required if s["label"].lower() in have]
        missing = [s for s in required if s["label"].lower() not in have]
        return {
            "required": len(required),
            "covered": covered,
            "missing": missing,
            "coverage": round(len(covered) / len(required), 3) if required else 0.0,
        }

    def related_occupations(self, occupation_uri: str, limit: int = 10,
                            relation: str = "essential"):
        """Occupations closest to this one by shared skills (Jaccard overlap).

        This is the two-hop question a graph is for: occupation -> skill ->
        occupation. It is what makes "you already have most of what this other
        job needs" answerable.
        """
        if self._driver is not None:
            # the importance filter has to apply to every leg, otherwise the two
            # occupation sizes count optional skills and the Jaccard is wrong
            keep = "($relation IN ['', 'all'] OR {rel}.importance = $relation)"
            rows = self._run(
                f"""
                MATCH (o:ESCO:Occupation {{uri: $uri}})-[r1:REQUIRES_SKILL]->(s:ESCO:Skill)
                WHERE {keep.format(rel='r1')}
                WITH collect(DISTINCT s) AS my_skills
                WITH my_skills, size(my_skills) AS mine
                UNWIND my_skills AS s
                MATCH (s)<-[r2:REQUIRES_SKILL]-(other:ESCO:Occupation)
                WHERE other.uri <> $uri AND {keep.format(rel='r2')}
                WITH other, mine, count(DISTINCT s) AS shared
                MATCH (other)-[r3:REQUIRES_SKILL]->(their_skill:ESCO:Skill)
                WHERE {keep.format(rel='r3')}
                WITH other, mine, shared, count(DISTINCT their_skill) AS theirs
                RETURN other.uri AS uri, other.preferredLabel_en AS title, shared,
                       mine + theirs - shared AS union_size
                ORDER BY toFloat(shared) / (mine + theirs - shared) DESC, shared DESC
                LIMIT $limit
                """,
                uri=occupation_uri, relation=relation, limit=limit)
            return [{"uri": r["uri"], "title": r["title"], "shared": r["shared"],
                     "jaccard": round(r["shared"] / max(1, r["union_size"]), 3)}
                    for r in rows]

        self._load_csv()
        mine = {u for u, imp in self._skills_by_occupation.get(occupation_uri, [])
                if relation in ("", "all") or imp == relation}
        if not mine:
            return []
        scored = []
        for other, pairs in self._skills_by_occupation.items():
            if other == occupation_uri:
                continue
            theirs = {u for u, imp in pairs
                      if relation in ("", "all") or imp == relation}
            shared = len(mine & theirs)
            if not shared:
                continue
            union = len(mine | theirs)
            scored.append({"uri": other, "title": self._occupation_title(other),
                           "shared": shared,
                           "jaccard": round(shared / max(1, union), 3)})
        scored.sort(key=lambda row: (-row["jaccard"], -row["shared"]))
        return scored[:limit]

    def expand_skills(self, skill_uris, hops: int = 1):
        """Walk HAS_BROADER up from each skill: {broader_uri: [source_uri, ...]}.

        A CV says "Java", "Python", "MySQL"; an occupation requires "computer
        programming" and "database management systems". They are different ESCO
        nodes, so comparing them directly returns nothing. The hierarchy is what
        bridges them, and it keeps the provenance so a recommendation can say
        *why* a requirement counts as met.

        Neo4j only: the 24,467 HAS_BROADER edges are not in the CSV export, so
        the CSV backend returns {} and the caller falls back to direct matching.
        """
        wanted = [u for u in skill_uris if u]
        if not wanted or self._driver is None:
            return {}
        depth = max(1, min(int(hops), 4))
        rows = self._run(
            f"""
            UNWIND $skills AS source
            MATCH (a:ESCO:Skill {{uri: source}})-[:HAS_BROADER*1..{depth}]->(b:ESCO:Skill)
            RETURN source, b.uri AS uri
            """,
            skills=wanted)
        out: dict[str, list] = {}
        for row in rows:
            out.setdefault(row["uri"], []).append(row["source"])
        return out

    def occupations_for_skills(self, skill_uris, limit: int = 10,
                               relation: str = "essential"):
        """Occupations that require the most of these skills."""
        wanted = [u for u in skill_uris if u]
        if not wanted:
            return []
        if self._driver is not None:
            where = "" if relation in ("", "all") else "WHERE r.importance = $relation"
            rows = self._run(
                f"""
                MATCH (o:ESCO:Occupation)-[r:REQUIRES_SKILL]->(s:ESCO:Skill)
                {where}
                WITH o, s WHERE s.uri IN $skills
                RETURN o.uri AS uri, o.preferredLabel_en AS title,
                       count(DISTINCT s) AS matched
                ORDER BY matched DESC LIMIT $limit
                """,
                skills=wanted, relation=relation, limit=limit)
            return [dict(row) for row in rows]

        self._load_csv()
        wanted_set = set(wanted)
        scored = []
        for occupation, pairs in self._skills_by_occupation.items():
            theirs = {u for u, imp in pairs
                      if relation in ("", "all") or imp == relation}
            matched = len(wanted_set & theirs)
            if matched:
                scored.append({"uri": occupation,
                               "title": self._occupation_title(occupation),
                               "matched": matched})
        scored.sort(key=lambda row: -row["matched"])
        return scored[:limit]

    def stats(self) -> dict:
        """Size of the graph, for the interface to show which backend answered."""
        if self._driver is not None:
            row = self._run(
                """
                MATCH (o:ESCO:Occupation) WITH count(o) AS occupations
                MATCH (s:ESCO:Skill) WITH occupations, count(s) AS skills
                MATCH ()-[r:REQUIRES_SKILL]->()
                RETURN occupations, skills, count(r) AS relations
                """)
            return {"backend": "neo4j", **(row[0] if row else {})}
        self._load_csv()
        return {
            "backend": "csv",
            "occupations": len(self._skills_by_occupation),
            "skills": len(self._skill_labels),
            "relations": sum(len(v) for v in self._skills_by_occupation.values()),
            "reason": self.neo4j_error or "Neo4j not tried",
        }


if __name__ == "__main__":
    with EscoGraph() as graph:
        print(graph.stats())
