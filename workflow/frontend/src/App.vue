<template>
  <div id="app">
    <!-- ==================== 顶部栏 ==================== -->
    <header class="header">
      <div class="brand">
        <h2>ProCode Workflow</h2>
        <span>多智能体开发编排器</span>
      </div>

      <!-- ============ 主视图切换：一个页面放不下，拆成两个视图 ============ -->
      <nav class="view-switch">
        <button :class="{ active: mainView === 'design' }" @click="switchView('design')">
          <span class="vs-step">①</span> 需求设计 · 多 Agent 评审
        </button>
        <button :class="{ active: mainView === 'workspace' }" @click="switchView('workspace')">
          <span class="vs-step">②</span> 编排工作台
        </button>
      </nav>

      <div class="header-right">
        <span class="conn" :class="online ? 'on' : 'off'"
              :title="backendWarning || (online ? '后端已连接' : '后端未连接，请启动后端（启动.bat）')">
          <i></i>{{ online ? (meetingApiReady ? '后端在线' : '后端在线 · 旧版') : '后端未连接' }}
        </span>
        <button v-if="gates.length" class="gate-btn" @click="openGates">
          🔔 待审批 {{ gates.length }}
        </button>
        <button class="ai-btn" :class="{ active: chatOpen }" @click="chatOpen = !chatOpen">
          ✦ AI 编排助手
        </button>
        <button class="hist-btn" @click="historyOpen = true" title="查看历史运行归档（任务图 / 事件流 / 方案）">
          📜 历史记录
        </button>
        <button class="test-btn" @click="openTest" title="标准化测试台：测试矩阵 / Bug 生命周期 / 错误分级">
          📊 测试
        </button>
        <button class="audit-btn" @click="openAudit" title="可观测性与审计：每节点 Agent/模型/输入输出/token/耗时/成本/工具调用/审批/产物版本/状态时间线">
          🔍 审计
        </button>
        <button class="preview-btn" @click="previewOpen = true" title="预览编排生成的应用">
          🖥️ 应用预览
        </button>
      </div>
    </header>

    <!-- ============ Benchmark 模型检查点提示（执行到测试节点时出现） ============ -->
    <div v-if="benchmarkNotice" class="bench-notice">
      <span class="bn-dot"></span>
      <div class="bn-text">
        <strong>已执行到「测试验收节点」：分层 unittest 通过后需调用 Benchmark 裁判模型</strong>
        <span>{{ benchmarkNotice.message || '请创建并提供 Benchmark 模型 API（base_url / api_key / model）' }}</span>
      </div>
      <button class="bn-btn" @click="openBench">去填写 Benchmark API →</button>
      <button class="bn-close" @click="benchmarkNotice = null">✕</button>
    </div>

    <!-- ============ 视图 A：编排工作台（原有全部功能保持不变） ============ -->
    <template v-if="mainView === 'workspace'">

    <!-- ==================== 总进度 ==================== -->
    <ProgressBar :tasks="tasks" />

    <!-- ==================== 变更操作台（F） ====================
         老师评审意见（问题3）：去掉顶部的「插入任务 / 修改方案」按钮 ——
         添加/插入改到左侧任务列表（按阶段添加，支持任务/阶段/门禁等粒度），
         修改直接在右侧 Task Details 面板保存，这里只保留调度与撤销类操作。 -->
    <div class="console-bar">
      <span class="console-label">运行时变更</span>
      <button class="op-btn" :disabled="!selectedTask" @click="openModal('redo')">↺ 重做</button>
      <button class="op-btn" :disabled="!selectedTask" @click="openModal('cancel')">⊘ 取消</button>
      <button class="op-btn verify" :disabled="verifyRun.active" @click="validatePlan" title="设计评审 / 可行性测试 / 回滚预案 多智能体校验当前方案">
        {{ verifyRun.active ? '🔍 验证进行中…' : '✅ 方案验证' }}
      </button>

      <span class="console-divider"></span>

      <button class="op-btn run" @click="toggleRun">
        {{ isRunning ? '⏸ 暂停调度' : '▶ 开始调度' }}
      </button>
      <button class="op-btn" @click="resetRun">⟲ 重置</button>

      <span class="console-spacer"></span>

      <span class="round-info">
        第 {{ state.round || 0 }} 轮 · 在飞 {{ (state.running_now || []).length }} 个
        <span v-if="stopReasonLabel" class="stop-reason"> · {{ stopReasonLabel }}</span>
      </span>
    </div>

    <!-- v11：错误分级 / 返回路线（error_routed 事件驱动） -->
    <div v-if="routeNotice" class="route-banner" :class="'route-' + (routeNotice.level || 'E4').toLowerCase()">
      <span class="route-badge">{{ routeNotice.level || 'E4' }} · {{ routeNotice.level_label || '错误' }}</span>
      <span class="route-text">
        <b>{{ routeNotice.from }}</b> → <b>{{ routeNotice.to }}</b>
        <span class="route-route">{{ routeNotice.route_label || routeNotice.route || 'R1' }}</span>
        <span class="route-reason">{{ routeNotice.reason }}</span>
      </span>
      <button class="route-link" @click="selectTaskById(routeNotice.to)">定位节点</button>
      <button class="route-close" @click="routeNotice = null">×</button>
    </div>

    <!-- ==================== 主体三栏 ==================== -->
    <main class="workspace">
      <aside class="left-panel">
        <TaskListPanel
          :tasks="tasks"
          :affected="affected"
          :phases="phases"
          :selected-task-id="selectedTaskId"
          @select-task="handleSelectTask"
          @add-task="handleAddRequest"
        />
      </aside>

      <section class="center-panel">
        <div class="canvas-toolbar">
          <h3>工作流画布</h3>
          <div class="legend">
            <span><i class="lg pass"></i>起点/终点</span>
            <span><i class="lg verify"></i>规格校验</span>
            <span><i class="lg gate"></i>质量门禁</span>
            <span><i class="lg decision"></i>评审裁决</span>
            <span><i class="lg task"></i>任务组</span>
          </div>
        </div>

        <div class="canvas-host">
          <Canvas
            :tasks="tasks"
            :canvas="canvas"
            :phases="phases"
            :highlight="affected"
            :selected-task-id="selectedTaskId"
            :verify="verifyRun"
            @node-click="handleCanvasNodeClick"
            @node-double-click="handleCanvasNodeClick"
          />
          <!-- 方案验证：后端真实评审事件驱动的可视化 + 可滚动真实日志 -->
          <VerifyHud :run="verifyRun" />
        </div>
      </section>

      <aside class="right-panel">
        <div class="tab-bar">
          <button :class="{ active: activeTab === 'details' }" @click="activeTab = 'details'">
            Task Details
          </button>
          <button :class="{ active: activeTab === 'monitor' }" @click="activeTab = 'monitor'">
            Flow Monitor
          </button>
          <button :class="{ active: activeTab === 'activity' }" @click="activeTab = 'activity'">
            Activity
          </button>
          <button :class="{ active: activeTab === 'graph' }" @click="activeTab = 'graph'">
            Twin Graph
          </button>
          <button :class="{ active: activeTab === 'artifacts' }" @click="activeTab = 'artifacts'">
            产物 / 交付
          </button>
        </div>

        <div class="tab-content">
          <!-- Task Details -->
          <DetailPanel
            v-if="activeTab === 'details'"
            :task="selectedTask"
            @save-task="handleSaveTask"
          />

          <!-- Flow Monitor -->
          <div v-else-if="activeTab === 'monitor'" class="tab-page">
            <h3>Flow Monitor</h3>
            <p class="tab-description">
              调度执行监控 · {{ progress.done || 0 }}/{{ progress.total || tasks.length }} 完成
              <template v-if="progress.cancelled">· {{ progress.cancelled }} 取消</template>
            </p>

            <div class="monitor-section">
              <div class="section-heading">
                <span>总体完成进度</span>
                <strong>{{ progressPercent }}%</strong>
              </div>
              <div class="progress-track">
                <div class="progress-fill" :style="{ width: progressPercent + '%' }"></div>
              </div>
              <p class="progress-caption">
                {{ statusCount('done') }} / {{ tasks.length }} 个任务已完成
              </p>
            </div>

            <div class="monitor-section">
              <h4>Phase 进度</h4>
              <div v-for="phase in phaseStats" :key="phase.name" class="phase-progress">
                <div class="section-heading">
                  <span>
                    {{ phase.name }}
                    <span
                      v-if="phase.gated"
                      class="gate-tag"
                      :title="phase.hint"
                    >⟳ 待上游</span>
                  </span>
                  <strong>{{ phase.progress }}%</strong>
                </div>
                <div class="progress-track">
                  <div
                    class="progress-fill phase-fill"
                    :class="{ gated: phase.gated }"
                    :style="{ width: phase.progress + '%' }"
                  ></div>
                </div>
                <p class="progress-caption">
                  {{ phase.completed }} / {{ phase.total }} 个任务
                  <template v-if="phase.gated">· {{ phase.hint }}</template>
                </p>
              </div>
            </div>

            <div class="monitor-section">
              <h4>任务状态（8 态）</h4>
              <div class="status-grid">
                <div class="status-card"><strong>{{ statusCount('done') }}</strong><span>已完成</span></div>
                <div class="status-card"><strong>{{ statusCount('running') + statusCount('claimed') }}</strong><span>执行中</span></div>
                <div class="status-card"><strong>{{ statusCount('pending') + statusCount('ready') }}</strong><span>等待中</span></div>
                <div class="status-card"><strong>{{ statusCount('review') }}</strong><span>待评审</span></div>
                <div class="status-card"><strong>{{ statusCount('failed') }}</strong><span>执行失败</span></div>
                <div class="status-card"><strong>{{ statusCount('cancelled') }}</strong><span>已取消</span></div>
              </div>
            </div>

            <div class="monitor-section">
              <h4>智能体池占用</h4>
              <div v-if="poolEntries.length" class="pool-list">
                <div v-for="item in poolEntries" :key="item.id" class="pool-item">
                  <span class="pool-type">{{ item.type }}</span>
                  <span class="pool-id">{{ item.id }}</span>
                  <span class="pool-state" :class="item.busy ? 'busy' : 'idle'">
                    {{ item.busy ? `占用 ${item.busy}` : '空闲' }}
                  </span>
                </div>
              </div>
              <p v-else class="empty-tip">后端未提供池状态</p>
            </div>

            <div class="monitor-section">
              <h4>正在执行的任务</h4>
              <div v-if="runningTasks.length">
                <div v-for="task in runningTasks" :key="task.id" class="running-task">
                  <span class="activity-dot"></span>
                  <span>{{ task.name }}</span>
                  <span class="running-label">{{ task.status.toUpperCase() }}</span>
                </div>
              </div>
              <p v-else class="empty-tip">当前没有正在执行的任务</p>
            </div>
          </div>

          <!-- Activity -->
          <div v-else-if="activeTab === 'activity'" class="tab-page">
            <h3>Activity</h3>
            <p class="tab-description">事件流 · 由 C 的 EventBus / trace 驱动</p>

            <div class="activity-summary">
              <span>事件记录</span>
              <strong>{{ activityFeed.length }}</strong>
            </div>

            <div v-if="activityFeed.length">
              <div
                v-for="item in activityFeed"
                :key="item.key"
                class="activity-log"
              >
                <div class="log-marker" :class="item.tone"></div>
                <div class="log-content">
                  <div class="log-header">
                    <strong>{{ item.action }}</strong>
                    <span>{{ item.time }}</span>
                  </div>
                  <div class="log-task">{{ item.taskName }}</div>
                  <p class="log-detail">{{ item.detail }}</p>
                </div>
              </div>
            </div>

            <div v-else class="activity-empty">
              <div class="empty-icon">◷</div>
              <p>暂无操作记录</p>
              <span>点「开始调度」或做一次变更，事件会显示在这里。</span>
            </div>
          </div>

          <!-- Twin Graph -->
          <div v-else-if="activeTab === 'graph'" class="tab-page">
            <h3>Twin Graph</h3>
            <p class="tab-description">选中任务的上下游依赖</p>

            <div v-if="selectedTask" class="graph-content">
              <div class="graph-section">
                <p class="graph-section-title">↑ 前置任务</p>
                <div v-if="upstreamTasks.length" class="graph-nodes">
                  <button
                    v-for="task in upstreamTasks"
                    :key="task.id"
                    class="graph-node"
                    @click="handleSelectTask(task)"
                  >
                    <span class="graph-node-name">{{ task.name }}</span>
                    <span class="graph-node-status" :class="'status-' + task.status">
                      {{ statusText(task.status) }}
                    </span>
                  </button>
                </div>
                <p v-else class="empty-tip">没有前置任务</p>
              </div>

              <div class="graph-arrow">↓</div>

              <div class="graph-section">
                <p class="graph-section-title">当前选中任务</p>
                <button class="graph-node selected-node" @click="handleSelectTask(selectedTask)">
                  <span class="graph-node-name">{{ selectedTask.name }}</span>
                  <span class="graph-node-status" :class="'status-' + selectedTask.status">
                    {{ statusText(selectedTask.status) }}
                  </span>
                </button>
                <div class="graph-node-actions">
                  <button class="gn-btn ai" :disabled="nodeRepairBusy || !online" @click="repairNode(selectedTask.id)">
                    {{ nodeRepairBusy ? '🤖 诊断中…' : '🤖 让 AI 修这个节点' }}
                  </button>
                  <button class="gn-btn" :disabled="!online" @click="openModal('redo')">
                    ↩ 回退到此节点
                  </button>
                </div>
                <p v-if="selectedTask.issues && selectedTask.issues.length" class="graph-err">
                  ⚠ {{ selectedTask.issues.length }} 处问题：{{ String(selectedTask.issues[0].text || selectedTask.issues[0]).slice(0, 120) }}
                </p>
                <div v-if="nodeRepair && nodeRepair.task_id === selectedTask.id" class="repair-card">
                  <div class="repair-head">🔧 单节点 AI 修复与回退说明</div>
                  <div class="repair-line"><b>出错原因：</b>{{ nodeRepair.root_cause }}</div>
                  <div class="repair-line"><b>AI 改法：</b>{{ nodeRepair.fix }}</div>
                  <div class="repair-rollback">{{ nodeRepair.rollback_note }}</div>
                  <div class="repair-line"><b>波及节点：</b>{{ (nodeRepair.affected || []).join('、') }}</div>
                  <div class="repair-line"><b>诊断来源：</b>{{ nodeRepair.model_used ? '真实模型' : '规则兜底' }} · {{ nodeRepair.duration_ms }}ms</div>
                  <button class="gn-btn ai" :disabled="!online" @click="toggleRun">▶ 继续调度验证修复</button>
                </div>
              </div>

              <div class="graph-arrow">↓</div>

              <div class="graph-section">
                <p class="graph-section-title">↓ 后续任务</p>
                <div v-if="downstreamTasks.length" class="graph-nodes">
                  <button
                    v-for="task in downstreamTasks"
                    :key="task.id"
                    class="graph-node"
                    @click="handleSelectTask(task)"
                  >
                    <span class="graph-node-name">{{ task.name }}</span>
                    <span class="graph-node-status" :class="'status-' + task.status">
                      {{ statusText(task.status) }}
                    </span>
                  </button>
                </div>
                <p v-else class="empty-tip">没有后续任务</p>
              </div>
            </div>

            <p v-else class="empty-tip">请先选择一个任务</p>
          </div>

          <!-- 产物 / 交付（v11：最终工程 zip + 产物台账） -->
          <ArtifactPanel v-else-if="activeTab === 'artifacts'" />
        </div>
      </aside>
    </main>
    </template>
    <!-- ============ 视图 A 结束 ============ -->

    <!-- ============ 视图 B：需求设计 · AutoGen 0.2 共识评审会 ============ -->
    <section v-else class="meeting-view">
      <!-- 子步骤切换条 -->
      <div class="mv-steps">
        <button
          v-for="s in meetingSteps"
          :key="s.key"
          :class="{ active: meetingTab === s.key }"
          :disabled="!meetingData && s.key !== 'input'"
          @click="meetingTab = s.key"
        >
          <span class="ms-num">{{ s.num }}</span>{{ s.label }}
          <span v-if="s.key === 'adjudicate' && pendingAdjudicationCount"
                class="ms-badge">{{ pendingAdjudicationCount }}</span>
        </button>
        <span class="mv-framework"><i></i>{{ meetingFramework }}</span>
      </div>

      <!-- ① 需求输入 -->
      <div v-if="meetingTab === 'input'" class="mv-body mv-scroll">
        <div class="mv-input-grid">
          <div class="mv-panel">
            <h3>① 需求输入</h3>
            <p class="mv-desc">
              输入简要功能点后，系统先做「代码探底 → 影响面分流 T0~T3 → 多 Agent 多轮评审」；
              你只需在 Step 3 审阅/修改需求文档并确认，再派生技术文档。
            </p>

            <label class="field">
              <span>项目名称</span>
              <input v-model="designForm.title" type="text" placeholder="如：运营管理平台" />
            </label>

            <label class="field">
              <span>功能点 / 需求描述（一行一个）</span>
              <textarea v-model="designForm.points" rows="9" placeholder="用户登录与注册模块&#10;数据看板与图表展示&#10;消息通知中心"></textarea>
            </label>

            <div class="field-row">
              <label class="field">
                <span>需求深度（功能点上限）</span>
                <select v-model="designForm.scale">
                  <option value="lite">精简（最多 4 个）</option>
                  <option value="standard">标准（最多 7 个）</option>
                  <option value="rich">完整（最多 12 个）</option>
                </select>
              </label>
            </div>

            <details class="mv-details">
              <summary>高级设置（默认自动分流 / 自动轮次）</summary>
              <div class="field-row">
                <label class="field">
                  <span>影响面档位</span>
                  <select v-model="designForm.triageLevel">
                    <option value="">自动分流 T0–T3</option>
                    <option value="T0">T0 单点小改</option>
                    <option value="T1">T1 单模块特性</option>
                    <option value="T2">T2 跨模块 / 迁移</option>
                    <option value="T3">T3 新立项 / 资金安全</option>
                  </select>
                </label>
                <label class="field">
                  <span>评审轮次上限（0 = 跟随分流）</span>
                  <input v-model.number="designForm.maxRound" type="number" min="0" />
                </label>
              </div>
              <label class="check">
                <input type="checkbox" v-model="designForm.forceAdjudication" />
                强制轮次耗尽 → 由评审主席裁决并产生未决项交人工
              </label>
            </details>

            <div class="mv-actions">
              <button class="mv-primary" :disabled="meetingBusy || !online" @click="runMeeting">
                {{ meetingBusy ? '⏳ 多 Agent 评审中…' : '▶ 开始多 Agent 需求评审' }}
              </button>
            </div>
            <p v-if="backendWarning" class="mv-error">{{ backendWarning }}</p>
            <p v-if="meetingError" class="mv-error">{{ meetingError }}</p>
            <p class="mv-hint">
              产出统一模板 <b>SRS-UNIFIED-V1</b>：Step 2 展示探底/分流/多轮评审明细，
              Step 3 逐条编辑需求文档，Step 4 派生 proposal / prd / spec / design / tasks / test / evidence
              并做写入门禁、一致性门禁与 SHA-256 冻结。
            </p>
          </div>

          <div class="mv-panel mv-side">
            <h3>4 步流水线</h3>
            <div class="mech">
              <div class="mech-row"><span class="mech-k">Step 1</span><span>需求输入（项目名 + 功能点 + 深度）</span></div>
              <div class="mech-row"><span class="mech-k">Step 2</span><span>代码探底 → 影响面分流 T0~T3 → 多 Agent 多轮评审</span></div>
              <div class="mech-row"><span class="mech-k">Step 3</span><span>需求文档（SRS）审阅与修改 —— 唯一人工介入点</span></div>
              <div class="mech-row"><span class="mech-k">Step 4</span><span>技术文档生成 + 写入门禁 / 一致性门禁 + SHA-256 冻结</span></div>
              <div class="mech-row"><span class="mech-k">LLM</span><span v-if="llmHealth">{{ llmHealth.real_enabled ? ('真实模型 · ' + (llmHealth.model || '')) : ('离线规则引擎' + (llmHealth.key_issue ? '（' + llmHealth.key_issue + '）' : '（未配置真实 Key）')) }}</span><span v-else>未连接后端</span></div>
            </div>

            <h3 class="mt">评审角色（按影响面激活）</h3>
            <div class="mv-roles">
              <div class="mv-role"><b>PM Bot</b><small>需求主笔（唯一写者）</small></div>
              <div class="mv-role"><b>Architect Bot</b><small>技术架构评审</small></div>
              <div class="mv-role"><b>Adversarial Critic</b><small>异构对抗冷审</small></div>
              <div class="mv-role"><b>QA Verifier</b><small>真实验收验证（T3）</small></div>
            </div>

            <h3 class="mt">与编排器的连接</h3>
            <div class="mech-flow">
              <span>需求输入</span><i>→</i><span>多 Agent 评审</span><i>→</i><span>确认 SRS</span><i>→</i>
              <span>技术文档 + 门禁</span><i>→</i><span>任务图 / 调度</span>
            </div>
          </div>
        </div>
      </div>

      <!-- ② 多 Agent 评审过程（探底 / 分流 / 逐轮闭环） -->
      <div v-else-if="meetingTab === 'review'" class="mv-body mv-scroll">
        <div class="mv-stats">
          <div class="mv-stat"><strong>{{ reviewTriage ? reviewTriage.level : '—' }}</strong><span>影响面</span></div>
          <div class="mv-stat"><strong>{{ reviewParticipants.length }}</strong><span>参与 Agent</span></div>
          <div class="mv-stat"><strong>{{ reviewRoundsView.length }}</strong><span>讨论轮次</span></div>
          <div class="mv-stat"><strong>{{ meetingDisagreements.length }}</strong><span>结构化意见</span></div>
          <div class="mv-stat"><strong>{{ reviewEvidenceCount }}</strong><span>探底证据</span></div>
        </div>

        <div class="mv-panel">
          <h3>代码探底（Ground）与影响面分流（Triage）</h3>
          <p v-if="reviewTriage" class="mv-desc">
            影响面档位 <b>{{ reviewTriage.level }}</b>：{{ (reviewTriage.reasons || []).join('；') }}。
            需产出技术文档 {{ (reviewTriage.requiredDocs || []).length }} 份{{ reviewTriage.requiresHuman ? '，需人工签批' : '' }}。
          </p>
          <div v-if="reviewGrounding" class="mv-grounding">
            <span class="mono">{{ reviewGrounding.durationMs }}ms</span> · 证据 {{ reviewEvidenceCount }} 条
            <div v-for="ev in (reviewGrounding.evidenceItems || [])" :key="ev.id" class="mv-evidence-row">
              <span class="mono">{{ ev.id }}@{{ ev.path }}</span>
              <span>{{ ev.summary }}</span>
            </div>
            <div v-if="reviewRiskRows.length" class="mv-risk-list">
              <div class="mv-risk-head">
                <span>探底风险与补齐方案（{{ reviewRiskRows.length }} 条）</span>
                <span class="mv-risk-head-right">
                  <span v-if="reviewGrounding.riskSource === 'llm'" class="mv-risk-src">真实模型评估</span>
                  <button class="mv-fill-btn" :disabled="gapBusy || (gapReport && !gapReport.missing)" @click="fillGaps">
                    {{ gapBusy ? 'AI 正在逐项补齐…' : (gapReport && !gapReport.missing ? '✓ 风险与缺项已补齐' : '🛠 一键补齐风险与缺项（AI 生成）') }}
                  </button>
                </span>
              </div>
              <div v-for="(r, i) in reviewRiskRows" :key="i" class="mv-risk-card" :class="{ filled: r.filled }">
                <div class="mv-risk-title">
                  <span>风险 {{ i + 1 }}：{{ r.risk }}</span>
                  <span class="mv-risk-tag" :class="r.filled ? 'ok' : 'miss'">
                    {{ r.filled ? '已补齐' : '待补齐：' + (r.missing || '补齐方案') }}
                  </span>
                </div>
                <div class="mv-risk-grid">
                  <span class="k">影响</span><span class="v">{{ r.impact || '未说明（一键补齐会按最坏情况给出防护）' }}</span>
                  <span class="k">怎么补</span>
                  <span class="v how">{{ r.mitigation || '未给出补齐方案 —— 点右上角「一键补齐」自动生成缓解措施与回归用例' }}</span>
                  <span class="k">可核验</span><span class="v">{{ r.verification || '未给出核验动作（补齐后生成可执行 unittest）' }}</span>
                </div>
              </div>
            </div>
          </div>
          <p v-else class="empty-tip">尚无探底报告（正式评审运行时展示）</p>
        </div>

        <!-- 缺项清单：缺什么 / 依据 / 怎么补 / 一键补齐结果 -->
        <div v-if="gapReport && gapReport.items && gapReport.items.length" class="mv-panel">
          <h3>
            缺项诊断与补齐（{{ gapReport.missing }}/{{ gapReport.total }} 项待补<span v-if="gapReport.filled"> · 已补齐 {{ gapReport.filled }} 项</span>）
            <button class="mv-fill-btn" :disabled="gapBusy || !gapReport.missing" @click="fillGaps">
              {{ gapBusy ? 'AI 正在逐项补齐…' : gapReport.missing ? '🛠 一键补齐缺项（AI 生成并落盘）' : '✓ 全部已补齐' }}
            </button>
          </h3>
          <p class="mv-desc">{{ gapReport.summary }}</p>
          <div v-for="g in gapReport.items" :key="g.id" class="gap-row" :class="g.status">
            <div class="gap-head">
              <span class="gap-id">{{ g.id }}</span>
              <span class="gap-cat">{{ g.category }}</span>
              <span class="gap-title">{{ g.title }}</span>
              <span class="gap-state">{{ g.status === 'missing' ? '待补齐' : g.status === 'filled' ? '✓ 已补齐' : '已具备' }}</span>
            </div>
            <div class="gap-line"><b>缺什么：</b>{{ g.what }}</div>
            <div class="gap-line"><b>依据：</b>{{ g.why }}</div>
            <div class="gap-line how"><b>怎么补：</b>{{ g.how }}</div>
            <div class="gap-line"><b>可核验：</b>{{ g.verification }}</div>
            <div class="gap-line target"><b>落盘位置：</b>{{ g.target_doc }}</div>
          </div>
          <p v-if="gapFillResult" class="gap-filled-msg">✓ {{ gapFillResult.message }}
            <span v-for="a in (gapFillResult.artifacts || [])" :key="a.rel" class="gap-artifact">{{ a.rel }}</span>
            <span v-if="gapFillResult.llm" class="gap-artifact llm-evidence">
              模型 {{ gapFillResult.llm.model || '未接入' }} · 真实调用 {{ gapFillResult.llm.ok_calls }}/{{ gapFillResult.llm.calls }} 次 ·
              <template v-if="gapFillResult.llm.mode === 'review'">AI 复核无缺项</template>
              <template v-else>AI 生成 {{ gapFillResult.llm.items_ai }} 项</template>
              · 累计 {{ (gapFillResult.llm.elapsed_ms / 1000).toFixed(1) }}s
              <template v-if="gapFillResult.llm.generated_by === 'rule'"> · 未调用模型，规则模板兜底</template>
            </span>
          </p>
        </div>

        <div v-if="reviewParticipants.length" class="mv-panel">
          <h3>参与讨论的 Agent（{{ reviewParticipants.length }}）</h3>
          <div class="mv-roles">
            <div v-for="p in reviewParticipants" :key="p.botId" class="mv-role">
              <b>{{ p.botName }}</b>
              <small>{{ p.role }}<template v-if="p.modelLabel"> · {{ p.modelLabel }}</template></small>
            </div>
          </div>
        </div>

        <div v-for="rd in reviewRoundsView" :key="rd.round" class="mv-panel">
          <h3>
            第 {{ rd.round + 1 }} 轮评审
            <span v-if="rd.findings.length" class="mv-pill st-open">阻塞/建议 {{ rd.findings.length }}</span>
            <span v-else class="mv-pill st-resolved">无硬伤</span>
          </h3>
          <div v-for="(s, i) in rd.entries" :key="i" class="mv-speech-line">
            <span class="mv-speaker">{{ s.speaker_name }}</span>
            <span class="mv-badge" :style="{ background: stanceColor(s.stance) }">{{ s.stance_label }}</span>
            <span class="mv-speech-text">{{ s.content }}</span>
          </div>
          <div v-if="rd.findings.length" class="mv-finding-list">
            <div v-for="f in rd.findings" :key="f.id" class="mv-finding-row">
              <span class="report-badge" :class="f.severity === 'blocking' ? 'r-fail' : 'r-warn'">
                {{ f.severity === 'blocking' ? '阻塞' : '建议' }}
              </span>
              <span class="mono mv-finding-target">{{ f.targetDoc }}</span>
              <span class="mv-finding-summary">{{ f.summary }}</span>
              <span v-if="f.minimalFix" class="mv-finding-fix">→ {{ f.minimalFix }}</span>
            </div>
          </div>
        </div>

        <p v-if="!reviewRoundsView.length" class="empty-tip">暂无评审记录，请先在「需求输入」开始多 Agent 需求评审。</p>

        <div class="mv-actions">
          <button class="mv-ghost" @click="meetingTab = 'input'">← 返回修改要点</button>
          <button class="mv-primary" :disabled="!meetingData" @click="meetingTab = 'doc'">
            下一步：审阅 / 修改需求文档 →
          </button>
        </div>
      </div>

      <!-- ③ 分歧台账 -->
      <div v-else-if="meetingTab === 'disagreements'" class="mv-body mv-scroll">
        <div class="mv-panel mv-table-wrap">
          <h3>分歧登记与闭环（{{ meetingDisagreements.length }} 项）</h3>
          <table class="mv-table">
            <thead>
              <tr><th>编号</th><th>议题</th><th>提出人</th><th>异议</th><th>修订建议</th><th>状态</th></tr>
            </thead>
            <tbody>
              <tr v-for="d in meetingDisagreements" :key="d.id">
                <td class="mono">{{ d.id }}</td>
                <td><span class="mono">{{ d.item_id }}</span><br />{{ d.item_title }}</td>
                <td>{{ d.raised_by_name }}</td>
                <td>{{ d.claim }}</td>
                <td>{{ d.suggestion }}</td>
                <td><span class="mv-pill" :class="'st-' + d.status">{{ statusOfDisagreement(d.status) }}</span></td>
              </tr>
            </tbody>
          </table>
          <p v-if="!meetingDisagreements.length" class="empty-tip">本次会议没有登记分歧。</p>
        </div>
      </div>

      <!-- ④ 真人裁决：由人逐条接管未闭环分歧 -->
      <div v-else-if="meetingTab === 'adjudicate'" class="mv-body mv-scroll">
        <div class="adj-intro">
          <h3>⚖ 真人裁决台</h3>
          <p>
            会议里的「评审主席」只是一个<b>程序兜底角色</b>：轮次耗尽时按规则把未闭环分歧统一盖章为未决项，
            并不产生实质判断。这里把裁决权交回给你 —— 逐条给出处置与意见，
            结果会<b>覆盖 SRS 第 6 节</b>、写入会议纪要，并成为送入编排器的基线。
          </p>
          <div class="adj-meta">
            <label class="adj-by">裁决人
              <input v-model="adjudicator" class="edit-input" placeholder="需求负责人" />
            </label>
            <span class="adj-progress">
              待裁决 <b>{{ adjudicationItems.length }}</b> 项 ·
              已选择 <b>{{ adjudicationDoneCount }}</b> 项
            </span>
          </div>
        </div>

        <div v-if="!adjudicationItems.length" class="mv-panel">
          <h3>无需人工裁决</h3>
          <p class="mv-desc">
            本次会议 {{ meetingDisagreements.length }} 项分歧已全部闭环，没有留给真人的未决项。
            如需演示裁决流程，可在「需求输入」勾选「轮次耗尽 → 主席裁决」后重新召开评审会。
          </p>
        </div>

        <template v-else>
          <div class="adj-batch">
            <span>批量设置处置：</span>
            <button v-for="o in adjudicationOptions" :key="o.key" class="op-btn"
                    @click="setAllAdjudications(o.key)">全部{{ o.label }}</button>
            <span class="adj-batch-tip">批量仅设置处置；裁决意见留空会自动套用标准话术。</span>
          </div>

          <div v-for="d in adjudicationItems" :key="d.id" class="adj-card"
               :class="{ done: adjudicationDraft[d.id] && adjudicationDraft[d.id].decision }">
            <div class="adj-card-head">
              <span class="mono adj-id">{{ d.id }}</span>
              <span class="adj-item">{{ d.item_id }} · {{ d.item_title }}</span>
              <span class="mv-pill st-adjudicated">原：{{ statusOfDisagreement(d.status) }}</span>
              <span v-if="adjudicationDraft[d.id] && adjudicationDraft[d.id].decision"
                    class="adj-done-tag">✓ {{ adjudicationLabel(adjudicationDraft[d.id].decision) }}</span>
            </div>
            <div class="adj-line"><em>异议（{{ d.raised_by_name }}）</em>{{ d.claim }}</div>
            <div class="adj-line"><em>修订建议</em>{{ d.suggestion }}</div>
            <div class="adj-line muted"><em>程序兜底处置</em>{{ d.resolution || '（未填写）' }}</div>
            <div class="adj-choices">
              <label v-for="o in adjudicationOptions" :key="o.key" class="adj-choice"
                     :class="['tone-' + o.key, { on: adjudicationDraft[d.id] && adjudicationDraft[d.id].decision === o.key }]">
                <input type="radio" :name="'adj-' + d.id" :value="o.key"
                       v-model="adjudicationDraft[d.id].decision" />
                <b>{{ o.label }}</b><small>{{ o.desc }}</small>
              </label>
            </div>
            <textarea v-model="adjudicationDraft[d.id].note" rows="2" class="edit-area"
                      :placeholder="adjudicationDraft[d.id].decision
                        ? '裁决意见（选填）｜留空则：' + defaultAdjudicationNote(adjudicationDraft[d.id].decision)
                        : '裁决意见（选填）｜先选择上方处置'"></textarea>
          </div>

          <div class="adj-submit">
            <span class="adj-submit-tip">
              {{ adjudicationAllDone
                ? '全部已选择处置，可提交。'
                : '还有 ' + (adjudicationItems.length - adjudicationDoneCount) + ' 项未选择处置' }}
            </span>
            <button class="mv-primary" :disabled="!adjudicationAllDone || adjudicationBusy"
                    @click="submitAdjudication">✓ 提交裁决并回写 SRS 第 6 节</button>
          </div>
        </template>

        <div v-if="adjudication" class="mv-panel adj-record">
          <h3>裁决记录 · v{{ adjudication.version }}</h3>
          <p class="mv-desc">
            裁决人 <b>{{ adjudication.by }}</b> · {{ adjudication.at }} ·
            采纳 {{ adjudication.counts.accept }} / 驳回 {{ adjudication.counts.reject }} /
            挂后续迭代 {{ adjudication.counts.defer }}。会议原稿与修订留痕永久保留。
          </p>
          <table class="mv-table">
            <thead><tr><th>分歧</th><th>处置</th><th>裁决意见</th></tr></thead>
            <tbody>
              <tr v-for="it in adjudication.items" :key="it.id">
                <td class="mono">{{ it.id }}</td>
                <td>{{ adjudicationLabel(it.decision) }}</td>
                <td>{{ it.note }}</td>
              </tr>
            </tbody>
          </table>
          <div class="adj-record-ops">
            <button class="op-btn" @click="reopenAdjudication">↺ 载入编辑区重新裁决</button>
            <button class="op-btn" @click="revokeAdjudication">✕ 撤销裁决 · 恢复会议原稿</button>
            <button class="op-btn" @click="meetingTab = 'doc'">查看 SRS 第 6 节 →</button>
          </div>
        </div>
      </div>

      <!-- ⑤ 共识结论 -->
      <div v-else-if="meetingTab === 'consensus'" class="mv-body mv-scroll">
        <div class="mv-consensus" :class="consensusTone">
          <div class="mv-consensus-title">{{ consensusTitle }}</div>
          <p>{{ meetingConsensus.statement || '尚未召开会议' }}</p>
          <p v-if="meetingConsensus.ruling" class="mv-ruling">
            {{ meetingConsensus.method === 'human_ruling' ? '真人裁决' : '裁决' }}：{{ meetingConsensus.ruling }}
          </p>
          <p v-if="meetingConsensus.undecided && meetingConsensus.undecided.length" class="mv-ruling">
            未决项：{{ meetingConsensus.undecided.join('、') }}（已写入 SRS 第 6 节）
          </p>
          <p class="mv-note">{{ meetingConsensus.note || '' }}</p>
          <div v-if="meetingConsensus.human_adjudication" class="adj-consensus-box">
            <b>人工裁决接管</b>：{{ meetingConsensus.human_adjudication.by }} ·
            {{ meetingConsensus.human_adjudication.at }} ·
            逐条处置 {{ meetingConsensus.human_adjudication.items.length }} 项分歧
            <button class="op-btn" @click="meetingTab = 'adjudicate'">查看裁决台 →</button>
          </div>
        </div>

        <div class="mv-stats">
          <div class="mv-stat"><strong>{{ meetingConsensus.agenda_items || 0 }}</strong><span>议题</span></div>
          <div class="mv-stat"><strong>{{ meetingConsensus.rounds || 0 }}</strong><span>发言轮次</span></div>
          <div class="mv-stat"><strong>{{ meetingConsensus.disagreements_total || 0 }}</strong><span>登记分歧</span></div>
          <div class="mv-stat"><strong>{{ closedDisagreements }}</strong><span>{{ closedLabel }}</span></div>
          <div class="mv-stat"><strong>{{ consensusRate }}%</strong><span>共识度</span></div>
          <div class="mv-stat"><strong>{{ (meetingConsensus.undecided || []).length }}</strong><span>未决项</span></div>
        </div>

        <div class="mv-panel">
          <h3>方案验证（并入同一场会议）</h3>
          <p class="mv-desc">{{ meetingPlanReport?.summary || '—' }}</p>
          <div v-for="(c, i) in (meetingPlanReport?.checks || [])" :key="i" class="mv-check-row">
            <span class="report-badge" :class="'r-' + c.result">
              {{ c.result === 'pass' ? '通过' : c.result === 'fixed' ? '已修复' : '提醒' }}
            </span>
            <div><strong>{{ c.role }}：{{ c.check }}</strong><p>{{ c.detail }}</p></div>
          </div>
        </div>

        <details class="mv-details">
          <summary>会议纪要（展开查看）</summary>
          <pre class="mv-pre">{{ meetingMinutes || '（暂无纪要）' }}</pre>
        </details>
      </div>

      <!-- ⑥ 需求文档（SRS）审阅与修改 —— 唯一人工介入点 -->
      <div v-else-if="meetingTab === 'doc'" class="mv-body mv-no-pad">
        <div class="mv-toolbar mv-toolbar-wrap">
          <span>统一模板 <b>{{ meetingData?.template_id || 'SRS-UNIFIED-V1' }}</b>
            · {{ srsStats.lines }} 行 · SRS v{{ srsVersion }}</span>
          <span class="edit-state" :class="reviewState">{{ reviewStateLabel }}</span>
          <div class="edit-toolbar-right">
            <select v-model="docEditMode" class="edit-select" @change="switchDocMode">
              <option value="struct">结构化编辑（推荐）</option>
              <option value="source">源码模式</option>
            </select>
            <button class="op-btn" @click="downloadDoc">⬇ 下载</button>
            <button class="op-btn" :disabled="!hasRevisions" @click="showDocDiff = !showDocDiff">
              {{ showDocDiff ? '收起 Diff' : '⇄ Diff' }}
            </button>
            <button class="op-btn" :disabled="!hasRevisions && !docDirty" @click="restoreOriginalDoc">↺ 还原共识稿</button>
            <button class="mv-primary" :disabled="!docDirty" @click="saveDocDraft">✓ 保存修订</button>
          </div>
        </div>

        <!-- 人工修订 → 重新评审（会重写文档，不是只提建议） -->
        <div v-if="reviewState === 'pending_recheck'" class="edit-watermark">
          <span>⚠ 当前 SRS 含 <b>{{ revisions.length }}</b> 处人工修订（v{{ srsVersion }}）。
            点击右侧按钮会把你的修改当作「修订指令」，重新召开多 Agent 评审：
            补全信息缺口、重新讨论并改写文档，生成 v{{ srsVersion + 1 }}。</span>
          <button class="op-btn" :disabled="recheckBusy" @click="recheckRevision()">
            {{ recheckBusy ? '⏳ 重新评审中…' : `🔁 让多 Agent 重新评审并生成 v${srsVersion + 1}` }}
          </button>
        </div>
        <div v-else-if="reviewState === 'rechecked'" class="edit-watermark ok">
          ✓ 已完成 {{ recheckHistory.length }} 轮重评审，当前为 SRS v{{ srsVersion }}。
          你的修改作为事实保留，缺失的 EARS / 量化验收 / 异常分支已由 Agent 补全。
        </div>
        <div v-else-if="reviewState === 'amend_blocked'" class="edit-watermark">
          <span>⚠ 重评审未收敛：仍有缺口或存在未确认的删除条目。补齐后可再次重新评审；
            <b>未收敛前不允许生成技术文档，也不会用候选稿覆盖当前 SRS。</b></span>
          <button v-if="pendingRemovals.length" class="op-btn" :disabled="recheckBusy"
                  @click="recheckRevision(true)">
            {{ recheckBusy ? '⏳ 重新评审中…' : `✓ 确认删除 ${pendingRemovals.length} 条并重新评审` }}
          </button>
        </div>
        <div v-if="pendingRemovals.length && reviewState !== 'amend_blocked'" class="edit-parse bad">
          检测到 {{ pendingRemovals.length }} 条被删除的需求（{{ pendingRemovals.join('、') }}）：
          删除属业务取舍，需确认后才会生效。
        </div>
        <details v-if="amendCandidate" class="mv-details">
          <summary>查看未采用的候选稿（补齐缺口后才会替换当前 SRS）</summary>
          <pre class="mv-pre">{{ amendCandidate }}</pre>
        </details>

        <!-- 修订指令（AD）与覆盖矩阵 -->
        <div v-if="recheckResult && recheckResult.directives && recheckResult.directives.length" class="edit-parse ok">
          本轮识别 {{ recheckResult.directives.length }} 条修订指令（{{ (recheckResult.diff || {}).summary }}）：
          <div v-for="d in recheckResult.directives" :key="d.id" class="recheck-finding">
            · <span class="mono">{{ d.id }}</span> [{{ d.type }}] {{ d.clauseId }}「{{ d.title }}」
            <span v-if="d.gapLabels && d.gapLabels.length">（{{ d.gapLabels.join('、') }}）</span>
          </div>
        </div>
        <div v-if="recheckResult && recheckResult.coverage && recheckResult.coverage.length" class="edit-parse ok">
          覆盖检查 {{ recheckResult.coverage.filter(c => c.ok).length }}/{{ recheckResult.coverage.length }} 通过：
          <div v-for="c in recheckResult.coverage" :key="c.directive" class="recheck-finding">
            · {{ c.ok ? '✓' : '✗' }} <span class="mono">{{ c.clauseId }}</span> {{ c.reason }}
            <span v-if="!c.ok && c.remainingLabels && c.remainingLabels.length">（剩余：{{ c.remainingLabels.join('、') }}）</span>
          </div>
        </div>

        <!-- 多 Agent 重评审意见 -->
        <div v-if="recheckResult && recheckResult.findings && recheckResult.findings.length" class="edit-parse bad">
          重评审提出 {{ recheckResult.findings.length }} 条意见（已由 PM 逐条处理）：
          <div v-for="f in recheckResult.findings" :key="f.id" class="recheck-finding">
            · <span class="mono">{{ f.targetDoc }}</span> {{ f.summary }}
            <span v-if="f.minimalFix">（处理：{{ f.minimalFix }}）</span>
          </div>
        </div>

        <!-- 重新讨论过程：参与角色 + 每轮评审 -->
        <div v-if="recheckResult && (recheckResult.rounds || []).length" class="edit-parse ok">
          多 Agent 重新讨论：{{ amendParticipantNames }} · 共
          {{ recheckResult.rounds.length }} 轮 / {{ (recheckResult.findings || []).length }} 条意见
          <details class="mv-details">
            <summary>展开每轮讨论明细</summary>
            <table class="mv-table">
              <thead><tr><th>轮次</th><th>参与角色</th><th>阻塞</th><th>建议</th><th>结论</th></tr></thead>
              <tbody>
                <tr v-for="rd in recheckResult.rounds" :key="rd.round">
                  <td class="mono">R{{ rd.round }}</td>
                  <td>{{ (rd.participants || []).map(p => p.botName).join('、') }}</td>
                  <td>{{ rd.blockingCount || 0 }}</td>
                  <td>{{ rd.advisoryCount || 0 }}</td>
                  <td>{{ rd.outcome === 'approved' ? '通过' : '待修订' }}</td>
                </tr>
              </tbody>
            </table>
          </details>
        </div>

        <!-- 解析预览：守住建图质量 -->
        <div class="edit-parse" :class="srsTemplateOk ? 'ok' : 'bad'">
          编排器解析预览：识别 <b>{{ srsStats.frs }}</b> 个 FR / <b>{{ srsStats.nfrs }}</b> 条 NFR ·
          {{ srsTemplateOk
            ? '模板合规 → 按严格模板建图'
            : '⚠ 未识别到 ### FR-xxx 标记，将退化为逐行要点，任务图会明显变糙' }}
        </div>

        <!-- Diff 双栏 -->
        <div v-if="showDocDiff" class="edit-diff">
          <div><h4>会议共识原稿 v1</h4><pre>{{ docOriginal || '（无）' }}</pre></div>
          <div><h4>当前草稿 v{{ srsVersion }}</h4><pre>{{ meetingDoc || '（无）' }}</pre></div>
        </div>

        <!-- 结构化编辑：逐条 FR 表单，按模板重新汇编 -->
        <div v-if="docEditMode === 'struct'" class="edit-struct">
          <p class="edit-tip">
            逐条修改功能需求：标题（<code>### FR-xxx</code>）与描述（第一条 <code>- </code> 行）是编排器建图依据；
            「共识修订」等其余条目原样保留。新增条目自动编号，模板始终合规。
          </p>
          <div v-for="(it, i) in srsItems" :key="it.id" class="edit-fr">
            <div class="edit-fr-head">
              <span class="mono edit-fr-id">{{ it.id }}</span>
              <input v-model="it.title" class="edit-input" placeholder="需求标题" @input="onStructEdit" />
              <button class="op-btn" @click="removeFr(i)">✕ 删除</button>
            </div>
            <textarea v-model="it.desc" rows="2" class="edit-area"
                      placeholder="功能描述 / 业务规则（编排器解析为 desc）"
                      @input="onStructEdit"></textarea>
            <div class="edit-ac-list">
              <div v-for="(ac, j) in it.acs" :key="j" class="edit-ac-row">
                <span class="mono edit-ac-id">AC-{{ acNo(it.id) }}-{{ j + 1 }}</span>
                <input v-model="it.acs[j]" class="edit-input"
                       placeholder="验收标准（可量化、可核验）" @input="onStructEdit" />
                <button class="op-btn" @click="removeAc(it, j)">✕</button>
              </div>
              <button class="mv-ghost" @click="addAc(it)">＋ 添加验收标准</button>
            </div>
            <div v-if="it.extra && it.extra.length" class="edit-extra">
              <span v-for="(x, j) in it.extra.filter(v => v.trim())" :key="j" class="edit-chip">
                {{ x.replace(/^\s*-\s*/, '') }}
              </span>
            </div>
          </div>
          <p v-if="!srsItems.length" class="empty-tip">
            未识别到 FR 小节。可切「源码模式」补上 <code>### FR-001 标题</code>，或重新召开一次评审会。
          </p>
          <button class="mv-ghost" @click="addFr">＋ 新增一条功能需求</button>
        </div>

        <!-- 源码模式：直接编辑整篇 Markdown -->
        <textarea v-else v-model="docDraft" class="mv-doc edit-source" spellcheck="false"
                  placeholder="（尚未生成需求文档）"></textarea>

        <!-- 人工修订留痕 -->
        <details v-if="revisions.length" class="mv-details edit-revs">
          <summary>人工修订留痕（{{ revisions.length }} 处）· 共识原稿永久保留</summary>
          <table class="mv-table">
            <thead><tr><th>#</th><th>时间</th><th>对象</th><th>修订前</th><th>修订后</th></tr></thead>
            <tbody>
              <tr v-for="r in revisions" :key="r.seq">
                <td class="mono">{{ r.seq }}</td>
                <td class="mono">{{ r.ts }}</td>
                <td>{{ r.target }}</td>
                <td>{{ r.before }}</td>
                <td>{{ r.after }}</td>
              </tr>
            </tbody>
          </table>
        </details>
      </div>

      <!-- ④ 技术文档生成 + 门禁冻结 -->
      <div v-else class="mv-body mv-scroll">
        <div v-if="techGate" class="mv-stats">
          <div class="mv-stat"><strong :class="techGate.writeOk ? 'ok' : 'bad'">{{ techGate.writeOk ? 'PASS' : 'FAIL' }}</strong><span>写入门禁</span></div>
          <div class="mv-stat"><strong :class="techGate.consistency && techGate.consistency.ok ? 'ok' : 'bad'">{{ techGate.consistency && techGate.consistency.ok ? 'PASS' : 'FAIL' }}</strong><span>一致性门禁</span></div>
          <div class="mv-stat"><strong :class="techFrozen ? 'ok' : 'warn'">{{ techFrozen ? '已冻结' : '未冻结' }}</strong><span>SHA-256</span></div>
          <div class="mv-stat"><strong>{{ techDocNames.length }}</strong><span>技术文档</span></div>
        </div>

        <div v-if="!techGenerated" class="mv-panel">
          <h3>④ 技术文档尚未生成</h3>
          <p class="mv-desc">请回到 Step 3 确认需求文档，点击「确认需求文档，生成技术文档」。</p>
          <button class="mv-ghost" @click="meetingTab = 'doc'">← 回到需求文档</button>
        </div>

        <template v-else>
          <div class="mv-panel">
            <h3>技术文档包（{{ techDocNames.length }} 份）</h3>
            <p class="mv-desc">
              基于人工确认的 SRS 派生：proposal → prd → spec → design → tasks / test → evidence。点标签切换查看。
            </p>
            <div class="tech-doc-tabs">
              <button
                v-for="n in techDocNames"
                :key="n"
                class="tech-doc-tab"
                :class="{ active: activeTechDoc === n }"
                @click="activeTechDoc = n"
              >{{ n }}</button>
            </div>
            <pre class="tech-doc-view">{{ techDocs[activeTechDoc] || '（无内容）' }}</pre>
          </div>

          <div v-if="techGate" class="mv-panel">
            <h3>门禁校验与冻结</h3>
            <div v-if="techGate.writeChecks && techGate.writeChecks.length" class="mv-gate-list">
              <div v-for="c in techGate.writeChecks" :key="c.file" class="mv-gate-row">
                <span class="report-badge" :class="c.ok ? 'r-pass' : 'r-fail'">{{ c.ok ? 'PASS' : 'FAIL' }}</span>
                <span class="mono">{{ c.file }}</span>
                <span v-if="c.errors && c.errors.length" class="mv-gate-msg">{{ c.errors.join('；') }}</span>
              </div>
            </div>
            <div v-if="techGate.consistency && techGate.consistency.issues && techGate.consistency.issues.length" class="mv-gate-issues">
              <div v-for="(it, i) in techGate.consistency.issues" :key="i" class="mv-gate-row">
                <span class="report-badge r-fail">[{{ it.code }}]</span>
                <span class="mono">{{ it.file }}</span>
                <span class="mv-gate-msg">{{ it.message }}</span>
              </div>
            </div>
            <div v-if="techGate.consistency && techGate.consistency.warnings && techGate.consistency.warnings.length" class="mv-gate-issues">
              <div v-for="(it, i) in techGate.consistency.warnings" :key="'w' + i" class="mv-gate-row">
                <span class="report-badge r-warn">建议 [{{ it.code }}]</span>
                <span class="mono">{{ it.file }}</span>
                <span class="mv-gate-msg">{{ it.message }}</span>
              </div>
            </div>
            <p v-if="techGate.consistency && techGate.consistency.ok" class="mv-desc ok">{{ techGate.consistency.summary }}</p>
            <p v-if="techGate.manifest" class="mv-desc">
              SHA-256 冻结指纹：{{ techGate.manifest.digestCount }} 份文件，冻结于 {{ techGate.manifest.frozenAt }}
            </p>
          </div>

          <div class="mv-footer">
            <span class="mv-footer-info">{{ techGateOk
              ? '门禁通过且基线已冻结；本次全链路调用 AI：生成 DesignSpec → 逐步编写业务代码与前端，不使用固定模板。'
              : '门禁未通过或基线未冻结，暂不可送入编排器（生成与放行分离）：请先处理上方阻断项并完成人工签批。' }}</span>
            <span class="check">全链路 AI 生成（无模板）</span>
            <button class="mv-primary" :disabled="sending || !techGateOk" @click="sendToOrchestrator">
              {{ sending ? '⏳ 建图中…' : '➜ 送入编排器生成工作流' }}
            </button>
          </div>
        </template>
      </div>

      <!-- 底部动作条（仅 Step 3 需求文档）：重评审或确认生成技术文档 -->
      <div v-if="meetingTab === 'doc'" class="mv-footer">
        <span class="mv-footer-info">{{ meetingFooterText }}</span>
        <button class="op-btn" :disabled="recheckBusy || !meetingData" @click="recheckRevision()">
          {{ recheckBusy ? '重新评审中…' : `🔁 让多 Agent 重新评审（生成 v${srsVersion + 1}）` }}
        </button>
        <button
          class="mv-primary"
          :disabled="techBusy || !meetingData || docDirty || !amendConverged || reviewState === 'pending_recheck'"
          :title="docDirty || reviewState === 'pending_recheck'
            ? '请先保存修订并完成多 Agent 重新评审'
            : (!amendConverged ? '重评审未收敛：补齐缺口或确认删除后再生成' : '')"
          @click="confirmToTechDocs"
        >
          {{ techBusy ? '⏳ 生成中…' : '✓ 确认需求文档，生成技术文档 →' }}
        </button>
      </div>
    </section>
    <!-- ============ 视图 B 结束 ============ -->

    <!-- ==================== 需求输入页（前端直接生成工作流） ==================== -->
    <RequirementPanel
      v-if="showRequirement"
      :online="online"
      @close="showRequirement = false"
      @generate="handleGenerateWorkflow"
    />

    <!-- ==================== 运行历史记录面板（v12 新增） ==================== -->
    <HistoryPanel v-if="historyOpen" @close="historyOpen = false" />

    <!-- ==================== 生成应用效果预览（v12 新增） ==================== -->
    <PreviewPanel v-if="previewOpen" @close="previewOpen = false" />

    <!-- ==================== AI 对话抽屉 ==================== -->
    <transition name="slide">
      <div v-if="chatOpen" class="chat-drawer">
        <ChatPanel
          :messages="chatMessages"
          :busy="chatBusy"
          :online="online"
          @send="sendChat"
          @fix="applyDiagnosisFix"
          @revise="reviseArtifact"
          @close="chatOpen = false"
        />
      </div>
    </transition>

    <!-- ==================== 变更弹窗 ==================== -->
    <div v-if="modal" class="modal-mask" @click.self="closeModal">
      <div class="modal">
        <header class="modal-header">
          <h4>{{ modalTitle }}</h4>
          <button class="icon-btn" @click="closeModal">✕</button>
        </header>

        <div class="modal-body">
          <!-- 添加 / 插入（问题4：粒度支持 任务节点 / 新阶段 / 质量门禁 / 评审节点） -->
          <template v-if="modal === 'insert'">
            <label class="field">
              <span>添加对象</span>
              <select v-model="form.targetKind" @change="onTargetKindChange">
                <option value="task">任务节点</option>
                <option value="gate">质量门禁（test）</option>
                <option value="review">评审节点（review）</option>
                <option value="phase">新阶段（阶段级插入）</option>
              </select>
            </label>

            <!-- 新阶段：阶段名称 + 插在哪个阶段之后 -->
            <template v-if="form.targetKind === 'phase'">
              <label class="field">
                <span>新阶段名称</span>
                <input v-model="form.phaseName" type="text" placeholder="如：数据迁移阶段" />
              </label>
              <label class="field">
                <span>插入位置（插在哪个阶段之后）</span>
                <select v-model="form.phaseAfter">
                  <option value="">追加到最后</option>
                  <option v-for="p in phaseOptions" :key="p" :value="p">{{ p }} 之后</option>
                </select>
              </label>
              <label class="field">
                <span>阶段启动任务名（可选，留空自动命名）</span>
                <input v-model="form.name" type="text" :placeholder="`「${form.phaseName || '新阶段'}」启动与任务分解`" />
              </label>
            </template>

            <!-- 任务 / 门禁 / 评审：名称 + 插入位置 -->
            <template v-else>
              <label class="field">
                <span>任务名称</span>
                <input v-model="form.name" type="text" placeholder="如：补充配置校验" />
              </label>

              <div v-if="form.targetKind === 'task'" class="field-row">
                <label class="field">
                  <span>任务类型</span>
                  <select v-model="form.type">
                    <option v-for="t in taskTypes" :key="t" :value="t">{{ t }}</option>
                  </select>
                </label>
                <label class="field">
                  <span>优先级</span>
                  <select v-model="form.priority">
                    <option value="P0">P0 高</option>
                    <option value="P1">P1 中</option>
                    <option value="P2">P2 低</option>
                  </select>
                </label>
              </div>

              <label class="field">
                <span>插入位置</span>
                <select v-model="form.anchorMode" @change="onAnchorModeChange">
                  <option value="phase">某阶段末尾</option>
                  <option value="after">某任务之后（依赖该任务）</option>
                  <option value="before">某任务之前（该任务改为依赖新任务）</option>
                </select>
              </label>

              <label v-if="form.anchorMode === 'phase'" class="field">
                <span>所属阶段</span>
                <select v-model="form.phase">
                  <option v-for="p in phaseOptions" :key="p" :value="p">{{ p }}</option>
                </select>
              </label>

              <label v-else class="field">
                <span>{{ form.anchorMode === 'before' ? '插到哪个任务之前' : '插到哪个任务之后' }}</span>
                <select v-model="form.anchorTask">
                  <option v-for="t in tasks" :key="t.id" :value="t.id">{{ t.id }} · {{ t.name }}</option>
                </select>
              </label>

              <p class="confirm-hint">
                {{ insertHint }}
              </p>
            </template>
          </template>

          <!-- 重做 / 取消 -->
          <template v-else-if="modal === 'redo' || modal === 'cancel'">
            <p class="confirm-text">
              将对 <strong>{{ selectedTask?.id }} · {{ selectedTask?.name }}</strong>
              {{ modal === 'redo' ? '执行重做，下游闭包会一并回退重新排队。' : '执行取消，其独占下游会一并取消。' }}
            </p>
            <p v-if="modal === 'redo'" class="confirm-hint">
              预计波及 {{ redoClosure.length }} 个下游任务：{{ redoClosure.join('、') || '无' }}
            </p>
          </template>

          <p v-if="modalError" class="modal-error">{{ modalError }}</p>
        </div>

        <footer class="modal-footer">
          <button class="ghost" @click="closeModal">取消</button>
          <button class="primary" :disabled="modalBusy || !modalValid" @click="submitModal">
            {{ modalBusy ? '执行中…' : '确认执行' }}
          </button>
        </footer>
      </div>
    </div>

    <!-- ==================== 方案验证报告（问题5） ==================== -->
    <div v-if="planReport" class="modal-mask" @click.self="planReport = null">
      <div class="modal report-modal">
        <header class="modal-header">
          <h4>方案验证报告（设计评审 / 可行性测试 / 回滚预案）</h4>
          <button class="icon-btn" @click="planReport = null">✕</button>
        </header>
        <div class="modal-body">
          <p class="confirm-text" :class="planReport.passed ? 'report-pass' : 'report-fixed'">
            {{ planReport.summary }}
          </p>
          <div v-for="(check, i) in planReport.checks" :key="'c' + i" class="report-check">
            <span class="report-badge" :class="'r-' + check.result">
              {{ check.result === 'pass' ? '通过' : check.result === 'fixed' ? '已修复' : '提醒' }}
            </span>
            <div>
              <strong>{{ check.role }}：{{ check.check }}</strong>
              <span class="req-reply-source" :class="check.llm_driven ? 'llm' : 'rule'">{{ check.llm_driven ? '真实模型' : '规则兜底' }}</span>
              <p>{{ check.detail }}</p>
            </div>
          </div>
          <div v-if="planReport.auto_fixes?.length" class="report-fixes">
            <strong>自动修复清单（{{ planReport.auto_fixes.length }} 项，已通过 ChangeManager 落图）</strong>
            <p v-for="(fix, i) in planReport.auto_fixes" :key="'f' + i">· {{ fix.detail }}</p>
          </div>
          <div v-if="(planReport.transcript || []).length" class="report-transcript">
            <strong>评审发言（{{ planReport.transcript.length }} 条 ·
              真实模型 {{ planReport.transcript.filter(s => s.llm_driven).length }} 条）</strong>
            <div v-for="(s, i) in planReport.transcript" :key="'t' + i" class="report-speech">
              <div class="report-speech-head">
                <span class="report-speaker">{{ s.speaker_name }}</span>
                <span class="req-reply-source" :class="s.llm_driven ? 'llm' : 'rule'">{{ s.llm_driven ? '真实模型' : '规则兜底' }}</span>
              </div>
              <div class="report-speech-body">{{ s.content }}</div>
            </div>
          </div>
        </div>
        <footer class="modal-footer">
          <button class="primary" @click="planReport = null">知道了</button>
        </footer>
      </div>
    </div>

    <!-- ==================== 人工门禁（审批工作台：7 项证据 + 审计 + 三动作） ==================== -->
    <div v-if="showGates" class="modal-mask gate-mask" @click.self="showGates = false">
      <div class="modal gate-modal gate-wide">
        <header class="modal-header">
          <h4>人工门禁 · 待审批 {{ gates.length }}</h4>
          <button class="icon-btn" @click="showGates = false">✕</button>
        </header>
        <div class="modal-body gate-body">
          <p class="confirm-hint">
            流程在人工门暂停，不会自动通过。请逐项核对下方 7 类证据后再决定：
            <b>同意</b>放行下游；<b>打回</b>回退对应节点重做；<b>终止</b>结束本轮调度并保留已归档产物。
          </p>
          <div v-if="!gates.length" class="empty-tip">当前没有待审批项。</div>
          <div v-for="g in gates" :key="g.id" class="gate-item">
            <div class="gate-item-head">
              <strong>{{ g.id }} · {{ g.name }}</strong>
              <span class="gate-role">{{ g.role || '负责人' }}<template v-if="g.waiting_since"> · 等待自 {{ g.waiting_since }}</template></span>
            </div>
            <p class="gate-dod">完成判据：{{ g.dod || '—' }}</p>
            <ul v-if="g.checklist && g.checklist.length" class="gate-checklist">
              <li v-for="(c, i) in g.checklist" :key="i">{{ c }}</li>
            </ul>

            <div v-if="gatePacketLoading" class="gate-loading">正在汇总审批证据包（生成物 / 需求 / 检查 / 风险 / 审计）…</div>
            <template v-else-if="gatePacket && gatePacket.task_id === g.id">
              <div class="gate-tabs">
                <button :class="{ active: gatePacketTab === 'evidence' }" @click="gatePacketTab = 'evidence'">审批证据（7 项）</button>
                <button :class="{ active: gatePacketTab === 'audit' }" @click="gatePacketTab = 'audit'">节点审计（9 要素）</button>
                <button v-if="gapReport && gapReport.missing" class="gate-refresh" :disabled="gapBusy" @click="fillGaps">
                  🛠 一键补齐缺项（{{ gapReport.missing }}）
                </button>
                <button v-else class="gate-refresh" disabled>✓ 缺项已补齐</button>
              </div>

              <template v-if="gatePacketTab === 'evidence'">
                <!-- 1 生成了什么 -->
                <section class="gp-section">
                  <h5>① 生成了什么</h5>
                  <div v-if="gatePacket.generated && gatePacket.generated.length" class="gp-list">
                    <div v-for="u in gatePacket.generated" :key="u.task_id" class="gp-row">
                      <span class="mono">{{ u.task_id }}</span>
                      <span class="gp-name">{{ u.name }}</span>
                      <span class="gp-meta">{{ u.status }} · 产物 {{ u.artifact_path || u.artifact || '—' }} · 问题 {{ u.issues }}</span>
                    </div>
                  </div>
                  <p v-else class="empty-tip">暂无可展示的上游产物。</p>
                </section>

                <!-- 2 依据哪条需求 -->
                <section class="gp-section">
                  <h5>② 依据哪条需求</h5>
                  <div v-if="gatePacket.requirement_ref && gatePacket.requirement_ref.length" class="gp-list">
                    <div v-for="(r, i) in gatePacket.requirement_ref" :key="i" class="gp-row">
                      <span class="mono gp-id">{{ r.id }}</span>
                      <span class="gp-text">{{ r.text }}</span>
                    </div>
                  </div>
                  <p v-else class="empty-tip">未找到 DesignSpec 验收标准 / SRS 追溯条目。</p>
                </section>

                <!-- 3 自动检查结果 -->
                <section class="gp-section">
                  <h5>③ 自动检查结果</h5>
                  <div v-if="gatePacket.auto_checks && gatePacket.auto_checks.length" class="gp-list">
                    <div v-for="(c, i) in gatePacket.auto_checks" :key="i" class="gp-row">
                      <span class="gp-badge" :class="c.ok ? 'ok' : 'bad'">{{ c.ok ? 'PASS' : 'FAIL' }}</span>
                      <span class="gp-name">{{ c.name }}</span>
                      <span class="gp-meta">{{ c.detail }}（来源 {{ c.source }}）</span>
                    </div>
                  </div>
                  <p v-else class="empty-tip">该门之前尚无自动检查记录（测试节点未执行到）。</p>
                  <div v-if="gatePacket.auto_checks_failures && gatePacket.auto_checks_failures.length" class="gp-fails">
                    <div v-for="(f, i) in gatePacket.auto_checks_failures" :key="i" class="gp-fail-row">
                      [{{ f.level }}] {{ f.task_id }} {{ f.text }}
                    </div>
                  </div>
                </section>

                <!-- 4 模型不确定项 -->
                <section class="gp-section">
                  <h5>④ 模型不确定项</h5>
                  <div v-if="gatePacket.uncertainties && gatePacket.uncertainties.length" class="gp-list">
                    <div v-for="(u, i) in gatePacket.uncertainties" :key="i" class="gp-row">
                      <span class="gp-tag">{{ u.event }}</span>
                      <span class="gp-text">{{ u.detail }}<template v-if="u.task_id">（{{ u.task_id }}）</template></span>
                    </div>
                  </div>
                </section>

                <!-- 5 风险和影响范围 -->
                <section class="gp-section">
                  <h5>⑤ 风险和影响范围</h5>
                  <div class="gp-kv"><b>影响下游：</b>{{ gatePacket.risk_scope?.downstream_count || 0 }} 个任务
                    <span class="mono">{{ (gatePacket.risk_scope?.downstream_affected || []).join('、') || '无' }}</span>
                  </div>
                  <div class="gp-kv"><b>回滚预案：</b>{{ gatePacket.risk_scope?.rollback || '—' }}</div>
                  <div v-if="gatePacket.risk_scope?.risks && gatePacket.risk_scope.risks.length" class="gp-list">
                    <div v-for="(r, i) in gatePacket.risk_scope.risks" :key="i" class="gp-row">
                      <span class="gp-text">{{ typeof r === 'string' ? r : (r.risk || r.text || '') }}</span>
                      <span v-if="typeof r === 'object' && r.mitigation" class="gp-meta">怎么补：{{ r.mitigation }}</span>
                    </div>
                  </div>
                  <p class="gp-note">{{ gatePacket.risk_scope?.risk_note }}</p>
                </section>

                <!-- 6 可以修改哪些内容 -->
                <section class="gp-section">
                  <h5>⑥ 可以修改哪些内容</h5>
                  <div class="gp-list">
                    <div v-for="(e, i) in (gatePacket.editable || [])" :key="i" class="gp-row">
                      <span class="gp-name">{{ e.what }}</span>
                      <span class="gp-meta">{{ e.how }}</span>
                    </div>
                  </div>
                </section>

                <!-- 7 三种动作分别触发什么 -->
                <section class="gp-section">
                  <h5>⑦ 同意 / 打回 / 终止分别会触发什么</h5>
                  <div class="gp-action-row ok"><b>✓ 同意：</b>{{ gatePacket.actions?.approve }}</div>
                  <div class="gp-action-row warn"><b>↩ 打回：</b>{{ gatePacket.actions?.reject }}</div>
                  <div class="gp-action-row bad"><b>⛔ 终止：</b>{{ gatePacket.actions?.terminate }}</div>
                </section>
              </template>

              <!-- 审计 9 要素 -->
              <template v-else>
                <section class="gp-section">
                  <h5>节点审计记录（{{ gatePacket.audit?.task_id || g.id }}）</h5>
                  <div class="audit-grid">
                    <div class="audit-cell"><span>执行 Agent</span><b>{{ gatePacket.audit?.agent_id || '—' }}（{{ gatePacket.audit?.agent_type || '—' }}）</b></div>
                    <div class="audit-cell"><span>模型版本</span><b>{{ gatePacket.audit?.model_version || '—' }}</b></div>
                    <div class="audit-cell wide"><span>输入摘要</span><b>{{ gatePacket.audit?.input_summary || '—' }}</b></div>
                    <div class="audit-cell wide"><span>输出摘要</span><b>{{ gatePacket.audit?.output_summary || '—' }}</b></div>
                    <div class="audit-cell"><span>Token（入/出/总）</span><b>{{ gatePacket.audit?.tokens?.prompt || 0 }} / {{ gatePacket.audit?.tokens?.completion || 0 }} / {{ gatePacket.audit?.tokens?.total || 0 }}</b></div>
                    <div class="audit-cell"><span>耗时</span><b>{{ gatePacket.audit?.duration_ms || 0 }} ms</b></div>
                    <div class="audit-cell"><span>成本（估算）</span><b>¥{{ gatePacket.audit?.cost?.cny ?? 0 }}<small v-if="gatePacket.audit?.cost?.note"> · {{ gatePacket.audit.cost.note }}</small></b></div>
                    <div class="audit-cell"><span>审批人 / 意见</span><b>{{ gatePacket.audit?.approval ? (gatePacket.audit.approval.by + '：' + gatePacket.audit.approval.decision + (gatePacket.audit.approval.comment ? '（' + gatePacket.audit.approval.comment + '）' : '')) : '尚未审批' }}</b></div>
                    <div class="audit-cell wide"><span>工具调用 / 失败原因</span>
                      <b v-if="gatePacket.audit?.tool_calls && gatePacket.audit.tool_calls.length">
                        {{ gatePacket.audit.tool_calls.map(t => `${t.tool}(${t.status}:${t.detail || ''})`).join('；') }}
                      </b><b v-else>—</b>
                      <div v-for="(f, i) in (gatePacket.audit?.failures || [])" :key="i" class="gp-fail-row">{{ f }}</div>
                    </div>
                    <div class="audit-cell"><span>产物版本 / 提交</span><b>{{ gatePacket.audit?.artifact_version?.rel || '—' }} · {{ gatePacket.audit?.artifact_version?.version || '' }} · {{ gatePacket.audit?.artifact_version?.commit || '' }}</b></div>
                    <div class="audit-cell wide"><span>状态变化时间线</span>
                      <div v-for="(t, i) in (gatePacket.audit?.timeline || [])" :key="i" class="audit-tl">
                        <span class="mono">{{ t.at }}</span> · {{ t.status }} · {{ t.note }}
                      </div>
                    </div>
                  </div>
                </section>
              </template>
            </template>

            <div class="gate-approver-row">
              <label>审批人 <input v-model="gateApprover" class="edit-input" placeholder="如：需求负责人" /></label>
            </div>
            <textarea v-model="gateComments[g.id]" rows="2" placeholder="审批意见（打回 / 终止建议填写原因，将写入审计）"></textarea>
            <div class="gate-actions">
              <button class="primary" :disabled="gateBusy" @click="approveGate(g.id)">✓ 同意放行</button>
              <button class="danger" :disabled="gateBusy" @click="rejectGate(g.id)">↩ 打回重做</button>
              <button class="danger-ghost" :disabled="gateBusy" @click="terminateGate(g.id)">⛔ 终止本轮</button>
            </div>
          </div>
        </div>
        <footer class="modal-footer">
          <button class="ghost" @click="showGates = false">关闭</button>
        </footer>
      </div>
    </div>

    <!-- ==================== 可观测性与审计台账（独立弹窗） ==================== -->
    <div v-if="auditOpen" class="modal-mask" @click.self="auditOpen = false">
      <div class="modal audit-modal">
        <header class="modal-header">
          <h4>🔍 可观测性与审计 · 每节点记录</h4>
          <button class="icon-btn" @click="auditOpen = false">✕</button>
        </header>
        <div class="modal-body audit-body">
          <p class="confirm-hint">
            每个节点记录 9 要素：执行 Agent / 模型版本、输入输出摘要、token·耗时·成本、工具调用与失败原因、
            审批人与意见、产物版本与提交、状态变化时间线。
            <b>台账为实时追加（append-only）</b>：节点每次执行、重跑、审批、修复都会往 <code>artifacts/audit/nodes.jsonl</code> 追加新记录，不是写死的固定数据。
          </p>
          <div v-if="auditLlm" class="audit-summary">
            实时台账 {{ auditRecords.length }} 个节点 · 最近更新 {{ auditLatest || '—' }} ·
            真实模型调用 {{ auditLlm.total || 0 }} 次（失败 {{ auditLlm.failed || 0 }}） ·
            token 入 {{ auditLlm.tokens_prompt || 0 }} / 出 {{ auditLlm.tokens_completion || 0 }} ·
            累计成本估算 ¥{{ auditLlm.cost_cny || 0 }}
          </div>
          <div v-if="!auditRecords.length" class="empty-tip">暂无审计记录（调度执行节点后生成）。</div>
          <div v-for="r in auditRecords" :key="r.task_id" class="audit-card" :class="{ open: isAuditOpen(r) }" @click="toggleAudit(r)">
            <div class="audit-card-head">
              <strong>{{ r.task_id }} · {{ r.task_name }}</strong>
              <span class="gp-badge" :class="r.llm_used ? 'info' : ''">{{ r.llm_used ? (r.model_version || '模型') : '确定性/规则' }}</span>
              <span class="gp-meta">{{ r.agent_id }} · {{ r.duration_ms }}ms · {{ r.tokens?.total || 0 }} tok · ¥{{ r.cost?.cny ?? 0 }} · 更新 {{ r.updated_at || '—' }}</span>
            </div>
            <div v-if="isAuditOpen(r)" class="audit-grid">
              <div class="audit-cell"><span>执行 Agent</span><b>{{ r.agent_id }}（{{ r.agent_type }}）</b></div>
              <div class="audit-cell"><span>模型版本</span><b>{{ r.model_version || '—' }}（{{ r.llm_mode || '—' }}）</b></div>
              <div class="audit-cell"><span>Token（入/出/总）</span><b>{{ r.tokens?.prompt || 0 }} / {{ r.tokens?.completion || 0 }} / {{ r.tokens?.total || 0 }}</b></div>
              <div class="audit-cell"><span>耗时 / 成本</span><b>{{ r.duration_ms }} ms · ¥{{ r.cost?.cny ?? 0 }}（估算）</b></div>
              <div class="audit-cell wide"><span>输入摘要</span><b>{{ r.input_summary || '—' }}</b></div>
              <div class="audit-cell wide"><span>输出摘要</span><b>{{ r.output_summary || '—' }}</b></div>
              <div class="audit-cell wide"><span>工具调用 / 失败原因</span><b>{{ (r.tool_calls || []).map(t => `${t.tool}(${t.status}:${t.detail || ''})`).join('；') || '—' }}</b>
                <div v-for="(f, i) in (r.failures || [])" :key="i" class="gp-fail-row">{{ f }}</div>
              </div>
              <div class="audit-cell"><span>审批人 / 意见</span><b>{{ r.approval ? (r.approval.by + '：' + r.approval.decision + ' · ' + r.approval.comment) : '—' }}</b></div>
              <div class="audit-cell"><span>产物版本 / 提交</span><b>{{ r.artifact_version?.rel || '—' }} · {{ r.artifact_version?.version || '' }} · {{ r.artifact_version?.commit || '' }}</b></div>
              <div class="audit-cell wide"><span>状态时间线</span>
                <div v-for="(t, i) in (r.timeline || [])" :key="i" class="audit-tl"><span class="mono">{{ t.at }}</span> · {{ t.status }} · {{ t.note }}</div>
              </div>
            </div>
          </div>
        </div>
        <footer class="modal-footer">
          <button class="ghost" :disabled="auditBusy" @click="auditExpandAll = !auditExpandAll; auditSelected = null">
            {{ auditExpandAll ? '全部收起' : '全部展开' }}
          </button>
          <button class="primary" :disabled="auditBusy" @click="loadAudit">↻ 刷新实时台账</button>
          <button class="ghost" @click="auditOpen = false">关闭</button>
        </footer>
      </div>
    </div>

    <!-- ==================== Benchmark 模型配置 / 过程总评（裁判内嵌在测试节点） ==================== -->
    <BenchmarkPanel v-if="benchOpen" :online="online" @close="benchOpen = false" />

    <TestDashboard v-if="testDashOpen" :tasks="tasks" :fixing="fixingTests" :rerunning="rerunningTests" :healing="healingSelf" :benchmark-status="benchStatus" :self-heal="selfHealReport" @close="testDashOpen = false" @refresh="refreshDash" @fixTests="fixFailedTests" @fixAll="fixAllToGreen" @openBench="openBench" @rerun="rerunTestsWithJudge" @runSelfHeal="runSelfHeal" />

    <!-- ==================== 轻提示 ==================== -->
    <transition name="fade">
      <div v-if="toast" class="toast" :class="toast.type">{{ toast.text }}</div>
    </transition>
    <footer class="live-status-bar" :class="statusTone">
      <span class="status-indicator"></span>
      <strong>{{ liveStatus }}</strong>
      <span class="status-detail">{{ liveStatusDetail }}</span>
      <span class="status-spacer"></span>
      <span>{{ online ? '后端在线' : '后端离线' }}</span>
      <span class="status-divider">·</span>
      <span>第 {{ state.round || 0 }} 轮</span>
      <span class="status-divider">·</span>
      <span>{{ progress.done || 0 }}/{{ progress.total || tasks.length }} 任务</span>
      <span v-if="gates.length" class="status-gates">待审批 {{ gates.length }}</span>
    </footer>
  </div>
