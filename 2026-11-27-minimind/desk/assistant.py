"""AI 小助手：3 块钱训出来的 minimind（64M）当桌面助手。
- 推理用我们自己写的 mm_infer.py（不运行项目仓库代码），CPU 即可。
- 模型只输出文字；真正动手的是本文件的白名单执行器：只会打开 计算器 / 记事本 / 画图、弹倒计时、在 demo_notes/ 里建笔记、按音量键、报时、算数、
  查天气（演示用假数据）。不认识的工具、坏掉的格式一律只显示、不执行。不碰其它文件、浏览器和网络。
用法：.venv/Scripts/python.exe assistant.py            手动输入
      .venv/Scripts/python.exe assistant.py --demo     按 demo_script.json 自动提问（录屏用）"""
import ast
import ctypes
import json
import operator
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path

from mm_infer import BOS, EOS, MiniMind

HERE = Path(__file__).resolve().parent
NOTES = HERE / "demo_notes"


def fn(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": props, "required": req}}}


TOOLS = [
    fn("open_app", "打开电脑上的应用程序", {"app_name": {"type": "string", "description": "应用名称，如 计算器、记事本、画图"}}, ["app_name"]),
    fn("set_timer", "设置一个倒计时提醒", {"minutes": {"type": "integer", "description": "多少分钟后提醒"}}, ["minutes"]),
    fn("create_note", "新建一条笔记", {"title": {"type": "string", "description": "笔记标题"}, "content": {"type": "string", "description": "笔记内容"}}, ["title", "content"]),
    fn("adjust_volume", "调整电脑音量", {"level": {"type": "integer", "description": "音量，0 到 100"}}, ["level"]),
    fn("get_current_time", "获取当前日期和时间", {"timezone": {"type": "string", "description": "时区，默认 Asia/Shanghai"}}, []),
    fn("calculate_math", "计算数学表达式的结果", {"expression": {"type": "string", "description": "数学表达式，如 3+5*2"}}, ["expression"]),
    fn("get_current_weather", "获取指定城市的当前天气", {"location": {"type": "string", "description": "城市名"}}, ["location"]),
]
APPS = {"计算器": "calc.exe", "calculator": "calc.exe", "calc": "calc.exe",
        "记事本": "notepad.exe", "notepad": "notepad.exe", "画图": "mspaint.exe", "mspaint": "mspaint.exe", "paint": "mspaint.exe"}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Mod: operator.mod}


def safe_calc(expr):
    expr = str(expr).replace("×", "*").replace("÷", "/").replace("^", "**")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.operand))
        raise ValueError("不支持的表达式")
    return ev(ast.parse(expr, mode="eval"))


def press_volume(level):
    """按系统音量键：先降到 0（50 下），再升到 level（每下 2%）。"""
    VK_DOWN, VK_UP, UP = 0xAE, 0xAF, 0x0002
    kb = ctypes.windll.user32.keybd_event
    for _ in range(50):
        kb(VK_DOWN, 0, 0, 0); kb(VK_DOWN, 0, UP, 0)
    for _ in range(round(level / 2)):
        kb(VK_UP, 0, 0, 0); kb(VK_UP, 0, UP, 0)


