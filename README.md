# MonoHair 复现 + 剪发 / 物理 demo

**答辩现场演示：[工作台演示模式](docs/演示模式_使用说明.md)**。在工作台里选头发方案或内置样例，选手动剪或自动步骤，步骤之间可以前进、后退、任意跳转；打开 `workbench.html?demo=1` 即可开始。

**规划、成片与 Agent 的进度总览：[docs/进度总览_规划成片剪烫Agent.md](docs/进度总览_规划成片剪烫Agent.md)**。自动剪发规划器、发廊流程的过程成片、头发与头部组合、以另一份重建为目标的剪烫规划、通过 Claude Code 让模型逐步规划的 Agent 环境，以及[论文初稿](docs/paper/README.md)。

**照片头模接入**：通过[独立资产适配器](docs/face-head-adapter.md)将完整头部、头皮与照片纹理接到现有 DIY 工作台；个人资产保留在仓库外，剪烫染操作和上游 MonoHair 保持原流程。

**剪 → 烫 → 染已合成一套方案和连续回放**：模型上方显示整套步骤，可追加操作、保存后重放剪刀、卷杠与染发刷三个过程。

**DIY 新增画笔染发**：点击模型上方“染发调色盘”，沿用画笔选区，支持常用发色、自定义颜色、强度、即时试色和多色挑染；颜色随预览、完整结果与方案保存。见 [DIY 使用指南](DIY剪烫_使用指南.md)。

**自主 DIY v0.5：[DIY 剪烫使用指南](DIY剪烫_使用指南.md)**。新增局部发束画笔，可添加、减去和保存选区，并实际作用于完整剪烫；保留原始模型查看、参考剪线、多步编排、动画、完整验收与方案保存。Windows 双击 `启动剪烫DIY.cmd`；其他环境运行 `python -m hair_ops serve --root . --port 8770 --open`。[局部画笔说明与真实成果](docs/diy/局部画笔_v05.md)，[后续推进计划](下一阶段_DIY工作台推进计划.md)。

**方向 C 已新增：[剪烫操作模型：使用与交接](C_剪烫操作模型_使用与交接.md)**。独立 `hair_ops` 包支持分区、提拉/偏移/引导剪发、长度图、打薄、平卷/螺旋卷杠、时间与洗后衰减模型。v0.2 网页执行后自动播放剪刀逐束剪切、发尾落下、卷杠缠绕和拆杠，提供发束特写、暂停和时间线回拖；另有 CLI、标定 CSV 工具和 B / D 文件交接。安装后运行 `python -m hair_ops serve --open`。工具过程为展示动画，最终烫发结果为静止形状预览；默认参数尚未实验标定，受力松弛由物理方向接续。

**组员接手先看：[组员交接总览](交接说明_Agent剪发成果与接手指南.md)**，包含已完成内容、新电脑准备、演示顺序和后续分工。

本地 [交互剪发 Demo](交互Demo_使用指南.md) 已整合已有方案：旋转三维模型、任选两版同步对比、拖动剪发时间线、自由调参并实际剪发、回看模拟流程及导出结果。双击 [启动交互Demo.cmd](启动交互Demo.cmd) 即可打开。

已新增 [分区剪发与过程动画](分区剪发_效果与复现.md)：本轮只修剪后区，保留其他区域，提供 12 秒视频、GIF 和可直接播放的 Blender 场景；原全头柔和剪发模式继续保留。

不接模型的流程演示见 [模拟 Agent 剪发：需求、流程与成果](模拟Agent剪发_需求流程与成果.md)：助手先设计前长后短的柔化剪发需求，再实际执行检查、试剪、反馈调整和交付。

本地 Agent 剪发部分的最新准备、离线实验和复现命令见 [Astra 出手前：准备成果与下一步](Astra出手前_准备成果与下一步.md)；[Blender 查看指南](Blender查看原始头发.md) 提供可直接打开的前后场景。该部分使用静态几何剪发，本轮没有调用 Astra。

