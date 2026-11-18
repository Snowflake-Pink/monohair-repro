# 来源、固定版本与引用

- **3DDFA_V2**：[官方仓库](https://github.com/cleardusk/3DDFA_V2)，固定提交 `1b6c67601abffc1e9f248b291708aef0e43b55ae`。使用官方 MobileNet、FaceBoxes 网络定义与预训练权重，复现官方裁剪、归一化和 3DMM 投影逻辑。代码许可见 `third_party/3DDFA_V2_LICENSE`（MIT）。网络定义保持上游文件，兼容层明确去掉训练专用 `fc_lm` 头，并适配安全权重加载、现代 NumPy 和独立 CPU 导出。
- **BFM**：使用上游 `configs/bfm_noneck_v3.pkl`，学术使用声明见 `third_party/BFM_NOTICE.md`；代码的 MIT 许可不等于 BFM 数据具有相同许可。课程使用属于本次用途，不扩展为商业使用授权。
- **MonoHair**：[官方仓库](https://github.com/KeyuWu-CS/MonoHair)，本地提交 `38c3bce7e881e13929656fc9b5038e119380d393`。只使用 `assets/data/head_template.obj` 与 `scalp_mask.png` 作为模板补全/头皮先验，没有在当前 Mac 上复现 MonoHair。许可见 `third_party/MonoHair_LICENSE.txt`（CC BY-NC 4.0）。语义锚点由模板正交渲染后模型定位与近邻匹配得到，仅为近似注册，不是手工真值。
- **公开样例 1/2**：3DDFA_V2 仓库自带 `examples/inputs/JianzhuGuo.jpg` 与 `examples/inputs/emma.jpg`，分别保存为 `examples/sample.jpg`、`sample2.jpg`。只用于课程流程验证，不推断图片主体的其他信息。样例 2 含多人/侧视角，适合展示大姿态与不可见区域的限制。
- **公开正面样例**：[MediaPipe 官方示例资源 portrait.jpg](https://storage.googleapis.com/mediapipe-assets/portrait.jpg)，保存为 `examples/portrait.jpg`。用于无眼镜的正面照片测试。

所有下载文件在 `assets_manifest.json` 中记录 Git blob SHA-1（内容校验）；本地模板校准另外绑定 SHA-256。模型/配置 pickle 只在与固定官方来源校验一致后加载。无需向任何服务上传用户照片；推理在本地 CPU 运行。

报告建议引用：

1. Guo et al. *Towards Fast, Accurate and Stable 3D Dense Face Alignment*. ECCV 2020. [官方项目](https://github.com/cleardusk/3DDFA_V2)
2. Paysan et al. *A 3D Face Model for Pose and Illumination Invariant Face Recognition*. AVSS 2009. [BFM 官方网站](https://faces.dmi.unibas.ch/bfm/)
3. Wu et al. *MonoHair: High-Fidelity Hair Modeling from a Monocular Video*. CVPR 2024. [官方项目](https://keyuwu-cs.github.io/MonoHair/)

本模块的工程贡献是独立部署、输入处理、视频选帧、纹理与遮挡处理、网格导出、头部模板补全、坐标交接及验证；不声称提出 3DDFA_V2、BFM 或新的学习型重建模型。

多照片纹理补充额外使用同一固定 3DDFA_V2 提交中的 `configs/BFM_UV.mat` 与 `configs/indices.npy`；两者均已加入固定内容校验清单。新增 texture_views.py 只融合纹理，未更改原始身份形状估计。

## 三视频摄影测量补充（2026-11-10）

`outputs/me_video_scan` 是独立于上述单目/模板路线的结果：使用官方 pycolmap 4.2.1 CPU 包实际运行稀疏重建，最终网格由 Apple RealityKit PhotogrammetrySession 在本机计算，再以 ModelIO 转换 OBJ。用户克隆的 COLMAP 源码未编译或修改。未使用 BFM、Hunyuan 或通用脸形替换此版五官。

选帧掩膜使用 MonoHair 子模块中的 face-parsing.PyTorch BiSeNet 网络定义（原文件未改动），权重 `79999_iter.pth` 从公开 `vivym/face-parsing-bisenet` 镜像获得；结合公开 U2Net ONNX 显著性分割。分割使用 MPS/CPU，个人视频不上传。完整流程、具体缓存路径、失败结果和限制见 `video_colmap/REPRODUCE.md`。这些分割模型只负责输入筛选，照片贴图和脸部几何来自本人视频摄影测量。
