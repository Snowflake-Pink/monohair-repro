# HAIR LAB 工作台重构设计方案（Agent 实施交接文档）

- **目标仓库**：`monohair-repro`（工作目录 `hair_ops/web/`）
- **基线提交**：`main`（`0ca12388480d7438a87078204de865ef3db80f3c`）
- **完整功能依据**：`/Users/may/Documents/Academic/3D/outputs/HairLab_UI/原版工作台功能清单.md`（第 1–7 节）
- **视觉/玻璃参考仓库**：`https://github.com/gentpan/liquidglass`、`https://github.com/nordify/css-liquid-glass`
- **本文档用途**：提供给其他编程 Agent 直接接手并独立落地实施，包含最终确认的交互架构、光学材质参数、剪发专属控件规格、完整 DOM/ID 契约、已知避坑点与验收标准。

---

## 1. 设计目标、受众与核心架构

### 1.1 受众与核心矛盾
原版工作台（`hair_ops/web/workbench.html`）功能完整但存在三大问题：
1. **布局混乱、重复控件多**：步骤切换、区域选择、画笔工具在右侧栏、视口下方、工作流条多处重复出现；
2. **主画面被严重挤压**：3D 视口下方堆叠选区栏、目标规划、流程条、时间线、5 项指标、结果下载与历史记录，导致桌面端需要频繁上下滚动；
3. **专业参数与直觉混杂**：普通用户关心的「剪多短、烫多大卷、染什么色」与工程师/专业理发师才需要调整的「随机种子 `seed`、三维引导平面 XYZ 法向量、动力学常数 `τ`/`max_setting`/`wash_decay_cycles`」平铺在同一个表单里，且缺少理发行业专属的控件与动效体验。

### 1.2 最终确认总方案：**方案 1（统一清爽工作台 + 渐进式「理发师 · 专业精调」层）**
- **面向普通用户（表层直觉界面）**：只展示理发动作本身（分区头模图、梳齿长度标尺、倾斜剪线斜率仪、提拉半圆分度盘、牙剪打薄密度条、卷杠口径 + 发丝分段示意图、沙龙十色膏皿），所见即所得；
- **面向理发师与高级用户（「理发师 · 专业精调」折叠层）**：点击参数卡片底部的 `PRO 理发师 · 专业精调` 折叠条展开（状态自动持久化到 `localStorage` 键 `hair-ops.pro-open.v1`），暴露原版全部精确数值、XYZ 引导面/固定引导点、三种烫发作用区间、动力学参数、`#RRGGBB` 精确输入等全部能力；
- **低频与工程工具统一收纳进右上角 3 标签页滑出抽屉**：
  - Tab 1 `方案与模板`：起始模板、剪烫染示例、重置模板、本机保存/载入、JSON 导入/导出、完整 JSON 源码编辑；
  - Tab 2 `结果与历史`：5 项统计卡片、继续编辑结果方案、逐条操作记录、9 类产物下载、本机历史结果；
  - Tab 3 `目标规划 / 视频`：完整保留原版 `RestylePanel`（示例、求解器/Agent、预算/模型、指标表、视频与章节、历史、`?restyle=` 自动打开）。

### 1.3 非目标与技术约束
- **不修改 Python 后端 API**（`/api/catalog`、`/api/source-preview`、`/api/validate`、`/api/preview`、`/api/run`、`/api/export-plan`、`/api/restyle/*`、`/api/reconstruction/*` 均保持原契约）；
- **不修改 `index.html` 与 `lab.html`**（顶栏保留 `HAIR LAB /` 返乡与 `步骤演示 ↗` 直达 `lab.html`）；
- **零外部构建步骤**：仅使用原生 ES Modules（`.js` / `.mjs`）、原生 CSS 与 DOM API；
- **测试契约全兼容**：保留 `DIYWorkbench`（`hair_ops/web/diy-workbench.js`）全部公开原型方法与语义，保证 `tests/operations/*.test.mjs` 与 `tests/operations/` Python 测试继续通过。

---

## 2. 空间布局与人体工学规范

