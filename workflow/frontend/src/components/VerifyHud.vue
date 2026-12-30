<template>
  <div v-if="run && run.active" class="verify-hud">
    <header class="vh-header">
      <span class="vh-pulse"></span>
      <strong>方案验证进行中</strong>
      <span class="vh-agent">{{ stageLabel }}</span>
      <span class="vh-count">{{ percent }}%</span>
    </header>

    <div class="vh-source">● 后端真实评审事件（非演示动画）</div>

    <div class="vh-bar">
      <i :style="{ width: percent + '%' }"></i>
    </div>

    <div ref="logBox" class="vh-log">
      <p
        v-for="(line, i) in run.log"
        :key="i"
        :class="'vh-line ' + line.tone"
      >{{ line.text }}</p>
    </div>
  </div>
</template>

<script>
/**
 * VerifyHud —— 画布左下角的「验证过程」悬浮层
 *
 * 把方案验证的三路多智能体（设计评审/可行性测试/回滚预案）在画布上
 * 可视化：当前 Agent、整体进度、以及一段自动滚动到底部的执行日志，
 * 配合 Canvas 上的流光边与节点扫描光环，形成可滚动的可视验证过程。
 */
export default {
  name: 'VerifyHud',

  props: {
    run: { type: Object, default: null }
  },

  computed: {
    /** 阶段说明与百分比均来自后端真实评审事件，无本地假动画算术。 */
    stageLabel() {
      return this.run.stageText || '真实评审进行中'
    },

    percent() {
      return Math.min(100, Math.max(0, this.run.progress || 0))
    }
  },

  watch: {
    'run.log.length'() {
      this.$nextTick(() => {
        const box = this.$refs.logBox
        if (box) box.scrollTop = box.scrollHeight
      })
    }
  }
}
</script>

<style scoped>
.verify-hud {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 8;
  width: 330px;
  padding: 10px 12px;
  border: 1px solid rgba(34, 211, 238, 0.55);
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.94);
  color: #e2e8f0;
  box-shadow: 0 10px 30px rgba(2, 12, 27, 0.45);
}

.vh-header {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.vh-header strong { font-size: 13px; }

.vh-agent {
  margin-left: auto;
  color: #67e8f9;
  font-size: 11px;
}

.vh-count { color: #67e8f9; font-weight: 700; }

.vh-pulse {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #22d3ee;
  box-shadow: 0 0 0 0 rgba(34, 211, 238, 0.6);
  animation: vh-pulse 1.2s ease-out infinite;
}

@keyframes vh-pulse {
  0% { box-shadow: 0 0 0 0 rgba(34, 211, 238, 0.55); }
  70% { box-shadow: 0 0 0 8px rgba(34, 211, 238, 0); }
  100% { box-shadow: 0 0 0 0 rgba(34, 211, 238, 0); }
}

.vh-source {
  margin: 7px 0 4px;
  font-size: 10px;
  color: #34d399;
}

.vh-bar {
  height: 5px;
  border-radius: 6px;
  background: #1e293b;
  overflow: hidden;
}

.vh-bar i {
  display: block;
  height: 100%;
  border-radius: 6px;
  background: linear-gradient(90deg, #0891b2, #22d3ee);
  transition: width 0.2s ease;
}

.vh-log {
  margin-top: 8px;
  height: 118px;
  overflow-y: auto;
  font-family: 'JetBrains Mono', Consolas, Menlo, monospace;
  font-size: 10.5px;
  line-height: 1.6;
  scrollbar-width: thin;
  scrollbar-color: #334155 transparent;
}

.vh-log::-webkit-scrollbar { width: 5px; }
.vh-log::-webkit-scrollbar-thumb { background: #334155; border-radius: 4px; }

.vh-line { margin: 0; word-break: break-all; }
.vh-line.info { color: #93c5fd; }
.vh-line.scan { color: #cbd5e1; }
.vh-line.ok { color: #6ee7b7; }
.vh-line.warn { color: #fbbf24; }
.vh-line.fix { color: #f472b6; }
</style>
