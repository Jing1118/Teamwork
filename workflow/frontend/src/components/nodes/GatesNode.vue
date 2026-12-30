<template>
  <div class="gates-node" :class="statusClass">
    <Handle type="target" :position="Position.Top" />
    <span class="icon">🔍</span>
    <span class="node-label">{{ data.name }}</span>
    <Handle type="source" :position="Position.Bottom" />
  </div>
</template>

<script setup>
import { Handle, Position } from '@vue-flow/core'
import { computed } from 'vue'

const props = defineProps(['data'])

const statusClass = computed(() => {
  const status = props.data.status
  if (status === 'done') return 'status-done'
  if (['ready', 'claimed', 'running', 'review'].includes(status)) return 'status-running'
  return 'status-pending'
})
</script>

<style scoped>
.gates-node {
  position: relative;
  padding: 12px 20px;
  border-radius: 6px;
  min-width: 140px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  border: 2px dashed #22c55e;
  transition: all 0.3s ease;
  /* pending默认：浅绿虚线 */
  background: #f0fdf4;
  color: #166534;
  opacity: 0.7;
}

.status-done { opacity: 1; border-style: solid; background: #dcfce7; border-color: #52c41a; }
.status-running { opacity: 1; border-color: #faad14; background: #fffbe6; color: #d48806; }

.icon { font-size: 18px; }

/* 隐藏连接点小圆点 */
:deep(.vue-flow__handle) {
  width: 6px;
  height: 6px;
  background: transparent;
  border: none;
}
/* 鼠标悬浮上浮效果 */
.gates-node:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12);
  transform: translateY(-2px);
  opacity: 1 !important;
}

</style>

