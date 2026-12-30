<template>
  <!-- 缺陷台账 + 逐条核销（v15）
       对标 AutoWonder / Devin 的 per-finding resolution：
       每条缺陷带稳定编号 + 状态，复审按原编号核销，只对未关闭项返工。 -->
  <div class="fl-mask" @click.self="$emit('close')">
    <div class="fl-page">
      <header class="fl-header">
        <div>
          <h3>缺陷台账 · 逐条核销</h3>
          <p>每条缺陷带稳定编号与状态；复审按原编号逐条核销，返工只针对未关闭项，已关闭项不再重做。</p>
        </div>
        <div class="fl-header-actions">
          <button class="icon-btn" :disabled="busy" @click="load">↻ 刷新</button>
          <button class="icon-btn" @click="$emit('close')">✕</button>
        </div>
      </header>

      <div class="fl-body">
        <div v-if="busy && !findings.length" class="fl-empty">正在读取台账…</div>
        <div v-else-if="!findings.length" class="fl-empty">
          台账为空<br /><span>点「验收成果」或「让 AI 修」后，发现的缺陷会带编号进入这里</span>
        </div>
        <template v-else>
          <!-- 统计条 -->
          <div class="fl-stats">
            <div class="fl-stat"><div class="fl-stat-num">{{ stats.total || 0 }}</div><div class="fl-stat-lab">缺陷总数</div></div>
            <div class="fl-stat bad"><div class="fl-stat-num">{{ stats.open_count || 0 }}</div><div class="fl-stat-lab">待返工</div></div>
            <div class="fl-stat good"><div class="fl-stat-num">{{ stats.closed_count || 0 }}</div><div class="fl-stat-lab">已关闭</div></div>
            <div class="fl-stat warn"><div class="fl-stat-num">{{ stats.regressed_count || 0 }}</div><div class="fl-stat-lab">回归</div></div>
            <div class="fl-stat"><div class="fl-stat-num">{{ stats.close_rate || 0 }}%</div><div class="fl-stat-lab">核销率</div></div>
          </div>

          <!-- 批量操作 -->
          <div class="fl-toolbar">
            <button class="action primary" :disabled="busy" @click="reverify">
              {{ busy ? '复审中…' : '按原编号复审（真模型）' }}
            </button>
            <button class="action" :disabled="busy || !openCount" @click="rework">
              {{ busy ? '排入中…' : `只返工未关闭项（${openCount}）` }}
            </button>
            <span class="fl-hint">复审基于当前源码全量快照，按原编号判定，不重复提已关闭项</span>
          </div>

          <div v-if="notice" class="fl-notice" :class="notice.kind">{{ notice.text }}</div>

          <!-- 缺陷清单 -->
          <div class="fl-list">
            <div v-for="f in findings" :key="f.id" class="fl-card" :class="'sev-' + f.severity">
              <div class="fl-card-head">
                <span class="fl-id">{{ f.id }}</span>
                <span class="fl-sev" :class="'sev-' + f.severity">{{ sevLabel(f.severity) }}</span>
                <span class="fl-status" :class="'st-' + f.status">{{ statusLabel(f.status) }}</span>
                <span class="fl-title">{{ f.title }}</span>
              </div>
              <div class="fl-card-meta">
                <span v-if="f.target_file" class="fl-meta">文件：{{ f.target_file }}</span>
                <span v-if="f.target_node" class="fl-meta">节点：{{ f.target_node }}</span>
                <span class="fl-meta">来源：{{ sourceLabel(f.source) }}</span>
                <span class="fl-meta">更新：{{ f.updated_at }}</span>
              </div>
              <div v-if="f.instruction" class="fl-instruction"><b>改法：</b>{{ f.instruction }}</div>
              <div v-if="f.evidence && f.evidence.length" class="fl-evidence">
                <b>证据：</b>
                <span v-for="(e, i) in f.evidence" :key="i" class="fl-ev-chip">{{ e }}</span>
              </div>
              <div v-if="f.status_note" class="fl-note">{{ statusLabel(f.status) }}：{{ f.status_note }}</div>
              <div class="fl-card-actions">
                <label>标记：</label>
                <select v-model="draft[f.id]" :disabled="busy" class="fl-select">
                  <option value="open">待修</option>
                  <option value="fixed">已修待复审</option>
                  <option value="closed">已关闭</option>
                  <option value="unresolved">复审未通过</option>
                  <option value="regressed">回归</option>
                  <option value="deferred">暂缓（需理由）</option>
                </select>
                <input v-model.trim="notes[f.id]" class="fl-note-input"
                       placeholder="理由 / 判定说明（暂缓必填）" :disabled="busy" />
                <button class="action small" :disabled="busy" @click="mark(f)">应用</button>
              </div>
              <div v-if="f.rounds && f.rounds.length > 1" class="fl-history">
                轨迹：{{ f.rounds.slice(-4).map(r => statusLabel(r.status)).join(' → ') }}
              </div>
            </div>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<script>
