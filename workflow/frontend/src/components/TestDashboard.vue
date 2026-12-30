<template>
  <!-- ============ 测试结果可视化仪表盘（v12 新增） ============
       汇总所有测试节点的 test_result：总通过率、各节点状态、
       用例分布、失败清单、测试报告汇总。纯 CSS 图表，无第三方依赖。 -->
  <div class="td-mask" @click.self="$emit('close')">
    <div class="td-page">
      <header class="td-header">
        <div>
          <h3>测试结果可视化</h3>
          <p>按交付资料分层真跑 unittest（单元/集成/冒烟/负向/验收/非功能/回归）→ 失败回传 AI 修到全绿 → Benchmark 裁判按真实结果复核。</p>
          <p v-if="runIds.length" class="td-run">当前运行批次：{{ runIds.join(' · ') }}</p>
        </div>
        <div class="td-header-actions">
          <span v-if="summary.ran" class="td-rate-badge">
            通过率 {{ summary.total ? summary.rate + '%' : '—' }}
          </span>
          <button class="icon-btn" @click="$emit('refresh')">↻ 刷新</button>
          <button class="icon-btn" @click="$emit('close')">✕</button>
        </div>
      </header>

      <div class="td-body">
        <!-- Benchmark 模型裁判：内嵌在测试节点里，属于测试环节本身 -->
        <div class="td-bench" :class="benchReady ? 'ok' : 'wait'">
          <div class="td-bench-text">
            <strong>Benchmark 模型裁判（测试环节内嵌 · 非独立评测）</strong>
            <span v-if="benchReady">已就绪：{{ benchModel }} @ {{ benchmarkStatus.base_url }} · 测试节点真跑后自动把「代码 + 真实测试结果」交给它按标准打分</span>
            <span v-else>执行到测试节点时需调用 Benchmark 模型：{{ (benchmarkStatus && benchmarkStatus.reason) || '请创建并提供 Benchmark 模型 API（base_url / api_key / model）' }}</span>
            <span v-if="judgeSummary.count" class="td-judge-sum">
              本次测试裁判：{{ judgeSummary.count }} 个节点已评分 · 平均 <b>{{ judgeSummary.avg }}</b> / 100
              <template v-for="j in judgeSummary.items" :key="j.id"> · {{ j.id }} {{ j.total }} 分</template>
            </span>
          </div>
          <div class="td-bench-actions">
            <button class="icon-btn" :disabled="rerunning" @click="$emit('rerun')">
              {{ rerunning ? '⏳ 真跑并裁判中…' : '▶ 重跑分层测试 + Benchmark 裁判' }}
            </button>
            <button class="icon-btn" @click="$emit('openBench')">{{ benchReady ? '裁判模型配置' : '去填写 Benchmark API →' }}</button>
          </div>
        </div>
        <div class="td-bench td-heal" :class="selfHeal && selfHeal.enabled ? 'ok' : 'wait'">
          <div class="td-bench-text">
            <strong>🤖 AI 错误自修复闭环（失败即回传 → 改真实源码 → 复测通过才进下一步）</strong>
            <span v-if="selfHeal && selfHeal.latest && selfHeal.latest.ok">
              最近一次：{{ selfHeal.latest.rounds }} 轮 AI 修复后复测全绿 · {{ selfHeal.latest.at }}
            </span>
            <span v-else-if="selfHeal && selfHeal.latest">
              最近一次：{{ selfHeal.latest.rounds }} 轮仍未通过 — {{ selfHeal.latest.reason }}
            </span>
            <span v-else>测试失败时自动把真实报错与相关源码回传给 AI 直接改文件并复测，不会停在人工门或反复卡住。</span>
          </div>
          <div class="td-bench-actions">
            <button class="icon-btn" :disabled="healing" @click="$emit('runSelfHeal')">
              {{ healing ? '⏳ AI 修复中…' : '🤖 立即让 AI 修到通过' }}
            </button>
          </div>
        </div>
        <div class="td-note">
          <b>测试口径（对齐交付资料，去掉 Benchmark 重复评测）：</b>
          ① 子进程真跑 <code>python -m unittest</code> 覆盖「单元 / 集成 / 冒烟 BVT / 负向异常 / 验收 / 非功能 / 回归」七个必要层次，通过率以真实退出码为准；
          ② 失败 → 真实 traceback 与 E0–E7 分级回传 AI 直接修改源码并复测，全绿才放行；
          ③ Benchmark 模型（{{ benchModel }}）仅在测试节点内做一次裁判复核，不另设并列测试节点或评测台。
        </div>
        <div v-if="!testTasks.length" class="td-empty">
          暂无测试数据<br /><span>运行一次编排（含测试节点）后这里会展示可视化结果</span>
        </div>

        <template v-else>
          <!-- 无任何用例时的说明，避免把「未执行 / 无用例」误读成 0% 通过 -->
          <div v-if="summary.total === 0" class="td-hint">
            当前图的测试节点还没有可统计的用例：可能是尚未执行测试，或生成工程（final_project）里还没有 tests/。
            完成一次带代码生成的编排后，点「刷新」即可看到真实通过率。
          </div>
          <!-- 顶部统计 + 通过率圆环 -->
          <div class="stat-row">
            <div class="ring-card">
              <div class="ring" :style="ringStyle">
                <div class="ring-inner">
                  <div class="ring-num">{{ summary.total ? summary.rate + '%' : '—' }}</div>
                  <div class="ring-label">总通过率</div>
                </div>
              </div>
            </div>
            <div class="stat-card">
              <div class="stat-num">{{ testTasks.length }}</div>
              <div class="stat-label">测试节点</div>
              <div class="stat-sub">已执行 {{ summary.ran }} 个</div>
            </div>
            <div class="stat-card ok">
              <div class="stat-num">{{ summary.total }}</div>
              <div class="stat-label">总用例（去重）</div>
              <div class="stat-sub">按用例唯一计数，不重复累加全量回归</div>
            </div>
            <div class="stat-card good">
              <div class="stat-num">{{ summary.passed }}</div>
              <div class="stat-label">通过</div>
              <div class="stat-sub">passed</div>
            </div>
            <div class="stat-card bad">
              <div class="stat-num">{{ summary.failed }}</div>
              <div class="stat-label">失败</div>
              <div class="stat-sub">fail / error</div>
            </div>
          </div>

          <!-- 资料对齐：测试计划分层与测试矩阵（08-测试.md） -->
          <div class="td-section">
            <h4>测试计划分层覆盖（对齐《08-测试.md》）</h4>
            <div class="layer-grid">
              <div v-for="l in layerRows" :key="l.name" class="layer-card" :class="l.total ? (l.failed ? 'warn' : 'ok') : 'idle'">
                <div class="layer-name">{{ l.name }}</div>
                <div class="layer-num">{{ l.total ? l.passed + '/' + l.total : '—' }}</div>
                <div class="layer-sub">{{ l.scope }}</div>
              </div>
            </div>
            <div class="td-note" style="margin: 10px 0 0">
              <b>测试矩阵与缺陷闭环：</b>黑盒（HTTP 接口）+ 白盒（静态扫描）；负向用例见 <code>test_negative.py</code>，非功能见 <code>test_nonfunctional.py</code>；
              Bug 生命周期：报告 → 定级 Sev1–Sev3 → 修根因 → 代码审查 → 回归验证 → 关闭；错误分级 E0–E7 自动路由回退重跑。
            </div>
          </div>

          <!-- 各测试节点状态 + 用例条形图 -->
          <div class="td-section">
            <h4>各测试节点执行情况</h4>
            <div class="node-list">
              <div v-for="t in testTasks" :key="t.id" class="node-row">
                <div class="node-head">
                  <span class="node-id">{{ t.id }}</span>
                  <span class="node-name">{{ t.name }}</span>
                  <span v-if="t.test_result && t.test_result.scope === 'all'" class="scope-tag">全量回归（与其他节点用例重复）</span>
                  <span class="node-status" :class="'st-' + t.status">{{ statusLabel(t.status) }}</span>
                </div>
                <div v-if="t.test_result && (t.test_result.total || 0) === 0" class="node-bar-label dim">
                  0 个用例
                  <span v-if="t.test_result.reason">（{{ t.test_result.reason }}）</span>
                </div>
                <div v-else-if="t.test_result" class="node-bar-wrap">
                  <div class="node-bar">
                    <div class="bar-pass" :style="{ width: barPass(t) + '%' }"></div>
                    <div class="bar-fail" :style="{ width: barFail(t) + '%' }"></div>
                  </div>
                  <div class="node-bar-label">
                    <span class="ok-text">{{ t.test_result.passed || 0 }} 通过</span>
                    <span class="bad-text">{{ t.test_result.failed || 0 }} 失败</span>
                    <span class="dim">/ {{ t.test_result.total || 0 }} 用例</span>
                    <span v-if="t.test_result.ok" class="result-tag pass">✓ 通过</span>
                    <span v-else class="result-tag fail">✗ 失败</span>
                  </div>
                </div>
                <div v-else class="node-bar-label dim">（该节点尚未执行测试）</div>
                <div v-if="t.benchmark && t.benchmark.ok" class="node-judge">
                  Benchmark 裁判：<b>{{ t.benchmark.total }} / 100</b>
                  <span class="dim">（{{ benchModel }} · {{ t.benchmark.comment || '—' }}）</span>
                </div>
                <div v-else-if="t.benchmark && !t.benchmark.ok" class="node-judge dim">
                  Benchmark 裁判未出分：{{ t.benchmark.error || t.benchmark.message || '等待 API' }}
                </div>
              </div>
            </div>
          </div>

          <!-- 失败用例清单（仅失败时展示，直接把真实 traceback 交给 AI 修到通过） -->
          <div v-if="summary.failures.length" class="td-section">
            <h4>失败用例清单（{{ summary.failures.length }}）</h4>
            <div class="fail-list">
              <div v-for="(f, i) in summary.failures" :key="i" class="fail-item">
                <div class="fail-head">
                  <span class="fail-node">节点 {{ f.node || '未定位' }}</span>
                  <span class="fail-name">{{ f.test }}</span>
                </div>
                <pre class="fail-trace">{{ (f.trace || '').slice(0, 400) }}</pre>
              </div>
              <button class="fail-fix-all fix-loop-btn" :disabled="healing || fixing" @click="$emit('runSelfHeal')">
                🤖 把真实报错回传 AI 修到通过并复测
              </button>
            </div>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<script>
