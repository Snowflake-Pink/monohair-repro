# 本次交接的验证记录

日期：2026-10-24。对应交接分支 `codex/agent-haircut-handover`。

## 本次完成的检查

| 检查 | 实际结果 |
| --- | --- |
| 完整 Python 测试 | **392 passed**，0 失败，耗时约 79 秒 |
| 新准备脚本专项检查 | 上述测试中含 14 项，覆盖真实小模型重建、完整复用、残缺结果保护、目标变化、损坏文件和跨机器路径 |
| 前端语法 | `app.js`、`viewer.js` 的 `node --check` 通过 |
| 新目录完整重建 | 从 Git 暂存内容导出代码，只补六个原始输入和资产配置，没有复制旧 `runs/`；六组任务全部从零生成 |
| 基础方案库 | 10 个基础预设均可用：两个原始资产与八个历史剪后方案 |
| 结果一致性 | 八个已交付剪后文件的 SHA-256 与原成果一致，即整文件逐字节相同；剪短根数及 pass / fail / partial 状态一致 |
| 原始输入保护 | 六个原始资产文件重建前后的 SHA-256 一致 |
| 浏览器运行 | 新目录的服务独立启动于本机临时端口；加载默认后区案例并拖到第 132 帧，重启后加载短卷发齐剪案例；浏览器未记录错误 |
| 展示材料 | 12 份精选历史材料与本机原产物逐份比对哈希，一致 |
| 两个本地交接 ZIP | 全部条目 SHA-256 核对与 ZIP 完整性检查通过 |
| 模型调用 | 本次全部步骤的 `model_calls=0`、`api_called=false` |

完整测试命令：

```powershell
python -m pytest -q --basetemp .test_tmp_handover_full_001 --junitxml runs/handover_20261024/tests_full.xml
node --check web/haircut-demo/app.js
node --check web/haircut-demo/viewer.js
```

本次测试的机器可读记录为 [tests_handover_392.xml](evidence/tests_handover_392.xml)。[tests_previous_378.xml](evidence/tests_previous_378.xml) 是前一阶段留下的 378 项测试记录。

## 新目录具体怎样验证

将当次 Git 暂存内容导出到一个全新目录，解压本次资产包，然后在新目录执行：

```powershell
python scripts/haircut_preflight.py --asset-config assets/big_wavy1/asset.json --asset-config assets/short_curly1/asset.json --out runs/handover_preflight.json
python scripts/haircut_demo_prepare.py --report runs/handover_prepare.json
```

预检 `status=ready`、`blocking_count=0`。准备脚本从 2026-10-24 22:08:51 运行到 22:21:47（北京时间），约 **12 分 56 秒**，包含生成和独立复核。不同机器耗时会变化。这次没有重新下载或重建 MonoHair，也没有使用上游权重、Blender 或旧显示缓存。

之后核对了新目录全部 10 个预设的可用性，将八个剪后文件与历史 SHA-256 比较，并确认各方案的目标路径都指向新目录。[逐份文件核验记录](fresh_directory_verification.json) 已去除本机绝对路径，可随分支阅读。

最后启动新目录的网页服务，实际查看真实头模、长卷发和后区剪发的第 132 帧。下图来自这次新目录运行：

![新目录中恢复的 Demo 与后区过程动画](evidence/fresh_directory_demo.jpg)

随后重启服务并切换到短卷发，三个预设均可选择，齐剪结果显示实际剪短 1,589 根。见 [浏览器核对记录](browser_verification.json) 和 [短卷发截图](evidence/fresh_short_curly.jpg)。本次临时服务已停止，原电脑之前运行的 Demo 保留。

本机验证环境：Windows、Python 3.13.9、NumPy 2.3.5、SciPy 1.16.3、Matplotlib 3.10.6。已有 Blender 展示包是在此前通过 Blender 5.2 核验的场景基础上打包，本次没有重新渲染 288 帧。

## 提交范围

本次提交包含代码、测试、结构化目标、输入配置、交接和历史文档、精选图片与两个 MP4。原始 `.hair` / `.obj`、完整 `runs/`、测试缓存、Blender 场景及交接 ZIP 保留在本地，由资产包交接或在接手电脑重建。没有提交 `third_party/MonoHair` 内已有的未提交内容。

自己的新增文件通过空白检查；保留的 Three.js 上游文件有一处原有缩进提示，未为清理空白而改动第三方代码。
