"""使用合成目录、临时 SQLite 与 ASGI，不读写买家数据。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.domain.catalog.ports.retrieval_ports import VectorHit
from app.infrastructure.ag_ui_journal import AGUIJournal, JournalNotFound
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.central_commerce import RemoteConfirmationService, CommerceClient
from app.infrastructure.session_history import SessionHistory
from app.presentation.central_catalog import _page_quotes, register_catalog_routes
from app.presentation.ag_ui import register_ag_ui_routes
from app.presentation.confirmations import register_confirmation_routes
from tests.test_shopping_improvements import product
from tests.test_ag_ui_journal import body


def offer(ref):
    return dict(ref, available=True, unit_price_minor=1234, currency="USD", stock=1)


async def test_explicit_sku_wins_even_when_other_is_in_stock():
    repo = InMemoryProductRepository([product(0)])
    async def offers(rows):
        return [offer(rows[0]), dict(offer(rows[1]), stock=0)]
    app = FastAPI()
    store = SimpleNamespace(remote=True, get_offers=offers)
    register_catalog_routes(app, lambda: repo, lambda: store)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as c:
        result = await c.get("/commerce/catalog", params={"buyer_id":"b","q":"背包 p10000-s2"})
        [item] = result.json()["items"]
        assert item["default_sku_id"] == "P10000-S2"
        assert item["quote"]["status"] == "sold_out"
        miss = await c.get("/commerce/catalog?buyer_id=b&q=P10000-S20")
        assert miss.json()["total"] == 0


@pytest.mark.parametrize("fault", ["missing","duplicate","invalid","unverified"])
async def test_bad_quote_is_isolated(fault):
    async def offers(rows):
        bad = {"missing":[], "duplicate":[offer(rows[0])]*2, "invalid":[dict(offer(rows[0]), stock=-1)],
               "unverified":[dict(rows[0],available=False,reason="PRICE_UNAVAILABLE")]}
        return [*bad[fault],offer(rows[1])]
    table = await _page_quotes(SimpleNamespace(remote=True,get_offers=offers), [product(0)])
    assert set(table) == {("P10000","P10000-S2")}
    repo = InMemoryProductRepository([product(0)])
    repo.bind_offers(offers)
    [quoted] = await repo.find_by_ids(["P10000"])
    assert quoted.skus[0].quote_pending and not quoted.skus[0].offer_available
    assert quoted.skus[1].offer_available and quoted.skus[1].stock == 1


async def test_vector_windows_never_quote_twice_and_keep_ranking():
    repo = InMemoryProductRepository([product(i) for i in range(70)])
    seen = []
    async def offers(rows):
        seen.extend(row["sku_id"] for row in rows)
        return [dict(offer(r),stock=int(r["product_id"]=="P10065")) for r in rows]
    repo.bind_offers(offers)
    async def search(embedding,top_n):
        return [VectorHit(f"P{10000+i}",1/(1+i)) for i in range(min(70,top_n))]
    engine=CatalogSearchUseCase(repo,SimpleNamespace(embed=AsyncMock(return_value=[1.])),SimpleNamespace(search=search))
    result=await engine.execute(ProductSearchSpec("背包",top_k=1))
    assert result["hits"][0]["product_id"]=="P10065"
    assert len(seen)==len(set(seen))==140


async def test_history_pages_do_not_repeat_sliding_window(tmp_path):
    journal=AGUIJournal(tmp_path/"history.db")
    for i in range(51):
        rid=f"r{i}"
        await journal.reserve(body(rid),"b1","owner")
        await journal.append(rid,"owner",[{"type":"RUN_FINISHED","threadId":"s1","runId":rid}])
    page=await journal.session("s1","b1",limit=24)
    assert len(page["messages"])==24 and page["olderCursor"]=="r27"
    await journal.reserve(body("r51"),"b1","owner")
    second=await journal.session("s1","b1",limit=24,before=page["olderCursor"])
    first=await journal.session("s1","b1",limit=24,before=second["olderCursor"])
    assert first["olderCursor"] is None
    assert [m["runId"] for p in (first,second,page) for m in p["messages"]]==[f"r{i}" for i in range(51)]
    with pytest.raises(JournalNotFound):
        await journal.session("s1","b1",limit=24,before="foreign")
    assert len((await journal.session("s1","b1"))["messages"])==52


async def test_deleted_session_refuses_late_order(tmp_path):
    from tests.test_commerce_authority_integration import prepare_payload
    app=FastAPI()
    journal=AGUIJournal(tmp_path/"history.db")
    await journal.reserve(body(),"b1","owner")
    await journal.append("r1","owner",[{"type":"RUN_FINISHED","threadId":"s1","runId":"r1"}])
    service=SimpleNamespace(remote=True,prepare_order=AsyncMock(return_value={}),
                            list=AsyncMock(return_value={"confirmations":[]}))
    register_ag_ui_routes(app,lambda:None,lambda:service,lambda:SimpleNamespace(journal=journal))
    register_confirmation_routes(app,lambda:service)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as c:
        assert (await c.delete("/commerce/ag-ui/sessions/s1?buyer_id=b1")).status_code==200
        resp=await c.post("/commerce/confirmations/orders",json=dict(prepare_payload(),buyer_id="b1",session_id="s1"))
        assert resp.status_code in (404,409)
        service.prepare_order.assert_not_called()


async def test_teaching_catalog_index_and_unbounded_pending_check(tmp_path):
    from scripts.teaching_commerce import build_app
    from commerce.api import Settings
    from datetime import datetime, timedelta, timezone
    path=tmp_path/"test.sqlite3"
    settings=Settings(str(path),buyer_token="synthetic-test",merchant_token="synthetic-merchant")
    app=build_app(settings)
    db=app.state.db
    now=datetime.now(timezone.utc)
    with db.transaction() as repo:
        for n in range(2):
            repo.save("products",dict(id=f"item-{n}",name="合成",sku=f"CUP{n}",sourceId="P1001",
                sourceSkuId=f"P1001-S{n+1}",salePrice="42.00",saleCurrency="CNY",stock=3,reserved=0,quarantined=0))
        for i in range(101):
            repo.conn.execute("INSERT INTO buyer_confirmations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (repo.tenant_id,str(i),"b","s","create","rejected" if i else "pending","hash","{}",
                 (now+timedelta(minutes=5)).isoformat(),(now+timedelta(microseconds=i)).isoformat(),None,None,"op"+str(i)))
    client=CommerceClient("https://central.test","synthetic-test",transport=httpx.ASGITransport(app=app))
    try:
        service=RemoteConfirmationService(client)
        assert await service.has_pending("b","s")
        assert not await service.has_pending("other","s")
        with db.transaction() as repo:
            repo.conn.execute("UPDATE buyer_confirmations SET status='rejected'")
        assert not await service.has_pending("b","s")
        refs=[dict(product_id="P1001",sku_id=f"P1001-S{n}") for n in (2,1,3,2)]
        from commerce.domain.order.buyer import BuyerService
        expected=BuyerService(db).rpc("offers","catalog","",dict(items=refs))
        assert expected==await client.rpc("offers","catalog",params=dict(items=refs))
    finally:
        await client.close()

async def test_prepare_in_progress_blocks_concurrent_delete(tmp_path):
    from tests.test_commerce_authority_integration import prepare_payload
    journal = AGUIJournal(tmp_path/"history.db")
    await journal.reserve(body(), "b1", "owner")
    await journal.append("r1","owner",[{"type":"RUN_FINISHED","threadId":"s1","runId":"r1"}])
    started, release = asyncio.Event(), asyncio.Event()
    pending = []

    async def prepare(*args, **kwargs):
        started.set()
        await release.wait()
        pending.append({"status":"pending"})
        return {}

    service = SimpleNamespace(remote=True, prepare_order=prepare, list=AsyncMock(return_value={"confirmations":pending}))
    app = FastAPI()
    register_ag_ui_routes(app,lambda:None,lambda:service,lambda:SimpleNamespace(journal=journal))
    register_confirmation_routes(app,lambda:service)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        preparing = asyncio.create_task(client.post("/commerce/confirmations/orders",
            json=dict(prepare_payload(),buyer_id="b1",session_id="s1")))
        await asyncio.wait_for(started.wait(), 3)
        deleting = asyncio.create_task(client.delete("/commerce/ag-ui/sessions/s1?buyer_id=b1"))
        await asyncio.sleep(0)
        assert not deleting.done()
        release.set()
        assert (await preparing).status_code == 200
        assert (await deleting).status_code == 409
        assert (await journal.session("s1", "b1"))["id"] == "s1"


async def test_delete_version_detects_intervening_finished_turn(tmp_path):
    from app.infrastructure.ag_ui_journal import JournalConflict
    journal = AGUIJournal(tmp_path/"history.db")
    history = SessionHistory(journal)
    for rid in ("r1","r2"):
        await journal.reserve(body(rid),"b1","owner")
        await journal.append(rid,"owner",[{"type":"RUN_FINISHED","threadId":"s1","runId":rid}])
        if rid == "r1":
            version = await history.deletion_version("b1","s1")
    with pytest.raises(JournalConflict):
        await history.delete("b1","s1",expected_run=version)


async def test_idle_cache_releases_clients_and_claims_but_never_active_sessions():
    from app.application.agents.orchestrator import MainAgentOrchestrator
    from app.application.agents.main_agent import SessionRegistry
    sessions = SessionRegistry(None, None)
    service = MainAgentOrchestrator(sessions, None, None)
    service._idle_limit = 2

    def add(key):
        client = SimpleNamespace(close=AsyncMock())
        sessions._agents[key] = SimpleNamespace(model=SimpleNamespace(client=client, _fallback=SimpleNamespace(client=client)))
        sessions._claims[key] = object()
        return client

    async with service._session_scope("active"):
        active = add("active")
        clients = []
        for i in range(10):
            async with service._session_scope(str(i)):
                clients.append(add(str(i)))
        assert set(sessions._agents) == set(sessions._claims) == {"active", "8", "9"}
        active.close.assert_not_called()
        assert [c.close.await_count for c in clients] == [1]*8+[0,0]
    assert set(sessions._agents) == {"active","9"}
    service._idle_seconds = 0
    async with service._session_scope("other"):
        pass
    active.close.assert_awaited_once()
    assert not sessions._agents and not sessions._claims and not service._session_locks

def test_only_teaching_uses_indexed_app():
    from scripts.local_dev import service_specs
    args = dict(port=8200, commerce_port=8203, knowledge_port=8204, external=False)
    assert "scripts.teaching_commerce:build_app" in service_specs({}, teaching=True, **args)[0][-1]
    assert "commerce" in service_specs({}, teaching=False, **args)[0][-1]


async def test_legacy_confirmation_lookup_fails_closed_when_full():
    from app.infrastructure.central_commerce import CommerceError
    client = SimpleNamespace(rpc=AsyncMock(side_effect=[
        CommerceError("UNKNOWN_OPERATION", "旧版"),
        {"confirmations": [{"status":"rejected"}]*100},
    ]))
    with pytest.raises(ValueError, match="完整确认状态"):
        await RemoteConfirmationService(client).has_pending("b", "s")


async def test_dispatch_closes_primary_and_fallback_on_cancel():
    from app.application.tools.task_dispatch_tool import build_task_dispatch_tool
    from app.infrastructure.context import CommerceContext, CommerceContextSnapshot
    from app.infrastructure.eventbus import TradeEventBus
    primary, backup = AsyncMock(), AsyncMock()
    worker = SimpleNamespace(model=SimpleNamespace(client=primary, _fallback=SimpleNamespace(client=backup)),
                             reply=AsyncMock(side_effect=asyncio.CancelledError))
    factory = SimpleNamespace(build=lambda:worker)
    tool = build_task_dispatch_tool(factory, factory, TradeEventBus())
    token = CommerceContext.set(CommerceContextSnapshot("s", "buyer", "zh-CN", "CNY"))
    try:
        with pytest.raises(asyncio.CancelledError):
            await tool(subagent_type="search_agent", demands="测试取消")
    finally:
        CommerceContext.reset(token)
    primary.close.assert_awaited_once()
    backup.close.assert_awaited_once()
