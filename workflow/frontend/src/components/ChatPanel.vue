<template>
  <div class="chat-panel">
    <header class="chat-header">
      <div class="chat-title">
        <span class="spark">✦</span>
        <div>
          <strong>AI 编排助手</strong>
          <small>改流程 · 自诊断 · 自由提问</small>
        </div>
      </div>
      <div class="chat-actions">
        <span class="dot" :class="online ? 'online' : 'offline'"></span>
        <span class="dot-label">{{ online ? '已连接' : '离线' }}</span>
        <button class="icon-btn" title="关闭" @click="$emit('close')">✕</button>
      </div>
    </header>

    <div ref="listRef" class="chat-list">
      <div
        v-for="(msg, index) in messages"
        :key="index"
        class="bubble-row"
        :class="msg.role"
      >
        <div class="bubble">
          <div class="bubble-text">{{ msg.text }}</div>

          <div v-if="(msg.action && msg.action !== 'CHAT') || msg.affected?.length" class="bubble-meta">
            <span v-if="msg.action && msg.action !== 'CHAT'" class="action-tag" :class="'action-' + msg.action">
              {{ actionLabel(msg.action) }}
            </span>
            <span v-if="msg.confidence && msg.action !== 'CHAT'" class="confidence">
              置信度 {{ Math.round(msg.confidence * 100) }}%
            </span>
            <span v-if="msg.affected?.length" class="affected">
              波及 {{ msg.affected.length }} 个任务：{{ msg.affected.slice(0, 4).join('、') }}
              <template v-if="msg.affected.length > 4">…</template>
            </span>
            <span v-if="msg.model_used !== undefined" class="review-model">
              {{ msg.model_used ? '真实模型规划' : '规则兜底' }}<template v-if="msg.duration_ms"> · {{ (msg.duration_ms / 1000).toFixed(1) }}s</template>
            </span>
          </div>

          <div v-if="msg.changes?.length" class="bubble-changes">
            <span v-for="(change, i) in msg.changes.slice(0, 3)" :key="i" class="change-chip">
              {{ change.type }}<template v-if="change.task_id"> · {{ change.task_id }}</template>
            </span>
          </div>

          <!-- 自诊断结果：逐条问题点 + 证据 + 定位 + 一键修复 -->
          <div v-if="msg.diagnosis" class="diag-block">
            <div class="diag-summary">
              <span class="diag-badge" :class="msg.diagnosis.healthy ? 'ok' : 'bad'">
                {{ msg.diagnosis.healthy ? '未发现异常' : msg.diagnosis.summary }}
              </span>
              <span class="diag-scope">已核查 {{ msg.diagnosis.evidence_counts?.nodes || 0 }} 节点 ·
                {{ msg.diagnosis.evidence_counts?.issues || 0 }} 台账 ·
                {{ msg.diagnosis.evidence_counts?.events || 0 }} 事件 ·
                {{ msg.diagnosis.evidence_counts?.final_project_exists ? '产物在' : '产物缺失' }}</span>
            </div>
            <div v-for="f in msg.diagnosis.findings" :key="f.id" class="diag-finding" :class="'sev-' + f.severity">
              <div class="diag-f-title">
                <span class="sev-dot"></span>{{ f.title }}
              </div>
              <div v-if="f.location && Object.keys(f.location).length" class="diag-loc">
                定位：{{ formatLoc(f.location) }}
              </div>
              <div v-if="f.evidence?.length" class="diag-evidence">
                <div v-for="(e, i) in f.evidence.slice(0, 3)" :key="i">· {{ e }}</div>
              </div>
              <button
                v-if="f.fix?.ops?.length"
                class="diag-fix-btn"
                :disabled="busy"
                @click="$emit('fix', f.fix.ops)"
              >🛠 {{ f.fix.label }}</button>
            </div>
          </div>

          <!-- v14 成果验收：对照 SRS 的结论 + 逐条修改建议 -->
          <div v-if="msg.review" class="review-block">
            <div class="review-head">
              <span class="review-badge" :class="msg.review.verdict === '适合交付' ? 'ok' : 'bad'">
                {{ msg.review.verdict }}
              </span>
              <span class="review-score">匹配度 {{ msg.review.score }}/100</span>
              <span class="review-scope">
                核查 {{ msg.review.evidence?.files || 0 }} 文件 ·
                {{ msg.review.evidence?.features || 0 }} 功能 ·
                {{ msg.review.evidence?.tests || 0 }} 测试文件
              </span>
              <span v-if="msg.review.model_used" class="review-model">真实模型评审</span>
            </div>
            <div v-if="msg.review.strengths?.length" class="review-strengths">
              <div v-for="(s, i) in msg.review.strengths.slice(0, 3)" :key="i">· {{ s }}</div>
            </div>
            <div v-for="g in msg.review.gaps" :key="g.id" class="review-gap" :class="'sev-' + g.severity">
              <div class="review-gap-title">
                <span class="sev-dot"></span>{{ g.title }}
                <span class="gap-sev">{{ g.severity }}</span>
              </div>
              <div v-if="g.requirement" class="review-gap-req">对应需求：{{ g.requirement }}</div>
              <div v-if="g.evidence?.length" class="review-gap-ev">
                <div v-for="(e, i) in g.evidence.slice(0, 2)" :key="i">· {{ e }}</div>
              </div>
              <button
                class="review-fix-btn"
                :disabled="busy"
                @click="$emit('revise', g)"
              >✏️ 按此意见修改</button>
            </div>
          </div>
        </div>

        <div v-if="msg.time" class="bubble-time">{{ msg.time }}</div>
      </div>

      <div v-if="busy" class="bubble-row ai">
        <div class="bubble typing">
          <span></span><span></span><span></span>
        </div>
      </div>
    </div>

    <div class="scenario-chips">
      <button
        v-for="item in scenarios"
        :key="item.text"
        class="chip"
        :disabled="busy"
        :title="item.text"
        @click="$emit('send', item.text)"
      >
        {{ item.label }}
      </button>
    </div>

    <form class="chat-input" @submit.prevent="submit">
      <textarea
        v-model="draft"
        rows="2"
        placeholder="试试：测试功能怎么样 / 现在进度如何 / 在 T-011 后插入一个任务"
        :disabled="busy"
        @keydown.enter.exact.prevent="submit"
      ></textarea>
      <button type="submit" :disabled="busy || !draft.trim()">{{ busy ? 'AI 处理中…' : '发送' }}</button>
    </form>
  </div>
