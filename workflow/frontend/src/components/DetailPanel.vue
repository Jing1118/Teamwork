
<template>
  <div class="detail-panel">
    <div class="panel-header">
      <h3>任务详情</h3>
      <span v-if="task" class="task-id">{{ task.id }}</span>
    </div>

    <div v-if="!task" class="empty-state">
      <div class="empty-icon">◇</div>
      <p>请选择一个任务</p>
      <span>选择左侧任务后，可以查看和编辑详细信息</span>
    </div>

    <div v-else class="detail-content">
      <!-- 基本信息 -->
      <section class="detail-section">
        <h4>基本信息</h4>

        <div class="form-item">
          <label>任务名称</label>
          <input
            v-model="form.name"
            type="text"
            placeholder="请输入任务名称"
          />
        </div>

        <div class="form-item">
          <label>任务描述</label>
          <textarea
            v-model="form.description"
            rows="4"
            placeholder="请输入任务描述"
          ></textarea>
        </div>

        <div class="info-row">
          <span class="info-label">任务类型</span>
          <span class="info-value">{{ task.type || '未设置' }}</span>
        </div>

        <div class="form-item">
          <label>认领智能体（assignee_type）</label>
          <select v-model="form.assignee_type">
            <option v-for="type in agentTypes" :key="type" :value="type">
              {{ type }} Agent
            </option>
          </select>
        </div>
      </section>

      <!-- 状态和优先级 -->
      <section class="detail-section">
        <h4>任务配置</h4>

        <div class="info-row">
          <span class="info-label">当前状态</span>
          <span class="status-tag" :class="'status-' + task.status">
            {{ statusLabel(task.status) }}
          </span>
        </div>

        <div class="form-item">
          <label>优先级</label>
          <select v-model="form.priority">
            <option value="P0">P0 · 高优先级</option>
            <option value="P1">P1 · 中优先级</option>
            <option value="P2">P2 · 低优先级</option>
          </select>
        </div>

        <div class="info-row">
          <span class="info-label">所属阶段</span>
          <span class="info-value">{{ task.phase || '未分组' }}</span>
        </div>

        <div class="info-row">
          <span class="info-label">执行次数</span>
          <span class="info-value">{{ task.attempts || 0 }}</span>
        </div>
      </section>

      <!-- 依赖关系 -->
      <section class="detail-section">
        <h4>依赖关系</h4>

        <div v-if="task.deps && task.deps.length" class="dependency-list">
          <span
            v-for="dep in task.deps"
            :key="dep"
            class="dependency-tag"
          >
            {{ dep }}
          </span>
        </div>

        <p v-else class="no-dependency">无前置依赖任务</p>
      </section>

      <!-- 交付与验收（后端字段） -->
      <section class="detail-section">
        <h4>产出物与完成判据</h4>

        <div class="form-item">
          <label>期望产出物（artifact）</label>
          <div class="readonly-box">{{ task.artifact || '未定义' }}</div>
        </div>

        <div class="form-item">
          <label>完成判据（dod）</label>
          <div class="readonly-box">{{ task.dod || '未定义' }}</div>
        </div>
      </section>

      <!-- 实际落盘产物（后端 artifacts 目录） -->
      <section v-if="task.artifact_path" class="detail-section">
        <h4>实际产物（已落盘）</h4>

        <div class="form-item">
          <label>产物文件</label>
          <div class="readonly-box">
            <div class="art-name">📄 {{ fileName }}</div>
            <div class="dim">{{ task.artifact_path }}</div>
          </div>
        </div>

        <div v-if="meta && Object.keys(meta).length" class="meta-grid">
          <div class="info-row">
            <span class="info-label">行数</span>
            <span class="info-value">{{ meta.lines ?? '—' }}</span>
          </div>
          <div class="info-row">
            <span class="info-label">大小</span>
            <span class="info-value">{{ meta.size ?? '—' }} 字节</span>
          </div>
          <div v-if="meta.functions != null" class="info-row">
            <span class="info-label">函数 / 类</span>
            <span class="info-value">{{ meta.functions }} / {{ meta.classes }}</span>
          </div>
          <div v-if="meta.syntax_ok != null" class="info-row">
            <span class="info-label">语法校验</span>
            <span class="info-value" :class="meta.syntax_ok ? 'ok-text' : 'bad-text'">
              {{ meta.syntax_ok ? '通过' : '未通过' }}
            </span>
          </div>
        </div>

        <div v-if="task.issues && task.issues.length" class="issue-block">
          <label class="info-label">检查发现的问题（{{ task.issues.length }}）</label>
          <div
            v-for="(iss, i) in task.issues"
            :key="i"
            :class="['issue-item', 'lv-' + iss.level]"
          >
            <span class="issue-level">[{{ iss.level }}]</span> {{ iss.text }}
          </div>
        </div>

        <div class="art-actions">
          <button class="ghost-button" :disabled="loadingFile" @click="viewArtifact">
            {{ loadingFile ? '读取中…' : '查看产物' }}
          </button>
          <button class="ghost-button" @click="downloadArtifact">下载</button>
        </div>

        <pre v-if="artifactContent" class="art-preview">{{ artifactContent }}</pre>
      </section>

      <!-- 软件工程环节（第2/6/9讲）：结构化结果可视化 -->
      <section v-if="seData" class="detail-section se-stage-section">
        <h4>{{ seStageLabel }}</h4>

        <!-- 第6讲 估算与进度 -->
        <template v-if="seStage === 'estimate'">
          <div class="se-kpis">
            <div class="se-kpi"><span>期望工期</span><strong>{{ seData.pert_total_days }}<small> 人日</small></strong></div>
            <div class="se-kpi"><span>标准差 ±</span><strong>{{ seData.pert_std_dev }}<small> 人日</small></strong></div>
            <div class="se-kpi"><span>成本估算</span><strong>¥{{ seData.estimated_cost }}</strong></div>
            <div class="se-kpi"><span>关键路径</span><strong class="se-path">{{ (seData.cpm_critical_path || []).join('→') }}</strong></div>
          </div>
          <label class="info-label">WBS / PERT 估算</label>
          <div class="se-mini-table">
            <div class="se-tr se-th"><span>工作包</span><span>O</span><span>M</span><span>P</span><span>E</span><span>σ</span></div>
            <div v-for="(w, i) in seData.wbs" :key="i" class="se-tr">
              <span>{{ w.wbs }}</span><span>{{ w.optimistic }}</span><span>{{ w.most_likely }}</span>
              <span>{{ w.pessimistic }}</span><span>{{ w.expected_days }}</span><span>{{ w.std_dev }}</span>
            </div>
          </div>
          <label class="info-label">甘特排期（人日）</label>
          <div class="se-gantt">
            <div v-for="(g, i) in seData.gantt" :key="i" class="se-gantt-row">
              <span class="se-gantt-name">{{ g.wbs }}</span>
              <span class="se-gantt-track"><i :style="ganttStyle(g)"></i></span>
              <span class="se-gantt-days">{{ g.days }}天</span>
            </div>
          </div>
        </template>

        <!-- 第9讲 风险管理 -->
        <template v-else-if="seStage === 'risk'">
          <div class="se-kpis">
            <div class="se-kpi"><span>风险总数</span><strong>{{ seData.count }}</strong></div>
            <div class="se-kpi"><span>高风险</span><strong class="bad-text">{{ seData.high_count }}</strong></div>
            <div class="se-kpi"><span>总暴露值</span><strong>{{ seData.total_exposure }}</strong></div>
          </div>
          <label class="info-label">风险登记表（按暴露值降序）</label>
          <div class="se-mini-table se-risk-table">
            <div class="se-tr se-th"><span>编号</span><span>风险</span><span>P</span><span>I</span><span>暴露</span><span>等级</span></div>
            <div v-for="(r, i) in seData.risks" :key="i" class="se-tr">
              <span>{{ r.id }}</span><span class="se-risk-name">{{ r.risk }}</span>
              <span>{{ r.probability }}</span><span>{{ r.impact }}</span>
              <span>{{ r.exposure }}</span>
              <span :class="r.level === '高' ? 'bad-text' : (r.level === '中' ? 'warn-text' : 'ok-text')">{{ r.level }}</span>
            </div>
          </div>
          <div class="se-mitigation" v-for="(r, i) in seData.risks" :key="'m'+i">
            <strong>{{ r.id }} · {{ r.risk }}</strong>：{{ r.mitigation }}
          </div>
        </template>

        <!-- 第2讲 PSP 度量 -->
        <template v-else-if="seStage === 'metrics'">
          <div class="se-kpis">
            <div class="se-kpi"><span>LOC</span><strong>{{ seData.loc }}</strong></div>
            <div class="se-kpi"><span>函数 / 类</span><strong>{{ seData.functions }} / {{ seData.classes }}</strong></div>
            <div class="se-kpi"><span>测试用例</span><strong>{{ seData.test_cases }}</strong></div>
            <div class="se-kpi"><span>注释率</span><strong>{{ (seData.comment_ratio * 100).toFixed(1) }}<small>%</small></strong></div>
          </div>
          <div class="se-note">数据由真扫描 <code>app/</code> 与 <code>tests/</code> 得到，写入 <code>records/psp_metrics.json</code> 作为估算基线。</div>
        </template>
      </section>

      <!-- 测试结果明细（v12 增强：用例逐条展示 + 失败定位） -->
      <section v-if="testResult" class="detail-section">
        <h4>测试结果</h4>

        <div class="info-row">
          <span class="info-label">总体结论</span>
          <span class="info-value" :class="testResult.ok ? 'ok-text' : 'bad-text'">
            {{ testResult.ok ? '通过' : '失败' }}
          </span>
        </div>
        <div class="info-row">
          <span class="info-label">收集 / 执行</span>
          <span class="info-value">{{ collectedCount }} 个待执行 · 执行 {{ testResult.total || 0 }} 个</span>
        </div>
        <div class="info-row">
          <span class="info-label">通过 / 失败</span>
          <span class="info-value">
            <span class="ok-text">{{ testResult.passed || 0 }} 通过</span>
            <span class="bad-text"> · {{ testResult.failed || 0 }} 失败</span>
          </span>
        </div>
        <div v-if="testResult.log_path" class="form-item">
          <label>测试日志</label>
          <div class="readonly-box dim">{{ testResult.log_path }}</div>
        </div>

        <div v-if="testCases.length" class="form-item">
          <label>用例明细（{{ testCases.length }}）</label>
          <div class="case-table-wrap">
            <table class="case-table">
              <thead>
                <tr><th>用例</th><th>归属节点</th><th>结果</th></tr>
              </thead>
              <tbody>
                <tr v-for="(c, i) in testCases" :key="i" :class="'st-' + c.status">
                  <td class="case-name">
                    {{ c.name }}
                    <div class="case-mod">{{ c.module }}</div>
                  </td>
                  <td>{{ c.node || '—' }}</td>
                  <td :class="c.status === 'passed' ? 'ok-text' : 'bad-text'">
                    {{ caseLabel(c.status) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div v-if="testResult.failures && testResult.failures.length" class="form-item">
          <label>失败用例（{{ testResult.failures.length }}）</label>
          <div v-for="(f, i) in testResult.failures" :key="i" class="fail-block">
            <div class="fail-title">❌ {{ f.test }}（节点 {{ f.node || '未定位' }}）</div>
            <pre class="fail-trace">{{ (f.trace || '').slice(0, 1500) }}</pre>
          </div>
        </div>
      </section>

      <!-- 保存操作 -->
      <div class="action-area">
        <button
          class="save-button"
          :disabled="!hasChanges || !form.name.trim()"
          @click="saveChanges"
        >
          保存修改
        </button>

        <button
          class="reset-button"
          :disabled="!hasChanges"
          @click="resetForm"
        >
          重置
        </button>
      </div>

      <p v-if="saveMessage" class="save-message">
        {{ saveMessage }}
      </p>
    </div>
  </div>
</template>

<script>
import api from '../api.js'

export default {
  name: 'DetailPanel',

  props: {
    task: {
      type: Object,
      default: null
    }
  },

  data() {
    return {
      form: {
        name: '',
        description: '',
        priority: 'P1',
        assignee_type: 'coding'
      },
      agentTypes: ['coding', 'review', 'test', 'doc', 'architect', 'integrate'],
      saveMessage: '',
      artifactContent: '',
      loadingFile: false
    }
  },

  computed: {
    hasChanges() {
      if (!this.task) return false

      return (
        this.form.name !== (this.task.name || '') ||
        this.form.description !== (this.task.description || this.task.artifact || '') ||
        this.form.priority !== (this.task.priority || 'P1') ||
        this.form.assignee_type !== (this.task.assignee_type || this.task.type || 'coding')
      )
    },

    meta() {
      return (this.task && this.task.artifact_meta) || {}
    },

    fileName() {
      if (!this.task || !this.task.artifact_path) return ''
      return this.task.artifact_path.split('/').pop()
    },

    // 测试节点能力增强：透传后端 test_result，在详情面板展示用例明细
    testResult() {
      return (this.task && this.task.test_result) || null
    },
    collectedCount() {
      const c = (this.task && this.task.collected_cases) || []
      return Array.isArray(c) ? c.length : 0
    },
    testCases() {
      return (this.testResult && this.testResult.cases) || []
    },

    // 软件工程环节（第2/6/9讲）结构化数据
    seStage() {
      return (this.task && this.task.se_stage) || ''
    },
    seData() {
      return (this.task && this.task.se_data) || null
    },
    seStageLabel() {
      return {
        estimate: '第 6 讲 · 项目估算与进度计划',
        risk: '第 9 讲 · 风险管理',
        metrics: '第 2 讲 · PSP 度量'
      }[this.seStage] || '软件工程环节'
    }
  },

  watch: {
    task: {
      immediate: true,
      handler() {
        this.resetForm()
        this.artifactContent = ''
      }
    }
  },

  methods: {
    // 甘特条：按该行的起止占整个排期的比例定位
    ganttStyle(g) {
      const all = (this.seData && this.seData.gantt) || []
      const total = Math.max(1, ...all.map((x) => x.end))
      const left = (g.start / total) * 100
      const width = Math.max(3, ((g.end - g.start) / total) * 100)
      return { left: left + '%', width: width + '%' }
    },
    resetForm() {
      if (!this.task) {
        this.form = {
          name: '',
          description: '',
          priority: 'P1',
          assignee_type: 'coding'
        }
        this.saveMessage = ''
        return
      }

      this.form = {
        name: this.task.name || '',
        description: this.task.description || this.task.artifact || '',
        priority: this.task.priority || 'P1',
        assignee_type: this.task.assignee_type || this.task.type || 'coding'
      }

      this.saveMessage = ''
    },

    saveChanges() {
      if (!this.task || !this.form.name.trim()) return

      const updatedTask = {
        ...this.task,
        name: this.form.name.trim(),
        description: this.form.description.trim(),
        priority: this.form.priority,
        assignee_type: this.form.assignee_type
      }

      this.$emit('save-task', updatedTask)
      this.saveMessage = '修改已提交'
    },

    async viewArtifact() {
      if (!this.task || !this.task.artifact_path) return
      this.loadingFile = true
      try {
        const res = await api.getArtifactFile(this.task.artifact_path)
        this.artifactContent = res.content || ''
      } catch (e) {
        this.saveMessage = '读取产物失败：' + (e.message || e)
      } finally {
        this.loadingFile = false
      }
    },

    async downloadArtifact() {
      if (!this.task || !this.task.artifact_path) return
      try {
        const res = await api.getArtifactFile(this.task.artifact_path)
        const blob = new Blob([res.content || ''], { type: 'text/plain;charset=utf-8' })
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = this.fileName
        document.body.appendChild(a)
        a.click()
        document.body.removeChild(a)
        URL.revokeObjectURL(url)
      } catch (e) {
        this.saveMessage = '下载失败：' + (e.message || e)
      }
    },

    caseLabel(status) {
      return { passed: '通过', fail: '失败', error: '错误' }[status] || status || '未知'
    },

    statusLabel(status) {
      const labels = {
        pending: '待处理',
        ready: '就绪',
        claimed: '已领取',
        running: '运行中',
        review: '审核中',
        done: '已完成',
        failed: '失败',
        cancelled: '已取消'
      }

      return labels[status] || status || '未知'
    },

    assigneeLabel(type) {
      const labels = {
        agent: 'AI Agent',
        human: '人工处理'
      }

      return labels[type] || type || '未分配'
    }
  }
}
</script>

<style scoped>
.detail-panel {
  height: 100%;
  display: flex;
  flex-direction: column;
  color: #e5e7eb;
  font-size: 13px;
}

.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 22px;
}

.panel-header h3 {
  margin: 0;
  font-size: 16px;
}

.task-id {
  color: #64748b;
  font-size: 11px;
}

.detail-content {
  overflow-y: auto;
  flex: 1;
}

.detail-section {
  padding-bottom: 18px;
  margin-bottom: 18px;
  border-bottom: 1px solid #374151;
}

.detail-section h4 {
  margin: 0 0 16px;
  color: #94a3b8;
  font-size: 12px;
  font-weight: 600;
}

.form-item {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-bottom: 15px;
}

.form-item label,
.info-label {
  color: #9ca3af;
  font-size: 12px;
}

.form-item input,
.form-item textarea,
.form-item select {
  width: 100%;
  padding: 9px 10px;
  border: 1px solid #374151;
  border-radius: 5px;
  outline: none;
  background: #111827;
  color: #e5e7eb;
  font-family: inherit;
  font-size: 13px;
}

.form-item input:focus,
.form-item textarea:focus,
.form-item select:focus {
  border-color: #60a5fa;
}

.form-item textarea {
  resize: vertical;
  min-height: 80px;
}

.info-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 13px 0;
}

