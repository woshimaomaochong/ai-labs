"""「命中缓存」一期的全部实验（只用我们自己写的 mm_infer.py，本机 CPU 4 线程，不跑任何项目代码）。
输出 results.json，片子里的数字全部从这里来。用法：python cache_exp.py
1. kv：同一个问题贪心生成 200 个 token，有 / 无 KV 缓存，逐 token 记时间和文字（回放用），输出必须一模一样；
2. disk：照 DeepSeek 文档「上下文硬盘缓存」的规则写一个小服务器——缓存真的存进硬盘文件；
   请求开头完整匹配某个已存单元才算命中；请求结束（输入末尾、输出末尾）各存一个单元；
   发现几次请求有公共开头时，把公共部分另存一个单元。跑三组场景：同一套工具说明换问题、多轮聊天、把时间写在最前面；
3. sweep：开头已缓存 N 个 token、再接 20 个 token，命中 vs 整段重算的等待；
4. 价格：多轮聊天的命中/未命中 Token 数，按 DeepSeek 价目表（deepseek-flash 闲时，元/百万 Token）算输入费用。"""
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESK = HERE.parent / "2026-11-27-minimind" / "desk"  # 模型与推理代码在上一期文件夹
sys.path.insert(0, str(DESK))
import os  # noqa: E402
os.chdir(DESK)
import torch  # noqa: E402

import cache_bench_lib as B  # noqa: E402  已把 _layer 换成带正确因果遮罩的版本
from assistant import TOOLS  # noqa: E402

m, M = B.m, B.M
R = {"env": {"threads": torch.get_num_threads(), "model": "minimind-3 64M（我们训的 full_sft_768）", "dtype": "float32"}}
BOS, EOS = M.BOS, M.EOS
EOS_ID = m.eos_id
NL = m.encode("\n")


def enc(s):
    return m.encode(s)


# ---------------- 1. KV 缓存开 / 关 ----------------
@torch.inference_mode()
def gen(ids, n, use_cache):
    out, ts, texts = [], [], []
    t_start = time.perf_counter()
    cache = [None] * M.L
    lg = m.logits(ids, 0, cache) if use_cache else m.logits(ids, 0, [None] * M.L)
    pos = len(ids)
    for _ in range(n):
        nxt = int(lg.argmax())
        out.append(nxt)
        ts.append(time.perf_counter() - t_start)
        texts.append(m.decode(out))
        if use_cache:
            lg = m.logits([nxt], pos, cache)
            pos += 1
        else:
            lg = m.logits(list(ids) + out, 0, [None] * M.L)  # 每出一个字，整段从头重算
    return out, ts, texts


def exp_kv(n=200):
    q = "帮我写一段介绍北京的文字，越详细越好"
    ids = enc(M.MiniMind.prompt(q))
    gen(ids, 5, True)  # 预热
    a, ta, xa = gen(ids, n, True)
    b, tb, xb = gen(ids, n, False)
    step = lambda ts: [ts[0]] + [ts[i] - ts[i - 1] for i in range(1, len(ts))]
    R["kv"] = {"question": q, "prompt_tokens": len(ids), "n": n, "same_output": a == b,
               "cache_t": ta, "nocache_t": tb, "cache_step": step(ta), "nocache_step": step(tb),
               "text_cache": xa, "text_nocache": xb, "total_cache": ta[-1], "total_nocache": tb[-1]}
    print(f"[kv] 一致 {a == b}  有缓存 {ta[-1]:.2f}s  无缓存 {tb[-1]:.2f}s  倍数 {tb[-1] / ta[-1]:.1f}")
    print("    每 token：有缓存", [round(x * 1000) for x in step(ta)[1::40]], " 无缓存", [round(x * 1000) for x in step(tb)[1::40]])
    print("   ", xa[-1][:100].replace("\n", " "))


