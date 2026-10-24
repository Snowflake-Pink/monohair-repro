# Agent 剪发：成果汇总与组员接手指南

更新日期：2026-10-24。交接分支：`codex/agent-haircut-handover`。

**现在已经能在真实的 3D 头发上剪发、检查结果、播放剪发过程，并在网页或 Blender 中观察。下一位组员可以直接在这套工具上继续做模型实验，不需要从头重建头发或重新写剪刀。**

当前没有进行真实 Astra 调用。已经展示的“模拟 Agent”是提前编写的试剪和调整流程，程序确实生成、检查了每一份头发；它证明工具流程能跑通，还不能证明大模型已经会自主理发。

## 1. 我这一部分究竟交付了什么

可以把这套成果理解成一个“数字剪发工作台”：

```text
真实头发和头模
    ↓
确定剪哪里、剪多高、至少保留多长
    ↓
生成剪发方案 → 程序剪出真实 3D 文件 → 独立检查
    ↑                                  ↓
    └──────── 不达目标时调整方案 ──────────┘
                                       ↓
                         交互对比、过程动画、文件和说明
```

| 已完成的部分 | 通俗说明 | 入口 |
| --- | --- | --- |
| 两套真实输入 | 长卷发 `big_wavy1`、短卷发 `short_curly1`，都有配套头肩与头皮网格 | `assets/*/asset.json` |
| 平面齐剪 | 让越过剪线的头发变短，作为最初的对照效果 | `scripts/haircut_tool.py` |
| 柔和发尾 | 发尾有小幅高低差，保留原来的卷曲，减轻“一刀切平”的感觉 | 同上，`cut_soft` / `bob_soft` |
| 前长后短 | 剪线带前后倾斜，形成前部略长、后部略短的轮廓 | `examples/target_simulated_front_long.json` |
| 分区剪发 | 支持全头或只剪前、后、左、右其中一区；已有完整后区案例 | `examples/target_regional_back.json` |
| 独立验收 | 核对发根不动、不异常变长、保护长度、原曲线前缀、切口和区外保留 | `haircut_tool.py evaluate` |
| 模拟 Agent | 先保守试剪，读真实指标，未达固定目标后重新生成调整候选 | `scripts/haircut_simulate_agent.py` |
| 剪发动画 | 全头、后区各一段 12 秒动画，有剪刀移动、逐步剪断和发尾下落 | 本文下一节的视频 |
| Blender 查看 | 有原始、剪后静态场景及可拖动播放的过程场景；可重新导出 | `scripts/haircut_blender_view.py`、`haircut_animation_blender.py` |
| 交互 MVP | 任意两版对比、旋转缩放、回放、调参数真实剪发、模拟流程、下载结果 | `启动交互Demo.cmd` |
| 交接复现入口 | 新电脑拿到原始输入后，离线重建方案库所需的历史候选 | `scripts/haircut_demo_prepare.py` |

网页方案库已给每个方案附上通俗简介，例如“只把后面的头发修短，前面和两侧保留原来的长发”。自定义方案也会说明剪了哪个区域。

这些成果对应项目中的“规划与 Agent 先用纯几何工具跑通”的阶段。MonoHair 重建、物理仿真和烫发属于项目其他部分，不能把它们全部算作本次 Agent 剪发的完成项。

## 2. 先花五分钟看懂效果

不用安装环境，也可以先看本分支携带的材料：

- [全头柔和剪发视频](docs/handover/media/whole_head_haircut.mp4)：看前长后短、剪断和落下的发尾。
- [只剪后区的视频](docs/handover/media/regional_haircut.mp4)：看橙色区域被修剪，青色区域保持原样。
- [平切与柔和发尾对比](docs/handover/evidence/flat_vs_soft.png)：看优化前后的发尾差别。
- [真实结果指标汇总](docs/handover/results_summary.json)：从历史验收文件摘取的实际数字，包含输出文件 SHA-256。