.info-value {
  color: #e2e8f0;
  text-align: right;
  overflow-wrap: anywhere;
}

.status-tag,
.dependency-tag {
  padding: 4px 8px;
  border-radius: 4px;
  background: #334155;
  color: #cbd5e1;
  font-size: 11px;
}

.status-done {
  background: #064e3b;
  color: #6ee7b7;
}

.status-running {
  background: #1e3a8a;
  color: #93c5fd;
}

.status-failed {
  background: #7f1d1d;
  color: #fca5a5;
}

.status-review {
  background: #78350f;
  color: #fcd34d;
}

.dependency-list {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.no-dependency {
  color: #64748b;
  font-size: 12px;
}

.readonly-box {
  padding: 8px 10px;
  border: 1px dashed #3b4a63;
  border-radius: 5px;
  background: #172033;
  color: #cbd5e1;
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.art-name {
  color: #e2e8f0;
  font-weight: 600;
}

.dim {
  color: #64748b;
  font-size: 11px;
  margin-top: 3px;
  overflow-wrap: anywhere;
}

.meta-grid {
  margin-bottom: 12px;
}

.ok-text {
  color: #6ee7b7;
}

.bad-text {
  color: #fca5a5;
}

.issue-block {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-bottom: 12px;
}

.issue-item {
  padding: 7px 9px;
  border-radius: 5px;
  font-size: 12px;
  line-height: 1.5;
  background: #172033;
  border-left: 3px solid #64748b;
}

.issue-item.lv-blocker {
  border-left-color: #ef4444;
  color: #fca5a5;
}

.issue-item.lv-warn {
  border-left-color: #f59e0b;
  color: #fcd34d;
}

.issue-item.lv-info {
  border-left-color: #60a5fa;
  color: #93c5fd;
}

.issue-level {
  font-weight: 600;
  margin-right: 4px;
}

.art-actions {
  display: flex;
  gap: 10px;
  margin-bottom: 10px;
}

.ghost-button {
  padding: 7px 13px;
  border: 1px solid #3b4a63;
  border-radius: 5px;
  background: #172033;
  color: #cbd5e1;
  font-size: 12px;
  cursor: pointer;
}

.ghost-button:hover:not(:disabled) {
  border-color: #60a5fa;
  color: #e5e7eb;
}

.ghost-button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.art-preview {
  margin: 0;
  padding: 10px;
  border: 1px solid #374151;
  border-radius: 5px;
  background: #0b1120;
  color: #cbd5e1;
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 260px;
  overflow-y: auto;
}

.action-area {
  display: flex;
  gap: 10px;
  margin-top: 5px;
}

.action-area button {
  padding: 9px 15px;
  border: 0;
  border-radius: 5px;
  cursor: pointer;
  font-size: 12px;
}

.save-button {
  flex: 1;
  background: #2563eb;
  color: white;
}

.save-button:hover:not(:disabled) {
  background: #1d4ed8;
}

.reset-button {
  background: #374151;
  color: #e5e7eb;
}

.action-area button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.save-message {
  margin-top: 10px;
  color: #34d399;
  font-size: 12px;
}

.empty-state {
  margin: auto;
  text-align: center;
  color: #94a3b8;
}

.empty-icon {
  font-size: 32px;
  margin-bottom: 10px;
}

.empty-state p {
  color: #e5e7eb;
}

.empty-state span {
  font-size: 11px;
}

/* 测试结果：用例明细表格 */
.case-table-wrap {
  max-height: 240px;
  overflow-y: auto;
  border: 1px solid #374151;
  border-radius: 5px;
}
.case-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
}
.case-table th {
  position: sticky;
  top: 0;
  background: #1b2437;
  color: #94a3b8;
  text-align: left;
  padding: 7px 9px;
  border-bottom: 1px solid #374151;
  z-index: 1;
}
.case-table td {
  padding: 6px 9px;
  border-bottom: 1px solid #1e293b;
  color: #cbd5e1;
  vertical-align: top;
}
.case-table tr.st-passed:hover { background: #0f2a1f; }
.case-table tr.st-fail,
.case-table tr.st-error { background: #2a0f14; }
.case-name { color: #e2e8f0; }
.case-mod { color: #64748b; font-size: 10px; margin-top: 2px; word-break: break-all; }

/* 失败用例块 */
.fail-block {
  margin-bottom: 10px;
  border: 1px solid #7f1d1d;
  border-radius: 5px;
  background: #1a0f12;
  overflow: hidden;
}
.fail-title {
  padding: 6px 10px;
  color: #fca5a5;
  font-size: 12px;
  background: #2a0f14;
  border-bottom: 1px solid #7f1d1d;
}
.fail-trace {
  margin: 0;
  padding: 9px 10px;
  color: #fca5a5;
  font-size: 10px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 180px;
  overflow-y: auto;
}

/* ===== 软件工程环节（第2/6/9讲）可视化 ===== */
.se-stage-section { border-left: 3px solid #6366f1; }
.se-kpis {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
  margin-bottom: 12px;
}
.se-kpi {
  background: #0f172a;
  border: 1px solid #1e293b;
  border-radius: 5px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.se-kpi span { color: #64748b; font-size: 10px; }
.se-kpi strong { color: #e2e8f0; font-size: 16px; }
.se-kpi strong small { font-size: 10px; color: #94a3b8; font-weight: 400; }
.se-kpi strong.se-path { font-size: 12px; color: #a5b4fc; }
.se-mini-table { margin: 6px 0 12px; border: 1px solid #1e293b; border-radius: 5px; overflow: hidden; }
.se-tr {
  display: grid;
  grid-template-columns: 2fr repeat(5, 1fr);
  gap: 4px;
  padding: 5px 8px;
  font-size: 11px;
  color: #cbd5e1;
  border-bottom: 1px solid #1e293b;
}
.se-tr:last-child { border-bottom: none; }
.se-tr.se-th { background: #16213a; color: #94a3b8; font-weight: 600; }
.se-risk-table .se-tr { grid-template-columns: 40px 2fr 40px 40px 50px 40px; }
.se-risk-name { color: #e2e8f0; }
.warn-text { color: #fbbf24; }
.se-gantt { margin: 6px 0 4px; }
.se-gantt-row { display: flex; align-items: center; gap: 8px; margin-bottom: 5px; }
.se-gantt-name { width: 76px; flex: none; color: #cbd5e1; font-size: 11px; }
.se-gantt-track { position: relative; flex: 1; height: 12px; background: #0f172a; border-radius: 3px; }
.se-gantt-track i { position: absolute; top: 0; height: 12px; background: linear-gradient(90deg,#6366f1,#818cf8); border-radius: 3px; }
.se-gantt-days { width: 40px; flex: none; text-align: right; color: #94a3b8; font-size: 10px; }
.se-mitigation { font-size: 11px; color: #94a3b8; line-height: 1.6; margin-top: 6px; }
.se-mitigation strong { color: #a5b4fc; }
.se-note { font-size: 11px; color: #64748b; line-height: 1.6; }
.se-note code { color: #a5b4fc; }
</style>
