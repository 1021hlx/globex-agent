"""隔离契约覆盖 MCP 发现、二次授权核对、调用记录与教学报价。"""
from contextlib import asynccontextmanager
import io
import json
from types import SimpleNamespace
import zipfile

from fastapi import FastAPI
from agentscope.message import ToolResultState
import httpx
import pytest

from app.application.connector_catalog import find_connectors
from app.application.extension_service import ExtensionService
from app.application.tools.extension_tools import build_extension_tools
from app.domain.extensions import content_hash
from app.infrastructure.context import CommerceContext, CommerceContextSnapshot
from app.infrastructure.extension_import import inspect_extension_zip
from app.infrastructure.extension_store import ExtensionStore
from app.infrastructure.identity import IdentityPolicy
from app.presentation.extensions import register_extension_routes
from examples.extensions.benchmark_discovery import benchmark
from scripts.extensions.build_teaching_mcp import MANIFEST, package, policy
from scripts.extensions.teaching_quotes import TOOLS, handle, quote


@pytest.fixture
def shop(tmp_path):
    store = ExtensionStore(tmp_path / "extensions.db")
    service = ExtensionService(store, None)
    identity = store.save("alice", MANIFEST, package=package())["id"]
    path = tmp_path / "connector-policies.json"
    path.write_text(json.dumps(policy()))
    scope = "alice", identity, 1, "main"
    binding = service.connector_binding(*scope)
    store_key = "alice", identity, binding["component"], binding["hash"]
    service.connectors.bindings.checked(*store_key, binding["revision"], TOOLS)
    binding = service.connector_binding(*scope)
    service.approve_connector(*scope, binding["revision"], binding["catalog_hash"], [t["name"] for t in TOOLS])
    return service, scope, path


def activate_fixture(service, identity):
    # 仅在临时库模拟已启用的快照，不伪造评测凭据，也不修改产品启用条件。
    with service.store.transaction() as db:
        db.execute("UPDATE extension_heads SET active_version=1, grants=? WHERE id=?",
                   (json.dumps(MANIFEST.permissions()), identity))
    return service.store.active_components("alice")[0]


async def test_summary_and_policy_ranking():
    report = await benchmark()
    assert report["positive_top1"] == 8 and report["negatives_empty"] == 2
    assert not report["revoked_visible"] and report["unfiltered_bytes"] < 1000


async def test_select_schema_and_revoke(shop):
    service, scope, path = shop
    component = activate_fixture(service, scope[1])
    tools = {t.name: t for t in build_extension_tools(service, None, None, None, None)}
    discover = tools["discover_extensions"]
    token = CommerceContext.set(CommerceContextSnapshot("demo", "alice", "CN", "CNY"))
    try:
        summary = (await discover.call(query="寄到德国多少钱")).content[0].text
        assert "inputSchema" not in summary and "shipping_quote" in summary
        params = dict(extension_id=component["id"], version="1", tool="shipping_quote")
        detail = json.loads((await discover.call(**params)).content[0].text)
        assert "ship_to" in detail["connector"]["inputSchema"]["required"]
        path.write_text("{}")
        assert not json.loads((await discover.call()).content[0].text)["connectors"]
        assert "error" in json.loads((await discover.call(**params)).content[0].text)
        assert "error" in json.loads((await tools["invoke_extension_connector"].call(
            **params, arguments={})).content[0].text)
    finally:
        CommerceContext.reset(token)


def test_paging_scope_and_version(shop):
    service, scope, _ = shop
    activate_fixture(service, scope[1])
    assert not find_connectors(service, "bob", "")["connectors"]
    with pytest.raises(ValueError):
        find_connectors(service, "alice", "", extension_id="x", version="3", tool="x")
    with pytest.raises(ValueError):
        find_connectors(service, "alice", "", offset=-1)
    assert not find_connectors(service, "alice", "", offset=12)["connectors"]


def test_page_boundary_and_retention(shop, monkeypatch):
    service, scope, _ = shop
    component = activate_fixture(service, scope[1])
    names = [f"tool_{n:02}" for n in range(15)]
    binding = {"approved": names, "permitted_tools": names,
               "tools": [{"name": name, "inputSchema": {}} for name in reversed(names)]}
    monkeypatch.setattr(service, "connector_binding", lambda *a, **kw: binding)
    first = find_connectors(service, "alice", "")
    second = find_connectors(service, "alice", "", first["next_offset"])
    assert first["next_offset"] == 12 and second["next_offset"] is None
    assert [t["name"] for page in (first, second) for t in page["connectors"][0]["tools"]] == names
    key = component["id"].split("-")[-1]
    for i in range(101):
        service.connectors.bindings.record("alice", scope[1], key, "shipping_quote", "trial", "success", i)
    assert [c["elapsed_ms"] for c in service.connector_calls(*scope)["calls"]] == list(range(100, 80, -1))
    with service.store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM extension_connector_calls").fetchone()[0] == 100


