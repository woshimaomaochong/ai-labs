"""我们自己写的 minimind-3（64M）推理代码：只读权重文件，不运行项目仓库的任何代码。
结构照 README / 模型文件读出来的参数重写：8 层解码器，hidden 768，8 个 q 头 / 4 个 kv 头（GQA），q/k 先 RMSNorm 再 RoPE（θ=1e6），
SwiGLU 前馈（中间层 = ceil(768·π/64)·64 = 2432），输入输出共用词表（6400）。
用法：from mm_infer import MiniMind; m = MiniMind(); m.chat(...)"""
import json
import math
from pathlib import Path

import torch
import torch.nn.functional as F
from tokenizers import Tokenizer

HERE = Path(__file__).resolve().parent
H, L, NQ, NKV, VOCAB, EPS, THETA = 768, 8, 8, 4, 6400, 1e-6, 1e6
HD = H // NQ
FFN = math.ceil(H * math.pi / 64) * 64
BOS, EOS = "<|im_start|>", "<|im_end|>"


def rms(x, w):
    xf = x.float()
    return (w * (xf * torch.rsqrt(xf.pow(2).mean(-1, keepdim=True) + EPS))).type_as(x)


def rope_tables(n):
    inv = 1.0 / (THETA ** (torch.arange(0, HD, 2).float() / HD))
    f = torch.outer(torch.arange(n).float(), inv)
    return torch.cat([f.cos(), f.cos()], -1), torch.cat([f.sin(), f.sin()], -1)


def rot_half(x):
    return torch.cat((-x[..., HD // 2:], x[..., :HD // 2]), -1)


class MiniMind:
    def __init__(self, weights=HERE / "full_sft_768.pth", max_len=4096):
        sd = torch.load(weights, map_location="cpu", weights_only=True)
        self.w = {k: v.float() for k, v in sd.items()}
        self.emb = self.w["model.embed_tokens.weight"]
        self.head = self.w.get("lm_head.weight", self.emb)
        self.cos, self.sin = rope_tables(max_len)
        self.tok = Tokenizer.from_file(str(HERE / "tokenizer.json"))
        self.eos_id = self.tok.token_to_id(EOS)

    def _layer(self, i, x, pos, cache):
        p = f"model.layers.{i}."
        w = self.w
        h = rms(x, w[p + "input_layernorm.weight"])
        T = x.shape[1]
        q = (h @ w[p + "self_attn.q_proj.weight"].T).view(1, T, NQ, HD)
        k = (h @ w[p + "self_attn.k_proj.weight"].T).view(1, T, NKV, HD)
        v = (h @ w[p + "self_attn.v_proj.weight"].T).view(1, T, NKV, HD)
        q, k = rms(q, w[p + "self_attn.q_norm.weight"]), rms(k, w[p + "self_attn.k_norm.weight"])
        c, s = self.cos[pos:pos + T].unsqueeze(1), self.sin[pos:pos + T].unsqueeze(1)
        q, k = q * c + rot_half(q) * s, k * c + rot_half(k) * s
        if cache[i] is not None:
            k, v = torch.cat([cache[i][0], k], 1), torch.cat([cache[i][1], v], 1)
        cache[i] = (k, v)
        rep = NQ // NKV
        kk = k.repeat_interleave(rep, dim=2).transpose(1, 2)
        vv = v.repeat_interleave(rep, dim=2).transpose(1, 2)
        att = F.scaled_dot_product_attention(q.transpose(1, 2), kk, vv, is_causal=(T > 1 and pos == 0))
        x = x + att.transpose(1, 2).reshape(1, T, H) @ w[p + "self_attn.o_proj.weight"].T
        h = rms(x, w[p + "post_attention_layernorm.weight"])
        g = F.silu(h @ w[p + "mlp.gate_proj.weight"].T) * (h @ w[p + "mlp.up_proj.weight"].T)
        return x + g @ w[p + "mlp.down_proj.weight"].T

    @torch.inference_mode()
    def logits(self, ids, pos=0, cache=None):
        x = self.emb[torch.tensor([ids])]
        for i in range(L):
            x = self._layer(i, x, pos, cache)
        return rms(x, self.w["model.norm.weight"])[0, -1] @ self.head.T

    @torch.inference_mode()
    def generate(self, ids, max_new=200, temperature=0.7, top_p=0.9, top_k=50, greedy=False, seed=None, on_token=None):
        if seed is not None:
            torch.manual_seed(seed)
        cache = [None] * L
        lg = self.logits(ids, 0, cache)
        out, pos = [], len(ids)
        for _ in range(max_new):
            if greedy:
                nxt = int(lg.argmax())
            else:
                lg = lg / temperature
                lg[lg < torch.topk(lg, top_k).values[-1]] = -float("inf")
                sl, si = torch.sort(lg, descending=True)
                cut = torch.cumsum(torch.softmax(sl, -1), -1) > top_p
                cut[1:] = cut[:-1].clone(); cut[0] = False
                lg[si[cut]] = -float("inf")
                nxt = int(torch.multinomial(torch.softmax(lg, -1), 1))
            if nxt == self.eos_id:
                break
            out.append(nxt)
            if on_token:
                on_token(self.tok.decode(out, skip_special_tokens=False))
            lg = self.logits([nxt], pos, cache)
            pos += 1
        return out

    # ---- 对话模板（照 tokenizer_config 里的 chat_template 手写；open_thinking=0 时注入空 think）----
    @staticmethod
    def prompt(user, tools=None):
        s = ""
        if tools:
            s += BOS + "system\n# Tools\n\nYou may call one or more functions to assist with the user query.\n\n" \
                 "You are provided with function signatures within <tools></tools> XML tags:\n<tools>"
            for t in tools:
                s += "\n" + json.dumps(t, ensure_ascii=False)
            s += "\n</tools>\n\nFor each function call, return a json object with function name and arguments within " \
                 "<tool_call></tool_call> XML tags:\n<tool_call>\n{\"name\": <function-name>, \"arguments\": <args-json-object>}\n</tool_call>" + EOS + "\n"
        s += BOS + "user\n" + user + EOS + "\n" + BOS + "assistant\n<think>\n\n</think>\n\n"
        return s

    def encode(self, text):
        return self.tok.encode(text, add_special_tokens=False).ids

    def decode(self, ids):
        return self.tok.decode(ids, skip_special_tokens=False)


if __name__ == "__main__":  # 对拍：和服务器上项目原版代码的输出逐 token 比
    ref = json.loads((HERE / "ref_dump.json").read_text(encoding="utf-8"))
    m = MiniMind()
    for r in ref:
        ids = m.encode(r["prompt"])
        print("prompt ids 一致:", ids == r["ids"], len(ids), len(r["ids"]))
        lg = m.logits(ids, 0, [None] * L)
        print("末位前 5:", torch.topk(lg, 5).indices.tolist(), "参考:", r["logits_top"])
        gen = m.generate(ids, max_new=60, greedy=True)
        same = gen == r["gen"][:len(gen)] and len(gen) == len([t for t in r["gen"] if t != m.eos_id])
        print("贪心生成一致:", same, "|", m.decode(gen)[:80].replace("\n", " "))
