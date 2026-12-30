<template>
  <div class="artifact-panel">
    <div class="ap-toolbar">
      <h3>产物与问题台账</h3>
      <div class="ap-toolbar-btns">
        <button class="primary" :disabled="!hasPackage || downloading" @click="downloadPackage">
          {{ downloading ? '打包中…' : '⬇ 下载成品软件' }}
        </button>
        <button class="ghost" :disabled="loading" @click="refresh">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </div>

    <p class="ap-summary">
      产物 {{ artifacts.length }} 个 · 问题 {{ issues.length }} 条
      <span v-if="hasPackage" class="ap-hint">· 最终工程已就绪，可打包下载</span>
    </p>

    <p v-if="dlMsg" class="ap-dlmsg">{{ dlMsg }}</p>

    <div class="ap-section">
      <h4>项目产物</h4>
      <section class="project-group current-group">
        <button class="group-toggle" @click="currentOpen = !currentOpen">
          <span class="chevron">{{ currentOpen ? '▾' : '▸' }}</span>
          <span>当前项目</span><span class="group-count">{{ currentArtifacts.length }}</span>
          <span class="group-name">{{ currentProjectName }}</span>
        </button>
        <div v-if="currentOpen" class="group-body">
          <ArtifactList :artifacts="currentArtifacts" :artifact-path="artifactPath" @open="open" @download="download" />
          <p v-if="!currentArtifacts.length" class="empty">当前项目暂无产物</p>
        </div>
      </section>

      <section class="project-group old-group">
        <button class="group-toggle" @click="oldOpen = !oldOpen">
          <span class="chevron">{{ oldOpen ? '▾' : '▸' }}</span>
          <span>旧项目</span><span class="group-count">{{ oldProjects.length }} 个项目 · {{ oldArtifactCount }} 个文件</span>
        </button>
        <div v-if="oldOpen" class="group-body old-project-list">
          <section v-for="project in oldProjects" :key="project.key" class="project-subgroup">
            <button class="group-toggle project-toggle" @click="toggleProject(project.key)">
              <span class="chevron">{{ isProjectOpen(project.key) ? '▾' : '▸' }}</span>
              <span class="project-name">{{ project.name }}</span>
              <span class="group-count">{{ project.artifacts.length }}</span>
            </button>
            <div v-if="isProjectOpen(project.key)" class="group-body">
              <ArtifactList :artifacts="project.artifacts" :artifact-path="artifactPath" @open="open" @download="download" />
            </div>
          </section>
          <p v-if="!oldProjects.length" class="empty">暂无历史项目产物</p>
        </div>
      </section>
    </div>

    <div class="ap-section">
      <h4>问题台账</h4>
      <div v-for="(iss, i) in issues" :key="i" :class="['iss', 'lv-' + iss.level]">
        <span class="lv">[{{ iss.level }}]</span>
        <span class="iss-task">{{ iss.task_id || iss.stage || '' }}</span>
        <span class="iss-text">{{ iss.text }}</span>
      </div>
      <p v-if="!issues.length" class="empty">暂无问题记录</p>
    </div>

    <div v-if="artifactContent" class="ap-preview-wrap">
      <div class="ap-preview-head">
        <span>{{ artifactPath }}</span>
        <button class="ghost" @click="artifactContent = ''">关闭</button>
      </div>
      <pre class="ap-preview">{{ artifactContent }}</pre>
    </div>
  </div>
</template>

<script>
import api from '../api.js'
import ArtifactList from './ArtifactList.vue'

