# ADR 0005: Embeddings and rerank behind interfaces

- Status: Proposed (provider choice pending the user's decision)
- Date: 2026-12-28

## Context

Search and chat use hybrid retrieval (vector plus full-text) and a reranker. The original plan used Bedrock Titan Embeddings V2 and Bedrock Rerank, which are not available until the AWS phase. Two options remain for the local build:

- Voyage API (`voyage-3`, 1024 dimensions, and `rerank-2`): high quality, but document text leaves the company to a third party, and it needs an API key and network access.
- Local `bge-m3` (1024 dimensions) with a local cross-encoder reranker (for example `bge-reranker-v2-m3`): data stays on the machine, but needs model downloads, more CPU or GPU, and slower indexing.

Tests and CI must run offline and deterministically.

## Decision

- Define `Embedder` (`embed(texts, kind) -> vectors`, `model_id`, `dimensions`) and `Reranker` (`rerank(query, candidates) -> scores`) interfaces in `ledgerlens.ai`.
- Implementations: `VoyageEmbedder` and `VoyageReranker`, `LocalBgeM3Embedder` and `LocalReranker`, `HashEmbedder` (deterministic hashed bag of words, 1024 dimensions) and a no-op reranker for tests, and Bedrock implementations in the AWS phase.
- Chunks are stored as `vector(1024)` with `embed_model` and dimensions recorded per row. Switching providers runs a re-embed job.
- Selection is by config: `EMBEDDINGS_PROVIDER=voyage|local|hash` and `RERANK_PROVIDER`.
- The production default is pending the user's decision (open question in the v2 plan). Until then, development uses `hash` and the eval reports retrieval quality per provider where available.

## Consequences

- Retrieval code does not depend on any provider.
- Fixing dimensions at 1024 keeps the schema stable across Voyage, bge-m3 and Titan V2 (which supports 1024).
- The hash embedder gives realistic plumbing tests but weak semantic quality, so eval scores from it are not used to judge retrieval quality.
