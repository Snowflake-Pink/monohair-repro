# 随分支提供的展示材料

接手入口见 [Agent 剪发交接指南](../../交接说明_Agent剪发成果与接手指南.md)。本目录保存精选成果，避免新组员尚未安装环境时无法了解效果。

| 材料 | 内容 |
| --- | --- |
| [全头剪发视频](media/whole_head_haircut.mp4) | 12 秒，前长后短的柔和剪发，含剪刀移动与发尾下落 |
| [后区剪发视频](media/regional_haircut.mp4) | 12 秒，只剪后区，颜色区分待剪与保留发丝 |
| `evidence/` | 网页截图、前后图、动画关键帧及历史 378 项测试记录 |
| [results_summary.json](results_summary.json) | 从真实历史指标摘取的结果与输出 SHA-256，未重新包装为新实验 |
| [assets_manifest.json](assets_manifest.json) | 六个原始输入文件的路径、大小、SHA-256 与来源 |
| [evidence_manifest.json](evidence_manifest.json) | 展示文件与原本地产物的对应关系及文件哈希 |
| [verification.md](verification.md) | 本次交接提交的检查和新目录复现记录 |

头发与头模来源于 [MonoHair](https://github.com/KeyuWu-CS/MonoHair) 及 [PincoLi 的重建结果](https://huggingface.co/PincoLi/monohair-repro)。相关资产及派生展示用于课程／研究非商业用途，保留来源，遵循 CC BY-NC 4.0。网页使用的 Three.js 许可证位于 [THREE-LICENSE.txt](../../web/haircut-demo/vendor/THREE-LICENSE.txt)。

本目录没有原始头发、上游权重、个人授权模型、API 凭据或完整运行缓存。新电脑需要按交接指南补齐六个原始文件，再运行 `python scripts/haircut_demo_prepare.py`。
