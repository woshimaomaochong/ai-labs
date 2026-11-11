# 英伟达 usd-brep（SMLib CAD 内核）实测：Claude Sonnet 自己算 vs 调用内核

- 被测项目：https://github.com/NVIDIA-Omniverse/usd-brep （1.0.1，pip 安装，需要支持 AVX2 的 CPU）
- 模型：Claude Sonnet（`claude -p` 干净会话，不给内置工具，只挂本目录的 MCP：run_python / read_file / list_dir）
- A 组：Python + numpy，自己拼三角网格出 model.stl；B 组：可调用 usd-brep，读项目自带 AGENTS.md，出 model.usda
- 5 道题（积木、骰子、马克杯、管道三通、齿轮）× 2 组 × 2 次 = 20 次，两组需求一字不差

## 判定（check.py，不看模型自述）
封闭实体且只有一块、亏格（孔数）、体积误差 ≤3%（有理论值的题）、外形尺寸误差 ≤0.2 mm、齿轮在半高截面用 1440 条射线数齿（应为 20）。

## 结果（summary.txt）
A 组 6/10，B 组 10/10；平均用时 61.7 s vs 34.6 s；总费用 0.986 vs 1.26 美元。
A 组两次马克杯都是杯身和把手两块各自封闭的壳插在一起。

## 文件
- harness/tasks.py：题目、期望值、两组系统提示
- harness/mcp_runner.py：给 Claude 的最小 MCP（在输出目录里运行 Python，限时 180 秒，最小环境变量）
- harness/run_claude.py：跑实验；harness/check.py：判定；harness/summarize.py：汇总
- harness/render.py、make_assets.py：出片用的渲染（pyvista）
- results.jsonl / summary.json：20 次原始结果

用法：建两个虚拟环境 plain（numpy）和 kernel（usd-brep trimesh pyvista manifold3d scipy networkx rtree shapely），
路径写在 run_claude.py / mcp_runner.py 的 ROOT 里，按需修改。
