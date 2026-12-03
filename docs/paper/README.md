# 论文初稿

《从目标发型反推剪烫流程：发丝级操作模型、反向规划与 Agent 评测》的内部初稿，写成一页学术排版的网页。

- 直接看：用浏览器打开 `index.html`。
- 在线版本：<https://claude.ai/artifact/BigpDC8yfr1DndZWYu9JP9>（私有页面，需要所有者在页面的 Share 菜单里分享后才能打开）。

## 文件

| 文件 | 内容 |
| --- | --- |
| `paper.src.html` | 正文、样式和手绘的方法流程图（图 2）；图表和运行汇总表的位置留了占位符 |
| `build.py` | 生成图 4、图 5 和表 4，填进正文，写出 `index.html` 和 `restyle-paper.html`（在线版本用的片段） |
| `runs.json` | 19 次 Agent 运行的汇总，由 `collect_runs.py` 从 `runs/agent/` 读出 |
| `render_figs.py` | 渲染图 1 和图 3 到 `fig/`，需要 `runs/` 下的方案和各次运行的输出 |
| `fig/` | 图 1 的 6 帧过程画面和图 3 的 5 行四视角渲染 |

改正文只需编辑 `paper.src.html`，然后运行 `python docs/paper/build.py`。

## 状态

- 结果只来自一对发型（big_wavy1 → short_curly1），都是几何预测，没有物理仿真和真实剪烫实验。
- 第 7.5 节指出的两处模型理想化（不烫只定型时丢掉原发的波浪；干剪不限长度、逐根精确）还没有修正。
- Agent 实验每种设置只有 1–3 次运行。
- 30 条参考文献没有逐条核对，投稿前必须核对。
- 图里是带照片纹理的头部扫描，出现了组员的面部，仅限项目组内部使用；对外之前需要本人同意，或用 `render_figs.py --plain` 重新渲染不带照片的版本。
