<template>
  <!-- ============ 需求输入页 v2（全屏覆盖层） ============
       老师评审意见（问题2/问题6）：
       · 输入极少文字直接生成工作流 → 不符合实际要求；
       · 应该先生成一份「非常详细」的需求文档，且文档由多智能体按统一模板生成，
         编排器读取时格式统一。
       流程：第一步输入简要需求要点 → 第二步调用后端
       「代码探底 → 影响面分流 → 多 Agent 多轮评审」生成详细 SRS（可编辑，
       附讨论轨迹）→ 确认后交编排器按模板解析建图并做方案验证。
       全部文档由后端多智能体真实生成；后端不在线时明确报错，不使用本地模板冒充。 -->
  <div class="req-mask" @click.self="$emit('close')">
    <div class="req-page">
      <header class="req-header">
        <div>
          <h3>设计需求 → 详细需求文档 → 工作流</h3>
          <p>
            第一步输入简要需求要点；第二步跑「代码探底 → 影响面分流 → 多 Agent 多轮评审」，
            由 PM Bot 主笔、Architect / Adversarial Critic 等角色逐轮提出结构化异议并修订，
            分歧清零后生成统一模板 SRS 与技术文档包（design / tasks / test 等）。
          </p>
        </div>
        <button class="icon-btn" @click="$emit('close')">✕</button>
      </header>

      <!-- ==================== 第一步：需求要点输入 ==================== -->
      <div v-if="step === 'input'" class="req-body">
        <label class="req-field">
          <span>项目名称</span>
          <input v-model="title" type="text" placeholder="如：运营管理平台" />
        </label>

        <label class="req-field">
          <span>需求要点（每行 / 分号一个功能要点，写关键词即可，细节由智能体补全；留空则随机抽示例）</span>
          <textarea
            v-model="reqText"
            rows="6"
            placeholder="示例：&#10;用户登录与注册模块&#10;数据看板与图表展示&#10;消息通知中心&#10;权限与角色管理"
          ></textarea>
        </label>

        <div class="req-options">
          <label class="req-field small">
            <span>文档规模（功能点上限）</span>
            <select v-model="scale">
              <option value="lite">精简（最多 4 个功能点）</option>
              <option value="standard">标准（最多 7 个功能点）</option>
              <option value="rich">详细（最多 12 个功能点）</option>
            </select>
          </label>
          <label class="req-check">
            <input v-model="autoStart" type="checkbox" />
            <span>建图后自动开始调度</span>
          </label>
        </div>

        <div class="req-actions">
          <button class="req-btn ghost" @click="fillSample">填入示例需求</button>
          <button class="req-btn primary" :disabled="busy" @click="generateDoc">
            {{ busy ? '多智能体生成中…' : '🤖 多智能体生成详细需求文档' }}
          </button>
        </div>

        <p v-if="pageError" class="req-error">{{ pageError }}</p>

        <div class="req-pipeline">
          <div class="req-pipeline-title">生成流水线（多 Agent 多轮评审）</div>
          <div class="req-pipeline-step">① 代码探底 Ground：并发只读探针采集目录 / 技术栈 / 既有文档 / 测试与 Git，产出带路径证据的探底报告</div>
          <div class="req-pipeline-step">② 影响面分流 Triage：按 T0~T3 决定参与角色、讨论轮次、必需文档与是否人工签批</div>
          <div class="req-pipeline-step">③ HAMA-Loop 评审：PM 主笔起草 → Architect / Critic 结构化异议 → PM 逐条修订 → 提出人复评直至分歧清零</div>
          <div class="req-pipeline-step">④ 文档写入与门禁：生成 SRS + proposal / prd / spec / design / tasks / test / evidence，通过写入门禁与一致性门禁后 SHA-256 冻结</div>
        </div>
      </div>

      <!-- ==================== 第二步：详细需求文档确认 ==================== -->
      <div v-else class="req-body">
        <div class="req-step-tip">
          已生成 <strong>{{ docLines }}</strong> 行详细需求文档（模板 SRS-UNIFIED-V1），
          可直接修改下文，编排器按模板解析；下方为多 Agent 多轮讨论轨迹与技术文档。
        </div>

        <!-- 影响面分级 / 评审概览 -->
        <div v-if="triage" class="req-meta">
          <span class="req-chip">影响面 {{ triage.level }}</span>
          <span class="req-chip">参与 Agent {{ participation.length }}</span>
          <span class="req-chip">讨论轮次 {{ roundList.length }}</span>
          <span class="req-chip" :class="{ ok: gate && gate.frozen }">
            {{ gate && gate.frozen ? '已冻结' : '待签批' }}
          </span>
        </div>

        <!-- 参与讨论的 Agent -->
        <div v-if="participation.length" class="req-block">
          <div class="req-block-title">参与讨论的 Agent（{{ participation.length }}）</div>
          <div class="req-agents">
            <div v-for="p in participation" :key="p.botId" class="req-agent">
              <div class="req-agent-name">{{ p.botName }}</div>
              <div class="req-agent-role">{{ p.role }}</div>
              <div class="req-agent-model">{{ p.modelLabel }}</div>
            </div>
          </div>
        </div>

        <!-- 讨论轮次明细 -->
        <div v-if="roundList.length" class="req-block">
          <div class="req-block-title">讨论轮次（{{ roundList.length }}）</div>
          <div v-for="rd in roundList" :key="rd.round" class="req-round">
            <div class="req-round-head">
              第 {{ rd.round }} 轮
              <span class="req-round-outcome" :class="rd.outcome">
                {{ rd.outcome === 'approved' ? '通过' : '待修订' }}
              </span>
              <span class="req-round-stat">阻塞 {{ rd.blockingCount }} / 建议 {{ rd.advisoryCount }}</span>
            </div>
            <div v-for="(rep, i) in rd.replies" :key="i" class="req-round-reply">
              <div class="req-reply-head">
                <span class="req-reply-bot">{{ rep.botName }}</span>
                <span class="req-reply-stance" :class="rep.stance">{{ stanceText(rep.stance) }}</span>
                <span class="req-reply-source" :class="rep.llm_driven ? 'llm' : 'rule'">{{ rep.llm_driven ? '真实模型' : '规则兜底' }}</span>
              </div>
              <div class="req-reply-body">{{ rep.excerpt || rep.summary }}</div>
            </div>
            <ul v-if="roundFindings(rd).length" class="req-findings">
              <li v-for="f in roundFindings(rd)" :key="f.id">
                <span class="req-sev" :class="f.severity">
                  {{ f.severity === 'blocking' ? '阻塞' : '建议' }}
                </span>
                {{ f.summary }}
              </li>
            </ul>
          </div>
        </div>

        <!-- 技术文档包 -->
        <div v-if="docNames.length" class="req-block">
          <div class="req-block-title">技术文档（{{ docNames.length }} 份）</div>
          <div class="req-doc-tabs">
            <button
              v-for="n in docNames"
              :key="n"
              class="req-doc-tab"
              :class="{ active: activeDoc === n }"
              @click="activeDoc = n"
            >{{ n }}</button>
          </div>
          <textarea class="req-doc-view mono" readonly :value="techDocs[activeDoc] || ''"></textarea>
        </div>

        <!-- 写入门禁 / 一致性门禁 / 冻结 -->
        <div v-if="gate" class="req-block">
          <div class="req-block-title">门禁校验</div>
          <div class="req-gate-row">
            <span class="req-gate" :class="gate.writeOk ? 'ok' : 'bad'">
              写入 {{ gate.writeOk ? 'PASS' : 'FAIL' }}
            </span>
            <span class="req-gate" :class="gate.consistency && gate.consistency.ok ? 'ok' : 'bad'">
              一致性 {{ gate.consistency && gate.consistency.ok ? 'PASS' : 'FAIL' }}
            </span>
            <span class="req-gate" :class="gate.frozen ? 'ok' : 'warn'">
              {{ gate.frozen ? '已冻结（SHA-256）' : '待人工签批' }}
            </span>
          </div>
          <div
            v-if="gate.consistency && gate.consistency.issues && gate.consistency.issues.length"
            class="req-gate-issues"
          >
            <div v-for="(it, i) in gate.consistency.issues" :key="i" class="req-gap-row">
              <div>[{{ it.code }}] {{ it.file }}：{{ it.message }}</div>
              <div class="req-gap-how">怎么补：{{ fixHint(it) }}</div>
            </div>
            <div class="req-gap-tip">以上缺项可在「② 多 Agent 评审」页点「🛠 一键补齐缺项（落盘）」自动补写 design.md / proposal.md 并生成验证用例。</div>
          </div>
          <div v-if="gate.manifest" class="req-manifest">
            冻结文件 {{ gate.manifest.digestCount }} 份，SHA-256 指纹已记录
          </div>
        </div>

        <!-- 多智能体生成轨迹 -->
        <div class="req-trace">
          <div class="req-trace-title">多智能体生成轨迹（{{ trace.length }} 步）</div>
          <div v-for="(item, i) in trace" :key="i" class="req-trace-item">
            <span class="req-trace-agent">{{ item.role }}</span>
            <span class="req-trace-action">{{ item.action }}</span>
            <span class="req-trace-summary">{{ item.summary }}</span>
          </div>
        </div>

        <label class="req-field">
          <span>详细需求文档（模板统一，可手工修订；解析失败会自动按行兜底）</span>
          <textarea v-model="doc" rows="14" class="mono"></textarea>
        </label>

        <div class="req-actions">
          <button class="req-btn ghost" @click="step = 'input'">← 返回修改要点</button>
          <button class="req-btn ghost" :disabled="busy" @click="generateDoc">🎲 重新生成</button>
          <button class="req-btn primary" :disabled="busy" @click="submit">
            {{ busy ? '建图与验证中…' : '🚀 按需求文档生成工作流并验证方案' }}
          </button>
        </div>

        <p v-if="pageError" class="req-error">{{ pageError }}</p>
      </div>
    </div>
  </div>