下面是已经完成的交互工作台，网页里可以自己转动和拖动时间线：

![交互工作台中的后区剪发过程](docs/handover/evidence/regional_process.jpg)

这是方案库最新的通俗简介：

![每个方案下的通俗简介](docs/handover/evidence/preset_descriptions.jpg)

视频和截图是已有真实结果的展示材料。实际三维查看、重新剪发仍需要下一节的原始输入。

## 3. 新组员从零开始：按顺序做

### 第一步：拿到这个分支的代码

在你自己的工作目录打开 PowerShell：

```powershell
git clone --branch codex/agent-haircut-handover https://github.com/Snowflake-Pink/monohair-repro.git
cd monohair-repro
```

如果你已经克隆过仓库，先保存自己的修改，再执行：

```powershell
git fetch origin
git switch --track origin/codex/agent-haircut-handover
```

只运行本次剪发工具与网页 Demo，不需要下载 MonoHair 子模块、重建权重、CUDA 环境，也不需要重跑 MonoHair。只有要继续上游重建时，才需要 `git submodule update --init --recursive`。

### 第二步：放好两个假发的原始文件

Git 分支包含代码、配置、文档、精选图片和视频。**原始 `.hair`、头模以及 `runs/` 大文件不在 Git 中。** 这是下载代码后还要补的一步。

每顶假发只需要以下三个数据文件，合计六个：

```text
assets/
  big_wavy1/
    asset.json                 ← Git 已提供
    connected_strands.hair     ← 长卷发原始发丝
    bust_long_tsfm.obj          ← 同坐标系的头肩模型
    scalp_tsfm.obj              ← 同坐标系的头皮
  short_curly1/
    asset.json                 ← Git 已提供
    connected_strands.hair     ← 短卷发原始发丝
    bust_long_tsfm.obj
    scalp_tsfm.obj
```

