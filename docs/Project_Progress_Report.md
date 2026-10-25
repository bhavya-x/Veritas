<!--
  SPPU / PICT — B.E. Project Progress Report
  Convert to PDF/DOCX with any Markdown exporter (e.g. VS Code "Markdown PDF",
  Typora, or `pandoc Project_Progress_Report.md -o report.pdf`).
-->

<div align="center">

# SAVITRIBAI PHULE PUNE UNIVERSITY

### PUNE INSTITUTE OF COMPUTER TECHNOLOGY (PICT)

### DEPARTMENT OF ELECTRONICS & COMMUNICATION ENGINEERING

<br/>

## A PROGRESS REPORT ON

# “Veritas: Enterprise Knowledge Graph & Graph RAG Platform”

<br/>

**SUBMITTED IN PARTIAL FULFILMENT OF THE REQUIREMENTS FOR THE DEGREE OF**

### BACHELOR OF ENGINEERING (ELECTRONICS & COMMUNICATION ENGINEERING)

<br/>

**SUBMITTED BY**

| Sr. No. | Name of Student | Roll No. / Exam Seat No. |
|:------:|:----------------|:------------------------:|
| 1 | Bhavya Jain | — |
| 2 | Vibha Shah | — |
| 3 | Rutuja Padar | — |

<br/>

**UNDER THE GUIDANCE OF**

**Prof. ____________________**

<br/>

### ACADEMIC YEAR 2025–2026

</div>

<div style="page-break-after: always;"></div>

---

## CERTIFICATE

This is to certify that the project progress report entitled **“Veritas: Enterprise Knowledge Graph & Graph RAG Platform”** submitted by **Bhavya Jain, Vibha Shah,** and **Rutuja Padar** is a record of bona fide work carried out by them under my supervision and guidance, in partial fulfilment of the requirements for the award of the degree of **Bachelor of Engineering (Electronics & Communication Engineering)** of **Savitribai Phule Pune University**, during the academic year **2025–2026**.

<br/><br/>

| | | |
|:--|:--:|--:|
| **Prof. ____________** | | **Prof. ____________** |
| Project Guide | | Head of Department |
| | | (E&TC/ECE) |

<br/><br/>

**Place:** Pune
**Date:** ____________

<div style="page-break-after: always;"></div>

---

## ACKNOWLEDGEMENT

We take this opportunity to express our sincere gratitude towards our project guide for the continuous guidance, encouragement, and valuable suggestions throughout the course of this project. We also thank the Head of the Department of Electronics & Communication Engineering and the entire faculty of PICT for providing the infrastructure and academic support that made this work possible. Finally, we thank our families and peers for their constant motivation.

<div align="right">

**— Bhavya Jain, Vibha Shah, Rutuja Padar**

</div>

<div style="page-break-after: always;"></div>

---

## TABLE OF CONTENTS

| Sr. No. | Title | Page |
|:------:|:------|:----:|
| 1 | Abstract | 4 |
| 2 | Introduction | 4 |
| 3 | Problem Statement & Objectives | 5 |
| 4 | Literature Survey | 5 |
| 5 | Proposed System Architecture | 6 |
| 6 | Methodology | 7 |
| 7 | Work Completed (Phase-wise) | 8 |
| 8 | Overall Progress Status (~50%) | 9 |
| 9 | Results & Visual Deliverables | 10 |
| 10 | Tools & Technologies Used | 11 |
| 11 | Challenges Faced | 11 |
| 12 | Future Work (Remaining 50%) | 12 |
| 13 | Timeline / Gantt | 12 |
| 14 | Conclusion | 13 |
| 15 | References | 13 |

<div style="page-break-after: always;"></div>

---

## 1. ABSTRACT

Modern enterprises generate large volumes of unstructured data in the form of emails, PDFs, design documents, issue trackers, and source code. Extracting meaningful, queryable knowledge from this scattered information is a persistent challenge. **Veritas** is an Enterprise Knowledge Graph and **Graph-based Retrieval-Augmented Generation (Graph RAG)** platform that automatically extracts entities and relationships from unstructured documents, stores them in a **Neo4j** graph database using a well-defined ontology, and enables explainable, natural-language question answering.

