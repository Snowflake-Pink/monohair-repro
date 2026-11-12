# 照片头模接入剪烫染工作台

本适配层沿用 `hair_ops` 的 `asset.json`、米制/Y-up 发丝和既有剪烫染操作。不复制面部重建工程，不改上游 MonoHair，不增加重建、GPU或模型权重依赖。个人头模和发丝放在仓库外；仓库仅保留适配代码、测试与说明。

## 输入和输出

准备一个面部模块导出目录：`head.obj`、`scalp.obj`、`head_texture.png`，可选 `manifest.json`（记录重建来源与限制）。OBJ 为三角面或多边形，照片头模每个面角必须有 UV。支持独立 UV 索引、负索引和接缝；只支持显式指定的单张 PNG 图集，不追踪输入 MTL 的任意外部文件。

`head.obj` 与 `scalp.obj` 必须同坐标、同单位（米）；当前面部模块约定 Y 向上、正面 +Z。`scalp.obj` 是独立生发区域，不要求 FLAME 拓扑，不能拿它替换上游依赖固定顶点编号/UV mask 的模板。

还需一份从根到梢排列的标准 MonoHair `.hair`。适配器**不生成真实发丝，也不猜测配准**。输出一份独立 `asset.json`、变换后的头模/头皮、MTL和纹理；发丝保持外部引用，源文件不变。配置记录源哈希、变换矩阵和来源说明。目标目录已存在时拒绝覆盖。

## 接入现有同坐标数据

在本仓库执行，路径中的 `/path/...` 替换为实际位置：

```bash
python -m pip install -r requirements-operations.txt
python -m hair_ops.import_head \
  --head-dir /path/face/outputs/me_anatomical_head \
  --hair /path/face/outputs/me_anatomical_head/procedural_contact_check.hair \
  --out /path/team_data/assets/me_procedural_test \
  --asset-id me_procedural_test --hair-kind procedural_test \
  --hair-in-head-space
python -m hair_ops serve --root /path/team_data --port 8771 --open
```

网页资产列表会出现 `me_procedural_test`，首页、编辑、过程动画和前后对比使用照片纹理。程序发丝会明确标注“程序短发验证，非本人头发重建”。`--root` 是数据根目录，不必是源码仓库；只包含本次资产时，不影响已有 big_wavy1 / short_curly1。

原资产不配置 `bust_texture_path` 时仍使用灰色头模。照片资产配置新增唯一可选路径 `bust_texture_path`，与现有路径一样按工作台 `--root` 解析；适配器自动写绝对路径。在另一台电脑上请重新运行导入命令，生成该电脑的路径。

## 接组员真实 MonoHair 发丝

先取得**同一案例/运行阶段**的 `.hair`、配套 bust/scalp 和 `model_tsfm.dat` 或明确的坐标说明。不要把任意假发样例视作本人头发，也不要分别将 head/scalp/hair 自动居中或缩放。

将已确认的头模→发丝坐标变换写入 JSON：

```json
{"matrix": [[1,0,0,0], [0,1,0,0], [0,0,1,0], [0,0,0,1]]}
```

这里的单位矩阵仅是格式示例；只有确认同坐标时才能使用。矩阵采用列向量约定 `p_hair = M @ [p_head,1]`，平移量为米，旋转/统一正尺度可用，镜像/剪切/非均匀缩放拒绝。若持有发丝→头模矩阵，需先取逆。旧面部检查脚本的矩阵方向正好相反。

```bash
python -m hair_ops.import_head \
  --head-dir /path/face/outputs/me_anatomical_head \
  --hair /path/team/final.hair \
  --head-to-hair /path/head_to_hair.json \
  --out /path/team_data/assets/me_real \
  --asset-id me_real --hair-kind reconstructed
python -m hair_ops serve --root /path/team_data --port 8771 --open
```

配准后的发根到头部**最近顶点**距离只作诊断，不能当作精确表面接触或无穿模证明。`real_hair_contact_verified` 默认保持 false。检查正/侧/后面、发际线与耳周、剪短后头皮暴露，再决定是否可交付真实组合效果。刚体/统一尺度变换无法弥补不同人物头型和发际线的差异，需要另做配准/发根贴合。

## 文件交接与验证

预览仍为 `preview.json + preview.bin`：新增可选 `bust_uv`（F×3×2，按原三角面角点顺序）、`bust_texture_png`（uint8 PNG原字节）；现有几何、发丝 ID 和采样方式保持。网页在显示阶段展开 UV 接缝，法线在展开前计算，不改实际操作或选区坐标；照片图集含拍摄光照，使用不叠加灯光的照片材质。

完整执行的 `current.hair/rest.hair/rod_state.npz` 延续原契约。头模/纹理无需塞进发丝文件；照片显示在预览二进制中，独立验证包含原纹理的哈希。物理求解、FLAME固定拓扑、旧版 Blender/静态摘要的灰模渲染不在这次网页接入范围内。

```bash
python -m hair_ops apply --root /path/team_data \
  --asset-config assets/me_procedural_test/asset.json \
  --plan /path/plan.json --out /path/team_data/runs/operations/check
python -m hair_ops verify /path/team_data/runs/operations/check \
  --root /path/team_data --asset-config assets/me_procedural_test/asset.json
python -m pytest tests/operations -q
node --test tests/operations/*.test.mjs
```

本轮实际本人资产：完整头部 26,646 UV顶点、50,374 三角面，测试发丝12,000根；真实面部来自视频扫描，头发遮挡的头壳/头皮为估计，比例未实测。工作台验证包含实际剪短和染色；4–7 mm 程序短发剪到4 mm后，现有烫发算子不会产生可见卷曲（有效修改0根），不能把连续调用成功写成真实烫发效果。真实发丝组合验收需要组员资产。