</template>

<script>
import TaskListPanel from './components/TaskListPanel.vue'
import ProgressBar from './components/ProgressBar.vue'
import DetailPanel from './components/DetailPanel.vue'
import Canvas from './components/Canvas.vue'
import ChatPanel from './components/ChatPanel.vue'
import RequirementPanel from './components/RequirementPanel.vue'
import HistoryPanel from './components/HistoryPanel.vue'
import PreviewPanel from './components/PreviewPanel.vue'
import VerifyHud from './components/VerifyHud.vue'
import ArtifactPanel from './components/ArtifactPanel.vue'
import TestDashboard from './components/TestDashboard.vue'
import BenchmarkPanel from './components/BenchmarkPanel.vue'
import computePhaseProgress from './progress.js'
import api, { ApiError } from './api.js'

const EVENT_LABEL = {
  task_created: '创建任务',
  task_ready: '任务就绪',
  task_claimed: '智能体认领',
  task_running: '开始执行',
  task_done: '执行完成',
  task_failed: '执行失败',
  task_redone: '重做回退',
  task_cancelled: '任务取消',
  task_relinked: '依赖重联',
  change_applied: '变更生效',
  change_rejected: '变更拒绝',
  agent_registered: '智能体注册',
  requirement_generated: '需求文档生成',
  plan_validated: '方案验证',
  error_routed: '错误路由',
  gate_waiting: '人工门待审批',
  gate_approved: '人工审批通过',
  gate_rejected: '人工驳回',
  gate_terminated: '人工终止本轮',
  benchmark_checkpoint: '到达 Benchmark 测试节点',
  benchmark_config_saved: 'Benchmark API 已配置',
  gaps_filled: '缺项已补齐',
  node_repaired: '节点 AI 修复与回退',
  run_terminated: '本轮已终止',
  fault_injected: '注入测试失败',
  run_finished: '流程收敛'
}