取得方式：让当前同学把这六个文件单独交给你，或从你有权限访问的 [重建资产仓库](https://huggingface.co/PincoLi/monohair-repro/tree/main/reconstructions) 取得 `reconstructions/big_wavy1/` 和 `reconstructions/short_curly1/` 对应文件。不要将它们误放成 `assets/reconstructions/big_wavy1/`。

本次已在原电脑另备好 `runs/handover_20261024/haircut_input_assets.zip`，可以由当前同学单独转交。解压到项目根目录，即可恢复上述文件；它不随 Git 下载。

[原始资产清单](docs/handover/assets_manifest.json) 记录六个文件的大小、SHA-256 和来源。拿到文件后可用下面的命令核对，例如：

```powershell
Get-FileHash assets/big_wavy1/connected_strands.hair -Algorithm SHA256
```

本部分只用重建后的假发及头模，约 237 MiB。无需获取原私有数据仓库中的 `personal_licensed/` 或其他个人授权模型，也不要共享登录凭据。MonoHair 与这些派生展示用于课程非商业用途，并保留来源与 CC BY-NC 4.0 许可说明。

### 第三步：安装 Python 依赖并检查输入

建议 Python 3.10 或更高版本；当前电脑验证使用 Python 3.13.9。若你已有 NumPy / SciPy 环境，也可以直接使用。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-haircut.txt
.\.venv\Scripts\python.exe scripts/haircut_preflight.py --asset-config assets/big_wavy1/asset.json --asset-config assets/short_curly1/asset.json --out runs/my_handover_preflight.json
```

看到 `status=ready`、`blocking_count=0` 再继续。预检只是确认输入与环境，没有真正剪发。

下文都写成 `python`。如果使用上述虚拟环境，把命令中的 `python` 换成 `.\.venv\Scripts\python.exe` 即可，不必激活环境。

### 第四步：准备方案库

```powershell
python scripts/haircut_demo_prepare.py
```

这一步完全离线，不使用 Astra。它从六个原始文件重建方案库依赖的历史剪发结果，准备好“平面齐剪、柔和发尾、全头模拟、后区模拟、短卷发检查”等案例。完成后应有 10 个基础预设可用；你自己以后生成的方案不计入这 10 个。

首次会生成多份完整发丝文件，请预留数 GB 空间并等待最终 `ready`。本机本次完整冷准备约 13 分钟，其他电脑可能更慢。再次执行时，完整且匹配的成果会经过检查后复用；如果已有目录残缺或不匹配，会说明问题并停止，不直接覆盖旧成果。

**不要把原电脑的整个 `runs/` 直接复制过来当作恢复完成。** 旧方案记录可能含原电脑的绝对路径，跨电脑会失效。新电脑通过准备脚本重新生成，路径、输入与验收记录会对应你自己的目录。

网页的时间线由真实剪前／剪后发丝生成，不需要先用 Blender 渲染视频。所以第四步完成后就能在网页中回放剪发。若需要过去的 MP4，可直接看本分支 `docs/handover/media/` 中的视频。

### 第五步：启动并实际操作

```powershell
python scripts/haircut_demo_launch.py
```

如果依赖装在系统 Python／Anaconda 环境，也可以双击 `启动交互Demo.cmd`。如果按上面的方法装在 `.venv`，直接运行 `.\.venv\Scripts\python.exe scripts/haircut_demo_launch.py`，避免双击时用错 Python。打开 [本地页面](http://127.0.0.1:8765/)，保留启动命令窗口。

按下面顺序验收一次：

1. 默认进入“后区剪发 · 最终结果”，点“起点”和“播放”，观察只有后区发生剪切。
2. 左侧参照选“平面齐剪 · 85 mm”，当前方案选“柔和发尾 · 85 mm”，切到背面比较发尾。
3. 切到“自由剪发”，只选一个区域，点击“应用剪发并检查”，等真实计算完成，再拖动时间线。
4. 点击“运行模拟 Agent 流程”，展开候选对比，查看保守试剪与反馈调整的区别。
5. 下载一份剪发计划和验收指标；关闭并重启服务后，确认自定义方案仍在列表中。

详细操作见 [交互 Demo 使用指南](交互Demo_使用指南.md)。页面不需要 npm、在线 CDN 或 Blender。结束时在服务窗口按 `Ctrl+C`。

### 第六步：如果想在 Blender 里看

原电脑另有 `runs/handover_20261024/haircut_blender_presentation.zip`，包含原始、全头剪后、后区剪后的轻量场景，以及全头／后区两份动画场景。它是可单独转交的展示包，不随 Git 下载；解压后在 Blender 中打开 `.blend`，动画场景按空格播放即可。

新电脑也能自己导出：先在网页加载一个结果，再点“导出 Blender 轻量场景”。需要安装 Blender 5.2，或把其他兼容版本的 `blender` 放入 PATH；当前已有场景是在 Blender 5.2 中制作与核验的。

重新制作动画及视频的完整命令见 [分区剪发：效果与复现](分区剪发_效果与复现.md) 和 [全头剪发动画指南](剪发动画_观看与复现.md)。渲染视频比几何剪发慢，接手时可以先跑通网页。

## 4. 已经得到的真实结果

长卷发原始有 173,205 根发丝，短卷发有 143,516 根；下表的剪短数量来自完整文件验收。

| 案例 | 实际剪短 | 目标结果 | 怎样理解 |
| --- | ---: | --- | --- |
| 长卷发，85 mm 平面齐剪 | 52,253 根 | 通过 | 原始平切对照 |
| 长卷发，85 mm 柔和发尾 | 52,407 根 | 通过 | 基准剪线附近有小幅高低差，减轻平切感 |
| 全头模拟第一次试剪 | 39,726 根 | 未达目标 | 几何保护通过，但长度和倾斜未达到固定目标 |
| 全头模拟最终 c02 | 46,798 根 | 通过 | 前长后短，柔和发尾 |
| 后区第一次试剪 | 20,328 根 | 未达目标 | 只动后区，但剪得过于保守 |
| 后区最终 c02 | 24,458 根 | 通过 | 区外 107,804 根的点数和原生坐标完全不变 |
| 短卷发，85 mm 齐剪 | 1,589 根 | 通过 | 大多数短发没到剪线，因此变化较小 |
| 短卷发，200 mm 长度保护 | 496 根 | 部分达成 | 正确保留受保护或不可达的发丝，不伪报全成功 |

两个主展示案例的发根最大位移均为 `0 mm`。后区最终结果的区外修改、异常增长、保护长度违规、曲线前缀破坏等数量均为 0。

历史完整离线测试记录为 **378 项通过**，保留在 [历史测试记录](docs/handover/evidence/tests_previous_378.xml)。本次交接新增的准备脚本检查、重新测试和新目录复现结果另见 [交接验证记录](docs/handover/verification.md)，两次验证分别记录。

## 5. 接手后应该从哪些代码看起

不用一次读完所有脚本。按这个顺序最容易理解：

| 先看什么 | 看懂以后你能做什么 |
| --- | --- |
| `examples/target_regional_back.json`、`simulated_agent_regional_back.json` | 看懂“确认目标”与“尝试方案”如何区分 |
| `scripts/haircut_tool.py` | 明白检查、剪切、独立验收的核心接口 |
| `scripts/haircut_agent.py` | 理解允许 Agent 调用哪些工具、如何保存候选和选定结果 |
| `scripts/haircut_simulate_agent.py` | 沿着一轮已跑通的反馈流程读代码 |
| `docs/Astra工具接口与目标约定.md`、`schemas/` | 正式对接模型、操作算子或其他组员时核对字段 |
| `scripts/haircut_demo_server.py`、`haircut_demo_data.py` | 修改网页后端、结果注册与显示数据 |
| `web/haircut-demo/app.js`、`viewer.js`、`style.css` | 修改交互、三维显示、动画和文案 |
| `scripts/haircut_animation_data.py`、`haircut_animation_blender.py`、`haircut_animation_verify.py` | 准备、制作、核验 Blender 动画 |

`haircut_planner.py` 是离线候选搜索，`haircut_acceptance.py` 是批量验收，`haircut_preflight.py` 是开始前的环境与资产检查。它们帮助验证工具，不能被当作真实模型运行记录。

## 6. 两个人怎么接着配合

建议把接下来的工作分成两条线，字段和验收标准保持一致：

| 当前同学 | 接手组员 |
| --- | --- |
| 保留并说明现有剪发工具、交互 Demo、动画与结果 | 先在自己电脑复现同样的输入与案例 |
| 协助解释坐标、分区、长度保护与展示限制 | 接入真正可用的模型，完成一次工具调用实验 |
| 对工具或前端改动做回归检查 | 保存需求、固定目标、真实模型调用、反馈与最终输出 |
| 与组员共同检查效果是否达标 | 对照现有规则流程，分析模型选参／调整是否合理 |

这只是建议的接手边界，可以再根据两个人的时间调整。当前工具已经足够支撑“给定明确目标后，模型调用剪发与验收工具”的第一轮实验。

接手优先级：

1. **先复现，不改算法。** 确认 10 个基础预设和一次自定义剪发能正常运行。
2. **再跑一轮真实模型实验。** 沿用现有固定目标、最多候选数和独立验收接口，保留真实调用证据。具体入口见 [工具接口文档](docs/Astra工具接口与目标约定.md)；本交接没有替你执行模型调用，也没有验证账号或端点是否可用。
3. **再比较规则与模型。** 用同一输入、同一目标、同一评测标准，看模型是否正确检查、试剪、读反馈和选定结果。
4. **最后再扩展自由文字需求、多区连续操作或接入物理。** 这些扩展会改变任务范围，建议另建实验目录与分支。

现有离线依赖不包含模型客户端。如果将来采用 Python API 入口，还需另外安装 `openai` 包，并由运行者自行配置 `OPENAI_API_KEY`；账号、模型和费用由实际运行环境决定。桌面工具调用路线则使用对应桌面账号环境。

一轮真实模型实验至少应保留：中文需求、固定目标 JSON、模型与时间记录、真实工具调用、所有候选 `plan.json` / `metrics.json`、最终 `after.hair`、预览和结论。成功、部分达成、失败都按实际指标报告。

## 7. 后续改动时必须记住的约定

- **目标与方案分开。** 目标是确认后的要求，方案是一次尝试；不能通过修改目标来把失败候选变成成功。
- **每个候选从原始头发开始。** 当前没有在上一轮剪后结果上累计修剪多个区域。
- **保持文件配套。** `.hair`、`plan.json`、`run_meta.json`、`metrics.json`、`target.json`，以及分区的 `region_labels.npz` 共同构成可核验的结果。
- **新增结果用新目录。** 不覆盖已有的最终文件或基准案例；若某个准备目录残缺，先改名备份，再按准备脚本的提示恢复。
- **“覆盖率 100%”只针对可达切口。** 不是所有发丝都剪到了，也不是所有发尾都一样长。
- **毫米参数不是发型识别结果。** 鼻尖由头模估计；带斜率时的 105 mm 是工作坐标 `y=0` 处的基准，不是精确的下巴位置。
- **分区是演示用空间分区。** 依据原始发束在固定参考高度的位置，尚非专业头皮分区；左右采用工作坐标／前视方向。
- **动画下落是示意。** 当前剪后形状保留原有卷曲，没有求解弹性回弹、碰撞、蓬松度或真实松手落发。

因此，目前不能宣称已经实现任意自然语言／照片自动设计发型、专业层次剪、提拉、打薄、烫发或物理仿真闭环。

## 8. 文件交接清单与常见问题

| 交接物 | 在哪里 | 是否随本分支下载 |
| --- | --- | --- |
| 工具、测试、目标模板、前端、启动器 | `scripts/`、`tests/`、`examples/`、`schemas/`、`web/` | 是 |
| 本文与各阶段说明 | 根目录中文 Markdown、`docs/` | 是 |
| 精选截图、两段 MP4、结果与资产清单 | `docs/handover/` | 是 |
| 原始六个输入文件 | `assets/big_wavy1/`、`assets/short_curly1/` | 否，单独交接资产包 |
| 可直接打开的 Blender 展示场景 | 原电脑的 `haircut_blender_presentation.zip` | 否，单独交接或重新导出 |
| 剪后 `.hair`、完整运行日志和网页缓存 | 各自电脑的 `runs/` | 否，本机重新生成 |
| 此前的上游子模块内未提交内容 | `third_party/MonoHair/` | 否，不属于本次剪发交接提交 |

**页面能开但方案报错：** 先确认六个输入已放对位置，再运行准备脚本。只下载 Git 代码还没有生成剪后文件。旧电脑的绝对路径失效时，优先用本机重建，不手动篡改哈希记录。

**提示缺少 NumPy：** 用同一个 Python 执行依赖安装和启动命令。虚拟环境下可始终使用 `.\.venv\Scripts\python.exe`。

**提示找不到 Blender：** 网页剪发仍可使用。只在要生成 Blender 场景时配置安装路径或 PATH。

**端口被占用：** 运行 `python scripts/haircut_demo_server.py --port 8766`，然后打开 `http://127.0.0.1:8766/`。

**改代码后怎么检查：** 在项目根目录运行 `python -m pytest -q`；前端脚本可再执行 `node --check web/haircut-demo/app.js`。测试无需真实模型凭据；网页改动还应实际打开页面核对。

本分支已有足够的代码、展示材料和准备步骤，接手顺序就是：**看效果 → 放好六个输入 → 准备方案库 → 打开 Demo → 跑一次自定义剪发 → 再做真实模型实验。**
