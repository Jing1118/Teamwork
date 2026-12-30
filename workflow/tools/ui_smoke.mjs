/**
 * ui_smoke.mjs —— F 的端到端界面冒烟测试（CDP 驱动无头 Edge）
 *
 * 用法：
 *   1) 先启动后端：cd backend && python main.py --port 8000
 *   2) 先启动前端：cd frontend && npm run dev        （或 npm run preview）
 *   3) node tools/ui_smoke.mjs http://127.0.0.1:5173 http://127.0.0.1:9333
 *
 * 它做的事：连上无头浏览器的 CDP，检查 18 个任务渲染、点开 AI 面板、
 * 发一句「重做 T-007」、再点「开始调度」，把控制台异常和每步结果打印出来。
 */
const PAGE_URL = process.argv[2] || 'http://127.0.0.1:4173/'
const CDP = process.argv[3] || 'http://127.0.0.1:9333'
const SHOT_PATH = process.argv[4] || 'ui-smoke.png'

import { writeFileSync } from 'node:fs'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function getTarget() {
  for (let i = 0; i < 40; i++) {
    try {
      const list = await (await fetch(`${CDP}/json/list`)).json()
      const page = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl)
      if (page) return page
    } catch {
      /* browser not ready */
    }
    await sleep(250)
  }
  throw new Error('无法连接 CDP，请确认 Edge 已用 --remote-debugging-port 启动')
}

function connect(url) {
  const ws = new WebSocket(url)
  let id = 0
  const pending = new Map()
  const listeners = []

  ws.addEventListener('message', (event) => {
    const msg = JSON.parse(event.data)
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id)
      pending.delete(msg.id)
      msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result)
    } else if (msg.method) {
      listeners.forEach((fn) => fn(msg))
    }
  })

  const ready = new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve)
    ws.addEventListener('error', reject)
  })

  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const msgId = ++id
      pending.set(msgId, { resolve, reject })
      ws.send(JSON.stringify({ id: msgId, method, params }))
    })

  return { ready, send, on: (fn) => listeners.push(fn), close: () => ws.close() }
}

async function main() {
  const target = await getTarget()
  const cdp = connect(target.webSocketDebuggerUrl)
  await cdp.ready

  const errors = []
  cdp.on((msg) => {
    if (msg.method === 'Runtime.exceptionThrown') {
      errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text)
    }
    if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      errors.push(msg.params.args.map((a) => a.value ?? a.description).join(' '))
    }
  })

  await cdp.send('Runtime.enable')
  await cdp.send('Page.enable')
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: 1600,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false
  })
  await cdp.send('Page.navigate', { url: PAGE_URL })
  await sleep(3000)

  const evaluate = async (expression) => {
    const result = await cdp.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true
    })
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || 'evaluate failed')
    }
    return result.result.value
  }

  const checks = []
  const check = (name, ok, detail = '') => {
    checks.push({ name, ok, detail })
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  |  ${detail}` : ''}`)
  }

  const taskCount = await evaluate("document.querySelectorAll('.task-item').length")
  check('左侧面板渲染 18 个任务', taskCount === 18, `task-item=${taskCount}`)

  const nodeCount = await evaluate("document.querySelectorAll('.vue-flow__node').length")
  check('画布渲染节点（18 任务 + 起止 + 阶段背景）', nodeCount >= 25, `nodes=${nodeCount}`)

  const online = await evaluate("document.querySelector('.conn')?.textContent.trim()")
  check('顶部显示后端在线', String(online).includes('在线'), String(online))

  const selected = await evaluate("document.querySelector('.detail-panel .task-id')?.textContent")
  check('右侧详情面板自动选中任务', Boolean(selected), String(selected))

  // 打开 AI 面板并发送一句指令
  await evaluate("document.querySelector('.ai-btn').click()")
  await sleep(400)
  const chatOpen = await evaluate("Boolean(document.querySelector('.chat-panel'))")
  check('AI 对话面板可以打开', chatOpen)

  await evaluate(`
    (() => {
      const ta = document.querySelector('.chat-input textarea')
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set
      setter.call(ta, '重做 T-007')
      ta.dispatchEvent(new Event('input', { bubbles: true }))
      return true
    })()
  `)
  await sleep(300)
  await evaluate("document.querySelector('.chat-input button').click()")
  await sleep(2200)

  const aiReply = await evaluate(`
    (() => {
      const bubbles = [...document.querySelectorAll('.bubble-row.ai .bubble-text')]
      return bubbles.length ? bubbles[bubbles.length - 1].textContent.trim() : ''
    })()
  `)
  check('AI 指令得到后端回复', aiReply.includes('重做') && aiReply.includes('T-007'), aiReply.slice(0, 60))

  const affected = await evaluate("document.querySelectorAll('.vue-flow__node.node-affected').length")
  check('画布高亮受影响节点（affected 闭包）', affected > 0, `highlighted=${affected}`)

  // 留一张「AI 改流程 + 高亮」的截图给报告用
  const shot = await cdp.send('Page.captureScreenshot', { format: 'png' })
  writeFileSync(SHOT_PATH, Buffer.from(shot.data, 'base64'))
  console.log(`截图已保存：${SHOT_PATH}`)

  // 关掉聊天，跑一遍调度
  await evaluate("document.querySelector('.chat-drawer .icon-btn')?.click()")
  await evaluate("[...document.querySelectorAll('.op-btn')].find(b => b.textContent.includes('开始调度'))?.click()")
  await sleep(6000)

  const progress = await evaluate("document.querySelector('.percentage')?.textContent.trim()")
  const donePct = parseInt(String(progress), 10)
  check('调度推进后总进度 > 0', donePct > 0, `progress=${progress}`)

  // 切到 Activity Tab 看事件流
  await evaluate(`[...document.querySelectorAll('.tab-bar button')].find(b => b.textContent.includes('Activity'))?.click()`)
  await sleep(600)
  const activity = await evaluate("document.querySelectorAll('.activity-log').length")
  check('Activity 事件流有记录（C 的 EventBus）', activity > 0, `logs=${activity}`)

  // 再补两张截图：Activity 事件流 / Flow Monitor（含智能体池）
  const saveShot = async (suffix) => {
    const data = await cdp.send('Page.captureScreenshot', { format: 'png' })
    writeFileSync(SHOT_PATH.replace(/\.png$/, `${suffix}.png`), Buffer.from(data.data, 'base64'))
  }
  await saveShot('-activity')

  await evaluate(`[...document.querySelectorAll('.tab-bar button')].find(b => b.textContent.includes('Flow Monitor'))?.click()`)
  await sleep(700)
  await saveShot('-monitor')
  console.log(`截图已保存：${SHOT_PATH}(-activity / -monitor)`)

  console.log('\n控制台错误：', errors.length ? errors.slice(0, 5).join('\n') : '无')
  const failed = checks.filter((c) => !c.ok).length
  console.log(`\n结果：PASS ${checks.length - failed} / FAIL ${failed}`)

  cdp.close()
  process.exit(failed ? 1 : 0)
}

main().catch((error) => {
  console.error('SMOKE ERROR:', error.message)
  process.exit(1)
})
