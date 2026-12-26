"""本机教学数据卷的只读计数。每次只访问固定的库和表，不读取买家字段。"""
from collections import deque
from contextlib import closing
from pathlib import Path
import sqlite3
from threading import Lock
from time import time

from app.infrastructure.search_evidence import directory


def _measure(path: Path, tables: dict[str, str], size_key: str):
    result = dict.fromkeys([*tables, size_key])
    if not path.is_file() or path.is_symlink():
        return result
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.25)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            available = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for key, table in tables.items():
                if table in available:
                    result[key] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            # WAL 合并会改变物理占用，不能把文件大小直接当作净新增数据量。
            wal = Path(str(path) + "-wal")
            result[size_key] = path.stat().st_size + (wal.stat().st_size if wal.is_file() else 0)
    except (sqlite3.Error, OSError, ValueError):
        pass
    return result


def _length(obj, key):
    value = getattr(obj, key, None)
    return len(value) if isinstance(value, dict) else None


def resources(runtime):
    journal = runtime.journal.path
    root = journal.parent
    agent = runtime.orchestrator
    sessions = getattr(agent, "_sessions", None)
    locks = getattr(agent, "_session_locks", None)
    # 采样在线程池中执行，先复制引用，避免遍历时有新会话加入。
    snapshot = list(locks.values()) if isinstance(locks, dict) else None
    values = {
        "active": len(runtime.running), "locks": len(snapshot) if snapshot is not None else None,
        "held_locks": sum(lock.locked() for lock in snapshot) if snapshot is not None else None,
        "agents": _length(sessions, "_agents"), "claims": _length(sessions, "_claims"),
        "searches": None, "feedback_bytes": None,
    }
    values.update(_measure(journal, {"sessions": "agui_sessions", "runs": "agui_runs",
                                    "events": "agui_events", "deleted": "deleted_session_history"}, "journal_bytes"))
    values.update(_measure(root / "context_evidence.db", {"evidence": "context_evidence"}, "evidence_bytes"))
    values.update(_measure(root / "pending_preparations.db", {"pending": "pending_preparations"}, "pending_bytes"))
    try:
        scope = directory()
        if scope.parent.parent.resolve() == root.resolve():
            values.update(_measure(scope / "feedback.sqlite3", {"searches": "searches"}, "feedback_bytes"))
    except (KeyError, OSError):
        pass
    return {"at": round(time() * 1000), "values": values}


class ResourceHistory:
    """仅在手动查看时采样，不启动后台任务，不写入被观察的库。"""

    def __init__(self):
        self.samples = deque(maxlen=60)
        self._lock = Lock()

    def sample(self, runtime):
        with self._lock:
            self.samples.append(resources(runtime))
            return list(self.samples)
