# C · 剪发与烫发操作模型

> 2026-10-26：界面已新增可视化多步 DIY、独立快速预览、撤销重做与方案保存。直接操作请看 [DIY 使用指南](DIY剪烫_使用指南.md)，本篇继续说明算子、数据格式与物理交接。

这是项目方向 C 的独立实现：输入发丝资产与一份 JSON 方案，按顺序执行剪烫操作，输出当前几何、编辑后的静止几何、保留长度图和物理交接包。整个计算作用于完整资产，网页和 Blender 使用同一批固定原始 ID 做显示抽样。

**目前可完成“一刀齐 + 发尾烫”的软件预览。画面是静止形状预览，尚未通过真实烫发实验标定，也没有执行 B 方向的重力、碰撞和弹性松弛。** 没有实物数据也能运行、检查几何和验证拟合算法；实物准确度需要后续实验建立。

## 1. 先运行

在仓库根目录执行，推荐单独使用 Python 3.10 或更新版本的环境，不需要 CUDA、MonoHair 权重或在线模型 API：

```bash
python3 -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell 改用 .venv\Scripts\Activate.ps1
python -m pip install -e '.[test,preview]'
python -m hair_ops serve --root . --port 8770 --open
```

网页地址为 http://127.0.0.1:8770/ 。也可双击仓库中的 `启动剪烫工作台.command`（macOS，先安装上述依赖）。

资产沿用 `assets/big_wavy1/asset.json`、`assets/short_curly1/asset.json`。配置中的 `.hair`、bust OBJ 和 scalp OBJ 需要已放到声明的位置。原始数据没有包含在代码仓库里，准备方式见原有交接文档。该模块只读取输入文件，拒绝覆盖已经存在的结果目录。

最小复现命令：

```bash
python -m hair_ops apply \
  --asset-config assets/big_wavy1/asset.json \
  --plan examples/operations/cut_and_tip_perm.json \
  --out runs/operations/my_cut_perm --render
python -m hair_ops verify runs/operations/my_cut_perm
python examples/operations/read_bundle.py runs/operations/my_cut_perm
```

再次运行时换一个输出目录。`verify` 为独立文件检查，不会重放剪刀或卷杠算法；检查失败时命令返回非零退出码。输出 manifest 的 `failed` 表示保留下来的失败现场，不能作为完成资产使用。

## 2. 已有方案

| 文件（位于 `examples/operations/`） | 用途 |
| --- | --- |
| `cut_and_tip_perm.json` | 长卷发：自然姿态齐剪，再做发尾平卷 |
| `short_curly_cut_perm.json` | 短卷发：修剪，再做较短的发尾卷 |
| `lift_and_spiral.json` | 右区提拉、偏移、平面引导，然后螺旋卷 |
| `back_only.json` | 后区剪烫，其他区域保持原样 |
| `uniform_layer.json` | 全头相同材料保留长度 |
| `controlled_thinning.json` | 按固定随机种子进行长度扰动式打薄 |

网页可调剪发区域、基准高度、最短保留、提拉角度、偏移角度、独立的烫发区域、卷杠直径、缠绕方式、螺距、旋向、作用长度、时间和洗涤次数。复杂的引导平面、多分区、多次剪烫可以直接编辑完整 JSON。**控制区显示的前两个操作不能代替完整方案；完整 JSON 中其他操作会继续保留并执行。** 长度图和标定文件通过 CLI 使用，网页不允许读取任意服务器路径。

### 可播放的工具操作过程（v0.2）

点击固定在参数区底部的 **“执行并播放剪烫过程”**，会先生成本次方案的固定 ID 抽样预览，并自动播放工具操作，完整资产在后台继续计算。窄屏会自动滚动到动画区。预览使用和全量计算相同的剪烫算子、输入坐标、原始 ID、随机种子和分区条件；它不会替代完整资产的独立校验，也不提供未经校验的完整下载包。全量完成后更新统计和下载，并保留当前回放进度。