</template>

<script>
import api from '../api.js'

/**
 * RequirementPanel.vue v2 —— 需求输入页（老师评审意见 问题2/问题6）
 *
 *  · 第一步：收集简要需求要点（保持输入简单）；
 *  · 第二步：调 POST /api/requirement/generate 让后端多智能体真实生成详细 SRS；
 *    后端不在线时明确报错，不生成任何本地假文档；
 *  · 提交：把（可编辑后的）文档交给 App.vue → POST /api/run {requirement_doc}，
 *    编排器按统一模板解析建图并自动做方案验证（问题5）。
 */



const SAMPLE_POINTS = [
  '用户登录与注册模块', '数据看板与图表展示', '消息通知中心', '权限与角色管理',
  '订单流程管理', '文件上传与存储', '搜索与筛选功能', '性能优化与缓存',
  '移动端适配', '国际化支持', '数据导入导出', '操作日志与审计'
]

function shuffle(list) {
  const arr = [...list]
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[arr[i], arr[j]] = [arr[j], arr[i]]
  }
  return arr
}

function splitPoints(text) {
  const raw = String(text || '').replace(/\r\n/g, '\n').trim()
  if (!raw) return []
  const parts = raw.includes('\n') ? raw.split('\n') : raw.split(/[;；。,，]+/)
  return parts
    .map((s) => s.replace(/^[-·•\s\d.、]+/, '').trim())
    .filter(Boolean)
}



