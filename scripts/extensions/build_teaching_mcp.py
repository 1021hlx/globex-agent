"""只打包仓库内固定来源，生成供扩展中心导入的离线教学 MCP。"""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import zipfile

from app.domain.extensions import ExtensionManifest, content_hash
from app.infrastructure.extension_import import inspect_extension_zip

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ExtensionManifest(
    kind="connector", name="跨境报价教学版", description="静态物流运费、税费和汇率换算，不提供实时价格或时效。",
    tags=["物流", "运费", "汇率", "换汇"], transport="stdio", entrypoint="server.py",
)


def package():
    files = {
        "globex-extension.json": MANIFEST.model_dump_json().encode(),
        "server.py": Path(__file__).with_name("teaching_quotes.py").read_bytes(),
        "app/__init__.py": b"",
        "app/domain/__init__.py": b"",
        "app/domain/shipping/__init__.py": b"",
        "app/domain/catalog/__init__.py": b"",
    }
    for name in ("catalog/money.py", "catalog/exchange_rate.py", "shipping/tariff_schedule.py"):
        key = "app/domain/" + name
        files[key] = (ROOT / key).read_bytes()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, value in files.items():
            archive.writestr(zipfile.ZipInfo(name), value)
    payload = buffer.getvalue()
    inspect_extension_zip(payload)
    return payload


def policy():
    return {"stdio:" + content_hash(MANIFEST.model_dump(mode="json")): ["shipping_quote", "convert_currency"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="新建的输出目录，不会改写运行配置")
    folder = parser.parse_args().output
    payload = package()
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "teaching-quotes.zip").write_bytes(payload)
    (folder / "connector-policies.example.json").write_text(json.dumps(policy(), indent=2), encoding="utf-8")
    print("teaching-quotes.zip SHA256", sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