# ---------------- 2. 照文档规则的「硬盘缓存」小服务器 ----------------
class DiskCache:
    """单元 = 一段完整的开头 token + 它的 K/V（存成硬盘文件）。只有请求开头完整等于某个单元才算命中，取最长的那个。"""

    def __init__(self, root, min_common=64):
        self.root = Path(root)
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        self.units = []  # (ids tuple, path)
        self.min_common = min_common

    def _save(self, ids, cache):
        ids = tuple(ids)
        if any(u == ids for u, _ in self.units):
            return
        n = len(ids)
        kv = [(k[:, :n].half().clone(), v[:, :n].half().clone()) for k, v in cache]
        p = self.root / f"unit_{len(self.units):03d}_{n}tok.pt"
        torch.save(kv, p)
        self.units.append((ids, p))

    def lookup(self, ids):
        best = None
        for u, p in self.units:
            if len(u) < len(ids) and tuple(ids[:len(u)]) == u and (best is None or len(u) > len(best[0])):
                best = (u, p)
        return best

    @torch.inference_mode()
    def request(self, ids, max_new=60):
        """返回 hit/miss token 数、首字等待、生成文字；并按文档规则落盘新单元。"""
        t0 = time.perf_counter()
        hit = self.lookup(ids)
        if hit:
            u, p = hit
            cache = [(k.float(), v.float()) for k, v in torch.load(p)]
            n_hit = len(u)
            lg = m.logits(list(ids[n_hit:]), n_hit, cache) if n_hit < len(ids) else None
        else:
            cache, n_hit = [None] * M.L, 0
            lg = m.logits(list(ids), 0, cache)
        ttft = time.perf_counter() - t0
        out, pos = [], len(ids)
        for _ in range(max_new):
            nxt = int(lg.argmax())
            if nxt == EOS_ID:
                break
            out.append(nxt)
            lg = m.logits([nxt], pos, cache)
            pos += 1
        # 落盘：公共开头（和已有单元比，够长就另存）→ 输入末尾 → 输出末尾
        common = []
        for u, _ in list(self.units):
            k = 0
            while k < min(len(u), len(ids)) and u[k] == ids[k]:
                k += 1
            if k >= self.min_common and k != len(u) and k < len(ids):
                common.append(k)
        for k in sorted(set(common)):
            self._save(ids[:k], cache)
        self._save(ids, cache)
        self._save(list(ids) + out, cache)
        return {"tokens": len(ids), "hit": n_hit, "miss": len(ids) - n_hit, "ttft_ms": ttft * 1000,
                "answer": m.decode(out), "out_ids": out}


def sys_block(prefix_line=""):
    s = M.MiniMind.prompt("X", TOOLS)
    s = s[:s.index(BOS + "user")]
    if prefix_line:  # 把一行字插在系统提示最前面（system 标签之后）
        s = s.replace(BOS + "system\n", BOS + "system\n" + prefix_line + "\n", 1)
    return enc(s)


def user_turn(q):
    return enc(BOS + "user\n" + q + EOS + "\n" + BOS + "assistant\n<think>\n\n</think>\n\n")


@torch.inference_mode()
def nocache_ttft(ids, reps=3):
    best = 9e9
    for _ in range(reps):
        t = time.perf_counter()
        m.logits(list(ids), 0, [None] * M.L)
        best = min(best, time.perf_counter() - t)
    return best * 1000


