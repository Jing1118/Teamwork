<template>
  <!-- ============ Benchmark 裁判模型配置（测试环节内嵌，不设并列评测台） ============
       测试节点真跑分层 unittest 后，自动把「代码 + 真实测试结果 + 需求」交给它复核打分。
       已按要求删除独立的「流水线基准评测 / 样本评测」等重复入口，本页只保留 API 配置与连通性测试。 -->
  <div class="bm-mask" @click.self="$emit('close')">
    <div class="bm-page">
      <header class="bm-header">
        <div>
          <h3>🧪 Benchmark 裁判模型 · 测试环节内嵌</h3>
          <p><b>裁判直接用于测试环节</b>：测试验收节点真跑 <code>python -m unittest</code>（单元/集成/冒烟/负向/验收/非功能/回归）后，自动调用 Benchmark 模型按需求与代码复核打分；本页仅用于配置 / 测试该裁判模型的 API，不再单设并列评测台。</p>
        </div>
        <button class="icon-btn" @click="$emit('close')">✕</button>
      </header>

      <div class="bm-body">
        <div class="bm-section">
          <h4>Benchmark 裁判模型 API
            <span class="bm-dim">（测试节点真跑分层 unittest 后直接调用；未单独填写时自动复用主模型 API，也可独立覆盖，保存即热加载）</span>
          </h4>
          <div class="bm-status" :class="(bench && bench.ready) ? 'ok' : 'wait'">
            <template v-if="bench && bench.ready">✓ 已配置：{{ bench.model }} @ {{ bench.base_url }} · Key {{ bench.key_masked }}<span v-if="bench.key_source === 'main_llm'">（复用主模型）</span></template>
            <template v-else>⚠ 尚未就绪：{{ (bench && bench.reason) || '请创建并填写 Benchmark API（base_url / api_key / model）' }}</template>
          </div>
          <div v-if="bench && bench.note" class="bm-dim" style="margin:-4px 0 8px">{{ bench.note }}</div>
          <div class="bm-form">
            <label>Base URL
              <input v-model.trim="bcfg.base_url" placeholder="如 https://open.bigmodel.cn/api/paas/v4 或 https://api.xxx.com/v1" />
            </label>
            <label>API Key
              <input v-model.trim="bcfg.api_key" type="password" placeholder="在模型平台控制台创建的 API Key" autocomplete="off" />
            </label>
            <label>模型名称
              <input v-model.trim="bcfg.model" placeholder="如 glm-4-flash / benchmark-model" />
            </label>
            <label class="bm-chk"><input type="checkbox" v-model="bcfg.enabled" /> 启用 Benchmark 模型调用</label>
          </div>
          <div class="bm-form-actions">
            <button class="bm-run" :disabled="bcfgBusy || !online" @click="saveBenchCfg">{{ bcfgBusy ? '保存中…' : '保存 Benchmark API' }}</button>
            <button class="bm-ghost" :disabled="bcfgBusy || !(bench && bench.ready)" @click="testBenchCfg">测试连接</button>
            <span v-if="bcfgMsg" class="bm-msg" :class="bcfgOk ? 'ok' : 'bad'">{{ bcfgMsg }}</span>
          </div>
        </div>

      </div>
    </div>
  </div>
</template>

<script>
import api from '../api.js'

export default {
  name: 'BenchmarkPanel',
  props: { online: { type: Boolean, default: false } },
  data() {
    return {
      bench: null,
      bcfg: { enabled: true, base_url: '', api_key: '', model: '', timeout: 120 },
      bcfgBusy: false, bcfgMsg: '', bcfgOk: false
    }
  },
  mounted() { this.loadBench() },
  methods: {
    async loadBench() {
      try {
        const st = await api.benchmarkStatus()
        this.bench = st
        if (st) {
          this.bcfg.enabled = !!st.enabled
          this.bcfg.base_url = st.base_url || ''
          this.bcfg.model = st.model || ''
          this.bcfg.timeout = st.timeout || 120
        }
      } catch { /* 后端未连接时静默 */ }
    },
    async saveBenchCfg() {
      if (this.bcfgBusy) return
      this.bcfgBusy = true; this.bcfgMsg = ''; this.bcfgOk = false
      try {
        const data = await api.saveBenchmarkConfig({ ...this.bcfg })
        this.bench = data.status
        this.bcfgMsg = (data.status && data.status.ready)
          ? '已保存并生效：' + data.status.model + ' @ ' + data.status.base_url
          : '已保存，但尚未就绪：' + ((data.status && data.status.reason) || '')
        this.bcfgOk = !!(data.status && data.status.ready)
      } catch (e) {
        this.bcfgMsg = '保存失败：' + e.message
      } finally { this.bcfgBusy = false }
    },
    async testBenchCfg() {
      if (this.bcfgBusy) return
      this.bcfgBusy = true; this.bcfgMsg = ''; this.bcfgOk = false
      try {
        const res = await api.testBenchmark()
        this.bcfgOk = !!res.ok
        this.bcfgMsg = res.message || (res.ok ? '连接成功' : ('连接失败：' + (res.error || '')))
        if (res.status) this.bench = res.status
      } catch (e) {
        this.bcfgMsg = '测试连接失败：' + e.message
      } finally { this.bcfgBusy = false }
    },
  }
}
</script>

