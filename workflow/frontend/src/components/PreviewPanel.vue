<template>
  <!-- ============ 生成应用效果预览（v12 新增） ============
       后端以子进程启动 artifacts/final_project/main.py，返回 localhost URL，
       这里用 iframe 直接嵌入展示。支持重启预览 / 新窗口打开。 -->
  <div class="pv-mask" @click.self="$emit('close')">
    <div class="pv-page">
      <header class="pv-header">
        <div>
          <h3>生成应用效果预览</h3>
          <p>实时预览本项目编排生成的应用（artifacts/final_project），由后端以子进程拉起。</p>
          <p v-if="webNote" class="pv-ai-note">
            {{ webAi ? '✅ 前端由 AI 直接编写' : '⚠ 当前为基线前端' }}：{{ webNote }}
          </p>
        </div>
        <div class="pv-actions">
          <span v-if="url" class="pv-url">{{ url }}</span>
          <a v-if="url" :href="url" target="_blank" rel="noopener" class="pv-link">↗ 新窗口打开</a>
          <button class="icon-btn" :disabled="restarting" @click="restart">
            {{ restarting ? '重启中…' : '↻ 重启预览' }}
          </button>
          <button class="icon-btn" @click="$emit('close')">✕</button>
        </div>
      </header>

      <div class="pv-body">
        <div v-if="loading && !error" class="pv-center">
          <div class="pv-spinner"></div>
          <p>正在启动预览服务…</p>
          <p class="pv-hint" v-if="slowHint">{{ slowHint }}</p>
        </div>
        <div v-else-if="error" class="pv-center pv-error">
          <p class="pv-err-title">{{ error }}</p>
          <p class="pv-hint">{{ errorHint }}</p>
          <div class="pv-err-actions">
            <button class="icon-btn" @click="load">重试</button>
            <button class="icon-btn" @click="checkStatus">检查后端与预览状态</button>
          </div>
          <p v-if="statusText" class="pv-hint">{{ statusText }}</p>
        </div>
        <iframe
          v-show="url && !loading"
          :src="url"
          class="pv-frame"
          @load="ready = true"
        ></iframe>
      </div>
    </div>
  </div>
</template>

<script>
import api, { ApiError } from '../api.js'

export default {
  name: 'PreviewPanel',
  emits: ['close'],
  data() {
    return {
      url: '',
      loading: true,
      error: '',
      restarting: false,
      ready: false,
      slowHint: '',
      errorHint: '',
      statusText: '',
      webAi: false,
      webNote: '',
      timer: null
    }
  },
  mounted() {
    this.load()
  },
  beforeUnmount() {
    if (this.timer) clearTimeout(this.timer)
  },
  methods: {
    async load() {
      this.loading = true
      this.error = ''
      this.errorHint = ''
      this.statusText = ''
      this.slowHint = ''
      this.url = ''
      this.timer = setTimeout(() => {
        if (this.loading) {
          this.slowHint = '后端正在拉起 final_project 子进程（首次启动约 3–8 秒）；若全局锁被长任务占用会多等一会儿，可点「检查后端与预览状态」。'
        }
      }, 4000)
      try {
        const data = await api.getPreview()
        if (!data.ok) {
          this.error = data.error || '启动预览失败'
          this.errorHint = '请确认已运行过一次编排并生成 artifacts/final_project，然后点重试。'
          this.loading = false
          return
        }
        this.url = data.url
        this.webAi = !!data.ai_generated
        this.webNote = data.web_note || ''
        this.loading = false
      } catch (e) {
        this.error = (e instanceof ApiError) ? e.message : String(e)
        this.errorHint = '后端可能仍在执行长任务或预览子进程启动较慢。已解除预览对全局锁的占用；可点「检查后端与预览状态」确认后端在线后再重试。'
        this.loading = false
        this.checkStatus()
      } finally {
        if (this.timer) { clearTimeout(this.timer); this.timer = null }
      }
    },
    async checkStatus() {
      try {
        const st = await api.previewStatus()
        this.statusText = `后端在线 · 预览进程${st.alive ? '运行中' : '未运行'} · 工程文件${st.exists ? '存在' : '不存在'}${st.url ? ' · ' + st.url : ''}`
      } catch (e) {
        this.statusText = '后端状态检查失败：' + ((e instanceof ApiError) ? e.message : String(e))
      }
    },
    async restart() {
      this.restarting = true
      this.error = ''
      this.errorHint = ''
      try {
        const data = await api.restartPreview()
        if (!data.ok) {
          this.error = data.error || '重启失败'
          this.errorHint = '请确认 final_project/main.py 存在且可独立启动。'
        } else {
          this.url = data.url
        }
      } catch (e) {
        this.error = (e instanceof ApiError) ? e.message : String(e)
        this.errorHint = '重启请求超时，请检查后端日志后重试。'
      } finally {
        this.restarting = false
        this.loading = false
      }
    }
  }
}
</script>

<style scoped>
.pv-mask {
  position: fixed; inset: 0; z-index: 70;
  background: rgba(3, 7, 18, 0.72);
  display: flex; align-items: center; justify-content: center;
  padding: 16px 24px 52px;
  box-sizing: border-box;
}
.pv-page {
  width: 1100px; max-width: 96vw; height: calc(100dvh - 108px); max-height: 86vh;
  display: flex; flex-direction: column;
  border: 1px solid #374151; border-radius: 12px;
  background: #1f2937; box-shadow: 0 24px 60px rgba(0,0,0,.55);
  overflow: hidden;
}
.pv-header {
  display: flex; justify-content: space-between; align-items: flex-start; gap: 12px;
  padding: 12px 16px; border-bottom: 1px solid #374151;
}
.pv-header h3 { margin: 0 0 3px; font-size: 15px; color: #e5e7eb; }
.pv-header p { margin: 0; color: #9ca3af; font-size: 11px; }
.pv-ai-note { margin-top: 4px !important; color: #86efac !important; }
.pv-actions { display: flex; align-items: center; gap: 10px; }
.pv-url { color: #60a5fa; font-family: Consolas, monospace; font-size: 11px; }
.pv-link { color: #93c5fd; font-size: 11px; text-decoration: none; }
.pv-link:hover { text-decoration: underline; }
.icon-btn {
  border: 1px solid #3b4a63; background: #1b2437; color: #cbd5e1;
  font-size: 12px; padding: 6px 12px; border-radius: 6px; cursor: pointer;
}
.icon-btn:disabled { opacity: .5; cursor: not-allowed; }
.icon-btn:hover:not(:disabled) { border-color: #60a5fa; color: #dbeafe; }
.pv-body { flex: 1; position: relative; background: #fff; }
.pv-frame { width: 100%; height: 100%; border: 0; background: #fff; }
.pv-center {
  position: absolute; inset: 0; display: flex; flex-direction: column;
  align-items: center; justify-content: center; gap: 14px;
  background: #1f2937; color: #94a3b8;
}
.pv-center p { margin: 0; font-size: 13px; }
.pv-error { color: #fca5a5; padding: 24px; text-align: center; }
.pv-err-title { font-weight: 600; }
.pv-hint { color: #94a3b8; font-size: 12px; max-width: 720px; line-height: 1.7; }
.pv-err-actions { display: flex; gap: 10px; }
.pv-center .icon-btn { color: #e2e8f0; }
.pv-spinner {
  width: 36px; height: 36px; border-radius: 50%;
  border: 3px solid #374151; border-top-color: #60a5fa;
  animation: pv-spin 0.9s linear infinite;
}
@keyframes pv-spin { to { transform: rotate(360deg); } }
</style>
