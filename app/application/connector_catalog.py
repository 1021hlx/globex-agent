"""从当前买家已启用的组件中按需读取 MCP 工具，不访问远端。"""
import re

INTENTS = (
    ("运费", "物流", "配送", "邮费", "寄到", "寄往", "shipping", "logistics", "freight"),
    ("汇率", "换汇", "换算", "兑换", "币种", "currency", "exchange", "外汇"),
)
PAGE_SIZE = 12


def visible_tools(binding):
    allowed = set(binding["approved"]).intersection(binding["permitted_tools"])
    return [t for t in binding["tools"] if t["name"] in allowed]


def rank(query, tool, metadata):
    if not query:
        return 1
    name = tool["name"].casefold()
    text = name + " " + (tool.get("description") or "").casefold()
    if query == name:
        return 6
    if query in text:
        return 5
    for words in INTENTS:
        if any(w in query for w in words) and any(w in text for w in words):
            return 4
    if query in metadata:
        return 3
    if any(w in text for w in re.findall(r"[a-z0-9]{3,}", query)):
        return 2
    return 0


def find_connectors(service, buyer, query, offset=0, extension_id="", version="", tool=""):
    exact = any((extension_id, version, tool))
    if exact and not all((extension_id, version, tool)):
        raise ValueError("读取参数格式需要连接器 ID、版本和工具名")
    if offset < 0 or len(query) > 256:
        raise ValueError("分页位置或检索词长度不合法")
    query = query.strip().casefold()
    if re.search(r"(美元|欧元|日元|人民币|英镑)换(成)?(美元|欧元|日元|人民币|英镑)", query):
        query = "换汇"
    matches = []
    for item in service.store.active_components(buyer, kind="connector"):
        if exact and (extension_id, version) != (item["id"], item["version"]):
            continue
        try:
            binding = service.connector_binding(buyer, item["parent_id"], item["grant_revision"], item["id"], active=True)
        except (ValueError, LookupError):
            continue
        manifest = item["manifest"]
        metadata = " ".join([manifest["name"], manifest["description"], *manifest.get("tags", [])]).casefold()
        for candidate in visible_tools(binding):
            if exact:
                if candidate["name"] == tool:
                    return {"connector": {"id": extension_id, "version": version, "tool": tool,
                                          "inputSchema": candidate["inputSchema"]}}
                continue
            score = rank(query, candidate, metadata)
            if score:
                summary = {"name": candidate["name"], "description": (candidate.get("description") or "")[:160]}
                matches.append((-score, item["id"], candidate["name"], item["version"], manifest["name"], summary))
    if exact:
        raise ValueError("工具不可用或版本已变化，请重新发现")
    matches.sort(key=lambda m: m[:3])
    connectors = {}
    for _, identity, _, rev, name, summary in matches[offset:offset + PAGE_SIZE]:
        entry = connectors.setdefault(identity, {"id": identity, "version": rev, "name": name, "tools": []})
        entry["tools"].append(summary)
    return {"connectors": list(connectors.values()),
            "next_offset": offset + PAGE_SIZE if offset + PAGE_SIZE < len(matches) else None}
