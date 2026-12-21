"""用相同合成目录测量真实 discover_extensions 函数，模拟已启用组件，不执行外部工具。"""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.application.extension_service import ExtensionService
from app.application.tools.extension_tools import build_extension_tools
from app.infrastructure.context import CommerceContext, CommerceContextSnapshot
from app.infrastructure.extension_store import ExtensionStore

CASES = [
    ("寄到德国多少钱", "shipping_quote"), ("预计运费", "shipping_quote"),
    ("shipping_quote", "shipping_quote"), ("物流", "shipping_quote"),
    ("美元换欧元", "convert_currency"), ("汇率", "convert_currency"),
    ("convert_currency", "convert_currency"), ("currency", "convert_currency"),
    ("查看购物车", None), ("取消订单", None),
]


async def benchmark():
    with TemporaryDirectory() as folder:
        service = ExtensionService(ExtensionStore(Path(folder) / "test.db"), None)
        connector = {"id": "demo-123", "version": "1", "parent_id": "demo", "grant_revision": 1,
                     "manifest": {"name": "跨境报价", "description": "教学静态报价", "tags": ["物流", "汇率"]}}
        tools = [{"name": name, "description": desc, "inputSchema": {"type": "object", "properties": {
            "value": {"type": "integer", "description": "示例" * 180}}}}
            for name, desc in [("shipping_quote", "查询运费"), ("convert_currency", "换算金额"), ("removed", "已撤权")]]
        binding = {"tools": tools, "approved": [t["name"] for t in tools],
                   "permitted_tools": ["shipping_quote", "convert_currency"], "status": "connected"}
        discover = next(t for t in build_extension_tools(service, None, None, None, None) if t.name == "discover_extensions")
        token = CommerceContext.set(CommerceContextSnapshot("test", "synthetic", "CN", "CNY"))
        rows = []
        try:
            with patch.object(service.store, "active_components",
                              side_effect=lambda buyer, kind: [connector] if kind == "connector" else []), \
                    patch.object(service, "connector_binding", return_value=binding):
                for query, expected in CASES + [("", None)]:
                    text = (await discover.call(query=query)).content[0].text
                    names = [t["name"] for c in json.loads(text)["connectors"] for t in c["tools"]]
                    rows.append({"query": query, "expected": expected, "found": names, "bytes": len(text.encode())})
        finally:
            CommerceContext.reset(token)
        return {"fixture_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                "discovery_sha256": sha256(Path("app/application/tools/extension_tools.py").read_bytes()).hexdigest(),
                "positive_top1": sum(r["found"][:1] == [r["expected"]] for r in rows[:8]),
                "negatives_empty": sum(not r["found"] for r in rows[8:10]),
                "revoked_visible": "removed" in rows[-1]["found"], "unfiltered_bytes": rows[-1]["bytes"], "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = asyncio.run(benchmark())
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print({k: v for k, v in report.items() if k != "rows"})
