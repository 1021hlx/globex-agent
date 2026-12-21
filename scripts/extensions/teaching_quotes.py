"""教学版跨境报价 MCP。只依赖标准库和包内三个领域模块，不读取宿主配置。"""
from __future__ import annotations

import json
from pathlib import Path
import sys

# 沙箱以 python -I 启动，显式加载只读包内的领域代码。
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.domain.catalog.exchange_rate import ExchangeRateTable
from app.domain.catalog.money import Money, SUPPORTED_CURRENCIES
from app.domain.shipping.tariff_schedule import TariffSchedule

RATES = ExchangeRateTable()
SHIPPING = TariffSchedule(RATES)
CURRENCY = {"type": "string", "enum": list(SUPPORTED_CURRENCIES)}
AMOUNT = {"type": "integer", "minimum": 0, "maximum": 10**10,
          "description": "最小单位整数，教学版所有币种含 JPY 均为主单位乘 100"}
DESTINATIONS = SHIPPING.supported_destinations()


def tool(name, description, **fields):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": fields, "required": list(fields), "additionalProperties": False,
    }}


TOOLS = [
    tool("convert_currency", "按教学静态汇率换算金额，非实时牌价。", amount_minor=AMOUNT,
         from_currency=CURRENCY, to_currency=CURRENCY),
    tool("shipping_quote", "按教学规则估算运费、税费和到手价。小计已含数量，德国用 EU。"
         "不提供物流跟踪或到货日期，不叠加商品卡 landed_price。",
         subtotal_minor=AMOUNT, currency=CURRENCY, target_currency=CURRENCY,
         ship_to={"type": "string", "enum": DESTINATIONS},
         quantity={"type": "integer", "minimum": 1, "maximum": 1000},
         category={"type": "string", "minLength": 1, "maxLength": 60, "description": "商品目录品类"}),
]


def quote(name, args):
    # 独立客户端也必须满足目录约束，禁止将完整地址、凭据等额外字段带入。
    spec = next(t["inputSchema"] for t in TOOLS if t["name"] == name)
    if not isinstance(args, dict) or set(args) != set(spec["required"]):
        raise ValueError
    for key, field in spec["properties"].items():
        value = args[key]
        if field["type"] == "integer":
            if type(value) is not int or not field["minimum"] <= value <= field["maximum"]:
                raise ValueError
        elif not isinstance(value, str) or not value.strip() or len(value) > field.get("maxLength", 60):
            raise ValueError
        if "enum" in field and value not in field["enum"]:
            raise ValueError
    result = {"source": "globex_teaching_static", "live": False, "minor_per_major": 100}
    if name == "convert_currency":
        base, target = args["from_currency"], args["to_currency"]
        money = RATES.convert(Money.of(args["amount_minor"], base), target)
        return {**result, "from_currency": base, "currency": target, "rate": RATES.rate(base, target),
                "amount_minor": money.amount_in_minor_units, "amount_major": money.to_major_units()}
    price = SHIPPING.quote(Money.of(args["subtotal_minor"], args["currency"]), args["category"],
                           args["ship_to"], args["quantity"], args["target_currency"])
    return {**result, **price.to_dict(), "landed_total_minor": price.landed_total().amount_in_minor_units,
            "delivery_days": None}


def handle(request):
    method = request.get("method")
    params = request.get("params", {})
    if method == "initialize":
        return {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                "serverInfo": {"name": "globex-teaching-quotes", "version": "1.0.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        try:
            text = json.dumps(quote(params["name"], params["arguments"]), ensure_ascii=False)
        except (ValueError, KeyError, TypeError, StopIteration):
            return {"isError": True, "content": [{"type": "text", "text": "工具或参数不受支持，请核对教学目录"}]}
        return {"isError": False, "content": [{"type": "text", "text": text}]}
    raise LookupError


def main():
    for line in sys.stdin.buffer:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                raise ValueError
            if "id" not in request:
                continue
            reply["id"] = request["id"]
            reply["result"] = handle(request)
        except (ValueError, TypeError, KeyError, AttributeError):
            reply["error"] = {"code": -32602, "message": "Invalid request or parameters"}
        except LookupError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
