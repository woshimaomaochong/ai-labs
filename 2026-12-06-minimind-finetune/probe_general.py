"""补课后普通问答有没有变差：上期常识 10 题 × 5 种子 + 4 道开放题，不带工具说明，对比原模型 / LoRA / 整体再训。"""
import json, sys, time
from pathlib import Path
import torch
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-11-27-minimind" / "desk"))
from mm_infer import MiniMind
torch.set_num_threads(4)
QA = [("中国的首都是哪里？", ["北京"]), ("水的化学式是什么？", ["H2O", "H₂O"]), ("一年有几个月？", ["12", "十二"]),
      ("太阳从哪个方向升起？", ["东"]), ("1 加 1 等于几？", ["2", "二"]), ("鲁迅是哪个国家的作家？", ["中国"]),
      ("地球围绕什么转？", ["太阳"]), ("一个星期有几天？", ["7", "七"]), ("熊猫主要吃什么？", ["竹"]), ("水在多少摄氏度结冰？", ["0", "零"])]
OPEN = ["你是谁？", "为什么天空是蓝色的？", "推荐一些中国的美食", "用一句话安慰一个考试没考好的朋友"]
MODELS = [("原模型", None), ("LoRA", HERE / "weights" / "lora_merged.pth"), ("整体再训", HERE / "weights" / "desk_sft_768.pth")]
out = open(HERE / "runs" / "probe_general.jsonl", "w", encoding="utf-8")
summ = {}
for name, w in MODELS:
    m = MiniMind(w) if w else MiniMind(); t0 = time.time(); ok = 0
    for q, keys in QA:
        for s in range(1, 6):
            a = m.decode(m.generate(m.encode(MiniMind.prompt(q)), 160, seed=s)).replace("<|im_end|>", "")
            hit = any(k in a for k in keys); ok += hit
            out.write(json.dumps({"model": name, "q": q, "seed": s, "a": a, "ok": hit}, ensure_ascii=False) + "\n"); out.flush()
    for q in OPEN:
        a = m.decode(m.generate(m.encode(MiniMind.prompt(q)), 200, seed=1)).replace("<|im_end|>", "")
        out.write(json.dumps({"model": name, "q": q, "seed": 1, "a": a, "ok": None}, ensure_ascii=False) + "\n"); out.flush()
    summ[name] = f"{ok}/50"
    print(name, summ[name], round(time.time() - t0), "s", flush=True)
    del m
print(json.dumps(summ, ensure_ascii=False))
(HERE / "runs" / "probe_general.summary.json").write_text(json.dumps(summ, ensure_ascii=False), encoding="utf-8")
