"""教学进程的本地候选绑定。常规 check/start 只读，不替用户发布或迁移会话。"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from app.infrastructure.prompt_registry import PromptRegistry, canonical, sha256, toolset_contract
from scripts.rebind_prompt_contract import prepare_rebind


def teaching_pin(project: Path, runtime: Path, env: dict[str, str], *, apply: bool = False) -> str:
    runtime = runtime.resolve()
    path = runtime / "globex/prompts/registry.sqlite3"
    marker = runtime / "prompt-binding.json"
    if path.resolve() != path or marker.resolve() != marker:
        raise RuntimeError("教学 Prompt 注册表和绑定记录不能指向其他路径")
    if not path.exists():
        if marker.exists() or apply:
            raise RuntimeError("教学 Prompt 注册表缺失，不能恢复已有绑定或执行重绑")
        return ""  # 首次初始化仍由现有 bootstrap 负责。
    contract = toolset_contract(project, web_search_enabled=bool(env.get("TAVILY_API_KEY")))
    registry = PromptRegistry(path, contract)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        deployment = db.execute("SELECT * FROM prompt_deployments ORDER BY sequence DESC LIMIT 1").fetchone()
        if not deployment:
            raise RuntimeError("已有 Prompt 注册表缺少部署，请先核对原库")
        candidate, bps = deployment["candidate"], deployment["candidate_bps"]
        if candidate and 0 < bps < 10000:
            if apply:
                raise RuntimeError("正在分组实验，禁止用教学重绑替换分组")
            for version in (deployment["baseline"], candidate):
                registry._version(db, version)
            return ""
        source_id = candidate if candidate and bps == 10000 else deployment["baseline"]
        # 仅取出已校验完整性和撤销状态的原文，不能用旧契约执行。
        source = registry._version(db, source_id, check_contract=False)
        if source["toolset_sha256"] == registry.contract_hash:
            return ""
        target = "p-" + sha256(canonical({"prompts": source["document"], "toolset": contract}))
        expected = {"deployment_id": deployment["deployment_id"], "source_version": source_id,
                    "candidate_version": target}
        if marker.exists() and json.loads(marker.read_text(encoding="utf-8")) == expected:
            registry._version(db, target)
            return target

    if not apply:
        raise RuntimeError("教学 Prompt 与当前工具契约不匹配。确认工具变更后执行 python scripts/dev.py rebind"
                           "（自定义目录须带原 --runtime-dir），将备份原库并仅绑定本地新会话。")

    backups = runtime / "backups/prompt-rebind"
    if backups.resolve() != backups:
        raise RuntimeError("教学备份目录不能指向其他路径")
    output = backups / uuid4().hex
    result = prepare_rebind(path, contract, output, source_version=source_id)
    if result["candidate_version"] != target:
        raise RuntimeError("候选与预检结果不一致，未启用")
    if marker.exists():
        (output / "prompt-binding-before.json").write_bytes(marker.read_bytes())
    # 写入前再核对部署，发布或撤销发生变化时不接管。
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        latest = db.execute("SELECT deployment_id FROM prompt_deployments ORDER BY sequence DESC LIMIT 1").fetchone()
        if not latest or latest[0] != expected["deployment_id"]:
            raise RuntimeError("原部署在重绑期间已变化，未启用")
        registry._version(db, source_id, check_contract=False)
        registry._version(db, target)
        temporary = output / "prompt-binding.tmp"
        temporary.write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
        temporary.replace(marker)
    print(f"已备份并校验教学候选，原部署和会话未改。备份目录：{output}")
    return target
