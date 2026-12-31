# The passage behind yesterday’s answer

**Revision-pinned evidence in a local enterprise knowledge graph**

*Veritas project · Engineering research report · Artifact version 1 · Not peer-reviewed*

## Abstract

A handover answer can cite the right paragraph today and point to a different one after a document is edited. Veritas records answers with their source revisions, passage locations and claim review states. We investigated two questions: whether explicit graph paths recover evidence that passage search misses, and whether a filed answer remains auditable after the register changes. In a paired study of 32 questions on 12 fictional documents, graph retrieval returned complete evidence for 14 of 24 answerable questions at a three-passage cutoff. Full-text retrieval returned complete evidence for 15. The graph completed two cross-source questions for which full-text search returned only part of the chain. In a separate replay study, 12 of 12 pinned citations resolved to their original text after controlled changes, compared with 10 of 12 links to the same paragraph number in the latest revision. The results support keeping both retrieval modes and pinning evidence for handoffs. They do not establish better general question-answering accuracy.

## 1. Problem and design

Consider a dispatch planner that depends on an event service. One register names a permanent owner; a weekend memo names a different person. A useful answer must show the dependency and both ownership records. Even if a reviewer subsequently rejects the weekend claim, another reader should be able to reconstruct what the first reader saw. Retaining the words of the answer is insufficient if its links now open a different paragraph.

