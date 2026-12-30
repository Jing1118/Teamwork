import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import http from 'node:http'

/**
 * 前后端连接：动态反向代理 /api → 真正活着的后端端口。
 *
 * 背景：后端 main.py 默认端口是 8000（--port 可改），历史交付环境曾用 8010。
 * 固定写死一个 target 会导致「后端起在 8000、代理却指向 8010」→ /api/health
 * 连不上、界面显示「连不上后端」。Vite 内置 proxy 的 router 选项在 Vite 5
 * 不生效，所以这里用自建中间件：每个请求都探测端口，后端晚启动 / 换端口 /
 * 重启都能自动跟上，无需重启 Vite、无需记环境变量。
 */
const HOST = '127.0.0.1'
const CANDIDATES = [8000, 8010, 8001, 8080]

function parseExplicit() {
  const raw = process.env.VITE_PROXY_TARGET
  if (!raw) return null
  try {
    const u = new URL(raw)
    return { host: u.hostname, port: Number(u.port) || (u.protocol === 'https:' ? 443 : 80) }
  } catch {
    return null
  }
}
const EXPLICIT = parseExplicit()

function isAlive(port, host) {
  // 不能只做 TCP connect：后端刚启动时端口已监听但还没就绪，
  // 这时转发过去会立刻失败。用 /api/health 确认是真正可用的后端。
  return new Promise((resolve) => {
    let settled = false
    const done = (ok) => {
      if (settled) return
      settled = true
      resolve(ok)
    }
    const req = http.request({
      hostname: host,
      port,
      path: '/api/health',
      method: 'GET',
      // 后端跑真实模型长任务时 health 可能排队，800ms 太容易误判「后端没开」
      timeout: 1500
    }, (res) => {
      let raw = ''
      res.setEncoding('utf8')
      res.on('data', (chunk) => { raw += chunk })
      res.on('end', () => {
        try {
          const j = JSON.parse(raw)
          done(res.statusCode === 200 && j.ok === true)
        } catch {
          done(false)
        }
      })
    })
    req.on('error', () => done(false))
    req.on('timeout', () => { req.destroy(); done(false) })
    req.end()
  })
}

let cache = { host: HOST, port: 0, at: 0 }
async function resolveTarget(force = false) {
  if (EXPLICIT) return EXPLICIT
  if (!force && cache.port && Date.now() - cache.at < 1000) return cache
  for (const port of CANDIDATES) {
    if (await isAlive(port, HOST)) {
      cache = { host: HOST, port, at: Date.now() }
      return cache
    }
  }
  // 后端还没起来：先回落默认端口，下次请求会重新探测
  cache = { host: HOST, port: CANDIDATES[0], at: Date.now() }
  return cache
}

/** 先缓存请求体，转发中断时才能用同一份 body 重试（req.pipe 只能消费一次）。 */
function readBody(req) {
  return new Promise((resolve) => {
    const chunks = []
    let size = 0
    req.on('data', (c) => {
      size += c.length
      if (size <= 4 * 1024 * 1024) chunks.push(c)
    })
    req.on('end', () => resolve(Buffer.concat(chunks)))
    req.on('error', () => resolve(Buffer.concat(chunks)))
  })
}

function forward(req, res, target, body) {
  return new Promise((resolve) => {
    const headers = { ...req.headers, host: `${target.host}:${target.port}` }
    delete headers['content-length']
    if (body.length) headers['content-length'] = String(body.length)
    const upstream = http.request({
      hostname: target.host,
      port: target.port,
      path: req.url,
      method: req.method,
      headers
    }, (up) => {
      res.statusCode = up.statusCode || 502
      for (const [key, value] of Object.entries(up.headers)) {
        if (value !== undefined) res.setHeader(key, value)
      }
      up.pipe(res)
      up.on('end', () => resolve(true))
      up.on('error', () => resolve(false))
    })
    upstream.on('error', () => resolve(false))
    // /api/run 会跑真实模型建图 + 方案验证，实测可超过 30s。
    // 前端 runFromDoc 超时是 300s，这里留一点余量，避免代理先把请求掐断后误报“无法连接后端”。
    upstream.setTimeout(660000, () => upstream.destroy())
    if (body.length) upstream.write(body)
    upstream.end()
  })
}

async function apiHandler(req, res, next) {
  if (!req.url || !req.url.startsWith('/api')) return next()
  try {
    const body = (req.method === 'GET' || req.method === 'HEAD')
      ? Buffer.alloc(0) : await readBody(req)
    let target = await resolveTarget()
    let ok = await forward(req, res, target, body)
    // 转发中断不等于「后端没开」：强制重探一次并用同一份 body 重试，
    // 避免后端重启 / 长任务排队造成的单次抖动被误报成连接失败。
    if (!ok && !res.headersSent) {
      target = await resolveTarget(true)
      ok = await forward(req, res, target, body)
    }
    if (!ok && !res.headersSent) {
      cache = { host: HOST, port: 0, at: 0 }   // 下个请求强制重探
      res.statusCode = 503
      res.setHeader('Content-Type', 'application/json; charset=utf-8')
      res.end(JSON.stringify({
        ok: false,
        error: `代理转发失败：后端 ${target.host}:${target.port} 未响应或连接中断（已探测端口 ${CANDIDATES.join('、')}）。请确认 python main.py 在 8000 运行；若后端刚重启或正在跑长任务，稍后重试；换过端口用 VITE_PROXY_TARGET 指定。`
      }))
    }
  } catch (err) {
    if (!res.headersSent) {
      res.statusCode = 502
      res.setHeader('Content-Type', 'application/json; charset=utf-8')
      res.end(JSON.stringify({ ok: false, error: `代理转发失败：${err.message}` }))
    }
  }
}

function dynamicBackendProxy() {
  return {
    name: 'dynamic-backend-proxy',
    configureServer(server) {
      server.middlewares.use(apiHandler)
    },
    configurePreviewServer(server) {
      server.middlewares.use(apiHandler)
    }
  }
}

export default defineConfig(async () => {
  const initial = await resolveTarget()

  return {
    plugins: [vue(), dynamicBackendProxy()],
    // 注入前端，让「连不上后端」的提示能显示当前实际使用的后端地址
    define: {
      __BACKEND_TARGET__: JSON.stringify(`http://${initial.host}:${initial.port}`)
    },
    server: {
      host: '0.0.0.0',
      port: 5173,
      open: true
    },
    preview: {
      host: '0.0.0.0',
      port: 4173
    }
  }
})
