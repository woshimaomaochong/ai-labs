"""usd-brep 实测：claude -p 干净会话（Sonnet），只挂本机 cad MCP（mcp_runner.py），不给任何内置工具。
A 组：只有 numpy，自己拼三角网格出 model.stl；B 组：调 usd-brep 内核出 model.usda。跑完用 check.py 判定。
用法：python run_claude.py <task_id|all> <A|B|AB> [rep] [--opus]  → runs/<task>_<arm>_<rep>/ + results.jsonl"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from tasks import SYSTEM, TASKS  # noqa: E402

ROOT = Path(r"E:\cad_lab")
H = ROOT / "harness"
MODELS = {"": "claude-sonnet-5-5", "-opus": "claude-opus-5-5", "-fable": "claude-fable-5-2"}  # 第二期加 Opus；Sonnet 的目录名不变
CLAUDE_EXE = "claude"
PLAIN = ROOT / "plain" / "Scripts" / "python.exe"
KERNEL = ROOT / "kernel" / "Scripts" / "python.exe"
MAX_TURNS = 60


def run(task, arm, rep, tag=""):
    MODEL = MODELS[tag]
    label = arm + tag
    rid = f"{task['id']}_{label}_{rep}"
    rd = ROOT / "runs" / rid
    if (rd / "check.json").exists():
        print("已有结果，跳过", rid, flush=True)
        return
    rd.mkdir(parents=True, exist_ok=True)
    cfg = rd / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"cad": {"command": str(PLAIN), "args": [str(H / "mcp_runner.py"), arm, rid]}}}),
                   encoding="utf-8")
    tools = ["run_python", "read_file", "list_dir"]
    cmd = [CLAUDE_EXE, "-p", task["goal"], "--model", MODEL, "--system-prompt", SYSTEM[arm], "--tools", "",
           "--setting-sources", "", "--mcp-config", str(cfg), "--strict-mcp-config",
           "--allowedTools", ",".join(f"mcp__cad__{t}" for t in tools),
           "--max-turns", str(MAX_TURNS), "--output-format", "stream-json", "--verbose"]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=1800, cwd=str(rd))
        lines = p.stdout.decode("utf-8", "replace").splitlines()
    except subprocess.TimeoutExpired as e:
        lines = (e.stdout or b"").decode("utf-8", "replace").splitlines()
    dt = time.time() - t0
    (rd / "claude.jsonl").write_text("\n".join(lines), encoding="utf-8")
    msgs = [json.loads(l) for l in lines if l.startswith("{")]
    res = next((m for m in msgs if m.get("type") == "result"), {})
    calls = [c["name"].replace("mcp__cad__", "") for m in msgs if m.get("type") == "assistant"
             for c in m["message"].get("content", []) if c.get("type") == "tool_use"]
    ck = subprocess.run([str(KERNEL), str(H / "check.py"), task["id"], label, str(rd)], capture_output=True, timeout=600)
    try:
        check = json.loads(ck.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except Exception:
        check = {"pass": False, "error": "判定脚本出错：" + ck.stderr.decode("utf-8", "replace")[-400:]}
        (rd / "check.json").write_text(json.dumps(check, ensure_ascii=False), encoding="utf-8")
    u = res.get("usage", {})
    row = {"task": task["id"], "arm": label, "model": MODEL, "rep": rep, "pass": check.get("pass"), "items": check.get("items"),
           "seconds": round(dt, 1), "python_runs": calls.count("run_python"),
           "doc_reads": calls.count("read_file") + calls.count("list_dir"),
           "cost_usd": res.get("total_cost_usd"), "turns": res.get("num_turns"), "stop": res.get("subtype"),
           "input_tokens": u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0),
           "output_tokens": u.get("output_tokens", 0), "final": (res.get("result") or "")[:300]}
    with open(ROOT / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in row.items() if k != "final"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    tid, arms = sys.argv[1], sys.argv[2]
    rep = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    tag = "-opus" if "--opus" in sys.argv else ("-fable" if "--fable" in sys.argv else "")
    for task in TASKS:
        if tid in ("all", task["id"]):
            for arm in arms:
                run(task, arm, rep, tag)
