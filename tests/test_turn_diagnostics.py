"""在隔离会话库与本地 ASGI 上验证运行观测。"""
import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

from ag_ui.core import RunAgentInput
from fastapi import FastAPI
import httpx
import pytest

from app.application.agent_runtime import AGUIRuntime
from app.infrastructure.ag_ui_journal import AGUIJournal
from app.infrastructure.central_commerce import RemoteTradeStore
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.resource_snapshot import ResourceHistory, resources
from app.infrastructure.search_evidence import directory
from app.infrastructure.turn_diagnostics import Turn, TurnWindow, current_turn
from app.presentation.ag_ui import parse_intent
from app.presentation.online_traces import register_online_traces

URL = "/commerce/evaluation-quality/diagnostics"
CARD = dict(product_id="P10000", default_sku_id="P10000-S2", price_major=6.15, currency="USD",
            skus=[dict(sku_id="P10000-S2", stock=1)])
TOOL = {"tool": "product_search_tool"}
USAGE = dict(input_tokens=20, output_tokens=10, usage_complete=True, cost_usd=0.01, unknown_cost_calls=0)


def test_window_tracks_only_fresh_valid_cards_and_does_not_fill_gaps(monkeypatch):
    clock = [1.0]
    monkeypatch.setattr("app.infrastructure.turn_diagnostics.perf_counter", lambda: clock[0])
    turn = Turn(started=1)
    window = TurnWindow(size=2)
    assert window.snapshot()["all"]["tokens"] is None
    turn.event("tool.result", TOOL, [dict(CARD, price_major=None), dict(CARD, skus=[]),
                                     dict(CARD, skus=[dict(sku_id="P10000-S2", stock=0)])])
    assert turn.first_card_ms is None
    clock[0] = 1.5
    turn.event("tool.result", TOOL, [CARD])
    clock[0] = 2.0
    turn.event("tool.result", TOOL, [CARD])
    turn.event("usage.summary", USAGE)
    window.finish(turn, "completed")
    window.finish(turn, "completed")
    missing = Turn(started=0)
    missing.event("agent.dispatch", {})
    missing.event("tool.result", {**TOOL, "error": "PRIVATE"})
    missing.event("usage.summary", {**USAGE, "usage_complete": False, "unknown_cost_calls": 1})
    window.finish(missing, "error")
    data = window.snapshot()
    assert data["all"]["turns"] == 2 and data["all"]["first_card_p95_ms"] == 500
    assert data["all"]["tokens"] is None and data["all"]["cost_usd"] is None
    assert data["all"]["known_tokens"] == 1 and data["direct"]["tokens"] == 30
    assert data["delegated"]["tool_errors"] == 1 and data["delegated"]["errors"] == 1
    assert data["delegated"]["first_card_p95_ms"] is None
    assert "PRIVATE" not in json.dumps(data)
    window.finish(Turn(started=1), "awaiting_confirmation")
    assert window.snapshot()["all"]["card_turns"] == 0
    assert window.snapshot()["all"]["waiting"] == 1


async def test_count_actual_offer_batches_even_on_failure():
    client = SimpleNamespace(rpc=AsyncMock(side_effect=TimeoutError()))
    turn = Turn()
    token = current_turn.set(turn)
    try:
        with pytest.raises(TimeoutError):
            await RemoteTradeStore(client).get_offers([{"sku_id":"same"}] * 1000)
    finally:
        current_turn.reset(token)
    assert client.rpc.await_count == turn.batches == turn.quote_errors == 4
    assert turn.sku_count == 800 and len(turn.distinct) == 1


def request(i):
    return RunAgentInput.model_validate(dict(threadId=f"private-{i}", runId=f"private-run-{i}",
        messages=[dict(id="u", role="user", content="PRIVATE")], state={}, tools=[], context=[],
        forwardedProps={"buyerId":"private-buyer"}))


