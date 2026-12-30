<template>
  <div class="canvas-container">
    <VueFlow
      v-model:nodes="nodes"
      v-model:edges="edges"
      :node-types="nodeTypes"
      :edge-types="edgeTypes"
      :default-viewport="{ zoom: 0.62 }"
      :min-zoom="0.15"
      :max-zoom="2"
      :zoom-on-double-click="false"
      @node-click="handleNodeClick"
      @node-double-click="handleNodeDoubleClick"
      @node-drag="handleNodeDrag"
    >
      <svg width="0" height="0" style="position: absolute;">
        <defs>
          <marker
            id="logic-arrow"
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto"
          >
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#999999" />
          </marker>
        </defs>
      </svg>

      <Background pattern-color="#d9d9d9" :gap="16" />
      <Controls />
    </VueFlow>

    <!-- 布局切换（F 加的展示增强：拓扑布局看依赖深度，阶段布局看 WBS 分组） -->
    <div class="layout-switch">
      <button :class="{ active: layoutMode === 'phase' }" @click="setLayout('phase')">
        阶段布局
      </button>
      <button :class="{ active: layoutMode === 'topo' }" @click="setLayout('topo')">
        拓扑布局
      </button>
    </div>

    <div v-if="!nodes.length" class="canvas-empty">
      暂无可渲染的任务图
    </div>
  </div>
</template>

<script setup>
/**
 * Canvas.vue —— 角色 D 的 Twin Graph 画布（角色 F 做了对接增强）
 *
 * 数据来源优先级：
 *   1) canvas 投影：A 的 GET /api/canvas 已给出五类节点 type、position、边与高亮标记，
 *      直接渲染，彻底避免「后端返回 pass、前端写 PASSNODE」的错配；
 *   2) tasks 兼容模式：没有投影时按 deps 深度自行布局（D 原先的实现，保留兜底）。
 *
 * 布局模式：
 *   - phase：按 WBS 阶段分列，阶段内按拓扑深度排行（默认，18 任务一屏可读）
 *   - topo ：完全使用后端按拓扑层级给出的坐标（答辩时可对照 A 的投影结果）
 */
import { ref, watch, markRaw, nextTick } from 'vue'
import { VueFlow, useVueFlow } from '@vue-flow/core'
import { Background } from '@vue-flow/background'
import { Controls } from '@vue-flow/controls'

import PassNode from './nodes/PassNode.vue'
import VerifyNode from './nodes/VerifyNode.vue'
import GatesNode from './nodes/GatesNode.vue'
import DecisionNode from './nodes/DecisionNode.vue'
import TaskGraphNode from './nodes/TaskGraphNode.vue'
import PhaseBackgroundNode from './nodes/PhaseBackgroundNode.vue'
import VerifyFlowEdge from './edges/VerifyFlowEdge.vue'

const props = defineProps({
  tasks: { type: Array, default: () => [] },
  selectedTaskId: { type: String, default: '' },
  /** A 的 GET /api/graph.canvas / GET /api/canvas 投影 */
  canvas: { type: Object, default: null },
  /** A 的 phases 分组（阶段顺序） */
  phases: { type: Array, default: () => [] },
  /** REDO/INSERT 后被波及的任务 id（橙色高亮） */
  highlight: { type: Array, default: () => [] },
  /** 方案验证可视化状态（VerifyHud 同源）：{ active, agentIndex, currentNode, checkedIds, liveEdgeIds } */
  verify: { type: Object, default: null }
})

const emit = defineEmits(['node-click', 'node-double-click'])

const nodeTypes = {
  PASSNODE: markRaw(PassNode),
  VERIFYNODE: markRaw(VerifyNode),
  GATESNODE: markRaw(GatesNode),
  DECISIONNODE: markRaw(DecisionNode),
  TASKGRAPH: markRaw(TaskGraphNode),
  PHASEBACKGROUND: markRaw(PhaseBackgroundNode)
}

const edgeTypes = {
  VERIFYFLOW: markRaw(VerifyFlowEdge)
}

const nodes = ref([])
const edges = ref([])
const layoutMode = ref('phase')

// 首次渲染与切换布局后自动适应画布（之后的轮询刷新不再重置视角）
const { fitView } = useVueFlow()
let hasFitted = false

