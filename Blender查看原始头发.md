# 用 Blender 查看剪发前的原始头发

> 新电脑接手请先读[交接总览](交接说明_Agent剪发成果与接手指南.md)。本文保留对应阶段的操作；`runs/` 下的原生数据和 Blender 文件不随 Git 上传，需交接本机文件或按总览重建。

**可以用你本机的 Blender 查看。最方便的方式是直接打开我们转换好的 `.blend` 场景，不需要自己安装导入插件，也不需要运行 Python。**

这次查看的是 `big_wavy1` 的原始长卷发，目的是从各个角度观察“剪发之前是什么样”。

## 1. 先打开轻量版

两个场景文件已经生成，并已用本机 Blender 5.2.3 读取验证。建议先使用轻量版：

| 文件 | 内容 | 适合什么时候用 |
|---|---|---|
| `runs/blender_original/big_wavy1_original_preview.blend` | 配套头肩模型 + 从原始头发中抽取的 12,000 根发丝 | 第一次查看、旋转观察，推荐先用它 |
| `runs/blender_original/big_wavy1_original_full.blend` | 配套头肩模型 + 全部 173,205 根发丝 | 需要检查完整密度时再打开，占用资源较多 |

打开步骤：

1. 启动 Blender。
2. 点击左上角 **File → Open（文件 → 打开）**。
3. 进入 `runs\blender_original`。
4. 选择 `big_wavy1_original_preview.blend`，点击 **Open（打开）**。
5. 如果弹出保存当前场景的提示，有需要保留的工作就先保存，再打开头发场景。

如果 Windows 已经把 `.blend` 关联到 Blender，也可以在文件夹里直接双击这个文件。

**轻量版只是少显示一些原始发丝，保留下来的每根发丝仍然保持原有形状和长度，并没有剪过。** 它适合先看清整体发型；完整密度请打开完整版。

## 2. 怎么转着看

把鼠标移到中间显示模型的区域，再操作：

| 操作 | 鼠标或键盘 |
|---|---|
| 绕着模型旋转 | 按住鼠标中键并拖动 |
| 放大、缩小 | 滚动鼠标滚轮 |
| 把视图向左、右、上、下移动 | 按住 `Shift`，再按住鼠标中键拖动 |
| Blender 标准前视图 | 小键盘 `1` |
| Blender 标准右视图 | 小键盘 `3` |
| Blender 标准顶视图 | 小键盘 `7` |
| 把全部物体重新放进画面 | `Home`，或 **View → Frame All（视图 → 显示全部）** |
| 把选中的物体放到画面中央 | 小键盘 `.`，或 **View → Frame Selected（视图 → 显示选中物体）** |

小键盘指键盘右侧独立的数字区，上方一排数字键的作用不同。如果你的笔记本没有小键盘，可以点击视图右上角的彩色方向轴切换方向，或者使用 **View（视图）** 菜单。

场景已将模型从原始数据的 Y 轴向上转换成 Blender 的 Z 轴向上；头发和头肩一起转换，仍然对齐。标准视图名称是 Blender 的坐标方向，观察人物正面时可结合右上角方向轴旋转确认。

## 3. 画面里有哪些东西

右上角的物体列表里主要有：

- **`Hair_Original`**：剪发前的原始头发。
- **`Bust`**：与头发配套的头部和肩膀模型。

点击列表中物体旁边的眼睛图标，可以临时隐藏它，再点一次恢复。例如先隐藏 `Bust`，就可以单独观察头发；隐藏 `Hair_Original`，就能看清头肩模型。

**头发显示的棕色和 45 微米的显示半径是示意设置，不代表从视频测量得到的原始发色或粗细。** 这里重点查看的是发丝的三维形状、长度和与头部的位置关系。

## 4. 为什么不能只打开下载的 OBJ

原始资产中，这两个文件负责不同的东西：

- `assets/big_wavy1/bust_long_tsfm.obj`：头肩表面，没有整顶头发。
- `assets/big_wavy1/connected_strands.hair`：真正的发丝数据，是项目使用的自定义二进制格式。

