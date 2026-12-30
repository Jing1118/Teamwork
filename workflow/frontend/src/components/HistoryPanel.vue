<template>
  <!-- ============ 运行历史记录面板（v12 新增） ============
       每次 run 收敛后自动归档到 artifacts/history/<run_id>/，
       本面板读取 /api/history 展示历史列表、单次详情与事件流。 -->
  <div class="hist-mask" @click.self="$emit('close')">
    <div class="hist-page">
      <header class="hist-header">
        <div>
          <h3>运行历史记录</h3>
          <p>每次 run 收敛后自动归档：任务图快照 + 事件流 + 方案快照。reset 不会清除历史。</p>
        </div>
        <div class="hist-header-actions">
          <button class="icon-btn" :disabled="loading" @click="loadList">
            {{ loading ? '刷新中…' : '↻ 刷新' }}
          </button>
          <button class="icon-btn" @click="$emit('close')">✕</button>
        </div>
      </header>

      <div class="hist-body">
        <!-- 左侧：历史列表 -->
        <div class="hist-list">
          <div v-if="!runs.length && !loading" class="hist-empty">
            暂无历史记录<br /><span>运行一次编排后会自动归档</span>
          </div>
          <div
            v-for="r in runs"
            :key="r.run_id"
            :class="['hist-item', { active: selected === r.run_id }]"
            @click="selectRun(r.run_id)"
          >
            <div class="hist-item-top">
              <span class="hist-project">{{ r.project || '未命名项目' }}</span>
              <span class="hist-mode" :title="r.codegen_mode">{{ modeLabel(r.codegen_mode) }}</span>
            </div>
            <div class="hist-item-mid">
              <span class="hist-id">{{ r.run_id }}</span>
              <span class="hist-pct">{{ pct(r) }}%</span>
            </div>
            <div class="hist-item-bar">
              <div class="hist-bar-fill" :style="{ width: pct(r) + '%' }"></div>
            </div>
            <div class="hist-item-bot">
              <span>{{ r.archived_at }}</span>
              <span>{{ taskDone(r) }}/{{ r.task_count }} 任务 · {{ r.event_count }} 事件</span>
            </div>
          </div>
        </div>

        <!-- 右侧：详情 -->
        <div class="hist-detail">
          <div v-if="!detail" class="hist-empty">
            选择左侧一条记录查看详情
          </div>

          <template v-else>
            <div class="detail-section">
              <h4>运行摘要</h4>
              <div class="info-grid">
                <div class="info-row"><span>项目</span><b>{{ detail.project || '—' }}</b></div>
                <div class="info-row"><span>归档时间</span><b>{{ detail.archived_at }}</b></div>
                <div class="info-row"><span>停止原因</span><b>{{ detail.stop_reason }}</b></div>
                <div class="info-row"><span>生成模式</span><b>{{ modeLabel(detail.codegen_mode) }}</b></div>
                <div class="info-row"><span>方案版本</span><b>{{ detail.spec_version || '（无方案）' }}</b></div>
                <div class="info-row"><span>功能数</span><b>{{ detail.feature_count }}</b></div>
                <div class="info-row"><span>任务 / 完成</span><b>{{ detail.task_count }} / {{ detail.done }}</b></div>
                <div class="info-row"><span>事件数</span><b>{{ detail.event_count }}</b></div>
              </div>
            </div>

            <div class="detail-section">
              <h4>任务图节点（{{ (detail.graph_nodes || []).length }}）</h4>
              <div class="nodes-wrap">
                <table class="nodes-table">
                  <thead>
                    <tr><th>ID</th><th>节点</th><th>阶段</th><th>状态</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="n in detail.graph_nodes" :key="n.id">
                      <td class="node-id">{{ n.id }}</td>
                      <td>{{ n.name }}</td>
                      <td>{{ n.phase || '—' }}</td>
                      <td><span class="st-tag" :class="'st-' + n.status">{{ n.status }}</span></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <div class="detail-section">
              <div class="section-title-row">
                <h4>事件流（{{ trace.length }}）</h4>
                <button class="tiny-btn" @click="loadTrace(selected)">刷新</button>
              </div>
              <div class="trace-wrap">
                <div
                  v-for="(e, i) in trace"
                  :key="i"
                  :class="['trace-item', 'ev-' + e.event]"
                >
                  <span class="trace-seq">#{{ e.seq }}</span>
                  <span class="trace-event">{{ e.event }}</span>
                  <span class="trace-payload">{{ shortPayload(e) }}</span>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import api from '../api.js'