import api from '../api'

export default {
  name: 'FindingLedgerPanel',
  props: {
    findings: { type: Array, default: () => [] },
    stats: { type: Object, default: () => ({}) }
  },
  data() {
    return { busy: false, draft: {}, notes: {}, notice: null }
  },
  computed: {
    openCount() { return this.stats.open_count || 0 }
  },
  methods: {
    sevLabel(s) { return ({ blocker: '阻塞', warn: '警告', info: '提示' })[s] || s || '提示' },
    statusLabel(s) {
      return ({ open: '待修', fixed: '已修待复审', closed: '已关闭',
                unresolved: '复审未通过', regressed: '回归', deferred: '暂缓' })[s] || s || '待修'
    },
    sourceLabel(s) { return ({ review: '验收', test: '测试', reverify: '复审', manual: '人工' })[s] || s || '—' },
    async load() {
      this.busy = true
      try {
        const data = await api.getFindings()
        this.$emit('update', data)
        this.flash('ok', `已同步台账：${(data.stats || {}).total || 0} 条缺陷`)
      } catch (e) {
        this.flash('error', '读取台账失败：' + e.message)
      } finally { this.busy = false }
    },
    async mark(f) {
      const status = this.draft[f.id] || f.status
      const note = this.notes[f.id] || ''
      this.busy = true
      try {
        const data = await api.setFindingStatus(f.id, status, note)
        if (!data.ok) { this.flash('error', data.error || '标记失败'); return }
        this.$emit('update', data)
        this.flash('ok', `${f.id} 已标记为「${this.statusLabel(status)}」`)
      } catch (e) {
        this.flash('error', '标记失败：' + e.message)
      } finally { this.busy = false }
    },
    async reverify() {
      this.busy = true
      try {
        const data = await api.reverifyFindings()
        this.$emit('update', data)
        this.flash(data.model_used ? 'ok' : 'warn',
          data.reply || (data.model_used ? '复审完成' : '未调用真实模型，状态未改动'))
      } catch (e) {
        this.flash('error', '复审失败：' + e.message)
      } finally { this.busy = false }
    },
    async rework() {
      this.busy = true
      try {
        const data = await api.reworkFindings()
        this.$emit('update', data)
        this.flash(data.ok ? 'ok' : 'warn', data.reply || '返工排入完成')
      } catch (e) {
        this.flash('error', '返工排入失败：' + e.message)
      } finally { this.busy = false }
    },
    flash(kind, text) {
      this.notice = { kind, text }
      clearTimeout(this._noticeTimer)
      this._noticeTimer = setTimeout(() => { this.notice = null }, 6000)
    }
  }
}
</script>

