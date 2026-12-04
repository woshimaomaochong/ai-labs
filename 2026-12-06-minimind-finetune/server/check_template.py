"""确认：训练时 chat_template 渲染出来的文字 == 我们推理时 MiniMind.prompt 拼出来的文字（工具说明、对话格式一字不差）。"""
import json, sys
sys.path.insert(0, "/work/minimind-master")
from transformers import AutoTokenizer
tok = AutoTokenizer.from_pretrained("/work/minimind-master/model")
row = json.loads(open("/work/fix/sample.json", encoding="utf-8").read())
conv = row["conversations"]
msgs, tools = [], None
for m in conv:
    m = dict(m)
    if m.get("role") == "system" and m.get("tools"):
        tools = json.loads(m["tools"])
    if isinstance(m.get("tool_calls"), str):
        m["tool_calls"] = json.loads(m["tool_calls"])
    msgs.append(m)
full = tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False, tools=tools)
print(full)
print("=====")
print(json.dumps(full))
