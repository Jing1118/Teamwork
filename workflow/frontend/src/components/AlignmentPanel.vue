<template>
  <!-- ============ 软件工程 10 讲逐项对齐（本轮新增） ============
       把 10 份课程 PPT 的每一个知识点逐条列出（含 PPT 页码），
       标注它在系统中的真实落点。数据来自后端 /api/alignment。 -->
  <div class="al-page">
    <header class="al-header">
      <div>
        <h3>📐 软件工程 10 讲 · 逐项对齐</h3>
        <p v-if="payload">
          PPT 每一项都有落点：共 {{ payload.total }} 个知识点，覆盖 {{ payload.lectures }} 讲 ——
          <span class="al-cat tool">工具 {{ cat.tool }}</span>
          <span class="al-cat mech">机制 {{ cat.mech }}</span>
          <span class="al-cat doc">文档 {{ cat.doc }}</span>
        </p>
        <p v-else class="al-muted">正在载入对齐数据…</p>
      </div>
      <div class="al-actions">
        <input v-model="keyword" class="al-search" placeholder="搜索知识点 / 产物路径…" />
        <button class="icon-btn" @click="load">↻ 刷新</button>
      </div>
    </header>

    <div v-if="error" class="al-error">{{ error }}</div>

    <div v-if="payload" class="al-body">
      <nav class="al-sidebar">
        <button :class="{ active: current === 'all' }" @click="current = 'all'">
          全部 <span>{{ payload.total }}</span>
        </button>
        <button v-for="no in lectureNos" :key="no"
                :class="{ active: current === no }" @click="current = no">
          {{ no }}. {{ shortName(no) }} <span>{{ count(no) }}</span>
        </button>
      </nav>

      <div class="al-main">
        <div v-for="block in blocks" :key="block.no" class="al-block">
          <h4>第 {{ parseInt(block.no, 10) }} 讲 · {{ block.name }}</h4>
          <table class="al-table">
            <thead>
              <tr>
                <th style="width:52px">编号</th>
                <th style="width:82px">PPT 页</th>
                <th>知识点</th>
                <th style="width:64px">类别</th>
                <th>项目落点</th>
                <th style="width:250px">产物路径</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="it in block.items" :key="it.code">
                <td class="al-code">{{ it.code }}</td>
                <td class="al-ppt">{{ it.ppt }}</td>
                <td>{{ it.name }}</td>
                <td>
                  <span class="al-cat" :class="catClass(it.category)">{{ it.category }}</span>
                </td>
                <td class="al-landing">{{ it.landing }}</td>
                <td><code>{{ it.artifact }}</code></td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="!blocks.length" class="al-empty">没有匹配的知识点，换个关键词试试。</div>
      </div>
    </div>

    <footer class="al-footer">
      <span>工具=可运行脚本 · 机制=编排器能力 · 文档=文档/模板落地</span>
      <span v-if="payload">生成时间 {{ payload.generated_at }}</span>
    </footer>
  </div>
</template>

<script>
import api from '../api.js'

export default {
  name: 'AlignmentPanel',
  data() {
    return {
      payload: null,
      current: 'all',
      keyword: '',
      error: ''
    }
  },
  computed: {
    lectureNos() {
      return this.payload ? Object.keys(this.payload.by_lecture).sort() : []
    },
    cat() {
      const c = this.payload ? this.payload.category_count : {}
      return { tool: c['工具'] || 0, mech: c['机制'] || 0, doc: c['文档'] || 0 }
    },
    blocks() {
      if (!this.payload) return []
      const kw = this.keyword.trim().toLowerCase()
      const match = (it) => !kw ||
        [it.name, it.landing, it.artifact, it.ppt, it.code].join(' ').toLowerCase().includes(kw)
      const nos = this.current === 'all' ? this.lectureNos : [this.current]
      return nos.map(no => ({
        no,
        name: this.payload.lecture_names[no] || '',
        items: (this.payload.by_lecture[no] || []).filter(match)
      })).filter(b => b.items.length)
    }
  },
  methods: {
    parseInt,
    shortName(no) {
      const n = { '01': '软件工程', '02': '个人流程', '03': '规范审查', '04': '团队流程',
                  '05': '需求设计', '06': '估算进度', '07': '评审技术', '08': '测试',
                  '09': '风险管理', '10': '集成交付' }
      return n[no] || ''
    },
    count(no) {
      return (this.payload?.by_lecture[no] || []).length
    },
    catClass(c) {
      return c === '工具' ? 'tool' : (c === '机制' ? 'mech' : 'doc')
    },
    async load() {
      this.error = ''
      try {
        const r = await api.getAlignment()
        if (r && r.ok && r.data) this.payload = r.data
        else if (r && r.data) this.payload = r.data
        else this.error = '对齐数据格式异常'
      } catch (e) {
        this.error = '无法载入对齐数据：' + (e && e.message ? e.message : e)
      }
    }
  },
  mounted() { this.load() }
}
</script>

