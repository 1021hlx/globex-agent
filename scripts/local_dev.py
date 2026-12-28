"""独立 clone 的本地启动器；子服务共用一份中央交易库。"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

PROJECT = Path(__file__).resolve().parents[1]
TEACHING_MODEL_TEMPLATE = """# 仅供教学环境使用。配置你明确选择的聊天和 embedding 网关。
LLM_BASE_URL=
LLM_API_KEY=
LLM_MODEL=
EMBEDDING_BASE_URL=
EMBEDDING_API_KEY=
EMBEDDING_MODEL=text-embedding-v4
EMBEDDING_DIM=1024
RERANKER_MODE=disabled
"""


def environment(project: Path, *, external: bool = False, runtime_dir: Path | None = None,
                teaching: bool = False) -> dict[str, str]:
    try:
        from dotenv import dotenv_values
    except ImportError:
        raise RuntimeError("依赖尚未安装，请执行 uv sync --frozen --extra local") from None
    profile = project / '.env'
    if teaching:
        profile = (runtime_dir or project / 'runtime/teaching') / 'model.env'
        if profile.is_symlink():
            raise RuntimeError('教学模型配置须保存在教学目录中。')
    env = {k: v for k, v in dotenv_values(profile, interpolate=not teaching).items() if v is not None}
    # 与宿主 LangfuseConfig 一致，保留原文以便拒绝变量引用，不能先展开其它密钥。
    raw = dotenv_values(profile, interpolate=False)
    for name in ('LANGFUSE_BASE_URL', 'LANGFUSE_PUBLIC_KEY', 'LANGFUSE_SECRET_KEY'):
        if raw.get(name) is not None:
            env[name] = raw[name]
    if teaching:
        # 教学网关只由独立配置指定，避免继承原环境的模型、向量、遥测与媒体服务。
        prefixes = ('LLM_', 'EMBEDDING_', 'KNOWLEDGE_', 'COMMERCE_', 'AGENT_', 'MODEL_', 'RERANKER_',
                    'LANGFUSE_', 'OTEL_', 'TAVILY_', 'ASR_', 'MULTIMODAL_', 'IDENTITY_', 'PROMPT_',
                    'SEMANTIC_CACHE_', 'REDIS_', 'QDRANT_', 'DATABASE_', 'MYSQL_')
        env.update({k: v for k, v in os.environ.items() if not k.startswith(prefixes)})
        env['PYTHON_DOTENV_DISABLED'] = '1'
        for name in ('LANGFUSE_BASE_URL', 'LANGFUSE_PUBLIC_KEY', 'LANGFUSE_SECRET_KEY'):
            env.setdefault(name, '')
        env.setdefault('RERANKER_MODE', 'disabled')
    else:
        env.update(os.environ)
    env['PYTHONUTF8'] = '1'
    env['GLOBEX_TEACHING_HTTP'] = '1' if teaching else '0'
    env['PYTHONUNBUFFERED'] = '1'
    if not external:
        from scripts.bootstrap_local import load_environment
        env.update(load_environment(project, runtime_dir=runtime_dir, teaching=teaching))
        # 演示进程只使用自己的宿主状态，不接管旧会话、共享向量或 Redis。
        data = Path(env['DATA_DIR'])
        env.update(DATABASE_URL='sqlite+aiosqlite:///' + (data / 'globex.db').as_posix(),
                   AGENT_SHARED_CATALOG_URL='', QDRANT_URL='', REDIS_URL='',
                   QUEUE_ENABLED='0', PROMPT_PIN_VERSION='')
    return env


def preflight(project: Path, env: dict[str, str], *, external: bool = False) -> list[str]:
    problems = []
    for package in ('commerce', 'knowledge', 'uvicorn', 'agentscope', 'agent_core'):
        if importlib.util.find_spec(package) is None:
            problems.append(f'缺少 Python 包 {package}；执行 uv sync --frozen --extra local')
    for name in ('LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL', 'COMMERCE_SERVICE_URL',
                 'COMMERCE_BUYER_TOKEN', 'KNOWLEDGE_SERVICE_URL', 'KNOWLEDGE_BUYER_TOKEN'):
        if not env.get(name, '').strip():
            problems.append(f'缺少 {name}；请检查当前模式的模型配置或运行参数')
    for name in ('LLM_BASE_URL', 'COMMERCE_SERVICE_URL', 'KNOWLEDGE_SERVICE_URL'):
        if env.get(name) and not env[name].startswith(('https://', 'http://')):
            problems.append(f'{name} 必须是 http(s) 地址')
    if not external:
        catalog = Path(env.get('GLOBEX_CATALOG_PATH', ''))
        if not catalog.is_file():
            problems.append('商品目录缺失；请检查当前运行目录，不要覆盖已有交易库')
        if not Path(env.get('COMMERCE_DB_PATH', '')).is_file():
            problems.append('本地中央库缺失；请检查当前运行目录和初始化模式')
    return problems


def prepare_products(project: Path, env: dict[str, str], runtime: Path, *, expected_count: int) -> dict:
    """用独立进程准备全量文本向量，释放本地 Qdrant 后另启 API。"""
    report_dir = runtime / 'reports'
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f'product-vectors-{uuid4().hex}.json'
    print('正在准备教学商品向量。已完成的批次在重试时可复用。', flush=True)
    result = subprocess.run(
        [sys.executable, '-m', 'scripts.sync_product_vectors', '--report', str(report_path)],
        cwd=project, env=child_environment(env, 'globex'),
    )
    try:
        report = json.loads(report_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f'商品向量准备未完成，请检查模型配置及报告：{report_path}') from exc
    if isinstance(report, dict):
        counts = [report.get(key) for key in ('total_products', 'reused_products', 'written_products', 'pending_products')]
        if (result.returncode == 0 and report.get('complete') is True
                and all(type(count) is int and count >= 0 for count in counts)
                and counts[0] == expected_count and counts[3] == 0
                and counts[1] + counts[2] == expected_count):
            print(f'商品向量已就绪：{expected_count} 件，复用 {counts[1]} 件。报告：{report_path}', flush=True)
            return report
    raise RuntimeError(f'商品向量未全部就绪，未启动教学服务。报告：{report_path}')


def service_specs(env: dict[str, str], *, external: bool, port: int, teaching: bool = False,
                  commerce_port: int, knowledge_port: int) -> list[tuple[str, int, str, list[str]]]:
    python = sys.executable
    specs = []
    if not external:
        commerce = ([python, '-m', 'uvicorn', 'scripts.teaching_commerce:build_app', '--factory',
                     '--host', '127.0.0.1', '--port', str(commerce_port)] if teaching else
                    [python, '-m', 'commerce', '--port', str(commerce_port)])
        specs += [
            ('commerce', commerce_port, '/v1/health', commerce),
            ('knowledge', knowledge_port, '/health', [python, '-m', 'knowledge', '--port', str(knowledge_port)]),
        ]
    specs.append(('globex', port, '/health', [python, '-m', 'uvicorn', 'app.presentation.server:app',
                                          '--host', '127.0.0.1', '--port', str(port)]))
    return specs


def healthy(port: int, path: str) -> bool:
    try:
        # 本机健康检查不经过环境代理。
        request = Request(f'http://127.0.0.1:{port}{path}')
        if path == '/__evaluations':
            request.add_header('X-Globex-Eval', 'read')
        with build_opener(ProxyHandler({})).open(request, timeout=2) as reply:
            body = json.load(reply)
            if path == '/__evaluations':
                return reply.status == 200 and isinstance(body, list)
            return reply.status == 200 and isinstance(body, dict) and body.get('status') == 'ok'
    except (OSError, ValueError, URLError):
        return False


def check_ports(specs) -> None:
    for name, port, _, _ in specs:
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
            except OSError:
                raise RuntimeError(f'{name} 端口 {port} 已占用；请先停止对应实例，启动器不会接管或结束其它进程') from None


def child_environment(env: dict[str, str], service: str) -> dict[str, str]:
    """服务只收到所属角色的网关令牌；买家进程不持有商家或知识管理员身份。"""
    if service == 'frontend':
        allowed_keys = {'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'TMPDIR',
                        'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME', 'LANG', 'API_PROXY_TARGET'}
        return {k: v for k, v in env.items() if k.upper() in allowed_keys}
    from scripts.bootstrap_local import TOKEN_NAMES
    allowed = {
        'commerce': {'COMMERCE_BUYER_TOKEN', 'COMMERCE_MERCHANT_TOKEN'},
        'knowledge': {'KNOWLEDGE_BUYER_TOKEN', 'KNOWLEDGE_SELLER_TOKEN', 'KNOWLEDGE_ADMIN_TOKEN'},
        'globex': {'COMMERCE_BUYER_TOKEN', 'KNOWLEDGE_BUYER_TOKEN'},
    }[service]
    result = {k: v for k, v in env.items() if k not in TOKEN_NAMES or k in allowed}
    if service != 'globex':
        for name in tuple(result):
            if name.startswith(('LLM_', 'LANGFUSE_', 'EMBEDDING_', 'RERANKER_', 'TAVILY_', 'MODEL_MASTER_')):
                result.pop(name)
    return result


def stop_children(children) -> None:
    # 仅操作本次 Popen 对象，不按端口或陈旧 PID 杀进程。
    for child in reversed(children):
        if child.poll() is None:
            if os.name == 'nt':
                child.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                child.terminate()
    deadline = time.monotonic() + 12
    for child in reversed(children):
        try:
            child.wait(timeout=max(.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def run_services(project: Path, env: dict[str, str], specs, log_dir: Path, timeout: float) -> int:
    check_ports(specs)
    log_dir.mkdir(parents=True, exist_ok=True)
    children, logs = [], []
    previous_term = signal.getsignal(signal.SIGTERM)
    def interrupt(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    previous_break = signal.signal(signal.SIGBREAK, interrupt) if os.name == 'nt' else None
    try:
        for name, port, path, command in specs:
            logfile = log_dir / f'{name}.log'
            log = logfile.open('ab')
            logs.append(log)
            options = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
            cwd = project / 'frontend' if name == 'frontend' else project
            child = subprocess.Popen(command, cwd=cwd, env=child_environment(env, name), stdout=log, stderr=subprocess.STDOUT, **options)
            children.append(child)
            deadline = time.monotonic() + timeout
            while child.poll() is None and not healthy(port, path):
                if time.monotonic() > deadline:
                    raise RuntimeError(f'{name} 启动超时，请检查 {logfile}')
                time.sleep(.25)
            if child.poll() is not None:
                raise RuntimeError(f'{name} 启动失败，请检查 {logfile}')
            print(f'{name} 已就绪：http://127.0.0.1:{port}', flush=True)
        print('此终端需保持运行；Ctrl+C 停止本次启动的服务。', flush=True)
        if not any(name == 'frontend' for name, *_ in specs):
            api_port = next(port for name, port, *_ in specs if name == 'globex')
            frontend = 'dev' if api_port == 8200 else 'dev:demo'
            if api_port not in (8000, 8200):
                print(f'前端请先设置 API_PROXY_TARGET=http://127.0.0.1:{api_port}', flush=True)
            print(f'前端另开终端：npm --prefix frontend run {frontend}', flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(.5)
        raise RuntimeError(f'子服务意外退出，请检查 {log_dir}')
    except KeyboardInterrupt:
        print('正在停止本次启动的服务……', flush=True)
        return 0
    finally:
        stop_children(children)
        for log in logs:
            log.close()
        signal.signal(signal.SIGTERM, previous_term)
        if previous_break is not None:
            signal.signal(signal.SIGBREAK, previous_break)


def main(argv: list[str] | None = None, *, project: Path = PROJECT) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('init', 'check', 'prepare', 'start', 'status', 'stop', 'rebind'))
    from scripts.bootstrap_local import add_runtime_modes
    add_runtime_modes(parser, allow_external=True)
    parser.add_argument('--runtime-dir', type=Path, help='独立运行目录，教学默认 runtime/teaching，演示默认 runtime/local')
    parser.add_argument('--port', type=int, help='Globex 端口，教学默认 8200，演示默认 8000')
    parser.add_argument('--commerce-port', type=int, help='Commerce 端口，教学默认 8203，演示默认 8003')
    parser.add_argument('--knowledge-port', type=int, help='Knowledge 端口，教学默认 8204，演示默认 8004')
    parser.add_argument('--startup-timeout', type=float, default=180)
    parser.add_argument('--with-frontend', action='store_true', help='教学模式同时检查或启动前端及评测中心（5283）')
    args = parser.parse_args(argv)
    teaching = args.mode == 'teaching'
    external = args.mode == 'external'
    port = args.port if args.port is not None else (8200 if teaching else 8000)
    commerce_port = args.commerce_port if args.commerce_port is not None else (8203 if teaching else 8003)
    knowledge_port = args.knowledge_port if args.knowledge_port is not None else (8204 if teaching else 8004)
    runtime = (args.runtime_dir or project / (
        'runtime/teaching' if teaching else 'runtime/external' if external else 'runtime/local'
    )).expanduser().absolute()
    try:
        if args.action == 'rebind' and not teaching:
            raise RuntimeError('rebind 仅适用于本地教学模式')
        if args.with_frontend and (not teaching or args.action not in ('check', 'start', 'status')):
            raise RuntimeError('--with-frontend 仅支持教学模式 check、start 和 status')
        if args.action == 'prepare' and not teaching:
            raise RuntimeError('prepare 仅适用于完整教学模式，请加 --teaching。')
        if args.action == 'stop':
            print('独立模式在启动终端按 Ctrl+C 停止；不会终止其它终端或共享服务。')
            return 0
        if args.action == 'init':
            if external:
                raise RuntimeError('--external 连接已有中台，不需要创建本地演示库')
            from scripts.bootstrap_local import initialize
            result = initialize(project, demo=args.mode == 'demo', teaching=teaching, runtime_dir=runtime)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            target = runtime / 'model.env' if teaching else project / '.env'
            if not target.exists():
                content = TEACHING_MODEL_TEMPLATE if teaching else (project / '.env.example').read_text(encoding='utf-8')
                descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                    output.write(content)
            profile = '教学运行目录下的 model.env' if teaching else '.env'
            print(f'请在 {profile} 配置聊天与 embedding 模型，再用相同模式执行 check。')
            return 0
        specs = service_specs({}, external=external, port=port, teaching=teaching,
                              commerce_port=commerce_port, knowledge_port=knowledge_port)
        if args.with_frontend:
            vite = project / 'frontend/node_modules/vite/bin/vite.js'
            node = shutil.which('node')
            if args.action != 'status' and (not node or not vite.is_file()):
                raise RuntimeError('缺少 Node 或 Vite，请检查 Node 并执行 npm --prefix frontend ci')
            # 直接托管 Vite 子进程，退出时不遗留 npm 启动的孙进程。
            specs.append(('frontend', 5283, '/__evaluations', [node or 'node', str(vite), '--strictPort']))
        if args.action == 'status':
            states = [(name, healthy(port, path)) for name, port, path, _ in specs]
            for name, ready in states:
                print(f'{name}: ' + ('在线' if ready else '未就绪'))
            return 0 if all(ready for _, ready in states) else 1
        if teaching:
            from scripts.bootstrap_local import validate_teaching_runtime
            manifest = validate_teaching_runtime(project, runtime)
            print(f'教学数据完整：{manifest["catalog_count"]} 件商品，{manifest["sku_count"]} 个 SKU，'
                  f'{manifest["knowledge"]["document_count"]} 篇知识。', flush=True)
        env = environment(project, external=external, runtime_dir=runtime, teaching=teaching)
        if args.with_frontend:
            env['API_PROXY_TARGET'] = f'http://127.0.0.1:{port}'
        if teaching and env.get('KNOWLEDGE_MODEL_URL', '').strip():
            raise RuntimeError('教学知识使用 lexical_only 发布；切换知识模型需要重建索引。')
        if not external:
            env['COMMERCE_SERVICE_URL'] = f'http://127.0.0.1:{commerce_port}'
            env['KNOWLEDGE_SERVICE_URL'] = f'http://127.0.0.1:{knowledge_port}'
        problems = preflight(project, env, external=external)
        if problems:
            raise RuntimeError('\n'.join(problems))
        if teaching and args.action in ('check', 'start', 'rebind'):
            from scripts.teaching_prompt import teaching_pin
            if args.action == 'rebind':
                check_ports(specs)
            pin = teaching_pin(project, runtime, env, apply=args.action == 'rebind')
            if pin:
                env['PROMPT_PIN_VERSION'] = pin
                print(f'教学本地候选 {pin[:14]}… 仅用于新会话，未发布。', flush=True)
            if args.action == 'rebind':
                if not pin:
                    print('当前工具契约已匹配，无需重绑。')
                return 0
        if args.action == 'check':
            print('依赖、目录及必填配置检查通过。密钥有效性、模型调用和外部服务连通性尚未验证。')
            return 0
        if teaching:
            if args.action == 'start':
                check_ports(specs)
            prepare_products(project, env, runtime, expected_count=manifest['catalog_count'])
            if args.action == 'prepare':
                return 0
        return run_services(project, env, specs, runtime / 'logs', args.startup_timeout)
    except (RuntimeError, ValueError, OSError, ImportError, sqlite3.Error) as exc:
        print(f'启动检查未通过：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    if not __package__:
        sys.path.insert(0, str(PROJECT))
    raise SystemExit(main())
