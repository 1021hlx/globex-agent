"""教学版 AG-UI 进程的有界观测。只读既有用量事件，不保存对话、身份或商品明细。"""
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field
import math
from threading import Lock
from time import perf_counter

from app.infrastructure.operational_metrics import percentile


def _count(value):
    return type(value) is int and value >= 0


def _amount(value):
    return type(value) in (int, float) and 0 <= value < math.inf


def _valid_card(card):
    if not isinstance(card, dict) or not _amount(card.get("price_major")):
        return False
    sku = card.get("default_sku_id")
    return bool(card.get("product_id") and card.get("currency") and sku
                and isinstance(card.get("skus"), list) and any(
                    isinstance(s, dict) and s.get("sku_id") == sku
                    and _count(s.get("stock")) and s["stock"] > 0 for s in card["skus"]))


@dataclass
class Turn:
    started: float = field(default_factory=perf_counter)
    delegated: bool = False
    searched: bool = False
    first_card_ms: float | None = None
    batches: int = 0
    sku_count: int = 0
    distinct: set = field(default_factory=set)
    quote_errors: int = 0
    tool_errors: int = 0
    tokens: int | None = None
    cost: float | None = None
    closed: bool = False

    def batch(self, items):
        if self.closed:
            return
        self.batches += 1
        self.sku_count += len(items)
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("sku_id"), str):
                self.distinct.add(item["sku_id"])

    def event(self, kind, payload, new_cards=None):
        if self.closed or not isinstance(payload, dict):
            return
        if kind == "agent.dispatch":
            self.delegated = True
        if kind in ("tool.invoke", "tool.result") and payload.get("tool") in (
            "product_search_tool", "product_image_search_tool"
        ):
            self.searched = True
            if kind == "tool.result" and payload.get("error"):
                self.tool_errors += 1
            if self.first_card_ms is None and isinstance(new_cards, list) and any(map(_valid_card, new_cards)):
                self.first_card_ms = (perf_counter() - self.started) * 1000
        if kind == "usage.summary":
            incoming, outgoing = payload.get("input_tokens"), payload.get("output_tokens")
            if payload.get("usage_complete") is True and _count(incoming) and _count(outgoing):
                self.tokens = incoming + outgoing
            if _amount(payload.get("cost_usd")) and payload.get("unknown_cost_calls") == 0:
                self.cost = payload["cost_usd"]


current_turn: ContextVar[Turn | None] = ContextVar("teaching_turn", default=None)


def summarize(rows):
    n = len(rows)
    cards = [r["card_ms"] for r in rows if r["card_ms"] is not None]
    tokens = [r["tokens"] for r in rows if r["tokens"] is not None]
    costs = [r["cost"] for r in rows if r["cost"] is not None]
    return {
        "turns": n, "completed": sum(r["status"] == "completed" for r in rows),
        "cancelled": sum(r["status"] == "cancelled" for r in rows),
        "waiting": sum(r["status"] == "awaiting_confirmation" for r in rows),
        "errors": sum(r["status"] == "error" for r in rows),
        "search_turns": sum(r["searched"] for r in rows), "card_turns": len(cards),
        "first_card_p95_ms": percentile(cards), "elapsed_p95_ms": percentile([r["ms"] for r in rows]),
        "known_tokens": len(tokens), "tokens": sum(tokens) if n and len(tokens) == n else None,
        "known_costs": len(costs), "cost_usd": sum(costs) if n and len(costs) == n else None,
        "quote_turns": sum(r["batches"] > 0 for r in rows),
        "batches_p95": percentile([r["batches"] for r in rows if r["batches"]]),
        **{k: sum(r[k] for r in rows) for k in ("batches", "sku_count", "duplicates", "quote_errors", "tool_errors")},
    }


class TurnWindow:
    def __init__(self, size=1000):
        self._rows = deque(maxlen=size)
        self._lock = Lock()

    def finish(self, turn, status):
        if turn.closed:
            return
        turn.closed = True
        row = dict(status=status, delegated=turn.delegated, searched=turn.searched,
                   ms=(perf_counter() - turn.started) * 1000, card_ms=turn.first_card_ms,
                   tokens=turn.tokens, cost=turn.cost, batches=turn.batches, sku_count=turn.sku_count,
                   duplicates=turn.sku_count - len(turn.distinct), quote_errors=turn.quote_errors,
                   tool_errors=turn.tool_errors)
        turn.distinct.clear()
        with self._lock:
            self._rows.append(row)

    def snapshot(self):
        with self._lock:
            rows = list(self._rows)
        return {"capacity": self._rows.maxlen, "all": summarize(rows),
                "direct": summarize([r for r in rows if not r["delegated"]]),
                "delegated": summarize([r for r in rows if r["delegated"]])}
