
"""默认开发使用教学资产，旧测试库保持独立。"""
import hashlib
import json
import os
import shutil
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from scripts import bootstrap_local, local_dev


PROJECT = Path(__file__).resolve().parents[1]


def test_direct_launchers_resolve_teaching_modules_without_pythonpath(tmp_path):
    runtime = tmp_path / 'teaching'
    for script in ('bootstrap_local.py', 'local_dev.py'):
        result = subprocess.run(
            [sys.executable, '-E', str(PROJECT / 'scripts' / script), 'init', '--runtime-dir', str(runtime)],
            cwd=tmp_path, capture_output=True, timeout=90,
        )
        assert result.returncode == 0, result.stderr
        assert (runtime / 'catalog-teaching.jsonl').is_file()
    assert (runtime / 'model.env').is_file()


def test_default_init_and_check_use_teaching_only(tmp_path, capsys):
    resources = Path('knowledge/teaching-v1')
    shutil.copytree(PROJECT / resources, tmp_path / resources)
    (tmp_path / '.env.example').touch()
    assert local_dev.main(['init'], project=tmp_path) == 0
    root = tmp_path / 'runtime/teaching'
    assert (root / 'catalog-teaching.jsonl').is_file()
    assert not (tmp_path / 'runtime/local').exists()
    assert not (tmp_path / '.env').exists()
    (root / 'model.env').write_text(
        'LLM_BASE_URL=http://127.0.0.1:8302/v1\nLLM_API_KEY=test-only\nLLM_MODEL=test\n', encoding='utf-8')
    capsys.readouterr()
    assert local_dev.main(['check'], project=tmp_path) == 0
    assert '7105' in capsys.readouterr().out


def test_teaching_publishes_full_catalog_and_keeps_existing_demo(tmp_path, monkeypatch):
    demo = tmp_path / 'local'
    bootstrap_local.initialize(PROJECT, demo=True, runtime_dir=demo)
    originals = {name: hashlib.sha256((demo / name).read_bytes()).hexdigest()
                 for name in ('config.json', 'commerce.sqlite3', 'catalog-demo.jsonl')}
    teaching = tmp_path / 'teaching'
    created = bootstrap_local.initialize(PROJECT, teaching=True, runtime_dir=teaching)
    manifest = bootstrap_local.validate_teaching_runtime(PROJECT, teaching)
    assert created['created']
    assert manifest['catalog_count'] == 3700
    assert manifest['sku_count'] == 7105
    assert manifest['knowledge']['document_count'] == 32
    assert manifest['knowledge']['category_count'] == 16
    assert manifest['knowledge']['retrieval_mode'] == 'lexical_only'
    assert bootstrap_local.load_environment(PROJECT, teaching=True, runtime_dir=teaching)['DATA_DIR'] == str(teaching / 'globex')
    assert not bootstrap_local.initialize(PROJECT, teaching=True, runtime_dir=teaching)['created']
    with pytest.raises(RuntimeError, match='模式'):
        bootstrap_local.initialize(PROJECT, teaching=True, runtime_dir=demo)
    with pytest.raises(RuntimeError, match='教学'):
        bootstrap_local.load_environment(PROJECT, runtime_dir=teaching)
    assert bootstrap_local.load_environment(PROJECT, runtime_dir=demo)['DATA_DIR'] == str(demo / 'globex')
    (tmp_path / '.env').write_text('LLM_BASE_URL=http://127.0.0.1:8301/v1\n', encoding='utf-8')
    (teaching / 'model.env').write_text('LLM_BASE_URL=http://127.0.0.1:8302/v1\n', encoding='utf-8')
    monkeypatch.setenv('EMBEDDING_API_KEY', 'normal-mode-only')
    env = local_dev.environment(tmp_path, runtime_dir=teaching, teaching=True)
    assert env['PYTHON_DOTENV_DISABLED'] == '1'
    assert env['LLM_BASE_URL'] == 'http://127.0.0.1:8302/v1'
    assert 'EMBEDDING_API_KEY' not in env
    legacy_env = local_dev.environment(tmp_path, runtime_dir=demo)
    assert legacy_env['EMBEDDING_API_KEY'] == 'normal-mode-only'
    assert originals == {name: hashlib.sha256((demo / name).read_bytes()).hexdigest()
                         for name in originals}
    with closing(sqlite3.connect(teaching / 'knowledge.sqlite3')) as db:
        assert db.execute('SELECT count(*) FROM documents WHERE published_revision IS NOT NULL').fetchone()[0] == 32


