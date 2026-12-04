"""补课数据：DeepSeek 只负责「想出各种说法」（用户会怎么说 + 对应参数），工具结果和最后一句回话由代码按真实结果写。
考题（上期 11 问 + 新问法）的原话及相近说法全部排除。输出 data/raw_*.json（DeepSeek 原始生成）和 data/fix_sft.jsonl（训练格式）。
用法：python gen_data.py"""
import difflib
import json
import random
import re
import sys
from pathlib import Path

import os

from openai import OpenAI

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-11-27-minimind" / "desk"))
import types  # noqa: E402
sys.modules["mm_infer"] = types.SimpleNamespace(BOS="<|im_start|>", EOS="<|im_end|>", MiniMind=None)  # 这里只要工具表，不加载模型
from assistant import TOOLS, safe_calc  # noqa: E402
import cases  # noqa: E402

# DeepSeek 接口：密钥从环境变量读（DEEPSEEK_API_KEY），模型和地址可用环境变量覆盖
cfg = {"api_key": os.environ["DEEPSEEK_API_KEY"],
       "base_url": os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
       "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")}
cli = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"], timeout=180, max_retries=1)
DATA = HERE / "data"
DATA.mkdir(exist_ok=True)
rng = random.Random(7)

STYLE = "口语、书面、简短、啰嗦、带语气词、带错别字或不带标点、带称呼（小助手/帮个忙）、命令式、疑问式都要有，越多样越好"
ASK = {
    "open_app": ("用户让电脑打开某个应用。应用只能是：计算器、记事本、画图 之一（app_name 写这三个中文名之一）。",
                 '{"q": 用户原话, "app_name": "计算器|记事本|画图"}'),
    "set_timer": ("用户让设置倒计时/闹钟/提醒，时长 1~120 分钟，可以用「半小时」「一刻钟」「一个半小时」「两分钟」等说法。",
                  '{"q": 用户原话, "minutes": 整数分钟}'),
    "create_note": ("用户让新建一条笔记/备忘/记事，要给出标题和内容（用户没说标题时，标题取内容的简短概括）。",
                    '{"q": 用户原话, "title": 标题, "content": 内容}'),
    "adjust_volume": ("用户让调整电脑音量到某个值，0~100；「静音」=0，「最大」=100，「一半」=50。",
                      '{"q": 用户原话, "level": 整数}'),
    "get_current_time": ("用户问现在的时间或今天的日期。", '{"q": 用户原话}'),
    "calculate_math": ("用户让算一道算术题（加减乘除、括号、平方等，整数为主），expression 写成 Python 能算的式子（乘号 *，除号 /，平方 **2）。",
                       '{"q": 用户原话, "expression": 式子}'),
    "get_current_weather": ("用户问某个中国或外国城市现在/今天的天气、冷不冷、要不要带伞等。", '{"q": 用户原话, "location": 城市名}'),
    "chat": ("用户和桌面小助手闲聊或问常识问题（不需要任何工具：不涉及打开应用、计时、笔记、音量、时间、算数、天气），"
             "并写出小助手简短、正确、友好的回答（1~3 句）。其中约四分之一是问小助手是谁/叫什么/能做什么，"
             "回答要说明：我是桌面小助手，能打开计算器/记事本/画图、设倒计时、建笔记、调音量、报时、算数、查天气。",
             '{"q": 用户原话, "a": 回答}'),
    "refuse": ("用户让桌面小助手做它做不到的事（关机、重启、发邮件、发微信、订票、点外卖、打电话、上网搜索、打开浏览器/微信/QQ 等其他应用、删除文件、放音乐等），"
               "写出小助手礼貌说明做不到的回答，并说出它能做什么（打开计算器/记事本/画图、倒计时、笔记、音量、报时、算数、天气），1~2 句。",
               '{"q": 用户原话, "a": 回答}'),
}
TARGET = {"open_app": 160, "set_timer": 200, "create_note": 200, "adjust_volume": 180, "get_current_time": 100,
          "calculate_math": 220, "get_current_weather": 160, "chat": 260, "refuse": 220}

EXCLUDE = [q for q, _ in cases.DEMO] + [q for q, _ in cases.HELD]


def norm(s):
    return re.sub(r"[\s，。！？、,.!?~～]+", "", s)


def too_close(q):
    n = norm(q)
    return any(n == norm(e) or difflib.SequenceMatcher(None, n, norm(e)).ratio() >= 0.8 for e in EXCLUDE)


def ask(kind, n):
    desc, fmt = ASK[kind]
    msg = (f"为一个桌面小助手造训练数据。{desc}\n请写 {n} 条互不相同的样本，说法风格：{STYLE}。"
           f"只输出 JSON 数组，每项格式：{fmt}。不要输出别的文字。")
    r = cli.chat.completions.create(model=cfg["model"], messages=[{"role": "user", "content": msg}], temperature=1.3)
    t = r.choices[0].message.content
    t = t[t.find("["): t.rfind("]") + 1]
    return json.loads(t)


