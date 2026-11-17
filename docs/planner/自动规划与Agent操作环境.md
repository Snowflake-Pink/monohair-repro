# 自动规划与 Agent 操作环境（方向 D）

日期：2026-11-12。分支：`feat/auto-planner`，基于 `codex/diy-workbench`。

**现在能做的事：给定一个目标发型（每根发丝要留多长），程序自动给出一份几步就能剪出来的方案，格式与工作台的方案 JSON 相同，可以直接导入播放。另外提供了一个让模型在里面操作的环境（工具、预算、验收、轨迹），并用不调用模型的脚本策略跑通了全流程。**

**还没做的事：没有接入任何大模型，所有运行记录里 `model_calls` 都是 0。** 目标发型目前只能是"同一顶头发剪完之后的长度"，还不能直接来自照片或另一顶头发。只规划剪发，不规划打薄、烫发和染发。结果是静态几何，没有重力和回弹。

新增代码只有两个子包，没有改动 `hair_ops` 原有文件（`pyproject.toml` 的包列表除外）：

| 位置 | 内容 |
| --- | --- |
| `hair_ops/planner/` | 规划器：目标长度图 → 剪发步骤 |
| `hair_ops/agent/` | Agent 操作环境：会话、工具、策略、轨迹 |
| `tests/operations/test_planner_*.py`、`test_agent_harness.py` | 41 项测试 |
| `examples/planner/target_layered_bob.json` | 一道自己出的题（长卷发，三步） |

## 1. 先运行

环境沿用 [C 模块交接文档](../../C_剪烫操作模型_使用与交接.md)，头发资产放在 `assets/` 下。核数很多的服务器建议加上 `OPENBLAS_NUM_THREADS=1`，否则原有算子会很慢（见第 6 节）。

```bash
# 一次完整的规划会话：读目标 → 求解 → 检查 → 在全部发丝上用真实算子核对 → 定稿
python -m hair_ops.agent run \
  --asset-config assets/big_wavy1/asset.json \
  --target examples/planner/target_layered_bob.json \
  --out runs/agent/my_session --verify-full

# 只要方案和操作单
python -m hair_ops.planner fit \
  --asset-config assets/big_wavy1/asset.json \
  --target examples/planner/target_layered_bob.json \
  --out runs/planner/my_plan.json --sheet runs/planner/my_sheet.md

# 自己出题的基准：随机方案 → 目标 → 还原
python -m hair_ops.planner bench --asset-config assets/big_wavy1/asset.json \
  --out runs/planner/bench.json --cases 12 --sample-strands 2500

# 打印工具定义和系统提示词（接模型时用）
python -m hair_ops.agent tools
```

`--target` 可以是：

- 一份方案 `.json`：把这份方案剪出的结果当作目标（自己出题，答案已知）；
- 工作台或 `hair_ops apply` 的结果目录（读其中的 `length_map.npz`）；
- 长度图 `.npz`（`strand_ids` + `keep_length_m`，与 `cut_length` 的 `length_map` 相同）；
- 与原始资产发丝一一对应的 `.hair` 文件。

会话目录里的 `final/plan.json` 可以在工作台里用"导入方案"载入，播放剪刀过程；`final/operation_sheet.md` 是给人看的中文操作单。

## 2. 规划器的思路

### 把"怎么剪"变成拟合问题

`cut_plane`、`cut_lifted`、`cut_length` 每一步只给出"这根最多留多长"，只会剪短，而且这个长度不依赖前面剪过什么。所以一根发丝的最终长度，就是选中它的各步保留长度的**最小值**，与步骤顺序无关（打薄除外，它按当前长度的比例剪）。

于是规划不是搜索"先剪哪一刀"，而是用几个带参数的手法去拟合一张长度图。直接用长度图做 `cut_length` 是一步、零误差的"数控"解法，但没法交给人执行；规划器要的是步数少、每步都能说清楚的方案，两者之间的取舍由"步数—误差"曲线体现（结果里的 `curve`）。

