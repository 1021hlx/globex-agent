"""教学工作台使用隔离注册表，禁止影响已有部署、会话和其他运行模式。"""
import json
from pathlib import Path
import sqlite3

import pytest

from app.infrastructure.prompt_registry import PromptContractChanged, PromptRegistry, toolset_contract
from scripts import local_dev

PROMPT = Path(__file__).resolve().parents[1] / "app/application/prompts/globex.yml"


def fixture(tmp_path):
    path = tmp_path / "globex/prompts/registry.sqlite3"
    old = PromptRegistry(path, {"schema": 1, "source_files": {"old.py": "previous"}})
    version = old.bootstrap(PROMPT)["effective_version"]["version_id"]
    old._assign("existing", "synthetic")
    return old, version


def test_teaching_candidate_requires_explicit_action_and_is_idempotent(tmp_path):
    from scripts.teaching_prompt import teaching_pin
    old, source = fixture(tmp_path)
    before = old.path.read_bytes()
    with pytest.raises(RuntimeError, match="rebind"):
        teaching_pin(tmp_path, tmp_path, {})
    assert old.path.read_bytes() == before
    pinned = teaching_pin(tmp_path, tmp_path, {}, apply=True)
    assert pinned and pinned != source
    assert teaching_pin(tmp_path, tmp_path, {}) == teaching_pin(tmp_path, tmp_path, {}, apply=True) == pinned
    backups = list(tmp_path.rglob("registry-before.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as db:
        assert db.execute("SELECT count(*) FROM prompt_versions").fetchone()[0] == 1
    with sqlite3.connect(old.path) as db:
        assert db.execute("SELECT baseline FROM prompt_deployments").fetchall() == [(source,)]
        assert db.execute("SELECT version_id FROM prompt_assignments").fetchall() == [(source,)]
    local = PromptRegistry(old.path, toolset_contract(tmp_path), pinned_version=pinned)
    assert local._assign("new", "synthetic")["version_id"] == pinned
    with pytest.raises(PromptContractChanged):
        local._assign("existing", "synthetic")
    with pytest.raises(RuntimeError, match="rebind"):
        teaching_pin(tmp_path, tmp_path, {"TAVILY_API_KEY": "synthetic"})
    local.revoke(pinned, "test")
    with pytest.raises(ValueError, match="撤销"):
        teaching_pin(tmp_path, tmp_path, {})


def test_no_pin_on_fresh_or_compatible_registry_and_no_arbitrary_override(tmp_path):
    from scripts.teaching_prompt import teaching_pin
    assert not teaching_pin(tmp_path, tmp_path, {})
    assert not list(tmp_path.iterdir())
    old, version = fixture(tmp_path)
    marker = tmp_path / "prompt-binding.json"
    marker.write_text(json.dumps({"candidate_version": version}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="rebind"):
        teaching_pin(tmp_path, tmp_path, {})
    marker.unlink()
    teaching_pin(tmp_path, tmp_path, {}, apply=True)
    old.revoke(version, "test")
    with pytest.raises(ValueError, match="撤销"):
        teaching_pin(tmp_path, tmp_path, {})
    other = tmp_path / "compatible"
    PromptRegistry(other / "globex/prompts/registry.sqlite3", toolset_contract(tmp_path)).bootstrap(PROMPT)
    assert not teaching_pin(tmp_path, other, {})


def test_frontend_only_receives_local_proxy_and_os_environment():
    env = local_dev.child_environment({
        "LLM_API_KEY": "secret", "PROMPT_PIN_VERSION": "test", "VITE_PRIVATE": "secret",
        "COMMERCE_BUYER_TOKEN": "secret", "CUSTOM_SECRET": "secret", "PATH": "test-path",
        "API_PROXY_TARGET": "http://127.0.0.1:9210",
    }, "frontend")
    assert env == {"PATH": "test-path", "API_PROXY_TARGET": "http://127.0.0.1:9210"}


def test_teaching_never_pins_over_an_active_experiment(tmp_path):
    from scripts.teaching_prompt import teaching_pin
    old, version = fixture(tmp_path)
    with old._transaction() as db:
        old._deploy(db, version, version, 5000, "synthetic", "test", {})
    with pytest.raises(RuntimeError, match="分组实验"):
        teaching_pin(tmp_path, tmp_path, {}, apply=True)
    assert not (tmp_path / "prompt-binding.json").exists()
    assert not (tmp_path / "backups").exists()


def test_combined_status_checks_four_services_without_reading_settings(monkeypatch, tmp_path):
    checked = []
    monkeypatch.setattr(local_dev, "healthy", lambda port, path: checked.append((port, path)) or True)
    assert local_dev.main(["status", "--with-frontend"], project=tmp_path) == 0
    assert checked == [(8203, "/v1/health"), (8204, "/health"), (8200, "/health"), (5283, "/__evaluations")]
    assert local_dev.main(["rebind", "--demo"], project=tmp_path) == 1
    assert local_dev.main(["start", "--external", "--with-frontend"], project=tmp_path) == 1
    assert not list(tmp_path.iterdir())
