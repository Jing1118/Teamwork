# ProCode Workflow · 多智能体开发编排器

> 配套工程文档与配置指南请看根目录 **[工程笔记.md](../工程笔记.md)** 与 **[LLM接入说明.md](../LLM接入说明.md)**；6 个跨领域实测项目成品位于根目录 **[六项目源码交付包-新版](../六项目源码交付包-新版)**，完整 6 模块社团活动报名与签到平台成品包为 **[社团活动报名与签到管理平台-源码交付.zip](../社团活动报名与签到管理平台-源码交付.zip)**。

---

## 一、目录结构

```text
workflow/
├── backend/                     # Python 后端（仅标准库即可启动；接真实大模型需 pip install "openai>=1.50,<2"）
│   ├── main.py                  # HTTP 服务与全链路装配入口（默认 8000 端口）
│   ├── engine.py / graph.py / state.py / view.py
│   │                            # 8 态状态机、DAG 任务图、并行调度、停滞检测与画布投影
│   ├── gate.py / router.py / verdict.py
│   │                            # 3 道人工审批门、E0–E7 错误分级回退、确定性/LLM 判据分离
│   ├── requirement.py / plan_review.py / gap_fill.py / agents.py
│   │                            # 多角色需求讨论、SRS 文档生成、5 路并发评审补全与智能体池
│   ├── generic_spec.py          # 通用规格蓝图抽取（4 大产品形态 + 按需登录 + 领域状态与种子）
│   ├── generic_codegen.py       # 零依赖应用底座（SQLite 建表/补列/一次性种子）+ 业务模块生成与校验
│   ├── business_baseline.py     # 复杂多表联动业务的确定性基线实现（按路由兼容按需挂载，跨项目零串扰）
│   ├── ai_web.py / visual_web.py
│   │                            # AI 五段式前端生成、静态与 Node 烟测、通用多形态骨架透明降级
│   ├── self_heal.py             # 报错回传 → AI 自动修改源码 → 复测闭环（最多 8 轮）
│   ├── browser_check.py         # 真实无头 Chrome 端到端交互门禁（登录态同步/CRUD/防泄漏/防重复）
│   ├── change.py / ai_edit.py / eventbus.py
│   │                            # 动态变更管理、AI 一句话改图、事件总线与审计轨迹
│   ├── config.py / llm.py       # 配置热加载（llm_config.json / benchmark_config.json）与 LLM 适配
│   ├── selftest.py              # 核心模块统一自测（97 项断言全绿）
│   └── artifacts/               # 运行产物、审计台账与通用前端骨架（ai_web_last/generic_web_skeleton.json）
├── frontend/                    # Vue 3 + Vite + Vue Flow 可视化编排工作台（默认 5173 端口）
│   └── src/
│       ├── api.js               # 前后端统一 HTTP 出口
│       ├── App.vue              # 三栏工作台、审批流、测试看板、审计弹窗与轮询
│       └── components/          # 画布 Canvas、任务列表、详情与产物台账、AI 编排助手、需求面板等
├── tools/
│   └── ui_smoke.mjs             # CDP 前端界面冒烟脚本
└── docs/                        # 历史接口对接说明
```

---

## 二、快速启动

推荐直接双击根目录 **`启动.bat`**（自动拉起前后端并打开浏览器）；关闭服务双击 **`停止.bat`**。

如需在终端手动启动：

```powershell
# 1) 启动后端（默认 8000 端口）
cd workflow\backend
python main.py

# 2) 启动前端（另开终端，默认 5173 端口）
cd workflow\frontend
npm install      # 仅首次需要
npm run dev
```

打开 `http://127.0.0.1:5173/` 后，右上角显示 **后端在线** 即就绪。

---

## 三、核心自测与验证命令

```powershell
# 编排器核心模块自测（97/97，耗时 < 1 秒）
cd workflow\backend
python selftest.py

# 检查大模型与健康状态
# 浏览器访问 http://127.0.0.1:8000/api/health
```

---

## 四、核心接口总览

| 前端方法（`api.js`） | 后端接口 | 说明 |
| --- | --- | --- |
| `health()` | `GET /api/health` | 后端状态与大模型连通性检查 |
| `getGraph()` | `GET /api/graph` | 获取任务图、画布投影、阶段进度与状态汇总 |
| `generateRequirement()` | `POST /api/requirement/generate` | 多智能体讨论生成规范 SRS 文档 |
| `run()` / `runFromDoc()` | `POST /api/run` | 从需求文档构建五阶段任务图并启动 |
| `startScheduler/stopScheduler` | `POST /api/scheduler/*` | 启动、暂停、单步调度 |
| `aiEdit()` | `POST /api/ai-edit` | 一句话自然语言动态改图（插入/重做/换 Agent/加阶段等） |
| `approveGate / rejectGate` | `POST /api/gate/:id/*` | 3 道人工审核门放行或打回重做 |
| `rerunTests()` | `POST /api/test/rerun` | 重跑分层 `unittest` 并回写节点状态 |
| `getArtifacts()` | `GET /api/artifacts` | 产物台账与问题清单查询 |

---

## 五、设计原则与边界

- **AI 与底座职责分离**：配置真实大模型后，需求分析、规格蓝图、后端业务、前端五段式界面与失败自修复均由 Prompt 驱动大模型执行；任务调度、零依赖运行底座与真实 Chrome 验收由确定性代码把关。
- **诚实溯源与透明兜底**：离线模式或大模型限流/超时时，自动降级为通用多形态骨架并完成交付，同时在 `web/design_meta.json` 与 `ai_code_manifest.json` 中如实记录每个文件的真实来源。
- **适用范围**：面向绝大多数普通单体 Web 信息系统（卡片流门户、工单看板、预约排期、企业后台台账）；强外部生态集成（真实支付、短信网关、3D/音视频、分布式微服务）需在生成工程基础上二次扩展。
