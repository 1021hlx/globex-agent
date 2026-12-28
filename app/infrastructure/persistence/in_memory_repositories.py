# -*- coding: utf-8 -*-
"""InMemoryProductRepository / InMemoryOrderRepository

开发态内存仓储实现。ProductRepository 由种子数据初始化；
OrderRepository 提供自增单号（GBX-XXXX 前缀，便于日志排查）。
"""
from __future__ import annotations

import itertools
from collections import defaultdict
from dataclasses import replace
from typing import Awaitable, Callable, Optional

from app.domain.catalog.ports.product_repository import ProductRepository
from app.domain.catalog.product import Product
from app.domain.catalog.money import Money
from app.domain.catalog.offers import verified_offers
from app.domain.order.ports.trade_store import TradeStoreError
from app.domain.order.order import Order
from app.domain.order.ports.order_repository import OrderRepository
from app.infrastructure.persistence.seed_products import build_seed_products


class InMemoryProductRepository(ProductRepository):
    def __init__(self, products: Optional[list[Product]] = None) -> None:
        seed = products if products is not None else build_seed_products()
        # 跨品类复用的同款号不参与自动合并，不改写原始目录。
        categories = defaultdict(set)
        for product in seed:
            if product.canonical_product_id:
                categories[product.canonical_product_id].add(product.category)
        self.conflicting_groups = frozenset(key for key, values in categories.items() if len(values) > 1)
        self._products = {p.product_id: p for p in seed}
        self._inventory_reader: Callable[[list[str]], Awaitable[dict[str, int]]] | None = None
        self._offer_reader = None

    def bind_inventory(self, reader: Callable[[list[str]], Awaitable[dict[str, int]]]) -> None:
        self._inventory_reader = reader

    def bind_offers(self, reader) -> None:
        self._offer_reader = reader
        self._inventory_reader = None

    @property
    def live_offers(self) -> bool:
        return self._offer_reader is not None

    async def _refresh_inventory(self, products: list[Product]) -> list[Product]:
        if self._offer_reader is not None and products:
            # 本次查询独占报价快照，避免并发请求覆盖彼此或污染静态目录。
            products = [replace(p, skus=[replace(s) for s in p.skus]) for p in products]
            replies = await self._offer_reader([{"product_id": p.product_id, "sku_id": sku.sku_id} for p in products for sku in p.skus])
            expected = {(p.product_id, s.sku_id) for p in products for s in p.skus}
            offers, malformed = verified_offers(replies, expected)
            if malformed and not offers:
                raise TradeStoreError("COMMERCE_INVALID_RESPONSE", "中央报价无有效回执")
            for product in products:
                for sku in product.skus:
                    offer = offers.get((product.product_id, sku.sku_id))
                    sku.quote_pending = offer is None
                    sku.offer_available = bool(offer and offer["available"])
                    sku.price = Money.of(offer["unit_price_minor"], offer["currency"]) if sku.offer_available else Money.of(0, "CNY")
                    sku.stock = offer["stock"] if sku.offer_available else 0
                    sku.item_id = offer.get("item_id", "") if sku.offer_available else ""
                    sku.offer_revision = offer.get("revision") if sku.offer_available else None
        if self._inventory_reader is not None:
            stocks = await self._inventory_reader([sku.sku_id for p in products for sku in p.skus])
            for product in products:
                for sku in product.skus:
                    sku.stock = stocks.get(sku.sku_id, 0)
        return products

    async def find_by_id(self, product_id: str) -> Optional[Product]:
        products = await self._refresh_inventory([self._products[product_id]] if product_id in self._products else [])
        return products[0] if products else None

    async def find_by_ids(self, product_ids: list[str]) -> list[Product]:
        return await self._refresh_inventory([self._products[pid] for pid in product_ids if pid in self._products])

    async def list_all(self) -> list[Product]:
        return await self._refresh_inventory(list(self._products.values()))

    def catalog_entries(self) -> tuple[Product, ...]:
        """提供目录资料，用于先筛选分页再读取报价。"""
        return tuple(self._products.values())


class InMemoryOrderRepository(OrderRepository):
    def __init__(self) -> None:
        self._orders: dict[str, Order] = {}
        self._counter = itertools.count(1)

    async def save(self, order: Order) -> None:
        self._orders[order.order_id] = order

    async def find_by_id(self, order_id: str) -> Optional[Order]:
        return self._orders.get(order_id)

    async def next_order_id(self) -> str:
        return f"GBX-{next(self._counter):06d}"
