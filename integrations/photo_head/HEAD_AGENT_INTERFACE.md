# 组内 Agent 接入头部审阅

当前提供三种 HTTP 适配方式，均在后台调用，网页不直接携带凭据。用户已选择组内 Agent；目前尚未提供其真实地址/协议，因此没有宣称组内服务联调成功。普通手动调整、版本对比与确认可独立使用。

## 配置

在本目录忽略提交的 `reconstruction.local.json` 中保留原重建配置，并增加：

```json
{
  "head_agent": {
    "enabled": true,
    "provider": "team_http",
    "endpoint": "填写组内完整 POST 地址",
    "max_tool_calls": 24,
    "max_candidates": 4,
    "max_turns": 8,
    "timeout": 90
  }
}
```

`endpoint` 必须是完整 HTTP/HTTPS 请求地址，不会自动拼路径、选模型或降级到其他提供者。若需要 Bearer 鉴权，增加 `"api_key_env":"MONOHAIR_HEAD_AGENT_KEY"` 并在启动服务的环境中设置这个变量；配置中仅存变量名。不要把密钥放在地址、网页、Git 或聊天中。服务需继承该环境；改配置后重新打开审阅界面，修改服务环境变量需重启服务。

- `team_http`：下述简单 v1 协议，由组内 Agent 返回受约束的操作计划，本机真实执行。
- `openai_chat`：兼容 Chat Completions 的完整 POST URL，另需组内实际 `model` 名，支持多轮 function tools。
- `openai_responses`：兼容 Responses 的完整 POST URL，另需实际 `model` 名，支持 function_call/function_call_output；使用 `store:false`。

界面“已配置”只说明本机配置格式满足要求，不代表联网、鉴权或模型可用性已验证。实际请求/工具/失败会记录到当前调整中，不用模板结果冒充成功。

## team_http v1

请求体示意（字段结构稳定，数值和工具定义以实际任务为准）：

```json
{
  "schema_version": "1.0",
  "request": "让额头与头皮接缝柔和些，眉眼保持原样",
  "head_summary": {
    "ok": true,
    "candidate": "original",
    "vertices": 100000,
    "faces": 200000,
    "report": {}
  },
  "observations": {"ok": true},
  "tools": [
    {"name": "inspect_head", "description": "...", "inputSchema": {"type":"object"}}
  ]
}
```

`observations` 仅含本次视频观测是否可用及数值摘要；`tools` 含完整七个工具 schema。未发送源视频、完整网格、人脸截图或本机文件路径。组内 Agent 基于请求和工具约束返回：

```json
{
  "schema_version": "1.0",
  "operations": [
    {"type": "scalp_blend", "region": "scalp_seam", "strength": 0.5}
  ],
  "message": "拟调整头皮接缝；请对比候选后确认。"
}
```

仅接受 `schema_version`（可省略，默认1.0）、`operations` 与可选文本 `message`。多个操作依次作用于前一个已选候选，最多 `max_candidates` 个。所有操作先校验，再执行本地 preview → evaluate → compare → select；失败不会安装候选。空列表可用于解释不支持的请求，此次调整显示未生成可采用候选，并保留解释。

允许的操作：

| type | region | 参数和实际作用 |
|---|---|---|
| `scalp_blend` | `scalp_seam` | `strength` 0.05–1，接缝局部平滑及真实肤色融合 |
| `smooth` | `scalp_seam` / `nose` / `cheeks` | `strength` 0.05–1，局部几何平滑 |
| `offset` | `scalp_seam` / `nose` / `cheeks` | `amount_mm` -2–2，`strength` 0.05–1，法线微调 |
| `texture_reproject` | `left_eye` / `right_eye` / `eyebrows` / `lips` | `strength` 0.05–1，使用当前任务真实视频画面修复纹理 |

几何位移最多2毫米；局部纹理不会重建睁眼形状、缺失鼻孔或凭空补拍摄不到的内容。头皮仍是估计补全。

## OpenAI 兼容工具循环

允许的工具是 `inspect_head`、`inspect_observations`、`preview_head_adjustment`、`evaluate_head_revision`、`compare_head_revisions`、`select_review_revision`、`undo_head_adjustment`。输入不能指定文件路径。候选名局限本次会话 `original` 和 `c001` 等；外部版本和任意工具无法执行。模型需生成实际通过检查的候选并选择它，纯文字回复不会算作修复成功。

Agent 仅选择待审阅候选，没有 accept/publish 工具。用户仍需在页面对比，然后点击“进入工作台”。

## 限制与验证

请求上限512 KiB，响应上限2 MiB；禁用重定向；每次 HTTP 请求1–120秒超时；最多16轮、100次工具调用、12个候选（以更小的配置值为准）。取消会终止本次后台进程组。错误不回显远端响应体，Bearer 值会在输出中脱敏，不自动切换提供者。

测试使用本机假 HTTP 服务和模拟几何边界，验证三种协议、实际工具调用路径、鉴权脱敏、无媒体/路径载荷、格式错误、预算、失败与取消路由；不等价于真实组内接口/模型的验收。真实局部几何、纹理修复和工作台衔接已另用已有真实扫描验证。取得组内地址和协议后，应使用真实请求执行一次候选生成、审阅和手动确认。
