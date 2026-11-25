# 三视频重建与剪烫染工作台

已合入 `feat/planner-film-restyle-agent@f176ccb`，沿用现有 HAIR LAB 编辑器、画笔、方案草稿、过程回放与算子。上传三段视频后执行真实重建，完成后停在“检查与调整”。选择满意的版本并点击“进入工作台”，才登记和使用该模型。也可选择“使用现有模型”。

## 本机启动

本次真实三视频扫描使用 Apple RealityKit 摄影测量，需要受支持的 Apple Silicon Mac、macOS 及 Xcode Command Line Tools（`xcode-select --install`）。Linux/CUDA COLMAP 不会自动代替该引擎；不支持的环境会显示缺失项并禁止开始。

在仓库根目录准备：

```bash
python integrations/photo_head/restore_models.py
python -m venv .venv-reconstruction
.venv-reconstruction/bin/python -m pip install -r requirements-operations.txt
.venv-reconstruction/bin/python -m pip install -r integrations/photo_head/reconstruction_source/workbench_pipeline/requirements.txt
brew install ffmpeg
```

3DDFA/FaceBoxes 权重可由现有 `reconstruction_source/setup.py` 下载并按 `assets_manifest.json` 校验。需要完整 `assets/` 目录（含 `head_template.obj`、`template_landmarks.json`）以及其上一级的 manifest。还需要现有 MonoHair 子模块中的 `face-parsing.PyTorch` 源码、对应 BiSeNet 19 类权重和 U2Net ONNX 权重；权重与原始视频均不随代码重复提交。请遵守对应上游许可，来源见原源码交付说明。

将 `reconstruction.example.json` 复制为本目录下的 `reconstruction.local.json`，填写本机真实的绝对路径。服务使用的 Python 与重建 Python 可以相同；`python` 字段必须包含上述依赖。也可通过 `HAIR_RECON_CONFIG` 指定配置文件位置。

```bash
.venv-reconstruction/bin/python -m hair_ops serve --root integrations/photo_head --port 8772 --open
```

访问 `http://127.0.0.1:8772/workbench.html`。本机已有依赖和本地配置时可以直接启动，不必重新安装。环境检查包含编译/探测 RealityKit 的实际硬件支持。

## 视频与交互

- 上传同一人物同次拍摄的平视、略高、略低三段 MOV/MP4/M4V；每段最多 1 GiB、0.5–180 秒。建议每段约 30–45 秒，一圈完整且相互重叠。
- 人保持不动、自然表情、睁眼，相机绕头；拍全双耳、后脑、头顶和下巴。光照稳定，避免运动模糊、遮挡及中途切镜。
- 视频上传进度、候选帧数量、有效掩膜数量、引擎进度和模型均来自当前任务。胶片带和环绕照片来自实际抽帧；环绕排列与网格逐步显现是阶段示意，不是引擎内部相机轨迹或逐三角形求解过程。网格产出前不展示伪造的人脸。
- 支持暂停展示动画、白模/照片纹理切换、旋转观察。未知进度显示等待状态；百分比指当前阶段，不是预计总时长。
- 刷新会恢复运行任务；取消会终止整个重建进程组。失败或服务重启中断后可“使用原视频重试”：校验视频 SHA-256，创建新任务，从头计算，保留旧任务诊断。未实现跨阶段计算缓存或断点续算。
- 检查失败的结果不会登记为可编辑资产。完整成功后先审阅，只有明确点击“进入工作台”才采用选中的版本；其他人物的编辑草稿仍按原机制保存。

## 后台与结果

实际链路为：解码与时间戳抽帧 → 清晰度/时间分段筛选 → BiSeNet/U2Net 头部掩膜 → RealityKit 多视角扫描 → 当前人物关键点定向与颈部裁切 → 拟合头壳并保护五官 → 平滑与肤色过渡 → 独立拓扑/GLB 检查 → 当前头皮发根重新配准 → 审阅与局部调整 → 用户确认后登记原资产接口。

