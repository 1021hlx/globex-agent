"""合成商品、交易回执与子代理证据回归，不连接外部服务。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agentscope.message import AssistantMsg

from app.application.tools.task_dispatch_tool import build_task_dispatch_tool
from app.application.tools.product_search_tool import build_product_search_tool
from app.application.tools.order_tools import _verified_order_items
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.catalog.money import Money
from app.domain.catalog.product import Product
from app.domain.catalog.product_search_spec import ProductSearchSpec, product_identifiers
from app.domain.catalog.sku import Sku
from app.domain.order.ports.trade_store import TradeStoreError
from app.infrastructure.central_commerce import RemoteConfirmationService
from app.infrastructure.context import CommerceContext, CommerceContextSnapshot
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository


def product(i, category="旅行装备", group=""):
    pid = f"P{10000+i}"
    return Product(pid, "背包", "测试", category, "CN", "旅行装备", ships_to=["US"],
                   canonical_product_id=group, skus=[
                       Sku(pid+"-S1", "大", Money.of(2000, "USD"), 2),
                       Sku(pid+"-S2", "小", Money.of(615, "USD"), 1)])


async def test_dispatch_distinguishes_evidence_from_text():
    assert product_identifiers("XP1004，P1004-S1-extra，推荐p10000-s2这款和 P10000-S2") == ["P10000-S2"]
    bus = TradeEventBus()
    worker = SimpleNamespace()
    async def reply(inputs):
        bus.publish("s", "tool.result", {"hits": [{"product_id":"P10000","skus":[{"sku_id":"P10000-S1"}]}]})
        bus.publish("other", "tool.result", {"hits": [{"product_id":"P1004"}]})
        return AssistantMsg("worker", "推荐p10000-s1这款，也看P1004和P10000-S2、P11111")
    worker.reply = reply
    factory = SimpleNamespace(build=lambda: worker)
    tool = build_task_dispatch_tool(factory, factory, bus)
    token = CommerceContext.set(CommerceContextSnapshot("s", "buyer", "zh-CN", "CNY"))
    try:
        result = json.loads((await tool(subagent_type="search_agent", demands="测试")).content[0].text)
    finally:
        CommerceContext.reset(token)
    assert result["status"] == "unverified"
    assert set(result["unverified_product_ids"]) == {"P1004","P10000-S2","P11111"}
    assert result["verified_product_ids"] == ["P10000","P10000-S1"]


@pytest.mark.parametrize("q", ["背包", "P10000", "P10000-S2"])
async def test_price_cap_uses_first_eligible_sku_and_preserves_explicit_choice(q):
    engine = CatalogSearchUseCase(InMemoryProductRepository([product(0)]), hybrid_enabled=True)
    spec = dict(price_max_major=10, target_currency="USD", ship_to="US")
    hit = (await engine.execute(ProductSearchSpec(q, **spec)))["hits"][0]
    assert hit["default_sku_id"] == "P10000-S2"
    assert hit["price_major"] == hit["source_price_major"] == 6.15
    assert not (await engine.execute(ProductSearchSpec("P10000-S1", **spec)))["hits"]
    assert (await engine.execute(ProductSearchSpec("P10000")))["hits"][0]["default_sku_id"] == "P10000-S1"


async def test_converted_price_cap_and_order_use_same_default():
    engine = CatalogSearchUseCase(InMemoryProductRepository([product(0)]), hybrid_enabled=True)
    result = await engine.execute(ProductSearchSpec("背包", price_max_major=50, target_currency="CNY"))
    hit = result["hits"][0]
    assert hit["default_sku_id"] == "P10000-S2"
    assert hit["currency"] == "CNY" and hit["price_major"] <= 50
    assert hit["source_currency"] == "USD" and hit["source_price_major"] == 6.15
    evidence = SimpleNamespace(find_product=AsyncMock(return_value={"data": result}))
    items = await _verified_order_items(evidence, "buyer", "session", [{"product_id": "P10000"}])
    assert items[0].sku_id == hit["default_sku_id"]


async def test_conflicting_groups_do_not_hide_products_or_rewrite_input():
    products = [product(0, group="bad"),product(1,"办公","bad"),product(2,group="ok"),product(3,group="ok")]
    repo = InMemoryProductRepository(products)
    result = await CatalogSearchUseCase(repo, hybrid_enabled=True).execute(ProductSearchSpec("背包"))
    assert repo.conflicting_groups == {"bad"} and products[0].canonical_product_id == "bad"
    assert len(result["hits"]) == 3
    assert {hit["product_id"] for hit in result["hits"]} >= {"P10000","P10001"}


async def test_live_quotes_expand_after_rejections_without_refetching_or_using_seed_prices():
    products = [product(i) for i in range(100)]
    repo = InMemoryProductRepository(products)
    calls = []
    async def offers(items):
        calls.extend(row["sku_id"] for row in items)
        return [{**row, "unit_price_minor":350, "currency":"USD", "available":True,
                 "stock":int(row["product_id"] >= "P10009")} for row in items]
    repo.bind_offers(offers)
    async def search(embedding, top_n, product_ids):
        return [SimpleNamespace(product_id=pid, score=1) for pid in product_ids[:top_n]]
    engine = CatalogSearchUseCase(repo, hybrid_enabled=True, recall_candidates=8,
        embedder=SimpleNamespace(embed=AsyncMock(return_value=[1])), vector_index=SimpleNamespace(search_filtered=search))
    result = await engine.execute(ProductSearchSpec("背包", top_k=2, price_max_major=4, target_currency="USD"))
    assert [p["product_id"] for p in result["hits"]] == ["P10009","P10010"]
    assert len(set(calls)) == len(calls) < 200
    assert products[9].primary_sku().price.to_major_units() == 20
    assert result["hits"][0]["price_major"] == 3.5


async def test_filtered_vector_pages_can_find_a_late_offer_and_skip_static_rejections():
    products = [product(i) for i in range(350)]
    repo = InMemoryProductRepository(products)
    seen = set()
    async def offers(items):
        for item in items:
            assert item["sku_id"] not in seen
            seen.add(item["sku_id"])
        return [{**row, "unit_price_minor": 100, "currency": "USD", "available": True,
                 "stock": int(row["product_id"] == "P10320")} for row in items]
    async def search(embedding, top_n, product_ids):
        assert top_n <= 256
        return [SimpleNamespace(product_id=pid, score=1) for pid in product_ids[:top_n]]
    repo.bind_offers(offers)
    engine = CatalogSearchUseCase(repo, hybrid_enabled=True,
        embedder=SimpleNamespace(embed=AsyncMock(return_value=[1])), vector_index=SimpleNamespace(search_filtered=search))
    rejected = await engine.execute(ProductSearchSpec("背包", ship_to="CA"))
    assert not seen and not rejected["hits"]
    assert rejected["filtered_out"][0]["reason"] == "ship_to_unavailable"
    assert "price_major" not in rejected["filtered_out"][0]
    result = await engine.execute(ProductSearchSpec("hiking", top_k=1))
    assert [hit["product_id"] for hit in result["hits"]] == ["P10320"]


@pytest.mark.parametrize("hybrid", [False,True])
async def test_quote_outage_is_not_vector_outage(hybrid):
    repo = InMemoryProductRepository([product(i) for i in range(100)])
    reader = AsyncMock(side_effect=TradeStoreError("COMMERCE_TIMEOUT","报价不可用"))
    repo.bind_offers(reader)
    index = SimpleNamespace(search=AsyncMock(return_value=[SimpleNamespace(product_id="P10000",score=1)]))
    engine = CatalogSearchUseCase(repo, hybrid_enabled=hybrid,
        embedder=SimpleNamespace(embed=AsyncMock(return_value=[1])),vector_index=index)
    with pytest.raises(TradeStoreError):
        await engine.execute(ProductSearchSpec("背包"))
    assert reader.await_count == 1 and len(reader.await_args.args[0]) < 200


async def test_malformed_price_reports_quote_failure_and_missing_offer_never_uses_seed():
    repo = InMemoryProductRepository([product(0)])
    reader = AsyncMock(side_effect=[[{"product_id": "P10000", "sku_id": "P10000-S1",
                                     "available": True, "currency": "USD", "unit_price_minor": -1}], []])
    repo.bind_offers(reader)
    engine = CatalogSearchUseCase(repo, hybrid_enabled=True)
    tool = build_product_search_tool(engine, TradeEventBus())
    token = CommerceContext.set(CommerceContextSnapshot("s", "buyer", "zh-CN", "CNY"))
    try:
        response = await tool(normalized_query="背包")
        assert "暂时无法核实商品报价和库存" in response.content[0].text
        result = await engine.execute(ProductSearchSpec("背包"))
        assert not result["hits"] and result["filtered_out"][0]["reason"] == "offer_unavailable"
        assert "price_major" not in result["filtered_out"][0]
    finally:
        CommerceContext.reset(token)


async def test_unknown_preparation_survives_restart_and_concurrent_retries(tmp_path):
    path = tmp_path / "pending.db"
    ids = []
    ready = asyncio.Event()
    async def rpc(op,buyer,session,params):
        ids.append(params["request_id"])
        if len(ids) == 1:
            raise TimeoutError()
        if len(ids) == 3:
            ready.set()
        await asyncio.wait_for(ready.wait(), 5)
        return {"confirmation":{"confirmation_id":"C1"}}
    def request():
        service = RemoteConfirmationService(SimpleNamespace(rpc=rpc), pending_path=path)
        return service.prepare_cancel("buyer","s","order","sensitive-reason")
    with pytest.raises(TimeoutError):
        await request()
    await asyncio.gather(request(),request())
    assert len(set(ids)) == 1
    await request()
    assert ids[-1] != ids[0]
    assert b"sensitive-reason" not in path.read_bytes()
