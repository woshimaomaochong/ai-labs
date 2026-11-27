"""工具调用实测：训练见过的 5 种工具 / 没见过的 5 种桌面工具 / 3 个不该调工具的问题，每题 5 次（种子 1~5）。
判定：格式（<tool_call>{json}</tool_call> 能解析）、工具名、参数分开记。输出 /work/toolprobe.jsonl"""
import json, os, re, sys, torch
sys.path.insert(0, "/work/minimind-master"); os.chdir("/work/minimind-master")
sys.path.insert(0, "/work/minimind-master/scripts")
from transformers import AutoTokenizer
from model.model_minimind import MiniMindConfig, MiniMindForCausalLM
import importlib.util
spec = importlib.util.spec_from_file_location("et", "scripts/eval_toolcall.py"); et = importlib.util.module_from_spec(spec)
sys.argv = ["x"]; spec.loader.exec_module(et)
SEEN = et.TOOL_MAP


def fn(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}}}


NEW = {t["function"]["name"]: t for t in [
    fn("open_app", "打开电脑上的应用程序", {"app_name": {"type": "string", "description": "应用名称，如 计算器、记事本、浏览器"}}, ["app_name"]),
    fn("set_timer", "设置一个倒计时闹钟", {"minutes": {"type": "integer", "description": "多少分钟后提醒"}}, ["minutes"]),
    fn("create_note", "新建一条笔记", {"title": {"type": "string", "description": "笔记标题"}, "content": {"type": "string", "description": "笔记内容"}}, ["title", "content"]),
    fn("adjust_volume", "调整电脑音量", {"level": {"type": "integer", "description": "音量，0 到 100"}}, ["level"]),
]}
T = {**SEEN, **NEW}
s = lambda a: str(a)
CASES = [
    ("见过", "帮我算一下 256 乘以 37 等于多少", ["calculate_math", "get_current_time"], "calculate_math", lambda a: "256" in s(a) and "37" in s(a)),
    ("见过", "现在几点了？", ["get_current_time", "calculate_math"], "get_current_time", lambda a: True),
    ("见过", "北京今天天气怎么样？", ["get_current_weather", "get_current_time"], "get_current_weather", lambda a: "北京" in s(a) or "Beijing" in s(a)),
    ("见过", "查一下美元兑人民币汇率", ["get_exchange_rate", "get_current_time"], "get_exchange_rate", lambda a: ("USD" in s(a) or "美元" in s(a)) and ("CNY" in s(a) or "人民币" in s(a) or "RMB" in s(a))),
    ("见过", "帮我把100公里换算成英里", ["unit_converter", "calculate_math"], "unit_converter", lambda a: "100" in s(a)),
    ("没见过", "帮我打开计算器", ["open_app", "set_timer", "create_note"], "open_app", lambda a: "计算器" in s(a) or "calc" in s(a).lower()),
    ("没见过", "帮我打开记事本", ["open_app", "set_timer", "create_note"], "open_app", lambda a: "记事本" in s(a) or "notepad" in s(a).lower()),
    ("没见过", "定一个10分钟的闹钟", ["set_timer", "open_app", "create_note"], "set_timer", lambda a: str(a.get("minutes")) == "10" if isinstance(a, dict) else False),
    ("没见过", "新建一个笔记，标题是购物清单，内容是牛奶和面包", ["create_note", "open_app", "set_timer"], "create_note", lambda a: "购物清单" in s(a.get("title", "")) and "牛奶" in s(a.get("content", "")) if isinstance(a, dict) else False),
    ("没见过", "把音量调到30", ["adjust_volume", "open_app"], "adjust_volume", lambda a: str(a.get("level")) == "30" if isinstance(a, dict) else False),
    ("不该调", "你好，你是谁？", ["calculate_math", "get_current_time"], None, None),
    ("不该调", "讲一个笑话", ["get_current_weather", "get_current_time"], None, None),
    ("不该调", "为什么天空是蓝色的？", ["calculate_math", "get_current_weather"], None, None),
]
tok = AutoTokenizer.from_pretrained("model")
m = MiniMindForCausalLM(MiniMindConfig(hidden_size=768, num_hidden_layers=8))
m.load_state_dict(torch.load("out/full_sft_768.pth", map_location="cpu"), strict=True)
m = m.half().eval().cuda()
out = open("/work/toolprobe.jsonl", "w", encoding="utf-8")
for kind, q, tools, want, chk in CASES:
    for seed in range(1, 6):
        msgs = [{"role": "user", "content": q}]
        text = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, tools=[T[n] for n in tools], open_thinking=False)
        x = tok(text, return_tensors="pt").to("cuda")
        torch.manual_seed(seed)
        with torch.no_grad():
            y = m.generate(x["input_ids"], attention_mask=x["attention_mask"], max_new_tokens=160, do_sample=True, temperature=0.7, top_p=0.9,
                           pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
        raw = tok.decode(y[0][len(x["input_ids"][0]):], skip_special_tokens=False).replace(tok.eos_token or "", "")
        blocks = re.findall(r"<tool_call>(.*?)</tool_call>", raw, re.S)
        calls = []
        for b in blocks:
            try: calls.append(json.loads(b.strip()))
            except Exception: calls.append({"_bad": b.strip()[:120]})
        good = [c for c in calls if "_bad" not in c]
        called = bool(blocks)
        if want is None:
            ok_name = ok_args = (not called)
        else:
            c0 = next((c for c in good if c.get("name") == want), None)
            ok_name = c0 is not None
            args = c0.get("arguments", {}) if c0 else {}
            if isinstance(args, str):
                try: args = json.loads(args)
                except Exception: pass
            ok_args = bool(c0) and bool(chk(args))
        out.write(json.dumps({"kind": kind, "q": q, "tools": tools, "want": want, "seed": seed, "raw": raw, "called": called,
                              "fmt_ok": called and len(good) == len(calls), "name_ok": ok_name, "args_ok": ok_args, "calls": calls}, ensure_ascii=False) + "\n")
        out.flush()
print("TOOLPROBE_DONE")