const EVENT_TONE = {
  task_done: 'done',
  task_failed: 'failed',
  task_redone: 'warn',
  task_cancelled: 'muted',
  change_applied: 'info',
  change_rejected: 'failed',
  requirement_generated: 'done',
  plan_validated: 'done',
  error_routed: 'failed',
  gate_waiting: 'warn',
  gate_approved: 'done',
  gate_rejected: 'warn',
  gate_terminated: 'failed',
  benchmark_checkpoint: 'warn',
  benchmark_config_saved: 'done',
  gaps_filled: 'done',
  node_repaired: 'warn',
  run_terminated: 'muted',
  fault_injected: 'warn',
  run_finished: 'done'
}

const TASK_TYPES = ['coding', 'review', 'test', 'doc', 'architect', 'integrate']

export default {
  name: 'App',

  components: { TaskListPanel, ProgressBar, DetailPanel, Canvas, ChatPanel, RequirementPanel, VerifyHud, ArtifactPanel, HistoryPanel, TestDashboard, PreviewPanel, BenchmarkPanel },

  data() {
    return {
      tasks: [],
      canvas: null,
      phases: [],
      progress: {},
      state: {},
      pool: {},
      version: 0,

      online: false,
      // 新版后端 /api/health 会带 meeting / modules.meeting_engine；
      // 旧版后端同样返回 ok:true，但没有 /api/meeting/review，需单独识别。
      meetingApiReady: false,
      // /api/health 返回的 llm 实时状态（模式 / 是否真实可用 / 密钥问题）
      llmHealth: null,
      backendWarning: '',
      selectedTaskId: '',
      activeTab: 'details',
      affected: [],

      /* v11：DesignSpec / 人工门禁 / 错误路由提示 */
      spec: null,
      gates: [],
      showGates: false,
      gateComments: {},
      gateBusy: false,
      routeNotice: null,

      /* v14：人工门审批包 / 缺项补齐 / 审计 / Benchmark 模型 */
      gatePacket: null,
      gatePacketLoading: false,
      gatePacketTab: 'evidence',
      gateApprover: '人工审批',
      gapReport: null,
      gapBusy: false,
      gapFillResult: null,
      nodeRepair: null,
      nodeRepairBusy: false,
      auditOpen: false,
      auditBusy: false,
      auditRecords: [],
      auditLatest: '',
      auditTotal: 0,
      auditExpandAll: true,
      auditLlm: null,
      auditSelected: null,
      benchOpen: false,
      benchStatus: null,
      benchmarkNotice: null,

      events: [],
      activityLogs: [],
      seq: 0,

      chatOpen: false,
      historyOpen: false,
      testDashOpen: false,
      fixingTests: false,
      rerunningTests: false,
      healingSelf: false,
      selfHealReport: null,
      previewOpen: false,
      showRequirement: false,
      chatBusy: false,
      chatMessages: [
        {
          role: 'ai',
          text: '你好，我是编排助手。不确定怎么改时，直接用下面任一方式，我会调用真实模型帮你改：\n' +
            '① 流程出错或测试失败 → 直接说「重做 T-007」「评审没过回退到开发阶段」，我会调用真实模型改任务图；\n' +
            '② 成果想优化 → 点「🎯 优化成果」，告诉我哪里不满意（界面/功能/字段/交互），我出具体方案并重做；\n' +
            '③ 验收合不合适 → 点「✅ 验收成果」，逐条问题可「按此意见修改」；\n' +
            '' +
            '改完点「开始调度」重跑即可。（真实模型未接入时会在回复里标注「规则兜底」。）',
          action: null
        }
      ],

      modal: null,
      modalBusy: false,
      modalError: '',
      form: {},
      taskTypes: TASK_TYPES,

      /** 方案验证报告（问题5：设计评审/可行性测试/回滚预案多智能体） */
      planReport: null,

      /** 方案验证可视化（画布滚动流程）：VerifyHud / Canvas.verify 同源状态
       *  所有进度均来自后端真实评审事件，没有任何定时假扫描动画。 */
      verifyRun: {
        active: false,
        realMode: true,    // 始终为真实后端事件驱动
        progress: 0,       // 真实进度百分比（VerifyHud 优先用）
        stageText: '',     // 当前真实阶段说明
        agentIndex: 0,
        total: 0,
        checkedIds: [],
        currentNode: '',
        liveEdgeIds: [],
        log: []
      },

      /* ===== 主视图切换 + AutoGen 0.2 共识评审会 ===== */
      mainView: (new URLSearchParams(window.location.search).get('view') === 'design')
        ? 'design' : 'workspace',
      meetingTab: ['input', 'review', 'doc', 'techdoc']
        .includes(new URLSearchParams(window.location.search).get('tab'))
        ? new URLSearchParams(window.location.search).get('tab') : 'input',
      meetingSteps: [
        { key: 'input', num: '①', label: '需求输入' },
        { key: 'review', num: '②', label: '评审过程' },
        { key: 'doc', num: '③', label: '需求文档' },
        { key: 'techdoc', num: '④', label: '技术文档' }
      ],
      designForm: {
        title: '运营管理平台',
        points: '用户登录与注册模块\n数据看板与图表展示\n消息通知中心\n权限与角色管理',
        scale: 'standard',
        triageLevel: '',
        maxRound: 0,
        forceAdjudication: false,
        useAutogen: true,
        llmCodegen: true
      },
      meetingBusy: false,
      sending: false,
      meetingError: '',
      meetingData: null,
      stanceFilter: '',
      itemFilter: '',

      /* ===== Step 4 技术文档包 + 门禁 ===== */
      techDocs: {},
      activeTechDoc: '',
      techGate: null,
      techBusy: false,
      techGenerated: false,
      techSourceDoc: '',        // 生成技术文档时的 SRS 快照，用于判断文档是否已过期
      techSrsCheck: null,       // 后端返回的 SRS 结构复核结果
      /* ===== Step 3 人工修订 → 多 Agent 重评审结果 ===== */
      recheckResult: null,      // 修订指令 / 覆盖矩阵 / 讨论轮次
      amendCandidate: '',       // 未收敛时仅预览、不覆盖当前 SRS 的候选稿
      recheckBusy: false,
      amendConverged: true,     // 当前 SRS 是否已收敛（false 时禁止生成技术文档）

      /* ===== ⑤ 共识 SRS 可编辑：原稿 / 草稿 / 修订状态机 ===== */
      docOriginal: '',          // 会议共识原稿，永不改动，随时可还原 / Diff
      srsBaseline: '',          // 最近一次通过的 SRS（人工修订做 Diff 的基准）
      docDraft: '',             // 当前草稿（唯一真值），下载与送入编排器都用它
      lastSavedDoc: '',         // 上一次「保存修订」的文本，用于生成留痕
      srsItems: [],             // 结构化编辑的 FR 条目（由 docDraft 解析）
      docEditMode: 'struct',    // 'struct' 结构化表单 | 'source' 源码自由编辑
      reviewState: 'clean',     // clean 未修改 | pending_recheck 待复评 | rechecked 已复评
      srsVersion: 1,            // 每次保存 +1
      revisions: [],            // 人工修订留痕 { seq, ts, target, before, after }
      recheckHistory: [],       // 一键复评记录
      rechecking: false,
      showDocDiff: false,

      /* ===== ④ 真人裁决：由人逐条接管未闭环分歧 ===== */
      adjudicator: '需求负责人',
      adjudicationOptions: [
        { key: 'accept', label: '采纳异议', desc: '按异议修订提案，本版闭环',
          defaultNote: '按修订建议调整提案，本版闭环' },
        { key: 'reject', label: '驳回异议', desc: '维持修订稿，本版不再讨论',
          defaultNote: '维持修订稿，本版不再讨论' },
        { key: 'defer', label: '挂后续迭代', desc: '转入 backlog，本版不处理',
          defaultNote: '转入 backlog 跟踪，本版不处理' }
      ],
      adjudicationItemsBase: [],   // 待裁决分歧快照（会议原稿，稳定不变）
      adjudicationDraft: {},       // { [id]: { decision, note } } 编辑中
      adjudication: null,          // 已提交的裁决记录
      adjudicationBaseline: null,  // 裁决前的会议字段快照，用于撤销
      docBeforeAdjudication: '',   // 裁决前的 SRS 草稿
      adjudicationBusy: false,

      toast: null,
      lastSig: '',
      pollTimer: null,
      toastTimer: null
    }
  },

  computed: {
    selectedTask() {
      return this.tasks.find((task) => task.id === this.selectedTaskId) || null
    },

    isRunning() {
      return Boolean(this.state?.is_running)
    },

    stopReasonLabel() {
      if (this.isRunning) return ''
      if (!this.state || (!this.state.round && !this.state.stop_reason)) return ''
      const prog = this.state?.progress || {}
      const unfinished = (prog.total || 0) - (prog.done || 0) - (prog.cancelled || 0)
      const reason = this.state?.stop_reason || ''
      if (unfinished <= 0) return reason === 'converged' ? '已全部收敛' : ''
      if (reason === 'deadlock') return '存在无法推进的任务'
      if (reason === 'stopped') return '已暂停'
      return '达到轮次上限（已自动续跑）'   // 后端轮次上限退出时 stop_reason 为空
    },
    liveStatus() {
      if (!this.online) return '后端未连接'
      if (this.verifyRun.active) return '方案验证中'
      if (this.gates.length) return '等待人工审批'
      if (this.isRunning) return '工作流运行中'
      if (this.state?.converged) return '当前项目已完成'
      if (this.progress?.failed) return '存在失败任务'
      return this.tasks.length ? '工作流待机' : '等待工作流任务'
    },
    liveStatusDetail() {
      const running = (this.state.running_now || []).length
      if (this.verifyRun.active) return this.verifyRun.stageText || '正在检查设计、可行性与回滚方案'
      if (this.gates.length) return `${this.gates[0].name} 需要确认`
      if (this.isRunning) return `正在执行 ${running} 个任务`
      if (this.state?.stop_reason) return this.stopReasonLabel
      return this.backendWarning || ''
    },
    statusTone() {
      if (!this.online || this.progress?.failed) return 'status-error'
      if (this.verifyRun.active || this.isRunning) return 'status-running'
      if (this.gates.length) return 'status-waiting'
      return 'status-idle'
    },

    progressPercent() {
      if (this.progress && typeof this.progress.percent === 'number') return this.progress.percent
      if (!this.tasks.length) return 0
      return Math.round(this.tasks.filter((t) => t.status === 'done').length / this.tasks.length * 100)
    },

    /** 阶段进度：本阶段全绿但上游还有未完成任务时，折算为 90%/80%（不虚报完成） */
    phaseStats() {
      return computePhaseProgress(this.tasks).map((p) => ({
        name: p.name,
        total: p.total,
        completed: p.completed,
        progress: p.percentage,
        gated: p.gated,
        hint: p.hint
      }))
    },

    runningTasks() {
      return this.tasks.filter((t) => ['running', 'claimed'].includes(t.status)
        || (t.status === 'review' && !(t.meta && t.meta.gate)))
    },

    poolEntries() {
      return Object.entries(this.pool || {}).map(([id, info]) => {
        const running = Array.isArray(info.running) ? info.running.length : 0
        return {
          id,
          type: info.type || id.split('-')[0],
          busy: running,
          available: info.available !== false
        }
      })
    },

    upstreamTasks() {
      if (!this.selectedTask?.deps) return []
      return this.tasks.filter((task) => this.selectedTask.deps.includes(task.id))
    },

    downstreamTasks() {
      if (!this.selectedTask) return []
      return this.tasks.filter((task) => (task.deps || []).includes(this.selectedTask.id))
    },

    redoClosure() {
      if (!this.selectedTask) return []
      const result = new Set()
      const queue = [this.selectedTask.id]
      while (queue.length) {
        const current = queue.shift()
        this.tasks
          .filter((task) => (task.deps || []).includes(current) && !result.has(task.id))
          .forEach((child) => {
            result.add(child.id)
            queue.push(child.id)
          })
      }
      return Array.from(result)
    },

    phaseOptions() {
      return this.phases.length
        ? this.phases.map((p) => p.name)
        : Array.from(new Set(this.tasks.map((t) => t.phase).filter(Boolean)))
    },

    activityFeed() {
      const fromEvents = this.events.map((event, index) => ({
        key: `e-${event.event_id || event.seq}-${index}`,
        action: EVENT_LABEL[event.event] || event.event,
        taskName: event.task_id
          ? `${event.task_id} · ${this.getTaskName(event.task_id)}`
          : event.event === 'run_finished'
            ? '整轮调度收敛'
            : '—',
        detail: [event.agent ? `agent: ${event.agent}` : '', event.payload?.artifact || '']
          .filter(Boolean)
          .join(' · ') || '—',
        time: this.formatTime(event.ts),
        tone: EVENT_TONE[event.event] || 'info'
      }))
      const fromLocal = this.activityLogs.map((log) => ({ ...log, tone: log.tone || 'info' }))
      return [...fromLocal, ...fromEvents].reverse().slice(0, 120)
    },

    /* ---------------- AutoGen 0.2 共识评审会 ---------------- */
    meetingConsensus() { return (this.meetingData || {}).consensus || {} },
    meetingTranscript() { return (this.meetingData || {}).transcript || [] },
    meetingDisagreements() { return (this.meetingData || {}).disagreements || [] },
    meetingAgenda() { return (this.meetingData || {}).agenda || [] },
    meetingMinutes() { return (this.meetingData || {}).minutes || '' },
    meetingDoc() { return this.docDraft || (this.meetingData || {}).doc || '' },
    meetingPlanReport() { return (this.meetingData || {}).plan_report || null },

    /* ---------------- 4 步流水线：Step 2 评审过程 ---------------- */
    reviewTriage() { return (this.meetingData || {}).triage || null },
    reviewGrounding() { return (this.meetingData || {}).grounding || null },
    projectTitle() {
      return (this.designForm && this.designForm.title) || (this.spec && this.spec.project && this.spec.project.name) || ''
    },
    /** 探底风险结构化展示：拆出 风险/影响/怎么补/可核验，补齐缺失字段并标状态 */
    reviewRiskRows() {
      const g = this.reviewGrounding || {}
      const raw = g.risks || []
      const details = g.riskDetails || []
      return raw.map((item, i) => {
        const text = typeof item === 'string' ? item : (item.risk || item.text || '')
        const d = (typeof item === 'object' && item) ? item : (details[i] || {})
        let risk = d.risk || ''
        let impact = d.impact || ''
        let mitigation = d.mitigation || d.fix || ''
        let verification = d.verification || d.verify || ''
        if (!risk || !impact || !verification) {
          const s = String(text).replace(/^\s*[-*•]?\s*风险\s*\d+\s*[:：]\s*/, '')
          const mImpact = s.match(/影响\s*[:：]\s*([^，;；。]+)/)
          const mVerify = s.match(/可核验\s*[:：]\s*(.+)$/)
          const mFix = s.match(/(?:怎么补|补齐|规避|措施)\s*[:：]\s*([^，;；。]+)/)
          risk = risk || s.split(/[，,;；。]\s*影响\s*[:：]/)[0] || s
          impact = impact || (mImpact ? mImpact[1].trim() : '')
          verification = verification || (mVerify ? mVerify[1].trim() : '')
          mitigation = mitigation || (mFix ? mFix[1].trim() : '')
        }
        const missing = []
        if (!impact) missing.push('影响')
        if (!mitigation) missing.push('怎么补')
        if (!verification) missing.push('可核验')
        return {
          risk, impact, mitigation, verification,
          missing: missing.join('、'),
          filled: Boolean(mitigation) && missing.length === 0
        }
      })
    },
    reviewEvidenceCount() {
      const g = this.reviewGrounding
      return g && g.evidenceItems ? g.evidenceItems.length : 0
    },
    reviewParticipants() {
      const d = this.meetingData || {}
      if (d.participants && d.participants.length) {
        return d.participants.map((p) => ({
          botId: p.botId || p.botName,
          botName: p.botName,
          role: p.role || '',
          modelLabel: p.modelLabel || ''
        }))
      }
      // 旧会议快照兜底：roles → participants
      const roles = (d.meeting && d.meeting.roles) || []
      return roles.map((r) => ({ botId: r.key, botName: r.name, role: r.duty || '', modelLabel: '' }))
    },
    /** 按轮次聚合发言与结构化意见（新旧数据都能渲染） */
    reviewRoundsView() {
      const buckets = {}
      this.meetingTranscript.forEach((s) => {
        const r = s.round == null ? 0 : s.round
        if (!buckets[r]) buckets[r] = { round: r, entries: [], findings: [] }
        buckets[r].entries.push(s)
        ;(s.findings || []).forEach((f) => buckets[r].findings.push(f))
      })
      return Object.values(buckets).sort((a, b) => a.round - b.round)
    },

    /* ---------------- 人工修订重评审：删除确认 / 参与角色 ---------------- */
    /** 本轮未被确认的删除条款（业务取舍，必须显式确认） */
    pendingRemovals() {
      const dirs = (this.recheckResult && this.recheckResult.directives) || []
      return dirs.filter((d) => d.type === 'remove').map((d) => d.clauseId)
    },
    /** 重评审参与角色（用于展示「谁在讨论」） */
    amendParticipantNames() {
      const ps = (this.recheckResult && this.recheckResult.participants) || []
      return ps.map((p) => p.botName).join(' · ') || 'PM Bot'
    },

    /* ---------------- 4 步流水线：Step 4 技术文档 ---------------- */
    techDocNames() { return Object.keys(this.techDocs || {}) },
    techFrozen() { return !!(this.techGate && this.techGate.frozen) },
    /** 放行条件：写入门禁 + 一致性门禁（阻断项清零）+ SHA-256 冻结，三者缺一不可 */
    techGateOk() {
      const g = this.techGate
      return !!(g && g.writeOk && g.consistency && g.consistency.ok && g.frozen)
    },
    /** SRS 在生成技术文档后又发生变化 → 现有技术文档与冻结指纹已过期 */
    techStale() {
      return this.techGenerated && String(this.techSourceDoc || '') !== String(this.meetingDoc || '')
    },

    /* ⑤ SRS 可编辑状态 */
    docDirty() { return this.docDraft !== this.lastSavedDoc },
    hasRevisions() { return this.revisions.length > 0 },
    reviewStateLabel() {
      return {
        clean: '会议共识原稿',
        pending_recheck: '含人工修订 · 待重新评审',
        rechecked: '已重新评审 · 新版本生效',
        amend_blocked: '重评审未收敛 · 需补齐'
      }[this.reviewState] || '会议共识原稿'
    },
    /** 与后端 parse_requirement_doc 同口径的解析预览：守住建图质量 */
    srsStats() {
      const doc = String(this.meetingDoc || '')
      const frs = (doc.match(/^###\s*FR-\d+\s+\S.*$/gm) || []).length
      const nfrs = (doc.match(/^-\s*NFR-\d+\s+\S.*$/gm) || []).length
      return { frs, nfrs, lines: doc.split('\n').length }
    },
    srsTemplateOk() { return this.srsStats.frs > 0 },
    meetingFramework() {
      return (this.meetingData || {}).framework || 'AutoGen 0.2 GroupChat / GroupChatManager'
    },
    meetingRoles() {
      const m = (this.meetingData || {}).meeting
      return (m && m.roles) || []
    },
    stanceOptions() {
      const seen = {}
      this.meetingTranscript.forEach((s) => {
        if (s.stance) seen[s.stance] = s.stance_label || s.stance
      })
      return Object.entries(seen).map(([value, label]) => ({ value, label }))
    },
    filteredTranscript() {
      return this.meetingTranscript.filter((s) =>
        (!this.stanceFilter || s.stance === this.stanceFilter) &&
        (!this.itemFilter || s.item_id === this.itemFilter))
    },
    /* ---------------- ④ 真人裁决 ---------------- */
    adjudicationItems() { return this.adjudicationItemsBase || [] },
    adjudicationDoneCount() {
      return this.adjudicationItems.filter((d) => {
        const a = this.adjudicationDraft[d.id]
        return a && a.decision
      }).length
    },
    adjudicationAllDone() {
      return this.adjudicationItems.length > 0 &&
        this.adjudicationDoneCount === this.adjudicationItems.length
    },
    pendingAdjudicationCount() {
      if (!this.meetingData || this.adjudication) return 0
      return this.adjudicationItems.length
    },
    consensusTone() {
      const m = this.meetingConsensus.method
      if (m === 'human_ruling') return 'human'
      return m === 'chair_ruling' ? 'ruling' : 'unanimous'
    },
    consensusTitle() {
      const m = this.meetingConsensus.method
      if (m === 'human_ruling') return '⚖ 真人裁决 · 分歧已逐条闭环'
      return m === 'chair_ruling'
        ? '⚖ 轮次耗尽 · 主席裁决收敛' : '✓ 分歧清零 · 一致通过'
    },
    consensusRate() {
      const c = this.meetingConsensus
      const total = c.disagreements_total || 0
      if (!total) return this.meetingData ? 100 : 0
      // 主席裁决只是流程兜底，未真正达成一致，仍按复评闭环数计；
      // 真人裁决已逐条给出明确处置，未决清零 → 100%
      if (c.method === 'human_ruling') return 100
      return Math.round(((c.disagreements_resolved || 0) / total) * 100)
    },
    closedDisagreements() {
      const c = this.meetingConsensus
      return c.method === 'human_ruling'
        ? (c.disagreements_human_ruled || 0)
        : (c.disagreements_resolved || 0)
    },
    closedLabel() {
      return this.meetingConsensus.method === 'human_ruling' ? '真人裁决' : '已闭环'
    },
    meetingFooterText() {
      if (!this.meetingData) {
        return '尚未召开会议：先在「需求输入」填写功能点，点击「召开共识评审会」。'
      }
      const c = this.meetingConsensus
      const rev = this.reviewState === 'pending_recheck'
        ? ` · SRS v${this.srsVersion} 含人工修订（待重新评审）`
        : this.reviewState === 'amend_blocked'
          ? ` · SRS v${this.srsVersion} 重评审未收敛`
          : this.reviewState === 'rechecked' ? ` · SRS v${this.srsVersion} 已重评审` : ''
      const method = c.method === 'human_ruling' ? '真人裁决'
        : c.method === 'chair_ruling' ? '主席裁决' : '一致通过'
      const adj = c.method === 'human_ruling'
        ? ` · 已由 ${(c.human_adjudication || {}).by || '真人'} 逐条裁决` : ''
      return `共识已达成（${method}）· ` +
        `${this.meetingAgenda.length} 项议题 · ${this.meetingTranscript.length} 轮发言 · ` +
        `${this.meetingDisagreements.length} 项分歧${rev}${adj}。点右侧按钮把 SRS 送入编排器建图。`
    },

    modalTitle() {
      return {
        insert: '添加到工作流（INSERT）',
        redo: '重做任务（REDO）',
        cancel: '取消任务（CANCEL）'
      }[this.modal] || ''
    },

    /** 问题4：插入位置提示（阶段末尾自动依赖该阶段尾部任务） */
    insertHint() {
      if (this.modal !== 'insert') return ''
      if (this.form.targetKind === 'phase') {
        return this.form.phaseAfter
          ? `将新建阶段「${this.form.phaseName}」并插到「${this.form.phaseAfter}」之后，阶段内先放一个启动任务。`
          : `将新建阶段「${this.form.phaseName}」追加到最后，阶段内先放一个启动任务。`
      }
      const kindLabel = { gate: '质量门禁', review: '评审节点', task: '任务' }[this.form.targetKind] || '任务'
      if (this.form.anchorMode === 'phase') {
        const tails = this.phaseTailIds(this.form.phase)
        return `将把${kindLabel}加到「${this.form.phase}」末尾，自动依赖该阶段的尾部任务：${tails.join('、') || '无（作为阶段起点）'}。`
      }
      const anchor = this.tasks.find((t) => t.id === this.form.anchorTask)
      if (this.form.anchorMode === 'before') {
        return anchor
          ? `将插到 ${anchor.id}（${anchor.name}）之前，且 ${anchor.id} 会改为依赖新任务（依赖重联）。`
          : '请选择锚点任务。'
      }
      return anchor
        ? `将插到 ${anchor.id}（${anchor.name}）之后，新任务依赖它。`
        : '请选择锚点任务。'
    },

    modalValid() {
      if (!this.modal) return false
      if (this.modal === 'insert') {
        if (this.form.targetKind === 'phase') return Boolean(this.form.phaseName?.trim())
        return Boolean(this.form.name?.trim())
      }
      if (this.modal === 'redo' || this.modal === 'cancel') return Boolean(this.selectedTask)
      return true
    }
  },

  mounted() {
    this.boot()
  },

  beforeUnmount() {
    if (this.pollTimer) clearInterval(this.pollTimer)
    if (this.reconnectTimer) clearInterval(this.reconnectTimer)
    if (this.toastTimer) clearTimeout(this.toastTimer)
    if (this._affectedTimer) clearTimeout(this._affectedTimer)
  },

  methods: {
    /* ---------------- 启动与数据加载 ---------------- */
    /** 只探测一次后端健康状态，返回是否在线（供 boot 与自动重连复用）。 */
    async probeHealth({ quiet = false } = {}) {
      try {
        const health = await api.health()
        const wasOnline = this.online
        this._healthMisses = 0
        this.online = Boolean(health.ok)
        this.llmHealth = health.llm || null
        // meeting_engine 是新版 main.py 独有的能力标记；旧版 health 同样返回 ok:true，
        // 但没有这个字段，也没有 /api/meeting/review 路由。
        this.meetingApiReady = Boolean(
          health.modules && health.modules.meeting_engine === true
        )
        if (this.online && !this.meetingApiReady) {
          this.backendWarning =
            '检测到旧版/未装配的后端：/api/health 正常，但缺少会议能力（POST /api/meeting/review）。' +
            '请用新版 main.py / meeting.py / requirement.py / plan_review.py 覆盖后端目录并重启后端进程。'
          if (!quiet && !wasOnline) this.showToast('后端缺少共识评审会接口，请同步新版后端并重启', 'warn')
        } else {
          this.backendWarning = ''
        }
        // 后端已恢复时，清掉上次网络失败留下的评审错误；
        // 否则顶部显示“后端在线”，面板却残留“连不上后端”，用户会误以为仍没连上。
        if (this.meetingError && /连不上后端|后端未响应|未知接口/.test(this.meetingError)) {
          this.meetingError = ''
        }
        return this.online
      } catch {
        // 单次探测失败不等于后端没开：真模型长任务 / 连接排队时可能只是这一次没回。
        // 连续 3 次失败、或执行中（busy）时都不立刻清空任务图与在线状态。
        this._healthMisses = (this._healthMisses || 0) + 1
        const busy = this.sending || this.chatBusy || this.fixingTests || this.rerunningTests ||
          this.isRunning || (this.verifyRun && this.verifyRun.active)
        if (busy || this._healthMisses < 3) {
          if (this.online) {
            this.backendWarning =
              `后端探测暂未响应（第 ${this._healthMisses} 次），后端可能仍在处理真实模型请求；` +
              '已保留当前数据，连续 3 次失败才会判定离线。'
          }
          return this.online
        }
        this.online = false
        this.meetingApiReady = false
        // 后端掉线时把残留「执行中」节点标成暂停，避免界面永远卡在「运行中」转圈
        const stalled = (this.tasks || []).filter(t => ['running', 'claimed'].includes(t.status))
        if (stalled.length) {
          stalled.forEach(t => { t.status = 'paused' })
          if (!quiet) this.showToast(
            `后端已离线：${stalled.length} 个执行中节点已标为「已暂停」，后端恢复后会自动同步真实状态`, 'warn')
        }
        this.backendWarning =
          '连不上后端：/api/health 连续 3 次请求失败。' +
          (this.backendTargetText() ? this.backendTargetText() + '；' : '') +
          '请在后端目录执行 python main.py（默认端口 8000）；' +
          '页面会自动重试，无需手动刷新。'
        return false
      }
    },

    /** 每次启动/重置时清空界面上所有历史进度，避免沿用上一轮状态。 */
    clearUiProgress() {
      this.events = []
      this.activityLogs = []
      this.seq = 0
      this.gates = []
      this.showGates = false
      this.gatePacket = null
      this.gateComments = {}
      this.routeNotice = null
      this.benchmarkNotice = null
      this.gapReport = null
      this.gapFillResult = null
      this.nodeRepair = null
      this.auditOpen = false
      this.auditRecords = []
      this.auditLatest = ''
      this.auditTotal = 0
      this.auditLlm = null
      this.auditSelected = null
      this.testDashOpen = false
      this.selfHealReport = null
      this.previewOpen = false
      this.showRequirement = false
      this.historyOpen = false
      this.planReport = null
      this.affected = []
      this.selectedTaskId = ''
      this.lastSig = ''
      if (this.verifyRun) {
        this.verifyRun.active = false
        this.verifyRun.progress = 0
        this.verifyRun.stageText = ''
      }
      this.chatMessages = [{
        role: 'ai',
        text: '新的一轮已就绪：上一轮的应用预览、测试、审计、审批进度均已清空。请从需求评审或送入编排器开始。',
        action: null
      }]
    },

    async boot() {
      await this.probeHealth()
      if (this.online) this.clearUiProgress()

      if (this.online) {
        try {
          await this.refresh()
          this.showToast('已连接后端：任务图来自 A/C 的实时数据', 'ok')
        } catch (error) {
          // health 已确认在线，仅任务图读取失败不判离线、不清空数据（轮询会重试）
          this.showToast(`已连接后端，但任务图读取稍慢：${error.message}，将自动重试`, 'warn')
        }
      } else {
        this.clearToOffline()
      }

      // 轮询间隔适度放宽：长时间开启页面时，过高频率（原 1.2s/3s）会累积大量
      // HTTP 连接，挤占 /api/run 等长请求的连接资源，导致"送入编排器失败"。
      this.pollTimer = setInterval(this.poll, 2500)
      // 后端可能是晚于页面启动的（用户先开页面、后双击启动.bat），
      // 或中途被重启。定时重探，一旦恢复就自动拉真实数据。
      this.reconnectTimer = setInterval(this.autoReconnect, 5000)
      if (this.online) {
        this.loadBenchStatus()
        this.loadGates()
      }
    },

    /** 每 3 秒探测：后端晚于页面启动或中途重启时，自动在离线/在线间切换。 */
    async autoReconnect() {
      if (this._reconnecting) return
      this._reconnecting = true
      const wasOnline = this.online
      try {
        const ok = await this.probeHealth({ quiet: true })
        if (!wasOnline && ok) {
          // 从断线恢复：拉真实数据
          try {
            await this.refresh()
            this.loadGates()
            this.showToast('后端已恢复：已切回实时数据', 'ok')
          } catch (error) {
            this.showToast(`后端恢复但任务图读取失败：${error.message}`, 'warn')
          }
        } else if (wasOnline && !ok) {
          this.clearToOffline()
          this.showToast('后端连接中断，等待自动重连…', 'warn')
        }
      } finally {
        this._reconnecting = false
      }
    },

    async refresh() {
      const data = await api.getGraph()
      this.applyPayload(data)
      return data
    },

    /** 后端未连接：清空任务图，明确提示启动后端，绝不展示任何假数据。 */
    clearToOffline(error = null) {
      this.tasks = []
      this.canvas = null
      this.phases = []
      this.progress = {}
      this.lastSig = ''
      this.backendWarning = '后端未连接，界面不展示任何演示数据。请启动后端后刷新（启动.ps1 / 启动.bat）。' +
        (error && error.message ? ' 原因：' + error.message : '')
      this.showToast('后端未连接，请启动后端（启动.ps1 / 启动.bat）', 'warn')
    },

    /** 统一吸收 /api/graph 系载荷（含变更接口返回的图） */
    applyPayload(data, { highlight = [], force = false } = {}) {
      if (!data) return

      // 签名只覆盖 id/status/attempts，不包含 test_result 等业务元数据。
      // 重跑后若任务恰好处于相同状态，旧签名会挡住新结果（测试仪表盘一直显示
      // 上一次的通过率）。force=true 用于刷新 / 重置 / 重新建图时强制替换。
      const sig = (data.tasks || [])
        .map((t) => `${t.id}:${t.status}:${t.attempts}`)
        .join('|')

      if (data.tasks && (force || sig !== this.lastSig)) {
        this.tasks = data.tasks
        this.lastSig = sig
      }
      if (data.canvas) this.canvas = data.canvas
      if (data.phases) this.phases = data.phases
      if (data.progress) this.progress = data.progress
      if (data.state) {
        this.state = data.state
        this.pool = data.state.pool || this.pool
      }
      if (typeof data.version === 'number') this.version = data.version
      if (Object.prototype.hasOwnProperty.call(data, 'spec')) this.spec = data.spec
      if (Array.isArray(data.gates)) this.gates = data.gates

      if (this.selectedTaskId && !this.tasks.some((t) => t.id === this.selectedTaskId)) {
        this.selectedTaskId = ''
      }
      // 首次加载自动选中第一个任务，右侧详情面板不至于空白
      if (!this.selectedTaskId && this.tasks.length) {
        this.selectedTaskId = this.tasks[0].id
      }

      if (highlight.length) {
        this.affected = highlight
        clearTimeout(this._affectedTimer)
        this._affectedTimer = setTimeout(() => { this.affected = [] }, 6000)
      }
    },

    async poll() {
      if (!this.online) return
      const wasRunning = this.isRunning
      // 缺项诊断：首次进入与每 10 秒最多刷新一次（补齐/评审后状态可自动同步）
      if (!this.gapReport || Date.now() - (this._gapLoadedAt || 0) > 10000) this.loadGaps()
      // Benchmark 模型状态：首次进入就拉取，避免测试面板误显示「未配置」
      if (!this.benchStatus) this.loadBenchStatus()
      try {
        const events = await api.getEvents(this.seq)
        if (events.events?.length) {
          this.events = [...this.events, ...events.events].slice(-400)
          this.handleRouteEvents(events.events)
          this.handleBenchmarkEvents(events.events)
          if (events.events.some(e => e.event === 'gate_waiting')) {
            // 到达人工审核门时自动弹出 7 项证据审批包，避免用户误以为流程卡住
            this.openGates()
            this.showToast('已到达人工审核门，请核对证据后同意 / 打回 / 终止', 'warn')
          } else if (events.events.some(e => ['gate_approved', 'gate_rejected', 'gate_terminated'].includes(e.event))) {
            this.loadGates()
          }
        }
        if (typeof events.seq === 'number') this.seq = Math.max(this.seq, events.seq)

        if (wasRunning) {
          const data = await api.getGraph()
          this.applyPayload(data)
          this.checkSchedulerStopped(wasRunning)
        }
      } catch {
        /* 轮询失败静默，下一次再试 */
      }
    },

    /* 测试仪表盘 / 历史面板刷新：强制拉一次最新任务图 */
    async refreshDash() {
      try {
        const data = await api.getGraph()
        this.applyPayload(data, { force: true })
      } catch {
        /* 静默 */
      }
    },

    /** 测试环节「重跑测试 + Benchmark 裁判」：真跑 unittest 后由内嵌裁判模型打分 */
    async rerunTestsWithJudge() {
      if (this.rerunningTests) return
      if (!this.online) {
        this.showToast('后端未连接，无法重跑测试', 'warn')
        return
      }
      this.rerunningTests = true
      try {
        const data = await api.rerunTests()
        this.applyPayload(data, { highlight: [] })
        const rows = data.rerun || []
        const total = rows.reduce((s, r) => s + (r.total || 0), 0)
        const passed = rows.reduce((s, r) => s + (r.passed || 0), 0)
        const judged = rows.filter(r => r.benchmark && r.benchmark.ok).length
        this.showToast(`测试已真实重跑：${passed}/${total} 通过 · Benchmark 裁判 ${judged}/${rows.length} 个节点出分`, 'ok')
      } catch (error) {
        this.showToast(`重跑测试失败：${error.message}`, 'error')
      } finally {
        this.rerunningTests = false
      }
    },

    /** 测试面板「让 AI 修」：真模型诊断失败 → 排入重做，并把诊断写进助手对话 */
    async fixFailedTests(failures) {
      if (this.fixingTests) return
      if (!this.online) {
        this.showToast('后端未连接，无法修复失败用例', 'warn')
        return
      }
      this.fixingTests = true
      try {
        const data = await api.fixTests(failures || null, '')
        this.applyPayload(data, { highlight: data.affected || [] })
        const ds = data.diagnoses || []
        const lines = (ds || []).map(d =>
          `· ${d.test || '用例'}：${d.root_cause || ''}\n  改法：${d.fix || ''}`).join('\n')
        this.chatMessages.push({
          role: 'ai',
          text: (data.reply || '') + (lines ? '\n\n诊断明细：\n' + lines : ''),
          action: data.action || 'FAILURE_FIX',
          model_used: data.model_used,
          duration_ms: data.duration_ms,
          changes: data.changes || [],
          affected: data.affected || [],
          time: this.now()
        })
        this.chatOpen = true
        if (data.ok) {
          this.showToast(`已诊断 ${ds.length} 条失败，排入 ${(data.affected || []).length} 个任务重做；点「开始调度」验证`, 'ok')
        } else {
          this.showToast(data.reply || '修复计划未生成', 'warn')
        }
      } catch (error) {
        this.showToast(`修复失败：${error.message}`, 'error')
      } finally {
        this.fixingTests = false
      }
    },

    /** 测试面板「修到全绿」：逐条核销闭环（失败入台账→只返工未关闭项→真实测试销项） */
    async fixAllToGreen() {
      if (this.fixingTests) return
      if (!this.online) {
        this.showToast('后端未连接，无法执行修复闭环', 'warn')
        return
      }
      this.fixingTests = true
      try {
        const data = await api.fixAndVerify(3, '', 'ledger')
        this.applyPayload(data, { highlight: [] })
        const lines = (data.timeline || []).map(r => {
          let s = `第 ${r.iteration} 轮：诊断 ${r.diagnosed} 条，失败 ${r.before} → ${r.after}`
          if (typeof r.rework_count === 'number') {
            s += `；逐条返工 ${r.rework_count} 条（整包会返工 ${r.bulk_failure_count} 条）`
          }
          const co = r.closeout || []
          if (co.length) {
            s += '\n  逐条核销：' + co.map(c =>
              `${c.id} ${c.test || ''}→${c.status === 'closed' ? '✅关闭' : '↺未解决'}`).join('；')
          }
          if (r.regressed_ids && r.regressed_ids.length) {
            s += `\n  ⚠ 新增回归 ${r.regressed_ids.length} 条：${r.regressed_ids.join('、')}`
          }
          return s
        }).join('\n')
        const st = data.findings_stats || data.ledger_stats
        const ledgerLine = st ? `\n台账核销率 ${st.close_rate}%（关闭 ${st.closed_count}/${st.total}，待返工 ${st.open_count}，回归 ${st.regressed_count}）` : ''
        this.chatMessages.push({
          role: 'ai',
          text: (data.reply || '') + ledgerLine + (lines ? '\n\n逐条核销轨迹：\n' + lines : ''),
          action: data.action || 'FAILURE_FIX_VERIFY_LEDGER',
          model_used: data.model_used,
          all_green: data.all_green,
          tests: data.tests || [],
          time: this.now()
        })
        this.chatOpen = true
        if (data.all_green) {
          const nclear = (data.state_cleanup?.cleared || []).length
          this.showToast('✅ 逐条核销完成，全部测试通过' + (nclear ? `；已清除 ${nclear} 个节点的回退标记` : ''), 'ok')
        } else {
          this.showToast(`已核销 ${data.iterations || 0} 轮，仍有 ${data.remaining_failures || 0} 条失败`, 'warn')
        }
        await this.refreshDash()
      } catch (error) {
        this.showToast(`修复闭环失败：${error.message}`, 'error')
      } finally {
        this.fixingTests = false
      }
    },

    /** 成果优化：用户用大白话描述想优化什么 → 真模型出方案 → 排入重做 */
    async optimizeResult(want) {
      if (!want || this.chatBusy) return
      if (!this.online) {
        this.chatMessages.push({ role: 'ai', text: '当前离线，优化成果需要后端连接。', action: 'UNKNOWN' })
        return
      }
      this.chatBusy = true
      try {
        const data = await api.optimizeArtifact(want)
        this.applyPayload(data, { highlight: data.affected || [] })
        this.chatMessages.push({
          role: 'ai',
          text: data.reply || '（后端未返回优化方案）',
          action: data.action || 'ARTIFACT_OPTIMIZE',
          model_used: data.model_used,
          duration_ms: data.duration_ms,
          changes: data.changes || [],
          affected: data.affected || [],
          time: this.now()
        })
        if (data.ok) {
          this.showToast(`优化方案已排入 ${(data.affected || []).length} 个任务；点「开始调度」生成新版成果`, 'ok')
        } else {
          this.showToast(data.reply || '未生成优化方案', 'warn')
        }
      } catch (error) {
        this.chatMessages.push({ role: 'ai', text: `优化失败：${error.message}`, action: 'UNKNOWN' })
      } finally {
        this.chatBusy = false
      }
    },

    /** 测试面板「让 AI 修」：真模型诊断失败 → 排入重做，并把诊断写进助手对话 */
    /** 测试面板「修到全绿」：逐条核销闭环（失败入台账→只返工未关闭项→真实测试销项） */
    /** 调度停止看门狗：运行→停止的瞬间检查，未跑完则自动续跑 / 提示 */
    checkSchedulerStopped(wasRunning) {
      if (!wasRunning || this.isRunning) return
      const reason = this.state?.stop_reason || ''
      const prog = this.state?.progress || {}
      const unfinished = (prog.total || 0) - (prog.done || 0) - (prog.cancelled || 0)
      if (unfinished <= 0) return
      if (reason === 'stopped') return          // 用户手动暂停，不干预
      if (reason === 'deadlock') {              // 上游取消导致下游永远待处理
        this.showToast('有任务无法推进（上游被取消，下游永远待处理），建议「重置」后重新生成工作流', 'error')
        return
      }
      // 其余情况（后端默认 500 轮烧完退出时 stop_reason 为空）→ 自动续跑，
      // 否则 round 计数不清零，再点「开始调度」也不会动，界面永久卡住
      const next = (this.state.round || 0) + 1000000
      api.startScheduler({ maxRounds: next })
        .then(() => {
          this.showToast(`调度达到轮次上限自动暂停，已续跑剩余 ${unfinished} 个任务`, 'warn')
          this.pushLocalLog(null, '调度续跑', `轮次上限提升至 ${next}，继续调度剩余任务`)
        })
        .catch(() => {})
    },

    /* ---------------- 调度控制 ---------------- */
    async toggleRun() {
      if (!this.online) return this.showToast('后端未连接，无法调度', 'warn')
      try {
        if (this.isRunning) {
          await api.stopScheduler()
          this.showToast('调度已暂停', 'info')
        } else {
          // maxRounds 传极大值：后端默认只跑 500 轮，任务多或机器慢时会烧完轮次
          // 导致调度假死（round 计数不重置，再点开始也不动）
          await api.startScheduler({ sync: false, maxRounds: 1000000 })
          this.showToast('调度已启动，状态每 1.2s 刷新', 'ok')
        }
        await this.refresh()
      } catch (error) {
        this.showToast(error.message, 'error')
      }
    },

    async resetRun() {
      if (!this.online) return this.showToast('后端未连接，无法重置', 'warn')
      try {
        const data = await api.reset()
        this.clearUiProgress()
        this.spec = null
        this.applyPayload(data, { force: true })
        this.showToast('已重置：预览、测试、审计、审批进度全部清空', 'info')
      } catch (error) {
        this.showToast(error.message, 'error')
      }
    },

    /* ---------------- v11：人工门禁 / DesignSpec / 错误路由 ---------------- */
    selectTaskById(taskId) {
      if (!taskId) return
      if (this.tasks.some(t => t.id === taskId)) {
        this.selectedTaskId = taskId
        this.activeTab = 'details'
      }
    },

    handleRouteEvents(list) {
      const routed = (list || []).filter(e => e.event === 'error_routed')
      if (!routed.length) return
      const e = routed[routed.length - 1]
      const p = e.payload || {}
      this.routeNotice = { ...p, at: e.ts || Date.now() }
      if (p.to) {
        this.affected = [p.to]
        clearTimeout(this._affectedTimer)
        this._affectedTimer = setTimeout(() => { this.affected = [] }, 8000)
      }
      this.showToast(
        `错误路由：${p.from || '?'} → ${p.to || '?'}（${p.level || 'E?'} ${p.level_label || ''}）`,
        'warn'
      )
    },

    handleBenchmarkEvents(list) {
      const hit = (list || []).filter(e => e.event === 'benchmark_checkpoint')
      if (hit.length) {
        const e = hit[hit.length - 1]
        const p = e.payload || {}
        this.benchmarkNotice = {
          message: p.message || '请创建并提供 Benchmark 模型 API（base_url / api_key / model）',
          at: e.ts || Date.now()
        }
        this.loadBenchStatus()
      }
      if ((list || []).some(e => e.event === 'benchmark_config_saved' || e.event === 'benchmark_evaluated')) {
        this.loadBenchStatus()
      }
    },

    async loadGates() {
      if (!this.online) return
      try {
        const data = await api.getGates()
        this.gates = (data.pending || []).filter(g => g.status === 'review')
      } catch {
        /* 轮询失败静默 */
      }
    },

    async openGates() {
      await this.loadGates()
      this.showGates = true
      this.gatePacket = null
      this.gatePacketTab = 'evidence'
      if (this.gates.length) {
        this.gateApprover = this.gateApprover || '人工审批'
        await this.loadGatePacket(this.gates[0].id)
      }
    },

    async loadGatePacket(id) {
      if (!id) return
      this.gatePacketLoading = true
      try {
        const data = await api.getGatePacket(id)
        if (data && data.ok) this.gatePacket = data
      } catch (e) {
        this.showToast(`读取审批证据包失败：${e.message}`, 'warn')
      } finally {
        this.gatePacketLoading = false
      }
    },

    async approveGate(id) {
      if (this.gateBusy) return
      this.gateBusy = true
      try {
        const data = await api.decideGate(id, 'approve', this.gateComments[id] || '', this.gateApprover || '人工审批')
        this.applyPayload(data)
        await this.loadGates()
        this.showToast(`已通过 ${id}，调度器放行下游`, 'ok')
        if (this.gates.length) await this.loadGatePacket(this.gates[0].id)
        else this.showGates = false
      } catch (e) {
        this.showToast(`审批失败：${e.message}`, 'error')
      } finally {
        this.gateBusy = false
      }
    },

    async rejectGate(id) {
      if (this.gateBusy) return
      const comment = (this.gateComments[id] || '').trim() || '人工驳回：请修改后重试'
      this.gateBusy = true
      try {
        const data = await api.decideGate(id, 'reject', comment, this.gateApprover || '人工审批')
        this.applyPayload(data)
        await this.loadGates()
        this.showToast(`已打回 ${id}，已回退到对应节点重做`, 'warn')
        if (this.gates.length) await this.loadGatePacket(this.gates[0].id)
        else this.showGates = false
      } catch (e) {
        this.showToast(`打回失败：${e.message}`, 'error')
      } finally {
        this.gateBusy = false
      }
    },

    async terminateGate(id) {
      if (this.gateBusy) return
      const comment = (this.gateComments[id] || '').trim() || '人工终止：结束本轮调度，保留已归档产物'
      this.gateBusy = true
      try {
        const data = await api.decideGate(id, 'terminate', comment, this.gateApprover || '人工审批')
        this.applyPayload(data)
        await this.loadGates()
        this.showToast(`已终止 ${id} 本轮调度，已归档产物保留`, 'error')
        this.showGates = false
      } catch (e) {
        this.showToast(`终止失败：${e.message}`, 'error')
      } finally {
        this.gateBusy = false
      }
    },

    /* ---------------- 缺项诊断 / 一键补齐 ---------------- */
    async loadGaps() {
      if (!this.online) return
      try {
        const data = await api.getGaps()
        if (data && data.ok) {
          this.gapReport = data
          this._gapLoadedAt = Date.now()
        }
      } catch {
        /* 静默：缺项诊断失败不阻断评审 */
      }
    },

    async fillGaps() {
      if (this.gapBusy) return
      this.gapBusy = true
      this.gapFillResult = null
      try {
        const data = await api.fillGaps({
          title: this.designForm?.title || this.projectTitle || '',
          change_id: (this.meetingData || {}).change_id || ''
        })
        if (data && data.ok) {
          this.gapFillResult = data
          this.gapReport = data.report || this.gapReport
          this._gapLoadedAt = Date.now()
          const left = (data.report && data.report.missing) || 0
          const ev = data.llm || {}
          const extra = ev.items_ai
            ? `（${ev.model || '真实模型'} 生成 ${ev.items_ai} 项 · 调用 ${ev.ok_calls} 次 · ${(ev.elapsed_ms / 1000).toFixed(1)}s）`
            : ev.ok_calls
              ? `（${ev.model || '真实模型'} AI 复核无缺项 · 调用 ${ev.ok_calls} 次 · ${(ev.elapsed_ms / 1000).toFixed(1)}s）`
              : '（本轮未成功调用真实模型，按规则模板兜底）'
          this.showToast(
            left > 0 ? `${data.message}${extra}（仍有 ${left} 项待人工确认）` : (data.message || '缺项已全部补齐并落盘') + extra,
            left > 0 ? 'warn' : 'ok'
          )
          // 滚到补齐结果处，避免「点了没反应」的观感
          this.$nextTick(() => {
            try {
              const el = document.querySelector('.gap-filled-msg')
              if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
            } catch { /* ignore */ }
          })
        } else {
          this.showToast('补齐未执行：' + ((data && data.error) || '后端未返回结果'), 'error')
        }
      } catch (e) {
        this.showToast(`补齐失败：${e.message}`, 'error')
      } finally {
        this.gapBusy = false
      }
    },

    /** 调度图逐节点「让 AI 修」：真实模型诊断 + 明确回退到哪个节点 */
    async repairNode(taskId) {
      if (this.nodeRepairBusy || !this.online) return
      this.nodeRepairBusy = true
      try {
        const data = await api.nodeRepair(taskId)
        if (!data || !data.ok) throw new Error((data && data.error) || '修复计划未生成')
        this.nodeRepair = data
        this.applyPayload(data, { highlight: data.affected || [] })
        this.chatMessages.push({
          role: 'ai',
          text: `【单节点修复】${data.root_cause}\n改法：${data.fix}\n${data.rollback_note}`,
          action: 'NODE_REPAIR',
          model_used: data.model_used,
          duration_ms: data.duration_ms,
          affected: data.affected || [],
          time: this.now()
        })
        this.showToast(data.rollback_note, 'ok')
      } catch (e) {
        this.showToast(`节点修复失败：${e.message}`, 'error')
      } finally {
        this.nodeRepairBusy = false
      }
    },

    /* ---------------- 可观测性审计 / Benchmark 模型 ---------------- */
    isAuditOpen(r) {
      return this.auditExpandAll || this.auditSelected === r.task_id
    },
    toggleAudit(r) {
      if (this.auditExpandAll) return
      this.auditSelected = this.auditSelected === r.task_id ? null : r.task_id
    },
    async openTest() {
      this.testDashOpen = true
      await Promise.all([this.loadBenchStatus(), this.loadSelfHeal()])
    },

    async loadSelfHeal() {
      try {
        const data = await api.selfHealStatus()
        this.selfHealReport = { enabled: data.enabled, records: data.records || [], latest: data.latest || null }
      } catch { /* 静默 */ }
    },

    /** 手动触发 AI 自修复：把当前真实报错回传模型，改源码并复测到通过 */
    async runSelfHeal() {
      if (this.healingSelf) return
      this.healingSelf = true
      this.showToast('AI 正在读取真实报错并修复源码，请稍候…', 'info')
      try {
        const data = await api.runSelfHeal()
        this.applyPayload(data, { force: true })
        await this.loadSelfHeal()
        if (data.ok) {
          this.showToast(`AI 自修复完成：${data.rounds} 轮后复测 ${data.result ? data.result.passed + '/' + data.result.total + ' 通过' : '通过'}`, 'ok')
        } else {
          this.showToast(`AI 自修复未通过：${data.reason || '请查看修复台账'}`, 'warn')
        }
      } catch (error) {
        this.showToast(`AI 自修复失败：${error.message}`, 'error')
      } finally {
        this.healingSelf = false
      }
    },

    async openAudit() {
      this.auditOpen = true
      this.auditSelected = null
      await this.loadAudit()
    },

    async loadAudit() {
      this.auditBusy = true
      try {
        const data = await api.getAudit(200)
        if (data && data.ok) {
          this.auditRecords = data.records || []
          this.auditLlm = data.llm || null
          this.auditLatest = data.latest_at || ''
          this.auditTotal = data.total || this.auditRecords.length
          if (data.benchmark && data.benchmark.awaiting_api) {
            this.benchStatus = data.benchmark
          }
        }
      } catch (e) {
        this.showToast(`读取审计台账失败：${e.message}`, 'warn')
      } finally {
        this.auditBusy = false
      }
    },

    async openBench() {
      this.benchOpen = true
      await this.loadBenchStatus()
    },

    async loadBenchStatus() {
      try {
        const st = await api.benchmarkStatus()
        this.benchStatus = st
        if (st && st.awaiting_api) {
          // 仅在 Benchmark 检查点已触发时展示顶部提示，避免无谓打扰
          if (this.benchmarkNotice) {
            this.benchmarkNotice = { message: st.checkpoint_message || this.benchmarkNotice.message }
          }
        } else if (st && st.ready) {
          this.benchmarkNotice = null
        }
      } catch {
        /* 静默 */
      }
    },

    /* ---------------- 需求输入页：多智能体生成需求文档 → 工作流 ---------------- */
    async handleGenerateWorkflow({ workitems, requirementDoc, autoStart, summary }) {
      if (!this.online) {
        this.showToast('后端未连接：请先启动 backend（python main.py）', 'warn')
        return
      }
      try {
        // 问题2/6：优先走「需求文档」链路 —— 编排器按统一模板读取文档 → 建图；
        // 问题5：建图后自动跑方案验证（设计评审/可行性测试/回滚预案）。
        const data = requirementDoc
          ? await api.runFromDoc(requirementDoc, {
              autoStart: false,
              codegenMode: 'llm'
            })
          : await api.run(workitems, {
              autoStart: false,
              codegenMode: 'llm'
            })
        this.clearUiProgress()
        this.applyPayload(data, { force: true })
        if (data.plan_report) {
          // 建图后的自动方案验证：报告来自后端真实评审，直接展示（不再播放假扫描动画）
          this.planReport = data.plan_report
        }
        if (autoStart) {
          await api.startScheduler({ maxRounds: 1000000 })
        }
        this.showRequirement = false
        this.pushLocalLog(null, '需求文档生成工作流',
          `编排器按统一模板读取需求文档并重建任务图：${summary}` +
          (data.plan_report ? `；方案验证：${data.plan_report.summary}` : '') +
          (autoStart ? '，已自动开始调度' : '，点「开始调度」即可执行'))
        this.showToast(`工作流已生成：${summary}` +
          (data.plan_report ? `（${data.plan_report.summary}）` : ''), 'ok')
      } catch (error) {
        this.showToast(`生成失败：${error.message}`, 'error')
      }
    },

    /** 方案验证：手动触发（真实进度驱动）
     *  点击后向后端提交真实评审请求；后端在每一次真实评审动作（规则检查、
     *  AutoGen 评审会、真模型逐条点评）发生时推送 plan_verify_progress 事件，
     *  前端轮询这些事件，逐条把真实过程显示到 HUD。日志里每一条都对应一次
     *  已真实发生的后端评审动作，不再是固定 85ms 的假扫描动画。 */
    async validatePlan() {
      if (this.verifyRun.active) return
      if (!this.online) {
        this.showToast('后端未连接，方案验证需要真实评审会与模型，请先启动后端', 'warn')
        return
      }
      const run = this.verifyRun
      run.active = true
      run.realMode = true
      run.progress = 0
      run.stageText = '提交真实评审请求'
      run.agentIndex = 0
      run.checkedIds = []
      run.currentNode = ''
      run.liveEdgeIds = []
      run.log = []
      this.verifyLog('info', '已提交真实方案验证请求，等待后端评审事件…')

      // 轮询真实评审事件（用独立 seq，避免干扰主 poll）
      let localSeq = this.seq || 0
      let pumpStop = false
      const pump = async () => {
        while (!pumpStop) {
          try {
            const ev = await api.getEvents(localSeq, 300)
            const list = ev.events || []
            if (list.length) localSeq = Math.max(localSeq, ev.seq || localSeq)
            for (const e of list) {
              if (e.event === 'plan_verify_progress') this.applyVerifyProgress(e.payload || {})
            }
          } catch (e) { /* 单次失败不影响后续轮询 */ }
          await this.verifySleep(500)
        }
      }
      const pumpPromise = pump()

      try {
        const data = await api.validatePlan()
        // 请求返回后再多拉一轮，确保收齐 done 事件
        try {
          const ev = await api.getEvents(localSeq, 300)
          for (const e of (ev.events || [])) {
            if (e.event === 'plan_verify_progress') this.applyVerifyProgress(e.payload || {})
          }
        } catch (e) { /* 忽略 */ }
        if (!data || data.__error) {
          throw (data && data.__error) || new Error('后端未返回方案验证结果')
        }
        this.applyPayload(data, { highlight: data.affected || [] })
        if (data.plan_report) {
          this.planReport = data.plan_report
          this.pushLocalLog(null, '方案验证（真实评审）', data.plan_report.summary +
            (data.plan_report.detail_source ? `｜点评来源：${data.plan_report.detail_source}` : ''))
        }
      } catch (error) {
        this.showToast(`方案验证失败：${error.message}`, 'error')
      } finally {
        pumpStop = true
        await pumpPromise
        run.active = false
        run.currentNode = ''
        run.liveEdgeIds = []
      }
    },

    /** 处理一条真实的后端评审进度事件，更新 HUD（每条都对应真实动作） */
    applyVerifyProgress(p) {
      const run = this.verifyRun
      const stage = p.stage
      if (stage === 'check') {
        const totalChecks = p.total_checks || 6
        run.progress = Math.round(((p.index || 0) / (totalChecks + 2)) * 100)
        run.stageText = `${p.role} · 真实检查 ${p.index}/${totalChecks}`
        run.agentIndex = (p.role || '').includes('设计') ? 0 : (p.role || '').includes('可行') ? 1 : 2
        const tone = p.result === 'pass' ? 'ok' : (p.result === 'fixed' || p.result === 'warn' ? 'warn' : 'info')
        this.verifyLog(tone, `${p.role} › ${p.check}：${p.detail}`)
      } else if (stage === 'meeting_start') {
        run.progress = 78
        run.stageText = '真实评审会进行中（AutoGen 多智能体 · 真模型发言限 3 轮控时，约 30 秒内收敛）'
        run.agentIndex = 2
        this.verifyLog('info', `🎙 召开真实评审会：${p.title || ''}`)
      } else if (stage === 'meeting_done') {
        run.progress = 88
        run.stageText = '评审会已收敛'
        this.verifyLog('ok', `评审会收敛（${p.framework || 'AutoGen'}）：${p.speeches || 0} 条发言`)
      } else if (stage === 'llm_done') {
        run.progress = 96
        run.stageText = '真模型逐条点评'
        const n = (p.summaries || []).filter(s => s.llm_driven).length
        this.verifyLog(p.llm_driven ? 'ok' : 'warn',
          `真模型逐条点评完成：${p.detail_source || '规则兜底'}（${n}/${(p.summaries || []).length} 条由模型改写）`)
        // 画布高亮：随真实点评推进，点亮前若干节点作视觉映射（注明真实进度）
        run.checkedIds = this.tasks.slice(0, Math.min(this.tasks.length, n)).map(t => t.id)
      } else if (stage === 'done') {
        run.progress = 100
        run.stageText = '验证完成'
        this.verifyLog('ok', `验证结束：${p.summary || ''}`)
      }
    },

    /* ---------------- 方案验证：画布滚动可视化 ---------------- */
    verifySleep(ms) {
      return new Promise((resolve) => setTimeout(resolve, ms))
    },

    verifyLog(tone, text) {
      const log = this.verifyRun.log
      log.push({ tone, text })
      if (log.length > 80) log.splice(0, log.length - 80)
    },


    /* ---------------- 交互 ---------------- */
    handleSelectTask(task) {
      this.selectedTaskId = task.id
    },

    /** 任务列表「＋」入口 → 打开添加弹窗（问题3/4） */
    handleAddRequest(preset = {}) {
      this.openModal('insert', preset)
    },

    handleCanvasNodeClick(taskId) {
      if (String(taskId).startsWith('__')) return
      this.selectedTaskId = taskId
      if (this.activeTab === 'graph') this.activeTab = 'details'
    },

    async handleSaveTask(updatedTask) {
      if (!this.online) {
        const index = this.tasks.findIndex((t) => t.id === updatedTask.id)
        if (index !== -1) this.tasks.splice(index, 1, updatedTask)
        this.showToast('离线模式仅本地修改，未提交后端', 'warn')
        return
      }
      try {
        const data = await api.updateTask(updatedTask.id, {
          name: updatedTask.name,
          description: updatedTask.description,
          priority: updatedTask.priority,
          assignee_type: updatedTask.assignee_type
        })
        this.applyPayload(data, { highlight: data.affected || [] })
        this.pushLocalLog(updatedTask, '修改任务', '字段已提交后端 MODIFY 变更')
        this.showToast(`已保存 ${updatedTask.id} 的修改`, 'ok')
      } catch (error) {
        this.showToast(error.message, 'error')
      }
    },

    /* ---------------- 变更操作台 ----------------
       问题3：添加入口在任务列表（按阶段），修改在右侧详情面板；
       问题4：添加支持 任务/门禁/评审/新阶段 四种粒度与三种插入位置。 */
    openModal(kind, preset = {}) {
      this.modalError = ''
      this.modalBusy = false

      const task = this.selectedTask
      if (kind === 'insert') {
        const targetKind = preset.targetKind || 'task'
        this.form = {
          targetKind,
          name: preset.name || '',
          type: targetKind === 'review' ? 'review' : 'coding',
          phase: preset.phase || this.phaseOptions[0] || '阶段三 核心编码',
          priority: 'P1',
          anchorMode: preset.anchorMode || 'phase',
          anchorTask: preset.anchorTask || task?.id || '',
          phaseName: preset.phaseName || '',
          phaseAfter: preset.phaseAfter || ''
        }
      } else {
        this.form = {}
      }

      this.modal = kind
    },

    /** 某阶段内没有「指向同阶段其他任务」出边的尾部任务（新任务将依赖它们） */
    phaseTailIds(phaseName) {
      const members = this.tasks.filter((t) => (t.phase || '未分组') === phaseName)
      if (!members.length) return []
      const ids = new Set(members.map((t) => t.id))
      const tails = members.filter(
        (t) => !(t.deps && false) &&
          !this.tasks.some((o) => ids.has(o.id) && (o.deps || []).includes(t.id) && o.id !== t.id)
      )
      return (tails.length ? tails : [members[members.length - 1]]).map((t) => t.id)
    },

    onTargetKindChange() {
      if (this.form.targetKind === 'gate') {
        this.form.priority = 'P0'
        if (!this.form.name?.trim()) this.form.name = '质量门禁：'
      } else if (this.form.targetKind === 'review') {
        this.form.priority = 'P1'
        if (!this.form.name?.trim()) this.form.name = '评审节点：'
      }
    },

    onAnchorModeChange() {
      if (this.form.anchorMode === 'after' || this.form.anchorMode === 'before') {
        this.form.anchorTask = this.form.anchorTask || this.selectedTask?.id || this.tasks[0]?.id || ''
      }
    },

    closeModal() {
      this.modal = null
      this.modalBusy = false
      this.modalError = ''
    },

    async submitModal() {
      if (!this.online) {
        this.modalError = '后端未连接：变更需要 C 的 ChangeManager，请先启动 python main.py'
        return
      }

      this.modalBusy = true
      this.modalError = ''

      try {
        const kind = this.modal
        const task = this.selectedTask
        let data = null

        if (kind === 'insert') {
          const f = this.form
          if (f.targetKind === 'phase') {
            // 问题4：阶段级插入 —— 新阶段 + 启动任务，可指定插在某个阶段之后
            const phaseName = f.phaseName.trim()
            const kickoffName = f.name?.trim() || `${phaseName} · 启动与任务分解`
            const anchorPhase = f.phaseAfter || ''
            const tails = anchorPhase ? this.phaseTailIds(anchorPhase) : []
            data = await api.insertTask({
              name: kickoffName,
              type: 'architect',
              phase: phaseName,
              priority: 'P0',
              deps: tails,
              artifact: `${phaseName} 阶段计划`,
              dod: '阶段任务分解完成，进出口准则明确',
              phase_after: anchorPhase || undefined
            })
          } else {
            // 任务 / 质量门禁 / 评审节点：按插入位置计算依赖
            const kindType = f.targetKind === 'gate' ? 'test'
              : f.targetKind === 'review' ? 'review' : f.type
            let deps = []
            let phase = f.phase
            if (f.anchorMode === 'phase') {
              deps = this.phaseTailIds(f.phase)
            } else if (f.anchorTask) {
              const anchor = this.tasks.find((t) => t.id === f.anchorTask)
              if (f.anchorMode === 'after') {
                deps = [f.anchorTask]
                if (anchor) phase = anchor.phase
              } else {
                // before：新任务继承锚点的依赖，锚点改为依赖新任务（relink）
                deps = anchor ? [...(anchor.deps || [])] : []
                if (anchor) phase = anchor.phase
                const newId = this.nextTaskId()
                data = await api.insertTask({
                  name: f.name.trim(), type: kindType, phase,
                  priority: f.priority, deps,
                  artifact: '（新增）' + f.name.trim(), dod: '产出物符合任务描述'
                })
                data = await api.updateTask(f.anchorTask, { deps: [newId] }, false, true)
              }
            }
            if (f.anchorMode !== 'before') {
              data = await api.insertTask({
                name: f.name.trim(), type: kindType, phase,
                priority: f.targetKind === 'gate' ? 'P0' : f.priority,
                deps,
                artifact: (f.targetKind === 'gate' ? '门禁报告：' : '（新增）') + f.name.trim(),
                dod: f.targetKind === 'gate' ? '门禁放行（Lint/Test 通过）' : '产出物符合任务描述'
              })
            }
          }
        } else if (kind === 'redo') {
          data = await api.redoTask(task.id)
        } else if (kind === 'cancel') {
          data = await api.cancelTask(task.id)
        }

        const affected = data?.affected || []
        this.applyPayload(data, { highlight: affected })
        this.pushLocalLog(task, this.modalTitle, this.describeChange(kind, affected))
        this.showToast(
          `${this.modalTitle} 已生效` + (affected.length ? `，波及 ${affected.length} 个任务` : ''),
          'ok'
        )
        this.closeModal()
      } catch (error) {
        this.modalError = error instanceof ApiError ? error.message : String(error)
      } finally {
        this.modalBusy = false
      }
    },

    /** 估算下一个可用任务 id（与后端 T-\d+ 编号规则一致） */
    nextTaskId() {
      const nums = this.tasks
        .map((t) => (t.id || '').match(/^T-(\d+)$/))
        .filter(Boolean)
        .map((m) => parseInt(m[1], 10))
      return `T-${String((nums.length ? Math.max(...nums) : 0) + 1).padStart(3, '0')}`
    },

    describeChange(kind, affected) {
      if (kind === 'insert') return '新节点入图并完成环检测，下个调度周期参与派发'
      if (kind === 'modify') return '字段已更新，版本号 +1'
      if (kind === 'redo') return `目标及下游闭包回退：${affected.join('、') || '无'}`
      if (kind === 'cancel') return '目标任务与独占下游已取消'
      return ''
    },

    /* ---------------- AI 对话 ---------------- */
    async sendChat(text) {
      const content = (text || '').trim()
      if (!content || this.chatBusy) return

      this.chatMessages.push({ role: 'user', text: content, time: this.now() })

      // 「优化成果」两级引导：只点了 chip（无具体内容）先给方向；填了诉求才调真模型。
      if (content === '优化成果：' || content === '优化成果') {
        this.chatMessages.push({
          role: 'ai',
          action: 'CHAT',
          text: '想优化哪方面？可以直接说，比如：\n' +
            '· 界面：太朴素，想要更现代的卡片/配色/响应式\n' +
            '· 交互：加搜索/筛选/分页/导出 Excel\n' +
            '· 功能：加登录权限、批量操作、数据统计\n' +
            '· 数据：字段不够、想加时间戳/状态/关联\n' +
            '· 体验：加载提示、错误提示更友好\n\n' +
            '请按「优化成果：你的具体要求」发给我，我会对照生成的代码给出可执行的优化方案并排入重做。',
          time: this.now()
        })
        return
      }
      if (content.startsWith('优化成果：') && content.length > '优化成果：'.length) {
        return this.optimizeResult(content.slice('优化成果：'.length).trim())
      }

      if (!this.online) {
        this.chatMessages.push({
          role: 'ai',
          text: '后端未连接，AI 改流程需要后端 /api/ai-edit。请先启动后端（启动.ps1 / 启动.bat）。',
          action: 'UNKNOWN'
        })
        return
      }

      this.chatBusy = true
      try {
        const data = await api.aiEdit(content)
        this.applyPayload(data, { highlight: data.affected || [] })
        this.chatMessages.push({
          role: 'ai',
          text: data.reply || '（后端未返回回复）',
          action: data.action,
          confidence: data.confidence,
          changes: data.changes || [],
          affected: data.affected || [],
          diagnosis: data.diagnosis || null,
          review: data.review || null,
          time: this.now()
        })

        if (data.action === 'PRODUCT_EDIT' && data.ok) {
          this.showToast('成品已由 AI 修改并通过验收，正在刷新应用预览', 'ok')
          this.previewOpen = false
          this.$nextTick(() => { this.previewOpen = true })
        } else if (data.errors?.length) {
          this.showToast(`变更部分失败：${data.errors[0]}`, 'warn')
        } else if (data.affected?.length) {
          this.pushLocalLog(this.selectedTask, 'AI 改流程', data.reply)
        }
      } catch (error) {
        this.chatMessages.push({
          role: 'ai',
          text: `执行失败：${error.message}`,
          action: 'UNKNOWN'
        })
      } finally {
        this.chatBusy = false
      }
    },

    /** 一键执行自诊断给出的修复建议（回到编排器走正规变更链） */
    async applyDiagnosisFix(ops) {
      if (!ops?.length || this.chatBusy) return
      if (!this.online) {
        this.showToast('后端未连接，无法执行修复', 'warn')
        return
      }
      this.chatBusy = true
      try {
        const data = await api.diagnoseFix(ops)
        this.applyPayload(data, { highlight: data.affected || [] })
        const n = (data.affected || []).length
        this.chatMessages.push({
          role: 'ai',
          text: `已执行 ${ops.length} 项修复，波及 ${n} 个任务。${data.errors?.length ? '注意：' + data.errors[0] : '可继续调度使其生效。'}`,
          action: 'DIAGNOSE_FIX',
          affected: data.affected || [],
          time: this.now()
        })
        this.showToast(n ? `修复已排入任务图，波及 ${n} 个任务` : '修复已提交', 'ok')
      } catch (error) {
        this.chatMessages.push({
          role: 'ai', text: `修复执行失败：${error.message}`, action: 'UNKNOWN', time: this.now()
        })
        this.showToast(`修复失败：${error.message}`, 'error')
      } finally {
        this.chatBusy = false
      }
    },

    /** v14：点验收卡片里的「按此意见修改」，走成果修订闭环 */
    async reviseArtifact(gap) {
      if (this.chatBusy) return
      if (!this.online) {
        this.showToast('后端未连接，无法修订成果', 'warn')
        return
      }
      const instruction = (gap && gap.instruction) || (gap && gap.title) || ''
      if (!instruction) return
      this.chatMessages.push({
        role: 'user',
        text: `按验收意见修改成果：${instruction}`,
        time: this.now()
      })
      this.chatBusy = true
      try {
        const data = await api.reviseArtifact(instruction, gap || null)
        this.applyPayload(data, { highlight: data.affected || [] })
        this.chatMessages.push({
          role: 'ai',
          text: data.reply || '（后端未返回修订说明）',
          action: data.action || 'ARTIFACT_REVISE',
          changes: data.changes || [],
          affected: data.affected || [],
          model_used: data.model_used,
          duration_ms: data.duration_ms,
          time: this.now()
        })
        if (data.errors?.length) {
          this.showToast(`修订部分失败：${data.errors[0]}`, 'warn')
        } else {
          this.showToast('修订任务已入图，点「开始调度」后重跑并重新验收', 'ok')
          this.pushLocalLog(null, '成果修订', `${data.revision_id || ''} ${instruction}`)
        }
      } catch (error) {
        this.chatMessages.push({
          role: 'ai', text: `成果修订失败：${error.message}`,
          action: 'UNKNOWN', time: this.now()
        })
        this.showToast(`成果修订失败：${error.message}`, 'error')
      } finally {
        this.chatBusy = false
      }
    },

    /* ---------------- 主视图切换 ---------------- */
    /** 当前前端代理目标（vite.config.js 通过 define 注入），连不上后端时提示用 */
    backendTargetText() {
      const t = typeof __BACKEND_TARGET__ !== 'undefined' ? __BACKEND_TARGET__ : ''
      return t ? `当前前端代理目标是 ${t}` : ''
    },

    switchView(view) {
      this.mainView = view
      // 画布等子组件依赖容器尺寸，切回工作台时触发一次 resize
      this.$nextTick(() => window.dispatchEvent(new Event('resize')))
    },

    /* ---------------- AutoGen 0.2 共识评审会 ---------------- */
    parsePoints(text) {
      const raw = String(text || '').replace(/\r\n/g, '\n').trim()
      if (!raw) return []
      // 多行输入严格按「一行一个」拆分，避免行内分号/句号把带详细规则的功能描述拆碎
      const parts = raw.includes('\n') ? raw.split('\n') : raw.split(/[;；。]+/)
      return parts
        .map((x) => x.replace(/^[\s\-·*\d.、]+/, '').trim())
        .filter(Boolean)
    },

    /** Step 1→2：跑「代码探底 → 影响面分流 → 多 Agent 多轮评审」，仅产出 SRS（不生成技术文档） */
    async runMeeting() {
      const points = this.parsePoints(this.designForm.points)
      if (!points.length) {
        this.meetingError = '请至少输入一个功能点（一行一个）。'
        return
      }
      this.meetingBusy = true
      this.meetingError = ''

      const config = {}
      if (this.designForm.maxRound > 0) config.max_round = Number(this.designForm.maxRound)
      if (this.designForm.forceAdjudication) config.force_adjudication = true
      if (this.designForm.triageLevel) config.level = this.designForm.triageLevel

      try {
        if (!this.online) throw new Error('后端未连接')
        const data = await api.discussRequirement({
          points,
          title: this.designForm.title || '新项目',
          scale: this.designForm.scale,
          meetingConfig: config
        })
        this.meetingData = data
        this.initDocState(data.doc)
        this.clearTechState()
        this.meetingTab = 'review'
        this.pushLocalLog(null, '多 Agent 需求评审',
          `${data.triage?.level || '—'} 档 / ${(data.participants || []).length} Agent / ` +
          `${(data.rounds || []).length} 轮 / ${(data.findings || []).length} 条结构化意见`)
        this.showToast(`需求评审完成：${data.consensus?.statement || '已收敛'}`, 'ok')
      } catch (error) {
        const msg = error.message || ''
        if (error.status === 404 || msg.includes('未知接口')) {
          this.meetingError =
            '后端返回「未知接口：POST /api/requirement/discuss」——说明当前跑的是旧版后端。' +
            '请同步新版 main.py、requirement.py、spec_workflow.py 后重启后端进程' +
            '（Python 无热重载，只覆盖文件不重启不会生效）。'
          this.backendWarning = this.meetingError
        } else if (error.status === 0) {
          this.meetingError =
            `连不上后端：${msg}。` +
            (this.backendTargetText() ? this.backendTargetText() + '；' : '') +
            '请确认 python main.py 已启动（默认端口 8000），或与 VITE_PROXY_TARGET 保持一致。'
        } else {
          this.meetingError = `后端未响应：${msg}`
        }
        this.showToast('需求评审失败，请确认后端与真实模型配置后重试', 'warn')
      } finally {
        this.meetingBusy = false
      }
    },

    /** Step 3→4：确认需求文档 → 基于确认版 SRS 派生技术文档 + 门禁冻结 */
    async confirmToTechDocs() {
      if (!this.meetingData) return
      if (this.docDirty || this.reviewState === 'pending_recheck') {
        this.showToast('请先保存修订并完成「多 Agent 重新评审」，再生成技术文档', 'warn')
        return
      }
      if (!this.amendConverged) {
        this.showToast('重评审未收敛：请先补齐缺口或确认删除，再生成技术文档', 'warn')
        return
      }
      this.techBusy = true
      try {
        if (!this.online) throw new Error('后端未连接')
        const data = await api.generateTechDocs({
          doc: this.meetingDoc,
          title: this.designForm.title || '新项目',
          changeId: this.meetingData.change_id || '',
          grounding: this.meetingData.grounding || null,
          triage: this.meetingData.triage || null,
          humanConfirmed: true
        })
        this.techDocs = data.docs || {}
        this.activeTechDoc = Object.keys(this.techDocs)[0] || ''
        this.techSourceDoc = this.meetingDoc
        this.techSrsCheck = data.srs_check || null
        this.techGate = {
          writeOk: data.write_ok,
          writeChecks: data.write_checks || [],
          consistency: data.consistency || null,
          frozen: data.frozen,
          manifest: data.manifest || null
        }
        this.techGenerated = true
        this.meetingTab = 'techdoc'
        const n = Object.keys(this.techDocs).length
        if (data.frozen) this.showToast(`技术文档已生成并冻结：${n} 份`, 'ok')
        else this.showToast(`技术文档已生成：${n} 份，门禁未全部通过，请查看问题`, 'warn')
      } catch (error) {
        if (error.status === 409) {
          const body = error.body || {}
          if (body.code === 'SRS_INCOMPLETE') {
            this.techSrsCheck = body.srs_check || null
            this.showToast('SRS 结构不完整：请补齐缺失的功能描述 / 验收标准后重试', 'warn')
          } else {
            this.amendConverged = false
            this.reviewState = 'amend_blocked'
            this.showToast('SRS 未确认：请先完成多 Agent 重评审并收敛', 'warn')
          }
        } else {
          this.showToast(`生成技术文档失败：${error.message}`, 'error')
        }
      } finally {
        this.techBusy = false
      }
    },

    /** Step 3：人工修订 → 多 Agent 重新评审 → 重写 SRS（生成 v+1）
     *  confirmRemovals=true 表示人工已确认删除条目（业务取舍），放行删除并重评审。 */
    async recheckRevision(confirmRemovals = false) {
      if (!this.meetingData) return
      // 未保存的编辑先落一条留痕，保证评审输入可追溯
      if (this.docDirty) this.saveDocDraft(true)
      this.recheckBusy = true
      try {
        if (!this.online) throw new Error('后端未连接')
        const config = {}
        if (this.designForm.maxRound > 0) config.max_round = Number(this.designForm.maxRound)
        const data = await api.amendRequirement({
          baseDoc: this.srsBaseline || this.docOriginal,
          editedDoc: this.meetingDoc,
          title: this.designForm.title || '新项目',
          changeId: this.meetingData.change_id || '',
          grounding: this.meetingData.grounding || null,
          triage: this.meetingData.triage || null,
          meetingConfig: config,
          confirmRemovals: !!confirmRemovals
        })
        this.recheckResult = data
        this.recheckHistory.push({
          ts: this.formatTime(Date.now()),
          diff: (data.diff || {}).summary || '',
          rounds: (data.rounds || []).length,
          status: data.status
        })
        const converged = data.status === 'converged'
        this.amendConverged = converged
        this.reviewState = converged ? 'rechecked' : 'amend_blocked'

        // 未收敛：只保留候选稿供预览，绝不用它覆盖当前 SRS（避免静默删除/丢人工内容）
        if (converged && data.doc) {
          this.amendCandidate = ''
          this.srsVersion += 1
          this.srsBaseline = data.doc
          this.docDraft = this.injectRevisionHeader(data.doc)
          this.lastSavedDoc = this.docDraft
          this.syncItemsFromDoc()
          this.initAdjudicationState()
        } else if (!converged) {
          this.amendCandidate = data.doc || ''
        }

        // 讨论过程同步到 Step 2 视图（参与角色 / 轮次 / 意见）
        if (data) {
          const patch = {}
          if (data.change_id) patch.change_id = data.change_id
          if (data.transcript) patch.transcript = data.transcript
          if (data.rounds) patch.rounds = data.rounds
          if (data.participants) patch.participants = data.participants
          if (data.findings) patch.findings = data.findings
          if (data.consensus) patch.consensus = data.consensus
          if (data.disagreements) patch.disagreements = data.disagreements
          if (data.minutes) patch.minutes = data.minutes
          if (data.meeting) patch.meeting = data.meeting
          Object.assign(this.meetingData, patch)
        }

        const rounds = (data.rounds || []).length
        const dirs = (data.directives || []).length
        this.pushLocalLog(null, '人工修订重评审',
          `${dirs} 条修订指令 → ${rounds} 轮多 Agent 评审 → ` +
          (converged ? '已生成新版 SRS' : '未收敛（待补齐缺口/确认删除）'))
        this.showToast(
          converged
            ? `重评审完成：已生成 SRS v${this.srsVersion}`
            : '重评审未收敛：请查看缺口与未确认删除后再次评审',
          converged ? 'ok' : 'warn')
      } catch (error) {
        this.showToast(`重新评审失败：${error.message}`, 'error')
      } finally {
        this.recheckBusy = false
      }
    },

    /** 清空上一次的技术文档 / 门禁 / 重评审残留 */
    clearTechState() {
      this.techDocs = {}
      this.activeTechDoc = ''
      this.techGate = null
      this.techGenerated = false
      this.techSourceDoc = ''
      this.techSrsCheck = null
      this.recheckResult = null
      this.amendConverged = true
    },

    /** 把共识 SRS 交给编排器：统一模板解析 → 重建任务图 → 切回工作台 */
    async sendToOrchestrator() {
      if (!this.meetingData) return
      // 有未保存的编辑：先落一条修订留痕，保证任何路径都可追溯
      if (this.docDirty) this.saveDocDraft(true)
      if (this.reviewState === 'pending_recheck') {
        this.showToast('注意：当前 SRS 含未复评的人工修订，已按修订稿建图', 'warn')
      }
      if (this.techStale) {
        this.showToast('注意：SRS 已更新，当前技术文档包已过期，已按最新 SRS 建图', 'warn')
      }
      if (!this.online) {
        this.showToast('后端未连接，送入编排器需要真实后端建图，请先启动后端', 'warn')
        return
      }
      this.sending = true
      try {
        let data = null
        data = await api.runFromDoc(this.meetingDoc, {
          autoStart: false,
          changeId: this.meetingData.change_id || '',
          codegenMode: 'llm'
        })
        // /api/run 的响应是「建图后、方案验证自动补任务前」的快照；方案验证会
        // 通过 ChangeManager 补任务，所以再拉一次 /api/graph 拿后端权威全量图，
        // 保证左侧任务列表 / 画布与实际参与调度的数据完全一致。
        try {
          data = await api.getGraph()
        } catch {
          /* 拉取失败时用 /api/run 的响应兜底 */
        }
        this.clearUiProgress()
        if (!data) throw new Error('后端未返回任务图')
        this.applyPayload(data, { force: true })
        this.mainView = 'workspace'
        const n = (this.tasks || []).length
        this.pushLocalLog(null, '共识 SRS → 编排器',
          `按 SRS-UNIFIED-V1 解析共识文档并重建任务图：${n} 个任务` +
          (this.hasRevisions ? `；含人工修订 v${this.srsVersion}（${this.revisions.length} 处）` : '') +
          (data && data.plan_report ? `；方案验证：${data.plan_report.summary}` : ''))
        if (data && data.plan_report) this.planReport = data.plan_report
        const asyncHint = data && data.plan_validating ? '；方案验证在后台进行中，稍后可点「方案验证」查看' : ''
        this.showToast(`共识 SRS 已送入编排器，重建 ${n} 个任务，可点「开始调度」${asyncHint}`, 'ok')
      } catch (error) {
        const raw = String((error && error.message) || '未知错误')
        const aborted = error && (error.name === 'AbortError' || /aborted/i.test(raw) ||
          /disconnect|closed|socket hang up|network/i.test(raw))
        const msg = aborted
          ? '连接中断（可能是真模型调用超时或后端连接资源耗尽）。建议：①点右上角 health 确认后端在线；②刷新页面后重试；③若任务已生成，直接点「开始调度」。'
          : /Connection error|connect/i.test(raw)
            ? `真模型连接失败：${raw}。请检查网络和 llm_config.json 后重试（不会用假结果冒充）。`
            : raw
        this.pushLocalLog(null, '送入编排器失败', msg)
        this.showToast(`送入编排器失败：${msg}`, 'error')
      } finally {
        this.sending = false
      }
    },

    stanceColor(stance) {
      return {
        propose: '#3b82f6', object: '#ef4444', revise: '#f59e0b',
        recheck: '#8b5cf6', minutes: '#64748b', consent: '#10b981',
        chair: '#10b981', host: '#60a5fa'
      }[stance] || '#64748b'
    },

    statusOfDisagreement(status) {
      return {
        open: '待处理', revised: '已修订', resolved: '已闭环',
        adjudicated: '主席裁决', human_ruled: '真人裁决'
      }[status] || status
    },

    formatContent(text) {
      return String(text || '')
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/\n/g, '<br>')
    },

    downloadDoc() {
      if (!this.meetingDoc) return
      const blob = new Blob([this.meetingDoc], { type: 'text/markdown;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${this.designForm.title || '需求'}-SRS-UNIFIED-V1.md`
      a.click()
      URL.revokeObjectURL(url)
    },

    /* ---------------- ④ 真人裁决：程序兜底 → 人逐条拍板 ---------------- */

    adjudicationLabel(key) {
      const o = this.adjudicationOptions.find((x) => x.key === key)
      return o ? o.label : (key || '—')
    },

    defaultAdjudicationNote(key) {
      const o = this.adjudicationOptions.find((x) => x.key === key)
      return o ? o.defaultNote : ''
    },

    /** 会议结束后建立待裁决清单（未闭环分歧快照），并备份裁决前的会议字段 */
    initAdjudicationState() {
      const raw = (this.meetingData || {}).disagreements || []
      const need = raw.filter((d) => ['open', 'revised', 'adjudicated'].includes(d.status))
      this.adjudicationItemsBase = need.map((d) => ({
        id: d.id, item_id: d.item_id, item_title: d.item_title,
        raised_by_name: d.raised_by_name, claim: d.claim,
        suggestion: d.suggestion, resolution: d.resolution, status: d.status
      }))
      const draft = {}
      need.forEach((d) => { draft[d.id] = { decision: '', note: '' } })
      this.adjudicationDraft = draft
      this.adjudication = null
      this.adjudicationBusy = false
      this.docBeforeAdjudication = this.docDraft
      this.adjudicationBaseline = JSON.parse(JSON.stringify({
        consensus: (this.meetingData || {}).consensus || {},
        disagreements: raw,
        minutes: (this.meetingData || {}).minutes || '',
        meetingConsensus: (((this.meetingData || {}).meeting || {}).consensus) || null
      }))
    },

    /** 批量设置处置（意见留空时提交阶段自动套用标准话术） */
    setAllAdjudications(key) {
      const draft = { ...this.adjudicationDraft }
      this.adjudicationItems.forEach((d) => {
        draft[d.id] = { ...(draft[d.id] || {}), decision: key }
      })
      this.adjudicationDraft = draft
      this.showToast(`已把 ${this.adjudicationItems.length} 项设为「${this.adjudicationLabel(key)}」`, 'info')
    },

    /** 把真人裁决写回 SRS：头部元信息 + 第 6 节分歧闭环表 + 裁决明细 */
    renderAdjudicationDoc(doc, record) {
      const dec = record.decisions || {}
      const counts = record.counts || { accept: 0, reject: 0, defer: 0 }
      const md = (s) => String(s || '').replace(/\|/g, '／').replace(/\r?\n/g, ' ').trim()
      const lines = String(doc || '').split('\n')

      // 1) 头部 > 元信息区（重复提交时旧水印先清掉，保证幂等）
      const head = []
      let inserted = false
      for (const line of lines) {
        if (/^>\s*人工裁决：/.test(line)) continue
        if (/^>\s*收敛方式：/.test(line)) {
          head.push('> 收敛方式：真人裁决（主席裁决兜底后由真人逐条闭环）')
          continue
        }
        if (/^>\s*分歧闭环：/.test(line)) {
          head.push(`> 分歧闭环：${record.resolvedCount} 项；真人裁决：${record.items.length} 项；未决项：无`)
          continue
        }
        head.push(line)
        if (/^>\s*共识结论：/.test(line) && !inserted) {
          head.push(`> 人工裁决：v${record.version} · 裁决人：${record.by} · ${record.at} · ` +
            `采纳 ${counts.accept} / 驳回 ${counts.reject} / 挂起 ${counts.defer}`)
          inserted = true
        }
      }
      if (!inserted) {
        let idx = -1
        head.forEach((l, i) => { if (/^>\s/.test(l)) idx = i })
        head.splice(idx + 1, 0,
          `> 人工裁决：v${record.version} · 裁决人：${record.by} · ${record.at}`)
      }

      // 2) 第 6 节：收敛/共识/裁决元信息 + 分歧表 + 裁决明细
      const start = head.findIndex((l) => /^##\s*6\./.test(l))
      if (start < 0) return head.join('\n')
      let end = head.findIndex((l, i) => i > start && /^##\s/.test(l))
      if (end < 0) end = head.length
      const sec0 = head.slice(start, end)
      const detailStart = sec0.findIndex((l) => /^###\s*人工裁决明细/.test(l))
      const sec = detailStart >= 0 ? sec0.slice(0, detailStart) : sec0
      const body = []
      let headerSeen = false
      let rowsWritten = false
      for (const line of sec) {
        if (/^-\s*收敛方式：/.test(line)) {
          body.push('- 收敛方式：真人裁决（原主席裁决为流程兜底，已由真人逐条接管）')
          continue
        }
        if (/^-\s*共识声明：/.test(line)) {
          body.push(`- 共识声明：${record.statement}`)
          body.push(`- 人工裁决：${record.ruling}`)
          body.push(`- 裁决人：${record.by} · 时间：${record.at} · 记录版本 v${record.version}`)
          body.push(`- 处置统计：采纳 ${counts.accept} / 驳回 ${counts.reject} / 挂后续迭代 ${counts.defer}`)
          continue
        }
        if (/^-\s*(主席裁决|人工裁决|裁决人|裁决时间|处置统计)：/.test(line)) continue
        if (/^\|\s*---/.test(line)) { body.push(line); headerSeen = true; continue }
        if (/^\|\s*分歧\s*\|/.test(line)) { body.push(line); continue }
        if (headerSeen && /^\|/.test(line)) {
          if (!rowsWritten) {
            rowsWritten = true
            record.items.forEach((it) => {
              const a = dec[it.id] || {}
              body.push(`| ${it.id} | ${md(it.item_id)} | ${md(it.raised_by_name)} | ` +
                `${md(it.claim)} | ${this.adjudicationLabel(a.decision)}：${md(a.note)} | 真人裁决 |`)
            })
          }
          continue
        }
        body.push(line)
      }
      // 表格最后一行之后插入人工裁决明细
      let at = -1
      for (let i = body.length - 1; i >= 0; i--) {
        if (/^\|/.test(body[i])) { at = i + 1; break }
      }
      const detail = [
        '', '### 人工裁决明细', '',
        `- 裁决人：${record.by} · 时间：${record.at} · 记录版本 v${record.version}`,
        `- 处置统计：采纳 ${counts.accept} 项 / 驳回 ${counts.reject} 项 / 挂后续迭代 ${counts.defer} 项`,
        '- 说明：原「评审主席」是轮次耗尽时的程序兜底角色，不产生实质判断；' +
          '本轮由真人逐条给出处置意见，裁决结果覆盖本节并进入编排器基线。',
        '', '| 分歧 | 议题 | 处置 | 裁决意见 |', '| --- | --- | --- | --- |'
      ]
      record.items.forEach((it) => {
        const a = dec[it.id] || {}
        detail.push(`| ${it.id} | ${md(it.item_id)} ${md(it.item_title)} | ` +
          `${this.adjudicationLabel(a.decision)} | ${md(a.note)} |`)
      })
      detail.push('')
      body.splice(at >= 0 ? at : body.length, 0, ...detail)
      return [...head.slice(0, start), ...body, ...head.slice(end)].join('\n')
    },

    /** 纪要追加「五、真人裁决」小节（重复提交时替换旧小节） */
    renderAdjudicationMinutes(text, record) {
      const base = String(text || '').replace(/\n## 五、真人裁决[\s\S]*$/, '').trimEnd()
      const dec = record.decisions || {}
      const md = (s) => String(s || '').replace(/\|/g, '／').replace(/\r?\n/g, ' ').trim()
      const lines = [
        '', '## 五、真人裁决（人工接管）', '',
        `- 裁决人：${record.by}；时间：${record.at}；记录版本：v${record.version}`,
        `- 背景：会议由程序化「评审主席」在轮次耗尽时兜底收敛，` +
          `${record.items.length} 项分歧未获实质判断；现由真人逐条裁决。`,
        `- 处置统计：采纳 ${record.counts.accept} / 驳回 ${record.counts.reject} / ` +
          `挂后续迭代 ${record.counts.defer}`,
        `- 结论：${record.statement}`, '',
        '| 分歧 | 原处置 | 真人裁决 | 裁决意见 |', '| --- | --- | --- | --- |'
      ]
      record.items.forEach((it) => {
        const a = dec[it.id] || {}
        lines.push(`| ${it.id} | 主席裁决（流程兜底） | ` +
          `${this.adjudicationLabel(a.decision)} | ${md(a.note)} |`)
      })
      return base + '\n' + lines.join('\n') + '\n'
    },

    /** 提交裁决：改会议结果 → 回写 SRS/纪要 → 逐条留痕 → 跳共识结论 */
    submitAdjudication() {
      if (!this.adjudicationAllDone) {
        this.showToast('请为每一条分歧选择处置后再提交', 'warn')
        return
      }
      const by = String(this.adjudicator || '').trim() || '需求负责人'
      const items = this.adjudicationItems.map((d) => {
        const a = this.adjudicationDraft[d.id]
        const note = String((a && a.note) || '').trim() ||
          this.defaultAdjudicationNote(a.decision)
        return { ...d, decision: a.decision, note }
      })
      const counts = { accept: 0, reject: 0, defer: 0 }
      items.forEach((it) => { counts[it.decision] = (counts[it.decision] || 0) + 1 })
      const decisions = Object.fromEntries(
        items.map((it) => [it.id, { decision: it.decision, note: it.note }]))
      const record = {
        version: (this.adjudication ? this.adjudication.version : 0) + 1,
        by, at: this.now(), items, decisions, counts,
        resolvedCount: this.meetingDisagreements.filter((d) => d.status === 'resolved').length,
        ruling: `真人逐条裁决 ${items.length} 项未决分歧（采纳 ${counts.accept} / ` +
          `驳回 ${counts.reject} / 挂后续迭代 ${counts.defer}），取代程序化主席裁决。`,
        statement: `除 ${counts.defer} 项挂后续迭代的分歧外，其余议题按真人裁决结论定稿；` +
          `全部 ${items.length} 项分歧均已给出明确处置与裁决意见，转入交付基线 / 后续迭代跟踪。`
      }

      // 1) 会议结果：分歧状态 → human_ruled，共识 → human_ruling
      const nextDs = this.meetingDisagreements.map((d) => {
        const a = decisions[d.id]
        return a ? {
          ...d, status: 'human_ruled',
          resolution: `${this.adjudicationLabel(a.decision)}：${a.note}`
        } : d
      })
      const nextC = {
        ...this.meetingConsensus,
        method: 'human_ruling', unanimous: false,
        disagreements_adjudicated: 0,
        disagreements_human_ruled: items.length,
        undecided: [], ruling: record.ruling,
        note: `真人裁决：${by} 于 ${record.at} 逐条处置 ${items.length} 项分歧。`,
        statement: record.statement,
        human_adjudication: {
          by, at: record.at, version: record.version, counts,
          items: items.map((it) => ({ id: it.id, decision: it.decision, note: it.note }))
        }
      }
      this.meetingData.consensus = nextC
      this.meetingData.disagreements = nextDs
      if (this.meetingData.meeting) this.meetingData.meeting.consensus = { ...nextC }
      this.meetingData.minutes = this.renderAdjudicationMinutes(this.meetingMinutes, record)

      // 2) SRS 回写（已有未保存的人工编辑先静默落一条留痕）
      if (!this.adjudication) this.docBeforeAdjudication = this.docDraft
      if (this.docDirty) this.saveDocDraft(true)
      this.docDraft = this.renderAdjudicationDoc(this.docDraft, record)
      this.lastSavedDoc = this.docDraft
      this.syncItemsFromDoc()

      // 3) 逐条留痕
      items.forEach((it) => {
        this.revisions.push({
          seq: this.revisions.length + 1, ts: record.at,
          target: `${it.id} 真人裁决`,
          before: '主席裁决：按修订稿执行，残留争议列为未决项',
          after: `${this.adjudicationLabel(it.decision)}：${it.note}`
        })
      })
      this.srsVersion += 1
      this.adjudication = record
      this.pushLocalLog(null, '真人裁决',
        `${by} 逐条裁决 ${items.length} 项分歧（采纳 ${counts.accept} / ` +
        `驳回 ${counts.reject} / 挂起 ${counts.defer}），已回写 SRS 第 6 节与会议纪要`)
      this.showToast(`裁决已提交：${items.length} 项分歧逐条闭环，SRS 第 6 节已更新`, 'ok')
      this.meetingTab = 'consensus'
    },

    /** 把已提交的裁决载回编辑区，允许改后重新提交（版本递增） */
    reopenAdjudication() {
      if (!this.adjudication) return
      const draft = {}
      this.adjudicationItems.forEach((d) => {
        const a = this.adjudication.decisions[d.id] || {}
        draft[d.id] = { decision: a.decision || '', note: a.note || '' }
      })
      this.adjudicationDraft = draft
      this.showToast('已把上次裁决载入编辑区，可修改后重新提交', 'info')
    },

    /** 撤销裁决：会议结果与 SRS 草稿一起恢复到裁决前，留痕保留 */
    revokeAdjudication() {
      if (!this.adjudication || !this.adjudicationBaseline) return
      const b = this.adjudicationBaseline
      this.meetingData.consensus = JSON.parse(JSON.stringify(b.consensus))
      this.meetingData.disagreements = JSON.parse(JSON.stringify(b.disagreements))
      this.meetingData.minutes = b.minutes
      if (b.meetingConsensus && this.meetingData.meeting) {
        this.meetingData.meeting.consensus = JSON.parse(JSON.stringify(b.meetingConsensus))
      }
      this.docDraft = this.docBeforeAdjudication
      this.lastSavedDoc = this.docDraft
      this.syncItemsFromDoc()
      const draft = {}
      this.adjudicationItems.forEach((d) => { draft[d.id] = { decision: '', note: '' } })
      this.adjudicationDraft = draft
      this.revisions.push({
        seq: this.revisions.length + 1, ts: this.now(),
        target: '撤销真人裁决', before: `v${this.adjudication.version} 裁决稿`,
        after: '会议共识原稿'
      })
      this.adjudication = null
      this.showToast('已撤销真人裁决，恢复到会议共识原稿', 'info')
    },

    /* ---------------- ⑥ 共识 SRS 可编辑：结构化编辑 + 修订状态机 ---------------- */

    /** 会议结束后初始化文档状态：原稿 / 草稿 / 版本 / 留痕全部重置 */
    initDocState(doc) {
      const text = String(doc || '')
      this.docOriginal = text
      this.srsBaseline = text
      this.docDraft = text
      this.lastSavedDoc = text
      this.srsVersion = 1
      this.revisions = []
      this.recheckHistory = []
      this.reviewState = 'clean'
      this.showDocDiff = false
      this.rechecking = false
      this.recheckResult = null
      this.amendCandidate = ''
      this.amendConverged = true
      this.docEditMode = 'struct'
      this.syncItemsFromDoc()
      this.initAdjudicationState()
    },

    /** 解析「## 2. 功能需求」段的 FR 条目（与后端 parse_requirement_doc 同口径） */
    parseSrsStructure(doc) {
      const lines = String(doc || '').split('\n')
      const start = lines.findIndex((l) => /^##\s*2\./.test(l))
      if (start < 0) return { start: -1, end: -1, items: [] }
      let end = lines.findIndex((l, i) => i > start && /^##\s/.test(l))
      if (end < 0) end = lines.length
      const items = []
      let cur = null
      let hasDesc = false
      for (const line of lines.slice(start + 1, end)) {
        const hm = line.match(/^###\s*(FR-\d+)\s+(.+?)\s*$/)
        if (hm) {
          cur = { id: hm[1], title: hm[2], desc: '', extra: [] }
          hasDesc = false
          items.push(cur)
          continue
        }
        if (!cur) continue
        // 第一个「行首 - 」行是 desc（与后端 parse_requirement_doc 同口径）；
        // 其余所有行原样保留：含缩进的 "- AC-x-x" 子项、普通说明、空行，
        // 否则重新汇编会静默丢掉验收标准明细。
        if (!hasDesc && line.indexOf('- ') === 0) {
          cur.desc = line.slice(2).trim()
          hasDesc = true
        } else {
          cur.extra.push(line)
        }
      }
      // 尾部空行去掉，汇编时统一补一个，避免空行累积
      items.forEach((it) => {
        while (it.extra.length && it.extra[it.extra.length - 1].trim() === '') it.extra.pop()
      })
      return { start, end, items }
    },

    /** 用结构化条目重新汇编第 2 节，其余章节原样保留 → template_ok 恒为 true */
    renderSrsFromItems(doc, items) {
      const lines = String(doc || '').split('\n')
      const parsed = this.parseSrsStructure(doc)
      if (parsed.start < 0) return doc
      const block = []
      items.forEach((it) => {
        block.push(`### ${it.id || 'FR-000'} ${String(it.title || '未命名需求').trim()}`)
        block.push(`- ${String(it.desc || '待补充描述与验收标准').trim()}`)
        // extra 是原始行，原样输出（不再补 "- " 前缀），保证缩进 AC 子项不丢
        ;(it.extra || []).forEach((x) => block.push(x))
        block.push('')
      })
      return [...lines.slice(0, parsed.start + 1), ...block, ...lines.slice(parsed.end)].join('\n')
    },

    /** 文本 → 结构化条目（切回结构化模式 / 载入新文档时） */
    syncItemsFromDoc() {
      this.srsItems = this.parseSrsStructure(this.docDraft).items
    },

    /** 结构化条目 → 文本（实时汇编，docDraft 始终是唯一真值） */
    syncStructToDoc() {
      this.docDraft = this.renderSrsFromItems(this.docDraft, this.srsItems)
    },

    onStructEdit() {
      // v-model 先更新 srsItems，nextTick 后再汇编，确保读到最新值
      this.$nextTick(() => this.syncStructToDoc())
    },

    switchDocMode() {
      if (this.docEditMode === 'source') this.syncStructToDoc()
      else this.syncItemsFromDoc()
    },

    addFr() {
      const nums = this.srsItems
        .map((it) => (String(it.id).match(/^FR-(\d+)$/) || [])[1])
        .filter(Boolean).map((n) => parseInt(n, 10))
      const next = (nums.length ? Math.max(...nums) : 0) + 1
      this.srsItems.push({
        id: `FR-${String(next).padStart(3, '0')}`,
        title: '新增功能需求',
        desc: '待补充描述与验收标准',
        extra: []
      })
      this.onStructEdit()
    },

    removeFr(index) {
      if (index < 0 || index >= this.srsItems.length) return
      this.srsItems.splice(index, 1)
      this.onStructEdit()
    },

    /** 在 SRS 头部（> 元信息区末尾）插入 / 更新人工修订水印；> 行被解析器忽略，安全 */
    injectRevisionHeader(doc) {
      const lines = String(doc || '').split('\n').filter((l) => !/^>\s*人工修订：/.test(l))
      const label = this.reviewState === 'rechecked'
        ? `已重新评审（第 ${this.recheckHistory.length} 次多 Agent 讨论）`
        : this.reviewState === 'amend_blocked'
          ? '重评审未收敛（待补齐）'
          : '待重新评审（未重跑多 Agent 讨论）'
      const row = `> 人工修订：v${this.srsVersion} · ${this.revisions.length} 处 · 状态：${label}`
      let idx = -1
      for (let i = 0; i < lines.length; i++) {
        if (/^>\s/.test(lines[i])) idx = i
        else if (idx >= 0 && lines[i].trim() !== '') break
      }
      lines.splice(idx + 1, 0, row)
      return lines.join('\n')
    },

    /** 保存一次修订：逐 FR 比对生成留痕，版本 +1，进入待复评 */
    saveDocDraft(silent = false) {
      if (!this.docDirty) {
        if (!silent) this.showToast('当前没有未保存的改动', 'info')
        return
      }
      const before = this.lastSavedDoc
      const after = this.docDraft
      const prevItems = this.parseSrsStructure(before).items
      const nowItems = this.parseSrsStructure(after).items
      const stamp = this.now()
      const changed = []
      const prevMap = Object.fromEntries(prevItems.map((it) => [it.id, it]))
      const nowMap = Object.fromEntries(nowItems.map((it) => [it.id, it]))

      nowItems.forEach((it) => {
        const old = prevMap[it.id]
        if (!old) {
          changed.push({ target: `${it.id} 新增`, before: '—', after: it.title })
        } else {
          if (old.title !== it.title) changed.push({ target: `${it.id} 标题`, before: old.title, after: it.title })
          if (old.desc !== it.desc) changed.push({ target: `${it.id} 描述`, before: old.desc, after: it.desc })
        }
      })
      prevItems.forEach((it) => {
        if (!nowMap[it.id]) changed.push({ target: `${it.id} 删除`, before: it.title, after: '—' })
      })
      if (!changed.length) {
        // 源码模式改的是非 FR 章节，记一条整体留痕
        changed.push({
          target: 'SRS 源码', before: `${before.split('\n').length} 行`,
          after: `${after.split('\n').length} 行`
        })
      }

      changed.forEach((r) => {
        this.revisions.push({
          seq: this.revisions.length + 1, ts: stamp, target: r.target,
          before: String(r.before || '').slice(0, 120),
          after: String(r.after || '').slice(0, 120)
        })
      })
      this.srsVersion += 1
      this.reviewState = 'pending_recheck'
      this.amendConverged = false
      this.docDraft = this.injectRevisionHeader(after)
      this.lastSavedDoc = this.docDraft
      this.syncItemsFromDoc()
      this.pushLocalLog(null, 'SRS 人工修订',
        `保存 v${this.srsVersion}：${changed.length} 处改动，状态转为待重新评审`)
      if (!silent) this.showToast(`已保存修订 v${this.srsVersion}（${changed.length} 处），待重新评审`, 'ok')
    },

    /** 还原到会议共识原稿（留痕保留，追加一条还原记录） */
    restoreOriginalDoc() {
      this.revisions.push({
        seq: this.revisions.length + 1, ts: this.now(),
        target: '还原共识原稿', before: `v${this.srsVersion} 草稿`, after: 'v1 会议共识原稿'
      })
      this.docDraft = this.docOriginal
      this.lastSavedDoc = this.docOriginal
      this.srsBaseline = this.docOriginal
      this.srsVersion = 1
      this.reviewState = 'clean'
      this.recheckHistory = []
      this.recheckResult = null
      this.amendCandidate = ''
      this.amendConverged = true
      this.syncItemsFromDoc()
      this.showToast('已还原为会议共识原稿（修订留痕保留）', 'info')
    },

    /* ---------------- 展示辅助 ---------------- */
    statusCount(status) {
      return this.tasks.filter((task) => task.status === status).length
    },

    statusText(status) {
      const map = {
        pending: '等待中',
        ready: '就绪',
        claimed: '已认领',
        running: '执行中',
        review: '待评审',
        done: '已完成',
        failed: '失败',
        cancelled: '已取消',
        paused: '已暂停（后端离线）'
      }
      return map[status] || '未知状态'
    },

    getTaskName(taskId) {
      const task = this.tasks.find((item) => item.id === taskId)
      return task ? task.name : '（已删除）'
    },

    now() {
      return new Date().toLocaleTimeString('zh-CN', { hour12: false })
    },

    formatTime(ts) {
      if (!ts) return ''
      return new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour12: false })
    },

    pushLocalLog(task, action, detail) {
      this.activityLogs.push({
        key: `l-${Date.now()}-${Math.random()}`,
        action,
        taskName: task ? `${task.id} · ${task.name}` : '全局操作',
        detail: detail || '',
        time: this.now()
      })
      this.activityLogs = this.activityLogs.slice(-40)
    },

    showToast(text, type = 'info') {
      this.toast = { text, type }
      clearTimeout(this.toastTimer)
      this.toastTimer = setTimeout(() => { this.toast = null }, 3200)
    }
  }
}
</script>

<style>
* { box-sizing: border-box; }

html, body, #app { height: 100%; }

body {
  margin: 0;
  font-family: Arial, "Microsoft YaHei", sans-serif;
  background: #111827;
  color: #e5e7eb;
  overflow: hidden;
}

#app {
  display: flex;
  flex-direction: column;
}

.header {
  height: 58px;
  flex-shrink: 0;
  padding: 0 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #374151;
  background: #172033;
}

.brand { display: flex; align-items: center; gap: 14px; }
.header h2 { margin: 0; font-size: 19px; }
.header span { color: #9ca3af; }

.header-right { display: flex; align-items: center; gap: 12px; }

.version {
  padding: 3px 8px;
  border: 1px solid #374151;
  border-radius: 10px;
  color: #93c5fd;
  font-size: 11px;
}

.conn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
}

.conn i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #f87171;
}

.conn.on i { background: #34d399; box-shadow: 0 0 8px #34d399; }
.conn.on { color: #6ee7b7; }
.conn.off { color: #fca5a5; }

.ai-btn {
  padding: 7px 13px;
  border: 1px solid #3b82f6;
  border-radius: 16px;
  background: #1e3a5f;
  color: #bfdbfe;
  font-size: 12px;
  cursor: pointer;
  transition: 0.2s;
}

.ai-btn:hover, .ai-btn.active {
  background: #2563eb;
  color: #fff;
  box-shadow: 0 0 12px rgba(59, 130, 246, 0.5);
}

/* 历史记录入口按钮（v12 新增） */
.hist-btn {
  padding: 7px 13px;
  border: 1px solid #8b5cf6;
  border-radius: 16px;
  background: #2e1065;
  color: #ddd6fe;
  font-size: 12px;
  cursor: pointer;
  transition: 0.2s;
}
.hist-btn:hover {
  background: #7c3aed;
  color: #fff;
  box-shadow: 0 0 12px rgba(139, 92, 246, 0.5);
}

/* 测试仪表盘入口按钮（v12 新增） */
.test-btn {
  padding: 7px 13px;
  border: 1px solid #10b981;
  border-radius: 16px;
  background: #064e3b;
  color: #a7f3d0;
  font-size: 12px;
  cursor: pointer;
  transition: 0.2s;
}
.test-btn:hover {
  background: #059669;
  color: #fff;
  box-shadow: 0 0 12px rgba(16, 185, 129, 0.5);
}

/* 应用预览入口按钮（v12 新增） */
.preview-btn {
  padding: 7px 13px;
  border: 1px solid #06b6d4;
  border-radius: 16px;
  background: #164e63;
  color: #a5f3fc;
  font-size: 12px;
  cursor: pointer;
  transition: 0.2s;
}
.preview-btn:hover {
  background: #0891b2;
  color: #fff;
  box-shadow: 0 0 12px rgba(6, 182, 212, 0.5);
}

/* 需求生成工作流入口按钮（新增） */
.req-btn {
  padding: 7px 13px;
  border: 1px solid #10b981;
  border-radius: 16px;
  background: #113a2f;
  color: #6ee7b7;
  font-size: 12px;
  cursor: pointer;
  transition: 0.2s;
}

.req-btn:hover {
  background: #10b981;
  color: #fff;
  box-shadow: 0 0 12px rgba(16, 185, 129, 0.5);
}

/* ---------------- 变更操作台 ---------------- */
.console-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 20px;
  background: #131c2b;
  border-bottom: 1px solid #2b3a52;
  flex-shrink: 0;
}

.console-label {
  color: #64748b;
  font-size: 11px;
  letter-spacing: 1px;
  margin-right: 4px;
}

/* 调度停止原因提示（新增） */
.stop-reason {
  color: #fbbf24;
}

.op-btn {
  padding: 6px 11px;
  border: 1px solid #3b4a63;
  border-radius: 6px;
  background: #1b2437;
  color: #cbd5e1;
  font-size: 12px;
  cursor: pointer;
  transition: 0.18s;
}

.op-btn:hover:not(:disabled) {
  border-color: #60a5fa;
  color: #dbeafe;
  background: #22304a;
}

.op-btn:disabled { opacity: 0.35; cursor: not-allowed; }
.op-btn.insert { border-color: #10b981; color: #6ee7b7; }
.op-btn.verify { border-color: #22c55e; color: #86efac; }
.op-btn.run { border-color: #3b82f6; color: #93c5fd; }

/* ---------------- 方案验证报告（问题5） ---------------- */
.report-modal { width: 560px; }
.report-pass { color: #6ee7b7; }
.report-fixed { color: #fcd34d; }
.report-check {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 8px 0;
  border-bottom: 1px dashed #2b3a52;
}
.report-check strong { font-size: 12px; color: #e5e7eb; }
.report-check p { margin: 3px 0 0; color: #9ca3af; font-size: 11px; line-height: 1.6; }
.report-badge {
  flex-shrink: 0;
  margin-top: 2px;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 10px;
}
.report-badge.r-pass { background: #064e3b; color: #6ee7b7; }
.report-badge.r-fixed { background: #78350f; color: #fcd34d; }
.report-badge.r-warn { background: #78350f; color: #fcd34d; }
.report-badge.r-fail { background: #7f1d1d; color: #fca5a5; }
.report-fixes { margin-top: 10px; }
.report-fixes strong { font-size: 12px; color: #fcd34d; }
.report-fixes p { margin: 4px 0 0; color: #cbd5e1; font-size: 11px; line-height: 1.6; }
.report-transcript { margin-top: 12px; border-top: 1px solid #334155; padding-top: 10px; max-height: 320px; overflow-y: auto; }
.report-transcript > strong { font-size: 12px; color: #7dd3fc; }
.report-speech { padding: 6px 0; border-bottom: 1px dotted #243049; }
.report-speech:last-of-type { border-bottom: 0; }
.report-speech-head { display: flex; gap: 8px; align-items: center; }
.report-speaker { color: #c4b5fd; font-size: 11px; }
.report-speech-body { color: #cbd5e1; font-size: 11px; line-height: 1.7; white-space: pre-wrap; word-break: break-word; padding-top: 3px; }

.console-divider {
  width: 1px;
  height: 20px;
  background: #334155;
  margin: 0 4px;
}

.console-spacer { flex: 1; }

.round-info { color: #94a3b8; font-size: 11px; }

/* ---------------- 三栏 ---------------- */
.workspace {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
  padding-bottom: 31px;
}

.left-panel {
  width: 250px;
  flex-shrink: 0;
  padding: 16px 12px;
  background: #1f2937;
  border-right: 1px solid #374151;
  overflow-y: auto;
}

.center-panel {
  flex: 1;
  min-width: 0;
  min-height: 0;
  padding: 14px 16px;
  background: #111827;
  display: flex;
  flex-direction: column;
}

.canvas-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
  flex-shrink: 0;
}

.center-panel h3 { margin: 0; font-size: 14px; }

.legend {
  display: flex;
  gap: 12px;
  color: #9ca3af;
  font-size: 10px;
}

.legend span { display: inline-flex; align-items: center; gap: 4px; }

.lg {
  width: 8px;
  height: 8px;
  border-radius: 2px;
  display: inline-block;
}

.lg.pass { background: #3b82f6; }
.lg.verify { background: #52c41a; }
.lg.gate { background: #52c41a; transform: rotate(45deg); }
.lg.decision { background: #faad14; }
.lg.task { background: #22c55e; }

.canvas-host {
  position: relative;   /* 方案验证 HUD（VerifyHud）的定位锚点 */
  flex: 1;
  min-height: 0;
  overflow: hidden;
  border-radius: 8px;
  border: 1px solid #374151;
}

.right-panel {
  width: 360px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: #1f2937;
  border-left: 1px solid #374151;
}

.tab-bar {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  border-bottom: 1px solid #374151;
  background: #172033;
  flex-shrink: 0;
}

.tab-bar button {
  padding: 11px 5px;
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: #9ca3af;
  font-size: 12px;
  cursor: pointer;
  transition: 0.2s;
}

.tab-bar button:hover { color: #e5e7eb; background: #263449; }
.tab-bar button.active { color: #60a5fa; border-bottom-color: #3b82f6; }

.tab-content {
  padding: 16px;
  overflow-y: auto;
  flex: 1;
  min-height: 0;
}

.tab-page h3 { margin: 0 0 8px; font-size: 16px; }
.tab-description { margin: 0 0 18px; color: #9ca3af; font-size: 12px; }

.monitor-section { margin-bottom: 22px; }
.monitor-section h4 { margin: 0 0 12px; font-size: 13px; color: #d1d5db; }

.section-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 12px;
}

.section-heading strong { color: #60a5fa; }

.progress-track {
  width: 100%;
  height: 7px;
  overflow: hidden;
  border-radius: 10px;
  background: #374151;
}

.progress-fill {
  height: 100%;
  border-radius: 10px;
  background: #3b82f6;
  transition: width 0.3s ease;
}

.phase-fill { background: #10b981; }
/* 「待上游」折算后的阶段进度条：琥珀色，明确不是完成态 */
.phase-fill.gated { background: linear-gradient(90deg, #d97706, #f59e0b); }
.gate-tag {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 6px;
  border: 1px solid rgba(245, 158, 11, 0.55);
  border-radius: 999px;
  background: rgba(245, 158, 11, 0.14);
  color: #fbbf24;
  font-size: 10px;
}
.progress-caption { margin: 6px 0 0; color: #9ca3af; font-size: 11px; }
.phase-progress { margin-bottom: 15px; }

.status-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}

.status-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 11px;
  border: 1px solid #374151;
  border-radius: 7px;
  background: #172033;
}

.status-card strong { color: #60a5fa; font-size: 19px; }
.status-card span { color: #9ca3af; font-size: 11px; }

.pool-list { display: flex; flex-direction: column; gap: 6px; }

.pool-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border: 1px solid #2b3a52;
  border-radius: 6px;
  background: #172033;
  font-size: 11px;
  color: #cbd5e1;
}

.pool-type { width: 62px; color: #93c5fd; }
.pool-id { flex: 1; color: #94a3b8; }

.pool-state {
  padding: 1px 7px;
  border-radius: 10px;
  font-size: 10px;
}

.pool-state.idle { background: #064e3b; color: #6ee7b7; }
.pool-state.busy { background: #78350f; color: #fcd34d; }

.running-task {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 0;
  border-bottom: 1px solid #374151;
  font-size: 12px;
}

.running-label { margin-left: auto; color: #34d399; font-size: 10px; }

.activity-dot {
  width: 8px;
  height: 8px;
  flex-shrink: 0;
  border-radius: 50%;
  background: #60a5fa;
}

.activity-summary {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 11px;
  margin-bottom: 16px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #172033;
  font-size: 12px;
}

.activity-summary strong { color: #60a5fa; font-size: 17px; }

.activity-log { display: flex; gap: 10px; padding-bottom: 16px; }

.log-marker {
  width: 9px;
  height: 9px;
  margin-top: 4px;
  flex-shrink: 0;
  border-radius: 50%;
  background: #3b82f6;
}

.log-marker.done { background: #34d399; }
.log-marker.failed { background: #f87171; }
.log-marker.warn { background: #fbbf24; }
.log-marker.muted { background: #6b7280; }
.log-marker.info { background: #3b82f6; }

.log-content { flex: 1; min-width: 0; padding-bottom: 12px; border-bottom: 1px solid #374151; }
.log-header { display: flex; flex-direction: column; gap: 4px; }
.log-header strong { font-size: 12px; }
.log-header span { color: #9ca3af; font-size: 10px; }
.log-task { margin-top: 8px; color: #60a5fa; font-size: 11px; }

.log-detail {
  margin: 6px 0 0;
  color: #d1d5db;
  font-size: 11px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.activity-empty { padding: 30px 10px; text-align: center; }
.empty-icon { margin-bottom: 10px; color: #6b7280; font-size: 30px; }
.activity-empty p { color: #d1d5db; font-size: 13px; }
.activity-empty span { color: #9ca3af; font-size: 11px; line-height: 1.6; }

.graph-content {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
}

.graph-section {
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.graph-section-title { margin: 0; color: #9ca3af; font-size: 11px; letter-spacing: 1px; }
.graph-nodes { width: 100%; display: flex; flex-direction: column; gap: 7px; }

.graph-node {
  width: 100%;
  padding: 11px 10px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  border: 1px solid #4b5563;
  border-radius: 8px;
  background: #172033;
  color: #d1d5db;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.2s ease;
}

.graph-node:hover { border-color: #60a5fa; background: #263449; transform: translateY(-2px); }

.selected-node {
  border: 1px solid #3b82f6;
  background: #1e3a5f;
  color: #93c5fd;
  font-weight: bold;
  box-shadow: 0 0 12px #3b82f633;
  cursor: default;
}

.graph-arrow { color: #60a5fa; font-size: 18px; line-height: 1; }
.graph-node-name { font-size: 13px; font-weight: 600; }

.graph-node-status {
  padding: 2px 8px;
  border-radius: 12px;
  font-size: 10px;
  background: #374151;
  color: #d1d5db;
}

.status-done { background: #064e3b; color: #6ee7b7; }
.status-running { background: #1e3a8a; color: #93c5fd; }
.status-pending { background: #374151; color: #d1d5db; }
.status-ready { background: #4c1d95; color: #c4b5fd; }
.status-failed { background: #7f1d1d; color: #fca5a5; }
.status-review { background: #78350f; color: #fcd34d; }
.status-cancelled { background: #374151; color: #9ca3af; text-decoration: line-through; }

.empty-tip { color: #9ca3af; font-size: 12px; text-align: center; }

/* ---------------- AI 抽屉 ---------------- */
.chat-drawer {
  position: fixed;
  top: 58px;
  right: 0;
  bottom: 0;
  width: 380px;
  z-index: 40;
}

.slide-enter-active, .slide-leave-active { transition: transform 0.22s ease, opacity 0.22s; }
.slide-enter-from, .slide-leave-to { transform: translateX(24px); opacity: 0; }

/* ---------------- 弹窗 ---------------- */
.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  background: rgba(3, 7, 18, 0.6);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}

.modal {
  width: 440px;
  max-height: 86vh;
  overflow-y: auto;
  border: 1px solid #374151;
  border-radius: 10px;
  background: #1f2937;
  box-shadow: 0 20px 50px rgba(0, 0, 0, 0.5);
}

.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid #374151;
}

.modal-header h4 { margin: 0; font-size: 14px; }

.icon-btn {
  border: 0;
  background: transparent;
  color: #94a3b8;
  font-size: 14px;
  cursor: pointer;
}

.icon-btn:hover { color: #e5e7eb; }

.modal-body { padding: 16px; }

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 13px;
  color: #9ca3af;
  font-size: 12px;
}

.field input, .field select, .field textarea {
  width: 100%;
  padding: 8px 9px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #111827;
  color: #e5e7eb;
  font-family: inherit;
  font-size: 12px;
  outline: none;
}

.field input:focus, .field select:focus, .field textarea:focus { border-color: #60a5fa; }
.field textarea { resize: vertical; }

.field-row { display: flex; gap: 10px; }
.field-row .field { flex: 1; }

.check {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #cbd5e1;
  font-size: 12px;
  margin-bottom: 6px;
}

.confirm-text { color: #e5e7eb; font-size: 13px; line-height: 1.7; margin: 0 0 8px; }
.confirm-hint { color: #fbbf24; font-size: 12px; line-height: 1.6; margin: 0; }
.modal-error { margin: 8px 0 0; color: #fca5a5; font-size: 12px; line-height: 1.6; }

.modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 9px;
  padding: 12px 16px;
  border-top: 1px solid #374151;
}

.modal-footer button {
  padding: 8px 16px;
  border-radius: 6px;
  border: 0;
  font-size: 12px;
  cursor: pointer;
}

.modal-footer .ghost { background: #374151; color: #e5e7eb; }
.modal-footer .primary { background: #2563eb; color: #fff; }
.modal-footer .primary:disabled { opacity: 0.45; cursor: not-allowed; }

/* ---------------- 提示 ---------------- */
.toast {
  position: fixed;
  left: 50%;
  bottom: 24px;
  transform: translateX(-50%);
  z-index: 80;
  max-width: 70vw;
  padding: 10px 16px;
  border-radius: 8px;
  border: 1px solid #374151;
  background: #172033;
  color: #e5e7eb;
  font-size: 12px;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.4);
}

.toast.ok { border-color: #10b981; color: #6ee7b7; }
.toast.warn { border-color: #f59e0b; color: #fcd34d; }
.toast.error { border-color: #ef4444; color: #fca5a5; }

.live-status-bar { position: fixed; z-index: 1200; left: 0; right: 0; bottom: 0; display: flex; align-items: center; gap: 9px; min-height: 30px; box-sizing: border-box; padding: 5px 14px; border-top: 1px solid #334155; background: #0b1220; color: #cbd5e1; font-size: 11px; }
.status-indicator { width: 8px; height: 8px; border-radius: 50%; background: #64748b; flex: 0 0 auto; }
.status-running .status-indicator { background: #38bdf8; box-shadow: 0 0 8px #38bdf8; animation: status-pulse 1.2s infinite; }
.status-waiting .status-indicator { background: #f59e0b; }
.status-error .status-indicator { background: #ef4444; }
.status-idle .status-indicator { background: #34d399; }
.status-detail { color: #94a3b8; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.status-spacer { flex: 1; }
.status-divider { color: #475569; }
.status-gates { color: #fbbf24; }
@keyframes status-pulse { 50% { opacity: .45; } }
@media (max-width: 600px) { .live-status-bar { gap: 6px; padding-inline: 8px; } .status-detail { display: none; } }

.fade-enter-active, .fade-leave-active { transition: opacity 0.2s; }
.fade-enter-from, .fade-leave-to { opacity: 0; }

/* ==================== 主视图切换 ==================== */
.view-switch {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: 26px;
  margin-right: auto;
}

.view-switch button {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 13px;
  border: 1px solid #3b4a63;
  border-radius: 8px;
  background: #1b2437;
  color: #9ca3af;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
  transition: 0.18s;
}

.view-switch button:hover { border-color: #60a5fa; color: #dbeafe; background: #22304a; }
.view-switch button.active {
  border-color: #3b82f6;
  background: #1e3a5f;
  color: #bfdbfe;
  box-shadow: 0 0 12px rgba(59, 130, 246, 0.22);
}

.view-switch .vs-step {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 17px;
  height: 17px;
  border-radius: 50%;
  background: #374151;
  color: #cbd5e1;
  font-size: 10px;
}

.view-switch button.active .vs-step { background: #3b82f6; color: #fff; }

/* ==================== 视图 B：共识评审会 ==================== */
.meeting-view {
  flex: 1;
  min-height: 0;
  min-width: 0;
  width: 100%;
  display: flex;
  flex-direction: column;
  background: #111827;
}

.mv-steps {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 9px 20px;
  border-bottom: 1px solid #2b3a52;
  background: #131c2b;
  flex-shrink: 0;
}

.mv-steps button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border: 1px solid #3b4a63;
  border-radius: 6px;
  background: #1b2437;
  color: #9ca3af;
  font-size: 12px;
  cursor: pointer;
  transition: 0.18s;
}

.mv-steps button:hover:not(:disabled) { border-color: #60a5fa; color: #dbeafe; }
.mv-steps button.active { border-color: #3b82f6; background: #1e3a5f; color: #bfdbfe; }
.mv-steps button:disabled { opacity: 0.38; cursor: not-allowed; }
.mv-steps .ms-num { color: #60a5fa; font-size: 11px; }

.mv-framework {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #94a3b8;
  font-size: 11px;
}

.mv-framework i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #34d399;
  box-shadow: 0 0 8px #34d399;
}

.mv-body { flex: 1; min-height: 0; min-width: 0; width: 100%; padding: 16px 20px; }
/* 显式允许横向滚动：body 为 overflow:hidden，内层不声明 overflow-x 会被裁掉右半内容 */
.mv-scroll { overflow-y: auto; overflow-x: auto; }
.mv-no-pad { padding: 0; display: flex; flex-direction: column; }

.mv-input-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  gap: 14px;
  max-width: 1180px;
  margin: 0 auto;
}

.mv-panel {
  padding: 18px 20px;
  border: 1px solid #374151;
  border-radius: 10px;
  background: #1f2937;
}

.mv-panel h3 { margin: 0 0 6px; font-size: 15px; color: #e5e7eb; }
.mv-panel h3.mt { margin-top: 20px; }
.mv-desc { margin: 0 0 16px; color: #9ca3af; font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; }
.mv-desc b { color: #93c5fd; }

.mv-checks { margin: 4px 0 14px; }
.mv-actions { display: flex; gap: 10px; align-items: center; }

.mv-primary {
  padding: 9px 18px;
  border: 0;
  border-radius: 6px;
  background: #2563eb;
  color: #fff;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: 0.18s;
}

.mv-primary:hover:not(:disabled) { background: #3b82f6; box-shadow: 0 0 12px rgba(59, 130, 246, 0.4); }
.mv-primary:disabled { opacity: 0.4; cursor: not-allowed; }

.mv-ghost {
  padding: 9px 16px;
  border: 1px solid #3b4a63;
  border-radius: 6px;
  background: #1b2437;
  color: #cbd5e1;
  font-size: 12px;
  cursor: pointer;
}

.mv-ghost:hover { border-color: #60a5fa; color: #dbeafe; }
.mv-error { margin: 10px 0 0; color: #fca5a5; font-size: 12px; line-height: 1.6; }
.mv-hint { margin: 12px 0 0; color: #64748b; font-size: 11px; line-height: 1.7; }
.mv-hint b { color: #93c5fd; }

.mech { border: 1px solid #374151; border-radius: 8px; background: #172033; overflow: hidden; }
.mech-row {
  display: flex;
  gap: 10px;
  padding: 8px 11px;
  border-bottom: 1px dashed #2b3a52;
  font-size: 11px;
  color: #cbd5e1;
}
.mech-row:last-child { border-bottom: 0; }
.mech-k { width: 74px; flex-shrink: 0; color: #93c5fd; }

.mv-roles { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }
.mv-role {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border: 1px solid #374151;
  border-radius: 7px;
  background: #172033;
}
.mv-role b { color: #dbeafe; font-size: 12px; }
.mv-role small { color: #9ca3af; font-size: 10px; line-height: 1.5; }

.mech-flow { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11px; }
.mech-flow span {
  padding: 4px 8px;
  border: 1px solid #3b4a63;
  border-radius: 6px;
  background: #172033;
  color: #cbd5e1;
}
.mech-flow i { color: #60a5fa; font-style: normal; }

.mv-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 20px;
  border-bottom: 1px solid #374151;
  background: #172033;
  flex-shrink: 0;
  color: #9ca3af;
  font-size: 12px;
}
.mv-toolbar b { color: #60a5fa; }
.mv-filters { display: flex; gap: 8px; }
.mv-filters select {
  padding: 6px 9px;
  border: 1px solid #374151;
  border-radius: 6px;
  background: #111827;
  color: #e5e7eb;
  font-size: 11px;
  outline: none;
}
.mv-filters select:focus { border-color: #60a5fa; }

.mv-timeline { flex: 1; min-height: 0; overflow-y: auto; padding: 14px 20px; }
.mv-speech {
  border-left: 3px solid #374151;
  padding: 9px 13px;
  margin-bottom: 9px;
  border-radius: 0 8px 8px 0;
  background: #172033;
}
.mv-shead { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12px; }
.mv-rnd { color: #64748b; font-family: monospace; font-size: 11px; }
.mv-shead b { color: #e5e7eb; }
.mv-badge { color: #fff; border-radius: 4px; padding: 1px 7px; font-size: 10px; }
.mv-item { color: #64748b; font-family: monospace; font-size: 11px; }
.mv-sbody { margin-top: 6px; color: #cbd5e1; font-size: 11px; line-height: 1.75; overflow-wrap: anywhere; }

.mv-table-wrap { overflow-x: auto; }
.mv-table { width: 100%; border-collapse: collapse; font-size: 11px; }
.mv-table th {
  padding: 9px 10px;
  text-align: left;
  white-space: nowrap;
  background: #172033;
  color: #93c5fd;
  border-bottom: 1px solid #374151;
  font-weight: 600;
}
.mv-table td {
  padding: 9px 10px;
  border-bottom: 1px solid #374151;
  color: #cbd5e1;
  vertical-align: top;
  line-height: 1.6;
}
.mono { font-family: monospace; color: #94a3b8; }
.mv-pill { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 10px; white-space: nowrap; }
.mv-pill.st-resolved { background: #064e3b; color: #6ee7b7; }
.mv-pill.st-revised { background: #1e3a8a; color: #93c5fd; }
.mv-pill.st-open { background: #7f1d1d; color: #fca5a5; }
.mv-pill.st-adjudicated { background: #78350f; color: #fcd34d; }
.mv-pill.st-human_ruled { background: #064e3b; color: #6ee7b7; }

.mv-consensus { padding: 18px 20px; border-radius: 10px; border: 1px solid; margin-bottom: 14px; }
.mv-consensus.unanimous { border-color: #10b981; background: #0f2e25; }
.mv-consensus.ruling { border-color: #f59e0b; background: #33240c; }
.mv-consensus.human { border-color: #60a5fa; background: #10233d; }
.mv-consensus-title { font-size: 16px; font-weight: 700; margin-bottom: 8px; }
.mv-consensus.unanimous .mv-consensus-title { color: #6ee7b7; }
.mv-consensus.ruling .mv-consensus-title { color: #fcd34d; }
.mv-consensus.human .mv-consensus-title { color: #93c5fd; }
.mv-consensus p { margin: 5px 0; color: #e5e7eb; font-size: 12px; line-height: 1.7; }
.mv-consensus .mv-ruling { color: #fbbf24; }
.mv-consensus.human .mv-ruling { color: #bfdbfe; }
.mv-consensus .mv-note { color: #9ca3af; font-size: 11px; }

.mv-stats {
  display: grid;
  /* 最小列宽收窄：窄屏自动折行，不再把第 5 张卡片挤出可视区 */
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.mv-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid #374151;
  border-radius: 8px;
  background: #172033;
}
.mv-stat strong { color: #60a5fa; font-size: 22px; }
.mv-stat span { color: #9ca3af; font-size: 11px; overflow-wrap: anywhere; }

.mv-check-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 9px 0;
  border-bottom: 1px dashed #2b3a52;
}
.mv-check-row strong { color: #e5e7eb; font-size: 12px; }
.mv-check-row p { margin: 3px 0 0; color: #9ca3af; font-size: 11px; line-height: 1.6; }

.mv-details { margin-top: 14px; border: 1px solid #374151; border-radius: 8px; background: #1f2937; }
.mv-details summary { cursor: pointer; padding: 12px 16px; color: #dbeafe; font-size: 12px; font-weight: 600; }
.mv-pre {
  margin: 0;
  padding: 14px 16px;
  border-top: 1px solid #374151;
  color: #cbd5e1;
  font-size: 11px;
  line-height: 1.75;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 420px;
  overflow-y: auto;
}

.mv-doc {
  flex: 1;
  min-height: 0;
  margin: 0;
  padding: 18px 22px;
  overflow: auto;
  color: #cbd5e1;
  font-size: 11px;
  line-height: 1.8;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: #111827;
}

/* ==================== ⑤ 共识 SRS 可编辑 ==================== */
.mv-toolbar-wrap { flex-wrap: wrap; gap: 8px 12px; }
.edit-toolbar-right {
  display: flex; align-items: center; gap: 8px;
  margin-left: auto; flex-wrap: wrap;
}
.edit-select {
  padding: 6px 9px; border: 1px solid #374151; border-radius: 6px;
  background: #111827; color: #e5e7eb; font-size: 11px; outline: none;
}
.edit-select:focus { border-color: #60a5fa; }
.edit-state {
  padding: 2px 9px; border-radius: 10px; font-size: 10px; white-space: nowrap;
  border: 1px solid #3b4a63; background: #172033; color: #9ca3af;
}
.edit-state.pending_recheck { border-color: #f59e0b; background: #33240c; color: #fcd34d; }
.edit-state.rechecked { border-color: #10b981; background: #0f2e25; color: #6ee7b7; }
.edit-state.amend_blocked { border-color: #ef4444; background: #2a1414; color: #fca5a5; }

.edit-watermark {
  display: flex; align-items: center; gap: 12px; padding: 9px 20px;
  border-bottom: 1px solid rgba(245, 158, 11, 0.4);
  background: #33240c; color: #fcd34d; font-size: 11px; line-height: 1.6; flex-shrink: 0;
}
.edit-watermark span { flex: 1; min-width: 0; }
.edit-watermark.ok { border-bottom-color: rgba(16, 185, 129, 0.4); background: #0f2e25; color: #6ee7b7; }

.edit-parse {
  padding: 6px 20px; font-size: 11px; flex-shrink: 0;
  border-bottom: 1px solid #2b3a52;
}
.edit-parse b { color: #60a5fa; }
.edit-parse.ok { color: #9ca3af; background: #131c2b; }
.edit-parse.bad { color: #fca5a5; background: #2a1414; }

.edit-diff {
  display: grid; grid-template-columns: 1fr 1fr; gap: 10px;
  padding: 10px 20px; flex-shrink: 0; max-height: 260px;
}
.edit-diff > div { min-width: 0; display: flex; flex-direction: column; }
.edit-diff h4 { margin: 0 0 6px; font-size: 11px; color: #93c5fd; }
.edit-diff pre {
  flex: 1; min-height: 0; margin: 0; padding: 8px 10px; overflow: auto;
  border: 1px solid #374151; border-radius: 6px; background: #111827;
  color: #cbd5e1; font-size: 10px; line-height: 1.6;
  white-space: pre-wrap; overflow-wrap: anywhere;
}

.edit-struct { flex: 1; min-height: 0; overflow-y: auto; padding: 14px 20px; }
.edit-tip { margin: 0 0 12px; color: #94a3b8; font-size: 11px; line-height: 1.7; }
.edit-tip code, .edit-struct code {
  padding: 1px 4px; border-radius: 3px; background: #172033; color: #93c5fd; font-size: 10px;
}
.edit-fr {
  margin-bottom: 10px; padding: 12px 14px;
  border: 1px solid #374151; border-left: 3px solid #3b82f6;
  border-radius: 8px; background: #1f2937;
}
.edit-fr-head { display: flex; align-items: center; gap: 9px; margin-bottom: 8px; }
.edit-fr-id { flex-shrink: 0; color: #60a5fa; font-size: 11px; }
.edit-input, .edit-area {
  width: 100%; padding: 7px 9px;
  border: 1px solid #374151; border-radius: 6px;
  background: #111827; color: #e5e7eb;
  font-family: inherit; font-size: 12px; outline: none;
}
.edit-input { flex: 1; min-width: 0; }
.edit-area { resize: vertical; line-height: 1.6; }
.edit-input:focus, .edit-area:focus, .edit-source:focus { border-color: #60a5fa; }
.edit-extra { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.edit-chip {
  padding: 2px 8px; border: 1px solid #3b4a63; border-radius: 10px;
  background: #172033; color: #9ca3af; font-size: 10px; line-height: 1.6;
}
.edit-source {
  border: 0; border-top: 1px solid #2b3a52; outline: none;
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", monospace;
  font-size: 11px; line-height: 1.8; resize: none;
}
.edit-revs { flex-shrink: 0; max-height: 220px; overflow-y: auto; margin: 0 20px 14px; }
.edit-revs .mv-table td { font-size: 10px; }

/* ==================== ④ 真人裁决 ==================== */
.ms-badge {
  display: inline-block; min-width: 16px; padding: 0 5px; margin-left: 6px;
  border-radius: 9px; background: #b45309; color: #fff;
  font-size: 10px; line-height: 16px; text-align: center;
}
.adj-intro {
  padding: 16px 18px; margin-bottom: 14px;
  border: 1px solid #3b4a63; border-left: 3px solid #60a5fa;
  border-radius: 8px; background: #172033;
}
.adj-intro h3 { margin: 0 0 8px; font-size: 15px; color: #93c5fd; }
.adj-intro p { margin: 0; color: #cbd5e1; font-size: 11px; line-height: 1.8; }
.adj-intro b { color: #fcd34d; }
.adj-meta { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin-top: 12px; }
.adj-by { display: flex; align-items: center; gap: 8px; font-size: 11px; color: #94a3b8; }
.adj-by .edit-input { width: 180px; flex: none; }
.adj-progress { font-size: 11px; color: #94a3b8; }
.adj-progress b { color: #60a5fa; }
.adj-batch {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 10px 14px; margin-bottom: 12px;
  border: 1px solid #374151; border-radius: 8px; background: #131c2b;
  font-size: 11px; color: #94a3b8;
}
.adj-batch-tip { margin-left: auto; color: #64748b; font-size: 10px; }
.adj-card {
  padding: 13px 15px; margin-bottom: 11px;
  border: 1px solid #374151; border-left: 3px solid #f59e0b;
  border-radius: 8px; background: #1f2937;
}
.adj-card.done { border-left-color: #10b981; }
.adj-card-head { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; margin-bottom: 9px; }
.adj-id { color: #fbbf24; font-size: 12px; font-weight: 700; }
.adj-item { color: #e5e7eb; font-size: 12px; font-weight: 600; }
.adj-done-tag { margin-left: auto; color: #6ee7b7; font-size: 11px; }
.adj-line {
  display: flex; gap: 8px; margin-bottom: 5px;
  color: #cbd5e1; font-size: 11px; line-height: 1.75; overflow-wrap: anywhere;
}
.adj-line em { flex: none; min-width: 88px; color: #64748b; font-style: normal; }
.adj-line.muted { color: #94a3b8; }
.adj-choices {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 8px; margin: 10px 0 8px;
}
.adj-choice {
  position: relative; display: flex; flex-direction: column; gap: 2px;
  padding: 8px 10px 8px 28px; cursor: pointer;
  border: 1px solid #374151; border-radius: 7px; background: #111827;
}
.adj-choice input { position: absolute; left: 9px; top: 11px; accent-color: #60a5fa; }
.adj-choice b { font-size: 11px; color: #e5e7eb; }
.adj-choice small { font-size: 10px; color: #64748b; line-height: 1.5; }
.adj-choice.on { border-color: #60a5fa; background: #10233d; }
.adj-choice.on b { color: #93c5fd; }
.adj-choice.tone-reject.on { border-color: #f87171; background: #2a1414; }
.adj-choice.tone-reject.on b { color: #fca5a5; }
.adj-choice.tone-defer.on { border-color: #f59e0b; background: #33240c; }
.adj-choice.tone-defer.on b { color: #fcd34d; }
.adj-submit {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  padding: 12px 14px; margin-bottom: 14px;
  border: 1px solid #374151; border-radius: 8px; background: #131c2b;
}
.adj-submit-tip { flex: 1; min-width: 0; color: #94a3b8; font-size: 11px; }
.adj-record { margin-top: 4px; }
.adj-record-ops { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.adj-consensus-box {
  margin-top: 10px; padding: 9px 12px;
  border: 1px solid #3b4a63; border-radius: 7px; background: #131c2b;
  color: #cbd5e1; font-size: 11px; line-height: 1.7;
}
.adj-consensus-box b { color: #93c5fd; }
.adj-consensus-box .op-btn { margin-left: 10px; }

.mv-footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 20px;
  border-top: 1px solid #2b3a52;
  background: #131c2b;
  flex-shrink: 0;
}
.mv-footer-info { flex: 1; min-width: 0; color: #94a3b8; font-size: 11px; line-height: 1.6; }

/* ==================== v11：人工门禁 / DesignSpec / 错误路由 ==================== */
.gate-btn {
  border: 1px solid #b45309; background: #451a03; color: #fbbf24;
  border-radius: 7px; padding: 6px 12px; cursor: pointer; font-size: 12px;
  animation: gatePulse 1.8s infinite;
}
@keyframes gatePulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(251, 191, 36, .28); }
  50% { box-shadow: 0 0 0 5px rgba(251, 191, 36, 0); }
}
.route-banner {
  display: flex; align-items: center; gap: 10px;
  margin: 8px 18px 0; padding: 8px 12px;
  border: 1px solid #7f1d1d; border-left: 4px solid #ef4444;
  border-radius: 8px; background: #2a1114; color: #fecaca;
  font-size: 12px; line-height: 1.5;
}
.route-badge {
  flex-shrink: 0; background: #7f1d1d; color: #fff;
  border-radius: 5px; padding: 2px 7px; font-size: 11px; font-weight: 600;
}
.route-text { flex: 1; min-width: 0; }
.route-route { margin-left: 8px; color: #fbbf24; }
.route-reason { display: block; color: #fca5a5; font-size: 11px; margin-top: 2px; }
.route-link, .route-close {
  flex-shrink: 0; border: 1px solid #7f1d1d; background: transparent;
  color: #fecaca; border-radius: 5px; padding: 3px 8px; cursor: pointer;
}
.route-close { border: 0; font-size: 16px; padding: 0 4px; }

.gate-modal { max-width: 680px; width: min(680px, 94vw); }
.gate-item {
  border: 1px solid #334155; border-radius: 9px;
  padding: 12px; margin: 10px 0; background: #0f172a;
}
.gate-item-head { display: flex; justify-content: space-between; gap: 10px; color: #e2e8f0; }
.gate-role { color: #fbbf24; font-size: 11px; }
.gate-dod { color: #94a3b8; font-size: 12px; margin: 6px 0; }
.gate-checklist { margin: 6px 0 8px 18px; color: #cbd5e1; font-size: 12px; }
.gate-item textarea {
  width: 100%; background: #0b1120; color: #e2e8f0;
  border: 1px solid #334155; border-radius: 6px; padding: 7px 9px;
  font: inherit; font-size: 12px; resize: vertical;
}
.gate-actions { display: flex; gap: 8px; margin-top: 8px; }
.gate-actions .primary { background: #166534; border-color: #166534; }
.gate-actions .danger { background: #7f1d1d; border-color: #7f1d1d; color: #fff; }
.spec-modal { max-width: 860px; width: min(860px, 96vw); }
.spec-pre {
  max-height: 62vh; overflow: auto; background: #0b1120; color: #cbd5e1;
  border: 1px solid #334155; border-radius: 8px; padding: 12px;
  font-size: 11px; line-height: 1.55; white-space: pre-wrap; word-break: break-word;
}

/* ===== 4 步流水线：评审过程（Step 2）与门禁（Step 4）===== */
.mv-stat strong.ok { color: #34d399; }
.mv-stat strong.bad { color: #f87171; }
.mv-stat strong.warn { color: #fbbf24; }
.mv-desc.ok { color: #34d399; }

.mv-grounding { font-size: 12px; color: #cbd5e1; line-height: 1.7; }
.mv-evidence-row {
  display: flex; gap: 8px; padding: 3px 0; min-width: 0;
  border-top: 1px dashed #334155; font-size: 11px; color: #94a3b8;
}
.mv-evidence-row .mono { color: #60a5fa; flex-shrink: 0; }
.mv-evidence-row > span:last-child { min-width: 0; overflow-wrap: anywhere; }
.mv-risk-list { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; min-width: 0; }
.mv-risk-row {
  display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; min-width: 0;
  padding: 6px 9px; border-radius: 6px; overflow-wrap: anywhere;
  background: #3f1d1d; color: #fca5a5; font-size: 11px; line-height: 1.7;
}
.mv-risk-row > span:first-child { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.mv-risk-src { flex-shrink: 0; color: #fcd34d; font-size: 10px; }

.mv-speech-line {
  display: flex; gap: 8px; align-items: baseline;
  padding: 5px 0; border-bottom: 1px dashed #334155; font-size: 12px;
}
.mv-speaker { color: #e5e7eb; font-weight: 600; flex-shrink: 0; }
.mv-speech-text { color: #94a3b8; min-width: 0; flex: 1; word-break: break-word; overflow-wrap: anywhere; }

.mv-finding-list { margin-top: 8px; display: flex; flex-direction: column; gap: 6px; }
.mv-finding-row {
  display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap;
  padding: 7px 9px; border-radius: 6px; background: #0f172a;
  border: 1px solid #334155; font-size: 12px;
}
.mv-finding-target { color: #60a5fa; flex-shrink: 0; }
.mv-finding-summary { color: #e5e7eb; flex: 1; min-width: 0; overflow-wrap: anywhere; }
.mv-finding-fix { color: #34d399; }

.tech-doc-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0; }
.tech-doc-tab {
  padding: 5px 11px; border-radius: 6px; cursor: pointer;
  background: #0f172a; color: #cbd5e1; border: 1px solid #334155; font-size: 12px;
}
.tech-doc-tab.active { background: #1d4ed8; border-color: #1d4ed8; color: #fff; }
.tech-doc-view {
  max-height: 56vh; overflow: auto; background: #0b1120; color: #cbd5e1;
  border: 1px solid #334155; border-radius: 8px; padding: 12px;
  font-size: 11px; line-height: 1.6; white-space: pre-wrap; word-break: break-word;
  margin: 0;
}

.mv-gate-list, .mv-gate-issues { display: flex; flex-direction: column; gap: 6px; margin: 8px 0; }
.mv-gate-row {
  display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap;
  padding: 6px 9px; border-radius: 6px; background: #0f172a;
  border: 1px solid #334155; font-size: 12px;
}
.mv-gate-row .mono { color: #60a5fa; }
.mv-gate-msg { color: #fca5a5; }

.recheck-finding { margin-top: 4px; font-size: 12px; color: #fcd34d; }
.recheck-finding .mono { color: #60a5fa; }

/* ==================== v14：显示完整性 / 人工门证据 / 缺项补齐 / 审计 ==================== */
html, body, #app { height: 100%; height: 100dvh; }
#app { overflow: hidden; }

/* 评审视图底部留出固定状态栏高度，滚动区底部留白，操作按钮吸底可见 */
.meeting-view { padding-bottom: 34px; box-sizing: border-box; }
.mv-scroll { padding-bottom: 42px; }
.mv-actions {
  position: sticky; bottom: 0; z-index: 4;
  padding: 10px 0 8px;
  background: linear-gradient(180deg, rgba(17, 24, 39, 0) 0%, #111827 38%);
}

/* 弹窗不压到状态栏下方 */
.modal-mask { padding: 16px 20px 52px; box-sizing: border-box; }
.modal { max-height: calc(100dvh - 104px); }
.gate-wide { width: 1000px; max-width: 96vw; }
.gate-modal { display: flex; flex-direction: column; overflow: hidden; }
.gate-modal .modal-body { flex: 1; min-height: 0; overflow-y: auto; }
.gate-modal .modal-header, .gate-modal .modal-footer { flex-shrink: 0; }
.gate-body { padding-bottom: 26px; }

/* 顶部按钮 */
.bench-btn, .audit-btn {
  padding: 7px 13px; border-radius: 16px; font-size: 12px; cursor: pointer; transition: .2s;
  background: #0f2f3f; color: #a5f3fc; border: 1px solid #0ea5e9;
}
.bench-btn:hover, .audit-btn:hover { background: #0c4a6e; color: #fff; }

/* Benchmark 检查点横幅 */
.bench-notice {
  display: flex; align-items: center; gap: 12px;
  padding: 9px 18px; background: #3b2a07; border-bottom: 1px solid #b45309;
  color: #fde68a; font-size: 12px; flex-shrink: 0; z-index: 5;
}
.bn-dot { width: 8px; height: 8px; border-radius: 50%; background: #fbbf24; flex-shrink: 0; animation: status-pulse 1.2s infinite; }
.bn-text { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1; }
.bn-text strong { color: #fef3c7; }
.bn-text span { color: #fcd34d; opacity: .9; }
.bn-btn { padding: 6px 12px; border-radius: 6px; border: 0; background: #d97706; color: #fff; font-size: 12px; cursor: pointer; flex-shrink: 0; }
.bn-btn:hover { background: #f59e0b; }
.bn-close { background: transparent; border: 0; color: #fcd34d; cursor: pointer; font-size: 14px; }

/* 风险卡片（风险 / 影响 / 怎么补 / 可核验 / 状态） */
.mv-risk-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 6px; font-size: 12px; color: #fca5a5; font-weight: 600; }
.mv-risk-head-right { display: inline-flex; align-items: center; gap: 8px; }
.mv-fill-btn {
  padding: 5px 12px; border-radius: 6px; border: 1px solid #f59e0b;
  background: #451a03; color: #fde68a; font-size: 11px; cursor: pointer;
}
.mv-fill-btn:hover:not(:disabled) { background: #78350f; }
.mv-fill-btn:disabled { opacity: .55; cursor: not-allowed; }
.mv-risk-card {
  padding: 9px 11px; border-radius: 8px; border: 1px solid #7f1d1d;
  background: #2a1414; color: #fecaca; font-size: 12px; line-height: 1.7;
}
.mv-risk-card.filled { border-color: #166534; background: #0f2318; color: #bbf7d0; }
.mv-risk-title { display: flex; justify-content: space-between; gap: 10px; align-items: baseline; font-weight: 600; margin-bottom: 5px; }
.mv-risk-tag { font-size: 10px; padding: 1px 8px; border-radius: 10px; flex-shrink: 0; }
.mv-risk-tag.miss { background: #7f1d1d; color: #fecaca; }
.mv-risk-tag.ok { background: #14532d; color: #86efac; }
.mv-risk-grid { display: grid; grid-template-columns: 52px minmax(0, 1fr); gap: 3px 8px; font-size: 11px; }
.mv-risk-grid .k { color: #fcd34d; }
.mv-risk-card.filled .mv-risk-grid .k { color: #86efac; }
.mv-risk-grid .v { overflow-wrap: anywhere; }
.mv-risk-grid .v.how { color: #fef3c7; font-weight: 600; }
.mv-risk-card.filled .mv-risk-grid .v.how { color: #d1fae5; }

/* 缺项清单 */
.gap-row { margin-top: 8px; padding: 9px 11px; border-radius: 8px; background: #0f172a; border: 1px solid #334155; font-size: 12px; line-height: 1.7; }
.gap-row.missing { border-color: #92400e; }
.gap-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; }
.gap-id { color: #60a5fa; font-family: Consolas, monospace; }
.gap-cat { font-size: 10px; padding: 1px 7px; border-radius: 10px; background: #1e3a5f; color: #bfdbfe; }
.gap-title { color: #e5e7eb; font-weight: 600; flex: 1; min-width: 0; overflow-wrap: anywhere; }
.gap-state { font-size: 10px; color: #fbbf24; }
.gap-row:not(.missing) .gap-state { color: #34d399; }
.gap-line { color: #cbd5e1; overflow-wrap: anywhere; }
.gap-line b { color: #94a3b8; font-weight: 600; }
.gap-line.how { color: #fde68a; }
.gap-line.target { color: #94a3b8; font-size: 11px; }

/* ---- 调度图单节点 AI 修复与回退 ---- */
.graph-node-actions { display: flex; gap: 8px; margin-top: 8px; flex-wrap: wrap; }
.gn-btn { padding: 6px 11px; border-radius: 6px; border: 1px solid #334155; background: #1e293b; color: #cbd5e1; font-size: 12px; cursor: pointer; }
.gn-btn:hover { border-color: #60a5fa; color: #fff; }
.gn-btn.ai { background: #1d4ed8; border-color: #3b82f6; color: #fff; font-weight: 600; }
.gn-btn:disabled { opacity: .5; cursor: not-allowed; }
.graph-err { margin-top: 8px; font-size: 11px; color: #fca5a5; line-height: 1.5; }
.repair-card { margin-top: 10px; padding: 10px 12px; border-radius: 8px; background: #0f172a; border: 1px solid #3b82f6; font-size: 12px; line-height: 1.7; }
.repair-head { font-weight: 700; color: #93c5fd; margin-bottom: 6px; }
.repair-line { color: #cbd5e1; }
.repair-rollback { margin: 7px 0; padding: 7px 9px; border-radius: 6px; background: #1e3a8a; color: #dbeafe; font-weight: 600; }

.gap-filled-msg { margin-top: 10px; padding: 8px 10px; border-radius: 6px; background: #052e16; color: #86efac; font-size: 12px; }
.gap-artifact { display: inline-block; margin-left: 8px; font-family: Consolas, monospace; font-size: 11px; color: #a7f3d0; }

/* 人工门审批包 */
.gate-loading { padding: 10px 12px; margin-bottom: 10px; border-radius: 6px; background: #172033; color: #93c5fd; font-size: 12px; }
.gate-tabs { display: flex; gap: 8px; align-items: center; margin: 10px 0; flex-wrap: wrap; }
.gate-tabs button {
  padding: 6px 12px; border-radius: 6px; border: 1px solid #3b4a63; background: #0f172a;
  color: #cbd5e1; font-size: 12px; cursor: pointer;
}
.gate-tabs button.active { border-color: #3b82f6; background: #1e3a5f; color: #bfdbfe; }
.gate-tabs .gate-refresh { margin-left: auto; border-color: #f59e0b; background: #451a03; color: #fde68a; }
.gp-section { margin: 10px 0; padding: 10px 12px; border-radius: 8px; background: #111c2e; border: 1px solid #2b3a52; }
.gp-section h5 { margin: 0 0 8px; font-size: 12px; color: #93c5fd; }
.gp-list { display: flex; flex-direction: column; gap: 6px; }
.gp-row { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; font-size: 12px; color: #e5e7eb; line-height: 1.6; }
.gp-id { color: #60a5fa; flex-shrink: 0; }
.gp-name { color: #f3f4f6; font-weight: 600; }
.gp-meta { color: #94a3b8; font-size: 11px; overflow-wrap: anywhere; }
.gp-text { color: #cbd5e1; flex: 1; min-width: 0; overflow-wrap: anywhere; }
.gp-tag { font-size: 10px; padding: 1px 7px; border-radius: 10px; background: #334155; color: #e2e8f0; flex-shrink: 0; }
.gp-badge { font-size: 10px; padding: 1px 7px; border-radius: 10px; background: #334155; color: #e2e8f0; }
.gp-badge.ok { background: #14532d; color: #86efac; }
.gp-badge.bad { background: #7f1d1d; color: #fca5a5; }
.gp-badge.info { background: #1e3a5f; color: #bfdbfe; }
.gp-fails { margin-top: 8px; display: flex; flex-direction: column; gap: 4px; }
.gp-fail-row { font-size: 11px; color: #fca5a5; line-height: 1.6; }
.gp-kv { font-size: 12px; color: #cbd5e1; line-height: 1.8; }
.gp-kv b { color: #94a3b8; }
.gp-note { margin: 6px 0 0; font-size: 11px; color: #94a3b8; }
.gp-action-row { font-size: 12px; line-height: 1.8; padding: 5px 8px; border-radius: 6px; margin-top: 4px; }
.gp-action-row.ok { background: #052e16; color: #bbf7d0; }
.gp-action-row.warn { background: #3b2a07; color: #fde68a; }
.gp-action-row.bad { background: #3f1518; color: #fecaca; }
.gate-approver-row { display: flex; align-items: center; gap: 8px; margin: 10px 0 6px; font-size: 12px; color: #94a3b8; }
.gate-approver-row input { width: 180px; padding: 5px 8px; border-radius: 5px; border: 1px solid #374151; background: #0f172a; color: #e5e7eb; font-size: 12px; }
.gate-actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 8px; }
.gate-actions .danger-ghost { background: transparent; border: 1px solid #ef4444; color: #fca5a5; padding: 7px 14px; border-radius: 6px; cursor: pointer; font-size: 12px; }
.gate-actions .danger-ghost:hover:not(:disabled) { background: #7f1d1d; color: #fff; }

/* 审计台账 */
.audit-modal { width: 980px; max-width: 96vw; display: flex; flex-direction: column; overflow: hidden; }
.audit-modal .modal-body { flex: 1; min-height: 0; overflow-y: auto; }
.audit-summary { margin: 8px 0 12px; padding: 8px 10px; border-radius: 6px; background: #0f172a; border: 1px solid #334155; font-size: 12px; color: #93c5fd; }
.audit-card { margin-bottom: 8px; padding: 9px 11px; border-radius: 8px; background: #111c2e; border: 1px solid #2b3a52; cursor: pointer; }
.audit-card:hover { border-color: #60a5fa; }
.audit-card-head { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; font-size: 12px; }
.audit-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-top: 10px; }
.audit-cell { display: flex; flex-direction: column; gap: 3px; padding: 7px 9px; border-radius: 6px; background: #0b1220; border: 1px solid #1f2b3f; font-size: 12px; }
.audit-cell.wide { grid-column: 1 / -1; }
.audit-cell span { color: #94a3b8; font-size: 11px; }
.audit-cell b { color: #e5e7eb; font-weight: 500; overflow-wrap: anywhere; line-height: 1.6; }
.audit-cell small { color: #94a3b8; font-weight: 400; }
.audit-tl { font-size: 11px; color: #cbd5e1; line-height: 1.7; }

/* ========== v13.2 视觉统一与显示完整性 ========== */
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; }
.header { box-shadow: 0 1px 0 rgba(148,163,184,.08), 0 4px 16px rgba(0,0,0,.18); position: relative; z-index: 6; }
.header-right { gap: 8px; flex-wrap: nowrap; overflow-x: auto; scrollbar-width: thin; padding: 4px 0; }
.header-right button {
  flex-shrink: 0;
  padding: 7px 12px;
  border-radius: 8px;
  border: 1px solid #334155;
  background: #1e293b;
  color: #cbd5e1;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background .15s, border-color .15s, color .15s, box-shadow .15s;
}
.header-right button:hover { background: #27364d; border-color: #60a5fa; color: #fff; }
.header-right .ai-btn { border-color: #3b82f6; background: #1e3a5f; color: #bfdbfe; }
.header-right .ai-btn:hover, .header-right .ai-btn.active { background: #2563eb; color: #fff; }
.header-right .hist-btn { border-color: #7c3aed; color: #ddd6fe; }
.header-right .hist-btn:hover { background: #6d28d9; color: #fff; box-shadow: none; }
.header-right .test-btn { border-color: #059669; color: #a7f3d0; }
.header-right .test-btn:hover { background: #047857; color: #fff; box-shadow: none; }
.header-right .preview-btn, .header-right .audit-btn, .header-right .bench-btn { border-color: #0284c7; color: #bae6fd; }
.header-right .preview-btn:hover, .header-right .audit-btn:hover, .header-right .bench-btn:hover { background: #0369a1; color: #fff; }
.header-right .gate-btn { border-color: #f59e0b; background: #78350f; color: #fef3c7; font-weight: 600; }
.header-right .gate-btn:hover { background: #b45309; color: #fff; }
.version { flex-shrink: 0; background: #1e293b; }
.conn { flex-shrink: 0; white-space: nowrap; }
.view-switch button { font-weight: 500; }
/* 细滚动条，避免粗白条破坏深色界面 */
::-webkit-scrollbar { width: 8px; height: 8px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: #334155; border-radius: 999px; }
::-webkit-scrollbar-thumb:hover { background: #475569; }
@media (max-width: 1380px) {
  .header { padding: 0 14px; }
  .brand span { display: none; }
  .header h2 { font-size: 17px; }
}
</style>