const fitLater = () => {
  nextTick(() => {
    setTimeout(() => {
      try {
        fitView({ padding: 0.08, duration: 200 })
      } catch {
        /* 画布尚未测量完成时忽略 */
      }
    }, 60)
  })
}

/* ------------------------------------------------------------------ */
/* 几何常量                                                            */
/* ------------------------------------------------------------------ */
const NODE_W = 190
const NODE_H = 96
const COL_GAP = 255   // 阶段列间距
const ROW_GAP = 118   // 阶段内行距
const X0 = 210
const Y0 = 70

const baseEdge = (edge, index) => ({
  id: edge.id || `edge-${edge.source}-${edge.target}-${index}`,
  source: edge.source,
  target: edge.target,
  type: edge.type || 'smoothstep',
  label: edge.label || 'logic',
  animated: Boolean(edge.animated),
  style: {
    stroke: edge.animated ? '#faad14' : '#999',
    strokeWidth: edge.animated ? 2 : 1.5,
    strokeDasharray: '5 5'
  },
  markerEnd: 'url(#logic-arrow)',
  labelStyle: { fontSize: 11, fill: edge.animated ? '#d48806' : '#666' }
})

/** 拓扑深度：deps 的最长路径长度 */
const computeRanks = (flowNodes) => {
  const byId = new Map(flowNodes.map((node) => [node.id, node]))
  const memo = new Map()

  const visit = (id, seen = new Set()) => {
    if (memo.has(id)) return memo.get(id)
    if (seen.has(id)) return 0
    seen.add(id)

    const deps = (byId.get(id)?.data?.deps || []).filter((dep) => byId.has(dep))
    const rank = deps.length ? Math.max(...deps.map((dep) => visit(dep, seen))) + 1 : 0

    memo.set(id, rank)
    return rank
  }

  flowNodes.forEach((node) => visit(node.id))
  return memo
}

const buildPhaseBackgrounds = (flowNodes, boxes) => {
  const groups = new Map()
  boxes.forEach((box) => {
    const phase = box.phase
    if (!groups.has(phase)) groups.set(phase, [])
    groups.get(phase).push(box)
  })

  return Array.from(groups.entries()).map(([phase, list], index) => {
    const minX = Math.min(...list.map((b) => b.x))
    const minY = Math.min(...list.map((b) => b.y))
    const maxX = Math.max(...list.map((b) => b.x + NODE_W))
    const maxY = Math.max(...list.map((b) => b.y + NODE_H))

    return {
      id: `phase-${index}-${phase}`,
      type: 'PHASEBACKGROUND',
      position: { x: minX - 24, y: minY - 52 },
      style: {
        width: `${maxX - minX + 48}px`,
        height: `${maxY - minY + 52 + 30}px`
      },
      data: { name: phase, taskCount: list.length },
      draggable: false,
      selectable: false,
      connectable: false,
      focusable: false,
      zIndex: -1
    }
  })
}

/* ------------------------------------------------------------------ */
/* 布局：阶段分列                                                      */
/* ------------------------------------------------------------------ */
const placeByPhase = (taskNodes) => {
  const order = (props.phases || []).map((phase) => phase.name)
  const groups = new Map()

  // __start__ / __end__ 是合成节点，不参与阶段分列（否则会多出一个「未分组」列）
  const placeable = taskNodes.filter((node) => !String(node.id).startsWith('__'))

  placeable.forEach((node) => {
    const phase = node.data?.phase || '未分组'
    if (!groups.has(phase)) groups.set(phase, [])
    groups.get(phase).push(node)
  })

  const names = Array.from(groups.keys()).sort((a, b) => {
    const ia = order.indexOf(a)
    const ib = order.indexOf(b)
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib)
  })

  const ranks = computeRanks(placeable)
  const boxes = []
  let maxRows = 1
  const columnRows = []

  names.forEach((phase, columnIndex) => {
    const members = groups
      .get(phase)
      .slice()
      .sort((a, b) => (ranks.get(a.id) || 0) - (ranks.get(b.id) || 0) || a.id.localeCompare(b.id))

    maxRows = Math.max(maxRows, members.length)
    columnRows[columnIndex] = members.length

    members.forEach((node, rowIndex) => {
      const x = X0 + columnIndex * COL_GAP
      const y = Y0 + rowIndex * ROW_GAP
      node.position = { x, y }
      boxes.push({ x, y, phase })
    })
  })

  // 起点 / 终点：放在首列左侧、末列右侧，并与该列节点垂直居中对齐
  const firstColumnCenterX = X0 + NODE_W / 2
  const lastColumnCenterX = X0 + (names.length - 1) * COL_GAP + NODE_W / 2
  const firstCenterY = Y0 + ((columnRows[0] - 1) * ROW_GAP) / 2
  const lastCenterY = Y0 + ((columnRows[names.length - 1] - 1) * ROW_GAP) / 2

  const start = taskNodes.find((node) => node.id === '__start__')
  const end = taskNodes.find((node) => node.id === '__end__')

  if (start) start.position = { x: firstColumnCenterX - 90 - COL_GAP * 0.62, y: firstCenterY }
  if (end) end.position = { x: lastColumnCenterX - 90 + COL_GAP * 0.62, y: lastCenterY }

  return buildPhaseBackgrounds(placeable, boxes)
}

