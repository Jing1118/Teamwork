
<template>
  <div class="task-list-panel">
    <div class="panel-header">
      <h3>任务列表</h3>
      <div class="header-right">
        <span class="task-count">{{ tasks.length }} 个任务</span>
        <!-- 问题3：添加入口移到任务列表；问题4：支持按阶段添加任务/新阶段 -->
        <button class="add-btn" title="添加任务 / 新阶段 / 门禁 / 评审" @click="$emit('add-task', { phase: '' })">
          ＋ 添加
        </button>
      </div>
    </div>

    <div v-if="groupedTasks.length === 0" class="empty-state">
      暂无任务
    </div>

    <div
      v-for="group in groupedTasks"
      :key="group.phase"
      class="phase-group"
    >
      <div class="phase-header" @click="togglePhase(group.phase)">
        <span class="arrow">
          {{ collapsedPhases[group.phase] ? '▸' : '▾' }}
        </span>
        <span class="phase-name">{{ group.phase }}</span>
        <button
          class="add-btn phase-add"
          title="往该阶段添加任务"
          @click.stop="$emit('add-task', { phase: group.phase, targetKind: 'task', anchorMode: 'phase' })"
        >＋</button>
        <span class="phase-count">{{ group.tasks.length }}</span>
      </div>

      <div v-if="!collapsedPhases[group.phase]" class="task-items">
        <div
          v-for="task in group.tasks"
          :key="task.id"
          class="task-item"
          :class="{ selected: selectedTaskId === task.id, affected: affected.includes(task.id) }"
          @click="selectTask(task)"
        >
          <span class="status-icon" :class="'status-' + task.status">
            {{ statusIcon(task.status) }}
          </span>

          <span class="task-name">{{ task.name }}</span>

          <span class="task-status">
            {{ statusLabel(task.status) }}
          </span>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
export default {
  name: 'TaskListPanel',

  emits: ['select-task', 'add-task'],

  props: {
    tasks: {
      type: Array,
      default: () => []
    },
    selectedTaskId: {
      type: String,
      default: ''
    },
    /** C 返回的受影响任务 id（REDO/INSERT 后高亮） */
    affected: {
      type: Array,
      default: () => []
    },
    /** 后端 phase_groups（含顺序），用于阶段分组排序 */
    phases: {
      type: Array,
      default: () => []
    }
  },

  data() {
    return {
      collapsedPhases: {}
    }
  },

  computed: {
    groupedTasks() {
      const groups = {}

      this.tasks.forEach(task => {
        const phase = task.phase || '未分组'

        if (!groups[phase]) {
          groups[phase] = []
        }

        groups[phase].push(task)
      })

      const result = Object.keys(groups).map(phase => ({
        phase,
        tasks: groups[phase]
      }))

      // 按后端 phase_groups 的顺序排（新阶段插到某阶段之后时，列表顺序跟随）
      const orderMap = {}
      ;(this.phases || []).forEach((p, i) => { orderMap[p.name] = i })
      result.sort((a, b) => {
        const ia = orderMap[a.phase]
        const ib = orderMap[b.phase]
        if (ia !== undefined && ib !== undefined) return ia - ib
        if (ia !== undefined) return -1
        if (ib !== undefined) return 1
        return 0
      })
      return result
    }
  },

  methods: {
    togglePhase(phase) {
      this.collapsedPhases[phase] = !this.collapsedPhases[phase]
    },

    selectTask(task) {
      this.$emit('select-task', task)
    },

    statusIcon(status) {
      const icons = {
        pending: '○',
        ready: '◉',
        claimed: '◉',
        running: '⟳',
        review: '◷',
        done: '✓',
        failed: '✕',
        cancelled: '－'
      }

      return icons[status] || '○'
    },

    statusLabel(status) {
      const labels = {
        pending: '待处理',
        ready: '就绪',
        claimed: '已领取',
        running: '运行中',
        review: '审核中',
        done: '已完成',
        failed: '失败',
        cancelled: '已取消'
      }

      return labels[status] || status
    }
  }
}
</script>

<style scoped>
.task-list-panel {
  height: 100%;
  color: #e5e7eb;
  font-size: 13px;
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}

.panel-header h3 {
  margin: 0;
  font-size: 16px;
}

.task-count,
.phase-count {
  color: #9ca3af;
  font-size: 12px;
}

/* 添加入口（问题3/4） */
.header-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.add-btn {
  padding: 2px 9px;
  border: 1px solid #10b981;
  border-radius: 5px;
  background: #113a2f;
  color: #6ee7b7;
  font-size: 11px;
  cursor: pointer;
  transition: 0.18s;
}

.add-btn:hover {
  background: #10b981;
  color: #fff;
}

.phase-add {
  padding: 0 6px;
  font-size: 12px;
  line-height: 18px;
}

.phase-group {
  margin-bottom: 12px;
}

.phase-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 6px;
  cursor: pointer;
  border-radius: 5px;
  background: #273449;
}

.phase-header:hover {
  background: #34445c;
}

.arrow {
  width: 12px;
  color: #9ca3af;
}

.phase-name {
  flex: 1;
  font-weight: 600;
}

.task-items {
  padding: 5px 0 0 12px;
}

.task-item {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 7px 8px;
  margin: 3px 0;
  border-radius: 5px;
  cursor: pointer;
  color: #cbd5e1;
}

.task-item:hover {
  background: #273449;
}

.task-item.selected {
  background: #334b70;
  color: #ffffff;
}

.task-item.affected {
  box-shadow: inset 3px 0 0 #f59e0b;
  background: rgba(245, 158, 11, 0.12);
}

.status-icon {
  width: 16px;
  text-align: center;
  font-weight: bold;
}

.status-done {
  color: #34d399;
}

.status-running {
  color: #60a5fa;
}

.status-failed {
  color: #f87171;
}

.status-review {
  color: #fbbf24;
}

.task-name {
  flex: 1;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.task-status {
  color: #94a3b8;
  font-size: 11px;
}

.empty-state {
  padding: 30px 10px;
  color: #9ca3af;
  text-align: center;
}
</style>