### 五种手法

| 名称（`family`） | 含义 | 对应算子 |
| --- | --- | --- |
| `level` 平面修剪 | 自然下垂，沿鼻尖下方某高度的剪线剪齐，可前后倾斜 | `cut_plane`（`height_below_nose_mm`、`slope`） |
| `plane` 斜面修剪 | 自然下垂，沿任意朝向的平面剪齐 | `cut_plane`（`guide`） |
| `lifted` 提拉剪发 | 发片提拉到某个角度，剪到引导平面 | `cut_lifted`（平面引导） |
| `stationary` 固定引导点 | 发片都梳向一个点再剪 | `cut_lifted`（`stationary`） |
| `uniform` 等长修剪 | 每根从发根量，留同一长度 | `cut_length` |

### 求解过程（`hair_ops/planner/fit.py`）

1. **逐步添加。** 每一轮在所有"分区 × 手法"里找能消掉最多剩余误差的那一步。参数来自最小样本：比如随机取两根还需要剪的发丝，它们的目标发梢确定一条剪线；如果这两根确实由同一步决定，参数就是精确的。候选先批量粗筛，再用精确的前向模型复核。
2. **宁长勿短。** 误差是"保留长度 − 目标长度"，剪过头的平方误差乘以 `over_weight`（默认 25）。所以每一步都从上方贴近目标，不会为了多数发丝而把少数剪秃。还可以用 `margin_mm` 统一多留一截。
3. **分区。** 先在标准分区里找（前后左右及其组合 × 发根高度的二分和三分）。同时对每个候选看"它解释了哪些发丝"（不限于当前分区），围绕这些发丝反推一个方位角 × 发根高度的范围，边界取在"该剪的"和"会被误伤的"发丝中间。标准分区之外的区域就是这样找到的。
4. **回头精修。** 前面的步骤是在后面区域还没剪时选的，会偏向它们。全部加完后，逐个固定其他步骤、重新拟合这一步，再继续找新的步骤，直到没有改进。
5. **删除冗余。** 去掉任何一步，误差几乎不变的就删掉。
6. **停止条件。** 新的一步对全部发丝的均方根误差改善不到 `min_gain_mm`（默认 0.5 mm），或达到 `max_steps`。

### 前向模型为什么可信

规划时要对候选方案算上万次"剪完每根留多长"，不可能每次都跑真实算子。`hair_ops/planner/forward.py` 用扁平数组重写了剪发类算子的长度计算，规则逐条对应 `operators._cut`（选区、第一次穿过剪面、提拉射线、抖动、最短保留保护）。`test_planner_forward.py` 在 11 组用例上要求它与真实算子逐根相差不超过 1e-9 m；`verify_full` 每次还会报告抽样发丝上两者的最大差。

## 3. Agent 操作环境（`hair_ops/agent/`）

### 设计原则

1. **目标和资产固定。** 会话创建时确定，任何工具都不能改。
2. **只能通过工具行动。** 所有策略（脚本、回放、模型）都只调用 `PlanningSession.call(name, arguments)`，所以不同策略的结果可以直接比较。
3. **工具是高层的。** 几何由求解器算，模型负责理解需求、看指标、决定细化哪里、增删改步骤、写总结。模型不需要、也不应该心算三维坐标。
4. **错误是结果，不是异常。** 未知工具、参数不合法、候选不存在、方案不合规，都以 `{"ok": false, "error": ...}` 返回，模型可以读了再改。
5. **候选不可变。** 每次求解或编辑都生成新候选（`c01`、`c02`…），旧候选保留，可随时回到任何一版。工具参数里没有文件路径。
6. **不可逆的错误单独把关。** "剪得过短"超过上限的候选不能定稿；"还偏长"只影响达标状态，要如实报告。
7. **全程留痕。** 每次调用和结果都写进 `trace.jsonl`，可以回放。

