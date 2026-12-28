"""受信后端网关连接统一交易中心；订单、报价与库存均不在本进程回退。"""
from __future__ import annotations

import asyncio
from dataclasses import asdict
import hashlib
import json
import logging
from pathlib import Path
import uuid
import aiosqlite

from commerce.sdk import AsyncClient as SDKClient, CommerceError as SDKError

from app.domain.order.ports.trade_store import TradeStoreError
from app.infrastructure.turn_diagnostics import current_turn


class CommerceError(TradeStoreError):
    def __init__(self, code: str, message: str, status: int = 503, details: dict | list | None = None) -> None:
        self.http_status = status
        self.details = details
        super().__init__(code, message)


class CommerceClient:
    """保留G错误与买家结果合同，网络边界由公共SDK负责。"""
    def __init__(self, base_url: str, token: str, *, transport=None) -> None:
        try:
            self._sdk=SDKClient(base_url,token,transport=transport,timeout=20.0,max_response_bytes=8*1024*1024)
        except SDKError as error:
            raise ValueError(error.message) from None

    async def rpc(self, op: str, buyer_id: str, session_id: str = "", params: dict | None = None):
        try:
            result=await self._sdk.buyer_rpc(op,buyer_id=buyer_id,session_id=session_id,params=params)
        except SDKError as error:
            raise CommerceError(error.code,error.message,error.status_code,error.details) from None
        if not isinstance(result,dict):
            raise CommerceError("COMMERCE_INVALID_RESPONSE","交易中心回执缺少买家权威结果",502)
        return result

    async def close(self):
        await self._sdk.aclose()


class PendingPreparations:
    """仅保存未收到回执的动作指纹和随机请求号，不保存地址或交易正文。"""

    def __init__(self, path: Path):
        self.path = path

    async def claim(self, key: str) -> str:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.path, timeout=10) as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute("CREATE TABLE IF NOT EXISTS pending_preparations "
                             "(fingerprint TEXT PRIMARY KEY, request_id TEXT NOT NULL)")
            await db.execute("INSERT OR IGNORE INTO pending_preparations VALUES (?,?)",
                             (key, "globex-" + uuid.uuid4().hex))
            async with db.execute("SELECT request_id FROM pending_preparations WHERE fingerprint=?", (key,)) as cur:
                request_id, = await cur.fetchone()
            await db.commit()
            return request_id

    async def release(self, key: str, request_id: str):
        async with aiosqlite.connect(self.path, timeout=10) as db:
            # 迟到的旧请求不能清除下一次主动购买的请求号。
            await db.execute("DELETE FROM pending_preparations WHERE fingerprint=? AND request_id=?", (key, request_id))
            await db.commit()