export default {
  name: 'RequirementPanel',

  props: {
    /** 后端是否在线（离线时禁用生成并明确报错） */
    online: { type: Boolean, default: false }
  },

  emits: ['close', 'generate'],

  data() {
    return {
      step: 'input',
      title: '新项目',
      reqText: '',
      scale: 'standard',
      autoStart: true,
      doc: '',
      trace: [],
      // 新流水线明细：参与角色 / 讨论轮次 / 技术文档 / 门禁
      participation: [],
      roundList: [],
      techDocs: {},
      docNames: [],
      activeDoc: '',
      triage: null,
      gate: null,
      busy: false,
      pageError: ''
    }
  },

  computed: {
    docLines() {
      return (this.doc || '').split('\n').length
    }
  },

  methods: {
    fixHint(it) {
      const msg = String((it && it.message) || '')
      if (msg.includes('被否决') || msg.includes('备选方案')) {
        return '在 design.md 追加「## 被否决的备选方案」小节：写明至少 1 个备选方案及否决理由（如单文件直写——可测性与并发不可控），并在评审页点「一键补齐缺项」自动落盘。'
      }
      if (msg.includes('事实标注') || msg.includes('[user_fact]')) {
        return '在 proposal.md 的关键前提中逐条标注 [user_fact]（用户要求）/ [code_fact: 路径]（探底证据）/ [assumption]（待确认假设），可点「一键补齐缺项」自动补写。'
      }
      if (msg.includes('验收标准') || msg.includes('AC')) {
        return '为每条 FR 补 GIVEN/WHEN/THEN 的可量化验收标准，并映射到 test_*.py 用例；可点「一键补齐缺项」自动生成。'
      }
      return '按 ' + ((it && it.code) || '门禁') + ' 定位到 ' + ((it && it.file) || '目标文档') + ' 补齐对应内容后重新运行一致性门禁。'
    },
    fillSample() {
      this.reqText = shuffle(SAMPLE_POINTS).slice(0, 4).join('\n')
    },

    /** 第二步入口：只调后端多智能体真实生成；不在线时明确报错，绝不用本地模板冒充 */
    async generateDoc() {
      this.pageError = ''
      if (!this.online) {
        this.pageError = '后端未连接：需求文档由后端多智能体真实生成，不使用本地模板。请先启动后端（启动.ps1 / 启动.bat）。'
        return
      }
      const raw = splitPoints(this.reqText)
      let points = raw
      if (!points.length) points = shuffle(SAMPLE_POINTS).slice(0, 3 + Math.floor(Math.random() * 3))

      this.busy = true
      try {
        const res = await api.generateRequirement({
          points, scale: this.scale, title: this.title || '新项目'
        })
        if (!res || !res.doc) throw new Error('后端未返回需求文档')
        this.doc = res.doc
        this.trace = res.trace || []
        this.applyPipeline(res)
      } catch (error) {
        this.clearPipeline()
        this.pageError = `真实生成失败：${error.message || error}。请检查后端与模型配置后重试。`
      } finally {
        this.busy = false
      }
      if (this.doc && !this.pageError) this.step = 'doc'
    },

    /** 收起流水线明细（生成失败时清空，避免展示上一轮残留） */
    clearPipeline() {
      this.participation = []
      this.roundList = []
      this.techDocs = {}
      this.docNames = []
      this.activeDoc = ''
      this.triage = null
      this.gate = null
    },

    /** 接入后端返回的参与角色 / 轮次 / 技术文档 / 门禁结果 */
    applyPipeline(res) {
      this.participation = res.participants || []
      this.roundList = res.rounds || []
      this.techDocs = res.docs || {}
      this.docNames = Object.keys(this.techDocs)
      this.activeDoc = this.docNames[0] || ''
      this.triage = res.triage || null
      this.gate = {
        writeOk: res.write_ok,
        writeChecks: res.write_checks || [],
        consistency: res.consistency || null,
        frozen: res.frozen,
        manifest: res.manifest || null
      }
    },

    stanceText(stance) {
      return { approve: '认同', revise: '修订', object: '异议', recheck: '复评' }[stance] || stance
    },

    /** 汇总某一轮所有 Agent 提出的结构化意见 */
    roundFindings(round) {
      const out = []
      for (const rep of round.replies || []) {
        for (const f of rep.findings || []) out.push(f)
      }
      return out
    },

    /** 提交：交 App.vue 调 POST /api/run {requirement_doc} 建图 + 方案验证 */
    submit() {
      if (!this.doc.trim()) {
        this.pageError = '文档为空，请先生成'
        return
      }
      this.busy = true
      this.pageError = ''
      this.$emit('generate', {
        requirementDoc: this.doc,
        autoStart: this.autoStart,
        summary: `${this.docLines} 行 SRS / ${this.participation.length} 个 Agent / ` +
          `${this.roundList.length} 轮讨论 / ${this.docNames.length} 份技术文档`
      })
      this.busy = false
    }
  }
}
</script>