因此，只导入 OBJ 会看到头肩；`.hair` 也不能通过普通 OBJ 导入功能打开。我们把两者读入并保存成 Blender 原生 `.blend` 场景，方便你直接查看。原始资产文件保留不变。

转换脚本是 `scripts/haircut_blender_view.py`。日常看模型只需要打开 `.blend`，不用操作脚本。

## 5. 遇到问题时

- **打开后画面是空的：** 先把鼠标移到模型视图区，按 `Home`，确认右上角列表中的两个物体没有被隐藏。
- **完整版打开慢、旋转卡：** 等待加载完成，或改用轻量版。完整版包含约 1,437 万个发丝点，处理负担较大。
- **想回到最开始的状态：** 重新打开对应 `.blend` 文件即可。刚开始只旋转、缩放观察就够了，暂时不用进入编辑模式或修改模型。

看完后，你应该能够确认：**原始资产是一顶怎样的长卷发、发梢落在哪里，以及头发和头肩是否对齐。** 这些就是后面理解剪发前后变化的参照。

## 6. 查看剪后结果

剪后场景的文件位置：

| 文件 | 内容 |
|---|---|
| `runs/blender_after/big_wavy1_after_preview.blend` | 剪后的轻量版，显示与剪前轻量版相同的 12,000 根发丝编号，方便对照 |
| `runs/blender_after/big_wavy1_after_full.blend` | 全部 173,205 根发丝的剪后结果 |

这里对应已经完成的主实验：**剪线位于鼻尖下方 85 mm，至少保留 20 mm 的发丝长度**。达到剪线的发丝会被截短；原本没有达到剪线或受保护的部分会保留，所以并不是每一根都变短。

用前面的 **File → Open（文件 → 打开）** 方法，进入 `runs/blender_after`，先打开 `big_wavy1_after_preview.blend` 即可。剪后头发物体叫 **`Hair_After`**，配套头肩仍叫 **`Bust`**，旋转、缩放和隐藏物体的方法相同。

建议先保存当前工作，再切换剪前、剪后文件观察；也可以再启动一个 Blender 窗口，分别打开两份文件并排查看。**剪前和剪后是独立的场景文件，不要把剪后结果另存为剪前文件的名字。** 两个轻量版使用同一批原始发丝编号，因此它们的差别来自剪发，而不是换了一批抽样发丝。

## 7. 新增：查看短卷发的剪前和剪后

第二套资产 `short_curly1` 也已生成场景。四份文件都已用本机 Blender 5.2.3 后台重新打开验证，日常查看仍只需要 **File → Open**。

| 状态 | 推荐先打开的轻量版 | 完整版 |
| --- | --- | --- |
| 剪前 | [short_curly1_original_preview.blend](runs/blender_short_curly_original/short_curly1_original_preview.blend) | [short_curly1_original_full.blend](runs/blender_short_curly_original/short_curly1_original_full.blend) |
| 剪后 | [short_curly1_after_preview.blend](runs/blender_short_curly_after/short_curly1_after_preview.blend) | [short_curly1_after_full.blend](runs/blender_short_curly_after/short_curly1_after_full.blend) |

轻量版分别显示同一批 12,000 根发丝；完整版保留全部 143,516 根发丝编号。剪前共有 5,452,678 个点，剪后为 5,418,849 个点。

这次短卷发使用与长卷发相同的参数：估计鼻尖下方 85 mm、保护长度 20 mm。实际只有 1,589 根发丝到达并需要截断，所以前后变化较小；大多数原本较短的发丝保持原样。可先看 [前后三视图](runs/pre_astra_001/cases/short_curly_bob/preview/comparison.png)，再旋转场景观察发尾。

剪后的来源是 `runs/pre_astra_001/cases/short_curly_bob/candidates/c02/after.hair`；文件哈希已和场景记录核对。剪前和剪后使用一致的坐标变换、相机、材质、显示半径和抽样编号，均未包含物理回弹。

## 8. 新增：查看柔和发尾版本

