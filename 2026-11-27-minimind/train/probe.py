"""用同一组提问，挨个问训练途中的快照：预训练（续写）7 个时间点，对话训练 6 个时间点。输出 /work/probe.jsonl"""
import json, glob, os, sys, time, torch
sys.path.insert(0, "/work/minimind-master")
os.chdir("/work/minimind-master")
from transformers import AutoTokenizer
from model.model_minimind import MiniMindConfig, MiniMindForCausalLM

tok = AutoTokenizer.from_pretrained("model")
dev = "cuda"
PRE = sorted(glob.glob("/work/snaps/pretrain_768_*.pth"))
SFT = sorted(glob.glob("/work/snaps/full_sft_768_*.pth"))
pre_pts = [("随机初始化", None, 0)] + [(f"预训练 {k + 1}000 步", PRE[k], (k + 1) * 1000) for k in (0, 1, 3, 7, 15)] + [("预训练完成", "out/pretrain_768.pth", 39695)]
sft_pts = [("对话训练前（只有预训练）", "out/pretrain_768.pth", 0)] + [(f"对话训练 {k + 1}000 步", SFT[k], (k + 1) * 1000) for k in (1, 7, 19, 39)] + [("对话训练完成", "out/full_sft_768.pth", 56608)]
CONT = ["中国的首都是", "天空是蓝色的，因为", "从前有座山，山里有座庙，", "人工智能是"]
QA = [("中国的首都是哪里？", ["北京"]), ("水的化学式是什么？", ["H2O", "H₂O"]), ("一年有几个月？", ["12", "十二"]),
      ("太阳从哪个方向升起？", ["东"]), ("1 加 1 等于几？", ["2", "二"]), ("鲁迅是哪个国家的作家？", ["中国"]),
      ("地球围绕什么转？", ["太阳"]), ("一个星期有几天？", ["7", "七"]), ("熊猫主要吃什么？", ["竹"]), ("水在多少摄氏度结冰？", ["0", "零"])]
OPEN = ["你是谁？", "为什么天空是蓝色的？", "推荐一些中国的美食", "用一句话安慰一个考试没考好的朋友"]

def load(path):
    m = MiniMindForCausalLM(MiniMindConfig(hidden_size=768, num_hidden_layers=8))
    if path:
        m.load_state_dict(torch.load(path, map_location="cpu"), strict=True)
    else:
        torch.manual_seed(0); m.apply(m._init_weights) if hasattr(m, "_init_weights") else None
    return m.half().eval().to(dev)

def gen(m, text, chat, n):
    s = tok.apply_chat_template([{"role": "user", "content": text}], tokenize=False, add_generation_prompt=True) if chat else tok.bos_token + text
    x = tok(s, return_tensors="pt").to(dev)
    torch.manual_seed(42)
    with torch.no_grad():
        y = m.generate(inputs=x["input_ids"], attention_mask=x["attention_mask"], max_new_tokens=n, do_sample=True, temperature=0.7, top_p=0.9,
                       pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
    return tok.decode(y[0][len(x["input_ids"][0]):], skip_special_tokens=True)

out = open("/work/probe.jsonl", "w", encoding="utf-8")
for stage, pts, chat in (("pretrain", pre_pts, False), ("sft", sft_pts, True)):
    for label, path, step in pts:
        m = load(path); t0 = time.time()
        items = CONT if not chat else [q for q, _ in QA] + OPEN
        for q in items:
            a = gen(m, q, chat, 100 if not chat else 160)
            ok = None
            for qq, keys in QA:
                if chat and qq == q: ok = any(k in a for k in keys)
            out.write(json.dumps({"stage": stage, "label": label, "step": step, "ckpt": os.path.basename(path or "random"), "q": q, "a": a, "ok": ok}, ensure_ascii=False) + "\n"); out.flush()
        print(label, "done", round(time.time() - t0, 1), "s", flush=True)
        del m; torch.cuda.empty_cache()
print("PROBE_DONE", flush=True)