<style scoped>
.req-mask {
  position: fixed;
  inset: 0;
  z-index: 70;
  background: rgba(3, 7, 18, 0.72);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px 24px 52px;
  box-sizing: border-box;
}

.req-page {
  width: 760px;
  max-width: 96vw;
  max-height: calc(100dvh - 104px);
  height: 88vh;
  display: flex;
  flex-direction: column;
  border: 1px solid #374151;
  border-radius: 12px;
  background: #1f2937;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
  overflow: hidden;
}

.req-page .req-body { flex: 1; min-height: 0; overflow-y: auto; padding-bottom: 28px; }
.req-gap-row { padding: 5px 0; border-bottom: 1px dashed #374151; }
.req-gap-how { color: #fde68a; font-size: 11px; margin-top: 2px; line-height: 1.6; }
.req-gap-tip { color: #93c5fd; font-size: 11px; margin-top: 6px; line-height: 1.6; }

.req-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid #374151;
}

.req-header h3 { margin: 0 0 4px; font-size: 16px; color: #e5e7eb; }
.req-header p { margin: 0; color: #9ca3af; font-size: 12px; line-height: 1.6; }

.icon-btn {
  border: 0;
  background: transparent;
  color: #94a3b8;
  font-size: 14px;
  cursor: pointer;
}
.icon-btn:hover { color: #e5e7eb; }

.req-body { padding: 16px 18px 18px; overflow-y: auto; }

.req-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 14px;
  color: #9ca3af;
  font-size: 12px;
}

.req-field input,
.req-field textarea,
.req-field select {
  width: 100%;
  padding: 9px 10px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #111827;
  color: #e5e7eb;
  font-family: inherit;
  font-size: 12px;
  outline: none;
}

.req-field textarea { resize: vertical; line-height: 1.7; }
.req-field textarea.mono { font-family: Consolas, Monaco, monospace; font-size: 11px; }
.req-field input:focus,
.req-field textarea:focus,
.req-field select:focus { border-color: #60a5fa; }

.req-field.small { margin-bottom: 0; }
.req-field.small select { padding: 7px 9px; }

.req-options {
  display: flex;
  align-items: flex-end;
  gap: 16px;
  margin-bottom: 14px;
}

.req-options .req-field { flex: 1; max-width: 280px; }

.req-check {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 9px;
  color: #cbd5e1;
  font-size: 12px;
  cursor: pointer;
}

.req-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.req-btn {
  padding: 9px 16px;
  border-radius: 7px;
  border: 0;
  font-size: 13px;
  cursor: pointer;
  transition: 0.18s;
}

.req-btn.ghost {
  border: 1px solid #3b4a63;
  background: #1b2437;
  color: #cbd5e1;
}
.req-btn.ghost:hover:not(:disabled) { border-color: #60a5fa; color: #dbeafe; background: #22304a; }

.req-btn.primary { background: #2563eb; color: #fff; }
.req-btn.primary:hover:not(:disabled) { background: #1d4ed8; box-shadow: 0 0 12px rgba(37, 99, 235, 0.5); }
.req-btn.primary:disabled { opacity: 0.45; cursor: not-allowed; }

.req-error { margin: 10px 0 0; color: #fca5a5; font-size: 12px; line-height: 1.6; }

/* 流水线说明 */
.req-pipeline {
  margin-top: 16px;
  border: 1px dashed #2b3a52;
  border-radius: 8px;
  background: #172033;
  padding: 12px 14px;
}
.req-pipeline-title { color: #93c5fd; font-size: 12px; margin-bottom: 8px; }
.req-pipeline-step { color: #9ca3af; font-size: 11px; line-height: 1.9; }

/* 第二步 */
.req-step-tip {
  margin-bottom: 12px;
  color: #cbd5e1;
  font-size: 12px;
  line-height: 1.7;
}
.req-step-tip strong { color: #60a5fa; }

.req-trace {
  margin-bottom: 14px;
  border: 1px solid #2b3a52;
  border-radius: 8px;
  background: #172033;
  padding: 10px 14px;
  max-height: 150px;
  overflow-y: auto;
}
.req-trace-title { color: #93c5fd; font-size: 12px; margin-bottom: 6px; }
.req-trace-item {
  display: flex;
  gap: 8px;
  align-items: baseline;
  font-size: 11px;
  line-height: 1.9;
}
.req-trace-agent { color: #c4b5fd; flex-shrink: 0; }
.req-trace-action { color: #e5e7eb; flex-shrink: 0; }
.req-trace-summary { color: #9ca3af; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* 流水线明细：影响面 / 参与 Agent / 轮次 / 技术文档 / 门禁 */
.req-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.req-chip {
  padding: 3px 10px;
  border-radius: 12px;
  border: 1px solid #2b3a52;
  background: #172033;
  color: #93c5fd;
  font-size: 11px;
}
.req-chip.ok { border-color: #15803d; color: #86efac; background: #13291b; }

.req-block {
  margin-bottom: 14px;
  border: 1px solid #2b3a52;
  border-radius: 8px;
  background: #172033;
  padding: 10px 14px;
}
.req-block-title { color: #93c5fd; font-size: 12px; margin-bottom: 8px; }

.req-agents { display: flex; flex-wrap: wrap; gap: 8px; }
.req-agent {
  min-width: 120px;
  padding: 8px 10px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #111827;
}
.req-agent-name { color: #e5e7eb; font-size: 12px; font-weight: 600; }
.req-agent-role { color: #9ca3af; font-size: 11px; margin-top: 2px; }
.req-agent-model { color: #6b7280; font-size: 10px; margin-top: 4px; }

.req-round { padding: 8px 0; border-top: 1px dashed #2b3a52; }
.req-round:first-of-type { border-top: 0; padding-top: 0; }
.req-round-head { display: flex; align-items: center; gap: 8px; font-size: 12px; color: #e5e7eb; }
.req-round-outcome {
  padding: 1px 7px;
  border-radius: 8px;
  font-size: 10px;
  background: #1f2937;
  color: #9ca3af;
}
.req-round-outcome.approved { background: #13291b; color: #86efac; }
.req-round-outcome.changes_requested { background: #2c1f14; color: #fbbf24; }
.req-round-stat { margin-left: auto; color: #6b7280; font-size: 10px; }

.req-round-reply { padding: 4px 0; font-size: 11px; line-height: 1.8; border-bottom: 1px dotted #243049; }
.req-round-reply:last-of-type { border-bottom: 0; }
.req-reply-head { display: flex; gap: 8px; align-items: baseline; }
.req-reply-bot { color: #c4b5fd; flex-shrink: 0; }
.req-reply-stance { flex-shrink: 0; color: #9ca3af; }
.req-reply-stance.approve { color: #86efac; }
.req-reply-stance.object { color: #fca5a5; }
.req-reply-stance.revise { color: #fbbf24; }
.req-reply-source { flex-shrink: 0; font-size: 10px; padding: 0 6px; border-radius: 8px; }
.req-reply-source.llm { background: #16324a; color: #7dd3fc; }
.req-reply-source.rule { background: #2c2413; color: #fbbf24; }
.req-reply-body { color: #cbd5e1; white-space: pre-wrap; word-break: break-word; padding: 2px 0 0; }

.req-findings { margin: 6px 0 0; padding-left: 16px; }
.req-findings li { color: #cbd5e1; font-size: 11px; line-height: 1.8; }
.req-sev {
  display: inline-block;
  margin-right: 6px;
  padding: 0 6px;
  border-radius: 6px;
  font-size: 10px;
  background: #1f2937;
  color: #9ca3af;
}
.req-sev.blocking { background: #3f1d1d; color: #fca5a5; }
.req-sev.advisory { background: #2c2413; color: #fbbf24; }

.req-doc-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.req-doc-tab {
  padding: 4px 10px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #111827;
  color: #9ca3af;
  font-size: 11px;
  cursor: pointer;
}
.req-doc-tab.active { border-color: #60a5fa; color: #dbeafe; background: #22304a; }
.req-doc-view {
  width: 100%;
  height: 220px;
  padding: 9px 10px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #0b1220;
  color: #cbd5e1;
  font-size: 11px;
  line-height: 1.7;
  resize: vertical;
  outline: none;
}

.req-gate-row { display: flex; flex-wrap: wrap; gap: 8px; }
.req-gate {
  padding: 3px 10px;
  border-radius: 12px;
  font-size: 11px;
  border: 1px solid #2b3a52;
  background: #111827;
  color: #9ca3af;
}
.req-gate.ok { border-color: #15803d; color: #86efac; background: #13291b; }
.req-gate.bad { border-color: #b91c1c; color: #fca5a5; background: #2a1515; }
.req-gate.warn { border-color: #a16207; color: #fbbf24; background: #2c2413; }
.req-gate-issues { margin-top: 8px; color: #fca5a5; font-size: 11px; line-height: 1.8; }
.req-manifest { margin-top: 8px; color: #6b7280; font-size: 11px; }
</style>
