"""本机教学工作台。只读 Langfuse，可将核验过的异常同步到本地。"""
from datetime import date, datetime, timedelta, timezone
import os
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
import httpx

from app.infrastructure.langfuse_config import LangfuseConfig
from app.presentation.online_quality import TRACE_ID, check_local, router, sync_quality
from scripts.verify_langfuse import OBSERVATION_FIELDS, VerificationError, _pages, audit_trace

SHANGHAI = timezone(timedelta(hours=8))
ENTRY = "POST /commerce/ag-ui/run"
HOSTS = {"https://cloud.langfuse.com", "https://us.cloud.langfuse.com"}


def _scores(client, trace_id, project):
    # 多条评测可能来自不同运行，保留不同取值，不能擅自平均或以最后一条覆盖。
    values = {}
    try:
        rows = _pages(client, "api/public/v3/scores", {"traceId": trace_id, "fields": "subject", "limit": 100})
    except VerificationError:
        return {"scores": {}, "score_error": True, "score_signals": []}
    for row in rows:
        subject = row.get("subject")
        name, value = row.get("name"), row.get("value")
        if (row.get("projectId") != project or not isinstance(subject, dict)
                or subject.get("kind") != "trace" or subject.get("id") != trace_id
                or name not in ("eval.score", "eval.p0_pass", "eval.task_success")
                or row.get("dataType") != "NUMERIC" or type(value) not in (float, int)
                or not 0 <= value <= 1 or (name != "eval.score" and value not in (0, 1))):
            continue
        values.setdefault(name, set()).add(value)
    signals = []
    for name, reason in (("eval.p0_pass", "p0_failed"), ("eval.task_success", "task_failed")):
        if 0 in values.get(name, ()):
            signals.append(reason)
    if any(v < 0.7 for v in values.get("eval.score", ())):
        signals.append("low_eval")
    return {"scores": {k: sorted(v) for k, v in values.items()}, "score_signals": signals}


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(SHANGHAI)


def _summary(row):
    start = _time(row["startTime"])
    end = _time(row["endTime"]) if row.get("endTime") else None
    session = row.get("sessionId") or ""
    return {"id": row["traceId"], "start": start.isoformat(),
            "session": session[7:] if re.fullmatch("sha256:[a-f0-9]{24}", session) else "",
            "ms": round((end - start).total_seconds() * 1000) if end else None,
            "error": row.get("level") == "ERROR"}


def _node(row):
    name = row.get("name") or ""
    return {**_summary(row), "id": row["id"], "parent": row.get("parentObservationId"),
            "name": name if re.fullmatch(r"[a-zA-Z0-9_./: {}-]{1,140}", name) else "operation",
            "kind": row["type"] if row["type"] in {"GENERATION", "TOOL", "AGENT"} else "SPAN"}


def query(client, day, trace_id):
    params = {"fields": OBSERVATION_FIELDS, "limit": 100}
    if trace_id:
        params["traceId"] = trace_id
    else:
        start = datetime.combine(day, datetime.min.time(), SHANGHAI)
        params.update(name=ENTRY, fromStartTime=start.isoformat(), toStartTime=(start + timedelta(days=1)).isoformat())
    rows = _pages(client, "api/public/v2/observations", params)
    if not trace_id:
        entries = {r["traceId"]: _summary(r) for r in rows
                   if r.get("name") == ENTRY and TRACE_ID.fullmatch(r["traceId"])
                   and _time(r["startTime"]).date() == day}
        return {"rows": sorted(entries.values(), key=lambda x: x["start"], reverse=True)}
    if not rows:
        raise HTTPException(404, "尚未查到此 Trace，请稍后刷新或核对项目。")
    project = rows[0]["projectId"]
    if not re.fullmatch("[a-zA-Z0-9_-]{1,80}", project) or any(
            r["traceId"] != trace_id or r["projectId"] != project for r in rows):
        raise VerificationError("identity_mismatch")
    # 对话不一定需要工具；若有工具，audit_trace 会验证它的 Agent 祖先。
    audit = audit_trace(rows, trace_id, project, {"api", "agent", "model"})
    return {"audit": audit, "nodes": [_node(r) for r in sorted(rows, key=lambda r: r["startTime"])],
            **_scores(client, trace_id, project),
            "url": f"{str(client.base_url).rstrip('/')}/project/{project}/traces/{trace_id}"}


def register_online_traces(api: FastAPI):
    api.include_router(router)

    @api.get("/commerce/evaluation-traces", include_in_schema=False)
    @api.post("/commerce/evaluation-traces", include_in_schema=False)
    def online(request: Request, day: date | None = None, trace_id: str = "", manual: bool = False):
        check_local(request)
        if (trace_id and not TRACE_ID.fullmatch(trace_id)) or bool(day) == bool(trace_id):
            raise HTTPException(400, "请指定日期或有效的 Trace ID。")
        cfg = LangfuseConfig.from_env(environ=os.environ)
        base = cfg.base_url.rstrip("/")
        if cfg.missing_fields() or base not in HOSTS:
            raise HTTPException(503, "请检查教学版 Langfuse Cloud 配置。")
        try:
            with httpx.Client(base_url=base, headers={"Authorization": cfg.authorization_header},
                              timeout=12, follow_redirects=False) as client:
                data = query(client, day, trace_id)
            if trace_id:
                sync_quality(data, save=request.method == "POST", manual=manual)
            return JSONResponse(data, headers={"Cache-Control": "no-store"})
        except VerificationError as exc:
            if str(exc) == "remote_pagination_limit":
                raise HTTPException(502, "节点超过分页上限，请在 Langfuse 查看。") from None
            raise HTTPException(502, "Langfuse 查询失败，请检查网络、只读权限及限流。") from None
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            raise HTTPException(502, "无法验证 Langfuse 返回的数据。") from None
