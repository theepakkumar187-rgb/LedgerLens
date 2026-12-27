import json
import math

import httpx
import pytest

from ledgerlens.ai.embeddings import (
    HashEmbedder,
    PassthroughReranker,
    VoyageEmbedder,
    VoyageReranker,
    build_embedder,
    build_reranker,
)
from ledgerlens.ai.types import ProviderNotConfigured
from tests.conftest import make_settings


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_embedder_is_deterministic_normalised_and_1024_dims() -> None:
    embedder = HashEmbedder()
    a1, a2, b, empty = embedder.embed(
        ["Renewal notice 90 days", "Renewal notice 90 days", "Invoice total EUR", ""], "document"
    )
    assert len(a1) == 1024
    assert a1 == a2
    assert math.isclose(math.sqrt(sum(v * v for v in a1)), 1.0, rel_tol=1e-9)
    assert math.isclose(math.sqrt(sum(v * v for v in empty)), 1.0)
    query = embedder.embed(["renewal notice"], "query")[0]
    assert _cosine(query, a1) > _cosine(query, b)
    assert embedder.model_id == "hash-v1-1024"


def test_voyage_embedder_and_reranker_call_the_api() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"path": request.url.path, **body})
        if request.url.path.endswith("/embeddings"):
            data = [{"index": i, "embedding": [0.0] * 1024} for i in range(len(body["input"]))]
            return httpx.Response(200, json={"data": data})
        return httpx.Response(
            200,
            json={
                "data": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.2}]
            },
        )

    http = httpx.Client(
        base_url="https://api.voyageai.com/v1", transport=httpx.MockTransport(handler)
    )
    vectors = VoyageEmbedder("k", client=http).embed(["a", "b"], "query")
    assert len(vectors) == 2
    assert seen[0]["input_type"] == "query"
    ranked = VoyageReranker("k", client=http).rerank("q", ["x", "y"], top_k=2)
    assert [r.index for r in ranked] == [1, 0]


def test_passthrough_reranker_keeps_order() -> None:
    results = PassthroughReranker().rerank("q", ["a", "b", "c"], top_k=2)
    assert [r.index for r in results] == [0, 1]
    assert results[0].score > results[1].score


def test_builders_select_by_config() -> None:
    assert isinstance(build_embedder(make_settings(embeddings_provider="hash")), HashEmbedder)
    assert isinstance(build_reranker(make_settings(rerank_provider="none")), PassthroughReranker)
    with pytest.raises(ProviderNotConfigured):
        build_embedder(make_settings(embeddings_provider="voyage", voyage_api_key=None))
    with pytest.raises(ProviderNotConfigured):
        build_reranker(make_settings(rerank_provider="local"))
