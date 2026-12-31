# Design decision: an evidence register

**Question:** Can an operator open the passage that justified an answer after the source has changed? Make this the unit of work. The original Veritas problem is organizational memory across handovers, service registers, decisions and incidents. This implementation shares neither code nor Git ancestry with the classroom dashboard.

| Comparable system | Idea used | Our choice |
|---|---|---|
| [Microsoft GraphRAG, local search](https://microsoft.github.io/graphrag/query/local_search/) | Find evidence through entities as well as passages. | Follow a bounded, directed chain. Publish a claim only alongside its recorded passage. |
| [DataHub, impact analysis](https://docs.datahub.com/docs/act-on-metadata/impact-analysis) | A dependency has a direction; its downstream consequences matter. | Walk `DEPENDS_ON` backwards and `BLOCKS`/`AFFECTS` forwards; retain a witness for each step. |
| [Onyx, quickstart](https://docs.onyx.app/overview/getting_started/quickstart) | Answers need inspectable sources. | Link to a *specific revision and passage*, not a document's moving head. |

Content was rephrased for compliance with licensing restrictions. These are design references, not systems we benchmarked or dependencies we redistributed.

## Operating boundary

One trusted operator on a private workstation. No CDN, remote connector, hosted inference or background indexing job is required. Localhost is a deployment boundary, not enterprise authentication. A process running as the same OS user can read the database. Serving multiple users would require identity, document ACLs enforced before retrieval, quotas, retention/deletion policy, transport security and a separate deployment review.

## Shape of the system

```
Browser → Flask on Waitress → one SQLite transaction per operation
                                 ├─ source → immutable revision → passage + offsets
                                 │                                  ├─ FTS5
                                 │                                  └─ claim + review state
                                 ├─ active graph / competing owners / downstream paths
                                 └─ evidence receipt → pinned versions → drift check
```

We chose SQLite over two separately synchronized graph and vector services so publication of text, index rows, claims and the head pointer is atomic. The trade-off is one writer, no distributed graph query engine and lexical rather than dense retrieval. We chose a narrow affirmative extraction grammar over silent guesses: unrecognized prose remains searchable, and inferred relations start pending. A competing-owner alert requests review; it does not prove that co-ownership is an error.

The default answer is assembled from evidence. The optional local model can pick existing evidence sentences; it cannot introduce a new claim, citation or action. A model-selected subset is labelled separately from the evidence record.
