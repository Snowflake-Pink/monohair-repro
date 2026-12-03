# 面部重建源码交付

本目录是实际开发源码的独立副本，不修改工作台模块。包含单图 3DDFA_V2 重建、多照片纹理、视频摄影测量、完整头部/光头修复、导出及测试。

## 单图流程

在本目录运行（Python 3.10–3.13）：

```bash
python3 setup.py
.venv/bin/python run.py --input /你的照片.jpg --output outputs/my_face
.venv/bin/python -m unittest discover -s tests -v
```

Windows 将 `.venv/bin/python` 替换为 `.venv\Scripts\python.exe`。`setup.py` 根据 `assets_manifest.json` 下载并校验上游权重、配置及公开样例；首次运行需要网络。模板头部及头皮校准数据已包含。许可及模型使用限制见 `THIRD_PARTY.md`。

## 实际三视频扫描及光头修复

过程脚本在 `video_colmap/`：`prepare_video.py` → `run_colmap.py`（稀疏对照）/ `reconstruct_apple.swift`（最终摄影测量）→ `export_obj.swift` → `export_scan.py` → 光头/解剖头壳处理脚本。

这些是当时扫描的实验脚本，并非任意输入的一键通用流水线。`video_colmap/REPRODUCE.md` 保留原始实验命令和本机路径；换电脑需要改成实际路径。`prepare_video.py` 读取自行准备的 `video_metadata.json`，格式为 `[{"source": "/视频完整路径.MOV", "duration": 30.0}]`，duration 单位为秒。分割还需要 MonoHair 子模块的 BiSeNet 定义、分割权重及脚本中声明的依赖；最终几何使用 Apple RealityKit，需支持 PhotogrammetrySession 的 Mac。COLMAP 稀疏结果分裂，不能将其称为最终稠密扫描结果。

裁切高度、头皮拟合参数和部分中间文件依赖原案例坐标，需要结合自己的数据检查；本次上传源码，不附原视频、抽帧图片、缓存、分割权重或扫描中间结果。原 README 中指向本目录 outputs 的历史效果图链接，需在本地保留的原项目中查看。

## 已完成模型与工作台

成品模型及资产配置位于上一级 `integrations/photo_head/`（不是本目录 outputs）。仓库根目录运行：

```bash
python integrations/photo_head/restore_models.py
```

工作台接入、成品验证和长发示例使用上一级 README 的命令。本目录保存重建过程源码，不能将单图模板补全与真实视频扫描的能力混为一谈。