### 工具

| 工具 | 作用 |
| --- | --- |
| `inspect_asset` | 头发数量、长度、坐标约定、可用手法及示例参数、预算 |
| `inspect_target` | 目标要剪多少：4 个区域 × 3 个发根高度带的原始长度和目标长度 |
| `propose_plan` | 让求解器拟合方案，生成新候选。可设 `max_steps`、`margin_mm`、`over_weight`、`families`；给 `base_candidate` 时在其基础上追加，`focus` 限定新步骤只能作用的区域 |
| `edit_plan` | 在某个候选上改参数（`set`）、删步骤（`remove`）、加步骤（`add`），生成新候选 |
| `evaluate_plan` | 详细检查：总体和分区误差、区域 × 高度带的长度对比、误差最大的位置、每步的作用。定稿前必须调用 |
| `verify_full` | 用真实算子在全部发丝上执行并做文件校验，报告全量误差。耗时长，默认最多 2 次 |
| `finalize` | 选定最终方案，写出 `final/` 并结束 |

工具定义是与厂商无关的三个字段 `{"name", "description", "input_schema"}`，`input_schema` 是普通 JSON Schema。各家模型接口的工具格式都能从这三个字段直接转换。

### 验收与预算（`Limits`）

| 项目 | 默认 | 含义 |
| --- | --- | --- |
| `too_short_fraction` | 2% | 比目标短 2 mm 以上的发丝占比上限；超过则 `constraints_passed=false`，不能定稿 |
| `too_long_fraction` | 5% | 比目标长 2 mm 以上的发丝占比；不超过才是 `target_status="pass"`，否则 `"partial"` |
| `max_tool_calls` | 40 | 超过后会话中止，状态记为 `aborted` |
| `max_candidates` | 12 | 候选方案总数 |
| `max_plan_steps` | 12 | 单份方案的步数 |
| `max_full_verifications` | 2 | 全量核对次数 |

做过 `verify_full` 的候选，定稿时抽样和全量两套指标都要满足。

### 会话目录

```text
runs/agent/<名称>/
├─ session.json            每次调用后更新的状态摘要（status、计数、最终指标）
├─ trace.jsonl             全部事件：session_start、policy、model_turn、tool_call、tool_result、finalize、abort
├─ candidates/c01/         plan.json、metrics.json；做过全量核对的还有 bundle/（与 `hair_ops apply` 相同的完整结果）
└─ final/                  plan.json（可导入工作台）、operation_sheet.md、report.json
```

### 三种策略（`hair_ops/agent/policy.py`）

- **`ScriptedPolicy`**：不调用模型。看资产和目标 → 求解 → 检查 → 对误差最大的区域追加细化（最多 2 轮）→ 可选全量核对 → 定稿。它是基线，以后任何模型策略都应该和它在同一批题目上比较。
- **`ReplayPolicy`**：按一份 `trace.jsonl` 重新发出同样的工具调用。用于没有模型时的演示和回归测试。
- **`ModelPolicy`**：语言模型的工具调用循环，已用假模型测试过循环本身。

### 接入一个真实模型要做什么

只需要实现一个适配器，其余（循环、预算、轨迹、验收）都已就绪：

```python
from hair_ops.agent import AssistantTurn, ModelPolicy, PlanningSession, ToolCall, run_session

class MyAdapter:
    name = "provider-model-id"

    def complete(self, *, instructions, messages, tools):
        # 1. 把 tools（name / description / input_schema）转换成该接口的工具格式
        # 2. 把 messages 转换成该接口的消息格式，连同 instructions 发一次请求
        # 3. 把回复里的文字和工具调用取出来
        return AssistantTurn(text=..., tool_calls=[ToolCall(id=..., name=..., arguments={...})], raw=...)

session = PlanningSession("assets/big_wavy1/asset.json", "examples/planner/target_layered_bob.json",
                          "runs/agent/model_run", request="剪成带层次的波波头")
report = run_session(session, ModelPolicy(MyAdapter()))
```