### 2.1 桌面端全屏镜台架构（`100dvh` 零纵向滚动）
不再引用旧版 `style.css`，改用独立的 `hair_ops/web/workbench-theme.css`：
- **视口底图（`.workbench-shell` + `.viewport`）**：`100% × 100dvh; overflow: hidden;` 铺满整个屏幕。`edit-mode` 显示参考发丝与选区；`process-mode` 全屏播放过程动画并在右下角显示可拖动特写窗 `#process-detail`；`compare-mode` 左右双半屏同视角对比输入资产与选定阶段（支持静止形状 / 当前姿态切换）。
- **悬浮顶栏（`.top-header`）**：居中悬浮顶部胶囊栏（`top: 14px; left: 16px; right: 16px; height: 54px`），包含：
  - 左侧：品牌标识 `HAIR LAB /`、头发资产选择器 `#asset`；
  - 中央：iOS 26 滑动液滴视图切换器 `#mode-switcher`（`编辑发型` / `过程动画` / `前后对比`）；
  - 右侧：`复位面板` `#btn-reset-panels`（任意面板离开默认位置后显示）、撤销 `#diy-undo`、重做 `#diy-redo`、双主题开关 `#btn-theme`、`重建我的头部` `#rebuild-head`、`步骤演示 ↗`（`lab.html`）、`方案与结果` `#btn-drawer`。
- **左侧悬浮岛（`#step-rail`）**：`left: 16px; top: 80px; width: 242px; max-height: calc(100dvh - 100px)`，内含拖拽手柄 `#grip-left`（`⋮⋮`）、步骤计数 `#step-count`（`n / 32`）、可滚动步骤列表 `#operation-list`（选中卡片内联显示 `↑`/`↓`/`复制`/`删除` 四个动作键）、底部三快捷追加按钮（`#add-cut`、`#add-perm`、`#add-dye`）。
- **右侧悬浮岛（`#inspector-card`）**：`right: 16px; top: 80px; width: 314px; max-height: calc(100dvh - 100px)`，顶部标题栏左侧带拖拽手柄 `#grip-right`（`⋮⋮`）与操作类型切换 `#operation-type`、下方定位按钮 `#inspect-step`、独立可滚参数区 `.parameters-scroll > #operation-editor`、底部固定操作区 `.controls-actions`（草稿匹配状态 `#draft-match` + `快速预览` `#preview-button` + `生成完整发型 →` `#run` + `#error`）。
- **底部语境悬浮坞（`#bottom-dock-wrap`）**：居中悬停于 `bottom: 16px`，按模式切换三套坞栏（左侧均带拖拽把手 `[data-dock-grip]`）：
  - `#dock-edit`：工具液滴切换器 `#tool-switcher`（`旋转` / `涂选` / `擦除`）+ 方案 A 剪刀张合卡尺 `#caliper-trigger` + `染发 ↗` `#dye-shortcut` + 视角快捷按钮（`正`/`背`/`侧`/`特写`/`重置`/`对准`）+ `视图 ⚙` `#btn-view-opts`（弹出选区高亮、参考线开关、重试参考、选区统计与操作指引）；
  - `#dock-process`：播放/暂停 `#process-play`、重播 `#process-replay`、时间轴 `#process-seek`、读秒 `#process-time`、倍速 `#process-speed`（`0.5×`/`1×`/`2×`）、镜头跟随 `#process-follow`、步骤里程碑按钮 `#process-milestones`；
  - `#dock-compare`：对比阶段胶囊 `#stages`、姿态液滴切换器 `#pose-tabs`（`静止形状`/`当前姿态`）、`正`/`背`/`侧` 视角快捷按钮。
- **移动端降级（`@media (max-width: 720px)`）**：保留底部分区/模型导航 `#jump-editor` 与 `#jump-viewer`，将 `#step-rail` 与 `#inspector-card` 转为底部弹层（`.is-mobile-open`）。

### 2.2 左右悬浮岛拖动、边缘磁吸与悬停自动收起
1. **自由拖动与边缘磁吸（`DragManager`，实现于 `workbench-glass.js`）**：
   - 通过 `⋮⋮` 把手拖动 `#step-rail` 或 `#inspector-card`（`snapThreshold = 92px`）；
   - 拖动期间面板微抬（`scale(1.015)`）、玻璃高光随横向/纵向速度倾斜（`tiltX`/`tiltY`），并在左右距屏幕边缘 `<= 92px` 时点亮对应虚拟吸附框 `#snap-guide-left` / `#snap-guide-right`；
   - 松手后若处于吸附区，则磁吸至左侧 `16px` 或右侧 `vw - 16 - panelW`，Y 轴距初始位置 `<= 36px` 自动归零并限制在安全视区内；
   - 双击把手或点击顶栏`复位面板`（`#btn-reset-panels`）归位；顶部仅在任意面板偏移 `> 2px` 时显示`复位面板`。