This progress report documents the work completed in the first half of the project. We have designed the system architecture and graph ontology, implemented an automated entity–relationship extraction and ingestion pipeline, built a vector-plus-graph hybrid retrieval layer, created a synthetic enterprise dataset with an end-to-end execution runner, and developed an interactive visual dashboard that demonstrates the pipeline output. As of this report, approximately **50% of the planned project work is complete**.

---

## 2. INTRODUCTION

Traditional keyword search and even standard vector-based RAG systems treat documents as isolated fragments of text. They can retrieve a passage that *mentions* an answer, but they cannot reason over the **relationships** between people, projects, technologies, and decisions that span multiple documents. For example, the question *“Which engineer is an expert in the embedding technology that is currently blocking Project Atlas?”* cannot be answered by text similarity alone — it requires traversing a connected graph of facts.

**Veritas** addresses this by combining two paradigms:

1. **Knowledge Graph construction** — unstructured text is converted into a structured graph of typed nodes (Person, Project, Technology, Issue, Decision, Team, Document) and typed relationships (`WORKS_ON`, `BLOCKS`, `AFFECTS`, `USES`, etc.) stored in Neo4j.
2. **Graph RAG retrieval** — a user question is answered by first locating relevant text via semantic (vector) search, then expanding outward through the graph neighbourhood to gather connected, explainable facts, which are then passed to a Large Language Model (LLM) for natural-language generation.

The key differentiator is **explainability**: every extracted fact retains provenance back to the exact source document and text chunk, so every answer can be audited.

---

## 3. PROBLEM STATEMENT & OBJECTIVES

### 3.1 Problem Statement

> To design and implement an enterprise knowledge platform that automatically converts unstructured organisational documents into a structured, queryable knowledge graph, and supports explainable natural-language question answering using a Graph RAG pipeline.

### 3.2 Objectives

1. Design a formal graph ontology (node labels, relationship types, properties) for enterprise knowledge.
2. Build an automated ingestion pipeline to load, chunk, and extract entities and relationships from unstructured documents.
3. Persist the extracted knowledge into Neo4j without duplication, preserving document/chunk provenance.
4. Implement a hybrid retrieval layer combining vector similarity search with graph neighbourhood expansion.
5. Provide verification and explainability mechanisms (graph queries, provenance tracing).
6. Build a RAG generation layer and a user-facing query interface **(planned — second half)**.

---

## 4. LITERATURE SURVEY

| Ref. | Area | Key Takeaway |
|:----:|:-----|:-------------|
| [1] | Retrieval-Augmented Generation (Lewis et al.) | Augmenting LLMs with retrieved context reduces hallucination and improves factual grounding. |
| [2] | Knowledge Graphs (Hogan et al.) | Graphs capture multi-hop relationships that flat text indexes cannot, enabling reasoning. |
| [3] | Graph RAG (Microsoft Research / Neo4j) | Combining graph traversal with retrieval yields more complete and explainable answers than vector-only RAG. |
| [4] | Neo4j Vector Indexes | Native vector indexing allows embeddings and graph structure to coexist in a single store, simplifying hybrid search. |
| [5] | LLM-based Information Extraction (LangChain `LLMGraphTransformer`) | LLMs can reliably extract typed nodes and relationships from free text when constrained by an ontology. |

**Observation:** Most existing solutions implement *either* a knowledge graph *or* vector RAG. Veritas unifies both and adds strict provenance tracking, which is under-addressed in current open tooling.

---

## 5. PROPOSED SYSTEM ARCHITECTURE

