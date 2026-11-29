"""缓存对比版 AI 小助手（录屏用；推理全是我们自己写的 mm_infer.py，只监听本机，不执行任何工具）。
模式：
  kv_on      正常生成（KV 缓存开）
  kv_off     不存笔记：每出一个字，把整段从头重算一遍
  prefix_on  多轮聊天，照 DeepSeek 文档规则的硬盘缓存：每次请求结束把输入、输出各存一段到硬盘，开头完整对上才命中
  prefix_off 多轮聊天，不做跨请求缓存：每轮都把整段历史从头读一遍（生成时仍有 KV 缓存）
用法：python server_cache.py <模式> <demo.json> [--port 8770]"""
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
DESK = HERE.parents[1] / "2026-11-27-minimind" / "desk"  # 模型与推理代码在上一期文件夹
sys.path.insert(0, str(HERE.parent))  # cache_bench_lib.py
sys.path.insert(0, str(DESK))
import torch  # noqa: E402

import mm_infer as M  # noqa: E402
from assistant import TOOLS  # noqa: E402

torch.set_num_threads(4)
MODE = sys.argv[1]
DEMO = Path(sys.argv[2])
PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8770
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
TITLE = "AI 小助手"
LOCK = threading.Lock()

# 带正确因果遮罩的层（缓存后面接多个 token 时要用），和 cache_bench_lib 一致
sys.path.insert(0, str(DESK))
import cache_bench_lib as B  # noqa: E402,F401  导入即替换 _layer 并加载模型
m = B.m
m.cos, m.sin = M.rope_tables(8192)
BOS, EOS = M.BOS, M.EOS
SYS_IDS = None
LOG = []


class Disk:
    def __init__(self):
        self.root = HERE / f"kvdisk_{MODE}"
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir()
        self.units = []

    def save(self, ids, cache):
        n = len(ids)
        p = self.root / f"unit_{len(self.units):02d}_{n}tok.pt"
        torch.save([(k[:, :n].half().clone(), v[:, :n].half().clone()) for k, v in cache], p)
        self.units.append((tuple(ids), p))

    def lookup(self, ids):
        best = None
        for u, p in self.units:
            if len(u) < len(ids) and tuple(ids[:len(u)]) == u and (best is None or len(u) > len(best[0])):
                best = (u, p)
        return best


DISK = Disk() if MODE == "prefix_on" else None
HIST = []  # prefix 模式的多轮历史（token id）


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
            html = (HERE / "index.html").read_text(encoding="utf-8")
            return self._send(html.replace("__MODE__", MODE), "text/html; charset=utf-8")
        if u.path == "/demo":
            return self._send(DEMO.read_text(encoding="utf-8"), "application/json; charset=utf-8")
        if u.path == "/ask":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            with LOCK, torch.inference_mode():
                self.turn(q.get("q", [""])[0].strip(), int(q.get("max", ["120"])[0]), q.get("doc", [""])[0])
            return
        self.send_error(404)

    def stream(self, ids, cache, lg, max_new, t0):
        out, pos, first = [], len(ids), None
        for _ in range(max_new):
            nxt = int(lg.argmax())
            if nxt == m.eos_id:
                break
            out.append(nxt)
            if first is None:
                first = time.perf_counter() - t0
                self.ev(type="first", sec=first)
            self.ev(type="tok", text=m.decode(out))
            if cache is None:  # kv_off：整段从头重算
                lg = m.logits(list(ids) + out, 0, [None] * M.L)
            else:
                lg = m.logits([nxt], pos, cache)
                pos += 1
        return out, first

    def turn(self, q, max_new, doc):
        global HIST
        t0 = time.perf_counter()
        user = q if not doc else (HERE / doc).read_text(encoding="utf-8").strip() + "\n\n" + q
        if MODE.startswith("kv"):
            ids = m.encode(M.MiniMind.prompt(user, TOOLS))
            if MODE == "kv_on":
                cache = [None] * M.L
                lg = m.logits(ids, 0, cache)
            else:
                cache, lg = None, m.logits(ids, 0, [None] * M.L)
            hit = 0
        else:
            if not HIST:
                HIST = SYS_IDS[:]
            ids = HIST + m.encode(BOS + "user\n" + user + EOS + "\n" + BOS + "assistant\n<think>\n\n</think>\n\n")
            hit = 0
            if DISK:
                u = DISK.lookup(ids)
                if u:
                    cache = [(k.float(), v.float()) for k, v in torch.load(u[1])]
                    hit = len(u[0])
                    lg = m.logits(ids[hit:], hit, cache)
            if not hit:
                cache = [None] * M.L
                lg = m.logits(ids, 0, cache)
            self.ev(type="read", tokens=len(ids), hit=hit)
        out, first = self.stream(ids, cache, lg, max_new, t0)
        total = time.perf_counter() - t0
        if MODE.startswith("prefix"):
            if DISK:  # 文档规则：输入末尾、输出末尾各存一段
                DISK.save(ids, cache)
                DISK.save(ids + out, cache)
            HIST = ids + out + [m.eos_id] + m.encode("\n")
        LOG.append({"mode": MODE, "q": q, "tokens": len(ids), "hit": hit, "first_s": first, "total_s": total, "n_out": len(out),
                    "answer": m.decode(out)})
        (HERE / f"log_{MODE}.json").write_text(json.dumps(LOG, ensure_ascii=False, indent=1), encoding="utf-8")
        self.ev(type="done", first=first, total=total, tokens=len(ids), hit=hit, n=len(out))


if __name__ == "__main__":
    SYS_IDS = m.encode(M.MiniMind.prompt("X", TOOLS).split(BOS + "user")[0])
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if "--no-window" not in sys.argv:
        subprocess.Popen([EDGE, f"--app=http://127.0.0.1:{PORT}/?demo=1", "--window-size=640,780", "--window-position=60,16",
                          f"--user-data-dir={HERE / 'edge_profile'}", "--no-first-run", "--disable-features=Translate"])
    print(f"http://127.0.0.1:{PORT}/", flush=True)
    while True:
        time.sleep(1)
