<template>
  <div class="decision-node" :class="statusClass">
    <Handle type="target" :position="Position.Top" />
    <span class="icon">⚠️</span>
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
.decision-node {
  position: relative;
  padding: 16px 28px;
  min-width: 140px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 14px;
  border: 2px solid #eab308;
  background: #fefce8;
  color: #854d0e;
  transition: all 0.3s ease;
  /* 菱形裁剪 */
  clip-path: polygon(50% 0%, 100% 50%, 50% 100%, 0% 50%);
  opacity: 0.8;
}

.status-done { opacity: 1; border-color: #52c41a; background: #dcfce7; color: #389e0d; }
.status-running { opacity: 1; }

.icon { font-size: 16px; }

/* 隐藏连接点小圆点 */
:deep(.vue-flow__handle) {
  width: 6px;
  height: 6px;
  background: transparent;
  border: none;
}
/* 鼠标悬浮上浮效果 */
.decision-node:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12);
  transform: translateY(-2px);
  opacity: 1 !important;
}

</style>