2. **过程动画 / 前后对比自动收起 + 悬停边缘呼出（`HoverAutoCollapse`，实现于 `workbench-glass.js`）**：
   - 切换到 `process` 或 `compare` 模式时，左右两个浮岛按当前停靠侧自动滑出视口隐藏（`.is-collapsed-left` / `.is-collapsed-right`），完全让出三维舞台与右下角发束特写窗；同时边缘显露垂直玻璃耳标 `#edge-tab-left`（`造型步骤 ▸`）与 `#edge-tab-right`（`◂ 当前参数`）；
   - 鼠标移动进入原面板停靠侧热区（左侧 `<= 260px`/`<= 334px`、右侧对称区域，Y 范围 `74px ~ vh - 18px`，排除画笔锁屏与抽屉打开状态）或点击边缘耳标，延迟 `60ms` 自动展开对应浮岛；离开后延迟 `260ms` 平滑收起（当右侧卡片内部输入框/下拉框处于焦点时保持展开不打断操作）。

---

## 3. 双主题色彩体系与 iOS 26 Liquid Glass 光学规范

### 3.1 双主题与开关（保留原有配色风格）
通过 `html[data-theme="dark" | "light"]` 控制，持久化在 `localStorage['hair-ops.theme.v1']`，顶栏 `#btn-theme` 一键切换，同时满足 `reconstruction.css` 与 `restyle.css` 对 `--bg`、`--card`、`--ink`、`--muted`、`--line`、`--accent` 变量的依赖：

| Token | 暗色沙龙（默认 `dark`） | 明亮工作室（`light`） | 用途 |
| :--- | :--- | :--- | :--- |
| `--bg` | `#0b0d12` | `#e2e6ec` | 背景基准 |
| `--card` | `#161a22` | `#f6f8fa` | 卡片底色 / 弹窗暗色覆盖 |
| `--stage-bg-center` → `--stage-bg-edge` | `#1c222d` → `#090b0f` | `#f0f3f7` → `#d5dbe3` | 三维舞台径向渐变背景 |
| `--ink` / `--ink-secondary` / `--muted` | `#f3f6fa` / `#b6bfcc` / `#828c9c` | `#16181d` / `#434b57` / `#6c7583` | 主/次/弱文本 |
| `--accent` / `--accent-ink` | `#d8c3a5` / `#151310` | `#8c6a3c` / `#ffffff` | 香槟银 / 暖铜主强调 |
| `--mint` / `--danger` | `#89d2bd` / `#e27d6b` | `#237d65` / `#b84a39` | 选区高亮绿 / 告警红 |
| `--glass-veil` / `--glass-veil-elevated` | `rgba(16,20,28,0.24)` / `0.42` | `rgba(255,255,255,0.28)` / `0.52` | 半透明玻璃面罩 |

**重要样式细节**：由于 `reconstruction.css` 内存在硬编码浅灰底色（`#f3f4f6`、`#f7f8fa`、`#f0f1f3`），必须在 `workbench-theme.css` 末尾追加 `:root[data-theme="dark"] .recon-shell ...` 覆盖规则，保证暗色沙龙下重建弹窗输入框、下拉框和上传卡片具备高对比度可读性。

### 3.2 iOS 26 Liquid Glass 实景光学引擎（`LiquidGlassOptics`）
兼容全浏览器（不依赖仅 Chrome 支持的 SVG `feDisplacementMap` 滤镜），所有 `.lg-glass` 面板内嵌 `<canvas class="lg-lens-canvas">`：
- **每帧背景采样（`0.5×` 分辨率）**：先绘制舞台渐变与柔光球，再 `drawImage` 合成实时 WebGL 画布 `renderer.domElement`；
- **Squircle 折射 LUT 缓存**：按面板尺寸、圆角（`data-lg-rad`）、倒角宽度（`data-lg-bevel`）、折射强度（`data-lg-ref`）计算法线位移与中心放大，并做 **RGB 三通道色散**（`R×1.18`、`G×1.00`、`B×0.82`）；
- **曲面边缘反射**：计算定向左上高光 + 右下反光菲涅耳 rim 亮度，叠加 1.24× 色彩饱和度提升、随面板拖拽斜角流动的顶部玻璃拱光（`sweepShift`），以及 CSS 双层渐变描边（`.lg-glass::before`）与光标跟踪镜面炫光（`--mx` / `--my`）。

