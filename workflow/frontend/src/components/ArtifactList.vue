<template>
  <div class="artifact-list">
    <div v-for="a in artifacts" :key="a.rel" class="art-item" :class="{ active: a.rel === artifactPath }">
      <span class="art-cat">{{ catLabel(a.category) }}</span>
      <button class="art-name" :title="a.name" @click="$emit('open', a)">{{ a.name }}</button>
      <span class="art-meta">{{ a.lines }} 行 · {{ formatSize(a.size) }}</span>
      <span class="art-ops">
        <button class="mini" @click="$emit('open', a)">查看</button>
        <button class="mini" @click="$emit('download', a)">下载</button>
      </span>
    </div>
  </div>
</template>

<script>
export default {
  name: 'ArtifactList',
  props: { artifacts: { type: Array, default: () => [] }, artifactPath: { type: String, default: '' } },
  emits: ['open', 'download'],
  methods: {
    catLabel(cat) { return { srs: '需求', meetings: '会议', reports: '验证', tasks: '任务', delivery: '交付', final_project: '最终工程' }[cat] || cat },
    formatSize(size) { const bytes = Number(size) || 0; return bytes >= 1024 ? `${(bytes / 1024).toFixed(1)} KB` : `${bytes} B` }
  }
}
</script>

<style scoped>
.artifact-list { min-width: 0; }
.art-item { display: grid; grid-template-columns: max-content minmax(0, 1fr) max-content max-content; align-items: center; gap: 8px; width: 100%; min-width: 0; box-sizing: border-box; padding: 8px 10px; margin-bottom: 7px; border: 1px solid #374151; border-radius: 6px; background: #111827; }
.art-item:hover, .art-item.active { border-color: #60a5fa; }
.art-cat { padding: 2px 7px; border-radius: 4px; background: #334155; color: #cbd5e1; font-size: 11px; white-space: nowrap; }
.art-name { display: block; width: 100%; min-width: 0; padding: 0; overflow: hidden; border: 0; background: transparent; color: #e2e8f0; text-align: left; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; }
.art-name:hover { color: #93c5fd; }
.art-meta { color: #94a3b8; font-size: 11px; white-space: nowrap; }
.art-ops { display: flex; gap: 5px; }
.mini { padding: 4px 7px; border: 1px solid #3b4a63; border-radius: 4px; background: #172033; color: #cbd5e1; font-size: 11px; cursor: pointer; }
.mini:hover { border-color: #60a5fa; color: white; }
@media (max-width: 430px) { .art-item { grid-template-columns: max-content minmax(0, 1fr); } .art-meta { grid-column: 2; } .art-ops { grid-column: 1 / -1; justify-content: flex-end; } }
</style>
