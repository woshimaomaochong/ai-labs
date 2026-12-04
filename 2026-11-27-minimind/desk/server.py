"""AI 小助手（网页界面版）：本机 127.0.0.1 起一个小服务，用 Edge 应用模式打开（独立窗口、无地址栏）。
- 推理仍是我们自己写的 mm_infer.py；动手仍是 assistant.py 里的白名单执行器 Executor。不联网，只监听本机。
用法：.venv/Scripts/python.exe server.py            手动输入
      .venv/Scripts/python.exe server.py --demo     按 demo_script.json 自动提问（录屏用）
      .venv/Scripts/python.exe server.py --mock     不加载模型，只开一段示例对话看界面
      加 --weights X.pth --nl --sub "副标题"：换成补课后的权重（补课数据的系统提示多两个换行，要配 --nl）"""
import ctypes
import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from assistant import TOOLS, Executor
from mm_infer import BOS, EOS, MiniMind

HERE = Path(__file__).resolve().parent
PORT = 8765
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
TITLE = "AI 小助手"
MODEL = None
LOCK = threading.Lock()
NL = "--nl" in sys.argv
SUB = sys.argv[sys.argv.index("--sub") + 1] if "--sub" in sys.argv else None
WEIGHTS = sys.argv[sys.argv.index("--weights") + 1] if "--weights" in sys.argv else None


class Timers:  # Executor 要的 ui.start_timer：这里只记下来，交给网页去倒计时
    def __init__(self):
        self.last = None

    def start_timer(self, mins):
        self.last = mins


def parse_calls(raw):
    calls = []
    for b in re.findall(r"<tool_call>(.*?)</tool_call>", raw, re.S):
        try:
            c = json.loads(b.strip())
            args = c.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    pass
            calls.append((c.get("name", ""), args))
        except Exception:
            calls.append((None, b.strip()))
    return calls


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, ctype):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def ev(self, **kw):
        self.wfile.write(("data: " + json.dumps(kw, ensure_ascii=False) + "\n\n").encode("utf-8"))
        self.wfile.flush()

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/":
            html = (HERE / "web" / "index.html").read_text(encoding="utf-8")
            if SUB:
                html = re.sub(r'<div class="sub">.*?</div>', f'<div class="sub">{SUB}</div>', html, count=1)
            return self._send(html, "text/html; charset=utf-8")
        if u.path == "/demo":
            return self._send((HERE / "demo_script.json").read_text(encoding="utf-8"), "application/json; charset=utf-8")
        if u.path == "/ask":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            with LOCK:
                self.turn(q.get("q", [""])[0].strip(), int(q["seed"][0]) if q.get("seed") else None)
            return
        self.send_error(404)

    def gen(self, prompt, seed, kind, max_new=160):
        self.ev(type="start", kind=kind)
        out = MODEL.generate(MODEL.encode(prompt), max_new=max_new, seed=seed,
                             on_token=lambda t: self.ev(type="tok", kind=kind, text=t))
        return MODEL.decode(out)

    def turn(self, q, seed):
        if not q:
            return self.ev(type="done")
        p = MiniMind.prompt(q, TOOLS)
        if NL:
            p = p.replace("system\n# Tools", "system\n\n\n# Tools", 1)
        raw = self.gen(p, seed, "first")
        calls = parse_calls(raw)
        self.ev(type="first_end", text=raw, has_tool=bool(calls))
        results = []
        for name, args in calls:
            if name is None:
                self.ev(type="tool", name="?", args=args, ok=False, text="工具调用的格式坏了，没法执行")
                continue
            t = Timers()
            ex = Executor(t)
            ran, res, human = ex.run(name, args)
            self.ev(type="tool", name=name, args=args, ok=ran, text=human, timer=t.last)
            results.append(res)
        if results:
            follow = p + raw.strip() + EOS + "\n" + "".join(
                BOS + "user\n<tool_response>\n" + json.dumps(r, ensure_ascii=False) + "\n</tool_response>" + EOS + "\n" for r in results
            ) + BOS + "assistant\n<think>\n\n</think>\n\n"
            final = self.gen(follow, seed, "final", max_new=120)
            self.ev(type="final_end", text=re.sub(r"<tool_call>.*?(</tool_call>|$)", "（又想调工具，略）", final, flags=re.S))
        self.ev(type="done")


def pin_topmost():
    """找到 Edge 窗口（标题以 AI 小助手 开头）设成始终置顶，录屏时不被挡。"""
    u = ctypes.windll.user32
    for _ in range(60):
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def cb(h, _):
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, buf, 256)
            if buf.value.startswith(TITLE) and u.IsWindowVisible(h):
                found.append(h)
            return True
        u.EnumWindows(cb, 0)
        if found:
            for h in found:
                u.SetWindowPos(h, -1, 0, 0, 0, 0, 0x0001 | 0x0002)  # HWND_TOPMOST, NOSIZE|NOMOVE
            return True
        time.sleep(0.5)
    return False


if __name__ == "__main__":
    mode = "demo" if "--demo" in sys.argv else "mock" if "--mock" in sys.argv else ""
    if mode != "mock":
        MODEL = MiniMind(WEIGHTS) if WEIGHTS else MiniMind()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if "--no-window" not in sys.argv:
        subprocess.Popen([EDGE, f"--app=http://127.0.0.1:{PORT}/?{mode}=1", "--window-size=640,780", "--window-position=60,16",
                          f"--user-data-dir={HERE / 'edge_profile'}", "--no-first-run", "--disable-features=Translate"])
        print("置顶:", pin_topmost())
    print(f"http://127.0.0.1:{PORT}/  （Ctrl+C 退出）")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
