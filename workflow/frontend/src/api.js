/**
 * api.js —— 角色 F：前后端 API 对接层
 *
 * 唯一出口：全组前端只通过本文件访问后端，组件里不出现 fetch。
 * 默认走同源 /api，由 vite.config.js 的 proxy 转发到 A 的 FastAPI/标准库服务
 * （http://127.0.0.1:8000）。跨域部署时用 VITE_API_BASE 覆盖。
 *
 * 契约来源：A 的《A 模块对接说明》第四节（7 个契约接口）+ 第五/六节（canvas/tasks）。
 */

const BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/+$/, '')

/** 统一错误：带上 HTTP 状态码，方便界面区分「后端没启动」和「业务拒绝」。 */
export class ApiError extends Error {
  constructor(message, status = 0, body = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.body = body
  }
}

// 默认 30s：后端为长任务多线程服务，部分 GET/POST 会触发真实模型或大文件处理；
// 关键 LLM 接口再单独放宽到 120~600s，避免把慢响应误报成「后端未连接/超时」。
async function request(path, { method = 'GET', body = null, timeout = 30000 } = {}) {
  const controller = new AbortController()
  let timedOut = false
  const timer = setTimeout(() => { timedOut = true; controller.abort() }, timeout)
  try {
    const response = await fetch(BASE + path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal
    })
    const text = await response.text()
    let data = {}
    try {
      data = text ? JSON.parse(text) : {}
    } catch {
      data = { raw: text }
    }
    if (!response.ok) {
      throw new ApiError(data.error || `HTTP ${response.status}`, response.status, data)
    }
    return data
  } catch (error) {
    if (error.name === 'AbortError') {
      const secs = Math.round(timeout / 1000)
      throw new ApiError(`请求超时（${path}，已等待 ${secs}s）：后端可能仍在执行长任务，请稍后重试；若持续超时请检查后端日志`, 0)
    }
    if (error instanceof ApiError) throw error
    throw new ApiError('无法连接后端（请确认 python main.py 已启动）', 0)
  } finally {
    clearTimeout(timer)
  }
}