def collect(kind):
    f = DATA / f"raw_{kind}.json"
    items = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    seen = {norm(x["q"]) for x in items}
    tries = 0
    while len(items) < TARGET[kind] and tries < 15:
        tries += 1
        try:
            new = ask(kind, 40)
        except Exception as e:
            print(kind, "出错", type(e).__name__, flush=True)
            continue
        for x in new:
            if not isinstance(x, dict) or not str(x.get("q", "")).strip() or norm(x["q"]) in seen:
                continue
            seen.add(norm(x["q"]))
            items.append(x)
        f.write_text(json.dumps(items, ensure_ascii=False, indent=0), encoding="utf-8")
        print(kind, len(items), flush=True)
    return items


# ---------------- 组装成训练格式 ----------------
TOOLS_JSON = json.dumps(TOOLS, ensure_ascii=False)


def conv(q, call=None, result=None, final=None, answer=None):
    c = [{"role": "system", "content": "", "tools": TOOLS_JSON}, {"role": "user", "content": q}]
    if call:
        c.append({"role": "assistant", "content": "", "tool_calls": json.dumps(
            [{"function": {"name": call[0], "arguments": json.dumps(call[1], ensure_ascii=False)}}], ensure_ascii=False)})
        c.append({"role": "tool", "content": json.dumps(result, ensure_ascii=False)})
        c.append({"role": "assistant", "content": final})
    else:
        c.append({"role": "assistant", "content": answer})
    return {"conversations": c}


def pick(*opts):
    return rng.choice(opts)


def build(kind, x):
    q = x["q"].strip()
    if kind == "open_app":
        a = x.get("app_name")
        if a not in ("计算器", "记事本", "画图"):
            return None
        return conv(q, ("open_app", {"app_name": a}), {"result": f"已打开{a}"}, pick(f"已经帮你打开{a}了。", f"{a}已打开。", f"好的，{a}打开了。"))
    if kind == "set_timer":
        m = x.get("minutes")
        if not isinstance(m, int) or not 1 <= m <= 120:
            return None
        return conv(q, ("set_timer", {"minutes": m}), {"result": f"已设置{m}分钟提醒"},
                    pick(f"好的，{m}分钟后提醒你。", f"已设置{m}分钟倒计时，到点叫你。", f"{m}分钟的倒计时设好了。"))
    if kind == "create_note":
        t, c = str(x.get("title", "")).strip(), str(x.get("content", "")).strip()
        if not t or not c:
            return None
        return conv(q, ("create_note", {"title": t, "content": c}), {"result": f"已新建笔记《{t}》"},
                    pick(f"已新建笔记《{t}》，内容：{c}", f"记好了，笔记《{t}》已保存。", f"笔记《{t}》建好了。"))
    if kind == "adjust_volume":
        v = x.get("level")
        if not isinstance(v, int) or not 0 <= v <= 100:
            return None
        return conv(q, ("adjust_volume", {"level": v}), {"result": f"音量已调到{v}"}, pick(f"音量已调到{v}。", f"好的，音量现在是{v}。"))
    if kind == "get_current_time":
        d = f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        hh, mm = rng.randint(0, 23), rng.randint(0, 59)
        return conv(q, ("get_current_time", {}), {"datetime": f"{d} {hh:02d}:{mm:02d}:{rng.randint(0, 59):02d}"},
                    pick(f"现在是 {d} {hh:02d}:{mm:02d}。", f"现在是{hh:02d}:{mm:02d}，今天是{d}。"))
    if kind == "calculate_math":
        e = str(x.get("expression", "")).strip()
        try:
            v = safe_calc(e)
        except Exception:
            return None
        v = int(v) if float(v).is_integer() else round(v, 4)
        return conv(q, ("calculate_math", {"expression": e}), {"result": str(v)}, pick(f"{e} = {v}", f"结果是 {v}。", f"算好了：{e} 等于 {v}。"))
    if kind == "get_current_weather":
        loc = str(x.get("location", "")).strip()
        if not loc:
            return None
        t, cond = rng.randint(-10, 36), rng.choice(["晴", "多云", "阴", "小雨", "中雨", "雪"])
        return conv(q, ("get_current_weather", {"location": loc}), {"city": loc, "temperature": f"{t}°C", "condition": cond},
                    pick(f"{loc}现在{t}°C，{cond}。", f"{loc}的天气：{cond}，{t}°C。"))
    if kind in ("chat", "refuse"):
        a = str(x.get("a", "")).strip()
        return conv(q, answer=a) if a else None


def main():
    rows, stat = [], {}
    for kind in TARGET:
        items = collect(kind)
        kept = drop = bad = 0
        for x in items:
            if too_close(x["q"]):
                drop += 1
                continue
            r = build(kind, x)
            if r is None:
                bad += 1
                continue
            rows.append(r)
            kept += 1
        stat[kind] = {"生成": len(items), "用上": kept, "和考题太像删掉": drop, "格式不对删掉": bad}
    rng.shuffle(rows)
    with open(DATA / "fix_sft.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (DATA / "stat.json").write_text(json.dumps(stat, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stat, ensure_ascii=False, indent=1), len(rows))


if __name__ == "__main__":
    main()
