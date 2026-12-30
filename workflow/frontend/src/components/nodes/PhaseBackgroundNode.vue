
<template>
  <div class="phase-background">
    <div class="phase-header">
      <span class="phase-title">{{ data.name }}</span>
      <span class="phase-count">
        {{ data.taskCount }} 个任务
      </span>
    </div>
  </div>
</template>

<script setup>
defineProps({
  data: {
    type: Object,
    default: () => ({})
  }
})
</script>

<style scoped>
.phase-background {
  width: 100%;
  height: 100%;
  box-sizing: border-box;
  padding: 12px 14px;
  border: 1px dashed #94a3b8;
  border-radius: 12px;
  background: rgba(219, 234, 254, 0.28);
  pointer-events: none;
  overflow: hidden;
}

.phase-header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  white-space: nowrap;
}

.phase-title {
  color: #334155;
  font-size: 13px;
  font-weight: 700;
}

.phase-count {
  color: #64748b;
  font-size: 11px;
}
</style>
