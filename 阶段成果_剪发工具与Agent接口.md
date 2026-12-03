# 阶段成果：真实发丝剪发已跑通，Agent 接口已实现

> 本文记录对应阶段，以[交接总览](交接说明_Agent剪发成果与接手指南.md)为当前状态。`runs/` 内的原生数据和 Blender 文件保留在本机，不随 Git 分支上传；新电脑先按交接总览准备和复现。

日期：2026-10-23。

> 后续已补齐第二套短卷发、离线候选搜索、严格接口与批量验收；最新进度与命令见 [Astra 出手前：准备成果与下一步](Astra出手前_准备成果与下一步.md)。下文保留最初阶段的实跑记录。

**现在已经能把你下载的长卷发，真正剪成一份新的 3D 发丝文件，并自动检查、输出三视角对比。**

本次实际运行的是规则基线。Astra API 入口已经写好并做过离线测试，但本机没有配置 `OPENAI_API_KEY`，真实 Astra API 回合尚未运行。

## 1. 先看实际效果

上排是剪前，下排是剪后；从左到右分别为正面、侧面和背面：

![剪发前后三视角](docs/handover/evidence/flat_comparison.png)

这是固定相机、固定尺度的几何预览。图片抽样显示同一批 6,000 根发丝；**剪发计算和指标检查使用全部 173,205 根发丝**。预览不包含物理回弹或 Blender 材质渲染。

## 2. 已经完成的工作

| 内容 | 实际结果 |
| --- | --- |
| 核实输入 | 173,205 根发丝、14,366,757 个点；文件结构与声明一致，坐标均为有限数值 |
| 配套模型 | 头肩网格有 17,908 个顶点、35,291 个三角面；已将头发与头模一起显示并检查 |
| 坐标与单位 | 原始文件使用米、Y 向上、脸朝 +Z；内部剪面计算转换到固定工作坐标，导出恢复原始坐标 |
| 几何剪发 | 从发根向发梢找第一个向下穿越剪面的交点，精确插值并截断 |
| 数据导出 | 输出干净的 `after.hair`，保留发丝数量、顺序和原始 ID 对应 |
| 自动检查 | 发根、弧长、最短保护长度、原始曲线前缀、切点在线段上、目标覆盖率和误差 |
| 预览 | 六张独立视图及一张前后对比总图，无需 Blender 或 GPU |
| 执行入口 | 规则模式和可选 Astra Responses API 模式，共用同一套几何工具 |
| 过程记录 | 需求、固定目标、方案、指标、工具调用、会话状态和输入/输出 SHA256 |

未改变下载的原始 `.hair` 和 `.obj`，也未修改上游 MonoHair 代码。仓库中原有的上游子模块状态变化来自此前已放入的文件。

## 3. 三个真实资产实验

| 实验 | 剪线：鼻尖下方 | 最短保留长度 | 实际改变的曲线 | 因保护而保留 | 结果 |
| --- | --- | --- | --- | --- | --- |
| 主实验 | 85 mm | 20 mm | 52,253 根，30.17% | 0 | 通过 |
| 换一种长度 | 110 mm | 20 mm | 44,644 根 | 0 | 通过 |
| 约束冲突 | 0 mm | 200 mm | 10,860 根 | 65,647 根 | 部分达成，正确保留受保护曲线 |

三个实验都从原始资产独立开始，几何保护检查均通过。

主实验的详细检查：

- 发根最大位移：`0 mm`。
- 异常弧长增长、保护长度违规、前缀违规、末端脱离原线段：均为 `0`。
- 可达集合：52,253 根，目标覆盖率 `100%`。
- 切后末端到目标剪面的最大距离：约 `0.0000485 mm`。

最后一项是数学剪面与文件浮点坐标之间的误差，**不能当作真实理发效果的预测精度**。

`cut_plane` 的含义是截去越过剪面的发尾。原本就短、没有碰到剪面的曲线保持原样，不会为了凑齐发尾而被延长。因此“覆盖率 100%”只指可达交点集合，不表示全部 17 万根发丝的末端都在同一平面上。

本次保留了所有曲线起点，包括可能的悬空碎段。检查中有 10,946 个曲线起点距离最近头皮顶点超过 15 mm；这是粗略诊断，不能等同于精确的发根分类。

## 4. 结果在哪里

主要查看这些文件：

| 位置 | 内容 |
| --- | --- |
| `runs/big_wavy1_inspect.json` | 原始资产检查、尺寸、长度分布、坐标变换和哈希 |
| `runs/bob_rules_001/preview/comparison.png` | 主实验前后三视角总图 |
| `runs/bob_rules_001/candidates/c01/after.hair` | 真正剪短后的 3D 发丝，约 132 MB |
| `runs/bob_rules_001/candidates/c01/plan.json` | 本次实际执行的方案 |
| `runs/bob_rules_001/candidates/c01/metrics.json` | 自动计算的指标 |
| `runs/bob_rules_001/instructions.md` | 中文结果说明 |
| `runs/bob_rules_001/agent_trace.jsonl` | 规则模式工具调用记录 |
| `runs/bob_rules_001/session.json` | 会话状态；明确记录 `mode=rules`、`api_called=false` |
| `runs/bob_rules_110mm_verified/` | 110 mm 实验的最终结果 |
| `runs/bob_rules_protected/` | 保护长度冲突实验的结果 |
| `runs/astra_access_check_001/` | Astra 入口检查：未配置密钥，未发起 API 请求 |

