"""按来源商品和规格核验单次报价。未核实的规格不参与价格和库存判断。"""
from app.domain.catalog.money import SUPPORTED_CURRENCIES


def verified_offers(rows, expected):
    result, seen = {}, set()
    malformed = False
    for row in rows:
        if not isinstance(row, dict):
            malformed = True
            continue
        key = (row.get("product_id"), row.get("sku_id"))
        if not all(isinstance(part, str) for part in key) or key not in expected:
            continue
        if key in seen:
            result.pop(key, None)
            malformed = True
            continue
        seen.add(key)
        if row.get("available") is False:
            if row.get("reason") in (None, "ITEM_UNAVAILABLE", "ITEM_OFF_SHELF"):
                result[key] = row
            continue
        price, stock = row.get("unit_price_minor"), row.get("stock")
        if (row.get("available") is True and type(price) is int and price > 0
                and row.get("currency") in SUPPORTED_CURRENCIES and type(stock) is int and stock >= 0):
            result[key] = row
        else:
            malformed = True
    return result, malformed
