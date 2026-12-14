"""本地源码读本。只展示 Markdown 快照，不执行课程代码。"""
import argparse
import json
import os
import re
import tempfile
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml
from markdown_it import MarkdownIt
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name

ASSETS = Path(__file__).resolve().parents[1] / "assets"
DOCS = ("README", "ROADMAP", "GLOSSARY", "LABS", "PROGRESS", "NOTES", "QUESTIONS")
START, END = "<!-- reader -->", "<!-- /reader -->"
MD = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
LOCK = threading.Lock()


def read(path):
    return path.read_text(encoding="utf-8-sig")


def ensure_personal(book):
    for key, label in [("PROGRESS", "学习进度"), ("NOTES", "我的笔记"), ("QUESTIONS", "我的疑问")]:
        path = book / f"{key}.md"
        if not path.exists():
            with path.open("x", encoding="utf-8") as f:
                f.write(f"# {label}\n\n")
                if key == "PROGRESS":
                    f.write(START + "\n" + END + "\n\n## 导师记录\n")


def init(book, title):
    book.mkdir(parents=True, exist_ok=False)
    (book / "lessons").mkdir()
    (book / "labs").mkdir()
    for key, label in zip(DOCS, (title, "学习路线", "术语表", "实验室")):
        (book / f"{key}.md").write_text(f"# {label}\n", encoding="utf-8")
    (book / ".gitignore").write_text("/NOTES.md\n/QUESTIONS.md\n/PROGRESS.md\n", encoding="utf-8")
    ensure_personal(book)


def render(raw):
    body = re.sub(r"\]\((?:lessons/)?(\d+)\.md\)", r"](#lesson/\1)", raw)
    body = re.sub(r"\]\((?:\.\./)?(" + "|".join(DOCS) + r")\.md\)", r"](#\1)", body)
    return MD.render(body.replace(START, "").replace(END, ""))


def lesson(file, root=None):
    raw = read(file)
    front, body = raw.removeprefix("---\n").split("\n---\n", 1)
    meta = yaml.safe_load(front)
    title, intro = body.strip().split("\n", 1)
    overview, rest = intro.split("## 源码精读\n", 1)
    excerpt, rest = rest.split("## 逐行理解\n", 1)
    explain, more = rest.split("\n## ", 1)
    match = re.fullmatch(
        r"\[([^\]]+)\]\(([^)]+)#L(\d+)-L(\d+)\)\s+\x60{3}([\w+-]+)\n(.*?)\n\x60{3}",
        excerpt.strip(), re.S)
    if not match:
        raise ValueError(f"{file} 缺少源码链接或代码围栏")
    path, target, first, last, language, code = match.groups()
    first, last = int(first), int(last)
    steps, quiz = meta["steps"], meta["quiz"]
    if not (title.startswith("# ") and file.stem.isdigit() and meta["group"]
            and int(meta["minutes"]) > 0 and 2 <= len(steps) <= 6
            and all(len(s) == 4 and all(isinstance(x, str) and x for x in s) for s in steps)
            and len(quiz["options"]) >= 2 and 0 <= quiz["answer"] < len(quiz["options"])
            and quiz["question"] and quiz["why"]
            and first >= 1 and len(code.split("\n")) == last - first + 1):
        raise ValueError(f"{file} 课程格式错误")
    if root:
        src = (file.parent / target).resolve()
        if src.relative_to(root).as_posix() != path or read(src).splitlines()[first-1:last] != code.split("\n"):
            raise ValueError(f"{file} 源码位置或内容已变化，请核对 {path}:{first}-{last}")
    colored = highlight(code, get_lexer_by_name(language, stripnl=False),
                        HtmlFormatter(nowrap=True)).rstrip("\n")
    return dict(id=file.stem, title=title[2:], group=meta["group"], minutes=meta["minutes"],
                intro=render(overview), steps=steps, quiz=quiz, path=path, first=first, last=last,
                code=code, colored=colored, explain=render(explain), more=render("## " + more), raw=raw)


