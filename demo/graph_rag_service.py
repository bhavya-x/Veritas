"""Offline hybrid retrieval + answer generation for the Veritas demo.

Mirrors :class:`veritas.retrieval.HybridRetriever` over the exported graph
(``graph_export.json``) so the demo needs no Neo4j server:

1. find the entities the question is about (entry points),
2. expand their neighbourhood through the typed relationships,
3. rank the connected facts and the supporting text chunks,
4. hand the resulting subgraph to :class:`veritas.generation.AnswerGenerator`.

The subgraph has exactly the shape of ``RetrievedSubgraph.to_dict()``.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))                     # make `veritas` importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_graph_export import ENTITY_SPECS, EXPORT_PATH  # noqa: E402
from veritas.generation import AnswerGenerator, GeneratedAnswer  # noqa: E402

STOPWORDS = set(
    "a an the is are was were of to in on for and or with what who whom which how does do did "
    "use uses using about tell me show list all any their there this that it its by as at be "
    "from has have had can could should would expert experts".split()
)

# Question wording -> relationship types it is most likely asking about.
RELATION_HINTS = {
    "block": {"BLOCKS"}, "blocks": {"BLOCKS"}, "blocker": {"BLOCKS"}, "blocking": {"BLOCKS"},
    "affect": {"AFFECTS"}, "affects": {"AFFECTS"}, "decision": {"AFFECTS"}, "decisions": {"AFFECTS"},
    "expert": {"HAS_SKILL"}, "skill": {"HAS_SKILL"}, "skilled": {"HAS_SKILL"},
    "work": {"WORKS_ON"}, "works": {"WORKS_ON"}, "contribute": {"WORKS_ON"},
    "use": {"USES"}, "uses": {"USES"}, "technology": {"USES", "HAS_SKILL"}, "technologies": {"USES"},
    "own": {"OWNS"}, "owns": {"OWNS"}, "team": {"OWNS", "MEMBER_OF"}, "member": {"MEMBER_OF"},
}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 2 and t not in STOPWORDS]


def _mentions(text: str, aliases: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(a)}(?!\w)", text, re.IGNORECASE) for a in aliases)


class DemoGraphRAG:
    """Loads the exported graph and answers questions over it."""

    def __init__(self, export_path: Path = EXPORT_PATH, generator: AnswerGenerator | None = None) -> None:
        self.data = json.loads(Path(export_path).read_text(encoding="utf-8"))
        self.nodes = {n["id"]: n for n in self.data["nodes"]}
        self.typed_edges = [e for e in self.data["edges"] if e["relationship"] != "MENTIONS"]
        self.generator = generator or AnswerGenerator()
        self._alias_by_id = {
            f"{s.label.lower()}::{re.sub(r'[^a-z0-9]+', '-', s.name.lower()).strip('-')}": s.aliases
            for s in ENTITY_SPECS
        }

    # ------------------------------------------------------------------ #
    def retrieve(self, query: str, top_k: int = 3) -> dict:
        """Return a ``RetrievedSubgraph.to_dict()``-shaped payload."""
        seeds = self._seed_entities(query)
        chunks = self._rank_chunks(query, seeds, top_k)
        if not seeds:                                   # fall back to entities in the best chunks
            seeds = [nid for nid, al in self._alias_by_id.items()
                     if any(_mentions(c["text"], al) for c in chunks[:1])]
        triples = self._expand(query, seeds)
        return {
            "query": query,
            "entry_chunks": chunks,
            "seed_entities": [{"id": i, "name": self.nodes[i]["name"], "label": self.nodes[i]["label"]}
                              for i in seeds if i in self.nodes],
            "triples": triples,
            "stats": {"entry_chunks": len(chunks), "seed_entities": len(seeds), "triples": len(triples)},
        }

    def ask(self, query: str) -> tuple[dict, GeneratedAnswer]:
        """Retrieve then generate. Returns ``(subgraph, answer)``."""
        subgraph = self.retrieve(query)
        return subgraph, self.generator.generate(subgraph)

    # ------------------------------------------------------------------ #
    def _seed_entities(self, query: str) -> list[str]:
        return [nid for nid, aliases in self._alias_by_id.items()
                if nid in self.nodes and _mentions(query, aliases)]

    def _rank_chunks(self, query: str, seeds: list[str], top_k: int) -> list[dict]:
        q = set(_tokens(query))
        ranked = []
        for c in self.data["chunks"]:
            toks = _tokens(c["text"])
            overlap = sum(1 for t in toks if t in q) / math.sqrt(len(toks)) if toks else 0.0
            bonus = sum(1.0 for s in seeds if _mentions(c["text"], self._alias_by_id.get(s, ())))
            score = overlap + bonus
            if score > 0:
                ranked.append({"id": c["id"], "text": c["text"], "score": round(score, 4),
                               "source_doc": c["document_id"]})
        return sorted(ranked, key=lambda c: c["score"], reverse=True)[:top_k]

    def _expand(self, query: str, seeds: list[str]) -> list[dict]:
        """One-hop expansion from the seeds, plus edges among the discovered nodes."""
        if not seeds:
            return []
        wanted = set()
        for tok in re.findall(r"[a-z]+", query.lower()):
            wanted |= RELATION_HINTS.get(tok, set())

        included = set(seeds)
        for e in self.typed_edges:
            if e["source"] in seeds or e["target"] in seeds:
                included |= {e["source"], e["target"]}
        edges = [e for e in self.typed_edges if e["source"] in included and e["target"] in included]

        def rank(e: dict) -> tuple:
            touches = e["source"] in seeds or e["target"] in seeds
            return (0 if e["relationship"] in wanted else 1, 0 if touches else 1)

        out, seen = [], set()
        for e in sorted(edges, key=rank):
            key = (e["source"], e["relationship"], e["target"])
            if key in seen:
                continue
            seen.add(key)
            h, t = self.nodes[e["source"]], self.nodes[e["target"]]
            out.append({"head": h["name"], "head_label": h["label"], "relationship": e["relationship"],
                        "tail": t["name"], "tail_label": t["label"], "source_doc": e["source_doc"]})
        return out
