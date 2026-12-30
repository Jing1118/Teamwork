
<template>
  <div class="progress-panel">
    <div class="overall-progress">
      <div class="overall-info">
        <span class="overall-title">项目总进度</span>
        <span class="percentage">{{ overallProgress }}%</span>
      </div>

      <div class="progress-track overall-track">
        <div
          class="progress-fill overall-fill"
          :style="{ width: overallProgress + '%' }"
        ></div>
      </div>

      <div class="overall-summary">
        已完成 {{ completedCount }} / {{ tasks.length }} 个任务
      </div>
    </div>

    <div class="phase-progress-list">
      <div
        v-for="phase in phaseProgress"
        :key="phase.name"
        class="phase-progress-item"
      >
        <div class="phase-info">
          <span class="phase-name" :title="phase.hint">{{ phase.name }}</span>
          <span class="phase-percentage" :class="{ gated: phase.gated }" :title="phase.hint">
            {{ phase.percentage }}%
          </span>
        </div>

        <div class="progress-track">
          <div
            class="progress-fill"
            :class="{ gated: phase.gated }"
            :style="{ width: phase.percentage + '%' }"
          ></div>
        </div>

        <div class="phase-summary">
          {{ phase.completed }} / {{ phase.total }} 已完成
          <span v-if="phase.gated" class="phase-gate-hint">· 待上游 {{ phase.blockedUpstream }} 个任务</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import computePhaseProgress from '../progress.js'

export default {
  name: 'ProgressBar',

  props: {
    tasks: {
      type: Array,
      default: () => []
    }
  },

  computed: {
    completedCount() {
      return this.tasks.filter(task => task.status === 'done').length
    },

    overallProgress() {
      if (this.tasks.length === 0) return 0

      return Math.round(
        this.completedCount / this.tasks.length * 100
      )
    },

    /** 阶段进度：本阶段全绿但上游还有未完成任务时，折算为 90%/80%（不虚报完成） */
    phaseProgress() {
      return computePhaseProgress(this.tasks).map(phase => ({
        name: phase.name,
        total: phase.total,
        completed: phase.completed,
        percentage: phase.percentage,
        gated: phase.gated,
        blockedUpstream: phase.blockedUpstream,
        hint: phase.hint
      }))
    }
  }
}
</script>

<style scoped>
.progress-panel {
  padding: 16px 22px;
  background: #172033;
  border-bottom: 1px solid #374151;
  display: flex;
  align-items: center;
  gap: 32px;
}

.overall-progress {
  width: 260px;
  flex-shrink: 0;
}

.overall-info,
.phase-info {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.overall-title {
  color: #e5e7eb;
  font-size: 13px;
  font-weight: 600;
}

.percentage {
  color: #60a5fa;
  font-size: 18px;
  font-weight: bold;
}

.progress-track {
  height: 6px;
  width: 100%;
  background: #374151;
  border-radius: 10px;
  overflow: hidden;
}

.overall-track {
  height: 8px;
}

.progress-fill {
  height: 100%;
  background: #3b82f6;
  border-radius: 10px;
  transition: width 0.3s ease;
}

.overall-fill {
  background: #60a5fa;
}

.overall-summary,
.phase-summary {
  margin-top: 6px;
  color: #9ca3af;
  font-size: 11px;
}

.phase-progress-list {
  flex: 1;
  display: flex;
  gap: 24px;
  min-width: 0;
}

.phase-progress-item {
  flex: 1;
  min-width: 0;
}

.phase-name {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: #cbd5e1;
  font-size: 12px;
}

.phase-percentage {
  color: #93c5fd;
  font-size: 12px;
}

/* 「待上游」折算态：琥珀色，明确不是完成状态 */
.phase-percentage.gated { color: #fbbf24; }

.progress-fill.gated { background: linear-gradient(90deg, #d97706, #f59e0b); }

.phase-gate-hint { color: #fbbf24; }

@media (max-width: 900px) {
  .progress-panel {
    align-items: stretch;
    flex-direction: column;
    gap: 18px;
  }

  .overall-progress {
    width: 100%;
  }

  .phase-progress-list {
    flex-wrap: wrap;
  }

  .phase-progress-item {
    flex: 1 1 180px;
  }
}
</style>