- **剪刀阶段**：显示实际保留长度对应的剪点，剪刀沿分束位置移动并开合；在闭合时切换为保留发丝，分离出来的发尾旋转、下落。提拉剪切还显示发束被提起、剪断后放回的过程。
- **卷杠阶段**：烫发棒接近发束，发尾向指定直径与螺距的圆柱螺旋缠绕，保持定型，再移开卷杠并过渡到本次算出的静止形状。画面会标注方案中的处理时间，播放时间经过压缩，不表示真实计时。
- **发束特写**：右下角放大当前代表发束与工具，同时高亮主画面中的发束。工具优先跟随外层可见的发丝；网络推断的内部发丝仍包含在计算和最终结果中。
- **播放控制**：可暂停、重播、调 0.5× / 1× / 2×、拖动时间线，或点击“剪刀剪发”“卷杠烫发”“完成造型”跳转。回拖时间线能恢复任意时刻，不依赖已经播放过的帧。拖动模型会取消工具跟随，桌面也可用“跟随工具”按钮重新开启。
- **结果对比**：切换顶部标签，回到原始资产和各步结果的并排比较。当前姿态与静止形状的文件含义保持一致。

工具路径、发束提拉插值、绕杠中间姿态和发尾下落是根据结果制作的展示动画；没有求解剪刀/卷杠的真实接触、发束力学、热传导或化学过程。完整计算的剪切材料位置和最终静止几何是回放依据，动画不会改写输出资产。早期抽样文件保存在 `runs/operations/_preview_<job_id>/`，与最终完整结果目录分开，也不会混入“本机结果”的已校验列表。

两套完整资产的过程预览与最终预览均逐点一致，检查记录见 `docs/operations/process_validation.json`。本机界面的加速回放录制位于 `runs/operations_review/scissors_and_perm_process.gif`。

## 3. 坐标、单位与选择

- 原始 `.hair` 与 OBJ：米，`monohair_y_up`，点顺序必须从发根到发梢。
- 工作坐标：`blender_z_up_centered_v1`，`(x, -z, y) - shift`。`+Z` 向上，面部朝 `-Y`，`+X` 是坐标定义的右区（不自动推断真人的解剖左右）。
- `shift` 在输入资产上只计算一次：头发包围盒 XY 中心及 bust 最低 Z。剪烫后不重算。保存在 `rod_state.npz/shift_m`。
- 方案中的位置和长度以毫米表示，角度为度，时间为秒；NPZ 和材料文件使用 SI 单位。
- 默认四分区由**原始发根**绕 scalp 包围盒中心的方位角确定：右区 `[-45,45)`、后区 `[45,135)`、左区 `[135,225)`、前区 `[225,315)`。没有 scalp 时回退到 bust，并仍输出最近网格顶点距离。
- `selection` 可组合 `regions`、`strand_ids`、`root_height_mm:[lo,hi]`、`azimuth_deg:[start,end]`，组合关系为交集。方位角区间为半开区间，可跨 360°；整圈跨度表示全选。空选择合法且产生零改动报告。
- ID 始终是输入 `.hair` 中的原始索引，保留单点和空曲线的槽位，不重新编号。选择不会随烫后发梢位置变化。

鼻尖高度是从 bust 顶部 25 cm 内的最前方顶点估计的启发式参考。精确方案请使用显式工作坐标引导平面。提拉使用最近 scalp 顶点的面积加权外法向，并非精确的发根法向；交接包提供距离诊断供筛查。

## 4. 剪发模型

方案的 `operations` 按数组顺序执行，最多 32 次，不会让剪掉的材料重新生长。完整机器约束见 `hair_ops/plan.schema.json`；未知字段、非有限数值、不合法单位、重复操作 ID 都会被拒绝。

