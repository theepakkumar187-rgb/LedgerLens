"""Embedder and Reranker interfaces with Voyage, local and offline implementations (ADR 0005).

Chunks are stored as vector(1024) with the embedder's `model_id`. HashEmbedder is deterministic
and offline (tests, CI); its semantic quality is weak, so eval scores from it do not judge
retrieval quality.
"""

from __future__ import annotations

import hashlib
import importlib.util
import itertools
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx

from ledgerlens.ai.types import ProviderNotConfigured
from ledgerlens.core.config import Settings

EmbedKind = Literal["document", "query"]
VOYAGE_BASE_URL = "https://api.voyageai.com/v1"
_TOKEN = re.compile(r"\w+", re.UNICODE)


class Embedder(Protocol):
    model_id: str
    dimensions: int

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]: ...


@dataclass(frozen=True)
class RerankResult:
    index: int
    score: float


class Reranker(Protocol):
    model_id: str

    def rerank(self, query: str, candidates: Sequence[str], top_k: int) -> list[RerankResult]: ...


# -------------------------------------------------------------------- embedders


class HashEmbedder:
    """Signed feature hashing of word unigrams and bigrams, L2-normalised."""

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions
        self.model_id = f"hash-v1-{dimensions}"

    def _features(self, text: str) -> list[str]:
        tokens = _TOKEN.findall(text.casefold())
        return tokens + [f"{a} {b}" for a, b in itertools.pairwise(tokens)]

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        for feature in self._features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            index = value % self.dimensions
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vec[index] += sign * (0.5 if " " in feature else 1.0)
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]


class VoyageEmbedder:
    def __init__(
        self,
        api_key: str,
        *,
        model: str = "voyage-3",
        dimensions: int = 1024,
        client: httpx.Client | None = None,
        batch_size: int = 64,
    ) -> None:
        self.model_id = f"voyage:{model}"
        self.model = model
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.client = client or httpx.Client(
            base_url=VOYAGE_BASE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60.0,
        )

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = list(texts[start : start + self.batch_size])
            body: dict[str, Any] = {"input": batch, "model": self.model, "input_type": kind}
            if self.dimensions != 1024:
                body["output_dimension"] = self.dimensions
            response = self.client.post("/embeddings", json=body)
            response.raise_for_status()
            data = sorted(response.json()["data"], key=lambda d: d["index"])
            for item in data:
                if len(item["embedding"]) != self.dimensions:
                    raise ValueError(
                        f"{self.model_id} returned {len(item['embedding'])} dimensions,"
                        f" expected {self.dimensions}"
                    )
            vectors.extend([list(map(float, d["embedding"])) for d in data])
        return vectors


class LocalEmbedder:
    """Local bge-m3 through sentence-transformers, if installed (not a default dependency)."""

    def __init__(self, model: str = "BAAI/bge-m3", dimensions: int = 1024) -> None:
        if importlib.util.find_spec("sentence_transformers") is None:
            raise ProviderNotConfigured(
                "EMBEDDINGS_PROVIDER=local needs the sentence-transformers package and the "
                "bge-m3 model; install them or use voyage/hash"
            )
        from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]

        self._model = SentenceTransformer(model)
        self.model_id = f"local:{model}"
        self.dimensions = dimensions

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[list[float]]:
        vectors = self._model.encode(list(texts), normalize_embeddings=True)
        return [list(map(float, v)) for v in vectors]


def build_embedder(settings: Settings) -> Embedder:
    provider = settings.effective_embeddings_provider
    if provider == "hash":
        return HashEmbedder(settings.embeddings_dimensions)
    if provider == "voyage":
        key = settings.voyage_api_key.get_secret_value() if settings.voyage_api_key else ""
        if not key.strip():
            raise ProviderNotConfigured("VOYAGE_API_KEY is required for EMBEDDINGS_PROVIDER=voyage")
        return VoyageEmbedder(
            key.strip(),
            model=settings.voyage_embed_model,
            dimensions=settings.embeddings_dimensions,
        )
    return LocalEmbedder(dimensions=settings.embeddings_dimensions)


# -------------------------------------------------------------------- rerankers


class PassthroughReranker:
    """Keeps the retrieval order (scores fall from 1.0)."""

    model_id = "passthrough"

    def rerank(self, query: str, candidates: Sequence[str], top_k: int) -> list[RerankResult]:
        n = len(candidates)
        return [RerankResult(i, 1.0 - i / max(n, 1)) for i in range(min(top_k, n))]


class VoyageReranker:
    def __init__(
        self, api_key: str, *, model: str = "rerank-2", client: httpx.Client | None = None
    ) -> None:
        self.model = model
        self.model_id = f"voyage:{model}"
        self.client = client or httpx.Client(
            base_url=VOYAGE_BASE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60.0,
        )

    def rerank(self, query: str, candidates: Sequence[str], top_k: int) -> list[RerankResult]:
        if not candidates:
            return []
        response = self.client.post(
            "/rerank",
            json={
                "query": query,
                "documents": list(candidates),
                "model": self.model,
                "top_k": min(top_k, len(candidates)),
            },
        )
        response.raise_for_status()
        items = response.json()["data"]
        results = [RerankResult(int(d["index"]), float(d["relevance_score"])) for d in items]
        return sorted(results, key=lambda r: r.score, reverse=True)


def build_reranker(settings: Settings) -> Reranker:
    provider = settings.effective_rerank_provider
    if provider == "none":
        return PassthroughReranker()
    if provider == "voyage":
        key = settings.voyage_api_key.get_secret_value() if settings.voyage_api_key else ""
        if not key.strip():
            raise ProviderNotConfigured("VOYAGE_API_KEY is required for RERANK_PROVIDER=voyage")
        return VoyageReranker(key.strip(), model=settings.voyage_rerank_model)
    raise ProviderNotConfigured(
        "RERANK_PROVIDER=local is not available yet; use none or voyage (ADR 0005)"
    )