/* ------------------------------------------------------------------ */
/* 模式一：消费后端画布投影                                            */
/* ------------------------------------------------------------------ */
const mapNode = (node, highlight) => {
  const data = {
    ...node.data,
    selected: node.id === props.selectedTaskId,
    highlight: Boolean(node.data?.highlight || highlight.has(node.id))
  }
  return {
    id: node.id,
    type: node.type,
    position: { ...(node.position || { x: 0, y: 0 }) },
    data,
    class: data.highlight ? 'node-affected' : ''
  }
}

const loadFromCanvas = (canvas) => {
  const highlight = new Set(props.highlight || [])
  const taskNodes = (canvas.nodes || []).map((node) => mapNode(node, highlight))

  let backgrounds = []
  if (layoutMode.value === 'phase') {
    backgrounds = placeByPhase(taskNodes)
  }

  nodes.value = [...backgrounds, ...taskNodes]
  edges.value = (canvas.edges || []).map(baseEdge)
}

/* ------------------------------------------------------------------ */
/* 模式二：只有 tasks 时自行布局（D 的原始实现，兜底）                  */
/* ------------------------------------------------------------------ */
const loadFromTasks = (tasks) => {
  if (!Array.isArray(tasks) || !tasks.length) {
    nodes.value = []
    edges.value = []
    return
  }

  const taskMap = new Map(tasks.map((task) => [task.id, task]))
  const depthCache = new Map()

  const getDepth = (taskId, visiting = new Set()) => {
    if (depthCache.has(taskId)) return depthCache.get(taskId)
    if (visiting.has(taskId)) return 0

    const task = taskMap.get(taskId)
    if (!task) return 0

    const nextVisiting = new Set(visiting)
    nextVisiting.add(taskId)

    const validDeps = (task.deps || []).filter((id) => taskMap.has(id))
    const depth = validDeps.length
      ? Math.max(...validDeps.map((id) => getDepth(id, nextVisiting))) + 1
      : 0

    depthCache.set(taskId, depth)
    return depth
  }

  const highlight = new Set(props.highlight || [])
  const depthIndexes = {}

  const taskNodes = tasks.map((task) => {
    const depth = getDepth(task.id)
    depthIndexes[depth] = depthIndexes[depth] || 0
    const groupIndex = depthIndexes[depth]++

    return {
      id: task.id,
      type: 'TASKGRAPH',
      position: { x: 100 + depth * 280, y: 100 + groupIndex * 150 },
      data: {
        ...task,
        doneCount: task.status === 'done' ? 1 : 0,
        totalCount: 1,
        selected: task.id === props.selectedTaskId,
        highlight: highlight.has(task.id)
      },
      class: highlight.has(task.id) ? 'node-affected' : ''
    }
  })

  nodes.value = [...buildPhaseBackgrounds(taskNodes, taskNodes.map((n) => ({
    x: n.position.x, y: n.position.y, phase: n.data.phase || '未分组'
  }))), ...taskNodes]

  edges.value = tasks.flatMap((task) =>
    (task.deps || [])
      .filter((depId) => taskMap.has(depId))
      .map((depId, index) =>
        baseEdge({ id: `edge-${depId}-${task.id}-${index}`, source: depId, target: task.id }, index)
      )
  )
}

