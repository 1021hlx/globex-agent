"""MCP 连接账本与受限客户端；密钥、连接验证和启用授权相互独立。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import time

from cryptography.fernet import Fernet
import httpx
from agentscope.mcp import MCPClient, HttpMCPConfig
from mcp.client.streamable_http import streamable_http_client
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from app.domain.extensions import content_hash
from app.infrastructure.extension_network import PublicHTTPTransport, validate_endpoint

MAX_TOOLS = 100
POLICY_VERSION = "mcp-public-read-v1"
BUILTIN_POLICIES = {
    "https://mcp.deepwiki.com/mcp": ["read_wiki_structure", "read_wiki_contents", "ask_wiki_question"],
}


def tool_catalog(tools):
    """目录固定描述、输入输出 Schema，不把服务端只读声明直接升级成授权。"""
    result = []
    for tool in tools:
        value = tool.model_dump(mode="json", exclude_none=True) if hasattr(tool, "model_dump") else tool
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value.get("name", "")):
            raise ValueError("MCP 工具名称不符合合同")
        schema = value.get("inputSchema", {})
        Draft202012Validator.check_schema(schema)
        def check_refs(node):
            if isinstance(node, dict):
                for key, child in node.items():
                    if key in {"$ref", "$dynamicRef"} and (not isinstance(child, str) or not child.startswith("#")):
                        raise ValueError("MCP Schema 不能加载外部引用")
                    check_refs(child)
            elif isinstance(node, list):
                for child in node:
                    check_refs(child)
        check_refs(schema)
        result.append({key: value[key] for key in ("name", "description", "inputSchema", "outputSchema", "annotations") if key in value})
    if len(result) > MAX_TOOLS or len({t["name"] for t in result}) != len(result):
        raise ValueError("MCP 工具数量过多或名称重复")
    result.sort(key=lambda t: t["name"])
    if len(json.dumps(result, ensure_ascii=False).encode()) > 256 * 1024:
        raise ValueError("MCP 工具目录超过限额")
    return result


class RestrictedMCPClient(MCPClient):
    @asynccontextmanager
    async def _create_http_client(self):
        config = self.mcp_config
        async with httpx.AsyncClient(transport=PublicHTTPTransport(config.url), trust_env=False,
                headers=config.headers, timeout=15, follow_redirects=False) as client:
            async with streamable_http_client(config.url, http_client=client) as streams:
                yield streams

    async def catalog(self):
        result, cursor, seen = [], None, set()
        for _ in range(10):
            page = await self._session.list_tools(cursor=cursor)
            result.extend(page.tools)
            if len(result) > MAX_TOOLS:
                raise ValueError("MCP 工具数量超过限额")
            cursor = page.nextCursor
            if not cursor:
                self._cached_tools = result
                return tool_catalog(result)
            if cursor in seen:
                raise ValueError("MCP 工具分页游标循环")
            seen.add(cursor)
        raise ValueError("MCP 工具分页超过限额")


class ConnectorStore:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def call_schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS extension_connector_calls (
            id INTEGER PRIMARY KEY, buyer TEXT NOT NULL, parent TEXT NOT NULL,
            component TEXT NOT NULL, tool TEXT NOT NULL, origin TEXT NOT NULL,
            status TEXT NOT NULL, elapsed_ms INTEGER NOT NULL, created_at TEXT NOT NULL)""")
        db.execute("""CREATE INDEX IF NOT EXISTS connector_calls_owner
            ON extension_connector_calls(buyer,parent,component,id)""")

    def record(self, buyer, parent, component, tool, origin, status, elapsed_ms):
        # 只记录冻结目录中的工具名，不保存用户猜测的名称、参数、异常或响应。
        with self.store.transaction() as db:
            self.call_schema(db)
            scope = (buyer, parent, component)
            db.execute("""INSERT INTO extension_connector_calls
                (buyer,parent,component,tool,origin,status,elapsed_ms,created_at)
                VALUES(?,?,?,?,?,?,?,?)""", (*scope, tool, origin, status, elapsed_ms, self.store.now()))
            db.execute("""DELETE FROM extension_connector_calls WHERE id IN (
                SELECT id FROM extension_connector_calls WHERE buyer=? AND parent=? AND component=?
                ORDER BY id DESC LIMIT -1 OFFSET 100)""", scope)

    def recent(self, buyer, parent, component):
        with self.store.transaction() as db:
            self.store._get(db, buyer, parent)
            self.call_schema(db)
            return [dict(row) for row in db.execute("""SELECT tool,origin,status,elapsed_ms,created_at
                FROM extension_connector_calls WHERE buyer=? AND parent=? AND component=?
                ORDER BY id DESC LIMIT 20""", (buyer, parent, component))]

    def _cipher(self):
        path = self.store.path.parent / "connector-master.key"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as stream:
                os.chmod(path, 0o600)
                stream.write(Fernet.generate_key())
        except FileExistsError:
            pass
        return Fernet(path.read_bytes())

    @staticmethod
    def schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS extension_connectors (
            buyer TEXT NOT NULL,parent TEXT NOT NULL,component TEXT NOT NULL,hash TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,secret BLOB,tools TEXT NOT NULL DEFAULT '[]',
            approved TEXT NOT NULL DEFAULT '[]',catalog_hash TEXT NOT NULL DEFAULT '',
            verified REAL NOT NULL DEFAULT 0,status TEXT NOT NULL DEFAULT 'disconnected',
            PRIMARY KEY(buyer,parent,component,hash))""")

    def bind(self, buyer, parent, component, digest, *, token=None):
        with self.store.transaction() as db:
            self.store._get(db, buyer, parent)
            self.schema(db)
            db.execute("INSERT OR IGNORE INTO extension_connectors(buyer,parent,component,hash) VALUES(?,?,?,?)", (buyer,parent,component,digest))
            if token is not None:
                if len(token) > 8192 or any(ord(c) < 32 for c in token):
                    raise ValueError("凭据格式无效")
                encrypted = self._cipher().encrypt(token.encode()) if token else None
                db.execute("UPDATE extension_connectors SET secret=?,revision=revision+1,verified=0,status='disconnected',approved='[]' WHERE buyer=? AND parent=? AND component=? AND hash=?", (encrypted,buyer,parent,component,digest))
        return self.get(buyer,parent,component,digest)

    def get(self, buyer, parent, component, digest, *, secret=False):
        with self.store.transaction() as db:
            self.store._get(db,buyer,parent)
            self.schema(db)
            row = db.execute("SELECT * FROM extension_connectors WHERE buyer=? AND parent=? AND component=? AND hash=?", (buyer,parent,component,digest)).fetchone()
            if row is None:
                raise ValueError("连接器尚未连接")
            value = dict(row)
            ciphertext = value.pop("secret")
            value.update(tools=json.loads(value["tools"]), approved=json.loads(value["approved"]), credential_configured=bool(ciphertext))
            if secret:
                value["token"] = self._cipher().decrypt(ciphertext).decode() if ciphertext else ""
            return value

    def checked(self, buyer,parent,component,digest,revision,tools):
        with self.store.transaction() as db:
            self.schema(db)
            cursor = db.execute("""UPDATE extension_connectors SET tools=?,catalog_hash=?,verified=?,status='connected',approved='[]',revision=revision+1
                WHERE buyer=? AND parent=? AND component=? AND hash=? AND revision=?""", (json.dumps(tools,ensure_ascii=False),content_hash(tools),time.time(),buyer,parent,component,digest,revision))
            if cursor.rowcount != 1:
                raise ValueError("连接配置已变化，请重新检查")

    def approve(self,buyer,parent,component,digest,revision,catalog_hash,names):
        row = self.get(buyer,parent,component,digest)
        if row["revision"] != revision or row["catalog_hash"] != catalog_hash or row["verified"] < time.time()-3600:
            raise ValueError("连接检查已过期或目录已变化")
        if not names or len(names) != len(set(names)) or not set(names) <= {t["name"] for t in row["tools"]}:
            raise ValueError("请选择已校验目录中的工具")
        with self.store.transaction() as db:
            cursor = db.execute("UPDATE extension_connectors SET approved=?,revision=revision+1 WHERE buyer=? AND parent=? AND component=? AND hash=? AND revision=?", (json.dumps(sorted(names)),buyer,parent,component,digest,revision))
            if cursor.rowcount != 1:
                raise ValueError("连接配置已变化，请重新检查")
        return self.get(buyer,parent,component,digest)


class ConnectorGateway:
    def __init__(self, store):
        self.store, self.bindings = store, ConnectorStore(store)

    def allowed_tools(self, manifest):
        policies = dict(BUILTIN_POLICIES)
        path = self.store.path.parent / "connector-policies.json"
        if path.exists():
            policies.update(json.loads(path.read_text()))
        key = manifest.endpoint if manifest.transport == "streamable_http" else "stdio:" + content_hash(manifest.model_dump(mode="json"))
        return set(policies.get(key, []))

    @asynccontextmanager
    async def connection(self, manifest, binding):
        if manifest.transport == "stdio":
            from app.infrastructure.extension_stdio import stdio_connection
            async with stdio_connection(self.store,manifest,binding) as client:
                yield client
            return
        validate_endpoint(manifest.endpoint)
        headers = {"Authorization": "Bearer " + binding["token"]} if binding.get("token") else None
        client = RestrictedMCPClient(name="globex_connector",is_stateful=True,
            mcp_config=HttpMCPConfig(url=manifest.endpoint,headers=headers),execution_timeout=25)
        try:
            async with asyncio.timeout(40):
                await client.connect()
                yield client
        finally:
            if client.is_connected:
                await client.close()

    async def check(self,buyer,parent,component,digest,manifest):
        binding = await asyncio.to_thread(self.bindings.bind,buyer,parent,component,digest)
        private = await asyncio.to_thread(self.bindings.get,buyer,parent,component,digest,secret=True)
        async with self.connection(manifest,private) as client:
            tools = await client.catalog()
        await asyncio.to_thread(self.bindings.checked,buyer,parent,component,digest,binding["revision"],tools)
        result = await asyncio.to_thread(self.bindings.get,buyer,parent,component,digest)
        result["permitted_tools"] = sorted(self.allowed_tools(manifest))
        return result

    async def invoke(self,buyer,parent,component,digest,manifest,name,arguments,*,recheck,active=False):
        started = time.monotonic()
        scope = (buyer, parent, component, digest)
        logged_name, status = "", "denied"
        try:
            binding = await asyncio.to_thread(self.bindings.get, *scope, secret=True)
            if name not in binding["approved"] or name not in self.allowed_tools(manifest):
                raise ValueError("工具尚未获得当前账号与平台只读授权")
            tool = next((t for t in binding["tools"] if t["name"] == name), None)
            if not tool:
                raise ValueError("工具不在冻结目录中")
            logged_name, status = tool["name"], "invalid"
            if len(json.dumps(arguments, ensure_ascii=False).encode()) > 16384:
                raise ValueError("工具参数不能超过 16 KiB")
            try:
                Draft202012Validator(tool["inputSchema"]).validate(arguments)
            except ValidationError:
                raise ValueError("工具参数不符合冻结 Schema") from None

            async def confirm():
                nonlocal status
                status = "denied"
                await recheck()
                latest = await asyncio.to_thread(self.bindings.get, *scope)
                if latest["revision"] != binding["revision"] or name not in self.allowed_tools(manifest):
                    raise ValueError("连接器授权已变化，本次结果不再交付")
                status = "failed"

            status = "failed"
            binding["active"] = active
            async with self.connection(manifest,binding) as client:
                current = await client.catalog()
                if content_hash(current) != binding["catalog_hash"]:
                    status = "drift"
                    raise ValueError("MCP 工具目录已变化，请重新检查并授权")
                await confirm()
                result = await client._session.call_tool(name, arguments=arguments)
            await confirm()
            response = self._response(result, binding, name)
            status = "tool_error" if response["is_error"] else "success"
            return response
        except TimeoutError:
            status = "timeout"
            raise
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        finally:
            await asyncio.to_thread(self.bindings.record, buyer, parent, component, logged_name,
                                    "agent" if active else "trial", status, round((time.monotonic()-started)*1000))

    @staticmethod
    def _response(result, binding, name):
        # 只返回有界文本；不自动下载外链、资源或图片，不接受可执行 HTML。
        blocks = [b.text for b in result.content if getattr(b,"type",None)=="text"]
        text = "\n".join(blocks)
        if binding.get("token"):
            text = text.replace(binding["token"],"[凭据已隐藏]")
        return {"authority":"untrusted_connector_output","tool":name,"is_error":bool(result.isError),
                "text":text[:24000],"truncated":len(text)>24000,"catalog_hash":binding["catalog_hash"]}