export const api = {
  /* ------------------------- 基础 / 全量图 ------------------------- */

  /** 装配状态：B/C 是否在线、FAST 模式、图版本号
   *  放宽到 30s：真模型长任务执行期间 health 偶有排队，10s 会把在线误判成离线。 */
  health: () => request('/health', { timeout: 30000 }),

  /**
   * 五合一载荷：{ graph, canvas, tasks, phases, progress, state, available }
   * 一次请求同时喂饱 D 的画布、E 的面板、F 的进度与状态栏。
   */
  // 后端全量图包含进度/产物/门禁聚合，实测可能接近 10s；
  // 默认 10s 会把成功响应误判成超时，hence 单独放宽到 60s。
  getGraph: () => request('/graph', { timeout: 60000 }),

  /** 软件工程 10 讲逐项对齐数据（PPT 每一项 → 项目落点） */
  getAlignment: () => request('/alignment'),

  /** 只要画布投影（D 的 loadGraph 可直接消费） */
  getCanvas: () => request('/canvas', { timeout: 60000 }),

  /** 只要扁平任务列表（E 的 tasks 直接替换） */
  getTasks: () => request('/tasks', { timeout: 60000 }),

  /* ------------------------- 编排入口 ------------------------- */

  /**
   * 输入需求文本，重建任务图；autoStart=true 时自动开始调度
   */
  run: (input = '', { autoStart = false, sync = false, maxRounds = 500, codegenMode = 'auto' } = {}) =>
    request('/run', {
      method: 'POST',
      timeout: 300000,
      body: { input, auto_start: autoStart, sync, max_rounds: maxRounds, codegen_mode: codegenMode }
    }),

  /**
   * 问题2/6：把「统一模板需求文档」交给编排器 → 解析建图；
   * 问题5：后端默认会跑方案验证（validate_plan），响应里带 plan_report。
   * codegenMode 统一为 llm：规格、业务代码与前端全部由 AI 调用 API 逐步生成，无模板路径
   */
  runFromDoc: (requirementDoc = '', { autoStart = false, maxRounds = 500, codegenMode = 'auto', changeId = '' } = {}) =>
    request('/run', {
      method: 'POST',
      timeout: 300000,
      body: {
        requirement_doc: requirementDoc,
        auto_start: autoStart,
        validate_plan: true,
        max_rounds: maxRounds,
        codegen_mode: codegenMode,
        change_id: changeId
      }
    }),

  /**
   * 新需求：AutoGen 0.2 GroupChat 共识评审会生成需求文档（统一模板 SRS-UNIFIED-V1）。
   * 不再是「分析师→评审→汇编」的串行流水线：多角色在同一场群聊里提案、
   * 质询、修订、复评，分歧清零后由评审主席宣布共识；轮次耗尽则主席裁决。
   *
   * 返回 { doc, trace, workitems_preview, summary, meeting, meeting_id, framework,
   *        consensus, transcript, disagreements, minutes, agenda, joint_meeting }
   * consensus.method = 'unanimous'（分歧清零）| 'chair_ruling'（主席裁决）
   * transcript 每项含 round / speaker / speaker_name / stance / item_id / content
   */
  generateRequirement: ({ points = [], text = '', scale = 'standard', title = '新项目',
                          includePlanReview = false, meetingConfig = {}, useAutogen = true } = {}) =>
    request('/requirement/generate', {
      method: 'POST',
      timeout: 600000,
      body: {
        points, text, scale, title,
        include_plan_review: includePlanReview,
        meeting_config: meetingConfig,
        use_autogen: useAutogen
      }
    }),

  /**
   * 一次「需求设计 + 方案验证」联合大评审会（用户新需求的主入口）。
   * 两段议程在**同一场 GroupChat** 里讨论并一起收敛，随后：
   *   共识 SRS → 统一模板解析 → 重建任务图 → 方案验证复用同一次会议结论。
   * 除 generateRequirement 的字段外，还返回 plan_report 与最新 graph/canvas/tasks。
   *
   * meetingConfig 可传 { max_round, force_adjudication, llm_mode }；
   * force_adjudication=true 可演示「轮次耗尽 → 主席裁决」并产生未决项。
   */
  runConsensusMeeting: ({ points = [], text = '', scale = 'standard', title = '新项目',
                          meetingConfig = {}, useAutogen = true, codegenMode = 'auto' } = {}) =>
    request('/meeting/review', {
      method: 'POST',
      timeout: 300000,
      body: { points, text, scale, title, meeting_config: meetingConfig,
              use_autogen: useAutogen, codegen_mode: codegenMode }
    }),

  /** 问题5：方案验证评审会；传入 meeting 可复用联合会议结论，不再另开一场 */
  validatePlan: (meeting = null) =>
    request('/plan/validate', { method: 'POST', timeout: 120000,
                                body: meeting ? { meeting } : {} }),

  /**
   * 4 步流水线①–③：代码探底 + 影响面分流 + 多 Agent 多轮评审，仅产出统一模板 SRS，
   * 不生成技术文档（技术文档在人工确认 SRS 后由 generateTechDocs 生成）。
   */
  discussRequirement: ({ points = [], text = '', scale = 'standard', title = '新项目',
                         meetingConfig = {} } = {}) =>
    request('/requirement/discuss', {
      method: 'POST',
      // 多 Agent 多轮真实模型评审：实测可能超过 120s，不能再按“后端没启动”误报超时。
      timeout: 600000,
      body: { points, text, scale, title, meeting_config: meetingConfig }
    }),

  /**
   * 4 步流水线③：人工修订 → 重新召开多 Agent 评审 → 重写 SRS（新版文档）。
   * 人工修改只作为修订指令：后端会补全缺口、重新讨论，而不是只给建议。
   * 返回 { doc, status, directives, coverage, diff, rounds, transcript,
   *        findings, consensus, awaiting_human, ... }
   * status = 'converged'（已生成新版，可生成技术文档）| 'awaiting_human'（未收敛）
   */
  amendRequirement: ({ baseDoc = '', editedDoc = '', title = '新项目', changeId = '',
                       grounding = null, triage = null, modules = null, meetingConfig = {},
                       confirmRemovals = false } = {}) =>
    request('/requirement/amend', {
      method: 'POST',
      timeout: 300000,
      body: {
        base_doc: baseDoc, edited_doc: editedDoc, title, change_id: changeId,
        grounding, triage, modules,
        meeting_config: meetingConfig, confirm_removals: confirmRemovals
      }
    }),

  /** 4 步流水线④：基于人工确认后的 SRS 派生技术文档包 + 写入门禁 + 一致性门禁 + SHA-256 冻结。 */
  generateTechDocs: ({ doc = '', title = '新项目', changeId = '', grounding = null,
                       triage = null, modules = null, humanConfirmed = true } = {}) =>
    request('/techdoc/generate', {
      method: 'POST',
      timeout: 600000,
      body: { doc, title, change_id: changeId, grounding, triage, modules,
              human_confirmed: humanConfirmed }
    }),

  /* ------------------------- 五类动态变更 ------------------------- */

  /** INSERT：插入任务。payload 为 TaskNode 字段（id 可省，后端自动编号） */
  insertTask: (payload) => request('/task', { method: 'POST', body: payload }),

  /** MODIFY：修改任务字段；cascadeRedo=true 时下游一起回退；relink=true 允许重写 deps */
  updateTask: (taskId, fields, cascadeRedo = false, relink = false) =>
    request(`/task/${encodeURIComponent(taskId)}`, {
      method: 'PUT',
      body: { fields, cascade_redo: cascadeRedo, relink }
    }),

  /** CANCEL：删除任务（后端等价于取消 + 下游闭包） */
  deleteTask: (taskId) =>
    request(`/task/${encodeURIComponent(taskId)}`, { method: 'DELETE' }),

  /** REDO：重做任务，返回 affected 下游闭包 */
  redoTask: (taskId) =>
    request(`/task/${encodeURIComponent(taskId)}/redo`, { method: 'POST' }),

  /** 调度图逐节点 AI 诊断 + 回退重做 */
  nodeRepair: (taskId, payload = {}) =>
    request('/node/repair', { method: 'POST', body: { task_id: taskId, ...payload }, timeout: 180000 }),

  /** CANCEL：取消任务（保留动作语义，便于演示区分） */
  cancelTask: (taskId) =>
    request(`/task/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }),

  /** INVOKE：临时调用某类智能体，生成一次性 P0 任务 */
  invokeAgent: ({ agentType = 'doc', name = '', deps = [], artifact = '' } = {}) =>
    request('/invoke', {
      method: 'POST',
      body: { agent_type: agentType, name, deps, artifact }
    }),

  /**
   * AI 辅助编辑：自然语言 → 结构化变更。
   * 返回 { reply, action, confidence, changes, affected, results, ...图数据 }
   */
  // AI 编排助手会真实调用 LLM 做验收/诊断/改流程，耗时通常 20~60s，
  // 必须放宽超时，否则会把成功响应误判成「请求超时（已等待 10s）」。
  aiEdit: (text) => request('/ai-edit', { method: 'POST', body: { text }, timeout: 300000 }),

  /** 主动自诊断：翻任务图/台账/事件/产物，定位出问题的点 */
  diagnose: (text) => request('/diagnose', { method: 'POST', body: { text }, timeout: 180000 }),

  /** 一键执行诊断建议的修复操作 */
  diagnoseFix: (ops) => request('/diagnose/fix', { method: 'POST', body: { ops }, timeout: 180000 }),

  /** 成果验收：对照 SRS 业务规则/验收标准评审 final_project */
  reviewArtifact: (text = '') =>
    request('/artifact/review', { method: 'POST', timeout: 180000, body: { text } }),

  /** 按验收意见修订成果：写修订记录并重做对应编码任务 */
  reviseArtifact: (instruction, gap = null) =>
    request('/artifact/revise', {
      method: 'POST', timeout: 120000, body: { instruction, gap }
    }),

  /** 失败用例一键修：真模型诊断根因 + 排入重做 */
  fixTests: (failures = null, instruction = '') =>
    request('/test/fix', {
      method: 'POST', timeout: 180000, body: { failures, instruction }
    }),

  /** 一键修到全绿：默认逐条核销（失败入台账→只返工未关闭项→真实测试销项）；
   *  mode='bulk' 可退回整包 REDO（用于 benchmark 对照）。 */
  fixAndVerify: (maxIterations = 3, instruction = '', mode = 'ledger') =>
    request('/test/fix-and-verify', {
      method: 'POST', timeout: 300000, body: { max_iterations: maxIterations, instruction, mode }
    }),

  /** 真实重跑测试节点：子进程真跑 unittest + 内嵌 Benchmark 模型裁判 */
  rerunTests: (taskId = '') =>
    request('/test/rerun', {
      method: 'POST', timeout: 300000, body: { task_id: taskId }
    }),

  /** AI 自修复闭环台账 */
  selfHealStatus: () => request('/self-heal', { timeout: 20000 }),
  /** 立即把真实报错回传 AI，改源码并复测到通过 */
  runSelfHeal: () => request('/self-heal', { method: 'POST', timeout: 600000, body: {} }),

  /** 自然语言描述想优化什么 → 真模型出方案 → 排入重做 */
  optimizeArtifact: (text) =>
    request('/artifact/optimize', {
      method: 'POST', timeout: 150000, body: { text }
    }),

  /* ---------------- 标准化测试（Benchmark 裁判内嵌在测试节点） ---------------- */

  /** PPT08 标准化测试视图：测试矩阵 / Bug 生命周期 / 严重性 / 错误分级 */
  standardTest: () => request('/test/standard', { timeout: 20000 }),

  /** 标准评测台：评测集 / 历史报告 / 读取报告 / 运行评测 */
  benchmarkCases: () => request('/benchmark/cases', { timeout: 20000 }),
  benchmarkReports: () => request('/benchmark/reports', { timeout: 20000 }),
  benchmarkReport: (id) => request('/benchmark/report/' + encodeURIComponent(id), { timeout: 20000 }),
  benchmarkRun: (runs = 3, offline = false) =>
    request('/benchmark/run', {
      method: 'POST', timeout: 600000, body: { runs, offline }
    }),

  /* ---------------- 缺陷台账 + 逐条核销（v15，接口保留）---------------- */

  /** 查看缺陷台账（稳定编号 + 状态 + 核销率） */
  getFindings: () => request('/findings', { timeout: 15000 }),

  /** 逐条标记状态：closed/unresolved/regressed/deferred */
  setFindingStatus: (id, status, note = '') =>
    request('/findings/status', {
      method: 'POST', timeout: 20000, body: { id, status, note }
    }),

  /** 真模型按原编号逐条复审当前源码 */
  reverifyFindings: (ids = null, extra = '') =>
    request('/findings/reverify', {
      method: 'POST', timeout: 180000, body: { ids, extra }
    }),

  /** 只对未关闭缺陷排入返工（替代整包 REDO） */
  reworkFindings: () =>
    request('/findings/rework', { method: 'POST', timeout: 120000 }),

  /* ------------------------- 事件与状态 ------------------------- */

  /** 事件增量同步：记住上次的 seq，只取新增，避免全量拉取 */
  getEvents: (since = 0, limit = 200) =>
    request(`/events?since=${since}&limit=${limit}`),

  /** 调度器快照：round / running_now / 8 态统计 / 收敛状态 */
  getState: () => request('/state'),

  /** 智能体池并发占用（B 的 pool_status） */
  getPool: () => request('/pool'),

  /* ------------------------- 调度控制（演示用） ------------------------- */

  startScheduler: ({ sync = false, maxRounds = 500 } = {}) =>
    request('/scheduler/start', { method: 'POST', body: { sync, max_rounds: maxRounds } }),

  stepScheduler: (rounds = 1) =>
    request('/scheduler/step', { method: 'POST', body: { rounds } }),

  stopScheduler: () => request('/scheduler/stop', { method: 'POST' }),

  /** 回到干净的 18 任务初始态 */
  reset: (tasks = null) => request('/reset', { method: 'POST', body: tasks ? { tasks } : {} }),

  /** 运行轨迹复盘 */
  getTrace: (limit = 100) => request(`/trace?limit=${limit}`),

  /* ------------------------- 产物（落盘文件 / 问题台账） ------------------------- */

  /** 全部产物索引 + 问题台账 */
  getArtifacts: () => request('/artifacts'),

  /** 读取单个产物文件文本（path 为后端返回的 rel） */
  getArtifactFile: (path) =>
    request(`/artifact/file?path=${encodeURIComponent(path)}`),

  /** 下载单个产物文件（二进制 blob，浏览器直接保存） */
  downloadArtifact: (path) =>
    downloadBlob(`/artifact/download?path=${encodeURIComponent(path)}`),

  /** 打包下载最终工程（final_project 整个目录打成 zip） */
  downloadPackage: () => downloadBlob('/artifact/package'),

  /* ------------------------- v11：设计规格 / 人工门禁 / 演示 ------------------------- */

  /** 当前 DesignSpec（实体/API/页面/文件计划） */
  getSpec: () => request('/spec'),

  /** 人工门禁列表（pending 为待审批） */
  getGates: () => request('/gates'),

  /** 人工门审批包：7 项证据（生成物/需求依据/自动检查/不确定项/风险影响/可修改项/动作后果）+ 审计 */
  getGatePacket: (taskId) =>
    request(`/gates/${encodeURIComponent(taskId)}/packet`, { timeout: 20000 }),

  /** 审批人工门：decision=approve|reject|terminate */
  decideGate: (taskId, decision, comment = '', by = '人工') =>
    request(`/gate/${encodeURIComponent(taskId)}/${decision}`, {
      method: 'POST', body: { comment, by }, timeout: 30000
    }),

  /** 缺项诊断：缺什么 / 依据 / 怎么补 */
  getGaps: () => request('/gaps', { timeout: 20000 }),

  /** 一键补齐缺项：并发真实调用模型生成补齐内容并落盘（含调用证据） */
  fillGaps: (payload = {}) =>
    request('/gaps/fill', { method: 'POST', body: payload, timeout: 420000 }),

  /** 节点审计台账（9 要素） */
  getAudit: (limit = 200) => request(`/audit?limit=${limit}`, { timeout: 20000 }),
  getAuditRecord: (taskId) =>
    request(`/audit/${encodeURIComponent(taskId)}`, { timeout: 20000 }),

  /** Benchmark 模型 API 状态 / 保存配置 / 测试连接 / 立即评测 */
  benchmarkStatus: () => request('/benchmark/status', { timeout: 20000 }),
  saveBenchmarkConfig: (cfg) =>
    request('/benchmark/config', { method: 'POST', body: cfg, timeout: 30000 }),
  testBenchmark: () => request('/benchmark/test', { method: 'POST', body: {}, timeout: 60000 }),
  evalBenchmark: (limit = 3) =>
    request('/benchmark/eval', { method: 'POST', body: { limit }, timeout: 300000 }),

  // 流水线基准评测（Process Benchmark）：对整条生成流水线打分
  processbenchSpec: () => request('/processbench/spec', { timeout: 20000 }),
  processbenchRun: (withJudge = false) =>
    request('/processbench/run', { method: 'POST', body: { with_judge: !!withJudge }, timeout: 300000 }),
  processbenchReports: () => request('/processbench/reports', { timeout: 20000 }),
  processbenchReport: (id) => request('/processbench/report/' + encodeURIComponent(id), { timeout: 20000 }),

  /** 演示用：给某个编码节点注入一次测试失败，触发 error_routed */
  injectFault: (node) => request('/fault/inject', { method: 'POST', body: { node } }),

  /** 手动触发最终工程组装（含 AI 亲笔编写前端三件套 + 校验重试，可能耗时数分钟） */
  finalize: () => request('/finalize', { method: 'POST', timeout: 600000 }),

  /** 最终工程 manifest + 文件列表 */
  getFinal: () => request('/final', { timeout: 60000 }),

  /* ------------------------- v12：运行轨迹归档（历史记录） ------------------------- */

  /** 历史运行列表（最新在前），返回 [{run_id, project, archived_at, progress, ...}] */
  getHistory: (limit = 100) => request(`/history?limit=${limit}`),

  /** 单次归档详情：summary + 节点概览（graph_nodes） */
  getRunDetail: (runId) => request(`/history/${encodeURIComponent(runId)}`),

  /** 单次归档的事件流（trace.jsonl 解析后的事件数组） */
  getRunTrace: (runId, limit = 500) =>
    request(`/history/${encodeURIComponent(runId)}/trace?limit=${limit}`),

  /** 启动/获取生成应用（final_project）预览，返回 {ok, url, port} */
  getPreview: () => request('/preview', { timeout: 60000 }),
  /** 重启预览子进程 */
  restartPreview: () => request('/preview/restart', { method: 'POST', timeout: 60000 }),
  /** 预览状态 {ok, alive, url, exists} */
  previewStatus: () => request('/preview/status', { timeout: 15000 })
}

/** 通用二进制下载：fetch 拿 blob，按响应头文件名保存；失败抛 ApiError */
async function downloadBlob(path) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 120000)
  try {
    const resp = await fetch(BASE + path, { signal: controller.signal })
    if (!resp.ok) {
      const t = await resp.text()
      let msg = `HTTP ${resp.status}`
      try { msg = JSON.parse(t).error || msg } catch { /* 非 JSON 保留默认 */ }
      throw new ApiError(msg, resp.status)
    }
    const blob = await resp.blob()
    const disp = resp.headers.get('Content-Disposition') || ''
    let fname = decodeURIComponent(path.split('/').pop() || 'download')
    const m = /filename\*=UTF-8''([^;]+)/.exec(disp)
    if (m) fname = decodeURIComponent(m[1])
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = fname
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  } catch (error) {
    if (error.name === 'AbortError') throw new ApiError(`下载超时（${path}，已等待 120s），请稍后重试`, 0)
    if (error instanceof ApiError) throw error
    throw new ApiError('无法连接后端（请确认 python main.py 已启动）', 0)
  } finally {
    clearTimeout(timer)
  }
}

export default api
