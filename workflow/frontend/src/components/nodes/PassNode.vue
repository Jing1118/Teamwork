<template>
  <!-- 节点主体，根据状态变颜色 -->
  <div class="pass-node" :class="statusClass">
    <!-- 顶部连接点：连线的入口 -->
    <Handle type="target" :position="Position.Top" />
    
    <!-- 播放三角图标 -->
    <span class="play-icon"></span>
    <!-- 节点名称 -->
    <span class="node-label">{{ data.name }}</span>
    
    <!-- 底部连接点：连线的出口 -->
    <Handle type="source" :position="Position.Bottom" />
  </div>
</template>

<script setup>
// 导入连接点组件和位置枚举
import { Handle, Position } from '@vue-flow/core'
import { computed } from 'vue'

// 接收父组件传过来的节点数据
const props = defineProps(['data'])

// 根据任务状态自动切换样式：绿=完成，黄=进行中，灰=未开始
const statusClass = computed(() => {
  const status = props.data.status
  if (status === 'done') return 'status-done'
  if (['ready', 'claimed', 'running', 'review'].includes(status)) return 'status-running'
  return 'status-pending'
})
</script>

<style scoped>
.pass-node {
  position: relative;
  padding: 12px 20px;
  border-radius: 12px;
  min-width: 120px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 500;
  border: 2px solid;
  transition: all 0.3s ease;
  /* pending默认：蓝色主题（起点终点专属） */
  background: #e6f4ff;
  border-color: #1890ff;
  color: #096dd9;
}

/* 完成态：绿色 */
.status-done { background: #f6ffed; border-color: #52c41a; color: #389e0d; }
/* 进行中：黄色 */
.status-running { background: #fffbe6; border-color: #faad14; color: #d48806; }
/* pending状态保留蓝色，不用灰色 */

/* CSS画播放三角形 */
.play-icon {
  width: 0;
  height: 0;
  border-left: 10px solid currentColor;
  border-top: 6px solid transparent;
  border-bottom: 6px solid transparent;
}

/* 隐藏连接点的小圆点 */
:deep(.vue-flow__handle) {
  width: 6px;
  height: 6px;
  background: transparent;
  border: none;
}
/* 鼠标悬浮上浮效果 */
.pass-node:hover {
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.12);
  transform: translateY(-2px);
  opacity: 1 !important;
}

</style>