export default {
  name: 'HistoryPanel',
  emits: ['close'],
  data() {
    return {
      runs: [],
      selected: null,
      detail: null,
      trace: [],
      loading: false,
      detailLoading: false
    }
  },
  mounted() {
    this.loadList()
  },
  methods: {
    async loadList() {
      this.loading = true
      try {
        const res = await api.getHistory(100)
        this.runs = (res && res.runs) || res || []
      } catch (e) {
        this.runs = []
      } finally {
        this.loading = false
      }
    },
    async selectRun(runId) {
      this.selected = runId
      this.detail = null
      this.trace = []
      this.detailLoading = true
      try {
        const [detail, trace] = await Promise.all([
          api.getRunDetail(runId).catch(() => null),
          api.getRunTrace(runId, 500).catch(() => [])
        ])
        this.detail = detail
        this.trace = Array.isArray(trace) ? trace : (trace && trace.events) || []
      } finally {
        this.detailLoading = false
      }
    },
    loadTrace(runId) {
      this.selectRun(runId)
    },
    modeLabel(m) {
      return { template: '模板路径', llm: '通用 AI', auto: '自动' }[m] || m || '—'
    },
    pct(r) {
      const p = (r && r.progress) || {}
      return Math.round(p.percent != null ? p.percent : 0)
    },
    taskDone(r) {
      const p = (r && r.progress) || {}
      return p.done != null ? p.done : (r.done || 0)
    },
    shortPayload(e) {
      try {
        const p = e.payload || e.data || {}
        const keys = Object.keys(p)
        if (!keys.length) return ''
        const s = JSON.stringify(p)
        return s.length > 120 ? s.slice(0, 120) + '…' : s
      } catch {
        return ''
      }
    }
  }
}
</script>

<style scoped>
.hist-mask {
  position: fixed;
  inset: 0;
  z-index: 70;
  background: rgba(3, 7, 18, 0.72);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}
