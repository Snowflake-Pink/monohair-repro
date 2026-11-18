# 课程大作业：快速面部重建模块

**无发接入版（2026-11-11）：[本人光头模型](outputs/me_video_bald/README.md)。** 使用 `outputs/me_video_bald/head.glb` 作为完整头部，`scalp.obj` / `scalp.glb` 作为独立生发区域。五官、双耳、颈部沿用本人扫描，头发外壳替换为估计头皮，供后续生成头发；头皮并非真实裸头皮测量。

**最新本人扫描（2026-11-10）：[三视频摄影测量结果](outputs/me_video_scan/README.md)。** 打开 `outputs/me_video_scan/viewer.html`，模型使用 `outputs/me_video_scan/head.glb`；完整压缩包为 `outputs/本人头部_三视频扫描.zip`。此版真实运行视频摄影测量，包含五官、双耳、后脑和头发表面，颈底为平面封口；头顶仍有拉伸。COLMAP 稀疏解算分裂后，最终网格改用 Apple RealityKit，来源和复跑命令见 `video_colmap/REPRODUCE.md`。下述单目脚本不等同于本次摄影测量流程。

已在当前 Apple M4 / 16 GB Mac 实际跑通。无需本地复现 MonoHair，无需 CUDA、训练、付费 API 或额外账号。所有操作与原 MonoHair 仓库隔离。

**旧版模板补全头部：`outputs/me_complete_head_final/full_head.glb`**，或同目录的 `full_head.obj + full_head.mtl + full_head_texture.png`。它将本人稠密面部接入完整头壳，包含耳朵、后脑和颈部；网页默认展示这个完整模型。头壳和不可见区域仍含模板先验，不能冒充完整真人扫描。

重新构建完整头部：`python build_complete_head.py --base outputs/me_nose_clean --output outputs/my_new_complete_head`。基础单目入口 `run.py` 仍导出独立 `face.obj` 和模板参考 `head_proxy.obj`；完成面部纹理修正后再用上述命令整合。

## 立即查看和运行

1. 查看 `outputs/demo/overview.png`，或用浏览器打开 `outputs/demo/viewer.html`。网页可以离线旋转、缩放、切换人脸/头部/头皮和白模。
2. macOS 双击 **运行公开样例.command**，重新运行官方公开样例。
3. 之后双击 **重建我的照片或视频.command**，选择 JPG/PNG 照片或 MP4/MOV 视频。输出到新的时间戳文件夹，不覆盖前一次结果。

其他系统或终端中：

```bash
cd face_reconstruction
python3 setup.py
# macOS / Linux
.venv/bin/python run.py --input examples/sample.jpg --output outputs/my_face
# Windows 使用 .venv\Scripts\python.exe 替换 .venv/bin/python
```

第一次换电脑需要安装 Python 3.10–3.13 及 requirements.txt 中的依赖。当前电脑已配置好环境和模型。`setup.py` 优先复用系统已有库；缺少依赖时才安装。模型已随包提供，已有文件均通过哈希校验时不会发起下载。后续代码验证以本机 Python 3.13 为准。

本人素材的命令：

```bash
.venv/bin/python run.py --input "/你的路径/正面照片.jpg" --output outputs/me
.venv/bin/python run.py --input "/你的路径/绕头视频.mp4" --output outputs/me_video --max-frames 24
```

输出目录已有结果时程序拒绝覆盖；确实需要替换时加 `--overwrite`。多人照片默认选择最大的人脸，可用 `--face-index 1` 选择第二大人脸。

## 方法与任务边界

采用 **3DDFA_V2 官方预训练 MobileNet 1.0 + BFM**：FaceBoxes 检测 → 两次裁剪推理 → 40 维身份/10 维表情参数 → 38,365 顶点、76,073 三角面的人脸 → 去除拍摄姿态 → 照片纹理投影。对可由对侧观测近似的背向表面采用镜像纹理补全，比例记在 manifest 中；这仍不是不可见区域的真实观测。

这是“使用预训练模型估计已有 3D 形状空间”，不重新训练网络，也不要求逐个顶点人工建模。视频输入先抽样，根据姿态、清晰度和人脸占比选择一帧，再做单图重建；**没有进行多视角融合或 COLMAP 重建**。

基础 `head_proxy.obj` 使用已随包复制的 MonoHair `head_template.obj`，通过近似语义锚点做相似对齐，并保护头皮。它本身仍是均匀肤色的几何参考。新增 `build_complete_head.py` 会移除模板正面、接入本人稠密面部、连接边界并局部平滑，再封口并烘焙统一纹理，导出闭合、单连通的 `full_head.obj` 与可直接使用的 GLB。后脑、耳朵、头皮和颈部仍为模板补全，边界肤色经过平滑处理，当前没有真实发丝。

该方案适合作为课程人脸重建与发型展示模块。若老师明确要求 FLAME/SMPL-X 参数拟合或真实多视角头部扫描，这一版本不满足该额外要求，需切换更重的路线。

## 输出文件