export default {
  name: 'ArtifactPanel',
  components: { ArtifactList },

  data() {
    return {
      artifacts: [],
      issues: [],
      loading: false,
      downloading: false,
      dlMsg: '',
      artifactPath: '',
      artifactContent: '',
      currentOpen: true,
      oldOpen: false,
      openProjectKeys: []
    }
  },

  computed: {
    currentArtifacts() {
      return this.artifacts.filter(a => !a.archive_project)
    },
    oldProjects() {
      const groups = new Map()
      this.artifacts.filter(a => a.archive_project).forEach(a => {
        const key = a.archive_project
        if (!groups.has(key)) groups.set(key, { key, name: a.archive_project_name || key, artifacts: [] })
        groups.get(key).artifacts.push(a)
      })
      return [...groups.values()]
    },
    oldArtifactCount() {
      return this.oldProjects.reduce((sum, p) => sum + p.artifacts.length, 0)
    },
    currentProjectName() {
      const meta = this.artifacts.find(a => !a.archive_project && a.project_name)
      return meta?.project_name || '本次运行'
    },
    hasPackage() {
      return this.artifacts.some(a => a.rel === 'final_project/main.py')
    }
  },

  mounted() {
    this.refresh()
  },

  methods: {
    toggleProject(key) {
      this.openProjectKeys = this.isProjectOpen(key)
        ? this.openProjectKeys.filter(item => item !== key)
        : [...this.openProjectKeys, key]
    },
    isProjectOpen(key) { return this.openProjectKeys.includes(key) },
    async refresh() {
      this.loading = true
      this.dlMsg = ''
      try {
        const r = await api.getArtifacts()
        this.artifacts = r.artifacts || []
        this.issues = r.issues || []
      } catch (e) {
        // 后端未启动时静默，保留空列表
        this.artifacts = []
        this.issues = []
      } finally {
        this.loading = false
      }
    },

    async open(a) {
      this.artifactPath = a.rel
      try {
        const r = await api.getArtifactFile(a.rel)
        this.artifactContent = r.content || ''
      } catch (e) {
        this.artifactContent = '读取失败：' + (e.message || e)
      }
    },

    async download(a) {
      this.dlMsg = ''
      try {
        await api.downloadArtifact(a.rel)
      } catch (e) {
        this.dlMsg = '下载失败：' + (e.message || e)
      }
    },

    async downloadPackage() {
      this.downloading = true
      this.dlMsg = ''
      try {
        await api.downloadPackage()
      } catch (e) {
        this.dlMsg = '成品打包失败：' + (e.message || e)
      } finally {
        this.downloading = false
      }
    },

    catLabel(cat) { return { srs: '需求', meetings: '会议', reports: '验证', tasks: '任务', delivery: '交付', final_project: '最终工程' }[cat] || cat }
  }
}
</script>

<style scoped>
.artifact-panel {
  height: 100%;
  min-height: 0;
  min-width: 0;
  width: 100%;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  color: #e5e7eb;
  font-size: 13px;
  overflow: auto;
  padding: 4px 2px;
}

.ap-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.ap-toolbar-btns {
  display: flex;
  gap: 8px;
}