.hist-page {
  width: 1040px;
  max-width: 96vw;
  height: 86vh;
  display: flex;
  flex-direction: column;
  border: 1px solid #374151;
  border-radius: 12px;
  background: #1f2937;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
  overflow: hidden;
}
.hist-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 14px 18px;
  border-bottom: 1px solid #374151;
}
.hist-header h3 { margin: 0 0 4px; font-size: 16px; color: #e5e7eb; }
.hist-header p { margin: 0; color: #9ca3af; font-size: 12px; }
.hist-header-actions { display: flex; gap: 8px; }
.icon-btn {
  border: 1px solid #3b4a63;
  background: #1b2437;
  color: #cbd5e1;
  font-size: 12px;
  padding: 6px 12px;
  border-radius: 6px;
  cursor: pointer;
}
.icon-btn:hover:not(:disabled) { border-color: #60a5fa; color: #dbeafe; }
.icon-btn:disabled { opacity: 0.4; cursor: not-allowed; }

.hist-body {
  flex: 1;
  display: flex;
  min-height: 0;
}
.hist-list {
  width: 320px;
  flex-shrink: 0;
  border-right: 1px solid #374151;
  overflow-y: auto;
  padding: 10px;
}
.hist-detail {
  flex: 1;
  overflow-y: auto;
  padding: 14px 18px;
}
.hist-empty {
  text-align: center;
  color: #94a3b8;
  font-size: 13px;
  padding: 40px 10px;
  line-height: 1.8;
}
.hist-empty span { font-size: 11px; color: #64748b; }

.hist-item {
  border: 1px solid #2b3a52;
  border-radius: 8px;
  background: #172033;
  padding: 10px 12px;
  margin-bottom: 8px;
  cursor: pointer;
  transition: 0.15s;
}
.hist-item:hover { border-color: #4b5f7e; }
.hist-item.active { border-color: #60a5fa; background: #1b2c47; box-shadow: 0 0 0 1px #60a5fa inset; }
.hist-item-top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px; }
.hist-project { color: #e5e7eb; font-size: 13px; font-weight: 600; }
.hist-mode { color: #93c5fd; font-size: 10px; background: #1e3a5f; padding: 2px 6px; border-radius: 4px; }
.hist-item-mid { display: flex; justify-content: space-between; align-items: baseline; }
.hist-id { color: #9ca3af; font-size: 11px; font-family: Consolas, monospace; }
.hist-pct { color: #6ee7b7; font-size: 13px; font-weight: 600; }
.hist-item-bar { height: 4px; background: #111827; border-radius: 2px; margin: 5px 0; overflow: hidden; }
.hist-bar-fill { height: 100%; background: linear-gradient(90deg, #2563eb, #60a5fa); }
.hist-item-bot { display: flex; justify-content: space-between; color: #64748b; font-size: 10px; }

.detail-section {
  margin-bottom: 20px;
  padding-bottom: 16px;
  border-bottom: 1px solid #2b3a52;
}
.detail-section h4 {
  margin: 0 0 12px;
  color: #94a3b8;
  font-size: 12px;
  font-weight: 600;
}
.section-title-row { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.section-title-row h4 { margin: 0; }
.tiny-btn {
  border: 1px solid #3b4a63;
  background: #1b2437;
  color: #cbd5e1;
  font-size: 11px;
  padding: 3px 10px;
  border-radius: 5px;
  cursor: pointer;
}
.tiny-btn:hover { border-color: #60a5fa; }

.info-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 24px; }
.info-row { display: flex; justify-content: space-between; font-size: 12px; padding: 3px 0; }
.info-row span { color: #94a3b8; }
.info-row b { color: #e5e7eb; font-weight: 500; text-align: right; }

.nodes-wrap { max-height: 220px; overflow-y: auto; border: 1px solid #374151; border-radius: 6px; }
.nodes-table { width: 100%; border-collapse: collapse; font-size: 11px; }
.nodes-table th {
  position: sticky; top: 0; background: #1b2437; color: #94a3b8;
  text-align: left; padding: 7px 10px; border-bottom: 1px solid #374151;
}
.nodes-table td { padding: 5px 10px; border-bottom: 1px solid #1e293b; color: #cbd5e1; }
.node-id { color: #60a5fa; font-family: Consolas, monospace; font-size: 10px; }
.st-tag { padding: 2px 7px; border-radius: 4px; font-size: 10px; background: #334155; color: #cbd5e1; }
.st-tag.st-done { background: #064e3b; color: #6ee7b7; }
.st-tag.st-running { background: #1e3a8a; color: #93c5fd; }
.st-tag.st-failed { background: #7f1d1d; color: #fca5a5; }
.st-tag.st-review { background: #78350f; color: #fcd34d; }

.trace-wrap { max-height: 300px; overflow-y: auto; border: 1px solid #374151; border-radius: 6px; background: #0b1120; padding: 6px; }
.trace-item {
  display: flex; gap: 8px; align-items: baseline;
  font-size: 11px; line-height: 1.8; padding: 1px 4px;
  border-bottom: 1px solid #111827;
}
.trace-item:last-child { border-bottom: 0; }
.trace-seq { color: #475569; font-family: Consolas, monospace; flex-shrink: 0; width: 36px; }
.trace-event { color: #c4b5fd; font-weight: 600; flex-shrink: 0; width: 130px; }
.trace-item.ev-error_routed .trace-event,
.trace-item.ev-task_failed .trace-event { color: #fca5a5; }
.trace-item.ev-run_finished .trace-event { color: #6ee7b7; }
.trace-payload { color: #94a3b8; word-break: break-all; font-family: Consolas, monospace; font-size: 10px; }
</style>