<style scoped>
.fl-mask { position: fixed; inset: 0; background: rgba(0,0,0,.42); display: flex; align-items: center; justify-content: center; z-index: 1200; }
.fl-page { width: min(940px, 94vw); max-height: 88vh; display: flex; flex-direction: column; background: var(--card); color: var(--card-foreground); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
.fl-header { padding: 16px 20px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.fl-header h3 { margin: 0 0 4px; font-size: 15px; font-weight: 500; }
.fl-header p { margin: 0; font-size: 12px; color: var(--muted-foreground); line-height: 1.5; }
.fl-header-actions { display: flex; gap: 8px; flex-shrink: 0; }
.icon-btn { background: var(--secondary); color: var(--secondary-foreground); border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer; }
.icon-btn:disabled { opacity: .5; cursor: not-allowed; }
.fl-body { padding: 16px 20px; overflow-y: auto; }
.fl-empty { text-align: center; color: var(--muted-foreground); padding: 48px 12px; font-size: 13px; line-height: 1.7; }
.fl-empty span { font-size: 12px; }
.fl-stats { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
.fl-stat { flex: 1; min-width: 100px; background: var(--muted); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; text-align: center; }
.fl-stat-num { font-size: 20px; font-weight: 500; }
.fl-stat-lab { font-size: 12px; color: var(--muted-foreground); margin-top: 2px; }
.fl-stat.bad .fl-stat-num { color: var(--status-danger); }
.fl-stat.good .fl-stat-num { color: var(--status-success); }
.fl-stat.warn .fl-stat-num { color: var(--status-warning); }
.fl-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.action { background: var(--secondary); color: var(--secondary-foreground); border: 1px solid var(--border); border-radius: 6px; padding: 7px 12px; font-size: 12px; cursor: pointer; }
.action.primary { background: var(--status-info-surface); border-color: var(--status-info); color: var(--foreground); }
.action.small { padding: 4px 10px; }
.action:disabled { opacity: .5; cursor: not-allowed; }
.fl-hint { font-size: 12px; color: var(--muted-foreground); }
.fl-notice { padding: 9px 12px; border-radius: 6px; font-size: 12px; margin-bottom: 12px; line-height: 1.5; white-space: pre-wrap; }
.fl-notice.ok { background: var(--status-success-surface); color: var(--foreground); }
.fl-notice.warn { background: var(--status-warning-surface); color: var(--foreground); }
.fl-notice.error { background: var(--status-danger-surface); color: var(--foreground); }
.fl-list { display: flex; flex-direction: column; gap: 10px; }
.fl-card { border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; background: var(--card); }
.fl-card.sev-blocker { border-left: 3px solid var(--status-danger); }
.fl-card.sev-warn { border-left: 3px solid var(--status-warning); }
.fl-card-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.fl-id { font-family: var(--font-mono); font-size: 12px; font-weight: 500; }
.fl-sev, .fl-status { font-size: 11px; padding: 2px 7px; border-radius: 10px; border: 1px solid var(--border); }
.fl-sev.sev-blocker { background: var(--status-danger-surface); }
.fl-sev.sev-warn { background: var(--status-warning-surface); }
.fl-status.st-closed { background: var(--status-success-surface); }
.fl-status.st-open, .fl-status.st-unresolved { background: var(--status-warning-surface); }
.fl-status.st-regressed { background: var(--status-danger-surface); }
.fl-title { font-size: 13px; font-weight: 500; flex: 1; min-width: 160px; }
.fl-card-meta { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 8px; }
.fl-meta { font-size: 11px; color: var(--muted-foreground); }
.fl-instruction, .fl-evidence, .fl-note { font-size: 12px; margin-top: 8px; line-height: 1.6; }
.fl-instruction b, .fl-evidence b { font-weight: 500; }
.fl-ev-chip { display: inline-block; background: var(--muted); border: 1px solid var(--border); border-radius: 4px; padding: 1px 6px; margin: 2px 4px 0 0; font-size: 11px; }
.fl-note { color: var(--muted-foreground); }
.fl-card-actions { display: flex; align-items: center; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.fl-card-actions label { font-size: 12px; color: var(--muted-foreground); }
.fl-select, .fl-note-input { background: var(--background); color: var(--foreground); border: 1px solid var(--border); border-radius: 6px; padding: 4px 8px; font-size: 12px; }
.fl-note-input { flex: 1; min-width: 140px; }
.fl-history { font-size: 11px; color: var(--muted-foreground); margin-top: 8px; }
</style>