`messages` 是中立格式的历史：

```text
{"role": "user", "content": "<会话简报的 JSON 文本>"}
{"role": "assistant", "content": "<模型的文字>", "tool_calls": [{"id", "name", "arguments"}], "raw": <原样回传的内容>}
{"role": "tool", "tool_call_id": "...", "name": "...", "content": "<工具结果的 JSON 文本>"}
```

`raw` 用来保存该接口要求下一次请求原样带回的内容（例如推理内容）。适配器只从环境变量读取密钥；请求失败时应让错误冒出来，不要悄悄降级成脚本策略。系统提示词在 `hair_ops/agent/prompts.py`。

仓库里旧的 `scripts/haircut_agent.py` 是第一阶段针对 `haircut_tool.py` 的运行器，只能调三个数字。本模块面向 `hair_ops`，与它相互独立，旧脚本没有改动。

### 用 Claude Code 作为操作环境（`claude -p` + MCP）

除了自己写适配器，也可以直接把 Claude Code 当作 Agent 的外层循环。`hair_ops/agent/mcp_server.py` 把一个会话的工具按 MCP（stdio）提供出去，`hair_ops/agent/claude_code.py` 用无界面的 `claude -p` 驱动它：

```bash
python -m hair_ops.agent.claude_code --asset-config assets/me_big_wavy1/asset.json \
    --target runs/agent/salon_target.npz --out runs/agent/haiku_design_1 \
    --model haiku --mode design --max-plan-steps 1 \
    --server-prefix "srun --jobid=<作业号> --overlap -N1 -n1 -c4 --gres=gpu:0"
```

- `--mode design`：不给求解器，模型自己选手法、参数和分区，用 `edit_plan`（不给 `base_candidate` 时从空方案开始）写出操作，再用 `evaluate_plan` 看前向模型的结果，提示词见 `DESIGN_INSTRUCTIONS`。`--mode solver`：模型调用 `propose_plan` 让求解器拟合，再检查和修改。
- Claude Code 的内置工具全部关闭（`--tools ""`），只允许这个 MCP 服务（`--allowedTools mcp__hair`），工作目录是空目录。所以模型只能通过 `PlanningSession.call` 行动，预算、校验、验收规则和 trace 与其他策略相同。
- 工具服务可以加前缀在计算节点上运行。计算节点不能连外网，所以 `claude -p` 本身在登录节点上跑，两边通过 stdio 连接。
- 输出：`transcript.jsonl` 是 Claude Code 的事件流（每一轮的文字和工具调用）；`session/` 是会话自己的 trace、候选和定稿方案；`run.json` 汇总模型、轮数、费用、工具调用次数和最终指标。
- 实验室登录节点上，进程名为 `claude` 的进程过几秒到几十秒会被 SIGKILL。要像 `~/.bashrc` 里那样通过 `clagent` 硬链接启动（`--claude <路径>/clagent`），并只走 17895 端口的 HTTP 代理。`examples/agent/haiku_one_step.sh` 已经这样做了。
- `claude -p` 会读取 `~/.claude/settings.json`，所以其中的代理设置和 hook（SessionStart、UserPromptSubmit 的 IP 检查）同样生效。

## 4. 验证结果

以下都是本机实际运行的结果，没有调用任何模型。

### 测试

新增 41 项测试（前向模型 16、规划器 15、操作环境 10），连同原有的 151 项一起运行全部通过。关键的几项：

- 前向模型与真实算子逐根一致（11 组用例，含抖动、保护长度、打薄、多步叠加）。
- 五种手法各出一题，都能还原出同一种手法、同一个分区，误差小于 0.05 mm。
- 三步互相重叠的方案能还原；把还原出的方案交给真实算子执行，结果与目标一致。
- 不在标准分区里的区域（方位角 20°–170° × 发根高度 300–380 mm）能找到，边界误差小于 3（度或 mm）。
- 操作环境：工具报错不抛异常、候选不可变、过短的候选不能定稿、预算生效、假模型的工具循环、轨迹回放得到相同方案。