</template>

<script>
// 典型对话场景（对应设计方案 5.3 的 AI 辅助编辑；v2 增加阶段级插入演示）
const SCENARIOS = [
  { label: '阶段内插入', text: '在阶段二里面添加一个任务，任务内容为数据库升级的设计' },
  { label: '任务后插入', text: '在 T-011 后插入一个配置校验任务' },
  { label: '任务前插入', text: '在 T-011 前面加一个代码格式化步骤' },
  { label: '加一个阶段', text: '在测试阶段后面加一个数据迁移阶段' },
  { label: '拆分阶段', text: '第二个阶段任务太多，拆成两个阶段' },
  { label: '换 Agent', text: '把 T-009 交给测试 Agent' },
  { label: '回退重做', text: '重做 T-007' },
  { label: '加门禁', text: '加一个性能测试门禁' },
  { label: '补文档', text: '补一份接口说明文档' },
  { label: '🔍 全面排查', text: '帮我全面排查一下哪里出问题了' },
  { label: '🧪 测试排查', text: '测试为什么失败，帮我查一下' },
  { label: '📦 产物排查', text: '生成的应用有问题，功能没生成全' },
  { label: '✅ 验收成果', text: '验收生成的成果，对照需求看合不合适' },
  { label: '✏️ 修改成果', text: '按验收意见修改生成成果：请说明要改哪里、改成什么样' },
  { label: '🎯 优化成果', text: '优化成果：' }
]

const ACTION_LABELS = {
  INSERT: '插入任务',
  MODIFY: '修改方案',
  REDO: '重做回退',
  CANCEL: '取消任务',
  INVOKE: '临时调用',
  SPLIT: '拆分阶段',
  UNKNOWN: '未识别'
}

