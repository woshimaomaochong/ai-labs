"""把 LoRA 小补丁并进原权重（W ← W + B·A·scaling），存成 mm_infer 能直接读的文件。"""
import sys
from pathlib import Path
import torch
HERE = Path(__file__).resolve().parent
base = torch.load(HERE.parent / "2026-11-27-minimind" / "desk" / "full_sft_768.pth", map_location="cpu", weights_only=True)
lora = torch.load(HERE / "weights" / "lora_desk_768.pth", map_location="cpu", weights_only=True)
out = {k: v.float() for k, v in base.items()}
n = 0
for k in lora:
    if k.endswith(".lora.A.weight"):
        mod = k[: -len(".lora.A.weight")]
        A, B = lora[k].float(), lora[mod + ".lora.B.weight"].float()
        s = float(lora.get(mod + ".lora.scaling", torch.tensor(1.0)))
        out[mod + ".weight"] += (B @ A) * s
        n += 1
torch.save(out, HERE / "weights" / "lora_merged.pth")
print("并入", n, "个模块")