<style scoped>
.bm-mask { position: fixed; inset: 0; z-index: 75; background: rgba(3,7,18,.72); display: flex; align-items: center; justify-content: center; padding: 16px 24px 52px; box-sizing: border-box; }
.bm-page { width: 940px; max-width: 96vw; height: calc(100dvh - 104px); max-height: 88vh; display: flex; flex-direction: column; border: 1px solid #374151; border-radius: 12px; background: #1f2937; box-shadow: 0 24px 60px rgba(0,0,0,.55); overflow: hidden; }
.bm-status { margin: 8px 0 10px; padding: 8px 10px; border-radius: 6px; font-size: 12px; line-height: 1.6; }
.bm-status.ok { background: #052e16; color: #86efac; }
.bm-status.wait { background: #3b2a07; color: #fde68a; }
.bm-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 12px; margin-bottom: 10px; }
.bm-form label { display: flex; flex-direction: column; gap: 4px; font-size: 11px; color: #94a3b8; }
.bm-form input[type="text"], .bm-form input[type="password"], .bm-form input:not([type]) {
  padding: 6px 8px; border-radius: 5px; border: 1px solid #334155; background: #0f172a; color: #e5e7eb; font-size: 12px;
}
.bm-form .bm-chk { flex-direction: row; align-items: center; gap: 6px; grid-column: 1 / -1; }
.bm-form-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.bm-ghost { padding: 6px 12px; border-radius: 6px; border: 1px solid #3b4a63; background: #1b2437; color: #cbd5e1; font-size: 12px; cursor: pointer; }
.bm-ghost:hover:not(:disabled) { border-color: #60a5fa; color: #dbeafe; }
.bm-ghost:disabled { opacity: .5; cursor: not-allowed; }
.bm-msg { font-size: 12px; }
.bm-msg.ok { color: #86efac; }
.bm-msg.bad { color: #fca5a5; }
.bm-eval-row { display: flex; gap: 8px; align-items: baseline; padding: 6px 0; border-bottom: 1px dashed #2b3a52; font-size: 11px; flex-wrap: wrap; }
.bm-case-sev.sev-pass { background: #14532d; color: #86efac; }
.bm-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; padding: 14px 18px; border-bottom: 1px solid #374151; }
.bm-header h3 { margin: 0 0 4px; font-size: 16px; color: #e5e7eb; }
.bm-header p { margin: 0; color: #9ca3af; font-size: 12px; line-height: 1.6; }
.icon-btn { border: 1px solid #3b4a63; background: #1b2437; color: #cbd5e1; font-size: 12px; padding: 6px 12px; border-radius: 6px; cursor: pointer; }
.icon-btn:hover { border-color: #60a5fa; }
.bm-body { flex: 1; overflow-y: auto; padding: 16px 18px; }
.bm-controls { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; padding: 12px 14px; background: #172033; border: 1px solid #2b3a52; border-radius: 8px; margin-bottom: 16px; }
.bm-controls label { display: flex; align-items: center; gap: 8px; font-size: 12px; color: #cbd5e1; }
.bm-controls select { background: #0f172a; color: #e5e7eb; border: 1px solid #334155; border-radius: 5px; padding: 4px 8px; }
.bm-chk input { accent-color: #3b82f6; }
.bm-run { margin-left: auto; padding: 7px 18px; background: #1d4ed8; color: #fff; border: 1px solid #2563eb; border-radius: 6px; font-size: 12px; cursor: pointer; }
.bm-run:hover:not(:disabled) { background: #2563eb; }
.bm-run:disabled { opacity: .5; cursor: not-allowed; }
.bm-warn { color: #fca5a5; font-size: 11px; }
.bm-error { padding: 10px 14px; background: #3f1518; color: #fca5a5; border-radius: 6px; font-size: 12px; margin-bottom: 14px; }
.bm-section { margin-bottom: 18px; padding-bottom: 14px; border-bottom: 1px solid #2b3a52; }
.bm-section h4 { margin: 0 0 10px; color: #93c5fd; font-size: 13px; }
.bm-dim { color: #64748b; font-size: 11px; font-weight: normal; }
.bm-compare { display: flex; align-items: stretch; gap: 12px; }
.bm-strategy { flex: 1; background: #172033; border: 1px solid #2b3a52; border-radius: 8px; padding: 12px; }
.bm-strategy.bulk { border-color: #7f1d1d; }
.bm-strategy.ledger { border-color: #065f46; }
.bm-st-name { font-size: 13px; font-weight: 600; margin-bottom: 10px; color: #e5e7eb; }
.bm-strategy.bulk .bm-st-name { color: #fca5a5; }
.bm-strategy.ledger .bm-st-name { color: #6ee7b7; }
.bm-metric { display: flex; justify-content: space-between; padding: 4px 0; font-size: 12px; border-bottom: 1px dashed #2b3a52; }
.bm-metric span { color: #94a3b8; }
.bm-metric b { color: #e5e7eb; font-family: Consolas, monospace; }
.bm-vs { display: flex; align-items: center; color: #fcd34d; font-weight: 700; font-size: 14px; }
.bm-report { margin-top: 12px; }
.bm-report summary { cursor: pointer; color: #60a5fa; font-size: 12px; }
.bm-report pre { margin-top: 8px; padding: 12px; background: #0f172a; color: #cbd5e1; border-radius: 6px; font-size: 11px; line-height: 1.6; white-space: pre-wrap; max-height: 320px; overflow-y: auto; }
.bm-cases { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.bm-case { display: flex; align-items: center; gap: 8px; background: #172033; border: 1px solid #2b3a52; border-radius: 6px; padding: 8px 10px; font-size: 11px; }
.bm-case-id { color: #60a5fa; font-family: Consolas, monospace; }
.bm-case-title { flex: 1; color: #e5e7eb; }
.bm-case-sev { padding: 1px 7px; border-radius: 10px; background: #334155; color: #cbd5e1; }
.bm-case-sev.sev-blocker, .bm-case-sev.sev-fatal { background: #7f1d1d; color: #fca5a5; }
.bm-method { margin: 10px 0 0; line-height: 1.6; }
.bm-history { display: flex; flex-direction: column; gap: 6px; }
.bm-hist-row { display: flex; align-items: center; gap: 12px; padding: 8px 10px; background: #172033; border: 1px solid #2b3a52; border-radius: 6px; font-size: 11px; cursor: pointer; }
.bm-hist-row:hover { border-color: #60a5fa; }
.bm-hist-id { color: #60a5fa; font-family: Consolas, monospace; }
.bm-hist-meta { color: #94a3b8; }
.bm-hist-rate { color: #e5e7eb; margin-left: auto; }
.bm-hist-open { color: #fcd34d; }
/* ---- 流水线基准评测 ---- */
.bm-section.pb { background: #172033; border: 1px solid #2b3a52; border-radius: 8px; padding: 12px 14px; }
.pb-ctl { margin-bottom: 10px; padding: 8px 10px; background: #0f172a; }
.pb-score { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin: 6px 0 12px; }
.pb-num { font-size: 40px; font-weight: 700; color: #e5e7eb; line-height: 1; font-family: Consolas, monospace; }
.pb-num span { font-size: 14px; color: #64748b; font-weight: 400; }
.pb-grade { padding: 4px 12px; border-radius: 999px; font-size: 13px; font-weight: 600; }
.pb-grade.g-A { background: #14532d; color: #86efac; }
.pb-grade.g-B { background: #1e3a8a; color: #93c5fd; }
.pb-grade.g-C { background: #3b2a07; color: #fde68a; }
.pb-grade.g-D, .pb-grade.g-E { background: #7f1d1d; color: #fca5a5; }
.pb-meta { display: flex; flex-wrap: wrap; gap: 4px 16px; font-size: 11px; color: #94a3b8; }
.pb-table { width: 100%; border-collapse: collapse; font-size: 11px; }
.pb-table th { text-align: left; color: #93c5fd; font-weight: 600; padding: 6px 8px; border-bottom: 1px solid #2b3a52; }
.pb-table td { padding: 6px 8px; border-bottom: 1px dashed #2b3a52; color: #cbd5e1; vertical-align: top; }
.pb-table .pb-ok { color: #6ee7b7; font-weight: 600; }
.pb-table .pb-part { color: #fde68a; font-weight: 600; }
.pb-detail { color: #94a3b8; max-width: 320px; overflow-wrap: anywhere; }
.pb-judge { margin-top: 10px; padding: 8px 10px; background: #0f172a; border-radius: 6px; font-size: 12px; color: #cbd5e1; line-height: 1.7; }
.pb-jrow { font-size: 11px; color: #94a3b8; }
.pb-hist { margin-top: 10px; }
</style>