| `type` | 几何行为 |
| --- | --- |
| `cut_plane` | 在当前姿态求发根向发梢的第一次正侧→负侧平面交点，保留其前缀。可设 `height_below_nose_mm` 和 `slope`，或显式 `guide:{type:"plane",point_mm:[x,y,z],normal:[nx,ny,nz]}`。`pose:"rest_preview"` 可显式在静止预览上求交，默认 `current`。 |
| `cut_lifted` | 理想化地把每根发丝拉直，在发根处按提拉和偏移方向发出射线，求射线与引导平面的交点距离，再转换为保留弧长。平行、反向或够不到的发丝保持不变。 |
| `cut_lifted` + `guide.type:"stationary"` | 把发丝梳向一个固定工作空间点，保留长度为发根到该点的距离。此时方向由点决定，不再接受独立提拉和偏移参数。 |
| `cut_length` | 按 `length_mm` 或原始 ID 长度图截断。长度图 NPZ 必须恰有 `strand_ids`（一维整数）和 `keep_length_m`（同形、有限正数），覆盖每根选中的发丝。相对路径以方案文件所在目录为准。 |
| `thin` | 按 `probability` 和 `keep_fraction_range:[lo,hi]` 随机缩短部分发丝；随机数由原始 ID 与 `seed` 决定，和选择顺序无关。这是长度扰动近似，没有模拟牙剪的刀齿和局部密度。 |

提拉角约定：`0°` 为重力在头皮切平面中的下垂方向，`90°` 为头皮外法向，`180°` 为反向上梳；`overdirection_deg` 在头皮切平面内旋转下垂方向。头顶退化方向选取稳定的坐标轴投影。

`min_keep_length_mm` 默认 20 mm；当目标长度小于这个保护值时，整根保持原样，并计入 `protected`，不会强制剪到保护值。`jitter_mm` 是确定性的长度/剪切平面扰动，`seed` 默认 7。

当前姿态与静止姿态采用同一个材料截断比例。提拉只用于算长度，结果不会永久保持提拉姿态；切后受力下落和回弹留给 B。一次长度图可以表示剪发结果，实际理发手法的先后顺序仍由完整操作数组表达。当前没有逐分区自动生成移动引导线；可以显式安排多个分区与引导操作，或直接提供长度图。

## 5. 烫发模型

`perm` 修改的是静止形状，不是把当前姿态强行拽成卷杠形状。输入重建暂作为静止形状代理，尚未从含重力的观察形状中反解无载荷状态。

卷杠直径 `D`、螺距 `p` 对应圆柱螺旋中心线：

```text
R = D / 2
b = p / (2π)
κ_rod = R / (R² + b²)
τ_rod = handedness × b / (R² + b²)
```

计算前均转换为米。平卷 `wrap:"planar"` 必须为零螺距；螺旋 `wrap:"spiral"` 使用 `pitch_mm`，`handedness` 为 `1` 或 `-1`。这是中心线模型，没有药液扩散、发束厚度导致的半径差或真实绕杠接触。

有效定型程度：

```text
a = max_setting × (1 - exp(-time_s / tau_set_s))
    × exp(-washes / wash_decay_cycles) × (1 - springback_fraction)
```

默认 `tau_set_s=600`、`max_setting=0.85`、`wash_decay_cycles=20`、`springback_fraction=0`，**全部是演示假设**。经验回弹损失与材料刚度不能由当前数据分别识别；从发片曲率拟合的 `max_setting` 已包含净保持率，使用这种标定时应保持额外经验回弹损失为零，避免重复计算。

静止形状采用沿曲线平行运输的局部坐标架，把原始转动增量按有效定型程度插值到卷杠的曲率/几何扭率增量，再以原有线段长度积分单位切向量。入口以平滑过渡混合，第一条线段保持不变。未经处理的尾部做整体刚性搬移，保持其自身形状与长度。对于已有卷曲，有限转动混合只是几何近似；标量曲率拟合最适合初始方向一致的发片，不能由拟合误差直接推断整顶头发的预测误差。

支持三种互斥的作用区间：`zone:{from_tip_mm:70}`、`zone:{start_fraction:0.6,end_fraction:1}`、`zone:{start_mm:100,end_mm:170}`。`root_protect_mm` 默认 20 mm；`direction` 为 `inward` 或 `outward`。区间不足两个采样步长时保持原样，计入 `too_short`。零时间或零定型程度严格不重采样、不改变输入。

连续的多个 `perm` 被视为多次独立处理，后一次从前一次静止几何继续编辑；它不等同于一次处理中累计计时，也没有模拟化学损伤历史。

采样保留所有原始折线顶点，只在作用区间加点，默认上限 2 mm，同时限制目标每步转角。单根最多 65,535 点、总共最多 5,000 万点，超出时明确失败，避免悄悄降采样损坏材料长度。可通过缩小选择或增大 `step_mm` 控制资源，曲率要求仍会限制有效步长。

