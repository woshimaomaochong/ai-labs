# 「命中缓存」实测：KV 缓存和前缀（硬盘）缓存到底省了什么

- 模型：上一期从零训的 minimind-3 64M（`../2026-11-27-minimind/`，权重放法见那一期 README）
- 环境：本机 CPU 4 线程，float32；推理代码全是我们自己写的 `mm_infer.py`，不运行任何项目仓库代码
- 依赖：torch、tokenizers

## 文件
- `cache_bench_lib.py`：把 `mm_infer._layer` 换成「缓存后面接多个 token 时也用正确因果遮罩」的版本（前缀缓存要用），导入即加载模型
- `cache_exp.py`：全部实验，输出 `results.json`（片子里的数字都从这里来），运行日志 `run.log`
  1. KV 缓存开/关：同一个问题贪心生成 200 个 token，逐 token 记时间，两边输出必须一字不差
  2. 照 DeepSeek 文档「上下文硬盘缓存」规则写的小服务器：缓存真的写进硬盘；请求开头完整匹配某个已存单元才算命中；三组场景（同一套工具说明换问题 / 多轮聊天 / 把时间写在最前面）
  3. 开头已缓存 N 个 token、再接 20 个 token：命中 vs 整段重算
  4. 按 DeepSeek 价目表算多轮聊天的输入费用
- `long_text.md`：长文章场景用的文本（重复 6 遍）
- `app/`：录屏用的演示页面。`server_cache.py <kv|prefix> <demo.json>` 起一个只监听 127.0.0.1 的小服务，`index.html` 并排显示；`log_*.json` 是录屏那次的计时

## 结果
- 讲个故事：开 KV 缓存 2.6 秒，关掉 75 秒，内容一字不差
- 长文章（约 3800 token）连问三个问题：第 2、3 问命中缓存 0.1 秒出字，不缓存每次约 4 秒
- 开头 3500 token 时，命中比整段重算快 54 倍
- 把时间写在提示词最前面：4 次请求 0 次命中——固定的放前面，会变的放后面

DeepSeek 缓存说明：https://api-docs.deepseek.com/zh-cn/guides/kv_cache