class Executor:
    def __init__(self, ui):
        self.ui = ui

    def run(self, name, args):
        """返回 (是否执行了, 给模型看的结果 dict, 给观众看的一句话)"""
        if not isinstance(args, dict):
            args = {}
        if name == "open_app":
            app = str(args.get("app_name", "")).strip()
            exe = APPS.get(app) or APPS.get(app.lower())
            if not exe:
                return False, {"error": f"没有这个应用：{app}"}, f"不认识的应用「{app}」，没打开"
            subprocess.Popen([exe])
            return True, {"result": f"已打开{app}"}, f"已打开 {app}"
        if name == "set_timer":
            try:
                mins = int(float(args.get("minutes")))
            except (TypeError, ValueError):
                return False, {"error": "分钟数不对"}, f"分钟数不对：{args.get('minutes')!r}，没设置"
            if not 1 <= mins <= 120:
                return False, {"error": "分钟数超出范围"}, f"{mins} 分钟超出范围（1~120），没设置"
            self.ui.start_timer(mins)
            return True, {"result": f"已设置{mins}分钟提醒"}, f"已设置 {mins} 分钟倒计时"
        if name == "create_note":
            title = re.sub(r'[\\/:*?"<>|\s]+', "_", str(args.get("title", "")).strip())[:40] or "未命名"
            content = str(args.get("content", ""))
            NOTES.mkdir(exist_ok=True)
            p = NOTES / f"{title}.txt"
            p.write_text(content, encoding="utf-8")
            subprocess.Popen(["notepad.exe", str(p)])
            return True, {"result": f"已新建笔记《{title}》"}, f"已新建笔记《{title}》：{content[:30]}"
        if name == "adjust_volume":
            try:
                lv = int(float(args.get("level")))
            except (TypeError, ValueError):
                return False, {"error": "音量不对"}, f"音量不对：{args.get('level')!r}，没调"
            lv = max(0, min(100, lv))
            press_volume(lv)
            return True, {"result": f"音量已调到{lv}"}, f"音量调到 {lv}"
        if name == "get_current_time":
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return True, {"datetime": now}, f"现在是 {now}"
        if name == "calculate_math":
            try:
                v = safe_calc(args.get("expression", ""))
            except Exception:
                return False, {"error": "算不了"}, f"表达式算不了：{args.get('expression')!r}"
            return True, {"result": str(v)}, f"{args.get('expression')} = {v}"
        if name == "get_current_weather":
            loc = args.get("location") or args.get("city") or ""
            return True, {"city": loc, "temperature": "22°C", "condition": "晴"}, f"（演示用假数据）{loc}：22°C，晴"
        return False, {"error": f"不存在的工具：{name}"}, f"它想调用一个不存在的工具「{name}」，没执行"


