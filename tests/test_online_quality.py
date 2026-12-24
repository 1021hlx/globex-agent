from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from opentelemetry.sdk.trace import TracerProvider
import pytest

from app.application.usecases.catalog_search import CatalogSearchUseCase, search_observer
from app.domain.catalog.ports.retrieval_ports import VectorHit
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.search_evidence import SHANGHAI, directory, snapshot
from app.presentation.online_quality import sync_quality
from app.presentation.online_traces import _scores, register_online_traces
from app.presentation.teaching_http import TeachingHTTPTracing

TRACE = "a" * 32
API = "/commerce/evaluation-quality/"
WRITE = {"x-globex-eval": "review"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    tracer = TracerProvider().get_tracer("quality")
    monkeypatch.setattr("opentelemetry.trace.get_tracer", lambda *a, **k: tracer)
    api = FastAPI()
    api.add_middleware(TeachingHTTPTracing)
    register_online_traces(api)
    return api


def local(app):
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 8100),
                      headers={"x-globex-eval": "read"})


def test_only_project_trace_scores_and_idempotent_review(app):
    def score(name, value, **kw):
        return dict({"subject": {"kind": "trace", "id": TRACE}, "projectId": "p", "dataType": "NUMERIC",
                     "name": "eval." + name, "value": value, "comment": "PRIVATE"}, **kw)

    rows = [score("score", 0.62), score("p0_pass", 0), score("task_success", 1),
            score("score", 0.23, projectId="other"), score("score", True),
            score("score", 0.24, subject={"kind": "observation", "id": TRACE}),
            score("score", 0.1, subject={"kind": "trace", "id": "f"*32}), score("extra", 0)]
    def handle(request):
        assert request.url.params["traceId"] == TRACE
        return httpx.Response(200, json={"data": rows})
    with httpx.Client(transport=httpx.MockTransport(handle), base_url="https://example.org") as http:
        data = _scores(http, TRACE, "p")
    assert data["scores"] == {"eval.score": [0.62], "eval.p0_pass": [0], "eval.task_success": [1]}
    assert data["score_signals"] == ["p0_failed", "low_eval"]
    data.update(audit={"trace_id": TRACE}, nodes=[{"start": "2026-12-24T01:00:00+08:00"}])
    sync_quality(data, False)
    assert not data["cases"]
    sync_quality(data, True)
    sync_quality(data, True)
    with local(app) as client:
        assert client.get(API+"cases", headers={"origin":"https://outside.invalid"}).status_code == 403
        cases = client.get(API+"cases").json()["rows"]
        assert len(cases) == 1 and "PRIVATE" not in str(cases)
        cid = cases[0]["id"]
        proposal = API+"proposal?id="+cid
        assert client.post(proposal, headers=WRITE).status_code == 409
        body = dict(id=cid, decision="accept", reviewer="dev", note="确认断言失败")
        assert client.post(API+"review", json=body).status_code == 403
        assert client.post(API+"review", headers=WRITE, json={**body,"note":" "}).status_code == 422
        assert client.post(API+"review", headers=WRITE, json=body).status_code == 200
        assert client.post(API+"review", headers=WRITE, json=body).status_code == 409
        assert not client.post(proposal, headers=WRITE).json()["proposal"]["official_dataset_changed"]
        assert client.post(proposal, headers=WRITE).status_code == 200
        assert (directory() / "proposals" / (cid + ".json")).exists()
        sync_quality(data, True)
        assert [c["status"] for c in data["cases"]] == ["accepted"]


@pytest.mark.parametrize("hybrid", [True, False])
async def test_teaching_rerank_matches_order_without_extra_inference(app, hybrid):
    repo = InMemoryProductRepository()
    products = [p for p in await repo.list_all() if p.has_available_sku()][:4]
    hits = [VectorHit(p.product_id, 0.9-i/10) for i,p in enumerate(products)]
    rank = AsyncMock(side_effect=lambda q, docs: list(range(len(docs))))
    usecase = CatalogSearchUseCase(repo, hybrid_enabled=hybrid,
        embedder=SimpleNamespace(embed=AsyncMock(return_value=[1])),
        vector_index=SimpleNamespace(search=AsyncMock(return_value=hits)),
        reranker=SimpleNamespace(rerank=rank))
    spec = ProductSearchSpec(normalized_query="PRIVATEzzzzzz", top_k=1)
    expected = await usecase.execute(spec)
    rank.reset_mock()

    @app.post("/commerce/ag-ui/run")
    async def run():
        return await usecase.execute(spec)

    with local(app) as client:
        response = client.post("/commerce/ag-ui/run")
        assert response.json() == expected and rank.await_count == 1
        day = datetime.now(SHANGHAI).date().isoformat()
        data = client.get(API+"searches?day="+day).json()
        assert "PRIVATE" not in str(data)
        record, = data["rows"]
        assert record["trace_id"] == response.headers["x-trace-id"]
        assert record["signals"] == ["rank_exit"]
        assert [row["after"] for row in record["rows"]] == list(range(record["candidates"], 0, -1))
        assert [row["product"] for row in record["rows"] if row["final"]] == [
            hit["product_id"] for hit in expected["hits"]]
        if hybrid:
            assert any(row["vector"] == 0.9 for row in record["rows"])
        assert client.get(API+"cases").json()["rows"][0]["evidence"]["search_id"] == record["id"]
        assert search_observer.get() is None


def test_not_applicable_disabled_and_failed():
    before = [(0.9, SimpleNamespace(product_id="P0001"))]
    result = dict(recall_strategy="hybrid_only", hits=[{"product_id":"P0001"}], rerank_applied=False)
    row = snapshot(result, top_k=1, before=before, eligible=before)
    assert row["state"] == "disabled" and not row["signals"] and row["rows"][0]["after"] is None
    row = snapshot(result, top_k=1, before=before, reranker_enabled=True, vector_failed=True)
    assert row["signals"] == ["vector_failed", "rerank_failed"]
    result.update(recall_strategy="exact_id_lookup", hits=[])
    assert not snapshot(result, top_k=2)["signals"]


def test_remote_score_outage_is_not_zero():
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)), base_url="https://example.org") as http:
        assert _scores(http, TRACE, "p") == {"scores": {}, "score_signals": [], "score_error": True}


def test_manual_unscored_and_rejected(app):
    data = dict(audit={"trace_id": TRACE}, nodes=[{"start":"2026-12-24T01:00:00+08:00"}], score_signals=[])
    sync_quality(data, False, True)
    assert not data["cases"]
    sync_quality(data, True, True)
    sync_quality(data, True, True)
    case, = data["cases"]
    with local(app) as client:
        assert client.get(API+"cases").json()["rows"][0]["evidence"]["signals"] == ["manual"]
        body = dict(id=case["id"], decision="reject", reviewer="local", note="核查通过")
        assert client.post(API+"review", headers=WRITE, json=body).status_code == 200
        assert client.post(API+"proposal?id="+case["id"], headers=WRITE).status_code == 409
        assert not client.get(API+"cases").json()["rows"]
        assert client.get(API+"cases?status=rejected").json()["rows"][0]["note"] == "核查通过"
