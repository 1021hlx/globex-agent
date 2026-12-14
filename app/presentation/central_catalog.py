"""买家商品目录及统一交易中心报价。"""
import re

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.domain.catalog.product import Product
from app.domain.order.ports.trade_store import TradeStoreError
from app.presentation.confirmations import confirmation_error
from app.presentation.identity import require_buyer


class OfferReference(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    product_id: str = Field(min_length=1, max_length=128)
    sku_id: str = Field(min_length=1, max_length=128)


class OfferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[OfferReference] = Field(min_length=1, max_length=200)


def register_offer_routes(api, get_store):
    @api.post("/commerce/offers")
    async def offers(request: Request, body: OfferRequest, buyer_id: str = Query(min_length=1)):
        await require_buyer(request, buyer_id)
        store = get_store()
        if not getattr(store, "remote", False):
            raise HTTPException(503, "统一报价服务尚未就绪")
        try:
            return {"items": await store.get_offers([item.model_dump() for item in body.items])}
        except TradeStoreError as error:
            raise confirmation_error(error) from error


def _category(product: Product) -> str:
    return product.localized_category or product.category


async def _page_quotes(store, products: list[Product]) -> dict[tuple[str, str], dict]:
    if not products or not getattr(store, "remote", False):
        return {}
    expected = {(product.product_id, sku.sku_id) for product in products for sku in product.skus}
    references = [{"product_id": product.product_id, "sku_id": sku.sku_id}
                  for product in products for sku in product.skus]
    try:
        rows = await store.get_offers(references)
    except TradeStoreError:
        return {}

    quotes = {}
    for row in rows:
        if not isinstance(row, dict):
            return {}
        product_id, sku_id = row.get("product_id"), row.get("sku_id")
        if not isinstance(product_id, str) or not isinstance(sku_id, str):
            return {}
        key = (product_id, sku_id)
        if key not in expected or key in quotes:
            return {}
        if row.get("available") is False:
            quotes[key] = {"status": "unavailable"}
            continue
        price, currency, stock = row.get("unit_price_minor"), row.get("currency"), row.get("stock")
        if (row.get("available") is not True or type(price) is not int or price <= 0 or
                not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency) or
                type(stock) is not int or stock < 0):
            return {}
        quotes[key] = {"status": "in_stock" if stock else "sold_out",
                       "unit_price_minor": price, "currency": currency, "stock": stock}
    # 缺少规格的报价回执与明确不可售是两种状态。
    return quotes if quotes.keys() == expected else {}


def _catalog_item(product: Product, quotes: dict[tuple[str, str], dict]) -> dict:
    sku_quotes = [(sku.sku_id, quotes.get((product.product_id, sku.sku_id), {"status": "pending"}))
                  for sku in product.skus]
    default_sku_id, quote = min(sku_quotes, key=lambda item: {"in_stock": 0, "sold_out": 1}.get(item[1]["status"], 2))
    return {
        "product_id": product.product_id,
        "title": product.title,
        "brand": product.brand,
        "category": _category(product),
        "origin_country": product.origin_country,
        "description": product.description,
        "highlights": [highlight.label for highlight in product.highlights],
        "ships_to": product.ships_to,
        "default_sku_id": default_sku_id,
        "skus": [{"sku_id": sku.sku_id, "spec": sku.spec} for sku in product.skus],
        "quote": quote,
    }


def _matches(product: Product, terms: list[str]) -> bool:
    if not terms:
        return True
    fields = (product.title, product.brand, product.category, _category(product), product.product_id,
              *(value for sku in product.skus for value in (sku.sku_id, sku.spec)))
    text = " ".join(fields).casefold()
    return all(term in text for term in terms)


def register_catalog_routes(api, get_repo, get_store):
    @api.get("/commerce/catalog")
    async def catalog(
        request: Request,
        response: Response,
        buyer_id: str = Query(min_length=1),
        q: str = Query(default="", max_length=100),
        category: str = Query(default="", max_length=128),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=12, ge=1, le=48),
    ):
        await require_buyer(request, buyer_id)
        entries = get_repo().catalog_entries()
        categories = sorted({_category(product) for product in entries if _category(product)})
        terms = q.casefold().split()
        selected_category = category.strip()
        matched = sorted(
            (product for product in entries
             if (not selected_category or _category(product) == selected_category) and _matches(product, terms)),
            key=lambda product: product.product_id,
        )
        offset = (page - 1) * page_size
        products = matched[offset:offset + page_size]
        quotes = await _page_quotes(get_store(), products)
        response.headers["Cache-Control"] = "no-store"
        return {"items": [_catalog_item(product, quotes) for product in products], "categories": categories,
                "total": len(matched), "page": page, "page_size": page_size}
