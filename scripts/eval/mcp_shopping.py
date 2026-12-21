"""只运行从当前仓库固定源码构建的 MCP。合成买家、临时目录、真实 SDK stdio，不接受外部入口。"""
import argparse
import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.application.extension_service import ExtensionService
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.catalog.money import Money
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.infrastructure.extension_import import inspect_extension_zip
from app.infrastructure.extension_stdio import SandboxMCPClient
from app.infrastructure.extension_store import ExtensionStore
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.persistence.seed_products import _product_from_record
from scripts.extensions.build_teaching_mcp import ROOT, MANIFEST, package, policy


async def evaluate(folder, report):
    payload = package()
    _, files = inspect_extension_zip(payload)
    for name, data in files.items():
        path = folder / "package" / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
    catalog = (ROOT / "runtime/teaching/catalog-teaching.jsonl").read_bytes()
    products = [_product_from_record(json.loads(line)) for line in catalog.splitlines() if line.strip()]
    counts = len(products), sum(len(p.skus) for p in products)
    report.update(package_sha256=sha256(payload).hexdigest(), catalog_sha256=sha256(catalog).hexdigest(),
                  products=counts[0], skus=counts[1])
    if counts != (3700, 7105):
        raise ValueError("教学目录规模不符")
    search = CatalogSearchUseCase(InMemoryProductRepository(products))
    selection = await search.execute(ProductSearchSpec(normalized_query="P1004 P1023 P3080 P3082",
                                                        ship_to="EU", target_currency="EUR"))
    cards = selection["hits"]
    report["filtered_out"] = [row["product_id"] for row in selection["filtered_out"]]
    if len(cards) != 3 or report["filtered_out"] != ["P3080"]:
        raise ValueError("应筛掉缺货 P3080 并保留三件可配送商品")
    buyer = "synthetic-shopping"
    service = ExtensionService(ExtensionStore(folder / "extensions.db"), None)
    identity = service.store.save(buyer, MANIFEST, package=payload)["id"]
    (folder / "connector-policies.json").write_text(json.dumps(policy()), encoding="utf-8")
    server = StdioServerParameters(command=sys.executable, args=["-I", "-B", str(folder / "package/server.py")])
    async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
        await session.initialize()

        @asynccontextmanager
        async def local_transport(manifest, binding):
            yield SandboxMCPClient(session)

        # 只替换 Docker 传输，保留应用层和网关的授权、目录与参数校验。
        with patch.object(service.connectors, "connection", local_transport):
            scope = buyer, identity, 1, "main"
            binding = await service.check_connector(*scope)
            service.approve_connector(*scope, binding["revision"], binding["catalog_hash"],
                                      ["shipping_quote", "convert_currency"])

            async def call(tool, **args):
                reply = await service.invoke_connector(*scope, tool, args)
                if reply["is_error"] or reply["truncated"] or reply["authority"] != "untrusted_connector_output":
                    raise ValueError("连接器响应异常")
                value = json.loads(reply["text"])
                if value["live"] is not False:
                    raise ValueError("必须明确标为教学估算")
                return value

            for card in cards:
                amount = Money.from_major_units(card["source_price_major"], card["source_currency"])
                fx = await call("convert_currency", amount_minor=amount.amount_in_minor_units,
                                from_currency=amount.currency, to_currency="EUR")
                price = await call("shipping_quote", subtotal_minor=amount.amount_in_minor_units,
                                   currency=amount.currency, target_currency="EUR", ship_to="EU",
                                   quantity=1, category=card["category"])
                # 金额均从原币独立计算，绝不二次叠加商品卡的运费。
                if (fx["amount_major"] != card["price_major"] or price["delivery_days"] is not None
                        or any(price[k] != v for k, v in card["landed_price"].items())):
                    raise ValueError("MCP 结果与商品卡不一致")
                report["quotes"].append({"sku": card["default_sku_id"], "price": price,
                                         "within_200_eur": price["landed_total_minor"] <= 20000})
            report["calls"] = service.connector_calls(*scope)["calls"]
            if len(report["calls"]) != 6 or not all(c["status"] == "success" for c in report["calls"]):
                raise ValueError("调用记录不完整")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = {"status": "failed", "transport": "sdk_stdio", "docker": False, "model": False, "quotes": []}
    with args.output.open("x", encoding="utf-8") as stream:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                asyncio.run(asyncio.wait_for(evaluate(Path(tmp), report), timeout=60))
            report["status"] = "passed"
        except Exception as exc:
            report["error_type"] = type(exc).__name__
            raise
        finally:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    print(report["status"], len(report["quotes"]), "quotes")


if __name__ == "__main__":
    main()