### 3.3 滑动透明玻璃水滴切换器（`LiquidGlassSegmented`）
应用于 `#mode-switcher`（`20px+` 胶囊）、`#tool-switcher` 与 `#pose-tabs`：
- **交互与物理引擎**：支持直接点击选项、或按住轨道左右拖动；弹簧驱动（拖拽时 `stiffness=780, damping=38`，释放回弹时 `420 / 26`）；
- **拖动变形**：按住抬起高度 `dragLift` 使水滴宽度膨胀并纵向延展；速度驱动横向拉伸 `scaleX` 最高 +24% 并伴随 `-7.5° ~ +7.5°` `skewX` 流体倾斜；
- **划过字符时的折射变形**：离屏 `2×` Retina 文本条实时绘制轨道刻度与所有按钮标签，水滴 `<canvas>` 逐像素对其做中心凸透镜放大（`0.045 + dragLift * 0.095`）、边缘强折弯、RGB 色散（`1.24 / 1.00 / 0.76`）和弧形顶部高光；
- **可见性重测约定**：切换 `#mode-switcher` 显示原本 `hidden` 的 `#dock-edit` / `#dock-compare` 时，需在 `requestAnimationFrame` 内调用对应切换器的 `measure()`，确保宽度与文字坐标正确捕获。

---

## 4. 创意剪发控件与方案 A 剪刀张合卡尺规格

所有纯数学辅助函数与 DOM 构建器集中于 `hair_ops/web/workbench-widgets.js`：

1. **画笔调节（方案 A · 剪刀张合卡尺 `createShearCaliper`）**：
   - **触发胶囊（`#caliper-trigger`）**：显示动态内圈尺寸点 `#caliper-mini-dot`、`#caliper-readout`（`24 px`）和发束标签 `#caliper-bundle-tag`（`中束`）；按住左右水平拖拽可“盲调”大小（`12–100 px`，步长 `2 px`），视口中央同步浮现虚线真实缩放环 `#center-size-preview`；
   - **单击展开卡尺弹层（`#caliper-popover`）**：顶部配备双叶 SVG 剪刀（`#scissor-blade-a` / `#scissor-blade-b` 随尺寸围绕 `4°–32°` 实时开合）、21 格精密刻度滑轨 `#caliper-track`、`小束 3mm`/`中束 6mm`/`大束 10mm`/`宽束 15mm` 发束按钮、`清空局部选区` `#brush-clear`、`返回区域选择` `#brush-region`；
   - **原地快捷缩放（`diy-local-brush.js`）**：涂选/擦除工具激活时，按 `[` / `]` 键或在画布上按住 `Shift + 滚轮` 按 `±4 px` 实时缩放并触发 `#brush-size` `input` 事件同步卡尺；同时修正 `#brush-cursor` 为 `box.left + point.x` 视口坐标，保持内部十字准星 SVG 完整不清空。
