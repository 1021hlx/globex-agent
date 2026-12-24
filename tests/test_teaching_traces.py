from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
import pytest

from app.presentation.online_traces import query, register_online_traces, ENTRY
from app.presentation.teaching_http import TeachingHTTPTracing

TRACE = "a"*32


def test_http_filter(monkeypatch):
    provider = TracerProvider()
    exported = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exported))
    tracer = provider.get_tracer("test")
    monkeypatch.setattr("opentelemetry.trace.get_tracer", lambda *a, **k: tracer)
    app = FastAPI()
    app.add_middleware(TeachingHTTPTracing)
    from fastapi import HTTPException

    @app.get("/health")
    @app.get("/commerce/favorites")
    @app.post("/commerce/favorites")
    @app.post("/commerce/ag-ui/run")
    @app.get("/commerce/orders")
    def endpoint(status: int = 200):
        if status == 500:
            raise RuntimeError("private")
        if status != 200:
            raise HTTPException(status)
        return {}

    with TestClient(app, raise_server_exceptions=False) as client:
        for url in ["/health", "/commerce/favorites"]:
            headers = client.get(url).headers
            assert headers.get("x-request-id") and "x-trace-id" not in headers
        assert not exported.get_finished_spans()
        for status in [403, 503, 500]:
            assert client.get(f"/health?status={status}").status_code == status
            assert exported.get_finished_spans()[-1].status.status_code.name == "ERROR"
        client.post("/commerce/favorites")
        client.post("/commerce/ag-ui/run")
        client.get("/commerce/orders")
        assert [s.name for s in exported.get_finished_spans()][3:] == [
            "POST /commerce/favorites", ENTRY, "GET /commerce/orders"]


def test_daily_projection_and_detail():
    def row(i, kind, name):
        return dict(id=str(i), parentObservationId=None if i==1 else str(i-1), type=kind, name=name,
                    traceId=TRACE, projectId="proj", startTime="2026-12-23T16:00:00Z",
                    endTime="2026-12-23T16:00:01Z", input="PRIVATE", metadata={"secret":"PRIVATE"},
                    inputUsage=10, outputUsage=11)
    rows = [row(1,"SPAN",ENTRY),row(2,"AGENT","main"),row(3,"GENERATION","chat"),row(4,"TOOL","search")]
    def handle(req):
        if "traceId" not in req.url.params:
            assert req.url.params["name"] == ENTRY
            assert req.url.params["fromStartTime"] == "2026-12-24T00:00:00+08:00"
            return httpx.Response(200,json={"data":[*rows,dict(rows[0],traceId="c"*32,startTime="2026-12-24T16:00:00Z")]})
        return httpx.Response(200,json={"data":rows})
    with httpx.Client(base_url="https://cloud.langfuse.com",transport=httpx.MockTransport(handle)) as client:
        day=query(client,date(2026,12,24),"")
        assert len(day["rows"])==1
        result=query(client,None,TRACE)
        assert "PRIVATE" not in str([day,result])
        assert result["audit"]["status"]=="VERIFIED"
        assert result["url"].endswith("/project/proj/traces/"+TRACE)
        rows[-1]["parentObservationId"]="missing"
        assert "parent_observations_missing" in query(client,None,TRACE)["audit"]["issues"]


def test_endpoint_local_only(monkeypatch):
    monkeypatch.delenv("LANGFUSE_SECRET_KEY",raising=False)
    app=FastAPI()
    register_online_traces(app)
    url="/commerce/evaluation-traces?day=2026-12-24"
    with TestClient(app,base_url="http://localhost",client=("127.0.0.1",1234)) as client:
        assert client.get(url).status_code==403
        client.headers["X-Globex-Eval"]="read"
        assert client.get(url,headers={"origin":"https://external.invalid"}).status_code==403
        assert client.get(url+"&trace_id=oops").status_code==400
        assert client.get(url).status_code==503
