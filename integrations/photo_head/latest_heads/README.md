# 三人最新版完整无发头部模型

发布日期：2026-11-20。三份模型来自独立的三视频摄影测量案例，本目录保留各自最新修复结果，沿用现有模型分卷交付方式。共 33 个模型/贴图/预览文件；每卷最多 40 MiB。

| 案例 | 对应输入 | 最新修订 | 三角面 |
| --- | --- | --- | ---: |
| `capture3073` | IMG_3073 / IMG_3075 / IMG_3076 | 嘴唇与头皮过渡、清晰眉毛、同一原视频帧的双眼修复 | 66,232 |
| `capture3069` | IMG_3069 / IMG_3070 / IMG_3071 | 完整无发头部、自然衔接、原视频睁眼修复 | 19,494 |
| `capture3065` | IMG_3065 / IMG_3066 / IMG_3068 | 清晰眉毛、眉毛至额头/头皮过渡修复 | 22,488 |

## 下载与还原

在仓库根目录运行（只需 Python 标准库）：

```bash
python integrations/photo_head/latest_heads/restore_models.py
```

脚本检查 5 个分卷、合并压缩包和全部 33 个文件的 SHA-256，校验完成后才写入下列三个目录。还原后的文件无需再次加入 Git：

```text
integrations/photo_head/latest_heads/
├── capture3073/
├── capture3069/
└── capture3065/
```

也可还原到指定位置：

```bash
python integrations/photo_head/latest_heads/restore_models.py --destination /path/to/heads
```

每个人的目录均包括：

- `head.glb`：包含照片纹理的完整头部，优先用于导入其他 3D 软件。
- `head.obj`、`head.mtl`、`head_texture.png`：OBJ 配套模型和纹理，必须一起保留。
- `scalp.obj`、`scalp.glb`：同坐标的独立生发头皮，供后续生成/适配头发。
- `viewer.html`：自包含可旋转预览，打开即可查看；支持白模和鼻底视角。
- `source_mapping.npz`：头部与头皮/物理顶点的对应数据。
- `manifest.json`、`overview.jpg`、`overview_clay.jpg`：处理记录与六视角预览。

文件清单与原文件 SHA-256 见 `payload_manifest.json`；分卷校验见 `archive_parts.json`；案例与修订索引见 `models.json`。`evidence/` 内为最新修复的前后对照、六视角图和验证报告，可直接在 GitHub 查看。

## 来源与使用边界

面部、耳朵与可见颈部来自对应人物的视频。头发遮挡的额头/裸头皮是估计补全，尺度为假定展示比例，未经过实测。三份完整头部都已检查为封闭、单连通、绕向一致且无非流形边，并核对 OBJ/GLB 内嵌纹理一致；独立头皮为供生发使用的开放曲面。

3073 的本轮眼部修复只重新烘焙原视频眼部纹理，未增加独立眼球或动画绑定；其他区域纹理和全部网格几何保持。3069 的睁眼修复同样采用本人原视频。3065 的眉毛和额头采用本人的清晰帧与局部曲面处理。验证不代表新的测量精度或自动相似度评分。

本次只交付这三份最新版头部与必要的模型数据，没有打包原视频、原始选帧、旧版模型或第三方头发资产。已有工作台源码和旧单人交接包保留原状。
