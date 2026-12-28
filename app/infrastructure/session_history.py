"""买家历史目录。删除只影响选购历史，保留运行日志和自动化关联。"""
from contextlib import asynccontextmanager
import json
import time
import uuid

from app.infrastructure.ag_ui_journal import AGUIJournal, JournalConflict, JournalNotFound
from app.infrastructure.automation_store import AutomationStore


class SessionHistory:
    def __init__(self, journal: AGUIJournal):
        self.journal = journal

    async def _linked_tasks(self, db, buyer_id, session_id=None):
        # 未启用自动化的独立 AG-UI 也支持会话管理。
        if not await self.journal._one(db, "SELECT 1 FROM sqlite_master WHERE type='table' AND name='automations'"):
            return {}
        async with db.execute(
            "SELECT * FROM automations WHERE buyer_id=? AND status!='archived' "
            "AND json_extract(definition,'$.output_mode')='merged' AND (? IS NULL OR session_id=?)",
            (buyer_id, session_id, session_id),
        ) as cursor:
            return {row["session_id"]: row async for row in cursor}

    async def directory(self, buyer_id):
        sessions = await self.journal.sessions(buyer_id)
        async with self.journal._db() as db:
            linked = await self._linked_tasks(db, buyer_id)
            for item in sessions:
                task = linked.get(item["id"])
                if task and task["status"] == "active":
                    item["linkedAutomation"] = {"name": json.loads(task["definition"])["name"],
                                                "revision": task["revision"]}
            async with db.execute("SELECT session_id FROM deleted_session_history WHERE buyer_id=?",
                                  (buyer_id,)) as cursor:
                deleted = {row[0] for row in await cursor.fetchall()}
        # 同步删除标记，避免其他设备上的缓存和未完成的表单重新打开已删除会话。
        return {"sessions": [item for item in sessions if item["id"] not in deleted],
                "deletedIds": sorted(deleted)}

    async def _check_visible(self, db, buyer_id, session_id):
        if await self.journal._one(db, "SELECT 1 FROM deleted_session_history WHERE buyer_id=? AND session_id=?",
                                   (buyer_id, session_id)):
            raise JournalNotFound("该会话已删除，请开启新的选购。")

    async def require_visible(self, buyer_id, session_id):
        async with self.journal._db() as db:
            await self._check_visible(db, buyer_id, session_id)

    @asynccontextmanager
    async def _edit(self, buyer_id, session_id):
        async with self.journal._db(write=True) as db:
            await self.journal._recover(db, time.time())
            row = self.journal._owned(await self.journal._one(
                db, "SELECT buyer_id, state_json, last_run_id FROM agui_sessions WHERE session_id=?", (session_id,)
            ), buyer_id)
            await self._check_visible(db, buyer_id, session_id)
            yield db, row

    async def rename(self, buyer_id, session_id, title):
        async with self._edit(buyer_id, session_id) as (db, _):
            await db.execute("UPDATE agui_sessions SET title=? WHERE session_id=? AND buyer_id=?",
                             (title, session_id, buyer_id))
            return {"id": session_id, "title": title}

    async def _detach_task(self, db, buyer_id, session_id, action, revision):
        task = (await self._linked_tasks(db, buyer_id, session_id)).get(session_id)
        active = task is not None and task["status"] == "active"
        if active and action not in ("pause", "renew"):
            raise JournalConflict("此会话关联自动化任务，请刷新并选择暂停任务或改用新会话。")
        if (active and revision != task["revision"]) or (not active and action is not None):
            raise JournalConflict("关联任务已变化，请刷新后重新确认。")
        if task is None:
            return
        if await self.journal._one(db, "SELECT 1 FROM automation_runs WHERE automation_id=? AND status IN "
                                  "('queued','awaiting_start','starting','running','awaiting_confirmation')", (task["id"],)):
            raise JournalConflict("请先完成或取消关联任务中尚未结束的执行。")
        status = "paused" if action == "pause" else task["status"]
        # 即使暂停，以后恢复时也不能再使用已删除的会话。旧执行保留原归属。
        await db.execute("UPDATE automations SET session_id=?,series_id=?,status=?,revision=revision+1,updated_at=? "
                         "WHERE id=? AND buyer_id=?",
                         ("auto-" + uuid.uuid4().hex, uuid.uuid4().hex, status, time.time(), task["id"], buyer_id))
        await AutomationStore(self.journal.path).audit(db, task, "session_detached",
                                                       {"revision": task["revision"], "status": status})

    async def deletion_version(self, buyer_id, session_id):
        """等待交易中心响应期间不持有写锁，删除时复核此运行版本。"""
        async with self.journal._read_snapshot() as db:
            row = self.journal._owned(await self.journal._one(db, """
                SELECT s.buyer_id,s.last_run_id,r.status FROM agui_sessions s
                JOIN agui_runs r ON r.run_id=s.last_run_id WHERE s.session_id=?""", (session_id,)), buyer_id)
            await self._check_visible(db, buyer_id, session_id)
            if row["status"] == "running":
                raise JournalConflict("会话正在运行，请等待完成或停止后再删除。")
            return row["last_run_id"]

    async def delete(self, buyer_id, session_id, *, action=None, revision=None, expected_run=None):
        async with self._edit(buyer_id, session_id) as (db, row):
            if expected_run and expected_run != row["last_run_id"]:
                raise JournalConflict("会话已有新运行，请刷新并重新确认删除。")
            if await self.journal._one(db, "SELECT 1 FROM agui_runs WHERE session_id=? AND status='running'",
                                       (session_id,)):
                raise JournalConflict("会话正在运行，请等待完成或停止后再删除。")
            if json.loads(row["state_json"]).get("toolApprovals"):
                raise JournalConflict("请先处理会话中的待确认操作，再删除会话。")
            await self._detach_task(db, buyer_id, session_id, action, revision)
            await db.execute("INSERT INTO deleted_session_history VALUES (?,?,?)",
                             (buyer_id, session_id, time.time()))
            return {"id": session_id, "deleted": True}