const render = () => {
  if (props.canvas && Array.isArray(props.canvas.nodes) && props.canvas.nodes.length) {
    loadFromCanvas(props.canvas)
  } else {
    loadFromTasks(props.tasks)
  }

  applyVerifyState()

  if (!hasFitted && nodes.value.length) {
    hasFitted = true
    fitLater()
  }
}

/* ------------------------------------------------------------------ */
/* 方案验证可视化：扫描光环 + 流光边                                    */
/* ------------------------------------------------------------------ */
const VERIFY_NODE_CLASSES = ['node-verify-scan', 'node-verify-checked']

const stripVerifyClass = (cls = '') =>
  cls.split(/\s+/).filter((c) => c && !VERIFY_NODE_CLASSES.includes(c)).join(' ')

const applyVerifyState = () => {
  const v = props.verify
  const active = Boolean(v && v.active)
  const checkedSet = new Set(active ? v.checkedIds || [] : [])
  const current = active ? v.currentNode : ''
  const liveEdges = new Set(active ? v.liveEdgeIds || [] : [])

  nodes.value = nodes.value.map((node) => {
    if (node.type === 'PHASEBACKGROUND') return node
    const base = stripVerifyClass(node.class || '')
    let cls = base
    if (current && node.id === current) cls += ' node-verify-scan'
    else if (checkedSet.has(node.id)) cls += ' node-verify-checked'
    return cls !== (node.class || '') ? { ...node, class: cls } : node
  })

  edges.value = edges.value.map((edge) => {
    const isLive = liveEdges.has(edge.id)
    const baseType = edge._verifyBaseType || edge.type
    const type = isLive ? 'VERIFYFLOW' : baseType
    const next = { ...edge, type }
    if (isLive) {
      next._verifyBaseType =
        edge.type === 'VERIFYFLOW' ? (edge._verifyBaseType || 'smoothstep') : edge.type
    } else {
      delete next._verifyBaseType
    }
    return next
  })
}

watch(() => props.verify, applyVerifyState, { deep: true })

const setLayout = (mode) => {
  if (layoutMode.value === mode) return
  layoutMode.value = mode
  render()
  fitLater()
}

watch(() => [props.canvas, props.tasks, props.phases], render, { immediate: true, deep: true })
watch(() => props.highlight, render, { deep: true })

// 选中任务变化：只改 data.selected，不重建画布（避免闪烁）
watch(
  () => props.selectedTaskId,
  (selectedId) => {
    nodes.value = nodes.value.map((node) => ({
      ...node,
      data: { ...node.data, selected: node.id === selectedId }
    }))
  }
)

/* ------------------------------------------------------------------ */
/* 交互                                                               */
/* ------------------------------------------------------------------ */
const handleNodeClick = (event) => {
  const node = event.node
  if (node?.data?.id && node.type !== 'PHASEBACKGROUND') {
    emit('node-click', node.data.id)
  }
}

const handleNodeDoubleClick = (event, node) => {
  if (node?.data?.id) emit('node-double-click', node.data.id)
}

// 拖动任务节点时实时调整阶段背景框
const handleNodeDrag = ({ node }) => {
  if (!node || node.type === 'PHASEBACKGROUND') return

  const taskNodes = nodes.value.filter((n) => n.type !== 'PHASEBACKGROUND')
  const boxes = taskNodes.map((n) => ({
    x: n.id === node.id ? node.position.x : n.position.x,
    y: n.id === node.id ? node.position.y : n.position.y,
    phase: n.data.phase || '未分组'
  }))

  const rebuilt = buildPhaseBackgrounds(taskNodes, boxes)
  const byName = new Map(rebuilt.map((bg) => [bg.data.name, bg]))

  nodes.value = nodes.value.map((n) =>
    n.type === 'PHASEBACKGROUND' && byName.has(n.data.name)
      ? { ...n, ...byName.get(n.data.name), data: n.data }
      : n
  )
}
</script>

<style scoped>
.canvas-container {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 500px;
  background: #fafafa;
}

