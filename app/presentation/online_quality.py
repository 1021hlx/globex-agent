"""教学评测的本地审核接口。只接受判定，不接收浏览器提交的分数或检索结果。"""
from contextlib import closing, contextmanager
from datetime import date, timedelta
import json
import re
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.infrastructure.search_evidence import candidate, directory, open_store

LOCAL = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?", re.I)
TRACE_ID = re.compile(r"(?!0{32})[a-f0-9]{32}")


def check_local(request: Request):
    h = request.headers
    access = "read" if request.method == "GET" else "review"
    if (not request.client or request.client.host not in {"127.0.0.1", "::1"}
            or not LOCAL.fullmatch(h.get("host", "")) or h.get("x-globex-eval") != access
            or h.get("sec-fetch-site", "same-origin") != "same-origin"
            or ("origin" in h and not LOCAL.fullmatch(h["origin"].removeprefix("http://")))):
        raise HTTPException(403, "仅支持本机教学页面。")


router = APIRouter(prefix="/commerce/evaluation-quality", dependencies=[Depends(check_local)],
                   include_in_schema=False)


@contextmanager
def feedback():
    try:
        with closing(open_store()) as store:
            yield store
    except (sqlite3.Error, KeyError, OSError):
        raise HTTPException(503, "本地评测库暂不可用，请检查教学数据卷。") from None


def reply(**data):
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


def sync_quality(data, save, manual=False):
    trace_id = data["audit"]["trace_id"]
    try:
        with feedback() as store:
            data["searches"] = [json.loads(row[0]) for row in store.db.execute(
                "SELECT payload FROM searches WHERE trace_id=? ORDER BY started", (trace_id,))]
            if save and data["score_signals"]:
                candidate(store, trace_id, "agent_failure", signals=data["score_signals"],
                          scores=data["scores"], time=data["nodes"][0]["start"])
            elif save and manual:
                candidate(store, trace_id, "manual", signals=["manual"], time=data["nodes"][0]["start"])
            data["cases"] = [dict(id=i, status=s) for i, s in store.db.execute(
                "SELECT id,status FROM badcases WHERE json_extract(evidence,'$.trace_id')=?", (trace_id,))]
    except HTTPException:
        data["local_error"] = True


@router.get("/diagnostics")
def diagnostics(request: Request):
    runtime = getattr(request.app.state, "teaching_runtime", None)
    if runtime is None or runtime.diagnostics is None:
        raise HTTPException(503, "教学运行观测尚未就绪。")
    return reply(window=runtime.diagnostics.snapshot(),
                 history=request.app.state.resource_history.sample(runtime))


@router.get("/searches")
def searches(day: date, page: int = 0):
    if not 0 <= page <= 1000000 or day == date.max:
        raise HTTPException(400, "页码无效")
    with feedback() as store:
        rows = store.db.execute(
            "SELECT payload FROM searches WHERE started >= ? AND started < ? "
            "ORDER BY started DESC LIMIT 21 OFFSET ?",
            (day.isoformat(), (day + timedelta(days=1)).isoformat(), page * 20)).fetchall()
        return reply(rows=[json.loads(row[0]) for row in rows[:20]], more=len(rows) > 20)


@router.get("/cases")
def cases(status: Literal["unreviewed", "accepted", "rejected"] = "unreviewed", page: int = 0):
    if not 0 <= page <= 1000000:
        raise HTTPException(400, "页码无效")
    with feedback() as store:
        rows = store.db.execute(
            "SELECT id,evidence,status,reviewer,review_note,regression_path FROM badcases "
            "WHERE status=? AND json_extract(evidence,'$.trace_id') IS NOT NULL "
            "ORDER BY rowid DESC LIMIT 41 OFFSET ?", (status, page * 40)).fetchall()
        return reply(rows=[dict(id=i, evidence=json.loads(e), status=s, reviewer=r, note=n,
                                exported=bool(p)) for i, e, s, r, n, p in rows[:40]], more=len(rows) > 40)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["accept", "reject"]
    reviewer: str = Field(min_length=1, max_length=40)
    note: str = Field(min_length=1, max_length=240)


@router.post("/review")
def review(body: Review):
    with feedback() as store:
        try:
            store.review(body.id, accepted=body.decision == "accept", reviewer=body.reviewer, note=body.note)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
    return reply(saved=True)


@router.post("/proposal")
def proposal(id: str):
    if not re.fullmatch("[a-f0-9]{64}", id):
        raise HTTPException(400, "候选 ID 无效")
    with feedback() as store:
        path = directory() / "proposals" / (id + ".json")
        try:
            result = store.export_proposal(id, path)
        except FileExistsError:
            result = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return reply(proposal=result)