### 自己出题的基准

每顶头发 12 道题：随机生成 1–3 步的方案，把剪出的结果当目标，让规划器还原。抽样 2,500 根，随机种子 0。

| 头发 | 真值分区 | 平均误差 | 最差一题 | 误差 < 0.5 mm 的题 | 剪过头的发丝（最差一题） | 比真值多用的步数（平均） |
| --- | --- | --- | --- | --- | --- | --- |
| big_wavy1 | 标准分区 | 0.009 mm | 0.041 mm | 12 / 12 | 0 | +0.17 |
| big_wavy1 | 任意方位角和高度范围 | 0.007 mm | 0.062 mm | 12 / 12 | 0 | +0.25 |
| short_curly1 | 标准分区 | 0.038 mm | 0.357 mm | 12 / 12 | 0 | −0.25 |
| short_curly1 | 任意方位角和高度范围 | 0.016 mm | 0.077 mm | 12 / 12 | 0.1% | +0.08 |

"平均误差"是每题全部抽样发丝的平均长度误差，再对 12 题取平均。步数为负，是因为真值里几步效果接近时，规划器用更少的步骤达到了同样的结果。最多的一题用了 5 步去还原 2 步的方案（提拉手法没有拟合到精确解，用额外步骤补齐）。每题耗时 2 秒到 2 分钟。

这些题的目标本身就是几步剪出来的，所以能还原到接近零误差；这是求解器的正确性检查，不代表真实发型也能做到这个精度。

### 一次完整会话

`examples/planner/target_layered_bob.json`（长卷发：外轮廓一刀 + 后区和两侧提拉 90° 的层次 + 刘海等长），脚本策略，带全量核对：

- 6 次工具调用，0 次模型调用，状态 `finalized`、`pass`。
- 求解器在 4,000 根抽样发丝上得到 3 步，抽样误差为 0。前两步的参数与出题方案完全相同；第三步长度相同（100 mm），分区比出题的窄（方位角 225°–245°，出题是整个前区），因为抽样里需要剪刘海的发丝都落在这 20° 以内。
- 用真实算子在全部 173,205 根发丝上执行：99.92% 的发丝与目标相差不到 2 mm，没有一根剪过头；0.08%（136 根）偏长，全部是落在第三步分区边界之外的刘海。文件校验通过。
- 抽样发丝上，前向模型与真实算子的最大差是 1e-8 mm。
- 全量核对用了 12 分钟（执行和导出 7 分钟，文件核对 5 分钟），结果目录 597 MB。

## 5. 已知限制

- **目标必须是同一套发丝的长度。** 目标按原始发丝编号给出。来自照片或另一顶头发的目标，需要先变成头皮上的长度场，这一步还没做。
- **只规划剪发类的三种算子。** 打薄与顺序有关、带随机性；烫发和染发不改变长度。它们可以出现在 `edit_plan` 的方案里（打薄可评估，烫发会被拒绝评估），但求解器不会主动提出。
- **提拉手法最难拟合。** 提拉角不在预设网格上、引导面又倾斜时，偶尔拟合不到精确解，会用额外的步骤补齐（自测题里个别题多出 1–4 步，误差仍在 0.5 mm 内）。
- **分区边界来自抽样。** 反推的分区边界取在抽样发丝之间，全量资产上边界附近会有少量发丝落在另一侧。`verify_full` 的全量指标会反映出来。
- **真实目标不会正好由几步生成。** 自测题的目标本身就是几步剪出来的，所以能还原到接近零误差。真实发型（另一次重建、带自然发尾）一定有残差，届时看"步数—误差"曲线取舍。
- **没有物理。** 平面修剪用的是重建时的自然姿态；卷发剪短后的回弹、重力下的重新分布都没有模拟。
- **速度。** 抽样 2,500 根时，一步的方案约 10 秒，三步约 1–2 分钟；`verify_full` 在 17 万根发丝上实测约 12 分钟（时间都在原有的算子、文件导出和核对上，这台机器的网络盘也比较慢）。