<style scoped>
.al-page { position: fixed; inset: 0; z-index: 900; background: #f5f7fb; display: flex; flex-direction: column; }
.al-header { display: flex; justify-content: space-between; align-items: flex-start; padding: 18px 28px 14px; background: #fff; border-bottom: 1px solid #e5e9f0; }
.al-header h3 { margin: 0 0 6px; font-size: 18px; color: #1f2a44; }
.al-header p { margin: 0; font-size: 12px; color: #64748b; }
.al-muted { color: #94a3b8 !important; }
.al-actions { display: flex; gap: 8px; align-items: center; }
.al-search { border: 1px solid #d8dee9; border-radius: 6px; padding: 7px 10px; font-size: 12px; width: 230px; outline: none; }
.al-search:focus { border-color: #4f6ef7; }
.icon-btn { border: 1px solid #d8dee9; background: #fff; border-radius: 6px; padding: 7px 11px; font-size: 12px; cursor: pointer; color: #475569; }
.icon-btn:hover { background: #f1f5f9; }
.al-error { margin: 12px 28px; padding: 10px 14px; background: #fef2f2; color: #b91c1c; border-radius: 6px; font-size: 12px; }
.al-body { flex: 1; display: flex; min-height: 0; }
.al-sidebar { width: 190px; flex-shrink: 0; background: #fff; border-right: 1px solid #e5e9f0; padding: 12px 8px; overflow-y: auto; }
.al-sidebar button { display: flex; justify-content: space-between; width: 100%; border: 0; background: transparent; padding: 9px 10px; border-radius: 6px; font-size: 12px; color: #475569; cursor: pointer; text-align: left; }
.al-sidebar button:hover { background: #f1f5f9; }
.al-sidebar button.active { background: #eef2ff; color: #4338ca; font-weight: 600; }
.al-sidebar button span { color: #94a3b8; font-size: 11px; }
.al-main { flex: 1; overflow-y: auto; padding: 18px 28px; }
.al-block { margin-bottom: 26px; }
.al-block h4 { margin: 0 0 10px; font-size: 14px; color: #1f2a44; padding-left: 10px; border-left: 3px solid #4f6ef7; }
.al-table { width: 100%; border-collapse: collapse; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(15,23,42,.06); }
.al-table th { background: #f8fafc; color: #64748b; font-size: 11px; font-weight: 600; text-align: left; padding: 9px 10px; border-bottom: 1px solid #e9edf3; }
.al-table td { padding: 8px 10px; font-size: 12px; color: #334155; border-bottom: 1px solid #f1f5f9; vertical-align: top; }
.al-table tr:last-child td { border-bottom: 0; }
.al-table tr:hover td { background: #fafbff; }
.al-code { color: #6366f1; font-weight: 600; }
.al-ppt { color: #0ea5e9; white-space: nowrap; }
.al-landing { color: #475569; }
.al-table code { font-size: 11px; color: #0f766e; background: #f0fdfa; padding: 1px 5px; border-radius: 4px; }
.al-cat { display: inline-block; padding: 1px 7px; border-radius: 10px; font-size: 11px; }
.al-cat.tool { background: #dcfce7; color: #166534; }
.al-cat.mech { background: #dbeafe; color: #1e40af; }
.al-cat.doc { background: #fef3c7; color: #92400e; }
.al-header .al-cat { margin-left: 6px; }
.al-empty { text-align: center; color: #94a3b8; padding: 40px; font-size: 13px; }
.al-footer { display: flex; justify-content: space-between; padding: 8px 28px; background: #fff; border-top: 1px solid #e5e9f0; font-size: 11px; color: #94a3b8; }
</style>
