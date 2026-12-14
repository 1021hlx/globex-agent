from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.domain.catalog.money import Money
from app.domain.catalog.product import Product
from app.domain.catalog.sku import Sku
from app.domain.order.ports.trade_store import TradeStoreError
from app.infrastructure.identity import IdentityPolicy
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.presentation.central_catalog import register_catalog_routes


def product(number, title, category, *specs):
    return Product(
        number, title, "Globex", category, "CN", "测试目录商品",
        skus=[Sku(f"{number}-S{index}", spec, Money.of(99900, "CNY"), 99)
              for index, spec in enumerate(specs, 1)],
    )


@pytest.fixture
def catalog():
    repo = InMemoryProductRepository([
        product("P103", "便携耳机", "数码", "白色"),
        product("P102", "随行杯", "旅行", "蓝色", "黑色"),
        product("P101", "保温杯", "旅行", "银色"),
    ])
    calls = []

    async def offers(items):
        calls.append([item["sku_id"] for item in items])
        prices_and_stock = {"P101-S1": (12900, 0), "P102-S2": (8900, 8)}
        rows = []
        for item in items:
            result = prices_and_stock.get(item["sku_id"])
            rows.append({**item, "available": False} if result is None else {
                **item, "available": True, "unit_price_minor": result[0], "currency": "CNY", "stock": result[1],
            })
        return rows

    store = SimpleNamespace(remote=True, get_offers=offers)
    api = FastAPI()
    register_catalog_routes(api, lambda: repo, lambda: store)
    return api, store, calls


async def request(api, **params):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://test") as client:
        return await client.get("/commerce/catalog", params={"buyer_id": "catalog-test", **params})


@pytest.mark.asyncio
async def test_catalog_paginates_before_quoting_and_uses_live_sku(catalog):
    api, _, calls = catalog
    response = await request(api, category="旅行", page=2, page_size=1)
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert data["categories"] == ["数码", "旅行"]
    [item] = data["items"]
    assert (item["product_id"], item["default_sku_id"]) == ("P102", "P102-S2")
    assert item["quote"] == {"status": "in_stock", "unit_price_minor": 8900, "currency": "CNY", "stock": 8}
    assert calls == [["P102-S1", "P102-S2"]]


@pytest.mark.asyncio
async def test_catalog_combines_filters_and_keeps_sold_out_and_unlisted_products(catalog):
    api, _, calls = catalog
    response = await request(api, q=" GLOBEX 杯 p101-s1 ", category="旅行")
    [item] = response.json()["items"]
    assert item["quote"] == {"status": "sold_out", "unit_price_minor": 12900, "currency": "CNY", "stock": 0}
    response = await request(api, q="耳机")
    [item] = response.json()["items"]
    assert item["quote"] == {"status": "unavailable"}
    response = await request(api, q="耳机", category="旅行")
    assert response.json()["items"] == []
    assert calls == [["P101-S1"], ["P103-S1"]]


@pytest.mark.asyncio
async def test_catalog_quote_failure_keeps_metadata_without_seed_price_or_stock(catalog):
    api, store, _ = catalog

    async def unavailable(_):
        raise TradeStoreError("OFFERS_OFFLINE", "交易服务暂不可用")

    store.get_offers = unavailable
    response = await request(api, q="保温杯")
    assert response.status_code == 200
    [item] = response.json()["items"]
    assert item["title"] == "保温杯"
    assert item["quote"] == {"status": "pending"}
    assert item["skus"] == [{"sku_id": "P101-S1", "spec": "银色"}]


@pytest.mark.asyncio
async def test_catalog_checks_buyer_identity_before_loading_quotes(catalog):
    api, _, calls = catalog
    api.state.identity_policy = IdentityPolicy(mode="hmac", secret="test-only-catalog-signing-secret")
    response = await request(api)
    assert response.status_code == 401
    assert calls == []