弯曲定义参考 [Discrete Elastic Rods 作者项目页](https://www.cs.columbia.edu/cg/rods/index.html) 的离散曲率及平行运输思路。这里实现的是操作几何，不是该论文的完整力学求解器；输出的几何扭率也不是已经识别的材料扭转。

## 6. 输出协议与 B / D 交接

每次执行生成独立目录：

| 文件 | 内容 |
| --- | --- |
| `plan.json` | 本次实际执行的完整方案 |
| `current.hair` | 剪后当前姿态，烫发时只增加必要采样点；原 MonoHair 坐标、米 |
| `rest.hair` | 剪烫后的静止几何，与 current 拥有完全相同的拓扑；原坐标、米 |
| `rod_state.npz` | 工作坐标下的仿真交接文件，字段如下 |
| `material.json` | 半径、杨氏模量、密度和来源。默认 35 μm、3 GPa、1300 kg/m³，为假设值 |
| `length_map.npz` | 每根原始 ID 的原长度、最终长度及固定分区标签；供 D 比较目标与结果 |
| `step_XX.npz` | 该步后的每根保留长度与改动 ID，保留操作顺序 |
| `preview.json` / `preview.bin` | 固定 ID 的各步当前/静止几何与 bust，供网页及 Blender 显示 |
| `manifest.json` | 输入和输出 SHA-256、时间、操作统计、参数来源、成功/失败状态 |
| `verification.json` | 独立文件检查结果及误差，不能解释为实物准确度 |
| `comparison.png` | `--render` 可选生成的多步对比图，不属于核心文件校验清单 |

`rod_state.npz` 字段：

| 字段 | 形状与含义 |
| --- | --- |
| `positions_m`, `rest_positions_m` | `[P,3] float32`，当前/静止位置，Z 向上，米 |
| `offsets` | `[S+1] int64`，第 i 根为 `[offsets[i]:offsets[i+1]]`，保留空槽 |
| `strand_ids` | `[S] int64`，恒等于 `0..S-1` |
| `material_s_m` | `[P] float64`，输入原始发丝上的弧长坐标，发根为 0，单调且不能超过原长 |
| `rest_edge_lengths_m` | `[P] float32`，点 i 到 i+1 的静止边长；每根最后一点和空槽边界为 0，不连接两根发丝 |
| `rest_curvature_m_inv` | `[P] float32`，离散曲率二项式向量的模长除以对偶边长 |
| `rest_geometric_torsion_m_inv` | `[P] float32`，相邻弯曲平面的几何扭率；不是材料扭转 |
| `curvature_valid`, `torsion_valid` | `[P] bool`，对应定义有效的点。端点、重复点、反向奇点或直线上的不定扭率由掩码标出；旧的初次生成包可能只有扭率掩码 |
| `root_normals` | `[S,3] float32`，估计头皮法向 |
| `root_distance_to_mesh_vertex_m` | `[S] float32`，发根与最近网格顶点的距离诊断，不是精确表面距离 |
| `region_labels` | `[S] int8`，0 右 / 1 后 / 2 左 / 3 前 / -1 空发丝 |
| `shift_m` | `[3] float64`，固定工作坐标平移 |
| `bust_v`, `bust_f` | 工作坐标的头部碰撞网格，顶点 float32、面索引 uint32 |

B 的读取示例为 `examples/operations/read_bundle.py`，只依赖 NumPy，不导入 C 的内部模块。B 应当以 `positions_m` 初始化、以 `rest_positions_m` 建立本构/弯曲参考，并保留材料边长与发根约束。把静止参考重新设成 current 会丢失烫发操作。现有 Warp demo 的 builder 还没有接入这一新协议，不能直接把 NPZ 当作旧模型文件使用。

D 可以生成同一 schema 的方案，通过 CLI 或 `hair_ops.apply_plan(...)` 调用，也可用 `cut_length` 接入原始 ID 长度图。C 返回每步的命中、保护、不可达和改动统计。优化时，明确区分几何预览目标与 B 返回的松弛结果。B 的碰撞/材料求解不在 C 内重复实现。

## 7. 无实验数据时的标定工具

```bash
python -m hair_ops calibration-template runs/my_measurements.csv
python -m hair_ops calibrate runs/my_measurements.csv \
  --data-source experiment --out runs/my_calibration.json
```

模板只有表头，不伪造测量结果：

```csv
rod_diameter_mm,pitch_mm,time_s,washes,initial_curvature_m_inv,measured_curvature_m_inv
```

每份 CSV 对应同一发质、同一处理配方与一致的测量条件。测量对象最好为可追踪的单根/小发束，在相同无载荷或明确载荷条件下量初始与拆杠后曲率；卷曲近似圆时曲率为半径倒数，半径应先换成米。至少需要 4 条记录和 3 个不同的正处理时间。若要拟合洗后衰减，需要同一处理时间下不同洗涤次数的重叠测量。没有这类数据时不会宣称衰减已被识别。

工具用有界稳健最小二乘拟合净曲率保持模型，输出拟合误差、参数边界提示、Jacobian 条件数、数据哈希和 `data_source`。`synthetic` 是算法验证；`unverified` 是未确认来源；只有实际测量才能选 `experiment`。训练残差不代表独立验证准确度。需要另留未参与拟合的发片检验泛化，也需要整顶头发的预测/实际对比。

方案中添加 `calibration_file` 可加载拟合结果；同名显式参数会覆盖标定值。相对路径以方案目录为准。没有数据时，保留演示参数即可使用全部剪烫功能。

## 8. Blender 场景

```bash
# Linux / Windows 将命令换成自己的 Blender 可执行文件
/Applications/Blender.app/Contents/MacOS/Blender --background \
  --python hair_ops/blender_export.py -- \
  --bundle runs/operations/my_cut_perm \
  --out runs/operations/my_comparison.blend \
  --render runs/operations/my_comparison.png
```

两列使用同一批原始发丝 ID，文件里保留抽样 ID、姿态类型和未求解物理的说明。默认显示最多 2,000 根；它是预览场景，完整计算结果在 `.hair` 和 NPZ 中。导出和渲染在 Blender 5.2.3 LTS 上验证过，CPU Cycles 运行，不依赖本机 CUDA。该颜色仅供显示，并没有还原真实发色/光泽。

## 9. 验证与当前边界

```bash
python -m pytest tests/operations -q
python -m pytest tests -q
node --test tests/operations/process.test.mjs
```

验证覆盖圆/螺旋解析曲率、旋向、离散材料等长、零定型恒等、平面/提拉/固定引导剪切、连续剪烫、分区隔离、最短保护、原始 ID、输入保护、文件改动检测、合成参数恢复、网页接口和路径范围。独立 verifier 对照原始材料坐标检查当前曲线前缀和发根，并复核当前/静止对应边长、长度图及源网格哈希。

2026-10-25 本机验证共 **448 项 Python 测试通过**，其中 C 模块 56 项；另有 **7 项动画测试通过**，覆盖剪切时刻、确定性回拖、未选发丝保持原样、卷杠圆柱半径、完整过程与最终抽样几何一致等。初版完整资产记录见 `docs/operations/validation.json`。另验证了 wheel 打包后在仓库外读取 schema 与本地网页资源。新增 GitHub Actions 运行不依赖原始资产的 C 测试和动画测试；远程 CI 尚未执行。

初次完整资产实测：长卷发 173,205 根，剪短 52,253 根、烫发作用 126,177 根；短卷发 143,516 根，剪短 1,589 根、烫发作用 88,109 根。首次记录的核心执行耗时约 76 / 36 秒（不含加载前准备、额外独立校验与绘图，受机器和参数影响）。这证明全量资产流程可运行，不证明真实剪烫误差。

仍需由真实实验/B 模块解决的事项：无载荷初始化与刚度识别；整顶发丝接触、摩擦、蓬松度；绕杠接触和发束作用差异；不同发质/处理条件下的净定型率；拆杠及剪后受力回弹；洗后长期演变。当前实现为这些工作提供操作、拟合和文件接口，不把几何演示当作已完成的实物预测。