```
   Unstructured sources           INGESTION PIPELINE
  (txt / pdf / md, emails,   ┌────────────────────────────────────┐
   tickets)             ───▶ │ Loader ─▶ Chunker ─▶ LLM/NLP        │ ──┐
                             │ Extraction (Nodes + Triples)        │   │
                             └────────────────────────────────────┘   ▼
                                                        ┌────────────────────────┐
                                                        │        Neo4j            │
                                                        │  Knowledge Graph +      │
                                                        │  Vector + Full-text     │
                                                        │  indexes                │
                                                        └────────────────────────┘
                                                                     ▲
   User question ───────────────────────────────────────────────────┘
                       RETRIEVAL LAYER                               │
                 ┌─────────────────────────────────────────┐        │
                 │ Vector search (entry points)             │        │
                 │ + Cypher 1–2 hop neighbourhood expansion │ ───────┘
                 │ ─▶ connected subgraph (triples + chunks) │
                 └─────────────────────────────────────────┘
                                   │
                                   ▼
                    (Phase 2) RAG LLM Generator ─▶ Natural-language Answer
```

### 5.1 Graph Ontology

**Node Labels:** `Person`, `Project`, `Technology`, `Team`, `Decision`, `Issue`, `Document`, `Chunk` (plus a generic `Entity` label on every domain node).

**Relationship Types:**

| Pattern | Meaning |
|:--------|:--------|
| `(:Person)-[:WORKS_ON]->(:Project)` | Person contributes to a project |
| `(:Person)-[:HAS_SKILL]->(:Technology)` | Person is skilled in a technology |
| `(:Person)-[:MEMBER_OF]->(:Team)` | Person belongs to a team |
| `(:Team)-[:OWNS]->(:Project)` | Team owns a project |
| `(:Project)-[:USES]->(:Technology)` | Project uses a technology |
| `(:Issue)-[:BLOCKS]->(:Project)` | Issue blocks a project |
| `(:Decision)-[:AFFECTS]->(:Project)` | Decision affects a project |
| `(:Document)-[:MENTIONS]->(:Entity)` | Document references an entity |
| `(:Chunk)-[:EXTRACTED_FROM]->(:Document)` | Chunk originates from a document |

---

## 6. METHODOLOGY

The project follows an **incremental, modular development methodology** with version control (Git) and milestone-based delivery:

1. **Schema-first design** — the ontology is defined before any code so extraction can be validated against an allow-list, keeping the graph clean.
2. **Modular pipeline stages** — loading, chunking, extraction, and graph-building are independent, swappable components.
3. **Backend-agnostic configuration** — extraction (OpenAI / spaCy) and embeddings (OpenAI / SentenceTransformers) are selectable via environment configuration.
4. **Idempotent persistence** — all graph writes use Neo4j `MERGE` on deterministic IDs, preventing duplicate nodes on re-ingestion.
5. **Explainability by design** — every entity and relationship stores the source document ID; every chunk links back to its document.
6. **Continuous verification** — Python syntax, JSON validity, and data-contract shapes are validated at each milestone, with code committed and pushed incrementally.

---

## 7. WORK COMPLETED (PHASE-WISE)

The first half of the project — **Phase 1: Core Foundation, Schema Design, Data Ingestion Pipeline, and Basic Query Layer** — has been fully implemented, along with a visual demonstration layer.

### Module 1 — System Architecture & Ontology Schema ✅
- Defined the complete graph ontology in both documentation and typed Python (`veritas/schema.py`).
- Authored idempotent Cypher setup scripts (`cypher/schema_setup.cypher`) for:
  - **Uniqueness constraints** on every node ID,
  - **Vector indexes** (cosine) on chunk and document embeddings,
  - **Full-text indexes** on entity names and chunk text,
  - supporting range indexes.

### Module 2 — Automated Entity & Relationship Extraction Pipeline ✅
- `DocumentLoader` for `.txt`, `.pdf`, `.md` and in-memory records.
- `SemanticChunker` with overlapping semantic chunks.
- `ExtractionEngine` with an LLM backend (LangChain `LLMGraphTransformer` / custom JSON prompt) and an offline spaCy fallback.
- `GraphBuilder` that MERGEs entities, relationships, chunks, and provenance links into Neo4j without duplication.