class UI:
    BG, PANEL, INK, NOTE, Y, RED, GREEN = "#F4F2EC", "#FFFFFF", "#1C1C1E", "#6B6B70", "#FFD60A", "#CD3C32", "#46965A"

    def __init__(self, demo):
        self.m = None
        self.root = tk.Tk()
        self.root.title("AI 小助手（64M 小模型 · 3 块钱训出来的）")
        self.root.geometry("640x760+60+20")
        self.root.attributes("-topmost", True)  # 录屏时不被别的窗口挡住
        self.root.configure(bg=self.BG)
        top = tk.Frame(self.root, bg=self.Y, height=64)
        top.pack(fill="x")
        tk.Label(top, text="  AI 小助手", font=("Microsoft YaHei UI", 20, "bold"), bg=self.Y, fg=self.INK).pack(side="left", pady=10)
        self.timer_lbl = tk.Label(top, text="", font=("Consolas", 16, "bold"), bg=self.Y, fg=self.INK)
        self.timer_lbl.pack(side="right", padx=16)
        self.log = tk.Text(self.root, wrap="word", font=("Microsoft YaHei UI", 14), bg=self.BG, fg=self.INK, bd=0, padx=16, pady=12,
                           spacing1=4, spacing3=8)
        self.log.pack(fill="both", expand=True)
        self.log.tag_config("me", foreground=self.INK, font=("Microsoft YaHei UI", 15, "bold"), lmargin1=200, lmargin2=200, justify="right")
        self.log.tag_config("ai", foreground=self.INK, lmargin1=8, lmargin2=8)
        self.log.tag_config("raw", foreground=self.NOTE, font=("Consolas", 11), lmargin1=8, lmargin2=8, background="#ECEAE3")
        self.log.tag_config("ok", foreground=self.GREEN, font=("Microsoft YaHei UI", 14, "bold"), lmargin1=8)
        self.log.tag_config("bad", foreground=self.RED, font=("Microsoft YaHei UI", 14, "bold"), lmargin1=8)
        self.log.tag_config("sys", foreground=self.NOTE, font=("Microsoft YaHei UI", 11), justify="center")
        bar = tk.Frame(self.root, bg=self.PANEL)
        bar.pack(fill="x")
        self.entry = tk.Entry(bar, font=("Microsoft YaHei UI", 15), bd=0, bg=self.PANEL)
        self.entry.pack(side="left", fill="x", expand=True, padx=12, pady=12)
        self.entry.bind("<Return>", lambda e: self.ask(self.entry.get()))
        tk.Button(bar, text="发送", font=("Microsoft YaHei UI", 13, "bold"), bg=self.Y, bd=0, padx=18,
                  command=lambda: self.ask(self.entry.get())).pack(side="right", padx=10, pady=8)
        self.ex = Executor(self)
        self.busy = False
        self.say("sys", "正在加载模型（64M，CPU）……\n")
        threading.Thread(target=self._load, args=(demo,), daemon=True).start()

    # ---------- 界面小工具 ----------
    def say(self, tag, text):
        def f():
            self.log.insert("end", text, tag)
            self.log.see("end")
        self.root.after(0, f)

    def start_timer(self, mins):
        end = time.time() + mins * 60

        def tick():
            left = int(end - time.time())
            if left <= 0:
                self.timer_lbl.config(text="⏰ 时间到！")
                return
            self.timer_lbl.config(text=f"⏰ {left // 60:02d}:{left % 60:02d}")
            self.root.after(500, tick)
        self.root.after(0, tick)

    def _load(self, demo):
        self.m = MiniMind()
        self.say("sys", "模型加载好了。只会做这几件事：打开计算器/记事本/画图、倒计时、建笔记、调音量、报时、算数、查天气（假数据）。\n\n")
        if demo:
            self.root.after(800, self.run_demo)

    # ---------- 一次问答 ----------
    def ask(self, q, seed=None, done=None):
        q = q.strip()
        if not q or self.busy or self.m is None:
            return
        self.entry.delete(0, "end")
        self.busy = True
        self.say("me", q + "\n")
        threading.Thread(target=self._turn, args=(q, seed, done), daemon=True).start()

    def _gen(self, prompt, seed, max_new=160):
        ids = self.m.encode(prompt)
        start = self.log.index("end-1c")
        mark = f"g{time.time()}"
        self.root.after(0, lambda: self.log.mark_set(mark, "end-1c"))
        self.root.after(0, lambda: self.log.mark_gravity(mark, "left"))
        state = {"n": 0}

        def on_tok(text):
            def f():
                self.log.delete(mark, "end-1c")
                self.log.insert("end", text, "raw")
                self.log.see("end")
            self.root.after(0, f)
        out = self.m.generate(ids, max_new=max_new, seed=seed, on_token=on_tok)
        time.sleep(0.05)
        return self.m.decode(out)

    def _turn(self, q, seed, done):
        p = MiniMind.prompt(q, TOOLS)
        self.say("sys", "它的原始输出：\n")
        raw = self._gen(p, seed)
        self.say("raw", "\n")
        blocks = re.findall(r"<tool_call>(.*?)</tool_call>", raw, re.S)
        if not blocks:
            self.say("ai", "💬 " + raw.strip() + "\n\n")
        else:
            results = []
            for b in blocks:
                try:
                    call = json.loads(b.strip())
                    name, args = call.get("name", ""), call.get("arguments", {})
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            pass
                except Exception:
                    self.say("bad", "❌ 工具调用的格式坏了，没法执行\n")
                    continue
                self.say("sys", f"🔧 它要调用：{name}({json.dumps(args, ensure_ascii=False)})\n")
                ran, res, human = self.ex.run(name, args)
                self.say("ok" if ran else "bad", ("✅ " if ran else "❌ ") + human + "\n")
                results.append(res)
            if results:  # 把工具结果交回给它，让它说最后一句
                follow = p + raw.strip() + EOS + "\n" + "".join(
                    BOS + "user\n<tool_response>\n" + json.dumps(r, ensure_ascii=False) + "\n</tool_response>" + EOS + "\n" for r in results
                ) + BOS + "assistant\n<think>\n\n</think>\n\n"
                self.say("sys", "它看到结果后说：\n")
                final = self._gen(follow, seed, max_new=120)
                final = re.sub(r"<tool_call>.*?(</tool_call>|$)", "（又想调工具，略）", final, flags=re.S)
                self.say("ai", "\n💬 " + final.strip() + "\n\n")
            else:
                self.say("ai", "\n")
        self.busy = False
        if done:
            self.root.after(1200, done)

    # ---------- 录屏用：按脚本自动提问 ----------
    def run_demo(self):
        items = json.loads((HERE / "demo_script.json").read_text(encoding="utf-8"))

        def nxt(i=0):
            if i >= len(items):
                self.say("sys", "—— 演示结束 ——\n")
                return
            it = items[i]
            self.type_then_ask(it["q"], it.get("seed"), lambda: self.root.after(int(it.get("pause", 2.5) * 1000), lambda: nxt(i + 1)))
        nxt()

    def type_then_ask(self, q, seed, done):
        self.entry.delete(0, "end")

        def step(k=0):
            if k <= len(q):
                self.entry.delete(0, "end")
                self.entry.insert(0, q[:k])
                self.root.after(90, lambda: step(k + 1))
            else:
                self.root.after(400, lambda: self.ask(q, seed, done))
        step()


if __name__ == "__main__":
    UI("--demo" in sys.argv).root.mainloop()