2. **俯视沙龙头模分区图（`createHeadPartitionMap`）**：`前` / `后` / `左` / `右` + 中央 `整顶` 圆形交互区域（可多选互斥），右侧同步配对分区胶囊；若步骤额外叠加了 `strand_ids`、`root_height_mm`、`azimuth_deg`、`root_brush`，下方显示 `.extra-selection-badge` 提示与`清除额外筛选，只按区域选择`按钮。
3. **碳纤维理发梳齿标尺（`createCombRuler`）**：29 根高低交错梳齿随指针亮起，带Presets磁吸档位（阈值 `1.5%` 轨道跨度），用于 `cut_plane.height_below_nose_mm`（预设 `80/110/140 mm`）、`cut_length.length_mm`（预设 `80/120/160 mm`）、`cut_lifted.overdirection_deg`（预设 `-45°/0°/+45°`）和 `perm.zone.from_tip_mm`（预设 `30/60/90 mm`）。
4. **倾斜剪线斜率仪（`createTiltHorizon`）**：人头剪影 + 动态虚线剪线倾角仪，绑定 `cut_plane.slope`（`-2 ~ 2`，实时显示「齐平 / 前长后短 / 前短后长」）。
5. **提拉半圆分度盘（`createElevationProtractor`）**：`0°–180°` 半圆量角弧 + 可拖拽发束线与垂直剪线，配 `45°`/`90°`/`135°` 快捷预设，绑定 `cut_lifted.elevation_deg`。
6. **牙剪打薄疏密预览（`createThinningWidget`）**：24 根动态发丝长短条直观显示打薄抽稀分布，配 `10%`/`20%`/`35%` 快捷预设，绑定 `thin.probability`。
7. **卷杠口径 + 三段发丝实时图（`createPermRodAndStrandWidget`）**：`16 mm 羊毛小卷`、`24 mm 法式复古`、`32 mm 慵懒大波` 同比例圆环卡 + `8–60 mm` 滑杆；右侧 SVG 实时随 `rod_diameter_mm`、`root_protect_mm` 与作用长度重绘直线保护段与正弦卷曲段。
8. **十色沙龙色膏皿 + 渐变显色条（`createDyePigmentWidget`）**：直接读取 `hair-color.mjs` 的 `DYE_SWATCHES` 全部 10 个固定色号，点击陶瓷色皿触发水波纹动画；配原色 `#4b3b30` 到目标色的线性渐变预览条、`#dye-color` 调色盘及 `#dye-strength` 强度滑块（保留即时 `onPreview` 3D 试色）。

---

## 5. 全量功能清单映射（100% 覆盖第 1–7 节）

| 原版清单章节 | 能力点 | 新工作台归属位置 | 关键 ID / 模块契约 |
| :--- | :--- | :--- | :--- |
| **一、方案与步骤** | 资产切换与草稿独立恢复 | 顶栏左侧 + 抽屉自动提示 | `#asset`、`#storage-status`、`DIYStorage` |
| | 模板选择、剪烫染示例、重置 | 抽屉 Tab 1（方案与模板） | `#preset`、`#preset-description`、`#workflow-example`、`#diy-reset` |
| | 1–32 步列表、增删复制上下移 | 左侧 `#step-rail` | `#operation-list`、`#step-up`/`down`/`copy`/`delete`、`#add-cut`/`perm`/`dye` |
| | 6 类操作切换、共有保护参数延续 | 右侧 `#inspector-card` | `#operation-type`、`createOperation` |
| | 撤销 / 重做（含键盘快捷键） | 顶栏右侧 + 全局键盘 | `#diy-undo`、`#diy-redo`、`historyActionForKey` |
| | 本机保存(50份)、导入/导出、高级JSON | 抽屉 Tab 1 | `#saved-name`、`#save-plan`、`#saved-plan`、`#load-saved`、`#export-plan`、`#import-plan`、`#plan`、`#apply-json`、`#discard-json` |
| **二、三维观察与选区** | 编辑 / 过程动画 / 前后对比三模式 | 顶栏液滴切换器 | `#mode-switcher`（`#mode-edit`/`process`/`compare`） |
| | 正/背/侧/特写/重置视角 + 对准选区 | 底部 `#dock-edit` / `#dock-compare` | `[data-view="front|back|side|detail|reset"]`、`#inspect-focus` |
| | 3D 点击/多选区、局部画笔 12–100px、3/6/10/15mm | 3D 画布 + `#dock-edit` + 卡尺弹层 | `#tool-switcher`、`#caliper-trigger`、`#caliper-popover`、`#brush-clear`、`#brush-region`、`#brush-cursor` |
| | 选区高亮/参考线/重试/说明、染发快捷 | `#view-opts-popover` + `#dock-edit` | `#btn-view-opts`、`#inspect-highlight`、`#inspect-guides`、`#inspect-retry`、`#dye-shortcut` |
| **三、6 种操作全部参数** | `cut_plane` / `cut_length` / `cut_lifted` / `thin` / `perm` / `dye` | 右侧表面创意控件 + `.pro-disclosure` | 表面控件与 `PRO` 折叠区双向同步，涵盖全量数值范围校验（`calibration_file`/`length_map` 保留提示与转换按钮） |
| **四、预览、生成与结果** | 快速预览、生成完整发型、进度漂浮 | 右侧底部 CTA + `#job` | `#preview-button`、`#run`、`#job`/`#progress`/`#job-text`/`#job-percent` |
| | 过程播放、重播、时间线、倍速、跟随、特写窗 | `#dock-process` + 舞台 | `#process-play`/`replay`/`seek`/`time`/`speed`/`follow`/`milestones`、`#process-detail` |
| | 双半屏对比、阶段切换、静止/当前姿态 | `#dock-compare` + 舞台 | `#stages`、`#pose-tabs`（`#show-rest`/`#show-current`） |
| | 5 项统计、继续编辑、逐条记录、9 类下载、历史、完成 Toast | 抽屉 Tab 2 + `#toast` | `#total`/`#cut-count`/`#perm-count`/`#dye-count`/`#verified`、`#use-result-plan`、`#operation-records`、`#downloads`、`#history`、`#toast-action` |
| **五、重建我的头部** | 全屏引导/采集/重建/检查与视角继承 | 顶栏按钮 + `ReconstructionFlow` | `#rebuild-head`、`ReconstructionFlow`、`hair_ops/web/reconstruction.css` |
| **六、按目标发型规划** | 示例/求解器/Agent/指标/视频/历史/`?restyle=` | 抽屉 Tab 3 | `#restyle-panel`（全部 `#restyle-*` ID 原样保留） |
| **七、步骤演示页** | 一键跳转到独立步骤演示页面与回流 `?adopt=` | 顶栏链接 + URL 参数 | `href="lab.html"`、`app.js` `?adopt=` / `?asset=` / `?restyle=` |

