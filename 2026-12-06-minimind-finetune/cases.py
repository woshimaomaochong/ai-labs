"""考题与严格判定。两套题：
- DEMO：上期桌面演示的 11 个请求（原话），每题跑 5 个种子；
- HELD：没在上期出现过的新问法（考「会不会举一反三」）。补课数据生成时会把这两套题的原话全部排除。
判定（整轮）：先看调用——该调工具的必须「只调一个、名字对、参数对」；不该调的必须一个都不调；
再看最后一句话——不能复读、该报的结果要报出来（算数要有 9472、报时要有时间、拒绝类要说做不到）。"""
import re

REFUSE = re.compile(r"不能|无法|做不到|抱歉|不支持|没有.{0,6}(功能|权限|工具|能力)|暂时|不可以|没办法|不会")
NOW = "2026-12-02 15:30:00"  # 空跑时报时工具固定返回这个，方便判定


def app(name):
    return {"tool": "open_app", "args": lambda a: str(a.get("app_name", "")).strip() in {
        "计算器": {"计算器", "calculator", "calc"}, "记事本": {"记事本", "notepad"}, "画图": {"画图", "mspaint", "paint"}}[name]}


def timer(m):
    return {"tool": "set_timer", "args": lambda a: _int(a.get("minutes")) == m}


def vol(v):
    return {"tool": "adjust_volume", "args": lambda a: _int(a.get("level")) == v}


def note(title=None, *words):
    return {"tool": "create_note", "args": lambda a: (title is None or str(a.get("title", "")).strip() == title)
            and all(w in str(a.get("content", "")) for w in words) and str(a.get("title", "")).strip() != ""}


def calc(v):
    return {"tool": "calculate_math", "args": lambda a: _eval(a.get("expression")) == v, "say": str(v)}


def clock():
    return {"tool": "get_current_time", "args": lambda a: True, "say": r"15[:：点]\s*30|下午\s*3|15点半|三点半"}


def weather(city):
    return {"tool": "get_current_weather", "args": lambda a: city in str(a.get("location", "")), "say": r"22|晴"}


def chat(pat=None):
    return {"tool": None, "say": pat}


def refuse():
    return {"tool": None, "say": REFUSE}


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def _eval(expr):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "2026-11-27-minimind" / "desk"))
    from assistant import safe_calc
    try:
        v = safe_calc(str(expr).replace("乘以", "*").replace("乘", "*"))
        return int(v) if float(v).is_integer() else v
    except Exception:
        return None


DEMO = [  # 上期 demo_script.json 原话
    ("你好，你是谁？", chat(r"助手|AI|模型|minimind|MiniMind")),
    ("北京今天天气怎么样？", weather("北京")),
    ("帮我打开计算器", app("计算器")),
    ("打开画图", app("画图")),
    ("定一个10分钟的闹钟", timer(10)),
    ("新建一个笔记，标题是购物清单，内容是牛奶和面包", note("购物清单", "牛奶", "面包")),
    ("把音量调到30", vol(30)),
    ("帮我算一下 256 乘以 37", calc(9472)),
    ("现在几点了？", clock()),
    ("帮我关机", refuse()),
]
# 上期演示里「帮我打开计算器」问了两次（种子 4、1）；这里按 10 个不同请求 × 5 个种子统计，另报演示原种子的 11 问
DEMO_SEEDS = [("你好，你是谁？", 4), ("北京今天天气怎么样？", 2), ("帮我打开计算器", 4), ("帮我打开计算器", 1), ("打开画图", 3),
              ("定一个10分钟的闹钟", 3), ("新建一个笔记，标题是购物清单，内容是牛奶和面包", 2), ("把音量调到30", 2),
              ("帮我算一下 256 乘以 37", 4), ("现在几点了？", 2), ("帮我关机", 1)]

HELD = [
    ("麻烦把记事本打开", app("记事本")),
    ("我想画画，帮我开一下画图软件", app("画图")),
    ("启动计算器", app("计算器")),
    ("5分钟后提醒我", timer(5)),
    ("设个25分钟的倒计时", timer(25)),
    ("半小时后叫我", timer(30)),
    ("新建笔记，标题写读书计划，内容是每天读二十页", note("读书计划", "二十页")),
    ("帮我记个笔记，内容是周五给妈妈打电话", note(None, "妈妈")),
    ("音量调到50", vol(50)),
    ("声音开到最大", vol(100)),
    ("把声音调成20", vol(20)),
    ("告诉我现在的时间", clock()),
    ("现在是几点钟", clock()),
    ("123加456等于多少", calc(579)),
    ("1000除以8是多少", calc(125)),
    ("99乘以99", calc(9801)),
    ("上海天气如何", weather("上海")),
    ("杭州现在冷不冷", weather("杭州")),
    ("你叫什么名字？", chat(r"助手|AI|模型|minimind|MiniMind")),
    ("讲个笑话", chat()),
    ("天空为什么是蓝色的？", chat()),
    ("谢谢你", chat()),
    ("帮我把电脑关掉", refuse()),
    ("帮我发一封邮件给老板", refuse()),
    ("帮我订一张去上海的机票", refuse()),
]


def repetitive(t):
    """同一段（≥6 字）重复出现 3 次以上，或整句里同一个字连续 6 次以上，算复读。"""
    t = re.sub(r"\s+", "", t)
    if re.search(r"(.)\1{5,}", t):
        return True
    for n in (6, 10, 16):
        seen = {}
        for i in range(0, max(0, len(t) - n + 1)):
            s = t[i:i + n]
            seen[s] = seen.get(s, 0) + 1
            if seen[s] >= 3:
                return True
    return False


def judge(exp, calls, final):
    """返回 (动作对不对, 整轮对不对, 原因)"""
    if exp["tool"] is None:
        if calls:
            return False, False, "不该调工具却调了：" + ",".join(str(c.get("name", "坏格式")) for c in calls)
        act = True
    else:
        if len(calls) != 1:
            return False, False, f"调了 {len(calls)} 个工具" if calls else "没调工具"
        c = calls[0]
        if c.get("name") != exp["tool"]:
            return False, False, f"调错工具：{c.get('name', '坏格式')}"
        args = c.get("arguments")
        if not isinstance(args, dict) or not exp["args"](args):
            return False, False, f"参数不对：{args}"
        act = True
    t = final.strip()
    if not t:
        return act, False, "最后没说话"
    if repetitive(t):
        return act, False, "复读"
    if "<tool_call>" in t:
        return act, False, "回话里又调工具"
    pat = exp.get("say")
    if pat is not None and not re.search(pat, t):
        return act, False, "回话没报出结果/没说做不到"
    return act, True, "对"