export default {
  name: 'ChatPanel',

  props: {
    messages: { type: Array, default: () => [] },
    busy: { type: Boolean, default: false },
    online: { type: Boolean, default: false }
  },

  emits: ['send', 'close', 'fix', 'revise'],

  data() {
    return {
      draft: '',
      scenarios: SCENARIOS
    }
  },

  watch: {
    messages: {
      deep: true,
      handler() {
        this.$nextTick(this.scrollToBottom)
      }
    },
    busy() {
      this.$nextTick(this.scrollToBottom)
    }
  },

  mounted() {
    this.scrollToBottom()
  },

  methods: {
    submit() {
      const text = this.draft.trim()
      if (!text || this.busy) return
      this.$emit('send', text)
      this.draft = ''
    },

    scrollToBottom() {
      const el = this.$refs.listRef
      if (el) el.scrollTop = el.scrollHeight
    },

    actionLabel(action) {
      return ACTION_LABELS[action] || action
    },

    formatLoc(loc) {
      const parts = []
      if (loc.task_id) parts.push(loc.task_id)
      if (loc.task_ids?.length) parts.push(loc.task_ids.slice(0, 4).join('、'))
      if (loc.phase) parts.push(loc.phase)
      if (loc.file) parts.push(loc.file)
      if (loc.dir) parts.push(loc.dir)
      return parts.join(' · ') || '见证据'
    }
  }
}
</script>

<style scoped>
.chat-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: #1b2437;
  border-left: 1px solid #374151;
  box-shadow: -8px 0 24px rgba(0, 0, 0, 0.35);
}

.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 14px;
  border-bottom: 1px solid #374151;
  background: #172033;
}

.chat-title {
  display: flex;
  align-items: center;
  gap: 9px;
  color: #e5e7eb;
}

.spark {
  color: #60a5fa;
  font-size: 18px;
}

.chat-title strong {
  display: block;
  font-size: 13px;
}

.chat-title small {
  color: #94a3b8;
  font-size: 10px;
}