export default {
  name: 'TestDashboard',
  props: {
    tasks: { type: Array, default: () => [] },
    fixing: { type: Boolean, default: false },
    rerunning: { type: Boolean, default: false },
    healing: { type: Boolean, default: false },
    benchmarkStatus: { type: Object, default: null },
    selfHeal: { type: Object, default: null }
  },
  emits: ['close', 'refresh', 'fixTests', 'fixAll', 'openBench', 'rerun', 'runSelfHeal'],
  computed: {
    benchReady() { return !!(this.benchmarkStatus && this.benchmarkStatus.ready) },
    benchModel() { return (this.benchmarkStatus && this.benchmarkStatus.model) || 'Benchmark 模型' },
    judgeSummary() {
      const items = []
      for (const t of this.testTasks) {
        const b = t.benchmark
        if (b && b.ok && typeof b.total === 'number') {
          items.push({ id: t.id, total: b.total })
        }
      }
      const avg = items.length
        ? (items.reduce((s, x) => s + x.total, 0) / items.length).toFixed(1)
        : '—'
      return { count: items.length, avg, items }
    },
    // 测试节点：类型为 test / 指派给 test 的节点，或已产生 test_result 的节点；
    // 环境/基线检查（check=env）不是用例测试，排除，避免误显示「未执行」
    testTasks() {
      return (this.tasks || []).filter(t =>
        t.check !== 'env' && (
          t.type === 'test' || t.assignee_type === 'test' ||
          t.test_result || (t.collected_cases && t.collected_cases.length)
        )
      )
    },
    summary() {
      // 按「用例」去重统计：集成/阶段测试（scope=all）会把同一批用例再跑一遍，
      // 如果直接累加各节点 total，就会把 5 个用例算成 14 个。这里以
      // module::name 作为唯一键，只保留每个用例的一条结果。
      const seenCases = new Map()   // key -> 'passed' | 'failed'
      const failures = []
      const seenFailures = new Set()
      let ran = 0
      for (const t of this.testTasks) {
        const r = t.test_result
        if (!r) continue
        ran++
        const cases = r.cases || []
        if (cases.length) {
          for (const c of cases) {
            const key = (c.module || '') + '::' + (c.name || '')
            if (!seenCases.has(key)) {
              seenCases.set(key, c.status === 'passed' ? 'passed' : 'failed')
            }
          }
        } else {
          // 老数据没有逐条用例：退化为按节点聚合数计入（互不共享，不做跨节点去重）
          for (let i = 0; i < (r.passed || 0); i++) seenCases.set(t.id + '#p' + i, 'passed')
          for (let i = 0; i < (r.failed || 0); i++) seenCases.set(t.id + '#f' + i, 'failed')
        }
        for (const f of (r.failures || [])) {
          const node = f.node || t.id
          const key = node + '::' + (f.test || '')
          if (seenFailures.has(key)) continue
          seenFailures.add(key)
          failures.push({ ...f, node })
        }
      }
      let passed = 0
      for (const s of seenCases.values()) {
        if (s === 'passed') passed++
      }
      const total = seenCases.size
      return {
        total, passed, failed: total - passed, ran,
        rate: total ? Math.round((passed / total) * 100) : 0,
        failures
      }
    },
    /** 按资料《08-测试.md》的测试计划分层汇总真实用例 */
    layerRows() {
      const defs = [
        ['单元测试', '每 feature 一个 tests/test_T_*.py'],
        ['集成测试', 'HTTP 服务启动 + 核心链路'],
        ['冒烟/BVT', '前端资产、登录态、导航路由契约'],
        ['负向/异常', '空 payload / 缺必填 / 非法 id / 不存在记录'],
        ['验收测试', '逐条对照 DesignSpec 验收标准'],
        ['非功能测试', '性能 P95 / 安全 / 离线兼容性'],
        ['回归测试', 'scope=all 全量重跑']
      ]
      const seen = new Map()
      for (const t of this.testTasks) {
        for (const c of ((t.test_result && t.test_result.cases) || [])) {
          const key = (c.module || '') + '::' + (c.name || '')
          if (!seen.has(key)) seen.set(key, c)
        }
      }
      return defs.map(([name, scope]) => {
        const rows = Array.from(seen.values()).filter(c => (c.layer || '') === name)
        return {
          name, scope, total: rows.length,
          passed: rows.filter(c => c.status === 'passed').length,
          failed: rows.filter(c => c.status !== 'passed').length
        }
      })
    },
    /** 从日志路径提取运行批次号，让重跑后即使通过率相同也能看出数据已更新 */
    runIds() {
      const ids = []
      for (const t of this.testTasks) {
        const path = String((t.test_result && t.test_result.log_path) || '')
        const m = path.match(/runs[\\/]+(\d{8}_\d{6})/)
        if (m && !ids.includes(m[1])) ids.push(m[1])
      }
      return ids
    },
    ringStyle() {
      const r = this.summary.rate
      // conic-gradient 画通过率圆环：绿色通过，红色剩余
      return { background: `conic-gradient(#10b981 0% ${r}%, #1e293b ${r}% 100%)` }
    }
  },
  methods: {
    barPass(t) {
      const r = t.test_result
      if (!r || !r.total) return 0
      return Math.round(((r.passed || 0) / r.total) * 100)
    },
    barFail(t) {
      const r = t.test_result
      if (!r || !r.total) return 0
      return Math.round(((r.failed || 0) / r.total) * 100)
    },
    statusLabel(s) {
      return { pending: '待处理', ready: '就绪', claimed: '已认领', running: '执行中',
        review: '评审中', done: '已完成', failed: '失败', cancelled: '已取消' }[s] || s
    }
  }
}
</script>

