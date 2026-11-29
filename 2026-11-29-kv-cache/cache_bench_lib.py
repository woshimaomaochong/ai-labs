"""缓存小测试（只用我们自己的 mm_infer.py，本机 CPU）：
1. KV 缓存 开/关：同一段回答，记录每出一个 token 花多少毫秒；
2. 提示词前缀缓存：7 个工具的系统提示先算一次存起来，比较「问完到第一个字」的等待；
3. 结果对拍：开不开缓存，贪心生成的字必须一模一样。"""
import json
import sys
import time

import torch
import torch.nn.functional as F

import mm_infer as M
from assistant import TOOLS

torch.set_num_threads(4)
m = M.MiniMind()


def layer_masked(self, i, x, pos, cache):
    """和 mm_infer._layer 相同，但缓存后面接多个 token 时用正确的因果遮罩（前缀缓存要用）。"""
    p = f"model.layers.{i}."
    w = self.w
    h = M.rms(x, w[p + "input_layernorm.weight"])
    T = x.shape[1]
    q = (h @ w[p + "self_attn.q_proj.weight"].T).view(1, T, M.NQ, M.HD)
    k = (h @ w[p + "self_attn.k_proj.weight"].T).view(1, T, M.NKV, M.HD)
    v = (h @ w[p + "self_attn.v_proj.weight"].T).view(1, T, M.NKV, M.HD)
    q, k = M.rms(q, w[p + "self_attn.q_norm.weight"]), M.rms(k, w[p + "self_attn.k_norm.weight"])
    c, s = self.cos[pos:pos + T].unsqueeze(1), self.sin[pos:pos + T].unsqueeze(1)
    q, k = q * c + M.rot_half(q) * s, k * c + M.rot_half(k) * s
    if cache[i] is not None:
        k, v = torch.cat([cache[i][0], k], 1), torch.cat([cache[i][1], v], 1)
    cache[i] = (k, v)
    rep = M.NQ // M.NKV
    kk = k.repeat_interleave(rep, dim=2).transpose(1, 2)
    vv = v.repeat_interleave(rep, dim=2).transpose(1, 2)
    S = kk.shape[2]
    mask = torch.ones(T, S, dtype=torch.bool).tril(S - T)
    att = F.scaled_dot_product_attention(q.transpose(1, 2), kk, vv, attn_mask=mask)
    x = x + att.transpose(1, 2).reshape(1, T, M.H) @ w[p + "self_attn.o_proj.weight"].T
    h = M.rms(x, w[p + "post_attention_layernorm.weight"])
    g = F.silu(h @ w[p + "mlp.gate_proj.weight"].T) * (h @ w[p + "mlp.up_proj.weight"].T)
    return x + g @ w[p + "mlp.down_proj.weight"].T


M.MiniMind._layer = layer_masked