[Microsoft GraphRAG’s local search](https://microsoft.github.io/graphrag/query/local_search/) combines graph and passage information for entity-oriented questions. [DataHub’s lineage view](https://docs.datahub.com/docs/act-on-metadata/impact-analysis) illustrates the value of following a dependency in a defined direction. [Onyx](https://docs.onyx.app/overview/getting_started/quickstart) makes answer sources inspectable. The [W3C provenance ontology](https://www.w3.org/TR/prov-o/) provides vocabulary for describing derivation and revision. These references informed the design. Veritas does not implement PROV-O interchange, and none of these systems was evaluated as a competitor.

In Veritas, publishing a document commits its body, passages, search index and extracted claims in one SQLite transaction. A logical document has a mutable head pointer; an accepted revision has a stable body. A passage records its revision, one-based paragraph number and half-open character span `[start, end)`. The extraction grammar recognizes six affirmative relationships: ownership, dependency, blocking, use, effect and replacement. A reviewer may approve or reject a pending claim. Rejections affect live graph traversal, not the historical text. Unrecognized prose remains available to [SQLite FTS5](https://sqlite.org/fts5.html) search.

A **receipt** saves the result of a fresh server-side search: question, mode, answer, paths, review states and passages. Its locator is `(source ID, revision ID, passage ID, start, end)`. On inspection, the application reruns the question and compares source heads, cited passage IDs, directed paths, review states and competing-owner qualifications. The original is not rewritten. A drift warning means the basis for the answer changed; it is deliberately weaker than “the answer is now wrong.”

## 2. Study A: does the retrieved set contain the evidence?

**Corpus and labels.** The fictional railway register contains 38 nonblank paragraphs and 19 extracted claims. The 32 question texts and labels were fixed before running the paired comparison. Eight ask for a direct relationship, eight require evidence from two or more documents, eight ask about ordinary prose, and eight request information absent from the corpus. Gold labels are sets of `(source key, paragraph number)` pairs. All members of a sufficient set are required. One question permits two independently sufficient alternatives. For the contested-owner question the gold set requires the bridge passage *and* both owners; either name alone is insufficient. All claims were pending during this study.

**Conditions.** Both modes received the identical question and read the same temporary seeded database. The lexical condition ranks current passages with BM25 in FTS5. The graph condition parses a relationship intent, identifies a named endpoint, and ranks eligible one- or two-hop paths using review state and lexical rank. It returns complete paths within the citation budget. For unstructured questions it can return labelled passage excerpts. This comparison changes the entire retrieval mode, including intent parsing, not just the traversal step. The optional local model was off.

**Measures.** For answerable questions, *complete@3* is a count: at most three returned passages must contain one complete gold set. *Support recall* is the recovered fraction of a sufficient set (best matching alternative), averaged over questions. On absent-answer questions only explicit abstention counts as success. A false return can be an honestly labelled but insufficient excerpt; it is not necessarily a fabricated assertion. Independently of relevance, every returned citation was resolved and its text compared against the original fixture slice.

| Result | Full text | Graph |
|---|---:|---:|
| Complete direct evidence | 7 / 8 | 4 / 8 |
| Complete cross-source evidence | 0 / 8 | 2 / 8 |
| Complete prose evidence | 8 / 8 | 8 / 8 |
| **Complete across answerable questions** | **15 / 24** | **14 / 24** |
| Mean support recall | 76.4% | 64.6% |
| Abstentions on answerable questions | 0 / 24 | 7 / 24 |
| Correct abstentions on absent-answer questions | 1 / 8 | 2 / 8 |

Both modes succeeded on 12 answerable questions, full text alone on three, graph alone on two, and neither on seven. On **T01** (*Who owns the dependency of Kestrel?*), full text found the Kestrel handover, but not the two Relay owners. The graph returned all three paragraphs. On **H07**, a conversational request to put the conflicting names side by side, the graph failed to identify the entity and abstained; full text returned no required owner paragraph. On **N01**, both modes found mentions of receipts but the corpus supplied no retry interval. These misses illustrate why the interface distinguishes “matching text” from a supported graph assertion.

**Timing.** On macOS arm64, CPython 3.13.15 and SQLite 3.53.1, one warm-up pair per question preceded eight interleaved measurement rounds. Question order was shuffled with a fixed seed and first mode alternated. Median / nearest-rank p95 search time was **0.130 / 0.193 ms** for full text and **0.167 / 0.304 ms** for graph, over 256 measured calls per mode. All 728 returned lexical citation occurrences and all 496 graph occurrences matched their source slices. Occurrences include repeats. Timings exclude HTTP, rendering, indexing and inference; they are not service latency targets.

## 3. Study B: can a later reader recover the same passage?

Each trial began with a fresh seeded ledger, a real graph query and a filed receipt. Two locators were exact at filing. The pinned locator followed the stored IDs and bounds. The moving locator used the same source key and paragraph ordinal at the current head, with that paragraph’s *current* offsets. After one change, success required the entire original paragraph, character for character. This comparison tests link durability, not the truth or continuing relevance of the text.

| Change after filing | Pinned exact | Moving exact | Drift flag |
|---|---:|---:|---|
| Edit an uncited incident (control) | 3 / 3 | 3 / 3 | No |
| Insert a paragraph before the cited dependency | 3 / 3 | 2 / 3 | Yes |
| Replace the cited owner sentence | 1 / 1 | 0 / 1 | Yes |
| Append an unrelated paragraph to a cited source | 2 / 2 | 2 / 2 | Yes |
| Reject a cited ownership claim without editing text | 3 / 3 | 3 / 3 | Yes |
| **Original citation occurrences recovered** | **12 / 12** | **10 / 12** | |

All five stored receipts remained unchanged. After insertion, the moving link opened a note about a stationery cupboard instead of the Kestrel dependency. After replacement, the moving link showed Uma Reed rather than the original owner, Dev Patel. Both were valid locations; neither was the original evidence. Pinning preserved every citation in five of five trials, versus three of five for the moving locator.

The append and review trials separate two kinds of change. Appending left the cited words and the fresh directed statements intact, but changed revision and passage identities: the warning was conservative. Rejecting the provisional ownership claim left every character intact, but the fresh answer lost one owner. Checking only text equality would miss this change in admissible evidence.

## 4. Interpretation and limitations

The practical result is a distinction between **finding evidence now** and **reopening the evidence used then**. Graph retrieval helps where a question matches the supported grammar and a relevant passage does not share words with the question. It did not win overall. A pinned locator solves a narrower recordkeeping problem regardless of which mode found the passage. It depends on revision retention and the same database lineage; a fresh import is not a globally portable identifier scheme.

The fixture and labels are small, synthetic and purpose-built. Questions share entities, the documented demo question is included, and there was no independent annotation, real-user study or blinded external corpus. The curated prose favors explicit claims. The five mutations are selected mechanism checks, not an estimate of how often operational documents change. The moving locator does not represent all version-aware search systems. These studies do not assess dense retrieval, LLM answer quality, scalability, evidence confidentiality, or compliance with enterprise retention requirements. No claim of statistical superiority is made.

The next experiment should hold out entire organizations or service families, use independent annotators, and sample real revision histories with consent. Separate identity-only changes from changes a reviewer judges material. Alongside support recall, measure how often warnings help a second operator reach a correct decision and how long inspection takes.

## 5. Reproduction and evidence availability

The [fixed corpus](https://github.com/bhavya-x/Veritas/blob/075bdf7/fixtures/corpus.json), [question labels](https://github.com/bhavya-x/Veritas/blob/075bdf7/evaluation/questions.json), [paired readings](https://github.com/bhavya-x/Veritas/blob/075bdf7/evaluation/readings.json) and [replay readings](https://github.com/bhavya-x/Veritas/blob/075bdf7/evaluation/replay-readings.json) are versioned with the implementation. The paired readings contain ranked passage identities, all measured timings, error classes, and digests for the corpus, question set and retrieval code. The replay readings include original text, both locator outcomes and the change to each fresh answer.

From a separate checkout of implementation commit `075bdf7`, after installing its pinned dependencies, run:

```sh
.venv/bin/python evaluation/bench.py --rounds 8 --order-seed 12345
.venv/bin/python evaluation/replay.py
```

Both programs use fresh temporary databases. They overwrite their respective readings files in that checkout. Counts are reproducible checks on these inputs; timings will vary. [Linux CI](https://github.com/bhavya-x/Veritas/actions/runs/52977494855) also exercised both experiments. Content from linked background references was rephrased for compliance with licensing restrictions.
