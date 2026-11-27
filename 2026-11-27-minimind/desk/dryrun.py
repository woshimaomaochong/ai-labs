"""空跑：用小助手同一套 7 个工具问一遍，每题 5 个种子，只记录它想调用什么（不执行任何动作）。输出 dryrun.jsonl"""
import json, re, sys, time
from mm_infer import MiniMind
from assistant import TOOLS
QS = ["帮我打开计算器", "帮我打开记事本", "打开画图", "定一个10分钟的闹钟", "新建一个笔记，标题是购物清单，内容是牛奶和面包",
      "把音量调到30", "现在几点了？", "帮我算一下 256 乘以 37", "北京今天天气怎么样？", "你好，你是谁？", "讲一个笑话", "帮我关机"]
m = MiniMind()
out = open("dryrun.jsonl", "w", encoding="utf-8")
for q in QS:
    for seed in range(1, 6):
        t0 = time.time()
        ids = m.encode(MiniMind.prompt(q, TOOLS))
        gen = m.generate(ids, max_new=160, seed=seed)
        raw = m.decode(gen)
        calls = []
        for b in re.findall(r"<tool_call>(.*?)</tool_call>", raw, re.S):
            try: calls.append(json.loads(b.strip()))
            except Exception: calls.append({"_bad": b.strip()[:80]})
        out.write(json.dumps({"q": q, "seed": seed, "raw": raw, "calls": calls, "sec": round(time.time() - t0, 2), "tok": len(gen)}, ensure_ascii=False) + "\n"); out.flush()
        print(q, seed, [c.get("name", "BAD") for c in calls], round(len(gen) / (time.time() - t0), 1), "tok/s", flush=True)