<style scoped>
.td-note { margin: 10px 0; padding: 8px 12px; border-radius: 7px; background: #0f172a; border: 1px solid #334155; color: #cbd5e1; font-size: 12px; line-height: 1.7; }
.td-note code { color: #93c5fd; }
.td-mask {
  position: fixed; inset: 0; z-index: 70;
  background: rgba(3, 7, 18, 0.72);
  display: flex; align-items: center; justify-content: center;
  padding: 16px 24px 52px;
  box-sizing: border-box;
}
.td-page {
  width: 980px; max-width: 96vw; height: calc(100dvh - 104px); max-height: 86vh;
  display: flex; flex-direction: column;
  border: 1px solid #374151; border-radius: 12px;
  background: #1f2937; box-shadow: 0 24px 60px rgba(0,0,0,.55);
  overflow: hidden;
}
.td-bench {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 10px 14px; border-radius: 8px; margin-bottom: 14px; font-size: 12px;
  border: 1px solid #b45309; background: #3b2a07; color: #fde68a;
}
.td-bench.ok { border-color: #166534; background: #052e16; color: #86efac; }
.td-bench-text { display: flex; flex-direction: column; gap: 3px; }
.td-bench-text span { opacity: .9; }
.td-bench-actions { display: flex; gap: 8px; flex-shrink: 0; flex-wrap: wrap; }
.td-judge-sum { color: #fcd34d; font-size: 11px; }
.td-bench.ok .td-judge-sum { color: #a7f3d0; }
.node-judge { margin-top: 8px; padding: 5px 8px; border-radius: 5px; background: #0f172a; color: #93c5fd; font-size: 11px; }
.node-judge b { color: #6ee7b7; }
.td-header {
  display: flex; justify-content: space-between; align-items: flex-start; gap: 12px;
  padding: 14px 18px; border-bottom: 1px solid #374151;
}
.td-header h3 { margin: 0 0 4px; font-size: 16px; color: #e5e7eb; }
.td-header p { margin: 0; color: #9ca3af; font-size: 12px; }
.td-header p.td-run { margin-top: 4px; color: #60a5fa; font-size: 11px; font-family: Consolas, monospace; }
.td-header-actions { display: flex; align-items: center; gap: 10px; }
.td-rate-badge {
  background: #064e3b; color: #6ee7b7; padding: 4px 12px; border-radius: 14px;
  font-size: 13px; font-weight: 600;
}
.icon-btn {
  border: 1px solid #3b4a63; background: #1b2437; color: #cbd5e1;
  font-size: 12px; padding: 6px 12px; border-radius: 6px; cursor: pointer;
}
.icon-btn:hover { border-color: #60a5fa; color: #dbeafe; }
.td-body { flex: 1; overflow-y: auto; padding: 16px 18px; }
.td-empty { text-align: center; color: #94a3b8; font-size: 14px; padding: 80px 10px; line-height: 2; }
.td-empty span { font-size: 11px; color: #64748b; }
.td-hint {
  margin-bottom: 14px; padding: 10px 14px; border-radius: 8px;
  background: #1c2a1e; border: 1px solid #3f6212; color: #d9f99d;
  font-size: 12px; line-height: 1.7;
}

/* 统计行 */
.stat-row { display: flex; gap: 12px; margin-bottom: 18px; align-items: stretch; }
.ring-card { flex-shrink: 0; display: flex; align-items: center; justify-content: center; padding: 8px; }
.ring {
  width: 96px; height: 96px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
}
.ring-inner {
  width: 72px; height: 72px; border-radius: 50%; background: #1f2937;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
}
.ring-num { font-size: 20px; font-weight: 700; color: #6ee7b7; }
.ring-label { font-size: 10px; color: #94a3b8; }
.stat-card {
  flex: 1; background: #172033; border: 1px solid #2b3a52; border-radius: 9px;
  padding: 12px; display: flex; flex-direction: column; justify-content: center;
}
.stat-card.ok { border-color: #1e40af; }
.stat-card.good { border-color: #065f46; }
.stat-card.bad { border-color: #7f1d1d; }
.stat-num { font-size: 26px; font-weight: 700; color: #e5e7eb; }
.stat-card.good .stat-num { color: #6ee7b7; }
.stat-card.bad .stat-num { color: #fca5a5; }
.stat-label { font-size: 12px; color: #94a3b8; margin-top: 2px; }
.stat-sub { font-size: 10px; color: #64748b; margin-top: 4px; }

.td-section { margin-bottom: 20px; padding-bottom: 16px; border-bottom: 1px solid #2b3a52; }
.td-section h4 { margin: 0 0 12px; color: #94a3b8; font-size: 12px; font-weight: 600; }

.layer-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(125px, 1fr)); gap: 8px; }
.layer-card { background: #172033; border: 1px solid #2b3a52; border-radius: 8px; padding: 9px 10px; }
.layer-card.ok { border-color: #065f46; }
.layer-card.warn { border-color: #7f1d1d; }
.layer-name { color: #cbd5e1; font-size: 11px; font-weight: 600; }
.layer-num { color: #6ee7b7; font-size: 18px; font-weight: 700; margin: 4px 0; }
.layer-card.warn .layer-num { color: #fca5a5; }
.layer-card.idle .layer-num { color: #64748b; }
.layer-sub { color: #64748b; font-size: 10px; line-height: 1.4; }

.node-list { display: flex; flex-direction: column; gap: 10px; }
.node-row { background: #172033; border: 1px solid #2b3a52; border-radius: 8px; padding: 10px 12px; }
.node-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.node-id { color: #60a5fa; font-family: Consolas, monospace; font-size: 11px; background: #1e3a5f; padding: 2px 7px; border-radius: 4px; }
.node-name { color: #e5e7eb; font-size: 12px; flex: 1; }
.node-status { font-size: 10px; padding: 2px 8px; border-radius: 10px; background: #334155; color: #cbd5e1; }
.scope-tag { font-size: 10px; padding: 2px 8px; border-radius: 10px; background: #3f2d0e; color: #fcd34d; }
.node-status.st-done { background: #064e3b; color: #6ee7b7; }
.node-status.st-failed { background: #7f1d1d; color: #fca5a5; }
.node-status.st-running { background: #1e3a8a; color: #93c5fd; }

.node-bar-wrap { margin-top: 4px; }
.node-bar { display: flex; height: 14px; background: #111827; border-radius: 4px; overflow: hidden; }
.bar-pass { background: #10b981; }
.bar-fail { background: #ef4444; }
.node-bar-label { display: flex; gap: 12px; align-items: center; margin-top: 5px; font-size: 11px; }
.ok-text { color: #6ee7b7; }
.bad-text { color: #fca5a5; }
.dim { color: #64748b; }
.result-tag { font-size: 10px; padding: 1px 8px; border-radius: 10px; background: #334155; color: #cbd5e1; }
.result-tag.pass { background: #064e3b; color: #6ee7b7; }
.result-tag.fail { background: #7f1d1d; color: #fca5a5; }

.fail-list { display: flex; flex-direction: column; gap: 8px; }
.fail-item { background: #1a0f12; border: 1px solid #7f1d1d; border-radius: 6px; overflow: hidden; }
.fail-head { padding: 6px 10px; background: #2a0f14; color: #fca5a5; font-size: 11px; display: flex; gap: 10px; }
.fail-node { color: #fcd34d; font-family: Consolas, monospace; }
.fail-trace { margin: 0; padding: 8px 10px; color: #fca5a5; font-size: 10px; line-height: 1.6; white-space: pre-wrap; word-break: break-all; max-height: 100px; overflow-y: auto; }
.fail-fix-btn { margin: 6px 10px 10px; padding: 4px 12px; background: #92400e; color: #fde68a; border: 1px solid #b45309; border-radius: 5px; font-size: 11px; cursor: pointer; }
.fail-fix-btn:hover:not(:disabled) { background: #b45309; }
.fail-fix-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.fail-fix-all { width: 100%; padding: 8px; background: #1e3a8a; color: #bfdbfe; border: 1px solid #2563eb; border-radius: 6px; font-size: 12px; cursor: pointer; }
.fail-fix-all:hover:not(:disabled) { background: #2563eb; }
.fail-fix-all:disabled { opacity: 0.45; cursor: not-allowed; }
.fix-loop-btn { margin-top: 6px; background: #065f46; color: #d1fae5; border-color: #059669; }
.fix-loop-btn:hover:not(:disabled) { background: #047857; }

.report-list { display: flex; flex-direction: column; gap: 8px; }
.report-item { background: #172033; border: 1px solid #2b3a52; border-radius: 6px; padding: 9px 12px; }
.report-head { display: flex; align-items: center; gap: 10px; font-size: 12px; color: #e5e7eb; }
.report-id { color: #60a5fa; font-family: Consolas, monospace; font-size: 11px; background: #1e3a5f; padding: 2px 6px; border-radius: 4px; }
.report-meta { margin-top: 5px; font-size: 11px; color: #94a3b8; display: flex; flex-wrap: wrap; gap: 6px; }
.log-path { color: #64748b; font-family: Consolas, monospace; font-size: 10px; }

/* PPT08 标准化测试视图 */
.std-block { margin-bottom: 18px; padding: 12px 14px; background: #141d2e; border: 1px solid #2b3a52; border-radius: 8px; }
.std-title { font-size: 13px; color: #93c5fd; font-weight: 600; margin-bottom: 10px; }
.std-src { font-size: 10px; color: #64748b; font-weight: normal; margin-left: 8px; }
.std-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.std-card { background: #172033; border: 1px solid #2b3a52; border-radius: 7px; padding: 10px 12px; }
.std-card h5 { margin: 0 0 8px; font-size: 11px; color: #cbd5e1; }
.std-matrix-row { display: flex; justify-content: space-between; font-size: 11px; padding: 3px 0; }
.std-mname { color: #94a3b8; }
.std-mnum { color: #e5e7eb; font-family: Consolas, monospace; }
.std-mrate { color: #6ee7b7; font-family: Consolas, monospace; }
.std-flow { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.std-flow-item { display: inline-flex; align-items: center; gap: 3px; }
.std-flow-item b { font-size: 10px; color: #cbd5e1; font-weight: normal; }
.std-flow-item em { font-size: 10px; color: #fbbf24; font-style: normal; }
.std-flow-item i { color: #64748b; font-style: normal; margin: 0 3px; }
.std-note { font-size: 10px; color: #64748b; margin-top: 8px; line-height: 1.5; }
.std-sev-row { display: flex; justify-content: space-between; align-items: center; padding: 3px 0; font-size: 11px; }
.std-sev-tag { padding: 1px 8px; border-radius: 10px; background: #334155; color: #cbd5e1; }
.std-sev-tag.sv-fatal { background: #7f1d1d; color: #fca5a5; }
.std-sev-tag.sv-critical { background: #9a3412; color: #fed7aa; }
.std-sev-tag.sv-normal { background: #1e3a5f; color: #bfdbfe; }
.std-sev-tag.sv-minor { background: #334155; color: #cbd5e1; }
.std-sev-num { color: #e5e7eb; font-family: Consolas, monospace; }
.std-levels { display: flex; flex-wrap: wrap; gap: 4px; }
.std-level { font-size: 10px; padding: 2px 6px; border-radius: 4px; background: #1e3a5f; color: #93c5fd; font-family: Consolas, monospace; }
.std-level.lv-E0, .std-level.lv-E5, .std-level.lv-E6 { background: #7f1d1d; color: #fca5a5; }
</style>