.primary {
  padding: 6px 12px;
  border: 1px solid #2563eb;
  border-radius: 5px;
  background: #2563eb;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

.primary:hover:not(:disabled) {
  background: #1d4ed8;
}

.primary:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.ap-toolbar h3 {
  margin: 0;
  font-size: 14px;
}

.ghost {
  padding: 6px 12px;
  border: 1px solid #3b4a63;
  border-radius: 5px;
  background: #172033;
  color: #cbd5e1;
  font-size: 12px;
  cursor: pointer;
}

.ghost:hover:not(:disabled) {
  border-color: #60a5fa;
}

.ghost:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.ap-summary {
  color: #94a3b8;
  font-size: 12px;
  margin: 0 0 14px;
}

.ap-hint {
  color: #34d399;
}

.ap-dlmsg {
  color: #fca5a5;
  font-size: 12px;
  margin: 0 0 10px;
}

.art-ops {
  flex: none;
  display: flex;
  gap: 6px;
}

.mini {
  padding: 3px 8px;
  border: 1px solid #3b4a63;
  border-radius: 4px;
  background: #172033;
  color: #cbd5e1;
  font-size: 11px;
  cursor: pointer;
}

.mini:hover {
  border-color: #60a5fa;
  color: #fff;
}

.ap-section {
  min-width: 0;
  width: 100%;
  box-sizing: border-box;
  flex: 0 0 auto;
  margin-bottom: 18px;
}

.ap-section h4 {
  margin: 0 0 10px;
  color: #94a3b8;
  font-size: 12px;
  font-weight: 600;
}

.project-group, .project-subgroup { min-width: 0; margin-bottom: 8px; border: 1px solid #334155; border-radius: 8px; overflow: hidden; background: #111a2b; }
.group-toggle { display: flex; align-items: center; gap: 8px; width: 100%; min-width: 0; padding: 10px 11px; border: 0; background: #1b2639; color: #e2e8f0; text-align: left; cursor: pointer; }
.group-toggle:hover { background: #24334a; }
.chevron { width: 14px; color: #60a5fa; flex: 0 0 auto; }
.group-count { flex: 0 0 auto; color: #94a3b8; font-size: 11px; }
.group-name, .project-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #93c5fd; }
.group-body { min-width: 0; padding: 8px; }
.old-project-list { padding: 8px; }
.project-toggle { padding: 8px; background: #172033; }

.art-item {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr) max-content max-content;
  align-items: center;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid #374151;
  border-radius: 5px;
  background: #111827;
  margin-bottom: 7px;
  cursor: pointer;
}

.art-item:hover,
.art-item.active {
  border-color: #60a5fa;
}

.art-cat {
  flex: none;
  padding: 2px 7px;
  border-radius: 4px;
  background: #334155;
  color: #cbd5e1;
  font-size: 11px;
}

.art-name {
  display: block;
  width: 100%;
  box-sizing: border-box;
  flex: 1 1 auto;
  min-width: 0;
  color: #e2e8f0;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.art-name:hover { overflow: visible; position: relative; z-index: 5; }
.art-name:hover::after {
  content: attr(title);
  position: absolute;
  left: 0;
  top: calc(100% + 6px);
  width: max-content;
  max-width: min(420px, 70vw);
  padding: 8px 10px;
  border: 1px solid #475569;
  border-radius: 6px;
  background: #0b1220;
  color: #f8fafc;
  white-space: normal;
  overflow-wrap: anywhere;
  box-shadow: 0 8px 24px #0008;
}

.art-meta {
  flex: none;
  white-space: nowrap;
  color: #64748b;
  font-size: 11px;
}

.iss {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  align-items: start;
  gap: 7px;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  padding: 7px 9px;
  border-radius: 5px;
  background: #172033;
  border-left: 3px solid #64748b;
  margin-bottom: 7px;
  font-size: 12px;
  line-height: 1.5;
}

.iss > .lv { grid-column: 1; grid-row: 1; white-space: nowrap; }
.iss > .iss-task { grid-column: 2; grid-row: 1; }
.iss > .iss-text { grid-column: 1 / -1; grid-row: 2; }

.iss.lv-blocker { border-left-color: #ef4444; color: #fca5a5; }
.iss.lv-warn { border-left-color: #f59e0b; color: #fcd34d; }
.iss.lv-info { border-left-color: #60a5fa; color: #93c5fd; }

.iss-task {
  flex: none;
  color: #94a3b8;
  font-size: 11px;
}

.iss-text {
  min-width: 0;
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: normal;
}

.iss-task { min-width: 0; overflow-wrap: anywhere; }

@media (max-width: 430px) {
  .ap-toolbar { align-items: flex-start; flex-direction: column; }
  .ap-toolbar-btns { width: 100%; }
  .art-item { grid-template-columns: max-content minmax(0, 1fr); }
  .art-meta { grid-column: 2; grid-row: 2; }
  .art-ops { grid-column: 1 / -1; justify-content: flex-end; }
  .iss { grid-template-columns: minmax(0, 1fr); gap: 3px; }
  .iss > .lv, .iss > .iss-task, .iss > .iss-text { grid-column: 1; grid-row: auto; }
}

.empty {
  color: #64748b;
  font-size: 12px;
}

.ap-preview-wrap {
  margin-top: 10px;
}

.ap-preview-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  color: #94a3b8;
  font-size: 11px;
  margin-bottom: 6px;
}

.ap-preview {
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
  max-height: 300px;
  overflow-y: auto;
}
</style>