.chat-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.dot.online { background: #34d399; }
.dot.offline { background: #f87171; }

.dot-label {
  color: #94a3b8;
  font-size: 10px;
}

.icon-btn {
  border: 0;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
  font-size: 13px;
  padding: 2px 4px;
}

.icon-btn:hover { color: #e5e7eb; }

.chat-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.bubble-row {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.bubble-row.user { align-items: flex-end; }

.bubble {
  max-width: 92%;
  padding: 9px 11px;
  border-radius: 9px;
  background: #263449;
  color: #e5e7eb;
  font-size: 12px;
  line-height: 1.65;
  word-break: break-word;
}

.bubble-row.user .bubble {
  background: #2563eb;
  color: #f8fafc;
}

.bubble-text { white-space: pre-wrap; }

.bubble-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 7px;
  font-size: 10px;
  color: #94a3b8;
}

.action-tag {
  padding: 1px 7px;
  border-radius: 10px;
  background: #1e3a8a;
  color: #bfdbfe;
}

.action-INSERT { background: #065f46; color: #a7f3d0; }
.action-REDO { background: #78350f; color: #fde68a; }
.action-CANCEL { background: #7f1d1d; color: #fecaca; }
.action-INVOKE { background: #4c1d95; color: #ddd6fe; }
.action-SPLIT { background: #155e75; color: #a5f3fc; }
.action-UNKNOWN { background: #374151; color: #d1d5db; }

.bubble-changes {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 6px;
}

.change-chip {
  padding: 1px 6px;
  border: 1px solid #475569;
  border-radius: 4px;
  color: #cbd5e1;
  font-size: 10px;
}

/* ---- 自诊断卡片 ---- */
.diag-block {
  margin-top: 8px;
  border-top: 1px solid #3b4a63;
  padding-top: 8px;
}

.diag-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 7px;
}

.diag-badge {
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 10px;
  font-weight: 600;
}

.diag-badge.ok { background: #065f46; color: #a7f3d0; }
.diag-badge.bad { background: #7f1d1d; color: #fecaca; }

.diag-scope { color: #7c8ba3; font-size: 9px; }

.diag-finding {
  border-left: 2px solid #475569;
  padding: 5px 0 5px 8px;
  margin-bottom: 7px;
}

.diag-finding.sev-blocker { border-left-color: #ef4444; }
.diag-finding.sev-warn { border-left-color: #f59e0b; }
.diag-finding.sev-info { border-left-color: #3b82f6; }

.diag-f-title {
  display: flex;
  align-items: center;
  gap: 5px;
  color: #e5e7eb;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.5;
}

.sev-dot { width: 6px; height: 6px; border-radius: 50%; flex: none; }
.sev-blocker .sev-dot { background: #ef4444; }
.sev-warn .sev-dot { background: #f59e0b; }
.sev-info .sev-dot { background: #3b82f6; }

.diag-loc { color: #93c5fd; font-size: 10px; margin-top: 3px; }

.diag-evidence {
  color: #94a3b8;
  font-size: 9px;
  line-height: 1.55;
  margin-top: 3px;
  word-break: break-all;
}

.diag-fix-btn {
  margin-top: 5px;
  padding: 3px 9px;
  border: 1px solid #1d4ed8;
  border-radius: 5px;
  background: #1e3a8a;
  color: #dbeafe;
  font-size: 10px;
  cursor: pointer;
}

.diag-fix-btn:hover:not(:disabled) { background: #1e40af; }
.diag-fix-btn:disabled { opacity: 0.4; cursor: not-allowed; }

/* ---- v14 成果验收卡片 ---- */
.review-block {
  margin-top: 8px;
  border-top: 1px solid #3b4a63;
  padding-top: 8px;
}

.review-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 7px;
}

.review-badge {
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 10px;
  font-weight: 600;
}
.review-badge.ok { background: #065f46; color: #a7f3d0; }
.review-badge.bad { background: #7f1d1d; color: #fecaca; }

.review-score { color: #fbbf24; font-size: 10px; }
.review-scope { color: #7c8ba3; font-size: 9px; }
.review-model { color: #93c5fd; font-size: 9px; }

.review-strengths {
  color: #94a3b8;
  font-size: 9px;
  line-height: 1.6;
  margin-bottom: 6px;
}

.review-gap {
  border-left: 2px solid #475569;
  padding: 5px 0 5px 8px;
  margin-bottom: 7px;
}
.review-gap.sev-blocker { border-left-color: #ef4444; }
.review-gap.sev-warn { border-left-color: #f59e0b; }
.review-gap.sev-info { border-left-color: #3b82f6; }

.review-gap-title {
  display: flex;
  align-items: center;
  gap: 5px;
  color: #e5e7eb;
  font-size: 11px;
  font-weight: 600;
}
.gap-sev {
  color: #64748b;
  font-size: 9px;
  font-weight: 400;
}
.review-gap-req { color: #93c5fd; font-size: 9px; margin-top: 3px; }
.review-gap-ev { color: #94a3b8; font-size: 9px; line-height: 1.55; margin-top: 3px; }

.review-fix-btn {
  margin-top: 5px;
  padding: 3px 9px;
  border: 1px solid #b45309;
  border-radius: 5px;
  background: #78350f;
  color: #fde68a;
  font-size: 10px;
  cursor: pointer;
}
.review-fix-btn:hover:not(:disabled) { background: #92400e; }
.review-fix-btn:disabled { opacity: 0.4; cursor: not-allowed; }

.bubble-time {
  color: #64748b;
  font-size: 9px;
}

.typing {
  display: flex;
  gap: 4px;
  align-items: center;
  padding: 12px;
}

.typing span {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #94a3b8;
  animation: blink 1.2s infinite;
}

.typing span:nth-child(2) { animation-delay: 0.2s; }
.typing span:nth-child(3) { animation-delay: 0.4s; }

@keyframes blink {
  0%, 60%, 100% { opacity: 0.25; }
  30% { opacity: 1; }
}

.scenario-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  padding: 8px 12px;
  border-top: 1px solid #2b3a52;
}

.chip {
  padding: 3px 8px;
  border: 1px solid #3b4a63;
  border-radius: 12px;
  background: transparent;
  color: #9ca3af;
  font-size: 10px;
  cursor: pointer;
  transition: 0.2s;
}

.chip:hover:not(:disabled) {
  border-color: #60a5fa;
  color: #bfdbfe;
  background: #1e293b;
}

.chip:disabled { opacity: 0.4; cursor: not-allowed; }

.chat-input {
  display: flex;
  gap: 7px;
  padding: 10px 12px 12px;
  border-top: 1px solid #374151;
  background: #172033;
}

.chat-input textarea {
  flex: 1;
  resize: none;
  padding: 8px 9px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #111827;
  color: #e5e7eb;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.5;
  outline: none;
}

.chat-input textarea:focus { border-color: #60a5fa; }

.chat-input button {
  align-self: flex-end;
  padding: 8px 13px;
  border: 0;
  border-radius: 6px;
  background: #2563eb;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

.chat-input button:disabled { opacity: 0.4; cursor: not-allowed; }
</style>