class RemoteConfirmationService:
    remote = True

    def __init__(self, client: CommerceClient, *, bus=None, pending_path: Path | None = None):
        self.client, self._bus = client, bus
        self._store = PendingPreparations(pending_path) if pending_path else None
        self._pending: dict[str, str] = {}

    async def _prepare(self, op, buyer, session, params, request_id=None):
        key = None
        if request_id is not None:
            if not isinstance(request_id, str) or not 1 <= len(request_id.strip()) <= 128:
                raise ValueError("请求标识无效")
        else:
            key = hashlib.sha256(json.dumps([op, buyer, session, params], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            request_id = (await self._store.claim(key) if self._store else
                          self._pending.setdefault(key, "globex-" + uuid.uuid4().hex))
        result = await self.client.rpc(op, buyer, session, {**params, "request_id": request_id})
        if key is not None:
            confirmation = result.get("confirmation")
            if not isinstance(confirmation, dict) or not confirmation.get("confirmation_id"):
                raise CommerceError("COMMERCE_INVALID_RESPONSE", "确认回执不完整，请使用同一请求重试", 502)
            if self._store:
                await self._store.release(key, request_id)
            elif self._pending.get(key) == request_id:
                self._pending.pop(key)
        self._publish(session, "confirmation.required", result)
        return result

    def _publish(self, session, event, result):
        if self._bus is not None and isinstance(result.get("confirmation"), dict):
            try:
                self._bus.publish(session, event, {"confirmation": result["confirmation"]})
            except Exception:
                # 已提交的中央交易不因本地通知失败而改报失败，可通过原凭证刷新。
                logging.getLogger(__name__).warning("中央确认已返回，本地通知未送达；可刷新确认状态")

    async def prepare_order(self, buyer_id, session_id, items, shipping_address, *, request_id=None, shop_id=None):
        return await self._prepare("prepare_order", buyer_id, session_id,
            {"items": [asdict(item) for item in items], "shipping_address": asdict(shipping_address), **({"shop_id":shop_id} if shop_id is not None else {})}, request_id)

    async def prepare_cancel(self, buyer_id, session_id, order_id, reason, *, request_id=None):
        return await self._prepare("prepare_cancel", buyer_id, session_id,
            {"order_id": order_id, "reason": reason}, request_id)

    async def resolve(self, confirmation_id, buyer_id, session_id, snapshot_hash, approved):
        if type(approved) is not bool: raise ValueError("确认决定必须为布尔值")
        result = await self.client.rpc("resolve_confirmation", buyer_id, session_id,
            {"confirmation_id": confirmation_id, "snapshot_hash": snapshot_hash, "approved": approved})
        self._publish(session_id, "confirmation.resolved", result)
        return result

    async def get(self, confirmation_id, buyer_id, session_id):
        return await self.client.rpc("get_confirmation", buyer_id, session_id, {"confirmation_id": confirmation_id})

    async def list(self, buyer_id, session_id, limit=20):
        return await self.client.rpc("list_confirmations", buyer_id, session_id, {"limit": limit})

    async def has_pending(self, buyer_id, session_id):
        try:
            result = await self.client.rpc("has_pending_confirmation", buyer_id, session_id)
        except CommerceError as error:
            if error.code != "UNKNOWN_OPERATION":
                raise
            # 外部旧版接口可能截断未决记录。满页时绝不能据此允许删除。
            rows = (await self.list(buyer_id, session_id, limit=100))["confirmations"]
            if not isinstance(rows, list) or len(rows) >= 100:
                raise ValueError("交易中心未提供完整确认状态") from error
            return any(row["status"] == "pending" and not row.get("expired") for row in rows)
        if type(result.get("pending")) is not bool:
            raise ValueError("交易确认状态无效")
        return result["pending"]

    async def agent_state(self, buyer_id, session_id):
        return await self.client.rpc("agent_state", buyer_id, session_id)


class RemoteTradeStore:
    remote = True

    def __init__(self, client: CommerceClient):
        self.client = client

    async def ready(self):
        await self.get_inventory([])

    async def initialize_inventory(self, products):
        raise CommerceError("COMMERCE_SEED_FORBIDDEN", "统一交易模式禁止用目录种子初始化库存", 409)

    async def get_inventory(self, sku_ids=None):
        return await self.client.rpc("get_inventory", "catalog", params={"sku_ids": sku_ids})

    async def get_offers(self, items):
        async def request(batch):
            turn = current_turn.get()
            if turn:
                turn.batch(batch)
            try:
                response = await self.client.rpc("offers", "catalog", params={"items": batch})
                if not isinstance(response.get("items"), list):
                    raise CommerceError("COMMERCE_INVALID_RESPONSE", "交易中心报价列表无效")
                return response["items"]
            except Exception:
                if turn and not turn.closed:
                    turn.quote_errors += 1
                raise

        batches = [items[index:index + 200] for index in range(0, len(items), 200)]
        result = []
        # 有界并发，避免全目录启动时逐条读取或无限并发。
        for offset in range(0, len(batches), 4):
            replies = await asyncio.gather(*(request(batch) for batch in batches[offset:offset + 4]))
            for reply in replies:
                result.extend(reply)
        return result

    async def get_order(self, order_id, *, buyer_id):
        return await self.client.rpc("get_order", buyer_id, params={"order_id": order_id})

    async def list_orders(self, *, buyer_id, status=None, offset=0, limit=20):
        return await self.client.rpc("list_orders", buyer_id, params={"status": status, "offset": offset, "limit": limit})


def build_trade_services(settings, bus):
    client = CommerceClient(settings.commerce_service_url, settings.commerce_buyer_token)
    data_dir = getattr(settings, "data_dir", None)
    return RemoteTradeStore(client), RemoteConfirmationService(
        client, bus=bus, pending_path=Path(data_dir) / "pending_preparations.db" if data_dir else None)