| 文件 | 用途 |
|---|---|
| `face.obj` / `face.mtl` / `face_texture.png` | 主要带纹理人脸，三个文件需一起交接 |
| `face.ply` | 带顶点颜色的人脸，可用 MeshLab/CloudCompare 等查看 |
| `face_neutral.obj` | 表情系数置零的白模，保留身份系数，不附原照片纹理 |
| `head_proxy.obj` / `head.mtl` / `head_texture.png` | 低分辨率完整头部模板参考，均匀肤色，不是高精度个性化头套 |
| `scalp.obj` | 独立头皮，坐标与人脸/头部一致，供发根和位置参考 |
| `landmarks.json` | 68 点及眼睛、鼻尖、下巴、嘴角语义锚点 |
| `parameters.npz` | 3DMM 参数、裁剪框、原始模板与当前脸部之间的变换 |
| `source_frame.png` | 实际参与重建的照片/所选视频帧，已处理照片 EXIF 朝向 |
| `manifest.json` | 来源、坐标、假设、限制、文件校验值及本机实测时间 |
| `overview.png` / `previews/` | 输入、关键点、白模、三视角和模板补全的效果图 |
| `viewer.html` | 无外部依赖的离线 WebGL2 模型预览 |

## 交给头发组员：坐标与接口

输出统一为右手系：X 指向输入图像右侧，Y 向上，Z 指向脸前方。左右命名指图像左右，不能直接当作被摄者解剖学左右。

原点位于两个模型眼中心的中点，单位为米。默认将模型眼中心距离归一化到 **63 mm**，只是展示比例，**不是从照片测出的真实尺寸**。`--eye-distance-mm` 可改变归一化比例。没有已知尺寸/相机标定时，不能声称毫米级重建准确率。

**先向组员索取同一案例的头发资产及头部/坐标信息。** 只有 `connected_strands.hair` 文件名相同，不代表与当前照片是同一人或同一坐标系。作者 `big_wavy1` 是人台假发，不能把人台模板自动变成人脸重建真值。

有同名语义锚点时，执行：

```bash
.venv/bin/python align.py --source outputs/my_face \
  --target-landmarks target_landmarks.json --output outputs/my_face_aligned
```

目标 JSON 与 `landmarks.json` 的 `anchors` 格式相同，`unit` 必须为 `meter` 或 `millimeter`。至少需要三个不共线的同名点，推荐两眼、鼻尖、下巴共四点。点应来自组员头部/对应资产坐标，不能把照片像素直接填作 3D 坐标。

只想先放回 MonoHair 原始头部模板的位置，执行：

```bash
.venv/bin/python align.py --source outputs/my_face \
  --init-monohair-template --output outputs/template_initialization
# 如组员明确使用 MonoHair 的变换后 bust 坐标，再附加：
# --model-tsfm "/对应案例/ours/Voxel_hair/model_tsfm.dat"
```

这仅是**模板位置初始化**。`model_tsfm.dat` 按 MonoHair 的 float32 转置存储与 `[0.006, -1.644, 0.010]` 原点偏移约定读取；不能默认原始发丝、体素发丝和变换后的 bust 使用相同坐标。`alignment.json` 明确记录变换和状态；必须将头发与脸导入 Blender 做正面、侧面、顶部目视检查，才能认定集成完成。误差数值仅是锚点配准残差，不是重建精度。

Blender 导入时，使用 Wavefront OBJ，来源轴设置 **Forward: -Z、Up: Y**，保持 1 单位 = 1 米。导入后在 Material Preview 查看纹理。当前电脑没有安装 Blender，本次没有宣称已完成 Blender 的人工导入验收；OBJ 已经过独立回读与正面法线检查。

## 验证与限制

运行 `python -m unittest discover -s tests -v`。测试覆盖相似配准、退化锚点、MonoHair 转置和偏移、UV 接缝/方向、稠密纹理采样、遮挡纹理镜像、真实图片推理、正面法线、空图拒绝、模板头皮保护、完整 CLI 导出，以及视频选清晰帧。视频测试使用公开照片制作的清晰/模糊短片，验证读写和选帧；不证明真人动态视频的重建精度。

最好选正面、均匀光照、无遮挡、自然表情、脸宽至少 250 像素的照片。眼镜、刘海、胡须、妆容和原图光照会进入纹理；侧脸不可见区域没有真实信息；张嘴/牙齿区域的几何只是模型近似。自拍镜像不影响流程，但要与组员约定同一左右方向。iPhone HEIC 请先导出 JPG。

没有 3D 真值，因此本项目没有测得 Chamfer、毫米级精度或发根贴合率。课程方案中组员先前的 1.8/1.6 mm 结果不适用于本模块。

来源、授权、引用见 `THIRD_PARTY.md`。课程报告可直接使用的说明见 `课程报告_面部模块.md`；用户必须亲自提供的内容见 `你需要做的事.md`。

## 本人照片结果（2026-11-09）

这次本机照片的推荐结果为 `outputs/me_textured/`；初始单图版保留在 `outputs/me/`。使用 IMG_2947.png 估计固定脸形，IMG_2948.png 与 IMG_2950.png 通过 BFM 顶点对应补左右脸纹理。两张接近纯侧面的照片未参与融合。这是多照片纹理补充，不是多视角几何重建。

复现命令（先保留已有结果或改用新输出目录）：

```bash
.venv/bin/python texture_views.py --base outputs/me \
  --photos ../IMG_2947.png ../IMG_2948.png ../IMG_2950.png \
  --output outputs/me_textured_new
```

此命令使用同一人物的照片，第一张必须对应 base 重建；采用官方 BFM UV 布局导出独立纹理图集。默认 run.py 的单图流程不受影响。