## 6. 一个性能坑

在核数很多的机器上（实测 192 核），numpy 的多线程 BLAS 在小数组上极慢：21 万个点的一次点积要 35 ms，单线程只要 0.15 ms。规划器的热点已经改成不经过 BLAS 的写法；原有 `hair_ops` 算子里逐根发丝的小矩阵乘法仍受影响，运行前设 `OPENBLAS_NUM_THREADS=1` 即可。普通笔记本影响不大。

## 7. 建议的下一步

1. **接入模型。** 实现一个 `ModelAdapter`，在同一批自测题上与 `ScriptedPolicy` 比较步数、误差和工具调用次数。
2. **在工作台里回放轨迹。** 把 `trace.jsonl` 里每个候选的方案和指标按轮次展示，就是"Agent 剪发的步骤演示"。
3. **目标来自另一顶头发。** 用头皮上的最近发根把长度图迁移过来，再处理"目标比现有头发长"的区域。
4. **和物理方向对接。** 用 `verify_full` 生成的 `rod_state.npz` 做松弛，在松弛后的形状上比较目标。

### 试验：Haiku 能不能做出 demo 级别的一步（2026-11-15）

任务是剪烫 demo 的第一步：目标是 demo 的长度图加 30 mm（留给干剪），只许剪一步，剪过头不超过 2%。脚本是 `examples/agent/haiku_one_step.sh`。下表在全部 145,304 根发丝上统计。"剪掉比例"是需要剪掉的长度里实际剪掉了多少。

| | 这一步 | 剪掉比例 | 剪过头 | 轮数 | 费用 |
| --- | --- | --- | --- | --- | --- |
| demo 的 s01（求解器多步拟合的第一步） | 提拉 180° + 斜面 | 55.7% | 1.2% | | |
| 求解器最好的单步 | 提拉 178° + 斜面 | 57.4% | 2.6%（超限） | | |
| Haiku + 求解器（solver 模式） | 提拉 180° + 斜面 | **53.5%** | 1.5% | 7 | $0.004 |
| Haiku 自己设计 #1（design 模式） | 等长 380 mm | 20.5% | 1.9% | 11 | $0.006 |
| Haiku 自己设计 #2 | 等长 400 mm | 16.4% | 0% | 19 | $0.011 |
| Haiku 自己设计 #3 | 固定引导点 | 33.7% | 0.6% | 14 | $0.007 |

求解器在每种手法里单步能找到的可行结果是：等长 21.6%，水平剪线 15.4%，固定引导点 32.0%，斜面 37.0%，提拉 44.2%。这些是下限，demo 的提拉步能到 55.7%。

- **能调求解器时**，Haiku 能做到 demo 的水平。第一次拟合剪过头 2.6%，超过上限；它读出了原因，加大惩罚、多留 10 mm 后重新拟合，定稿 53.5%，总结与工具数值一致。
- **自己设计时**，Haiku 做不到。它只在简单手法里沿一个参数来回试，在所选手法里能到该手法的水平（等长 20.5%，对比 21.6%；固定引导点 33.7%，对比 32.0%）。但它没有认真试"提拉 180° + 斜面引导面"这种有 6 个连续参数的手法：#2 只试了一次"提拉 90° + 水平面"，就放弃了。
- #1 的总结里写了"只能用统一长度"，这不对：其他手法都可以用，只是它没试。

## 剪烫全流程的 Agent 规划（`hair_ops/agent/restyle_env.py`）

把 `hair_ops.restyle` 的整套流程拆成 Agent 一步步提交的操作。剪发、烫发、定型、干剪修形，每一步都由 Agent 决定；求解器和目标分析只作为建议工具。