`runs/` 已加入 Git 忽略规则，避免把大文件、临时结果和调用记录误提交。分享结果时需要单独打包这些文件；代码提交不包含它们。

## 5. 现在怎样自己重跑

在项目根目录打开 PowerShell。本机现有 Python 已有依赖；如果输出目录存在，换一个新名称，程序会保留旧结果。

最方便的一条命令：

```powershell
python scripts/haircut_agent.py --mode rules --asset-config assets/big_wavy1/asset.json --target examples/target_bob.json --request "按鼻尖下方85毫米的水平面剪发，至少保留20毫米发根段" --out runs/my_bob_001 --preview
```

这里的 `rules` 表示按结构化目标执行。文字要求会保存供查看，但规则模式不会自行理解新的长度要求。**要改变实验参数，请换目标 JSON；不要只改文字。**

也可以把流程拆开执行：

```powershell
python scripts/haircut_tool.py inspect --asset-config assets/big_wavy1/asset.json
python scripts/haircut_tool.py apply --asset-config assets/big_wavy1/asset.json --plan examples/plan_bob.json --out runs/my_manual_cut
python scripts/haircut_tool.py evaluate --asset-config assets/big_wavy1/asset.json --run runs/my_manual_cut --target examples/target_bob.json
python scripts/haircut_preview.py --before assets/big_wavy1/connected_strands.hair --after runs/my_manual_cut/after.hair --bust assets/big_wavy1/bust_long_tsfm.obj --out runs/my_manual_cut/preview
```

输入配置在 `assets/big_wavy1/asset.json`。其中的相对路径从仓库根目录解析。

## 6. 怎样继续到真正的 Astra 实验

现在有两条现成路线。

### 路线 A：在 Codex 中选择 Astra，让它使用这些工具

在模型选择器中选择可用的 GPT-6 Astra，再给它下面这段任务：

```text
现在进行 Astra 使用剪发工具的实验。工具已经实现并通过测试，不修改算法、目标和评分。
使用 assets/big_wavy1/asset.json，以及固定目标 examples/target_bob.json。
先调用 haircut_tool.py inspect 读取资产摘要。
理解目标后生成独立方案文件，再调用 apply、evaluate。
每个候选从原始资产开始；最多5个候选，不能覆盖旧结果。
通过检查后调用 haircut_preview.py 输出三视角。
根据实际指标说明成功、部分达到或失败，并给出文件位置。
本次 Codex 聊天中的模型设置、工具调用与结论是 Astra 实验记录；不要把旧规则日志说成新模型记录。
```

这条路线由 Codex 提供模型与工具执行，不要求你为了本地剪发再写一套客户端。保留该次聊天及模型选择记录，作为实际运行证据。

### 路线 B：使用已经写好的 Python Astra API 入口

在执行环境中自行配置 `OPENAI_API_KEY` 后，运行：

```powershell
python scripts/haircut_agent.py --mode astra --model gpt-6-astra --asset-config assets/big_wavy1/asset.json --target examples/target_bob.json --request "按固定目标剪发，检查结果并生成说明" --out runs/my_astra_001 --preview
```

入口使用 [OpenAI Docs 的 Responses 工具调用方式](https://developers.openai.com/api/docs/guides/function-calling)，模型名为 [`gpt-6-astra`](https://developers.openai.com/api/docs/models/gpt-6-astra)。工具仅允许检查资产、生成候选、检查候选和选定结果；目标固定，最多 5 个候选，并限制调用轮数。

没有密钥时会明确失败并记录原因，不会自动换成规则模式。当前已经确认该分支正常，尚未验证真实网络 API 回合。

这版 Agent 接口以已确认的目标 JSON 为准，尚未实现“任意自然语言或参考照片自动变成目标 JSON”。这是下一阶段的需求理解任务。

## 7. 验证与当前边界

测试命令：

```powershell
python -m pytest -q --tb=short --basetemp .test_tmp_haircut
```

本次最终结果：**58 passed**。`.test_tmp_haircut` 只用于测试临时文件，不要存放自己的资料。

覆盖内容包括：精确交点、卷发多次交面、最短弧长保护、根在剪面下、空曲线与重复点、文件损坏、输出篡改、目标变化、输入变化、float32 微小剪切，以及模拟 Astra 的工具调用协议和失败恢复。模拟 API 测试不计为真实 Astra 实验。

当前限制：

- 只有 `cut_plane + all`，尚无分区、提拉、层次、打薄和烫发。
- 鼻尖取头模前端顶点估计，85 mm 不等于已经标注的“齐下巴”。
- 不做松手下落、回弹或发丝间碰撞。
- 只有 `big_wavy1` 的真实资产实验，尚未下载并验证第二个假发。
- 预览用于检查几何，正式展示仍可接队友的 Blender 渲染。

**你现在可以直接展示“真实发丝剪短 + 自动检查 + 前后预览”。接下来优先补一次真实 Astra 工具调用记录，再扩展需求理解和第二个案例。**
