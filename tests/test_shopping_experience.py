"""两个独立设备、隔离的账号数据库和可变交易报价。"""
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.application.price_watch import check_prices
from app.domain.catalog.money import Money
from app.domain.catalog.product import Product
from app.domain.catalog.sku import Sku
from app.infrastructure.buyer_favorites import BuyerFavoriteStore
from app.infrastructure.identity import IdentityPolicy
from app.infrastructure.local_accounts import LocalAccounts, COOKIE
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.price_alerts import PriceAlerts
from app.presentation.accounts import register_account_routes
from app.presentation.favorites import register_favorite_routes
from app.presentation.price_alerts import register_price_routes


class Quotes:
    remote = True
    stock = 2
    currency = "CNY"
    price = 20000
    duplicate = False
    peer_currency = None

    async def get_offers(self, keys):
        rows = [dict(key, available=True, stock=self.stock,
                     currency=(self.peer_currency or self.currency) if key["product_id"] == "P2" else self.currency,
                     unit_price_minor=self.price if key["product_id"] == "P1" else 12000) for key in keys]
        return rows * (2 if self.duplicate else 1)


def item(pid, spec="黑色", group="abc"):
    return Product(pid, "背包", "测试", "旅行装备", "CN", "背包", canonical_product_id=group,
                   skus=[Sku(pid+"-S1", spec, Money.of(1, "CNY"), 1)])


@pytest.fixture
def shop(tmp_path):
    api = FastAPI()
    api.state.identity_policy = IdentityPolicy(mode="local")
    api.state.accounts = LocalAccounts(tmp_path / "accounts.db")
    api.state.price_alerts = PriceAlerts(tmp_path / "alerts.db")
    api.state.repo = InMemoryProductRepository([item("P1"), item("P2"), item("P3", "蓝色"), item("P4", group="")])
    api.state.store = Quotes()
    register_account_routes(api)
    register_favorite_routes(api, lambda: BuyerFavoriteStore(tmp_path / "favorites.db"))
    register_price_routes(api, lambda: api.state.repo, lambda: api.state.store)
    return api


def device(api, name="合成买家", action="register"):
    client = TestClient(api, headers={"X-Globex-Account": "1"})
    res = client.post("/commerce/account/"+action, json={"username": name, "password": "synthetic-password"})
    assert res.status_code == 200, res.text
    assert "httponly" in res.headers["set-cookie"].lower()
    client.params = {"buyer_id": res.json()["account"]["buyer_id"]}
    return client


def test_login_sync_logout_and_guest_separation(shop):
    first = device(shop)
    buyer = first.params["buyer_id"]
    assert buyer.startswith("acct_")
    other = device(shop, "其他买家")
    second = device(shop, action="login")
    assert second.params == first.params and first.cookies[COOKIE] != second.cookies[COOKIE]
    assert TestClient(shop).get("/commerce/favorites", params=first.params).status_code == 401
    assert other.get("/commerce/favorites", params=first.params).status_code == 403
    product = {"product_id": "P1"}
    assert first.put("/commerce/favorites/P1", json={"product": product}).is_success
    assert second.get("/commerce/favorites").json()["products"] == [product]
    assert other.get("/commerce/favorites").json()["products"] == []
    first.headers.pop("X-Globex-Account")
    assert first.delete("/commerce/favorites/P1").status_code == 403
    token = first.cookies[COOKIE]
    first.post("/commerce/account/logout", headers={"X-Globex-Account": "1"})
    assert shop.state.accounts.lookup(token) is None
    assert first.get("/commerce/favorites").status_code == 401
    assert second.get("/commerce/favorites").is_success
    shop.state.identity_policy = IdentityPolicy(mode="demo")
    guest = TestClient(shop)
    assert guest.get("/commerce/favorites", params=first.params).status_code == 401
    assert guest.get("/commerce/favorites?buyer_id=pao-coder").json()["products"] == []
    assert guest.get("/commerce/price-alerts?buyer_id=pao-coder").status_code == 403


def test_invalid_login_and_session_expiry(shop):
    client = device(shop)
    for action in ("register", "login"):
        res = client.post("/commerce/account/"+action, json={"username":"合成买家", "password":"incorrect-password"})
        assert res.status_code == 400 and "incorrect-password" not in res.text
    shop.state.accounts.revoke(client.cookies[COOKIE])
    assert client.get("/commerce/account/session").json()["account"] is None
    assert COOKIE not in client.cookies


def test_equivalent_price_excludes_other_specs_and_ambiguous_groups(shop):
    client = device(shop)
    def read():
        return client.get("/commerce/catalog/equivalents", params={"product_id": "P1", "sku_id": "P1-S1"}).json()["items"]
    assert [row["product_id"] for row in read()] == ["P2", "P1"]
    shop.state.store.peer_currency = "USD"
    assert [row["product_id"] for row in read()] == ["P1"]
    shop.state.store.peer_currency = None
    shop.state.store.duplicate = True
    assert read() == []
    shop.state.store.duplicate = False
    shop.state.repo = InMemoryProductRepository([item("P1"), item("P2"), replace(item("P3"), category="音频")])
    assert read() == []
    p = item("P1")
    p.skus.append(replace(p.skus[0], sku_id="P1-S2"))
    shop.state.repo = InMemoryProductRepository([p, item("P2")])
    assert read() == []


async def test_price_notifications_are_one_shot_and_owner_bound(shop):
    first = device(shop)
    second = device(shop, action="login")
    other = device(shop, "其他买家")
    path = "/commerce/price-alerts"
    body = dict(product_id="P1", sku_id="P1-S1", target_minor=15000, currency="CNY")
    assert first.put(path, json=dict(body, target_minor=True)).status_code == 422
    assert first.put(path, json=dict(body, currency="USD")).status_code == 409
    alert = first.put(path, json=body).json()["items"][0]
    assert alert["reached_at"] is None
    assert other.delete(path+"/"+alert["id"]).json()["items"] == []
    store = shop.state.store
    store.price = 15000
    for field, invalid in [("stock", 0), ("currency", "USD"), ("duplicate", True)]:
        original = getattr(store, field)
        setattr(store, field, invalid)
        result = second.post(path+"/check").json()
        assert result["skipped"] == 1 and result["items"][0]["reached_at"] is None
        setattr(store, field, original)
    await check_prices(shop.state.price_alerts, shop.state.repo, store)
    assert second.get(path).json()["items"][0]["reached_minor"] == 15000
    store.price = 14000
    assert first.put(path, json=body).json()["items"][0]["reached_minor"] == 15000
    changed = second.put(path, json=dict(body, target_minor=13000)).json()["items"][0]
    shop.state.price_alerts.mark([(alert["id"], 11000)])
    assert first.get(path).json()["items"][0]["reached_at"] is None
    assert first.delete(path+"/"+changed["id"]).json()["items"] == []
