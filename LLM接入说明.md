# 接入真实大模型说明（最新版）

本编排器支持两种运行模式：
- **在线全 AI 模式（`llm_mode: "openai"`）**：由四套核心 Prompt 驱动真实大模型完成多角色需求讨论、设计蓝图抽取、后端业务代码编写、前端五段式界面生成与测试失败自动修复。
- **离线 / 兜底模式（`llm_mode: "mock"`，或未填密钥 / 遇到 429 限流超时）**：无需联网、不花钱，自动使用规则规格与通用多形态前端骨架跑通全流程，并在生成工程的 `web/design_meta.json` 与 `ai_code_manifest.json` 中如实标注来源。

---

## 一、配置文件位置（改一个文件即可）

配置文件路径：

```text
workflow\backend\llm_config.json
```

默认内容如下：

```json
{
  "llm_mode": "mock",
  "openai_api_key": "",
  "llm_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
  "llm_model": "qwen-plus",
  "timeout": 60
}
```

只需修改三处：
1. 将 `"llm_mode"` 改为 `"openai"`；
2. 将 `"openai_api_key"` 填入你的真实 API 密钥（系统会自动校验是否为占位符、含中文或过短）；
3. 按你所选模型厂商核对 `"llm_base_url"` 与 `"llm_model"`。

> **热加载生效**：后端 `config.py` 已支持按文件修改时间自动热加载 `llm_config.json`，改完保存即可生效，无需重启后端（若界面已打开，也可直接在工作台右上角模型配置处核对）。

---

## 二、常见兼容 OpenAI 协议的厂商对照表

| 厂商 | 接口地址 `llm_base_url` | 推荐模型 `llm_model` | 说明 |
| --- | --- | --- | --- |
| 智谱 BigModel | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` / `glm-4-plus` | 本项目实测验证，支持 OpenAI 兼容协议 |
| 通义千问（百炼） | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` / `qwen-max` | 国内访问稳定 |
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` | 性价比高（代码生成请用 chat，避免推理模型占满输出预算） |
| 火山方舟 / 豆包 | `https://ark.cn-beijing.volces.com/api/v3` | 你的推理接入点 ID（如 `ep-xxxxxxxx`） | 模型名填接入点 ID |
| Kimi（Moonshot） | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` | 标准 OpenAI 兼容接口 |

**依赖安装（首次使用执行一次即可）**：

```powershell
cd workflow\backend
pip install "openai>=1.50,<2"
```

> 请安装 `1.x` 版本（不要装 `3.x`，避免底层 `httpx2` 依赖冲突）。

---

## 三、如何确认大模型已接通

启动编排器后，浏览器访问健康检查接口：

```text
http://127.0.0.1:8000/api/health
```

检查返回 JSON 中的 `llm` 字段：
- `mode`：应为 `"openai"`
- `key_configured`：应为 `true`
- `real_enabled`：为 `true` 表示真实模型已成功启用；为 `false` 表示密钥无效或仍处于 `mock` 模式。

---

## 四、进阶配置（可选）

### 1. 环境变量覆盖（优先级高于 `llm_config.json`）

| 配置项 | 环境变量名 | 默认值 |
| --- | --- | --- |
| 运行模式 | `LLM_MODE` | `mock`（设为 `openai` 启用真实模型） |
| API 密钥 | `OPENAI_API_KEY` | 空 |
| 接口地址 | `LLM_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| 主模型名 | `LLM_MODEL` | `qwen-plus` |
| 请求超时（秒） | `LLM_TIMEOUT` | `60` |
| 前端专用加强模型 | `FRONTEND_LLM_MODEL` | `glm-4-plus`（当主模型含 `flash` 时，前端优先尝试更强模型，失败自动回退主模型） |
| 全运行时 AI 编写 | `AI_RUNTIME` | 默认关闭；设为 `1` 时连底层 `server.py / db.py` 也交由 AI 编写 |

PowerShell 临时设置示例：

```powershell
$env:LLM_MODE = "openai"
$env:OPENAI_API_KEY = "sk-你的真实密钥"
$env:LLM_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
$env:LLM_MODEL = "glm-4-flash"
```

### 2. Benchmark 独立裁判模型（可选）

测试节点跑完真实 `unittest` 后，可由独立裁判模型给出质量评分与改进建议（**只做建议，不误杀已全绿的确定性测试**）。配置文件位于：

```text
workflow\backend\benchmark_config.json
```

未单独配置或 `enabled: false` 时，默认复用主模型配置。

---

## 五、常见问题排查

| 现象 | 原因与处理方式 |
| --- | --- |
| 仍然走离线兜底 / 没调真实模型 | 检查 `/api/health` 的 `real_enabled` 与 `key_status.reason`，确认已装 `openai` 1.x、模式为 `openai` 且密钥无中文/占位符 |
| 报错 `429 余额不足或无可用资源包` | 账号额度耗尽或触发并发限流；前端生成会在连续失败后自动提前透明降级，补充额度后重跑即可 |
| 报错 `401` / 鉴权失败 | API Key 填错或未开通对应模型权限 |
| 报错 `404` / 模型不存在 | `llm_model` 与 `llm_base_url` 不匹配，对照第二节表格核对 |
| 生成阶段出现测试失败 | 编排器会自动把报错回传 `self_heal.py` 连续修复（最多 8 轮）直至单测与 Chrome 验收通过 |

---

## 六、安全提醒

- 切勿把填有真实 `openai_api_key` 的 `llm_config.json` 直接打包外发或上传公开仓库；分享交付包前请确认已清空密钥。
- 生成的最终独立项目源码包（如 `六项目源码交付包-新版/`）运行期**完全不依赖大模型与外网**，也绝不包含你的任何 API 密钥。
