"""首次启动从已停止的 Windows 教学环境复制快照，之后只使用 Docker 卷。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

os.umask(0o077)
source = Path("/seed")
root = Path("/state/teaching")
if not root.exists():
    with TemporaryDirectory(dir=root.parent) as temp:
        staging = Path(temp) / "teaching"
        staging.mkdir()
        for name in ("commerce.sqlite3", "knowledge.sqlite3", "catalog-teaching.jsonl",
                     "teaching-manifest.json", "prompt-binding.json"):
            for item in source.glob(name + "*"):
                if item.name in (name, name + "-wal", name + "-journal"):
                    shutil.copyfile(item, staging / item.name)
        shutil.copytree(source / "globex", staging / "globex", copy_function=shutil.copyfile,
                        ignore=shutil.ignore_patterns("*-shm", "*.log", ".lock"))
        for subdir in ("logs", "reports"):
            (staging / subdir).mkdir()
        config = json.loads((source / "config.json").read_text(encoding="utf-8"))
        for key, name in {
            "COMMERCE_DB_PATH": "commerce.sqlite3", "KNOWLEDGE_DB_PATH": "knowledge.sqlite3",
            "GLOBEX_CATALOG_PATH": "catalog-teaching.jsonl", "COMMERCE_CATALOG_PATH": "catalog-teaching.jsonl",
            "DATA_DIR": "globex",
        }.items():
            config["environment"][key] = str(root / name)
        (staging / "config.json").write_text(json.dumps(config), encoding="utf-8")
        staging.rename(root)

# 仅在启动时从只读目录更新卷内的私有配置。
profile = root / ".model.tmp"
shutil.copyfile(source / "model.env", profile)
profile.replace(root / "model.env")
dev = [sys.executable, "scripts/dev.py"]
args = ["--runtime-dir", str(root)]
if not (root / ".initialized").exists():
    # Windows 与 Linux 的契约路径分隔符不同，首次为副本创建本地候选。
    subprocess.run(dev + ["rebind"] + args, check=True)
    subprocess.run(dev + ["check"] + args, check=True)
    (root / ".initialized").touch()
os.execv(sys.executable, dev + ["start"] + args)
