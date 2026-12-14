"""将有版本和来源指纹的教学资料发布到全新隔离库，不读取作者运行数据。"""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


RESOURCE_DIR = Path("knowledge/teaching-v1")
MANIFEST_SHA256 = "0b3b9d6d6426655fd4656d4bb3647818091a1a5482279ad8d9085b1f82e0e4bd"
REVIEWER = "globex-teaching-package-validator"
REVIEW_NOTES = (
    "本机教学初始化：校验版本、文件哈希、品类覆盖、段落性质和来源边界。"
    "仅发布隔离教学资料，不是人工领域专家复核、法规核验或真实经营事实审核。"
)
TEACHING_NOTICE = "【教学练习，非真实行情或法规结论】"


def _load(project: Path) -> tuple[dict, list[dict], dict]:
    from knowledge.parser import parse_document

    root = project / RESOURCE_DIR
    manifest_path = root / "manifest.json"
    if manifest_path.is_symlink() or root.is_symlink():
        raise RuntimeError("教学知识资源不能是符号链接。")
    try:
        raw = manifest_path.read_bytes()
        if sha256(raw).hexdigest() != MANIFEST_SHA256:
            raise RuntimeError("教学知识清单指纹不匹配，请恢复同一发行版本，不能跳过校验。")
        manifest = json.loads(raw)
        if manifest["schema"] != "globex.teaching-knowledge/1":
            raise RuntimeError("教学知识清单版本不受支持。")
        documents = []
        identities = set()
        paragraph_count = 0
        for entry in manifest["documents"]:
            name = entry["contentFile"]
            if Path(name).name != name:
                raise RuntimeError("教学知识清单包含越界路径。")
            path = root / name
            if path.is_symlink():
                raise RuntimeError("教学知识正文不能是符号链接。")
            content = path.read_bytes()
            if sha256(content).hexdigest() != entry["sha256"]:
                raise RuntimeError(f"教学知识文件指纹不匹配：{name}")
            identity = (entry["knowledgeSpace"], entry["categoryId"])
            if identity in identities:
                raise RuntimeError("教学知识清单包含重复的空间与品类。")
            identities.add(identity)
            source = {
                "sourceId": f"globex-teaching:{manifest['version']}:{entry['documentId']}",
                "sourceKind": "teaching",
                "verificationStatus": "teaching_package_integrity_checked",
                "sourcePath": (RESOURCE_DIR / name).as_posix(),
                "sha256": entry["sha256"],
                "derivedFrom": manifest["sourceRoot"] + "/" + entry["sourceFile"],
                "derivedFromSha256": entry["sourceSha256"],
                "note": REVIEW_NOTES,
            }
            document = {
                **{key: entry[key] for key in ("documentId", "knowledgeSpace", "categoryId", "title", "scope", "paragraphMetadata")},
                "taxonomyVersion": manifest["taxonomyVersion"],
                "content": content.decode("utf-8"), "language": "zh-CN",
                "visibility": "public", "kind": "PROCEDURE",
                "sourceRefs": [source], "review": {"status": "draft"},
            }
            parsed = parse_document(document)
            if len(parsed["paragraphs"]) != entry["paragraphCount"]:
                raise RuntimeError("教学知识段落数不匹配。")
            for paragraph in parsed["paragraphs"]:
                if (not paragraph["text"].startswith(TEACHING_NOTICE)
                        or paragraph["kind"] in {"OFFICIAL_RULE", "MARKET_SNAPSHOT"}
                        or any(s.get("sourceKind") != "teaching" or s.get("url") for s in paragraph["sourceRefs"])
                        or paragraph["kind"] == "CASE" and paragraph.get("caseType") != "teaching"):
                    raise RuntimeError("教学知识包含未经声明的非教学事实，拒绝初始化。")
            paragraph_count += len(parsed["paragraphs"])
            documents.append(document)
        if (len(documents) != manifest["documentCount"] or len(documents) != 32
                or len({category for _, category in identities}) != 16
                or paragraph_count != manifest["paragraphCount"]):
            raise RuntimeError("教学知识品类或文档覆盖不完整。")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("教学知识资源缺失或损坏，请恢复 knowledge/teaching-v1。") from exc
    summary = {
        "version": manifest["version"], "document_count": len(documents),
        "category_count": 16, "paragraph_count": paragraph_count,
        "manifest_sha256": MANIFEST_SHA256,
        "retrieval_mode": "lexical_only", "usage": "isolated-local-teaching-only",
    }
    return manifest, documents, summary


def knowledge_manifest(project: Path) -> dict:
    """完整校验资源并返回可持久化的版本摘要，不读取或修改任何业务库。"""
    return _load(project)[2]


def seed_teaching_knowledge(service, project: Path) -> dict:
    """只对新库写入教材，使用正式草稿和发布 API，保留审校与来源记录。"""
    from knowledge.auth import Principal, SPACES

    _, documents, summary = _load(project)
    if service.models is not None:
        raise RuntimeError("教学初始化必须离线完成；知识模型与重建索引需另行显式配置。")
    # 防止调用者把初始化器用于已有租户；只读确认全库，不更新发布表绕过 API。
    with service.repository.read() as db:
        if db.execute("SELECT count(*) FROM documents").fetchone()[0]:
            raise RuntimeError("知识库已有文档，教学初始化不会覆盖、追加或重新发布。")
    principal = Principal(REVIEWER, "admin", frozenset(SPACES), "workspace-main")
    for document in documents:
        saved = service.save_document(document, principal)
        service.publish_document(saved["documentId"], {
            "expectedRevision": saved["revision"],
            "reviewedBy": REVIEWER, "reviewNotes": REVIEW_NOTES,
        }, principal)
    return summary


def validate_teaching_knowledge(database_path: Path, project: Path) -> dict:
    """只读检查教材的实际发布状态与内容，不创建丢失的数据库。"""
    _, documents, summary = _load(project)
    if database_path.is_symlink() or not database_path.is_file():
        raise RuntimeError("教学知识库缺失或为符号链接；不会创建空库代替。")
    try:
        with closing(sqlite3.connect(database_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            for document in documents:
                row = db.execute(
                    "SELECT d.space,d.category_id,d.published_revision,d.withdrawn,r.body "
                    "FROM documents d LEFT JOIN revisions r "
                    "ON r.document_id=d.id AND r.revision=d.published_revision WHERE d.id=?",
                    (document["documentId"],),
                ).fetchone()
                if (row is None or row[2] is None or row[3]
                        or row[:2] != (document["knowledgeSpace"], document["categoryId"])):
                    raise RuntimeError("教学知识未完整发布或已被撤回，请保留现有库排查。")
                body = json.loads(row[4])
                sources = body.get("sourceRefs", [])
                if (body.get("content") != document["content"]
                        or sources != document["sourceRefs"]
                        or body.get("paragraphMetadata") != document["paragraphMetadata"]):
                    raise RuntimeError("教学知识的已发布内容与发行教材不一致，请保留现有库排查。")
    except (sqlite3.Error, ValueError, TypeError) as exc:
        raise RuntimeError("教学知识库不可读取或结构不完整；不会自动重建。") from exc
    return summary