async def test_real_runtime_parallel_projection_cancel_and_replay(tmp_path):
    started = asyncio.Event()
    async def handle(intent, **kwargs):
        sid = intent.shopping_session_id
        bus = TradeEventBus()
        if sid == "private-3":
            started.set()
            await asyncio.Event().wait()
        if sid == "private-2":
            bus.publish(sid, "agent.dispatch", {})
            bus.publish("foreign", "tool.result", {**TOOL, "hits": [CARD]})
            bus.publish(sid, "tool.result", {**TOOL, "hits": []})
        else:
            client = SimpleNamespace(rpc=AsyncMock(return_value={"items":[]}))
            await RemoteTradeStore(client).get_offers([{"sku_id": str(i % 200)} for i in range(201)])
            bus.publish(sid, "tool.result", {**TOOL, "hits":[CARD]})
        bus.publish(sid, "usage.summary", USAGE)
        return SimpleNamespace(error=None, final_text="ok")

    runtime = AGUIRuntime(AGUIJournal(tmp_path/"ag_ui_runs.db"), SimpleNamespace(handle_intent=handle))
    runtime.diagnostics = TurnWindow()
    await runtime.startup()
    async def run(i):
        body = request(i)
        await runtime.start(body, parse_intent(body))
        if body.run_id in runtime.running:
            await runtime.running[body.run_id].task
    try:
        await asyncio.gather(run(1),run(2))
        await run(1)
        third = request(3)
        await runtime.start(third, parse_intent(third))
        await asyncio.wait_for(started.wait(), 4)
        await runtime.cancel(third.run_id,"private-buyer")
        report = runtime.diagnostics.snapshot()
        assert report["all"]["turns"] == 3
        assert report["all"]["completed"] == 2 and report["all"]["cancelled"] == 1
        assert report["all"]["known_tokens"] == 2 and report["all"]["tokens"] is None
        assert report["direct"]["card_turns"] == 1 and report["direct"]["batches"] == 2
        assert report["direct"]["duplicates"] == 1 and report["direct"]["sku_count"] == 201
        assert report["delegated"]["card_turns"] == 0 and report["delegated"]["batches"] == 0
        assert "private" not in json.dumps(report)
        assert not runtime.running and current_turn.get() is None
    finally:
        await runtime.shutdown()


async def test_resource_snapshot_is_local_read_only_and_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    app = FastAPI()
    register_online_traces(app)
    lock = asyncio.Lock()
    runtime = AGUIRuntime(AGUIJournal(tmp_path/"ag_ui_runs.db"), SimpleNamespace(_session_locks={"private":lock}))
    runtime.diagnostics = TurnWindow()
    app.state.teaching_runtime = runtime
    history = app.state.resource_history = ResourceHistory()
    assert resources(runtime)["values"]["sessions"] is None
    assert not list(tmp_path.iterdir())
    with sqlite3.connect(runtime.journal.path) as db:
        db.execute("CREATE TABLE agui_events (payload TEXT)")
        db.execute("INSERT INTO agui_events VALUES ('private')")
    directory().mkdir(parents=True)
    with sqlite3.connect(directory()/"feedback.sqlite3") as db:
        db.execute("CREATE TABLE searches (payload TEXT)")
    (tmp_path/"context_evidence.db").write_bytes(b"damaged")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://localhost") as client:
        headers = {"x-globex-eval":"read"}
        assert (await client.get(URL)).status_code == 403
        assert (await client.get(URL,headers={**headers,"sec-fetch-site":"cross-site"})).status_code == 403
        assert (await client.get(URL,headers={**headers,"host":"external.test"})).status_code == 403
        assert not history.samples
        async with lock:
            first = await client.get(URL,headers=headers)
        assert first.headers["cache-control"] == "no-store"
        assert "private" not in first.text and str(tmp_path) not in first.text
        values = first.json()["history"][0]["values"]
        assert values["searches"] == 0 and values["locks"] == values["events"] == 1
        assert values["evidence"] is None and values["pending"] is None
        with sqlite3.connect(runtime.journal.path) as db:
            db.execute("INSERT INTO agui_events VALUES ('private')")
        second = await client.get(URL,headers=headers)
        assert [s["values"]["events"] for s in second.json()["history"]] == [1, 2]
        assert [s["values"]["held_locks"] for s in second.json()["history"]] == [1, 0]
        assert not (tmp_path/"pending_preparations.db").exists()
        for _ in range(61):
            history.sample(runtime)
        assert len(history.samples) == 60