def library(book, root=None):
    docs = {k: read(book / f"{k}.md") for k in DOCS}
    lessons = [lesson(f, root) for f in sorted((book / "lessons").glob("*.md"))]
    if not lessons:
        raise ValueError("请先按课程规范写入 lessons/01.md")
    ids = {item["id"] for item in lessons}
    if root:
        for f in [*book.glob("*.md"), *book.glob("lessons/*.md")]:
            for link in re.findall(r"\]\(([^)#]+)", read(f)):
                if "://" not in link and not (f.parent / link).is_file():
                    raise ValueError(f"{f} 链接失效 {link}")
        for item in lessons:
            for *_, dest in item["steps"]:
                if dest not in ids:
                    raise ValueError(f"第 {item['id']} 课引用未知课程 {dest}")
    progress = docs["PROGRESS"]
    if progress.count(START) != 1 or progress.count(END) != 1:
        raise ValueError("PROGRESS.md 缺少唯一的阅读记录区")
    status = progress.split(START)[1].split(END)[0]
    state = {}
    for field, label in (("done", "已读"), ("stars", "收藏"), ("passed", "答对"), ("current", "当前课程")):
        line = re.search(rf"^- {label} (.*)$", status, re.M)
        state[field] = line[1].split() if line else []
    state["current"] = next((n for n in state["current"] if n in ids), lessons[0]["id"])
    return dict(title=docs["README"].splitlines()[0].removeprefix("# "),
                lessons=lessons, docs={k: render(v) for k, v in docs.items()}, state=state)


def replace(path, body):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(body)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def update(book, data, action):
    name, key = action["type"], action["id"]
    item = next((row for row in data["lessons"] if row["id"] == key), None)
    if not item:
        raise ValueError("未知课程")
    state = data["state"]
    if name in ("NOTES", "QUESTIONS"):
        value = action["value"].strip()
        if not value or len(value) > 4000:
            raise ValueError("请输入 1 至 4000 字")
        path = book / f"{name}.md"
        date = datetime.now().strftime("%Y-%m-%d %H:%M")
        note = "\n".join("> " + line for line in value.splitlines())
        replace(path, read(path).rstrip() + f"\n\n## [{key} · {item['title']}](lessons/{key}.md) · {date}\n\n{note}\n")
        return
    if name == "current":
        state[name] = key
    elif name in ("done", "stars", "passed") and type(action.get("value")) is bool:
        values = set(state[name])
        (values.add if action["value"] else values.discard)(key)
        state[name] = sorted(values)
    else:
        raise ValueError("未知操作")
    path = book / "PROGRESS.md"
    raw = read(path)
    block = (f"\n- 当前课程 {state['current']}\n- 已读 {' '.join(state['done'])}\n"
             f"- 收藏 {' '.join(state['stars'])}\n- 答对 {' '.join(state['passed'])}\n").replace(" \n", "\n")
    replace(path, raw.split(START)[0] + START + block + END + raw.split(END)[1])


class Reader(BaseHTTPRequestHandler):
    def valid(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        return ("http://" + self.headers.get("Host", "") == origin
                and self.headers.get("Origin", origin) == origin
                and self.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site"))

    def send(self, body, mime="application/json", status=200):
        payload = (json.dumps(body, ensure_ascii=False) if mime == "application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if not self.valid():
            return self.send_error(403)
        assets = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
                  "/app.js": ("app.js", "text/javascript")}
        if self.path in assets:
            path, mime = assets[self.path]
            return self.send(read(ASSETS / path), mime)
        if self.path == "/book":
            return self.book_request()
        self.send_error(404)

    def do_POST(self):
        if (self.path != "/record" or not self.valid() or not self.headers.get("Origin")
                or self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        self.book_request(True)

    def book_request(self, write=False):
        book = self.server.book
        try:
            with LOCK:
                data = library(book)
                if write:
                    length = int(self.headers.get("Content-Length", 0))
                    if not 0 < length <= 32768:
                        raise ValueError("请求长度错误")
                    update(book, data, json.loads(self.rfile.read(length)))
                    data = library(book)
            self.send(data)
        except ConnectionError:
            # 页面关闭后无需尝试在已断开的连接上返回错误。
            return
        except (ValueError, TypeError, AttributeError, OSError, KeyError, IndexError, yaml.YAMLError) as error:
            self.send({"error": str(error)}, status=400)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("check", "serve", "init"))
    parser.add_argument("book", type=Path)
    parser.add_argument("--title", default="源码研习")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="在默认浏览器中打开")
    args = parser.parse_args()
    if args.mode == "init":
        return init(args.book, args.title)
    if not (args.book / "lessons").is_dir():
        parser.error("读本下缺少 lessons 目录")
    ensure_personal(args.book)
    data = library(args.book, args.root.resolve() if args.mode == "check" else None)
    print(f"{data['title']} · {len(data['lessons'])} lessons")
    if args.mode == "serve":
        with ThreadingHTTPServer(("127.0.0.1", args.port), Reader) as server:
            server.book = args.book.resolve()
            url = f"http://127.0.0.1:{server.server_port}/"
            print(url, flush=True)
            if args.open:
                import webbrowser
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
