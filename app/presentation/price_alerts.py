"""严格同款比价及账号内到价通知。"""
import asyncio

from fastapi import HTTPException, Request, Response
from pydantic import ConfigDict, Field

from app.application.price_watch import catalog_skus, check_prices, equivalent_keys, live_prices
from app.infrastructure.local_accounts import ACCOUNT_PREFIX
from app.presentation.central_catalog import OfferReference
from app.presentation.identity import identity_policy, require_buyer


class AlertWrite(OfferReference):
    model_config = ConfigDict(extra="forbid", strict=True)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    target_minor: int = Field(gt=0, le=99999999999)


def register_price_routes(api, get_repo, get_store):
    @api.get("/commerce/catalog/equivalents")
    async def equivalents(request: Request, buyer_id: str, product_id: str, sku_id: str):
        await require_buyer(request, buyer_id)
        repo = get_repo()
        catalog = catalog_skus(repo)
        key = (product_id, sku_id)
        if key not in catalog:
            raise HTTPException(404, "未找到该规格")
        keys = equivalent_keys(repo, *catalog[key])
        if len(keys) < 2:
            return {"items": [], "status": "no_match"}
        prices = await live_prices(get_store(), keys)
        if key not in prices:
            return {"items": [], "status": "unverified"}
        items = []
        for other, quote in prices.items():
            if quote["currency"] != prices[key]["currency"]:
                continue
            product, sku = catalog[other]
            items.append({"product_id": product.product_id, "sku_id": sku.sku_id, "spec": sku.spec,
                          "title": product.title, "merchant": product.merchant_name,
                          "currency": quote["currency"], "unit_price_minor": quote["unit_price_minor"],
                          "current": key == other})
        return {"items": sorted(items, key=lambda row: row["unit_price_minor"]), "status": "checked"}

    async def owner(request, buyer_id):
        buyer = await require_buyer(request, buyer_id)
        if not buyer.startswith(ACCOUNT_PREFIX) and identity_policy(request).mode != "hmac":
            raise HTTPException(403, "登录后可设置降价提醒")
        alerts = getattr(api.state, "price_alerts", None)
        if alerts is None:
            raise HTTPException(503, "提醒服务未启用")
        return buyer, alerts

    @api.get("/commerce/price-alerts")
    async def inbox(request: Request, response: Response, buyer_id: str):
        buyer, alerts = await owner(request, buyer_id)
        response.headers["Cache-Control"] = "no-store"
        return {"items": await asyncio.to_thread(alerts.items, buyer)}

    @api.post("/commerce/price-alerts/check")
    async def check(request: Request, buyer_id: str):
        buyer, alerts = await owner(request, buyer_id)
        skipped = await check_prices(alerts, get_repo(), get_store(), buyer)
        return {"items": await asyncio.to_thread(alerts.items, buyer), "skipped": skipped}

    @api.put("/commerce/price-alerts")
    async def save(body: AlertWrite, request: Request, buyer_id: str):
        buyer, alerts = await owner(request, buyer_id)
        key = (body.product_id, body.sku_id)
        item = catalog_skus(get_repo()).get(key)
        if not item:
            raise HTTPException(404, "未找到该规格")
        quote = (await live_prices(get_store(), [key])).get(key)
        if not quote or quote["currency"] != body.currency:
            raise HTTPException(409, "暂无同币种有货报价，请刷新后重试")
        await asyncio.to_thread(alerts.save, buyer, *item, body.currency, body.target_minor, quote["unit_price_minor"])
        return {"items": await asyncio.to_thread(alerts.items, buyer)}

    @api.delete("/commerce/price-alerts/{key}")
    async def cancel(key: str, request: Request, buyer_id: str):
        buyer, alerts = await owner(request, buyer_id)
        await asyncio.to_thread(alerts.delete, buyer, key)
        return {"items": await asyncio.to_thread(alerts.items, buyer)}