每次任务写入 `runs/reconstruction/<uuid>/`，包括输入视频、哈希、实际帧、掩膜、事件 `state.json`、`process.log`、原始扫描和检查报告。用户确认的资产保存于 `assets/head_<uuid>/` 或 `assets/head_<uuid>_<revision>/`，包括照片纹理头模、独立头皮、完整发丝、配准记录及 `asset.json`。任务和生成资产已加入 Git 忽略规则；新接口仅发布登记过的预览产物，输入视频没有下载接口。

约需至少 8 GiB 可用空间；用时取决于素材和机器，界面不承诺固定分钟数。保存历史任务会继续占用空间，删除前请自行备份需要的模型。

## 重建范围

可见面部来自真实多视角扫描和照片纹理；头发下的裸头皮不可见，使用按当前人物拟合的解剖先验补全并融合，仍可能需要人工精修。尺寸按裁切头部约 28 cm 归一化，未经实测。睁眼、嘴唇等局部质量取决于拍摄中的表情一致性；此前某位人物的手工精修不会套用给新人。

试戴头发来自已安装的样例发型，在新头皮上重新拟合，不能称为恢复了视频人物的真实发丝。发根检查采用独立抽样最近表面距离，近头发丝进行了局部穿插修正；这不是完整物理碰撞证明。长卷发样例来源与 CC BY-NC 4.0 许可见本目录原 README。

## 开发验证

```bash
python -m pytest tests/operations -q
node --test tests/operations/*.test.mjs
git diff --check
```

后端任务使用单独的顺序 worker，既有剪烫染算子无需了解重建过程。关键新接口位于 `/api/reconstruction/`；实际预览通过 `/reconstruction/<uuid>/<registered-key>` 提供。服务仍限定为本机使用，不是多人公网部署服务。


## 检查、局部修复与确认

采集、抽帧、重建和审阅共用工作台的浅灰背景、白卡片、深色按钮和字级。原始版本 `r000` 保留不覆盖，调整产生独立候选；失败和取消不替换当前版本。可以旋转、看白模、对比原始版本、撤销、恢复原始和按需试戴样例发型。试戴为最多 1,200 根稀疏预览，完整资产仍保留全部发丝。

支持的真实工具：头皮接缝平滑与肤色融合；鼻部/脸颊/接缝的局部平滑与法线微调（最多 2 mm）；眼睛/眉毛/嘴唇的真实视频局部纹理重投影。修复会保存观测帧、时间戳和对齐误差。缺乏合格画面时明确失败；纹理重投影不会改变眼睑形状或补出缺失鼻孔结构。

调整后检查闭合性、连通性、局部三角形翻转风险、有效照片纹理和 OBJ/GLB 回读；范围外的几何和像素保持原样。头皮形状改变时重新配准发型，单独改脸部纹理时复用已校验的发丝。局部小幅变形检查不是完整全局自交或物理碰撞证明。

点击“进入工作台”提交明确版本 ID。后台阻止采用其他人物、无效、文件发生变化或正在调整的版本；重复确认同一版本不重复安装。登记时包含头部和发丝哈希校验，进入工作台时保留观察方向。Agent 选择候选不等于用户确认。

版本、执行记录和来源保存于任务的 `review.json` 与 `review/<adjustment-id>/`；确认资产的 JSON 声明记录版本 ID。取消会终止所属进程组，包含在主进程退出后仍存在的子进程。服务重启将未完成调整标为中断，并核对任务标识后清理遗留进程组；支持单个本机服务使用同一数据目录，请勿让多个服务同时处理同一任务。

## Agent 接入状态

头部 Agent 与现有理发 Agent 使用独立工具集。工具只能检查、生成候选、评估、对比、选择预览及撤销，不提供“确认进入工作台”工具。工具执行有调用/候选数上限，模型失败不自动改成规则脚本。普通请求只发送用户文字与数值摘要，不发送原视频、完整网格或人脸截图。

用户选择接组内其他 Agent。接口地址和协议需由组内提供；代码不会猜测地址或把测试服务当作真实连接。接口信息和密钥仅放本机配置或环境变量，密钥不填入网页、不提交 Git。提供者配置和返回约定见同目录 `HEAD_AGENT_INTERFACE.md`。

保留 Claude Code/MCP 适配器供已有团队工具使用：本机安装并登录 `claude` 后，在 `reconstruction.local.json` 增加 `head_agent`：

