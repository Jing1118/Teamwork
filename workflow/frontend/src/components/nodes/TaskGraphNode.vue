<template>
  <div
    class="task-node"
    :class="[statusClass, { 'selected-node': data.selected }]"
  >
    <Handle type="target" :position="Position.Left" />
    
    <!-- 头部：任务编号 + 类型标签 -->
    <div class="task-header">
      <span class="task-id">{{ data.id }}</span>
      <span class="task-type">{{ data.type }}</span>
    </div>
    
    <!-- 任务名称 -->
    <div class="task-name">{{ data.name }}</div>
    
    <!-- 进度条 -->
    <div class="progress-bar">
      <div class="progress-fill" :style="{ width: progressPercent + '%' }"></div>
    </div>
    
    <!-- 进度文字 -->
    <div class="progress-text">
      {{ data.doneCount || 0 }} / {{ data.totalCount || 0 }} 任务
    </div>

    <Handle type="source" :position="Position.Right" />
  </div>
</template>

<script setup>
import { Handle, Position } from '@vue-flow/core'
import { computed } from 'vue'

const props = defineProps(['data'])

// 状态颜色映射
const statusClass = computed(() => {
  const status = props.data.status
  if (status === 'done') return 'status-done'
  if (['ready', 'claimed', 'running', 'review'].includes(status)) return 'status-running'
  return 'status-pending'
})

// 计算进度百分比
const progressPercent = computed(() => {
  const total = props.data.totalCount || 0
  if (total === 0) return 0
  return Math.round(((props.data.doneCount || 0) / total) * 100)
})
</script>

<style scoped>
.task-node {
  position: relative;
  width: 180px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 2px solid #22c55e;
  background: #f0fdf4;
  font-size: 13px;
  transition: all 0.3s ease;
  color: #166534;
  opacity: 0.8;
}

.status-done { opacity: 1; border-color: #52c41a; background: #dcfce7; }
.status-running { opacity: 1; border-color: #faad14; background: #fffbe6; color: #d48806; }

.task-header {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 6px;
  opacity: 0.8;
}

.task-type {
  padding: 1px 6px;
  border-radius: 4px;
  background: rgba(0,0,0,0.06);
  font-size: 11px;
  text-transform: lowercase;
}

.task-name {
  line-height: 1.4;
  margin-bottom: 8px;
  word-break: break-all;
}

.progress-bar {
  height: 4px;
  background: rgba(0,0,0,0.1);
  border-radius: 2px;
  overflow: hidden;
}

.progress-fill {
  height: 100%;
  background: #52c41a;
  transition: width 0.3s ease;
}

.status-running .progress-fill { background: #faad14; }
.status-pending .progress-fill { background: #9ca3af; }

.progress-text {
  font-size: 11px;
  text-align: right;
  margin-top: 4px;
  opacity: 0.8;
}

/* 隐藏连接点小圆点 */
:deep(.vue-flow__handle) {
  width: 6px;
  height: 6px;
  background: transparent;
  border: none;
}
/* 鼠标悬浮上浮效果 */
.task-node:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12);
  transform: translateY(-2px);
  opacity: 1 !important;
}

/* 当前选中的任务节点 */
.task-node.selected-node {
  border: 3px solid #3b82f6 !important;
  box-shadow:
    0 0 0 3px rgba(59, 130, 246, 0.2),
    0 6px 18px rgba(59, 130, 246, 0.25);
  opacity: 1;
  transform: translateY(-2px);
  z-index: 10;
}

</style>