@pytest.mark.parametrize("remote_error", [True, False])
async def test_active_agent_result_and_audit(shop, monkeypatch, remote_error):
    service, scope, _ = shop
    component = activate_fixture(service, scope[1])

    async def catalog():
        return TOOLS

    async def call_tool(name, arguments):
        content = SimpleNamespace(type="text", text="untrusted-output")
        return SimpleNamespace(isError=remote_error, content=[content])

    @asynccontextmanager
    async def connection(manifest, binding):
        assert binding["active"]
        yield SimpleNamespace(catalog=catalog, _session=SimpleNamespace(call_tool=call_tool))

    monkeypatch.setattr(service.connectors, "connection", connection)
    tools = {t.name: t for t in build_extension_tools(service, None, None, None, None)}
    token = CommerceContext.set(CommerceContextSnapshot("demo", "alice", "CN", "CNY"))
    try:
        result = await tools["invoke_extension_connector"].call(
            extension_id=component["id"], version="1", tool="convert_currency",
            arguments={"amount_minor": 100, "from_currency": "USD", "to_currency": "CNY"})
        assert result.state == (ToolResultState.ERROR if remote_error else ToolResultState.SUCCESS)
        assert json.loads(result.content[0].text)["authority"] == "untrusted_connector_output"
        row = service.connector_calls(*scope)["calls"][0]
        assert row["origin"] == "agent" and row["status"] == ("tool_error" if remote_error else "success")
        assert "untrusted-output" not in str(row)
    finally:
        CommerceContext.reset(token)


@pytest.mark.parametrize("stage", ["before", "after"])
async def test_policy_revoked_during_invocation(shop, monkeypatch, stage):
    service, scope, path = shop
    calls = []

    async def catalog():
        if stage == "before":
            path.write_text("{}")
        return TOOLS

    async def call_tool(name, arguments):
        calls.append(name)
        path.write_text("{}")
        return SimpleNamespace(isError=False, content=[])

    @asynccontextmanager
    async def connection(*args):
        yield SimpleNamespace(catalog=catalog, _session=SimpleNamespace(call_tool=call_tool))

    monkeypatch.setattr(service.connectors, "connection", connection)
    with pytest.raises(ValueError, match="授权已变化"):
        await service.invoke_connector(*scope, "convert_currency",
                                       {"amount_minor": 100, "from_currency": "EUR", "to_currency": "CNY"})
    assert len(calls) == int(stage == "after")
    assert service.connector_calls(*scope)["calls"][0]["status"] == "denied"


async def test_private_call_history(shop):
    service, scope, _ = shop
    for name in ("private-input", "convert_currency"):
        with pytest.raises(ValueError):
            await service.invoke_connector(*scope, name, {"private-input": "secret"})
    api = FastAPI()
    auth = IdentityPolicy(mode="hmac", secret="synthetic-test-secret-32-characters-only")
    api.state.identity_policy = auth
    register_extension_routes(api, lambda: service)
    url = f"/commerce/extensions/{scope[1]}/connector/calls?buyer_id="
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://test") as client:
        client.headers["Authorization"] = "Bearer " + auth.issue("alice")
        assert (await client.post(url + "bob", json={"expected_revision": 1})).status_code == 403
        response = await client.post(url + "alice", json={"expected_revision": 1})
        assert [c["status"] for c in response.json()["calls"]] == ["invalid", "denied"]
        assert "private-input" not in response.text and "secret" not in response.text
        client.headers["Authorization"] = "Bearer " + auth.issue("bob")
        assert (await client.post(url + "bob", json={"expected_revision": 1})).status_code == 404


def test_active_code_does_not_follow_draft(shop):
    service, scope, _ = shop
    component = activate_fixture(service, scope[1])
    draft = io.BytesIO()
    with zipfile.ZipFile(draft, "w") as archive:
        archive.writestr("globex-extension.json", MANIFEST.model_dump_json())
        archive.writestr("server.py", b"# new draft")
    updated = service.store.save("alice", MANIFEST, identity=scope[1], expected_revision=1,
                                 package=draft.getvalue())
    key = component["id"].split("-")[-1]
    files = service.store.active_connector_files("alice", scope[1], updated["revision"], key, component["content_hash"])
    assert files == inspect_extension_zip(package())[1]
    with pytest.raises(ValueError):
        service.store.active_connector_files("alice", scope[1], updated["revision"], key, content_hash({}))


def test_prices_and_unavailable_delivery():
    assert quote("convert_currency", dict(amount_minor=100, from_currency="USD", to_currency="CNY"))["amount_minor"] == 710
    value = quote("shipping_quote", dict(subtotal_minor=156000, currency="CNY", target_currency="EUR",
                                         ship_to="EU", quantity=2, category="数码配件"))
    assert value["freight_major"] == 15.38 and value["tariff_major"] == 6
    assert value["landed_total_minor"] == 22138 and value["delivery_days"] is None and not value["live"]


@pytest.mark.parametrize("bad", [{"amount_minor": True}, {"amount_minor": -1}, {"amount_minor": 1.1},
                                 {"from_currency": "XXX"}, {"address": "private-input"}])
def test_server_rejects_bad_input(bad):
    params = {"name": "convert_currency", "arguments": {
        "amount_minor": 100, "from_currency": "EUR", "to_currency": "CNY", **bad}}
    result = handle({"method": "tools/call", "params": params})
    assert result["isError"] and "private-input" not in str(result)