def exp_disk():
    S = sys_block()
    R["disk"] = {"system_tokens": len(S), "kv_bytes_per_token": M.L * 2 * M.NKV * M.HD * 2}
    # 场景 A：同一套 7 个工具说明，连着问 4 个不同问题（文档例二：前两次不命中，第三次起命中）
    dc = DiskCache(HERE / "kvdisk_A")
    rows = []
    for q in ["北京今天天气怎么样？", "帮我打开计算器", "定一个 10 分钟的闹钟", "把音量调到 30"]:
        ids = S + user_turn(q)
        r = dc.request(ids)
        r["q"], r["nocache_ms"] = q, nocache_ttft(ids)
        rows.append(r)
        print(f"[A] {q:<12} 命中 {r['hit']:>4} / 未命中 {r['miss']:>4}  首字 {r['ttft_ms']:.0f} ms（不缓存 {r['nocache_ms']:.0f} ms）")
    R["disk"]["A"] = [{k: v for k, v in r.items() if k != "out_ids"} for r in rows]
    R["disk"]["A_files"] = [(p.name, p.stat().st_size) for _, p in dc.units]
    # 场景 B：多轮聊天（文档例一：第二轮能完整复用第一轮）
    dc = DiskCache(HERE / "kvdisk_B")
    hist, rows = list(S), []
    for q in ["北京今天天气怎么样？", "那上海呢？", "帮我定一个 10 分钟的闹钟", "再把音量调到 30", "现在几点了？", "谢谢你"]:
        ids = hist + user_turn(q)
        r = dc.request(ids)
        r["q"], r["nocache_ms"] = q, nocache_ttft(ids)
        rows.append(r)
        hist = ids + r["out_ids"] + [EOS_ID] + NL
        print(f"[B] {q:<12} 输入 {r['tokens']:>4}  命中 {r['hit']:>4} / 未命中 {r['miss']:>4}  首字 {r['ttft_ms']:.0f} ms（不缓存 {r['nocache_ms']:.0f}）")
    R["disk"]["B"] = [{k: v for k, v in r.items() if k != "out_ids"} for r in rows]
    # 场景 C：把「当前时间」写在系统提示最前面 vs 写在问题后面
    out = {}
    for where in ("front", "back"):
        dc = DiskCache(HERE / f"kvdisk_C_{where}")
        rows = []
        for i, (tm, q) in enumerate([("14:31:07", "北京今天天气怎么样？"), ("14:31:52", "帮我打开计算器"),
                                     ("14:32:30", "定一个 10 分钟的闹钟"), ("14:33:05", "把音量调到 30")]):
            line = f"当前时间：2026-11-27 {tm}"
            ids = sys_block(line) + user_turn(q) if where == "front" else S + user_turn(q + "（" + line + "）")
            r = dc.request(ids)
            r["q"], r["time"] = q, tm
            rows.append({k: v for k, v in r.items() if k != "out_ids"})
            print(f"[C-{where}] {tm} 命中 {r['hit']:>4} / 未命中 {r['miss']:>4}")
        out[where] = rows
    R["disk"]["C"] = out
    # 对拍：命中缓存后生成的回答和不用缓存时一样吗（硬盘里存的是半精度）
    ids = S + user_turn("把音量调到 30")
    with torch.inference_mode():
        base = []
        cache = [None] * M.L
        lg = m.logits(ids, 0, cache)
        pos = len(ids)
        for _ in range(60):
            nxt = int(lg.argmax())
            if nxt == EOS_ID:
                break
            base.append(nxt)
            lg = m.logits([nxt], pos, cache)
            pos += 1
    R["disk"]["same_answer_after_hit"] = m.decode(base) == R["disk"]["A"][3]["answer"]
    R["disk"]["answer_nocache"] = m.decode(base)
    print("[对拍] 命中后回答一致:", R["disk"]["same_answer_after_hit"], "|", m.decode(base)[:80].replace("\n", " "))


def exp_sweep():
    txt = (HERE / "long_text.md").read_text(encoding="utf-8") * 6
    base = enc(txt)
    tail = user_turn("北京今天天气怎么样？")[:20]
    rows = []
    with torch.inference_mode():
        for n in [100, 250, 500, 1000, 2000, 3500]:
            pre = base[:n]
            bf, bh = 9e9, 9e9
            for _ in range(3):
                t = time.perf_counter(); m.logits(pre + tail, 0, [None] * M.L); bf = min(bf, time.perf_counter() - t)
                pc = [None] * M.L; m.logits(pre, 0, pc)
                t = time.perf_counter(); m.logits(tail, n, pc); bh = min(bh, time.perf_counter() - t)
            rows.append({"prefix": n, "full_ms": bf * 1000, "hit_ms": bh * 1000, "ratio": bf / bh})
            print(f"[sweep] {n:>5}  重算 {bf * 1000:6.0f} ms  命中 {bh * 1000:5.0f} ms  {bf / bh:5.1f} 倍")
    R["sweep"] = rows


def exp_price():
    P_HIT, P_MISS = 0.02, 1.0  # 元 / 百万 Token，deepseek-flash 闲时，2026-11-27 官方价目表
    B_ = R["disk"]["B"]
    hit, miss = sum(r["hit"] for r in B_), sum(r["miss"] for r in B_)
    with_c = (hit * P_HIT + miss * P_MISS) / 1e6
    no_c = (hit + miss) * P_MISS / 1e6
    R["price"] = {"hit": hit, "miss": miss, "hit_ratio": hit / (hit + miss), "yuan_cache": with_c, "yuan_nocache": no_c,
                  "ratio": no_c / with_c, "p_hit": P_HIT, "p_miss": P_MISS}
    print(f"[价格] 6 轮聊天输入 {hit + miss} token，命中 {hit}（{hit / (hit + miss):.0%}）：有缓存 {with_c * 100:.3f} 分 / 全不命中 {no_c * 100:.3f} 分，差 {no_c / with_c:.1f} 倍")


if __name__ == "__main__":
    t = time.time()
    exp_kv()
    exp_disk()
    exp_sweep()
    exp_price()
    R["elapsed_s"] = time.time() - t
    (HERE / "results.json").write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
    print("完成，用时", round(R["elapsed_s"]), "秒")
