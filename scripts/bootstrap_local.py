"""初始化独立开发环境；演示数据和完整教学数据使用独立模式。"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile


SCHEMA = "globex.local-runtime/1"
TEACHING_VERSION = "globex-teaching-v1"
TEACHING_PRODUCT_COUNT = 3700
TEACHING_SKU_COUNT = 7105
TOKEN_NAMES = (
    "COMMERCE_BUYER_TOKEN", "COMMERCE_MERCHANT_TOKEN",
    "KNOWLEDGE_BUYER_TOKEN", "KNOWLEDGE_SELLER_TOKEN", "KNOWLEDGE_ADMIN_TOKEN",
)


def _runtime(project: Path, runtime_dir: Path | None) -> Path:
    path = (runtime_dir or project / "runtime/local").expanduser().absolute()
    if path.is_symlink() or path.parent.is_symlink():
        raise RuntimeError("本地运行目录不能是符号链接，请选择新的独立目录。")
    return path.resolve()


def _teaching_root(project: Path, runtime_dir: Path | None) -> Path:
    root = _runtime(project, runtime_dir or project / "runtime/teaching")
    legacy = (project / "runtime/local").resolve()
    if root.is_relative_to(legacy) or legacy.is_relative_to(root):
        raise RuntimeError("完整教学模式须使用独立目录，避免接管现有演示环境。")
    return root


def _windows_teaching_config_permissions(path: Path, *, restrict: bool = False) -> None:
    # Windows 文件的私有权限由 DACL 表示，stat() 的 POSIX 位无法验证它。
    import ntsecuritycon
    import win32api
    import win32con
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    filename = str(path)
    object_type = win32security.SE_FILE_OBJECT
    flags = win32security.DACL_SECURITY_INFORMATION
    if restrict:
        dacl = win32security.ACL()
        dacl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, user)
        win32security.SetNamedSecurityInfo(
            filename, object_type, flags | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, dacl, None,
        )
        return
    descriptor = win32security.GetNamedSecurityInfo(filename, object_type, flags)
    dacl = descriptor.GetSecurityDescriptorDacl()
    if dacl is not None and dacl.GetAceCount() == 1:
        (ace_type, _), _, sid = dacl.GetAce(0)
        if ace_type == win32security.ACCESS_ALLOWED_ACE_TYPE and sid == user:
            return
    raise RuntimeError('教学运行配置必须仅授权给当前 Windows 用户。')


def _read_config(path: Path, *, teaching: bool = False) -> dict:
    if path.is_symlink():
        raise RuntimeError("本地配置不能是符号链接。")
    try:
        if teaching and path.is_file():
            if os.name == "nt":
                _windows_teaching_config_permissions(path)
            elif path.stat().st_mode & 0o077:
                raise RuntimeError("教学运行配置必须为私有权限 600。")
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("本地配置不存在或损坏，请先运行 python scripts/dev.py init；已有目录不会被覆盖。") from None
    if (not isinstance(value, dict) or value.get("schema") != SCHEMA
            or value.get("mode") not in {"demo", "empty", "teaching"}
            or type(value.get("catalog_count")) is not int
            or not isinstance(value.get("environment"), dict)
            or any(not isinstance(k, str) or not isinstance(v, str) for k, v in value["environment"].items())):
        raise RuntimeError("本地配置格式无效；请保留原文件排查，不要覆盖已有业务数据。")
    env = value["environment"]
    if any(not env.get(key) for key in TOKEN_NAMES) or len({env[key] for key in TOKEN_NAMES}) != len(TOKEN_NAMES):
        raise RuntimeError("本地服务身份配置无效，需要五个不同的非空令牌。")
    return value


def load_environment(project: Path, *, runtime_dir: Path | None = None, teaching: bool = False) -> dict[str, str]:
    """仅供启动器内部使用；返回值含服务令牌，不可输出到日志。"""
    root = _teaching_root(project, runtime_dir) if teaching else _runtime(project, runtime_dir)
    config = _read_config(root / "config.json", teaching=teaching)
    if (config["mode"] == "teaching") != teaching:
        raise RuntimeError("运行目录与教学模式不匹配，请检查 --teaching、--demo 和 --runtime-dir。")
    return dict(config["environment"])


def _catalog_bytes(records: list[dict]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in records).encode('utf-8')


def _teaching_records() -> list[dict]:
    """只读取版本化包内教学目录，不接触作者 data/、数据库或环境文件。"""
    from commerce.resources import resource_root
    catalog = resource_root() / 'data/catalog-v3.jsonl'
    try:
        records = [json.loads(line) for line in catalog.read_text(encoding='utf-8').splitlines() if line.strip()]
    except (OSError, ValueError):
        raise RuntimeError('完整教学商品包缺失或损坏，请恢复同一发行版本。') from None
    if any(not isinstance(row, dict) or not isinstance(row.get('skus'), list) for row in records):
        raise RuntimeError('完整教学商品包结构无效，未初始化。')
    if (len(records) != TEACHING_PRODUCT_COUNT
            or sum(len(row.get('skus', [])) for row in records) != TEACHING_SKU_COUNT):
        raise RuntimeError('完整教学商品包数量不匹配；请恢复本版本 vendor/wheels 并重新安装，不会创建部分数据。')
    product_ids, sku_ids = set(), set()
    for row in records:
        product_id = row.get('product_id')
        if not isinstance(product_id, str) or not product_id or product_id in product_ids:
            raise RuntimeError('教学目录含无效或重复商品身份，未初始化。')
        product_ids.add(product_id)
        row['data_provenance'] = 'synthetic-local-teaching'
        for sku in row['skus']:
            sku_id = sku.get('sku_id')
            try:
                price = Decimal(str(sku['price_major']))
                valid_price = price.is_finite() and price > 0 and price * 100 == (price * 100).to_integral_value()
            except (KeyError, ArithmeticError, ValueError):
                valid_price = False
            if (not isinstance(sku_id, str) or not sku_id or sku_id in sku_ids
                    or type(sku.get('stock')) is not int or sku['stock'] < 0
                    or not isinstance(sku.get('currency'), str)
                    or re.fullmatch('[A-Z]{3}', sku['currency']) is None or not valid_price):
                raise RuntimeError('教学目录含无效或重复 SKU、价格、币种或库存，未初始化。')
            sku_ids.add(sku_id)
    return records


def _teaching_manifest(project: Path, records: list[dict]) -> dict:
    from commerce.resources import resource_root
    from scripts.teaching_knowledge import knowledge_manifest
    return {
        'version': TEACHING_VERSION,
        'catalog_count': len(records),
        'sku_count': sum(len(row['skus']) for row in records),
        'catalog_source_sha256': hashlib.sha256((resource_root() / 'data/catalog-v3.jsonl').read_bytes()).hexdigest(),
        'catalog_sha256': hashlib.sha256(_catalog_bytes(records)).hexdigest(),
        'source_platforms': sorted({row['source_platform'] for row in records}),
        'currencies': sorted({sku['currency'] for row in records for sku in row['skus']}),
        'knowledge': knowledge_manifest(project),
    }


def _validate_teaching_runtime(project: Path, root: Path, config: dict) -> None:
    """发行资料与只读目录可校验；交易库存等可变业务状态绝不重新播种。"""
    for name in ('teaching-manifest.json', 'catalog-teaching.jsonl', 'commerce.sqlite3',
                 'knowledge.sqlite3', 'globex', 'globex/qdrant', 'reports', 'logs'):
        path = root / name
        if path.resolve() != path:
            raise RuntimeError('完整教学资产不能指向其它工作区，请检查教学目录。')
    expected_paths = {
        'COMMERCE_DB_PATH': root / 'commerce.sqlite3',
        'KNOWLEDGE_DB_PATH': root / 'knowledge.sqlite3',
        'GLOBEX_CATALOG_PATH': root / 'catalog-teaching.jsonl',
        'COMMERCE_CATALOG_PATH': root / 'catalog-teaching.jsonl',
        'DATA_DIR': root / 'globex',
    }
    if any(config['environment'].get(key) != str(path) for key, path in expected_paths.items()):
        raise RuntimeError('完整教学配置指向了运行目录外的数据；请保留原库并检查配置，不会接管其它工作区。')
    expected = _teaching_manifest(project, _teaching_records())
    try:
        manifest = json.loads((root / 'teaching-manifest.json').read_text(encoding='utf-8'))
        catalog_hash = hashlib.sha256((root / 'catalog-teaching.jsonl').read_bytes()).hexdigest()
    except (OSError, ValueError):
        raise RuntimeError('完整教学数据清单或商品目录缺失；请保留原运行目录，选择新目录初始化。') from None
    if (manifest != expected or catalog_hash != manifest.get('catalog_sha256')
            or config['catalog_count'] != expected['catalog_count']):
        raise RuntimeError('完整教学数据版本或校验和不匹配；不会覆盖原库，请选择新目录初始化或显式迁移。')
    if any(not (root / name).is_file() for name in ('commerce.sqlite3', 'knowledge.sqlite3')):
        raise RuntimeError('完整教学数据库缺失；不会自动覆盖或重新播种，请保留原目录排查。')


def validate_teaching_runtime(project: Path, runtime_dir: Path | None = None) -> dict:
    """只读核验完整教学资产，正常交易产生的库存、订单和新增资料不参与指纹。"""
    root = _teaching_root(project, runtime_dir)
    config = _read_config(root / 'config.json', teaching=True)
    if config['mode'] != 'teaching':
        raise RuntimeError('此运行目录不是完整教学模式；请使用 --teaching init 并选择新的运行目录。')
    _validate_teaching_runtime(project, root, config)
    manifest = json.loads((root / 'teaching-manifest.json').read_text(encoding='utf-8'))
    try:
        with closing(sqlite3.connect((root / 'commerce.sqlite3').as_uri() + '?mode=ro', uri=True)) as db:
            counts = db.execute("""
                SELECT count(*), count(DISTINCT json_extract(data_json, '$.sourceId'))
                FROM merchant_products
                WHERE tenant_id = 'workspace-main' AND substr(id, 1, 9) = 'teaching-'
            """).fetchone()
        if counts != (manifest['sku_count'], manifest['catalog_count']):
            raise RuntimeError('中央教学商品数量不完整；请保留业务库排查，不会自动重置库存或订单。')
    except sqlite3.Error:
        raise RuntimeError('中央教学数据库无法只读校验；请保留业务库排查。') from None
    from scripts.teaching_knowledge import validate_teaching_knowledge
    validate_teaching_knowledge(root / 'knowledge.sqlite3', project)
    return manifest


def _seed_teaching(db, records: list[dict]) -> None:
    """全部来源目录显式绑定模拟销售店；来源平台与实际销售渠道不是同一字段。"""
    with db.transaction('workspace-main', 'teaching-bootstrap') as repo:
        shop_id = 'teaching-amazon'
        repo.save('shops', {
            'id': shop_id, 'name': 'Globex 完整教学店铺（Amazon 模拟渠道）',
            'platform': 'Amazon', 'site': 'US', 'externalId': 'local-teaching-amazon',
            'authorization': '本地已连接', 'dataSource': 'LOCAL_TEACHING',
            'sourceProvenance': 'SYNTHETIC',
            'sourceNotice': '本地模拟销售渠道，不表示目录来源平台已接入或发生真实交易。',
        })
        for row in records:
            for sku in row['skus']:
                repo.save('products', {
                    'id': 'teaching-' + sku['sku_id'], 'name': row['title'], 'sku': sku['sku_id'],
                    'sourceId': row['product_id'], 'sourceSkuId': sku['sku_id'], 'spec': sku['spec'],
                    'sourcePlatform': row['source_platform'], 'salePrice': str(sku['price_major']),
                    'saleCurrency': sku['currency'], 'stock': sku['stock'], 'reserved': 0, 'quarantined': 0,
                    'shipsTo': row['ships_to'], 'salesShopIds': [shop_id], 'itemStatus': 'ready', 'onShelf': True,
                    'dataSource': 'LOCAL_TEACHING', 'sourceProvenance': 'SYNTHETIC',
                    'sourceNotice': '合成教学商品及库存；来源平台标签不代表真实销售渠道或经营记录。',
                })


def _demo_records() -> list[dict]:
    from commerce.resources import resource_root
    catalog = resource_root() / "data/catalog-v3.jsonl"
    records = []
    for line in catalog.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        # 只选择已支持的真实渠道标签；店铺明确为本地演示，未连接真实平台。
        if row.get("source_platform") != "amazon":
            continue
        row["data_provenance"] = "synthetic-local-demo"
        for index, sku in enumerate(row["skus"]):
            sku.update(currency="CNY", price_major=float(Decimal("39.90") + len(records) * 10 + index), stock=20)
        records.append(row)
        if len(records) == 12:
            break
    if len(records) != 12:
        raise RuntimeError("包内合成商品目录不完整，未初始化演示环境。")
    return records


def _seed_demo(db, records: list[dict]) -> None:
    # 调用方保证是刚创建的独立库；不在已有业务库中补种或覆盖。
    with db.transaction("workspace-main", "local-bootstrap") as repo:
        repo.save("shops", {
            "id": "demo-amazon", "name": "Amazon 本地演示店铺", "platform": "Amazon",
            "site": "US", "externalId": "local-demo-amazon", "authorization": "本地已连接",
            "dataSource": "LOCAL_TEACHING", "sourceProvenance": "SYNTHETIC", "currency": "CNY",
        })
        for row in records:
            for sku in row["skus"]:
                repo.save("products", {
                    "id": "demo-" + sku["sku_id"], "name": row["title"], "sku": sku["sku_id"],
                    "sourceId": row["product_id"], "sourceSkuId": sku["sku_id"], "spec": sku["spec"],
                    "salePrice": str(sku["price_major"]), "saleCurrency": sku["currency"],
                    "stock": 20, "reserved": 0, "quarantined": 0, "salesShopIds": ["demo-amazon"],
                    "dataSource": "LOCAL_TEACHING", "sourceProvenance": "SYNTHETIC",
                    "sourceNotice": "本地演示合成商品、售价与库存，不对应真实平台商品或经营记录。",
                })


def initialize(project: Path, *, demo: bool = False, teaching: bool = False, runtime_dir: Path | None = None) -> dict:
    """首次创建目录，重复调用只检查；绝不覆盖数据库、令牌或升级演示模式。"""
    if demo and teaching:
        raise RuntimeError("--demo 与 --teaching 不能同时使用。")
    root = _teaching_root(project, runtime_dir) if teaching else _runtime(project, runtime_dir)
    mode = "teaching" if teaching else "demo" if demo else "empty"
    if root.exists():
        config = _read_config(root / "config.json")
        if config["mode"] != mode:
            raise RuntimeError("此目录已初始化为另一模式；请显式选择新的 --runtime-dir，不会改动原数据库。")
        if teaching:
            validate_teaching_runtime(project, root)
        return {"runtime_dir": str(root), "config_path": str(root / "config.json"),
                "demo": demo, "catalog_count": config["catalog_count"], "created": False}

    from commerce.persistence.database import CoreDatabase
    from knowledge.service import KnowledgeService

    root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".globex-init-", dir=root.parent))
    try:
        # 自定义目录也不把令牌和交易库加入版本库，目录本身不依赖仓库级忽略规则。
        (staging / ".gitignore").write_text("*\n", encoding="utf-8")
        # config 使用最终路径；先在同文件系统临时目录完整初始化，再原子交付。
        env = {key: secrets.token_urlsafe(32) for key in TOKEN_NAMES}
        env.update({
            "DATA_DIR": str(root / "globex"),
            "COMMERCE_DB_PATH": str(root / "commerce.sqlite3"),
            "KNOWLEDGE_DB_PATH": str(root / "knowledge.sqlite3"),
            "COMMERCE_SERVICE_URL": "http://127.0.0.1:8003", "KNOWLEDGE_SERVICE_URL": "http://127.0.0.1:8004",
            "CATEGORY_KNOWLEDGE_MODE": "shared", "KNOWLEDGE_ALLOWED_TENANTS": "default,workspace-main",
            "COMMERCE_TEACHING_MODE": "true" if demo or teaching else "false",
            "COMMERCE_MOCK_PAYMENTS_ENABLED": "true" if demo or teaching else "false",
            "COMMERCE_MOCK_REFUNDS_ENABLED": "true" if demo or teaching else "false",
        })
        (staging / "globex").mkdir()
        db = CoreDatabase(staging / "commerce.sqlite3")
        records = _teaching_records() if teaching else _demo_records() if demo else []
        manifest = _teaching_manifest(project, records) if teaching else None
        knowledge = KnowledgeService(staging / "knowledge.sqlite3")
        try:
            if teaching:
                from scripts.teaching_knowledge import seed_teaching_knowledge
                if seed_teaching_knowledge(knowledge, project) != manifest["knowledge"]:
                    raise RuntimeError("教学知识播种结果与发行清单不一致，未交付部分数据。")
        finally:
            knowledge.close()
        catalog = staging / ("catalog-teaching.jsonl" if teaching else "catalog-demo.jsonl" if demo else "catalog-empty.jsonl")
        if teaching:
            catalog.write_bytes(_catalog_bytes(records))
        else:
            catalog.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
        env["GLOBEX_CATALOG_PATH"] = str(root / catalog.name)
        env["COMMERCE_CATALOG_PATH"] = str(root / catalog.name)
        if teaching:
            _seed_teaching(db, records)
            (staging / "teaching-manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
            )
        elif demo:
            _seed_demo(db, records)
        config = {"schema": SCHEMA, "mode": mode, "catalog_count": len(records), "environment": env}
        config_path = staging / "config.json"
        descriptor = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            if teaching and os.name == "nt":
                _windows_teaching_config_permissions(config_path, restrict=True)
            json.dump(config, file, ensure_ascii=False, indent=2)
            file.write("\n")
        # Windows 和 POSIX 均不覆盖已有的非空目录；并发初始化的后来者失败。
        if root.exists() or root.is_symlink():
            raise RuntimeError("目标运行目录已被创建，未覆盖；请检查后重新运行。")
        staging.rename(root)
        return {"runtime_dir": str(root), "config_path": str(root / "config.json"),
                "demo": demo, "catalog_count": len(records), "created": True}
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def add_runtime_modes(parser: argparse.ArgumentParser, *, allow_external: bool = False) -> None:
    """两个命令行入口共用同一套模式，避免初始化和启动选择不同目录。"""
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--teaching", dest="mode", action="store_const", const="teaching",
                       help="完整教学版（默认，runtime/teaching）")
    modes.add_argument("--demo", dest="mode", action="store_const", const="demo",
                       help="旧测试版（runtime/local），首次初始化时创建 12 件演示商品")
    modes.add_argument("--empty", dest="mode", action="store_const", const="empty",
                       help="使用空库测试模式，建议指定独立的 --runtime-dir")
    if allow_external:
        modes.add_argument("--external", dest="mode", action="store_const", const="external",
                           help="只启动 Globex，连接 .env 中的外部中央服务")
    parser.set_defaults(mode="teaching")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init",))
    add_runtime_modes(parser)
    parser.add_argument("--runtime-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        result = initialize(Path(__file__).resolve().parents[1], demo=args.mode == "demo",
                            teaching=args.mode == "teaching", runtime_dir=args.runtime_dir)
    except (RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