针对“剪口过于平整”的问题，已另存一份 `big_wavy1` 柔化结果，整体剪线仍在估计鼻尖下方 85 mm，发尾在基准线附近有小幅长短变化。旧平切文件保留供对照。

| 文件 | 内容 |
| --- | --- |
| [big_wavy1_after_preview.blend](runs/blender_soft_after/big_wavy1_after_preview.blend) | 新柔化轻量版，12,000 根发丝，推荐先看 |
| [big_wavy1_after_full.blend](runs/blender_soft_after/big_wavy1_after_full.blend) | 新柔化完整版，全部 173,205 根发丝 |

在 Blender 中 **File → Open**，进入 `runs/blender_soft_after`，打开轻量版，放大发尾查看即可。旧平切版在 `runs/blender_after`，两版使用相同的抽样编号、相机和显示粗细。新场景已后台重新打开验证。

原理、参数和效果对照见 [自然发尾优化说明](docs/自然发尾优化.md)。这次改变的是实际剪后发丝几何，不是只修改图片；尚未加入物理回弹。

## 9. 新增：模拟 Agent 流程生成的前长后短版本

这一版按预先设计的需求和工具流程执行，经过“保守试剪 → 检查未达目标 → 从原始长发调整重做 → 再检查并选定”，没有接入 Astra。

| 文件 | 内容 |
| --- | --- |
| [big_wavy1_after_preview.blend](runs/blender_simulated_agent_after/big_wavy1_after_preview.blend) | 新方案轻量版，12,000 根发丝，推荐先打开 |
| [big_wavy1_after_full.blend](runs/blender_simulated_agent_after/big_wavy1_after_full.blend) | 全部 173,205 根发丝，11,439,922 个点 |

进入 `runs/blender_simulated_agent_after`，用 **File → Open** 打开轻量版，旋转到侧面看：前部发尾比后部低，形成前长后短的轮廓，发尾有细微长短差。

两份场景都已后台重新打开验证，坐标与选定候选 c02 完全对应。还可直接看 [侧面效果图](docs/handover/evidence/simulated_side.png)，以及 [完整模拟需求、流程和成果](模拟Agent剪发_需求流程与成果.md)。

## 10. 新增：播放剪发过程动画

打开 [haircut_process.blend](runs/haircut_animation_001/haircut_process.blend)，把鼠标放在模型视图区，按 **空格** 播放。按 **Shift + 左箭头** 回到开头，或拖动下方 1～288 帧时间线看每一步。退出相机视角后可用小键盘 **0** 切回。

这份场景播放的是上一节 c02 的“剪前 → 剪刀逐步经过 → 发尾下落 → 最终造型”，并非只有一个静态剪后模型。原生几何节点和关键帧已保存，字体已打包，不需要开启 Python 自动执行。

也可以直接播放 [12 秒 MP4](docs/handover/media/whole_head_haircut.mp4)，观看和复现说明见 [剪发动画指南](剪发动画_观看与复现.md)。

## 11. 新增：分区剪发与动画

这次只修剪后区，前区和左右保留原始长发，仍使用柔和发尾。上一节的全头剪发文件继续保留。

- [分区动画场景](runs/regional_animation_001/haircut_process.blend)：打开后按 **空格** 播放，拖动时间线可看 1～288 帧。橙色是待剪后区，青色是保留区，结束时恢复棕色。
- [最终发型轻量版](runs/blender_regional_after/big_wavy1_after_preview.blend)：12,000 根发丝，适合旋转查看。
- [最终发型完整版](runs/blender_regional_after/big_wavy1_after_full.blend)：全部 173,205 根发丝。
- [直接播放 12 秒 MP4](docs/handover/media/regional_haircut.mp4)。

分区依据原始发束的固定空间位置，并非专业头皮分区；部分卷曲会伸入邻区，颜色因此会有交错。实际剪短后区 24,458 根，其余三区 107,804 根的原生坐标与点数逐位不变。动画是抽样显示，发尾下落为简化示意。详细规则与复现步骤见 [分区剪发：效果与复现](分区剪发_效果与复现.md)。
