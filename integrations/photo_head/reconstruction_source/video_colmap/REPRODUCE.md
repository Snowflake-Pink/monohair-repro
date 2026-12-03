# 三视频扫描复跑说明

数据目录：`/Users/may/Documents/Academic/3D/face_reconstruction/video_colmap`。

Python 环境：`/Users/may/Library/Caches/face-colmap-venv/bin/python`。已安装 pycolmap 4.2.1 CPU、trimesh、onnxruntime 等。依赖 MonoHair 子模块内的 BiSeNet 定义及缓存的 parsing / U2Net 权重。COLMAP 克隆源码没有被编译或修改。

在项目根目录 `/Users/may/Documents/Academic/3D` 执行。现有中间结果已经完整，通常只需最后的导出命令。重跑扫描输出请换一个新目录，以保留已有原始证据。

```bash
/Users/may/Library/Caches/face-colmap-venv/bin/python face_reconstruction/video_colmap/prepare_video.py extract
/Users/may/Library/Caches/face-colmap-venv/bin/python face_reconstruction/video_colmap/prepare_video.py segment
/Users/may/Library/Caches/face-colmap-venv/bin/python face_reconstruction/video_colmap/prepare_video.py filter

# 此视频集的分割筛除名单在 rejected_frames.json；全量分割记录为 masked_frames_all.json。
# 如果重新分割，需要把新的完整 masked_frames.json 保存为 masked_frames_all.json 后再 filter。

# 已实际执行的 COLMAP 稀疏重建，结果分裂，不是最终稠密模型。
/Users/may/Library/Caches/face-colmap-venv/bin/python face_reconstruction/video_colmap/run_colmap.py smoke
/Users/may/Library/Caches/face-colmap-venv/bin/python face_reconstruction/video_colmap/run_colmap.py full

# 原生摄影测量程序；需要支持 PhotogrammetrySession 的 Apple Silicon Mac。
xcrun swiftc -parse-as-library face_reconstruction/video_colmap/reconstruct_apple.swift -o /Users/may/Library/Caches/face-colmap-venv/reconstruct_apple
/Users/may/Library/Caches/face-colmap-venv/reconstruct_apple /Users/may/Documents/Academic/3D/face_reconstruction/video_colmap /Users/may/Documents/Academic/3D/face_reconstruction/video_colmap/apple_rerun

xcrun swiftc face_reconstruction/video_colmap/export_obj.swift -o /Users/may/Library/Caches/face-colmap-venv/export_obj
/Users/may/Library/Caches/face-colmap-venv/export_obj /Users/may/Documents/Academic/3D/face_reconstruction/video_colmap/apple_rerun/head.usdz /Users/may/Documents/Academic/3D/face_reconstruction/video_colmap/apple_rerun/head.obj

# 当前导出脚本固定读取已视觉检查的 apple_full/head.obj，裁切参数仅适用于该次坐标系。
# 新扫描坐标可能变化，不能直接套用原裁切高度。
/Users/may/Library/Caches/face-colmap-venv/bin/python face_reconstruction/video_colmap/export_scan.py
```

`frames.json` 记录截帧时间、原视频帧号、清晰度和文件 SHA256；`apple_full/sample_sources.json` 对应 native sample ID，`poses.json` 给出实际注册位姿。`apple_level` 是仅平视视频的完整对照结果，头顶视觉更差，未采用。

日志保存在 `logs/`。原生日志曾报告纹理引用警告，导出后的实际纹理文件及 OBJ/GLB 图像均已加载验证。第一次请求原生 OBJ 输出不受支持，失败日志保留；正式流程先生成 USDZ，再用 ModelIO 转换 OBJ。

此流程使用的上游：COLMAP / pycolmap 官方包、Apple RealityKit 与 ModelIO、MonoHair 中的 face-parsing.PyTorch 网络定义、公开 BiSeNet `79999_iter.pth` 和 U2Net 显著性权重。公开权重仅用于分割预处理；完整头部几何与照片贴图来自本人的视频摄影测量。
