"""重新判定所有 runs/* 并汇总：python summarize.py → summary.json + 打印表格。
用时取 results.jsonl 里该次的最后一行；费用、轮数取 claude.jsonl 的 result。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"E:\cad_lab")
KERNEL = ROOT / "kernel" / "Scripts" / "python.exe"
sys.stdout.reconfigure(encoding="utf-8")

secs = {}
for l in (ROOT / "results.jsonl").read_text(encoding="utf-8").splitlines():
    r = json.loads(l)
    secs[f"{r['task']}_{r['arm']}_{r['rep']}"] = r["seconds"]

rows = []
for rd in sorted((ROOT / "runs").iterdir()):
    if not rd.is_dir() or rd.name.count("_") != 2:
        continue
    tid, arm, rep = rd.name.split("_")
    p = subprocess.run([str(KERNEL), str(ROOT / "harness" / "check.py"), tid, arm, str(rd)], capture_output=True, timeout=900)
    try:
        ck = json.loads(p.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except Exception:
        ck = {"pass": False, "error": p.stderr.decode("utf-8", "replace")[-300:]}
    msgs = [json.loads(x) for x in (rd / "claude.jsonl").read_text(encoding="utf-8").splitlines() if x.startswith("{")]
    res = next((m for m in msgs if m.get("type") == "result"), {})
    tl = [json.loads(x) for x in (rd / "tool_log.jsonl").read_text(encoding="utf-8").splitlines()] if (rd / "tool_log.jsonl").exists() else []
    rows.append({"run": rd.name, "task": tid, "arm": arm, "rep": int(rep), "pass": ck.get("pass"), "items": ck.get("items"),
                 "error": ck.get("error"), "watertight": ck.get("watertight"), "bodies": ck.get("bodies"), "genus": ck.get("genus"),
                 "volume": ck.get("volume"), "volume_err_pct": ck.get("volume_err_pct"), "extents_err_mm": ck.get("extents_err_mm"),
                 "teeth": ck.get("teeth_found"), "triangles": ck.get("triangles"),
                 "seconds": secs.get(rd.name), "cost_usd": res.get("total_cost_usd"), "turns": res.get("num_turns"),
                 "py_runs": sum(1 for t in tl if t.get("tool") == "run_python"),
                 "py_errors": sum(1 for t in tl if t.get("tool") == "run_python" and t.get("error")),
                 "doc_reads": sum(1 for t in tl if t.get("tool") in ("read_file", "list_dir")),
                 "final": (res.get("result") or "")[:600]})
(ROOT / "summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
for r in rows:
    bad = [k for k, v in (r["items"] or {}).items() if not v]
    print(f"{r['run']:10s} {'过' if r['pass'] else '× '} 实体={r['bodies']} 封闭={r['watertight']} 孔={r['genus']} "
          f"体积误差={r['volume_err_pct']} 尺寸误差={r['extents_err_mm']} 齿={r['teeth']} "
          f"| {r['seconds']}s ${r['cost_usd']:.3f} py={r['py_runs']}/{r['py_errors']}错 文档={r['doc_reads']} | 没过：{bad} {r['error'] or ''}")
