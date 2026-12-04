# 补课：我们的 7 工具数据 + 原对话数据里随机 3000 条（防止忘掉原来会的），用项目自带脚本训两种：
#   A. LoRA（项目自带 train_lora.py，只在注意力的方阵上加小补丁，原权重不动）
#   B. 整体再训（train_full_sft.py，从上期训好的 full_sft 接着训，学习率小）
# 系统提示约 860 token，最大长度设 1100（脚本默认 340/768 会把工具说明截掉）。记录起止时间与显卡功耗。
set -e
cd /work/fix
python - <<'PY'
import json, random
random.seed(0)
ours = [l for l in open("fix_sft.jsonl", encoding="utf-8")]
gen = open("/work/minimind-master/dataset/sft_t2t_mini.jsonl", encoding="utf-8").readlines()
mix = ours + random.sample(gen, 3000)
random.shuffle(mix)
open("mix.jsonl", "w", encoding="utf-8").writelines(mix)
print("ours", len(ours), "mix", len(mix))
PY
( while true; do nvidia-smi --query-gpu=timestamp,power.draw,utilization.gpu,memory.used --format=csv,noheader >> gpu.csv; sleep 10; done ) &
GPUPID=$!
cd /work/minimind-master/trainer
echo "LORA_START $(date +%s)" >> /work/fix/times.txt
python train_lora.py --data_path /work/fix/mix.jsonl --lora_name lora_desk --epochs 3 --batch_size 16 --learning_rate 2e-4 \
  --max_seq_len 1100 --save_interval 100000 --log_interval 20 > /work/fix/lora.log 2>&1
echo "LORA_END $(date +%s) rc=$?" >> /work/fix/times.txt
echo "FULL_START $(date +%s)" >> /work/fix/times.txt
python train_full_sft.py --data_path /work/fix/mix.jsonl --from_weight full_sft --save_weight desk_sft --epochs 3 --batch_size 16 \
  --learning_rate 2e-5 --max_seq_len 1100 --save_interval 100000 --log_interval 20 > /work/fix/full.log 2>&1
echo "FULL_END $(date +%s) rc=$?" >> /work/fix/times.txt
kill $GPUPID
cp ../out/lora_desk_768.pth ../out/desk_sft_768.pth /work/fix/
echo ALL_DONE >> /work/fix/times.txt
