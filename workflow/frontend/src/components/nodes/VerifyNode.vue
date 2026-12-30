<template>
  <div class="verify-node" :class="statusClass">
    <Handle type="target" :position="Position.Top" />
    <span class="icon">🛡️</span>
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
.verify-node {
  position: relative;
  padding: 12px 20px;
  border-radius: 20px;
  min-width: 140px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  border: 2px solid;
  transition: all 0.3s ease;
  /* pending默认：浅绿主题 */
  background: #f0fdf4;
  border-color: #22c55e;
  color: #166534;
  opacity: 0.7;
}

.status-done { opacity: 1; background: #dcfce7; border-color: #52c41a; }
.status-running { opacity: 1; background: #fffbe6; border-color: #faad14; color: #d48806; }

.icon { font-size: 18px; }

/* 隐藏连接点小圆点 */
:deep(.vue-flow__handle) {
  width: 6px;
  height: 6px;
  background: transparent;
  border: none;
}
/* 鼠标悬浮上浮效果 */
.verify-node:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12);
  transform: translateY(-2px);
  opacity: 1 !important;
}

</style>