---

## 6. 文件分工与动效规范

| 文件 | 角色与关键职责 |
| :--- | :--- |
| `hair_ops/web/workbench.html` | 独立结构入口，仅引入 `workbench-theme.css`、`reconstruction.css`、`restyle.css`，移除重复 `.workflow-bar` 与内联大段编辑器。 |
| `hair_ops/web/workbench-theme.css` | 双主题变量、iOS 26 玻璃面板、浮岛拖拽与边缘耳标、创意控件、方案 A 卡尺、PRO 折叠动效、3 Tab 抽屉、`1150px`/`720px` 响应式与 `ReconstructionFlow` 暗色覆盖。 |
| `hair_ops/web/workbench-glass.js` | `LiquidGlassOptics`、`LiquidGlassSegmented`、`DragManager`、`HoverAutoCollapse`。 |
| `hair_ops/web/workbench-widgets.js` | 纯数学函数（`clampRange`, `snapValue`, `ratioForValue`, `valueForRatio`, `computeEdgeSnap`, `permStrandPaths`）及 8 个交互控件工厂、FLIP 列表动画 `animateFlipList` 与 `triggerToolPulse`。 |
| `hair_ops/web/diy-editor.js` | 按操作类型渲染表面美发控件 + 持久化 `PRO` 精调区，保持与原版完全一致的本地校验与异步错误呈现逻辑。 |
| `hair_ops/web/diy-workbench.js` | 渲染 `.float-panel#step-rail` 与 `.float-panel#inspector-card`；通过 `container.querySelector(...) \|\| document.getElementById(...)` 兼容跨容器 DOM 挂载与原生单测；新增 FLIP 重排与工具微动效。 |
| `hair_ops/web/diy-local-brush.js` | 修正 `showCursor` 视口坐标并保持 `<svg>`；新增 `[` / `]` 与 `Shift+滚轮` 画笔原地缩放。 |
| `hair_ops/web/app.js` | 初始化 Three.js 渲染循环、调用 `glassOptics.renderAllPanels` 与玻璃液滴 `tick(dt)`、联动主题/抽屉/卡尺/弹窗/Toast，并清理对已删 DOM 的旧引用。 |
| `tests/operations/workbench-widgets.test.mjs` | 覆盖 `clampRange`、`snapValue`、`ratioForValue`/`valueForRatio`、`computeEdgeSnap`、`permStrandPaths` 的 Node 单元测试。 |

### 强制动效规范
- **统一缓动曲线**：交互 `140–200ms var(--ease-out)`，对称过渡 `var(--ease-in-out)`，抽屉/浮岛滑入滑出 `var(--ease-drawer)`；
- **严禁使用**：禁止 `transition: all`（仅过渡 `transform`、`opacity`、`background-color`、`border-color`、`color`）；禁止弹层 `scale(0)` 入场（统一 `scale(0.95) translateY(8px)` → `1`）；
- **硬件友好**：悬浮微抬动画仅作用于 `@media (hover: hover) and (pointer: fine)`；完整实现 `@media (prefers-reduced-motion: reduce)` 禁用非必要位移与物理弹性动画。

