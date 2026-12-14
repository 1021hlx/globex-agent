"""以独立读本检查生成、源码漂移、记录持久化和 HTTP 边界。"""
import http.client
import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".agents/skills/project-source-tutor"
sys.path.insert(0, str(SKILL / "scripts"))
import tutor


@pytest.fixture
def sample(tmp_path):
    book = tmp_path / "source-study" / "demo"
    tutor.init(book, "独立示例")
    text = tutor.read(SKILL / "references/book.md").split("~~~~markdown\n")[1].split("~~~~")[0]
    (book / "lessons/01.md").write_text(text, encoding="utf-8")
    (tmp_path / "demo.py").write_text("def plus_one(n):\n    return n + 1\n", encoding="utf-8")
    return book


def test_reuse_and_drift(sample, tmp_path):
    assert tutor.library(sample, tmp_path)["lessons"][0]["first"] == 1
    with pytest.raises(FileExistsError):
        tutor.init(sample, "不能覆盖")
    (tmp_path / "demo.py").write_text("pass\n", encoding="utf-8")
    with pytest.raises(ValueError, match="源码位置"):
        tutor.library(sample, tmp_path)


def test_progress(sample):
    path = sample / "PROGRESS.md"
    path.write_text(tutor.read(path) + "保留的回答", encoding="utf-8")
    for kind in ("done", "stars", "passed"):
        tutor.update(sample, tutor.library(sample), {"id":"01","type":kind,"value":True})
        assert tutor.library(sample)["state"][kind] == ["01"]
    tutor.update(sample, tutor.library(sample), {"id":"01","type":"done","value":False})
    assert not tutor.library(sample)["state"]["done"]
    assert tutor.read(path).endswith("保留的回答")
    assert "<script>" not in tutor.render("<script>alert(1)</script>")


def test_globex():
    data = tutor.library(ROOT / "source-study/globex", ROOT)
    assert len(data["lessons"]) >= 8


def test_http(sample):
    server = tutor.ThreadingHTTPServer(("127.0.0.1", 0), tutor.Reader)
    server.book = sample
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        host = f"127.0.0.1:{server.server_port}"
        def request(method, path, **headers):
            conn = http.client.HTTPConnection(host, timeout=4)
            payload = json.dumps({"type":"NOTES","id":"01","value":"demo"})
            conn.request(method, path, payload, {"Content-Type":"application/json", **headers})
            response = conn.getresponse()
            response.read()
            conn.close()
            return response.status
        assert request("GET", "/book") == 200
        assert request("GET", "/../demo.py") == 404
        assert request("GET", "/book", Host="wrong.invalid") == 403
        assert request("POST", "/record") == 403
        assert request("POST", "/record", Origin="http://wrong.invalid") == 403
        assert request("POST", "/record", Origin="http://" + host) == 200
        assert tutor.read(sample / "NOTES.md").count("demo") == 1
    finally:
        server.shutdown()
        server.server_close()
