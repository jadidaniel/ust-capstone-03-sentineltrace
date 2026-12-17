# ADR-007: Guidance retrieval (RAG) with a local embedding model and pgvector

Status: Proposed · Date: 2026-12-17 · Requirements: `PRD_v2.md` section 5.11 (FR-RAG-01 to FR-RAG-10)

## Context
SAR drafts are weakest in the "Why" and "What" sections, which need typology language and regulator expectations that the ledger cannot supply. The product also forbids fabricated facts (principle 2): every transaction ID, amount and timestamp must exist in the ledger. Retrieval must therefore add wording and context without becoming a source of facts. The prototype has guardrails for retrieved content (P09 document ACL and tenant, P10 spotlighting) but no retrieval.

Constraints: all model calls go through the AI gateway; no data leaves the cluster for embedding (Ollama is already the self-hosted fallback); PostgreSQL is the system of record (ADR-003); restricted data (class C3) must stay out of the index until erasure and tenant rules cover it.

## Decision
- **Corpus:** public regulatory guidance, typology definitions and the internal SAR style guide only (classes C0 and C1). Each document carries an ID, version, source, licence and SHA-256 digest. A document without source or licence is refused. A changed file creates a new version.
- **Embedding model:** a local, open-source sentence-transformers model. Proposed: `BAAI/bge-small-en-v1.5` (MIT, 384 dimensions, CPU). Alternative: `all-MiniLM-L6-v2` (Apache 2.0). The model is pinned by name, revision and digest; weights are fetched once by hand (as for the other models) and the service refuses to start with an unpinned model. The licence check is still open.
- **Store:** chunks and vectors in PostgreSQL with `pgvector`, in the retrieval part of the `ai_gateway` module. No separate vector database. The index is covered by backups and the quarterly restore drill.
- **Where it runs:** retrieval is inside the AI gateway, so P09 and P10 apply to every chunk and retrieved text is treated as untrusted data.
- **Query:** built from the typology and finding type only. No account token, name or amount enters a query (FR-RAG-06).
- **Retrieval policy:** top-k and a similarity floor are configuration. Below the floor, no context is added and the draft says so.
- **Facts stay out:** retrieved text is never a source of transaction IDs, amounts or timestamps. P20 groundedness is unchanged.
- **Traceability:** each draft stores document IDs, versions and passage IDs shown to the model; the officer sees them and the JSON export includes them.
- **Guidance panel:** a retrieval-only view on the case. It makes no model call.
- **Not yet:** indexing prior SARs, case notes or adverse media (C3 or untrusted). This waits for MVP-3 and needs masking before embedding, tenant row-level security, retention, and erasure that reaches the vectors (FR-RAG-10).

## Consequences
- Better narrative wording and a visible, citable source for it, with no new infrastructure beyond the `pgvector` extension.
- Embeddings are computed in-cluster, so there is no new egress path (checked by an egress test).
- Extra CPU and memory for the embedding model; small at this corpus size.
- The corpus needs an owner and a refresh process (open: Compliance).
- Generic embeddings can miss domain terms; a reranker or a domain model is a later option, decided from the FR-RAG-08 evaluation.
- Prompt injection through retrieved text is a new surface; it is handled by P05, P09, P10 and the fabricated-values golden set (FR-RAG-05).

## Alternatives considered
- **Hosted embedding API:** sends text off the cluster and adds a provider dependency; rejected for the egress rule.
- **A dedicated vector database (Qdrant, Weaviate, others):** one more system to secure, back up and restore, for a corpus of a few thousand chunks; rejected.
- **No retrieval, longer prompts:** cannot cite sources and grows prompt size and cost.
- **Retrieval of ledger facts by similarity:** rejected outright; it risks the fabrication problem the product is built to prevent. Facts come from SQL and the rules engine.
- **Indexing prior SARs now:** better style transfer, but C3 data needs the erasure and tenant design first.

## Open items
- Confirm the embedding model licence and the exact revision.
- Name the corpus owner and the recall@k target (Compliance).
- Chunking and reranking strategy, from the FR-RAG-08 evaluation.
- Confirm the `pgvector` extension is allowed on the chosen platform (ADR-005).