在 [MonoHair](https://github.com/KeyuWu-CS/MonoHair)（CVPR 2024）作者提供的两个假发样例 `big_wavy1`、`short_curly1` 上复现发丝重建，并在重建结果上做了两个下游 demo：

- **剪发 demo**：在 Blender 5.2 里用剪刀绕头一圈，剪成波波头，剪下的发尾落下。
- **物理 demo**：把每根发丝当作弹性杆做 XPBD 仿真（NVIDIA Warp），演示转头、剪发、回弹和甩动。

| case | 发丝数 | 与作者结果的 Chamfer 距离 | 5 mm 内的点（我们→作者 / 作者→我们） | 总耗时（1×H100） |
|---|---|---|---|---|
| big_wavy1 | 173,205 | 1.82 mm | 97.5% / 97.9% | 约 2.7 h |
| short_curly1 | 143,516 | 1.62 mm | 98.7% / 99.0% | 约 2.1 h |

作为参照，作者自己发布的两版 big_wavy1 结果（full 与 full1）之间相差 2.40 mm。

## 仓库结构

```
third_party/MonoHair/   上游代码，git 子模块，固定在 38c3bce，没有任何改动
scripts/                我们写的全部脚本（同目录下互相 import，所以没有再分子目录）
```

克隆时带上子模块。上游仓库自带约 270 MB 的 DeepMVSHair 权重：

```bash
git clone --recursive https://github.com/Snowflake-Pink/monohair-repro.git
```

| 脚本 | 作用 |
|---|---|
| `monohair_build_env.sh` | 在 AFS 上建运行环境：py3.10 venv，torch 2.4.1+cu121，Mesa EGL（moderngl 无头渲染用） |
| `od_fetch.sh` / `od_fetch_pod.sh` | 匿名下载作者 OneDrive 上的样例数据（支持断点续传），后者在容器里运行 |
| `monohair_unpack.sh CASE` | 解压作者的 Full 数据，并把会被重新生成的中间结果移开，保证不会误用作者的结果 |
| `monohair_acp.sh` | ACP 作业：依次跑 PMVO → infer_inner → HairGrow |
| `monohair_finish.sh` | ACP 作业模板（把 `CASE_NAME` 换成 case 名）：融合那一遍 PMVO 和 HairGrow 会停在交互式的 `override? (y/n)`，这里用管道自动回答 `y` |
| `monohair_viz.py` / `monohair_post.sh` | 渲染转台图，计算与作者结果的对比指标，导出网页查看器数据 |
| `monohair_baseline.py` | 作者两版结果之间的差异，作为对比基线 |
| `pmvo_chunk_bench.py` | PMVO 分块大小的速度测试，并检查结果与分块大小无关 |
| `haircut_prep.py` | 剪发 demo 的预计算：重采样到 2.5 mm、确定剪线、计算剪下发尾的下落轨迹 |
| `haircut_render.py` / `haircut_render_job.sh` / `haircut_encode.sh` | Blender 5.2 Cycles 渲染，作业模板中的 `RANGE_TAG`/`FRAMES` 换成帧段，编码成视频 |
| `hairsim.py` | XPBD 发丝仿真核心（Warp kernel）：不可伸长约束、形状匹配弯曲、发根固定、碰撞、摩擦、剪断 |
| `hair_physics.py` | 物理流程的命令行入口：`cantilever`、`build`、`support`、`tune`、`demo` 等 |
| `physics_render.py` / `physics_render_job.sh` / `physics_encode.sh` | 物理 demo 的渲染与编码 |

## 数据与权重（Hugging Face，私有）

全部放在 [`PincoLi/monohair-repro`](https://huggingface.co/PincoLi/monohair-repro) 一个仓库里。这是**个人私有仓库**：其中的 `personal_licensed/` 存有 SMPL-X、PIXIE、DELTA 等禁止再分发的模型文件，仅供本人使用，不要共享、加协作者或转到组织下。

| 目录 | 内容 |
|---|---|
| `weights/DeepMVSHair/` | DeepMVSHair 预训练权重，与上游仓库里的文件完全相同，方便在访问不了 GitHub 的环境里下载 |
| `reconstructions/` | 两个重建结果（`.hair`），以及同一坐标系下的头肩网格、头皮网格、相机参数和对比指标 |
| `derived/big_wavy1/` | 剪发和物理 demo 的派生数据：剪发 npz、物理模型、刚度标定，以及物理 demo 的 3 个关键帧 |
| `videos/` | 两个 demo 的 1080p 视频 |

```bash
hf auth login
hf download PincoLi/monohair-repro --local-dir monohair-repro-hf
hf download PincoLi/monohair-repro --include "reconstructions/*" --local-dir monohair-repro-hf   # 只下一部分
```

文件格式和坐标系见 Hugging Face 仓库里的 README。

## 运行环境

所有脚本都是在 SenseCore 上运行的。路径按 AFS 布局写死，换到别的机器需要改这些路径：

| 路径 | 内容 |
|---|---|
| `/data/src/MonoHair` | 上游代码（即本仓库的子模块） |
| `/data/src/monohair_scripts` | 本仓库的 `scripts/` |
| `/data/datasets/monohair/{full_zips,cases,report,haircut,physics}` | 数据与结果 |
| `/data/envs/monohair` | Python 环境：torch 2.4.1+cu121、numpy 1.23.5、open3d 0.18、moderngl 5.10、warp-lang 1.18 |
| `/data/envs/monohair-debs`、`/data/envs/blender-debs` | 离线安装用的系统库 .deb |
| `/data/tools/blender/blender-5.2.2-linux-x64.tar.xz` | Blender 5.2.2 LTS |

几点经验：
- Cycles 的 OptiX 后端在这些容器里报错（7804），要用 CUDA 后端。
- 512 spp 时每帧约 43 s，其中一半左右是 CPU 重建 BVH 的固定开销。
- 作业都按"可重复执行"来写（用哨兵文件跳过已完成的步骤），因为平台偶尔会把同一个作业跑两次，闲时作业也可能被抢占。

## 复现步骤

```bash
# 1. 下载作者 OneDrive 上 Full 文件夹里的 zip（ITEM_ID 可以从分享链接的文件列表 API 里查到，见脚本开头）
bash scripts/od_fetch_pod.sh /data/datasets/monohair/full_zips ITEM_ID:big_wavy1.zip ITEM_ID:short_curly1.zip
# 2. 解压并清理
bash scripts/monohair_unpack.sh big_wavy1
# 3. 重建：PMVO（约 75–99 分钟）→ infer_inner（约 25 分钟）→ HairGrow（约 32–42 分钟，主要用 CPU）
acp-sbatch scripts/monohair_acp.sh                # CASES="big_wavy1 short_curly1"
acp-sbatch scripts/monohair_finish.sh             # 先把 CASE_NAME 换成 case 名
# 4. 对比与可视化
bash scripts/monohair_post.sh
```

结果在 `cases/<case>/output/10-16/full/connected_strands.hair`。

## 剪发 demo

```bash
python scripts/haircut_prep.py STRANDS.hair BUST.obj big_wavy1_haircut.npz
# 4 个作业各渲染 75 帧，把模板中的 RANGE_TAG/FRAMES 换成 1-75、76-150 等
acp-sbatch scripts/haircut_render_job.sh
bash scripts/haircut_encode.sh
```

## 物理 demo

```bash
python scripts/hair_physics.py cantilever                        # 用悬臂梁理论标定弯曲柔度，结果写到 physics/cantilever.json
python scripts/hair_physics.py build CASE_DIR big_wavy1_model.npz  # 发丝 → 5 mm 间距的弹性杆
python scripts/hair_physics.py support big_wavy1_model.npz support_scan.json   # 扫描发根支撑强度
python scripts/hair_physics.py demo big_wavy1_model.npz OUT_DIR 3e-3 300       # 静置、转头、剪发、回弹，共 300 帧
acp-sbatch scripts/physics_render_job.sh      # 同样分 4 段
bash scripts/physics_encode.sh
```

主要物理参数：
- 头发：直径 70 µm，密度 1.3 g/cm³，E = 3 GPa；
- 每帧 40 个子步，每个子步 4 次 Gauss-Seidel 迭代；
- 发根支撑 3e-3 N/m，5 cm 衰减，发梢处为 0；
- 摩擦系数 0.5，速度上限 2.5 m/s。

结果：
- 静置后与重建形状平均相差 11.7 mm（中位数 2.6 mm）；
- 剪后回弹平均 4.7 mm；
- 长发（≥25 cm）甩动幅度中位数约 2 cm。

## 许可与第三方文件

- MonoHair 代码、DeepMVSHair 权重和作者的样例数据都是 **CC BY-NC 4.0**：只能非商业使用，并需要注明出处。本仓库和 HF 仓库里由它们派生的结果同样遵守这一许可。
- SMPL-X、FLAME、PIXIE、DELTA 的模型文件（`SMPLX_NEUTRAL_2020.npz`、`FLAME_albedo_from_BFM.npz`、PIXIE 的 `utilities.zip` 等），它们备份在huggingface仓库。重建自己的头发时需要这些文件，如需自己下载，每个人要自己去 [smpl-x.is.tue.mpg.de](https://smpl-x.is.tue.mpg.de) 和 [pixie.is.tue.mpg.de](https://pixie.is.tue.mpg.de) 注册下载，再按上游的 `fetch_data.sh` 放到 `assets/data/`。
- 上面的 SMPL-X 文件只有处理真人数据时才需要；作者的假发样例用的是固定的头模，不需要。
