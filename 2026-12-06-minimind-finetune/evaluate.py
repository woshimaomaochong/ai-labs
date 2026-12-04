"""整轮空跑评测（不执行任何动作）：提问 → 它的输出 → 解析工具调用 → 假执行器给结果 → 它说最后一句 → 严格判定。
用法：python evaluate.py <名字> [--weights X.pth] [--shots] [--guard] [--seeds 5] [--set demo|held|all]
  --shots  系统提示里加几条示范（改提示词）
  --guard  输出护栏：写工具调用时只允许 7 个工具名 + 该工具的参数名 + 合法格式；整段加防复读
输出 runs/<名字>.jsonl 与汇总。推理全部用我们自己的 mm_infer.py（本机 CPU）。"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import torch

HERE = Path(__file__).resolve().parent
DESK = HERE.parent / "2026-11-27-minimind" / "desk"
sys.path.insert(0, str(DESK))
from mm_infer import BOS, EOS, L, MiniMind  # noqa: E402
from assistant import TOOLS, APPS, safe_calc  # noqa: E402
import cases  # noqa: E402

torch.set_num_threads(4)
SPEC = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}

SHOTS = ("\n\n# Examples\n"
         "用户：打开记事本\n<tool_call>\n{\"name\": \"open_app\", \"arguments\": {\"app_name\": \"记事本\"}}\n</tool_call>\n"
         "用户：15分钟后提醒我\n<tool_call>\n{\"name\": \"set_timer\", \"arguments\": {\"minutes\": 15}}\n</tool_call>\n"
         "用户：12加30是多少\n<tool_call>\n{\"name\": \"calculate_math\", \"arguments\": {\"expression\": \"12+30\"}}\n</tool_call>\n"
         "用户：你好\n你好！我是你的桌面小助手，有什么可以帮你？（不需要工具时直接回答，不要调用工具）\n"
         "用户：帮我点个外卖\n抱歉，我没有点外卖的功能。（没有合适的工具时直接说明做不到）")


def build_prompt(q, shots, nl=False):
    p = MiniMind.prompt(q, TOOLS)
    if nl:  # 和训练数据格式对齐：训练时 system 内容为空，模板渲染成「system\n\n\n# Tools」
        p = p.replace("system\n# Tools", "system\n\n\n# Tools", 1)
    if shots:
        p = p.replace("\n</tool_call>" + EOS + "\n" + BOS + "user", "\n</tool_call>" + SHOTS + EOS + "\n" + BOS + "user", 1)
    return p


# ---------------- 护栏：工具调用的合法前缀检查 ----------------
class Done(Exception):
    pass


class Bad(Exception):
    pass


def valid_call_prefix(s):
    """s = <tool_call> 之后已经写出的文字。能补成合法调用 → True。"""
    i = 0

    def ws():
        nonlocal i
        while i < len(s) and s[i] in " \n\t":
            i += 1
        if i >= len(s):
            raise Done

    def lit(t):
        nonlocal i
        rest = s[i:i + len(t)]
        if rest == t:
            i += len(t)
            return
        if t.startswith(rest) and i + len(rest) >= len(s):
            raise Done
        raise Bad

    def choice(opts):
        nonlocal i
        rest = s[i:]
        for o in opts:
            if rest.startswith(o):
                i += len(o)
                return o
        if any(o.startswith(rest) for o in opts):
            raise Done
        raise Bad

    try:
        ws(); lit("{"); ws(); lit('"name"'); ws(); lit(":"); ws(); lit('"')
        name = choice([n + '"' for n in SPEC])[:-1]
        props, req = SPEC[name]["properties"], set(SPEC[name]["required"])
        ws(); lit(","); ws(); lit('"arguments"'); ws(); lit(":"); ws(); lit("{"); ws()
        used = set()
        while True:
            if s[i] == "}":
                if not req <= used:
                    raise Bad
                i += 1
                break
            if used:
                lit(","); ws()
            lit('"')
            key = choice([k + '"' for k in props if k not in used])[:-1]
            used.add(key)
            ws(); lit(":"); ws()
            if props[key]["type"] == "integer":
                j = i
                while i < len(s) and s[i].isdigit():
                    i += 1
                if i >= len(s):
                    raise Done
                if i == j:
                    raise Bad
            else:
                lit('"')
                while i < len(s) and s[i] not in '"\n':
                    i += 1
                if i >= len(s):
                    raise Done
                if s[i] == "\n":
                    raise Bad
                i += 1
            ws()
            if s[i] == "}":
                continue
            if s[i] != ",":
                raise Bad
        ws(); lit("}"); ws(); lit("</tool_call>")
        return i == len(s)  # 写完 </tool_call> 后不许再多字
    except Done:
        return True
    except Bad:
        return False
    except IndexError:
        return True


class Gen:
    def __init__(self, weights=None):
        self.m = MiniMind(weights) if weights else MiniMind()
        tok = self.m.tok
        self.piece = [tok.decode([i], skip_special_tokens=False) for i in range(tok.get_vocab_size())]
        self.tc_open = tok.token_to_id("<tool_call>")

    @torch.inference_mode()
    def run(self, prompt, seed, max_new, guard=False, ban_call=False, temperature=0.7, top_p=0.9, top_k=50, rep=1.3):
        m = self.m
        torch.manual_seed(seed)
        ids = m.encode(prompt)
        cache = [None] * L
        lg = m.logits(ids, 0, cache)
        out, pos, text = [], len(ids), ""
        call = None  # 正在写工具调用时 = <tool_call> 之后的文字
        for _ in range(max_new):
            lg = lg.clone()
            if guard and out:  # 防复读：写过的字降权（工具调用里面不降，JSON 结构要重复用引号）
                if call is None:
                    prev = torch.tensor(sorted(set(out)))
                    v = lg[prev]
                    lg[prev] = torch.where(v > 0, v / rep, v * rep)
            if ban_call and self.tc_open is not None:
                lg[self.tc_open] = -float("inf")
            lg = lg / temperature
            if guard and call is not None:
                order = torch.argsort(lg, descending=True)[:400].tolist()
                ok = [t for t in order if t != m.eos_id and valid_call_prefix(call + self.piece[t])]
                mask = torch.full_like(lg, -float("inf"))
                if not ok:
                    break
                mask[ok] = 0
                lg = lg + mask
            lg[lg < torch.topk(lg, top_k).values[-1]] = -float("inf")
            sl, si = torch.sort(lg, descending=True)
            cut = torch.cumsum(torch.softmax(sl, -1), -1) > top_p
            cut[1:] = cut[:-1].clone(); cut[0] = False
            lg[si[cut]] = -float("inf")
            nxt = int(torch.multinomial(torch.softmax(lg, -1), 1))
            if nxt == m.eos_id:
                break
            out.append(nxt)
            if call is not None:
                call += self.piece[nxt]
                if call.rstrip().endswith("</tool_call>"):
                    call = None
            elif guard and self.piece[nxt].endswith("<tool_call>"):
                call = ""
            lg = m.logits([nxt], pos, cache)
            pos += 1
        return m.decode(out)


def parse_calls(raw):
    calls = []
    for b in re.findall(r"<tool_call>(.*?)</tool_call>", raw, re.S):
        try:
            c = json.loads(b.strip())
            if isinstance(c.get("arguments"), str):
                try:
                    c["arguments"] = json.loads(c["arguments"])
                except Exception:
                    pass
            calls.append(c)
        except Exception:
            calls.append({"_bad": b.strip()[:80]})
    if not calls and "<tool_call>" in raw:  # 只写了开头没写完
        calls.append({"_bad": raw.split("<tool_call>", 1)[1][:80]})
    return calls


def fake_exec(c):
    name, a = c.get("name"), c.get("arguments") if isinstance(c.get("arguments"), dict) else {}
    if name == "open_app":
        app = str(a.get("app_name", "")).strip()
        return {"result": f"已打开{app}"} if (APPS.get(app) or APPS.get(app.lower())) else {"error": f"没有这个应用：{app}"}
    if name == "set_timer":
        return {"result": f"已设置{a.get('minutes')}分钟提醒"}
    if name == "create_note":
        return {"result": f"已新建笔记《{a.get('title', '')}》"}
    if name == "adjust_volume":
        return {"result": f"音量已调到{a.get('level')}"}
    if name == "get_current_time":
        return {"datetime": cases.NOW}
    if name == "calculate_math":
        try:
            return {"result": str(safe_calc(a.get("expression", "")))}
        except Exception:
            return {"error": "算不了"}
    if name == "get_current_weather":
        return {"city": a.get("location", ""), "temperature": "22°C", "condition": "晴"}
    return {"error": f"不存在的工具：{name}"}


def turn(g, q, seed, shots, guard, nl=False):
    p = build_prompt(q, shots, nl)
    raw = g.run(p, seed, 160, guard=guard)
    calls = parse_calls(raw)
    good = [c for c in calls if "_bad" not in c]
    if good:
        results = [fake_exec(c) for c in good]
        follow = p + raw.strip() + EOS + "\n" + "".join(
            BOS + "user\n<tool_response>\n" + json.dumps(r, ensure_ascii=False) + "\n</tool_response>" + EOS + "\n" for r in results
        ) + BOS + "assistant\n<think>\n\n</think>\n\n"
        final = g.run(follow, seed, 120, guard=guard, ban_call=guard)
    elif calls:
        final = ""  # 格式坏了，执行器什么也做不了
    else:
        final = raw
    return raw, calls, final


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("--weights")
    ap.add_argument("--shots", action="store_true")
    ap.add_argument("--guard", action="store_true")
    ap.add_argument("--nl", action="store_true", help="系统提示格式和训练数据对齐")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--set", default="all", choices=["demo", "held", "all", "demo11"])
    a = ap.parse_args()
    g = Gen(a.weights)
    (HERE / "runs").mkdir(exist_ok=True)
    out = open(HERE / "runs" / f"{a.name}.jsonl", "w", encoding="utf-8")
    jobs = []
    if a.set in ("demo", "all"):
        jobs += [("demo", q, e, s) for q, e in cases.DEMO for s in range(1, a.seeds + 1)]
    if a.set in ("held", "all"):
        jobs += [("held", q, e, s) for q, e in cases.HELD for s in range(1, a.seeds + 1)]
    if a.set in ("demo11", "all"):
        exp = dict(cases.DEMO)
        jobs += [("demo11", q, exp[q], s) for q, s in cases.DEMO_SEEDS]
    tally = {}
    t0 = time.time()
    for k, (part, q, exp, seed) in enumerate(jobs):
        raw, calls, final = turn(g, q, seed, a.shots, a.guard, a.nl)
        act, ok, why = cases.judge(exp, [c for c in calls], final)
        rec = {"part": part, "q": q, "seed": seed, "raw": raw, "calls": calls, "final": final, "act": act, "ok": ok, "why": why}
        out.write(json.dumps(rec, ensure_ascii=False) + "\n"); out.flush()
        t = tally.setdefault(part, [0, 0, 0])
        t[0] += act; t[1] += ok; t[2] += 1
        print(f"[{k + 1}/{len(jobs)} {time.time() - t0:.0f}s] {part} {q} s{seed}: {'✓' if ok else '✗'} {why}", flush=True)
    summary = {p: {"动作对": v[0], "整轮对": v[1], "共": v[2]} for p, v in tally.items()}
    print(json.dumps(summary, ensure_ascii=False))
    (HERE / "runs" / f"{a.name}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
