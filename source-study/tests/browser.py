"""使用临时读本和独立 Chromium 配置检测交互，全程不改实际阅读进度。"""
import base64
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import websocket

sys.path.insert(0, ".agents/skills/project-source-tutor/scripts")
import tutor

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
chrome = sys.argv[2] if len(sys.argv)>2 else r"C:\Program Files\Google\Chrome\Application\chrome.exe"
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    profile = Path(folder)
    sample = profile / "book"
    shutil.copytree("source-study/globex", sample, ignore=shutil.ignore_patterns("NOTES.md","QUESTIONS.md","PROGRESS.md"))
    tutor.ensure_personal(sample)
    server = tutor.ThreadingHTTPServer(("127.0.0.1", 0), tutor.Reader)
    server.book = sample
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = subprocess.Popen([chrome,"--headless=new","--disable-gpu","--no-first-run",
        "--no-default-browser-check","--disable-background-networking","--disable-sync",
        "--remote-debugging-port=0",f"--user-data-dir={profile}","about:blank"])
    try:
        for _ in range(100):
            if (profile/"DevToolsActivePort").exists():
                break
            time.sleep(.1)
        port=(profile/"DevToolsActivePort").read_text().splitlines()[0]
        pages=json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list"))
        ws=websocket.create_connection(next(p['webSocketDebuggerUrl'] for p in pages if p['type']=='page'),suppress_origin=True,timeout=10)
        def call(method, **params):
            ws.send(json.dumps(dict(id=1,method=method,params=params)))
            while True:
                msg=json.loads(ws.recv())
                if msg.get("id")==1:
                    if "error" in msg: raise ValueError(msg)
                    return msg["result"]
                if msg.get('method')=="Runtime.exceptionThrown":
                    raise AssertionError(msg)
        def js(expr):
            r=call("Runtime.evaluate",expression=expr,returnByValue=True,awaitPromise=True)
            if "exceptionDetails" in r: raise ValueError(r)
            return r["result"].get("value")
        def wait(expr):
            for _ in range(100):
                if js(expr):return
                time.sleep(.05)
            raise AssertionError((expr,js('document.body.innerText.slice(0,500)')))
        def screen(name,w,h):
            call("Emulation.setDeviceMetricsOverride",width=w,height=h,deviceScaleFactor=1,mobile=False)
            time.sleep(.4)
            (out/f"{name}.png").write_bytes(base64.b64decode(call("Page.captureScreenshot",format="png")["data"]))
            assert js("document.documentElement.scrollWidth<=innerWidth")
        call("Runtime.enable")
        call("Page.navigate",url=f"http://127.0.0.1:{server.server_port}/")
        wait("!!document.querySelector('.node')")
        screen("desktop",1440,960)
        screen("mobile",390,844)
        js("document.querySelector('[data-act=menu]').click()")
        assert js("document.body.classList.contains('menu')")
        js("document.querySelector('#shade').click();document.querySelector('[data-act=play]').click()")
        wait("step===1")
        js("$('.node').click();$('#star').click();$('#done').click();$('[data-answer]').click()")
        assert js("!!$('.wrong')")
        js("$('[data-answer=\"1\"]').click();$('[data-act=write]').click();$('textarea').value='测试笔记';$('form button').click()")
        wait("!modal.open && book.state.passed.includes('01')")
        assert "测试笔记" in tutor.read(sample/"NOTES.md")
        js("search();$('input').value='result_key';$('input').oninput();$('#results a').click()")
        wait("current.id==='05' && book.state.current==='05'")
        assert js("$('#star')!==null && book.state.done.includes('01') && book.state.stars.includes('01')")
        js("location.href=location.origin+'/'")
        wait("location.hash==='' && !!document.querySelector('.node') && current.id==='05'")
        call("Page.reload")
        time.sleep(.5)
        wait("!!document.querySelector('.node') && current.id==='05'")
        js("$('[data-act=theme]').click()")
        screen("night",1280,860)
        for view in ["LABS","ROADMAP","GLOSSARY","NOTES","QUESTIONS","PROGRESS","README"]:
            js(f"location.hash='{view}'")
            wait(f"page==='{view}' && !!$('.doc h1')")
        for n in range(1,9):
            js(f"location.hash='lesson/{n:02}'")
            wait(f"current.id==='{n:02}' && document.querySelectorAll('.line').length === current.last-current.first+1")
        js("queue")
        assert js("book.state.current==='08'")
        js("$('[data-act=expand]').click()")
        assert js("!!document.querySelector('dialog[open] .codebox')")
        js("modal.close();write();$('select').value='QUESTIONS';$('textarea').value='测试疑问';$('form button').click()")
        wait("!modal.open")
        assert "测试疑问" in tutor.read(sample/"QUESTIONS.md")
        print("PASS navigation, 8 sources, player, mobile menu, notes, bookmarks, quiz, progress, search, resume, theme, 7 docs")
        ws.close()
    finally:
        browser.terminate()
        browser.wait(timeout=10)
        server.shutdown()