```json
{"head_agent":{"enabled":true,"provider":"claude_code","cli":"claude","model":"haiku","max_tool_calls":24,"max_candidates":4,"timeout":900}}
```

是否存在 CLI、是否填写配置，与模型真实请求是否成功分别记录。开发期间的 CLI 探测返回未登录，没有把模拟客户端测试记为真实 Agent 成功。未连接模型时，手动调整及版本确认仍可使用。

## 审阅接口

在 `/api/reconstruction/jobs/<job-id>` 下：`GET /review` 读取版本和状态；`POST /adjustments` 创建局部调整；`POST /agent` 提交自然语言；`GET /adjustments/<id>` 读取执行记录；`POST /adjustments/<id>/cancel` 取消；`POST /review/select` 选择版本；`GET /review/hair/<revision>` 获取试戴样本；`POST /accept` 明确采用选中版本。选择和确认请求体为 `{"revision_id":"r000"}`，调整请求包含 `base_revision_id` 和受约束的 `operation`。


## 本次验证记录（2026-11-25）

- 最终操作模块回归：285项通过、8项跳过；前端74项通过；编译检查及 `git diff --check` 通过。
- 本轮复用已有真实扫描验证审阅与调整，没有重新声称跑了一次完整视频重建。r001实际局部平滑、r006实际眉毛视频纹理重投影、r007实际头皮融合与发型重新配准均生成独立产物；原版本保留。纹理仍为6144×4096，拓扑不变，纹理修复版本的几何不变。
- 浏览器核对对比、撤销、试戴、明确确认及重启恢复；确认后安装的OBJ/GLB/纹理/头皮四份文件与选定版本哈希一致。既有编辑器的剪发+染发抽样预览完成，未把抽样结果作为全量物理验收。
- 服务在原8772端口独立运行；工作台、catalog和review接口均返回成功。临时8778服务已停止。
- HTTP协议及失败/取消工具路由使用本机模拟服务验证；真实组内接口未配置，等待组内提供地址与协议。没有将Claude未登录探测或模拟服务当成真实Agent调用成功。


## 重建动画与真实记录回放（2026-11-25）

全流程沿用HAIR LAB银灰/白/深墨配色，增加三层观测照片阵列、采集轨道、观测射线、粒子数据流、扫描切片与仪表。照片来自当前任务实际抽帧；空间位置和连线为阶段示意，不是引擎求出的相机轨迹。真实网格产出后才显示从该网格采样的顶点/线框，并按空间高度显现真实表面，照片纹理和白模仍可切换。

在“检查与调整”左侧点击“回放重建过程 ↗”，可查看已有成功任务的实际事件、照片、扫描及最终模型；回放压缩等待时间，显示明确回放标记，可暂停、拖动时间线或跳转阶段。回放只读，不新建计算、不选择候选，也不触发确认。点击“返回检查与调整”，满意后仍需明确点击“进入工作台”。

动画按秒推进，暂停冻结展示时钟；后台计算与数量仍真实更新。隐藏页停止更新；系统减少动画偏好下默认静态显示，可通过阶段选择查看回放。查看几何时保持五官可读；局部调整实际运行时增加轻扫描提示。照片/粒子/顶点显示有数量上限，切换人物或重新加载会清理旧资源。

本次安装技能：Emil Kowalski的animate/choreograph，GSAP官方core/timeline/performance，CloudAI-X的threejs-shaders/animation；技能位于本机Codex目录，不作为项目依赖提交。运行时使用本地托管GSAP3.15.1 ESM，来源、包完整性及文件哈希见 hair_ops/web/vendor/GSAP-SOURCE.json，原许可声明保留。无需CDN、React或WebGPU升级。

验证：80项前端测试通过，10项相关HTTP/版本测试通过；浏览器用已有真实任务验证照片阵列、网格/照片表面、暂停/恢复、阶段跳转、返回审阅与明确进入工作台。桌面和390像素手机布局已检查。系统减少动画的时钟分支有自动化验证，未修改本机系统设置来强制该偏好；未声称重跑整套摄影测量或实测固定60fps。
