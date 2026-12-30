<template>
  <path class="vfe-base" :d="path" :marker-end="markerEnd" />
  <path class="vfe-dash" :d="path" />
  <path class="vfe-comet" :d="path" />
  <circle class="vfe-dot" r="3.5">
    <animateMotion :dur="dur" repeatCount="indefinite" :path="path" />
  </circle>
</template>

<script setup>
/**
 * VerifyFlowEdge —— 方案验证时的「滚动流光」连线（Vue Flow 自定义边）
 *
 * 与「开始调度」的 marching-ants 虚线动画同源思路：在 logic 虚线上叠加
 * 一段亮色流光（comet）+ 一颗沿线滚动的光点，表示验证 Agent 的检查流
 * 正沿依赖边流动。仅在验证进行中、正在校验某节点时启用。
 */
import { computed } from 'vue'
import { getSmoothStepPath } from '@vue-flow/core'

const props = defineProps([
  'sourceX', 'sourceY', 'targetX', 'targetY',
  'sourcePosition', 'targetPosition', 'markerEnd', 'data'
])

const path = computed(() => getSmoothStepPath({
  sourceX: props.sourceX || 0,
  sourceY: props.sourceY || 0,
  sourcePosition: props.sourcePosition,
  targetX: props.targetX || 0,
  targetY: props.targetY || 0,
  targetPosition: props.targetPosition
})[0])

const dur = computed(() => (props.data && props.data.dur) || '1.1s')
</script>

<style scoped>
.vfe-base {
  fill: none;
  stroke: #64748b;
  stroke-width: 1.5;
  stroke-dasharray: 5 5;
  opacity: 0.55;
}

.vfe-dash {
  fill: none;
  stroke: #22d3ee;
  stroke-width: 2.5;
  stroke-dasharray: 6 6;
  opacity: 0.85;
  animation: vfe-march 0.55s linear infinite;
}

.vfe-comet {
  fill: none;
  stroke: #22d3ee;
  stroke-width: 4;
  stroke-linecap: round;
  stroke-dasharray: 26 300;
  filter: drop-shadow(0 0 6px rgba(34, 211, 238, 0.85));
  animation: vfe-comet 1.15s linear infinite;
}

.vfe-dot {
  fill: #a5f3fc;
  filter: drop-shadow(0 0 5px rgba(34, 211, 238, 0.95));
}

@keyframes vfe-march {
  to { stroke-dashoffset: -12; }
}

@keyframes vfe-comet {
  to { stroke-dashoffset: -326; }
}
</style>