---

## 7. 实施避坑指南（实测关键注意事项）

1. **浮岛定位类名与可抓取手柄**：`#step-rail` 与 `#inspector-card` 必须使用 `.float-panel`（匹配 CSS `position: absolute; top: 80px; display: flex; flex-direction: column; max-height: calc(100dvh - 100px)`），且 `#grip-left` / `#grip-right` 必须是包含可见字符（如 `.grip-dots` `⋮⋮`）的非零宽高节点，避免空 `div` 导致 `boundingBox === null` 无法拖拽。
2. **暗色主题下 `ReconstructionFlow` 对比度**：因为新版脱离了 `style.css` 且默认为暗色沙龙，`workbench-theme.css` 必须显式为 `.recon-shell` 的输入框、下拉框和卡片增加深色覆盖，否则 `#recon-name` 与 `#recon-hairstyle` 会变成浅底浅字导致不可读。
3. **按钮点击与玻璃液滴双触发去重**：`LiquidGlassSegmented` 通过 `pointerdown`/`pointerup` 触发 `onChange`。若同时保留原 `#mode-edit`/`#mode-process`/`#mode-compare` 或 `[data-brush-tool]` 的 `onclick` 供键盘/辅助点击使用，必须判断 `if (e.detail === 0)` 才调用 `seg.setValue(...)`，否则鼠标单击会触发两次 `onChange`。
4. **`DIYWorkbench` 与局部锁定安全作用域**：新版中 `#asset` 在顶栏、`#preset`/`#plan`/`#saved-plan` 在抽屉，因此 `DIYWorkbench.$` 需回退到 `ownerDocument.getElementById`；`lockJson(dirty)` 与 `setBusy(value)` 需分区域设置 `.inert`，切勿再查询已删掉的 `.controls-scroll` / `.workflow-bar` / `.inspect-controls` 节点；同时当 `submissionPlan()` 检测出隐藏在 `.pro-body` 内的非法输入时，需先自动展开 `.pro-body.is-open` 再调用 `input.reportValidity()`。
5. **隐藏画布与视口外光标定位**：`#brush-cursor` 在 CSS 中为 `position: fixed; transform: translate(-50%, -50%)`，`LocalBrush.showCursor()` 必须叠加 `canvas.getBoundingClientRect().left/top`，否则当画布非 `(0,0)` 原点时游标会错位。

---

## 8. 验证命令与验收清单

### 自动化检查
```bash
# 1. JS 语法检查
node --check hair_ops/web/diy-editor.js hair_ops/web/diy-workbench.js hair_ops/web/diy-local-brush.js hair_ops/web/app.js hair_ops/web/workbench-widgets.js hair_ops/web/workbench-glass.js

# 2. 全量 Node 操作核心与组件测试（含新增 workbench-widgets.test.mjs）
node --test tests/operations/*.test.mjs

# 3. Python 后端操作测试（需已安装 .venv）
.venv/bin/pytest tests/operations/
```

### 浏览器端到端检查项（`1440×900`）
1. 初始欢迎弹窗（暗色模式下输入框文字清晰）；点击 `使用现有模型 ↗` 顺利进入工作台，控制台错误与失败网络请求均为 `0`；
2. 整页 `scrollHeight <= innerHeight`，左步骤条 `#step-rail`、右参数卡 `#inspector-card`、底栏 `#dock-edit` 不重叠，展开「理发师 · 专业精调」后底部 `快速预览` / `生成完整发型 →` 依然保持在视口内可见；
3. 双主题切换（暗色沙龙 ↔ 明亮工作室）对比度清晰且刷新后持久；
4. 玻璃液滴滑动切换器点击、长按拖动形变与字符放大折射正常；
5. 方案 A 卡尺支持盲滑、点击展开、`3/6/10/15 mm` 切换及 `[` / `]` / `Shift+滚轮` 缩放；
6. 新建并切换全部 6 种操作类型及展开/保存「理发师 · 专业精调」参数无异常；
7. 拖拽 `#grip-left` / `#grip-right` 移动平滑、贴边显示虚线吸附框并磁吸、顶栏 `复位面板` 正常工作；
8. 右上角 3 标签页抽屉（方案/结果/目标规划）全部可正常切换并关闭；
9. 进入「过程动画」与「前后对比」时左右面板自动收起，鼠标移回边缘热区自动呼出。
