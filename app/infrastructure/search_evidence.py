"""教学环境本地检索快照。拒绝保存查询、商品正文、工具参数和异常原文。"""
from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from opentelemetry import trace

from scripts.eval.feedback import FeedbackStore

SHANGHAI = timezone(timedelta(hours=8))
PRODUCT = re.compile(r"P[0-9]{1,16}")


def directory():
    # 同一教学卷切换 Langfuse 项目后不混用证据。
    scope = "|".join(os.getenv(k, "").strip() for k in ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY"))
    return Path(os.environ["DATA_DIR"]) / "evaluation" / hashlib.sha256(scope.encode()).hexdigest()[:20]


def open_store():
    store = FeedbackStore(directory() / "feedback.sqlite3")
    store.db.executescript("""
        CREATE TABLE IF NOT EXISTS searches (
            id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, started TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS search_trace ON searches(trace_id);
        CREATE INDEX IF NOT EXISTS search_time ON searches(started);
    """)
    return store


def candidate(store, trace_id, kind, **details):
    return store.candidate({"source_ref": "trace:" + trace_id, "case_id": details.get("search_id", trace_id),
                            "trace_id": trace_id, "kind": kind, "review_required": True, **details})


def _persist(record):
    payload = json.dumps(record, allow_nan=False, separators=(",", ":"))
    with closing(open_store()) as store:
        with store.db:
            store.db.execute("INSERT INTO searches VALUES (?,?,?,?)",
                             (record["id"], record["trace_id"], record["time"], payload))
        if record["signals"]:
            candidate(store, record["trace_id"], "retrieval_diagnostic", search_id=record["id"],
                      signals=record["signals"], time=record["time"], span=record["span"],
                      strategy=record["strategy"], top_k=record["top_k"], dropped=record["dropped"],
                      rank_changes=[row for row in record["rows"] if row["product"] in record["dropped"]])


def snapshot(result, *, top_k, before=(), ranked=(), eligible=(), lexical=(), vector=(),
             vector_failed=False, reranker_enabled=False):
    strategy = result["recall_strategy"]
    applied = result["rerank_applied"]
    rerankable = strategy not in ("keyword_2gram", "exact_id_lookup") and bool(before)
    state = ("applied" if applied else "na" if not rerankable else
             "failed" if reranker_enabled else "disabled")
    hits = {h["product_id"]: i for i, h in enumerate(result["hits"], 1)}
    rejected = {r["product_id"]: r["reason"] for r in result.get("filtered_out", [])}
    pool = {p.product_id for _, p in eligible}
    hybrid = "retrieval_variant" in result

    def scores(ranking):
        return {p.product_id: (i, float(s)) for i, (s, p) in enumerate(ranking, 1)}

    after = scores(ranked) if applied else {}
    dense = scores(vector)
    words = scores(lexical)
    rows, dropped = [], []
    for i, (score, product) in enumerate(before, 1):
        pid = product.product_id
        if not PRODUCT.fullmatch(pid):
            continue
        rank, rerank = after.get(pid, (None, None))
        if rank and i <= top_k < rank and pid in pool and pid not in hits:
            dropped.append(pid)
        outcome = "returned" if pid in hits else "outside" if pid in pool else (
            "duplicate" if hybrid else rejected.get(pid, "filtered"))
        # 关键词兜底可能遍历完整目录，保留前 512 项及实际返回项。
        if i <= 512 or pid in hits:
            rows.append(dict(product=pid, before=i, score=float(score), after=rank, rerank=rerank,
                             vector=dense.get(pid, (None, None))[1], bm25=words.get(pid, (None, None))[1],
                             final=hits.get(pid), outcome=outcome))
    signals = []
    if vector_failed:
        signals.append("vector_failed")
    if state == "failed":
        signals.append("rerank_failed")
    if not hits and strategy != "exact_id_lookup":
        signals.append("empty")
    if dropped:
        signals.append("rank_exit")
    return dict(strategy=strategy, top_k=top_k, state=state, candidates=len(before), hits=len(hits),
                rows=rows, signals=signals, dropped=dropped,
                filtered=[dict(product=pid, outcome=reason) for pid, reason in rejected.items()
                          if PRODUCT.fullmatch(pid)])


async def record_search(result, **stages):
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid or "DATA_DIR" not in os.environ:
        return
    record = snapshot(result, **stages)
    record.update(id=uuid4().hex, trace_id=f"{ctx.trace_id:032x}", span=f"{ctx.span_id:016x}",
                  time=datetime.now(SHANGHAI).isoformat())
    await asyncio.to_thread(_persist, record)
