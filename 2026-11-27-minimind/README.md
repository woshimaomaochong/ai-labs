# minimind 实测：从零训一个 64M 小模型，再让它当桌面助手

- 被测项目：https://github.com/jingyaogong/minimind （Apache-2.0，minimind-3 64M Dense）
- 训练：服务器容器里按仓库默认参数各跑 1 轮：pretrain_t2t_mini 53 分钟 + sft_t2t_mini 103 分钟（显卡平均占用 96%，约 0.9 度电）。训练用的是项目自己的脚本，这里不重复放。
- 每 1000 步存一个快照（共 92 个），用 `train/probe.py` 拿同一批问题去问每个快照。

## 调工具判定（train/toolprobe.py，对话训练完成的模型，每题 5 个种子，温度 0.7）
严格判定 = 格式能解析 + 只调了该调的那一个工具 + 参数对；「不该调」的问题要求一个工具都不调。
- 训练见过的工具：18/25；没见过的桌面工具：5/25（全是调音量）；不该调工具的问题：3/15

## 桌面小助手（desk/）
- `mm_infer.py`：我们自己写的推理代码（只读权重和 tokenizer.json，不运行项目仓库代码），和项目原版逐 token 对拍一致
- `assistant.py`：7 个工具 + 白名单执行器（只能开计算器/记事本/画图、倒计时、调音量、报时、算数、查天气假数据）
- `server.py` + `web/index.html`：只监听 127.0.0.1 的小服务，用 Edge 应用模式开窗口；`--demo` 按 `demo_script.json` 自动提问（录屏用）
- `dryrun.py`：同一套 7 个工具每题 5 个种子空跑，只记录它想调什么、不执行
- 结果：`toolprobe.jsonl`、`dryrun.jsonl`（只留调用和判定，去掉了模型原文）

权重请从项目仓库或其模型页下载 `full_sft_768.pth` 和 `tokenizer.json`，放在 desk/ 下。依赖：torch、tokenizers。