### Module 3 — Vector & Hybrid Retrieval Layer ✅
- Pluggable embedding providers (OpenAI / SentenceTransformers).
- `VectorIndexer` to generate and store chunk embeddings.
- `HybridRetriever` performing vector entry-point search followed by 1–2 hop graph expansion, returning a serialisable connected subgraph (triples + raw chunks).

### Module 4 — Dataset & Execution Runner ✅
- Synthetic enterprise dataset of three interconnected documents (architecture update, launch email, issue ticket).
- `run_phase1_ingestion.py` — end-to-end runner that bootstraps the schema, ingests data, generates embeddings, and prints a graph summary.

### Module 5 — Verification & Explainability ✅
- Three verification Cypher queries: expert discovery, impact/blast-radius analysis, and provenance tracing.
- Sample hybrid-retrieval subgraph output illustrating the payload passed to the RAG generator.

### Module 6 — Interactive Visual Dashboard ✅ (value-add)
- A self-contained web dashboard (no database/API required) rendering the physics-based knowledge graph, the source documents, and a live Graph RAG query panel.

---

## 8. OVERALL PROGRESS STATUS (~50%)

| # | Module / Milestone | Status | Weight | Completion |
|:-:|:-------------------|:------:|:------:|:----------:|
| 1 | Architecture & Ontology Schema | ✅ Done | 10% | 100% |
| 2 | Ingestion & Extraction Pipeline | ✅ Done | 12% | 100% |
| 3 | Vector & Hybrid Retrieval Layer | ✅ Done | 10% | 100% |
| 4 | Dataset & Execution Runner | ✅ Done | 6% | 100% |
| 5 | Verification & Explainability | ✅ Done | 6% | 100% |
| 6 | Visual Dashboard (demo) | ✅ Done | 6% | 100% |
| 7 | RAG Answer Generation (LLM) | ⏳ In progress | 15% | 20% |
| 8 | Web Application / Chat UI | ⏳ Planned | 12% | 0% |
| 9 | Large-scale Dataset & Evaluation | ⏳ Planned | 12% | 0% |
| 10 | Deployment, Testing & Final Report | ⏳ Planned | 11% | 0% |
| | **TOTAL** | | **100%** | **≈ 50%** |

> **Summary:** Modules 1–6 (the complete core foundation plus a visual demonstration layer) are implemented, tested, and committed to version control across structured milestones. The remaining work (Modules 7–10) concerns the generation layer, the end-user web interface, scaled evaluation, and deployment, and constitutes the second half of the project.

---

## 9. RESULTS & VISUAL DELIVERABLES

### 9.1 Extracted Graph Summary (from sample dataset)

Running the ingestion pipeline on the three synthetic enterprise documents produced the following structured graph:

| Metric | Value |
|:-------|:-----:|
| Source documents ingested | 3 |
| Text chunks created | 7 |
| Unique entities extracted | 13 |
| Typed relationships created | 17 |
| Document→Entity provenance links | 28 |
| **Total graph nodes** | **16** |
| **Total graph edges** | **45** |

### 9.2 Interactive Dashboard

An interactive dashboard was developed to visually validate the pipeline. It provides three views:

1. **Knowledge Graph** — a colour-coded, physics-based, draggable graph of all extracted entities and relationships; clicking a node reveals its properties and source documents.
2. **Graph RAG Query** — a live query panel where a natural-language question retrieves entry-point chunks, expands the graph neighbourhood, and displays the connected subgraph passed to the RAG generator.
3. **Source Documents** — the raw unstructured inputs, demonstrating the before/after transformation.

> *Figure placeholder:* Insert screenshots of the three dashboard tabs here (Knowledge Graph, Graph RAG Query, Source Documents).

### 9.3 Sample Explainability Query

The provenance query returns, for any extracted relationship, the exact source `Document` and supporting `Chunk` text — demonstrating full auditability of generated answers.

---

## 10. TOOLS & TECHNOLOGIES USED

