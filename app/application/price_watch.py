"""按目录身份匹配规格，交易中心是唯一价格来源。"""
import asyncio
import logging

from app.domain.catalog.offers import verified_offers
from app.domain.order.ports.trade_store import TradeStoreError


def catalog_skus(repo):
    return {(p.product_id, s.sku_id): (p, s) for p in repo.catalog_entries() for s in p.skus}


def equivalent_keys(repo, product, sku):
    group = product.canonical_product_id
    if not group.strip() or not sku.spec.strip() or group in repo.conflicting_groups:
        return []
    keys = []
    for other in repo.catalog_entries():
        if (other.canonical_product_id != group or other.category != product.category
                or other.brand != product.brand):
            continue
        matches = [s for s in other.skus if s.spec.strip() == sku.spec.strip()]
        if len(matches) == 1:
            keys.append((other.product_id, matches[0].sku_id))
    return keys if (product.product_id, sku.sku_id) in keys else []


async def live_prices(store, keys):
    result = {}
    if getattr(store, "remote", False):
        for start in range(0, len(keys), 200):
            batch = keys[start:start+200]
            try:
                rows = await store.get_offers([{"product_id": p, "sku_id": s} for p, s in batch])
            except TradeStoreError:
                continue
            offers, _ = verified_offers(rows, set(batch))
            result.update({key: row for key, row in offers.items() if row["available"] and row["stock"] > 0})
    return result


async def check_prices(alerts, repo, store, buyer=None):
    items = [row for row in await asyncio.to_thread(alerts.items, buyer) if row["reached_at"] is None]
    if not items:
        return 0
    catalog = catalog_skus(repo)
    valid = {}
    for row in items:
        key = (row["product_id"], row["sku_id"])
        if key in catalog and catalog[key][1].spec == row["spec"]:
            valid.setdefault(key, []).append(row)
    prices = await live_prices(store, list(valid))
    events = []
    checked = 0
    for key, quote in prices.items():
        for row in valid[key]:
            if quote["currency"] == row["currency"]:
                checked += 1
                if quote["unit_price_minor"] <= row["target_minor"]:
                    events.append((row["id"], quote["unit_price_minor"]))
    if events:
        await asyncio.to_thread(alerts.mark, events)
    return len(items) - checked


async def monitor_prices(alerts, repo, store):
    while True:
        try:
            await check_prices(alerts, repo, store)
        except Exception as error:
            logging.getLogger(__name__).warning("价格监测失败，下轮重试 (%s)", type(error).__name__)
        await asyncio.sleep(300)
