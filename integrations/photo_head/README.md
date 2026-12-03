# 本人头部与长卷发交接包

**新增：三视频上传 → 实际重建过程可视化 → 审阅、调整并确认进入剪烫染工作台**，启动与配置见 [RECONSTRUCTION_WORKBENCH.md](RECONSTRUCTION_WORKBENCH.md)。下面“未修改工作台”的说明描述原交接包；新增流程仅扩展上传、后台任务和资产选择，沿用现有编辑器与算子。

**三位人物的最新版完整头部模型（2026-11-20）见 [latest_heads](latest_heads/README.md)**，包含 3073 双眼修复、3069 睁眼修复和 3065 眉毛/额头衔接修复。该目录提供独立分卷与一键还原，不替换下面的旧单人资产。

本目录包含实际3D资产、配准结果和配套脚本，通过原有 `asset.json` 接口接入工作台。个人分支基于 `codex/diy-workbench@375bec2`；未修改工作台、剪烫染算子或上游 MonoHair。

## 面部重建源码

完整过程源码见 [reconstruction_source](reconstruction_source/SOURCE_DELIVERY.md)：包含单图重建、多照片纹理、三视频扫描、光头修复、导出与测试。运行方式及扫描脚本所需的原案例中间数据见该目录的交付说明。

## 拉取和启动

模型以普通 Git 分卷压缩包保存在 `model_parts/`，每卷不超过45 MiB。在仓库根目录执行还原和文件校验：

```bash
python integrations/photo_head/restore_models.py
python -m pip install -r requirements-operations.txt
python integrations/photo_head/verify_payloads.py
python -m hair_ops.complete_hairstyle --root integrations/photo_head
python -m hair_ops serve --root integrations/photo_head --port 8772 --open
```

资产选择 `me_long_wavy_sample`，方案选择 `me_long_wavy_demo`（320mm 修剪和棕色染发）。所有资产路径相对于本目录；无需原作者电脑的绝对路径。

### 完整长卷发与逐根显示（2026-11-26）

还原上述模型分卷后，在仓库根目录运行：

```bash
python -m hair_ops.complete_hairstyle --root integrations/photo_head
python -m hair_ops serve --root integrations/photo_head --port 8772 --open
```

此命令从已交付的原始发型和旧适配结果重建完整发型，无需重新下载大文件。`big_wavy1` 为原始发型配套头模；`me_long_wavy_sample` 为人物头模。两者均显示全部 **173,205** 根曲线，发丝 ID 不抽样；每根曲线的显示节点最多 64 个，原始 `.hair` 文件保留全部节点。画布使用 2 倍像素分辨率、发丝方向光照与稳定色差，点击“发丝特写”可放大观察单根轮廓。

命令也会处理本机已安装的其他人物资产：准确保留已有 145,304 根贴合曲线，将原文件其余 27,901 根曲线片段按邻近发丝的形变迁移，输出 `assets/<asset-id>/full_big_wavy1.hair`，并统一开启全发丝预览。脸部、头皮和照片纹理不改动。旧文件保留，配置与迁移报告保存在 `runs/full_hair_upgrade/`；重复运行会复用已校验的完整文件。

个人重建任务与新增大模型仍按仓库现有规则保存在本机，不重复纳入 Git；其他电脑还原已有分卷后可重建已交付人物的完整头发，额外人物需要其本机原有头模与适配结果。新增片段不等同于新增真实发根，未宣称完成物理碰撞验收。

还原脚本先检查每卷和完整压缩包的 SHA-256，再检查各模型的 SHA-256，最后写入下表的路径。还原出的模型文件不重复纳入 Git。

## 已包含的模型

| 内容 | 路径 |
| --- | --- |
| 本人完整头部、皮肤纹理、独立头皮 | `outputs/me_anatomical_head/` |
| 适配后的完整长卷发 | `outputs/me_long_wavy/long_wavy_fitted.hair` |
| 发丝来源ID映射、发根绑定和变换 | `outputs/me_long_wavy/registration.npz` |
| 原始长发与配套头模/头皮 | `assets/team_hair/big_wavy1/` |
| 工作台可直接加载的相对路径声明 | `assets/me_long_wavy_sample/asset.json` |
| 配准初始化 | `assets/registration_seed.json` |
| 文件大小与 SHA-256 | `payload_manifest.json` |
| 压缩包分卷与 SHA-256 | `archive_parts.json`、`model_parts/` |
| 实际浏览器截图 | `evidence/` |

二进制与网格等交付数据共约330.5 MiB，包含原始和适配后的发丝。头部还提供 `head.glb` 方便在其他查看器打开。`.hair` 是 MonoHair 发丝曲线文件，头部和头皮为同坐标的米制/Y-up/+Z正面。

## 检查和复现

历史交付检查位于 `outputs/me_long_wavy/validation.json` 与 `workbench_validation.json`：

- 原始173,205根；按发根与配套头皮8mm阈值排除27,901根未贴合/疑似无根碎片，保留145,304根、10,252,980点。该过滤不是人工标注的无根碎片真值。
- 所有发根到本人估计头皮约0.15mm；独立抽查20,681个头部附近点，0个在封闭头模内部。不是穷举发丝线段碰撞证明。
- 全量剪发算子实际修改26,811根，染色算子修改145,304根；烫发检查选择64根适合的长发，64根实际修改并保持弧长。检查在内存中执行，本次没有保存完整动力学/rod-state操作包。
- 本人头部几何、UV、照片纹理和源文件保持不变；正、侧、后、俯视和工作台修剪/染色预览已查看。

可重新运行下列工具。模型读取的最低依赖仍是工作台依赖；下面的几何拟合和密集预览另需可选依赖：

```bash
python -m pip install -r integrations/photo_head/requirements.txt
python integrations/photo_head/video_colmap/install_team_long_hair.py
python integrations/photo_head/video_colmap/verify_team_long_hair.py
python integrations/photo_head/video_colmap/preview_team_long_hair.py
python -m http.server 8765 --bind 127.0.0.1 --directory integrations/photo_head
```

密集预览：http://127.0.0.1:8765/outputs/me_long_wavy/viewer.html （显示22,000根，生成文件不入库）。安装脚本仅在 `outputs/team_workbench/` 创建本机导入副本；上面的启动命令可直接使用已提交的相对路径声明。

需要从原始长发重新生成适配结果时：

```bash
python integrations/photo_head/video_colmap/transplant_team_hair.py > integrations/photo_head/outputs/me_long_wavy_fit.log 2>&1
```

此命令会重写本目录的适配发丝和检查报告；几何计算可能需要数分钟。它使用交付时记录的配准初始化，校验对应头模和假发的哈希，再进行发根贴合和穿插修正。只适用于本目录这一人头和 `big_wavy1`，换人需要重新配准。`finalize_team_hair_check.py` 可从保存的发丝继续独立检查。

## 来源与范围

长发来源：[PincoLi/monohair-repro](https://huggingface.co/PincoLi/monohair-repro)，revision `a401e37bb58f1455635038426fa31e7b511bdd44`，案例 `big_wavy1`。按来源标注 **CC BY-NC 4.0**；署名 PincoLi/monohair-repro / MonoHair big_wavy1 reconstruction。原始README与来源记录保存在资产目录中。

这是将真实假发重建样例移植到本人扫描面部和估计头壳上，**不是本人实际头发重建**。发色为显示设置，未重建发丝材质；未求解发丝之间的碰撞、重力和弹性。头发遮挡区域的头壳、发际线和尺度包含估计。文件哈希、局部接触检查及网页造型预览不等同于完整物理验收。