.canvas-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #6b7280;
  font-size: 13px;
  pointer-events: none;
}

.layout-switch {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 5;
  display: flex;
  overflow: hidden;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  background: #fff;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08);
}

.layout-switch button {
  padding: 5px 10px;
  border: 0;
  background: transparent;
  color: #4b5563;
  font-size: 11px;
  cursor: pointer;
}

.layout-switch button + button { border-left: 1px solid #e5e7eb; }
.layout-switch button:hover { background: #f3f4f6; }
.layout-switch button.active { background: #2563eb; color: #fff; }
</style>

<style>
/* ==================================================================
   节点尺寸统一（F 的对接适配）
   A 的任务名较长，D 的语义节点（起点/校验/门禁/决策）用 min-width 自适应，
   长名字会把节点撑出所在阶段列、压到相邻列上。这里统一固定为 190px 并允许换行。
   ================================================================== */
.vue-flow__node-PASSNODE,
.vue-flow__node-VERIFYNODE,
.vue-flow__node-GATESNODE,
.vue-flow__node-DECISIONNODE {
  width: 190px;
}

.vue-flow__node-PASSNODE .pass-node,
.vue-flow__node-VERIFYNODE .verify-node,
.vue-flow__node-GATESNODE .gates-node,
.vue-flow__node-DECISIONNODE .decision-node {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  white-space: normal;
  line-height: 1.35;
}

/* 决策节点的菱形裁剪会把长任务名切掉，改成圆角矩形 + 警示图标（黄色仍表示决策） */
.vue-flow__node-DECISIONNODE .decision-node {
  clip-path: none;
  border-radius: 10px;
  justify-content: flex-start;
  padding: 12px 14px;
  background-image: linear-gradient(135deg, #fefce8 0%, #fef3c7 100%);
}

.vue-flow__node .node-label {
  overflow-wrap: anywhere;
}

/* 变更波及节点：橙色呼吸边框（C 返回 affected → F 传给画布） */
.vue-flow__node.node-affected .task-node,
.vue-flow__node.node-affected .pass-node,
.vue-flow__node.node-affected .verify-node,
.vue-flow__node.node-affected .gates-node,
.vue-flow__node.node-affected .decision-node {
  border-color: #f59e0b !important;
  box-shadow: 0 0 0 3px rgba(245, 158, 11, 0.35), 0 6px 18px rgba(245, 158, 11, 0.25);
  animation: node-affected-pulse 1.4s ease-in-out infinite;
}

@keyframes node-affected-pulse {
  0%, 100% { box-shadow: 0 0 0 2px rgba(245, 158, 11, 0.25); }
  50% { box-shadow: 0 0 0 6px rgba(245, 158, 11, 0.45); }
}

/* ==================================================================
   方案验证可视化（只在验证进行中出现）：
   - node-verify-scan   ：当前正在被验证 Agent 校验的节点（青色脉冲光环）
   - node-verify-checked：本轮已校验过的节点（右上角青色 ✓ 徽标）
   ================================================================== */
.vue-flow__node.node-verify-scan { z-index: 6; }

.vue-flow__node.node-verify-scan .task-node,
.vue-flow__node.node-verify-scan .pass-node,
.vue-flow__node.node-verify-scan .verify-node,
.vue-flow__node.node-verify-scan .gates-node,
.vue-flow__node.node-verify-scan .decision-node {
  border-color: #06b6d4 !important;
  box-shadow: 0 0 0 4px rgba(34, 211, 238, 0.35);
  animation: node-verify-pulse 1s ease-in-out infinite;
}

@keyframes node-verify-pulse {
  0%, 100% { box-shadow: 0 0 0 3px rgba(34, 211, 238, 0.3); }
  50% { box-shadow: 0 0 0 8px rgba(34, 211, 238, 0.55); }
}

.vue-flow__node.node-verify-checked::after {
  content: '✓';
  position: absolute;
  top: -7px;
  right: -7px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #06b6d4;
  color: #fff;
  font-size: 10px;
  line-height: 16px;
  text-align: center;
  font-weight: 700;
  box-shadow: 0 1px 5px rgba(6, 182, 212, 0.55);
}
</style>