```bash
python -m hair_ops.agent.restyle_env prepare --asset-config assets/me_big_wavy1/asset.json \
    --target assets/short_curly1/asset.json --out runs/agent/restyle_prep      # 一次性准备，约 3.5 分钟
bash examples/agent/haiku_restyle.sh <作业号> 3                                  # 3 次 Haiku 规划
```

| 工具 | 作用 |
| --- | --- |
| `inspect` | 各区原长度、参考长度（定型后走出目标体积处 + 卷回缩）、目标卷度和发流、现在与目标的三视图对比、可用操作 |
| `suggest_cut` / `preview_cut` / `add_cut` | 求解器建议下一刀（可调余量、惩罚、分区、手法）/ 预览 / 提交（建议编号或自己写的操作） |
| `suggest_perm` / `set_perm` | 按目标卷度推算各区卷杠和摆放 / 提交各区卷杠直径、螺距、摆放（可以某区不烫） |
| `set_styling` | 是否顺着目标发流吹干定型 |
| `add_trim` | 干剪修形：剪到走出目标体积处，可留余量、限定分区 |
| `undo` / `evaluate` / `finalize` | 撤销最后一步 / 4 万根发丝快速评估（约 9 秒）/ 全部发丝评估并写出和 `hair_ops.restyle` 相同的文件（约 100 秒），可直接拍成片 |

- 顺序固定：剪发 → 烫发 → 定型 → 干剪。
- `prepare` 预先算好定型路径（每根发丝顺目标发流走的路径）和头部距离场；会话加载约 8 秒。
- 用脚本按 demo 原方案走一遍（8 刀、建议卷杠、定型、零余量干剪），全量 IoU 0.846，发尾差、宽度差和原流水线完全一致。

### 结果：Haiku 规划全流程（2026-11-17）

| | 剪发 | 烫发 / 定型 / 干剪 | 全量 IoU | 发尾差 | 宽度差 | 轮数 / 费用 / 用时 |
| --- | --- | --- | --- | --- | --- | --- |
| demo 原流水线 | 8 刀（求解器一次拟合） | 建议卷杠 / 定型 / 余量 0 | 0.846 | 16.0 mm | 8.4 mm | |
| Haiku #1 | 2 刀（右区、后区，采纳建议） | 建议卷杠 / 定型 / 余量 0 | **0.867** | 17.3 mm | 10.9 mm | 14 / $0.008 / 167 s |
| Haiku #2 | 2 刀（同上） | 建议卷杠 / 定型 / 余量 5 mm | 0.864 | 17.1 mm | 10.8 mm | 14 / $0.007 / 196 s |
| Haiku #3 | 3 刀（再加顶部固定引导点） | 建议卷杠 / 定型 / 余量 0 | 0.849 | 16.6 mm | 8.7 mm | 16 / $0.009 / 203 s |

- **Haiku 能走完全流程**：每一步提交前都给出依据（哪个区比参考长多少、这一刀剪过头多少、收益太小就不提交），总结如实列出剩下的问题（卷偏紧、右后发尾偏高）。
- **但它基本照单全收建议**：剪发都用求解器的建议，卷杠全部采用建议值，没有试过不同卷杠，没有撤销过，只评估了两次。它自己决定的只有"剪几刀就停"和"干剪留多少余量"。
- **IoU 更高主要是因为把更多工作留给了干剪**：剪发少，干剪在三分之一的发丝上平均剪掉 124 mm；demo 方案的干剪平均只剪 66 mm。模型里的干剪是逐根剪到目标体积边缘，非常理想；实际的干剪只是修形，不会一次剪掉十几厘米。要让比较公平，需要限制干剪的剪除量，或者把干剪的精度做得更接近真实。
- 第一次运行时，工具服务找不到资产（路径问题，已修复）。Haiku 两次 `inspect` 都报同样的错误后就停下，说明了原因和需要的处理，没有编造结果。
