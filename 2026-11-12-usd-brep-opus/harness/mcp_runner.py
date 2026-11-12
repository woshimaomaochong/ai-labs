"""本机最小 MCP 服务（stdio，换行分隔 JSON-RPC），只给 Claude 这几个工具：
run_python(code)：存成 runs/<run>/step_NN.py，用本组解释器运行（A 组 plain 环境只有 numpy；B 组 kernel 环境有 usd-brep），返回输出；
read_file(path) / list_dir(path)：只能读本次输出目录；B 组还能读 E:\\cad_lab\\repo（usd-brep 项目自带的文档和示例）。
子进程只带最少的环境变量（没有代理、没有任何密钥）。用法：python mcp_runner.py <A|B> <run_id>"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"E:\cad_lab")
ARM, RUN = sys.argv[1], sys.argv[2]
RUN_DIR = ROOT / "runs" / RUN
RUN_DIR.mkdir(parents=True, exist_ok=True)
PY = {"A": ROOT / "plain" / "Scripts" / "python.exe", "B": ROOT / "kernel" / "Scripts" / "python.exe"}[ARM]
DOCS = ROOT / "repo"
LOG = RUN_DIR / "tool_log.jsonl"
ENV = {"PATH": r"C:\Windows\system32;C:\Windows", "SYSTEMROOT": r"C:\Windows", "TEMP": str(RUN_DIR), "TMP": str(RUN_DIR),
       "USERPROFILE": str(RUN_DIR), "HOME": str(RUN_DIR), "PYTHONIOENCODING": "utf-8", "MPLBACKEND": "Agg"}
step = 0

TOOLS = [
    {"name": "run_python",
     "description": "运行一段 Python 3.12 代码（工作目录就是你的输出目录，最长 180 秒），返回退出码、标准输出和错误输出。",
     "inputSchema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}},
    {"name": "read_file",
     "description": "读一个文本文件，返回前 40000 个字符。相对路径按输出目录算。" +
                    (r"也可以读 E:\cad_lab\repo 下 usd-brep 项目自带的文档和示例。" if ARM == "B" else "只能读输出目录里的文件。"),
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "list_dir",
     "description": "列出目录内容。" + (r"可以列输出目录和 E:\cad_lab\repo 下的目录。" if ARM == "B" else "只能列输出目录。"),
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
]


def log(rec):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def allowed(p):
    p = Path(p) if Path(p).is_absolute() else RUN_DIR / p
    p = p.resolve()
    ok = str(p).lower().startswith(str(RUN_DIR.resolve()).lower()) or (
        ARM == "B" and str(p).lower().startswith(str(DOCS.resolve()).lower()))
    return p if ok else None


def call(name, args):
    global step
    if name == "run_python":
        step += 1
        f = RUN_DIR / f"step_{step:02d}.py"
        f.write_text(args.get("code", ""), encoding="utf-8")
        try:
            p = subprocess.run([str(PY), f.name], cwd=RUN_DIR, capture_output=True, timeout=180, env=ENV)
            o, e = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
            out = f"退出码 {p.returncode}\n--- stdout ---\n{o[-6000:]}\n--- stderr ---\n{e[-6000:]}"
            err = p.returncode != 0
        except subprocess.TimeoutExpired:
            out, err = "超时（180 秒）被终止", True
        log({"step": step, "tool": name, "file": f.name, "error": err})
        return out, err
    if name in ("read_file", "list_dir"):
        p = allowed(args.get("path", "") or ".")
        if p is None or not p.exists():
            log({"tool": name, "path": args.get("path"), "error": True})
            return "不允许读这个路径，或路径不存在。", True
        log({"tool": name, "path": str(p)})
        if name == "list_dir":
            if not p.is_dir():
                return "不是目录", True
            return "\n".join(sorted((x.name + ("/" if x.is_dir() else "")) for x in p.iterdir())), False
        return p.read_text(encoding="utf-8", errors="replace")[:40000], False
    return "没有这个工具", True


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        continue
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}}, "serverInfo": {"name": "cad", "version": "0.1"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        p = msg.get("params", {})
        text, err = call(p.get("name"), p.get("arguments") or {})
        send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": err}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    else:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})