| Category | Technology |
|:---------|:-----------|
| Programming Language | Python 3.10+ |
| Graph Database | Neo4j 5.x (native vector + full-text indexes) |
| LLM Orchestration | LangChain, `LLMGraphTransformer` |
| Entity Extraction | OpenAI API / spaCy (fallback) |
| Embeddings | OpenAI `text-embedding-3-small` / SentenceTransformers (`all-MiniLM-L6-v2`) |
| Document Parsing | pypdf, markdown-it-py, unstructured |
| Configuration | pydantic-settings, python-dotenv |
| Visualization | vis-network (JavaScript), HTML/CSS |
| Version Control | Git / GitHub |

---

## 11. CHALLENGES FACED

1. **Entity de-duplication** — the same entity appearing across documents had to map to one node; solved using deterministic slug-based IDs with `MERGE`.
2. **Ontology-constrained extraction** — unconstrained LLM extraction produced noisy node/relationship types; solved by validating all extracted triples against an allow-list.
3. **Hybrid retrieval design** — balancing vector entry points with graph expansion depth (1–2 hops) to avoid returning either too little or an exploding subgraph.
4. **Demonstration without infrastructure** — making the project presentable without requiring a running database; solved with a self-contained, zero-dependency visual dashboard.

---

## 12. FUTURE WORK (REMAINING ~50%)

1. **RAG Answer Generation** — pass the retrieved subgraph to an LLM to produce grounded, citation-backed natural-language answers.
2. **Web Application / Chat Interface** — a user-facing conversational UI for querying the knowledge base.
3. **Scaled Ingestion & Evaluation** — ingest a larger, real-world document corpus and evaluate retrieval precision/recall and answer quality.
4. **Role-based Access & Multi-tenancy** — enterprise-grade security around the knowledge graph.
5. **Deployment & Testing** — containerised deployment, automated test suite, and the final project report & demonstration.

---

## 13. TIMELINE / GANTT (INDICATIVE)

| Phase | Task | Jul | Aug | Sep | Oct | Nov | Dec | Jan | Feb | Mar | Apr |
|:-----:|:-----|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| I | Literature survey & design | ██ | ██ | | | | | | | | |
| I | Schema & ontology | | ██ | ██ | | | | | | | |
| I | Ingestion pipeline | | | ██ | ██ | | | | | | |
| I | Retrieval layer & demo | | | | ██ | ██ | | | | | |
| II | RAG generation | | | | | | ██ | ██ | | | |
| II | Web / chat interface | | | | | | | ██ | ██ | | |
| II | Evaluation & scaling | | | | | | | | ██ | ██ | |
| II | Deployment & final report | | | | | | | | | ██ | ██ |

*(Shaded = planned/active. Phase I complete through the current milestone.)*

---

## 14. CONCLUSION

The first half of the **Veritas** project is complete. We have successfully designed the knowledge-graph ontology, implemented a modular ingestion and extraction pipeline, built a vector-plus-graph hybrid retrieval layer, and demonstrated the full flow through a synthetic enterprise dataset, verification queries, and an interactive visual dashboard. The foundation is robust, modular, and well-documented, providing a strong platform for the second half of the project, which will focus on the RAG generation layer, the end-user interface, large-scale evaluation, and deployment. Overall, approximately **50% of the planned work has been completed**.

---

## 15. REFERENCES

[1] P. Lewis et al., “Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks,” *NeurIPS*, 2020.
[2] A. Hogan et al., “Knowledge Graphs,” *ACM Computing Surveys*, 2021.
[3] Neo4j, “GraphRAG: Combining Knowledge Graphs with Retrieval-Augmented Generation,” Neo4j Developer Documentation.
[4] Neo4j, “Vector Indexes and Vector Search,” Neo4j 5.x Official Documentation.
[5] LangChain, “LLMGraphTransformer — Building Knowledge Graphs from Text,” LangChain Documentation.
[6] Project source repository: *Veritas* (internal Git repository), 2025–2026.

---

<div align="center">

*End of Progress Report*

</div>
