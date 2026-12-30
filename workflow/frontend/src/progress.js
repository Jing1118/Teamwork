/**
 * progress.js —— 阶段进度折算（修复「新加任务未执行，后面阶段却显示 100%」）
 *
 * 规则（只影响展示，不改任务状态与后端数据）：
 *   1) 阶段基础百分比 = 该阶段 done / total（与原逻辑一致）；
 *   2) 若某阶段自身任务已全部完成（done/cancelled），但排在它前面的阶段
 *      还有未完成任务（例如刚在阶段二插入了一个 pending 任务），
 *      则该阶段不能按「完成」展示 —— 按「每个未完成上游任务扣 10%、最多扣 20%」
 *      折算成 90% / 80%，并标记 gated=true，用于界面上的「待上游」提示。
 */

const SETTLED = ['done', 'cancelled']
const UNSETTLED = ['pending', 'ready', 'claimed', 'running', 'review', 'failed']

const isSettled = (task) => SETTLED.includes(task.status)

/**
 * @param {Array<{id:string, phase?:string, status:string}>} tasks
 * @returns 阶段进度数组（保持首次出现顺序）：
 *   [{ name, total, completed, tasks, percentage, gated, blockedUpstream, hint }]
 */
export function computePhaseProgress(tasks = []) {
  const order = []
  const groups = new Map()

  tasks.forEach((task) => {
    const name = task.phase || '未分组'
    if (!groups.has(name)) {
      groups.set(name, { name, total: 0, completed: 0, tasks: [] })
      order.push(name)
    }
    const group = groups.get(name)
    group.total++
    if (isSettled(task)) group.completed++
    group.tasks.push(task)
  })

  // 累计：每个阶段之前（含更早阶段）尚未收尾的任务数
  let unsettledBefore = 0
  const blockedMap = {}
  order.forEach((name) => {
    blockedMap[name] = unsettledBefore
    const group = groups.get(name)
    unsettledBefore += group.tasks.filter((t) => UNSETTLED.includes(t.status)).length
  })

  return order.map((name) => {
    const group = groups.get(name)
    const allSettled = group.tasks.every(isSettled)
    const base = group.total ? Math.round((group.completed / group.total) * 100) : 0
    const blockedUpstream = blockedMap[name]

    let percentage = base
    let gated = false
    if (allSettled && blockedUpstream > 0) {
      // 本阶段任务全绿，但上游还有未完成任务 → 不能显示 100%
      percentage = Math.max(80, 100 - Math.min(20, blockedUpstream * 10))
      gated = true
    }

    return {
      ...group,
      percentage,
      gated,
      blockedUpstream,
      hint: gated
        ? `本阶段任务已全部完成，但上游还有 ${blockedUpstream} 个任务未执行，暂不计为完成`
        : ''
    }
  })
}

export default computePhaseProgress