@pytest.mark.skipif(os.name != 'nt', reason='Windows DACL')
def test_teaching_config_is_private_and_rejects_widened_acl(tmp_path):
    import ntsecuritycon
    import win32security

    bootstrap_local.initialize(PROJECT, teaching=True, runtime_dir=tmp_path / 'teaching')
    config = tmp_path / 'teaching' / 'config.json'
    object_type = win32security.SE_FILE_OBJECT
    flags = win32security.DACL_SECURITY_INFORMATION
    descriptor = win32security.GetNamedSecurityInfo(str(config), object_type, flags)
    dacl = descriptor.GetSecurityDescriptorDacl()
    assert dacl.GetAceCount() == 1
    dacl.AddAccessAllowedAce(
        win32security.ACL_REVISION, ntsecuritycon.FILE_GENERIC_READ,
        win32security.CreateWellKnownSid(win32security.WinWorldSid, None),
    )
    win32security.SetNamedSecurityInfo(str(config), object_type, flags, None, None, dacl, None)
    with pytest.raises(RuntimeError, match='当前 Windows 用户'):
        bootstrap_local.validate_teaching_runtime(PROJECT, config.parent)


def test_default_and_explicit_teaching_require_vectors_but_demo_does_not(monkeypatch, tmp_path):
    env = {}
    calls = []
    monkeypatch.setattr(local_dev, 'environment', lambda *_a, **_k: env)
    monkeypatch.setattr(local_dev, 'preflight', lambda *_a, **_k: [])
    monkeypatch.setattr(local_dev, 'check_ports', lambda _: calls.append('ports'))
    monkeypatch.setattr(bootstrap_local, 'validate_teaching_runtime',
                        lambda *_: {'catalog_count': 3700, 'sku_count': 7105, 'knowledge': {'document_count': 32}},
                        raising=False)

    def fail_prepare(_project, _env, _runtime, *, expected_count):
        assert expected_count == 3700
        calls.append('prepare')
        raise RuntimeError('向量未齐')

    monkeypatch.setattr(local_dev, 'prepare_products', fail_prepare, raising=False)
    monkeypatch.setattr(local_dev, 'run_services', lambda *_: calls.append('services') or 0)
    assert local_dev.main(['start', '--teaching'], project=tmp_path) == 1
    assert calls == ['ports', 'prepare']
    calls.clear()
    assert local_dev.main(['start'], project=tmp_path) == 1
    assert calls == ['ports', 'prepare']
    calls.clear()
    assert local_dev.main(['start', '--demo'], project=tmp_path) == 0
    assert calls == ['services']


@pytest.mark.parametrize('counts', [
    {'total_products': 3699, 'reused_products': 0, 'written_products': 3699, 'pending_products': 0},
    {'total_products': 3700, 'reused_products': 0, 'written_products': 3690, 'pending_products': 10},
    {'total_products': 3700, 'reused_products': 10, 'written_products': 3700, 'pending_products': 0},
])
def test_prepare_rejects_incomplete_index(monkeypatch, tmp_path, counts):
    from types import SimpleNamespace

    def sync(command, **_kwargs):
        Path(command[-1]).write_text(json.dumps({'complete': True, **counts}), encoding='utf-8')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(local_dev.subprocess, 'run', sync)
    with pytest.raises(RuntimeError, match='向量未全部就绪'):
        local_dev.prepare_products(tmp_path, {}, tmp_path, expected_count=3700)

