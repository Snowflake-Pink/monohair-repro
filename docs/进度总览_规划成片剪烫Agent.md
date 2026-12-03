# 进度总览：规划器、成片、头部组合、目标驱动剪烫、Agent、论文初稿

分支 `feat/planner-film-restyle-agent` 汇总了在组员的 `hair_ops`（剪烫染算子、DIY 工作台、照片头模适配）之上做的全部工作。它已经包含 `codex/diy-workbench`、`codex/hair-dye`、`codex/face-head-adapter`、`codex/agent-haircut-handover` 和 `main` 的全部提交。组员已有的文件只改了两处：`hair_ops/plan.schema.json` 给烫发操作加了可选字段 `base_placement`（卷杠摆放方式），`pyproject.toml` 加了 `film` 可选依赖和三个子包。

## 包含什么

| 模块 | 代码 | 文档 | 主要结果 |
| --- | --- | --- | --- |
| 剪发规划器 | `hair_ops/planner/` | [自动规划与 Agent 操作环境](planner/自动规划与Agent操作环境.md) | 给定逐根长度图，拟合成少数几步发型师手法；big_wavy1 全部发丝上 99.92% 的发丝误差在 2 mm 以内 |
| Agent 操作环境（长度图） | `hair_ops/agent/session.py`、`tools.py`、`policy.py` | 同上 | 7 个工具、预算、验收规则、trace；脚本策略、回放策略和模型适配接口 |
| 过程成片渲染器 | `hair_ops/film/` | [剪发过程成片](film/剪发过程成片.md) | 把方案渲染成发廊流程的视频：分片、梳、提拉、剪、卷杠、定型、干剪；不需要显卡 |
| 头发与头部组合 | `hair_ops/compose.py`、`assemble.py`、`pipelines/` | [头发与头部组合](compose/头发与头部组合.md) | 把重建的头发配准到扫描头部，得到带照片纹理头部的资产 |
| 目标驱动的剪烫规划 | `hair_ops/restyle.py`、`target_style.py`、`perm_shape.py`、`styling.py` | [以目标发型规划剪发和烫发](restyle/以目标发型规划剪发和烫发.md) | 长卷发到短卷发，三视图轮廓 IoU 0.45 → 0.85，上限 0.94 |
| 剪烫规划的 Agent 环境 | `hair_ops/agent/restyle_env.py`、`mcp_server.py`、`claude_code.py`，`examples/agent/` | [自动规划与 Agent 操作环境](planner/自动规划与Agent操作环境.md) 后半部分 | 12 个工具，经 MCP 接入 Claude Code；Haiku、Sonnet、Opus 共 19 次全流程规划的结果和分析 |
| 论文初稿 | `docs/paper/` | [docs/paper/README.md](paper/README.md) | 用浏览器打开 `docs/paper/index.html` |

## 怎么运行

```bash
pip install -e '.[film]'                      # moderngl、pillow、imageio-ffmpeg
OPENBLAS_NUM_THREADS=1 python -m pytest -q    # 登录节点上核数多，不限制 BLAS 线程会非常慢

# 目标驱动的剪烫规划（自动流水线），约 5.5 分钟
python -m hair_ops.restyle --asset-config assets/me_big_wavy1/asset.json \
    --target assets/short_curly1/asset.json --out runs/restyle/me_to_short_curly1
# 把方案拍成过程成片（44 核软件渲染约 47 分钟）
python -m hair_ops.film.restyle_film --restyle runs/restyle/me_to_short_curly1 \
    --out runs/film/me_to_short_curly1.mp4 --strands 80000 --workers 44

# Agent 规划全流程：先做一次性准备，再让模型逐步提交
python -m hair_ops.agent.restyle_env prepare --asset-config assets/me_big_wavy1/asset.json \
    --target assets/short_curly1/asset.json --out runs/agent/restyle_prep
bash examples/agent/agent_restyle.sh "<slurm 作业号，或空>" opus restyle_judge 1 20
```

Agent 示例脚本的本机设置（Claude Code 可执行文件、代理、临时目录）写在 `examples/agent/local.env`，模板是 `local.env.example`。

## 不在仓库里的东西

- 发丝数据和头部扫描（`assets/` 下只入库 `asset.json`），按各自文档里的说明另行获取。
- `runs/` 下的全部输出：方案、报告、预测结果、Agent 的 trace 和对话记录、渲染出的帧和视频。论文和文档里引用的数字都来自这些输出；`docs/paper/runs.json` 留了 Agent 各次运行的汇总。

## 已知问题和下一步

1. 结果只在一对发型上验证过（big_wavy1 → short_curly1）。
2. 剪烫结果是几何预测，没有物理仿真，也没有真实剪烫实验。
3. 操作模型有两处过于理想：不烫只定型时，头发完全沿目标发流走，原发自己的波浪被丢掉；干剪不限长度、逐根精确。Opus 利用这两点得到了不剪不烫、IoU 0.92 的方案，这个结果不能当作可执行的方案。修正之前，Agent 实验的 IoU 只能说明环境的性质。
4. 轮廓 IoU 对卷的松紧和发量不敏感，要和卷度、渲染图一起看。
