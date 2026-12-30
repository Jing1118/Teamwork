/* 社团活动中心 · 单页应用（真实接口：/api/user_account/*、/api/activity_management、/api/registration/*、/api/attendance/*） */
(function () {
  'use strict'

  /* ============ 图标 ============ */
  var ICON_PATHS = {
    grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    ticket: '<path d="M3 9a2 2 0 0 0 0 6v2a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-2a2 2 0 0 1 0-6V7a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2z"/><path d="M13 5v2M13 11v2M13 17v2"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/>',
    clipboard: '<rect x="8" y="3" width="8" height="4" rx="1"/><path d="M8 5H6a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/><path d="M9 12h6M9 16h4"/>',
    'check-circle': '<circle cx="12" cy="12" r="9"/><path d="m9 12 2 2 4-4"/>',
    'bar-chart': '<path d="M3 21h18M6 21V10M11 21V4M16 21v-7M21 21V8"/>',
    logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5M21 12H9"/>',
    refresh: '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    pin: '<path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0z"/><circle cx="12" cy="10" r="2.5"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    users: '<path d="M17 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9.5" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    trash: '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/>',
    x: '<path d="M18 6 6 18M6 6l12 12"/>',
    alert: '<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16.6v.01"/>',
    check: '<path d="m5 12 4.5 4.5L19 7"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.01"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
    spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8"/>',
    'arrow-right': '<path d="M5 12h14M13 6l6 6-6 6"/>',
    power: '<path d="M12 4v8"/><path d="M6.3 6.3a8 8 0 1 0 11.4 0"/>'
  }
  function icon(name, size) {
    var s = size || 18
    return '<svg width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICON_PATHS[name] || '') + '</svg>'
  }

  /* ============ 工具 ============ */
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
    })
  }
  function num(v) { var n = Number(v); return isNaN(n) ? null : n }
  function fmtTime(raw) {
    var s = String(raw == null ? '' : raw).replace('T', ' ').trim()
    return s.length >= 16 ? s.slice(0, 16) : s
  }
  function parseDate(raw) {
    if (!raw) return null
    var t = Date.parse(String(raw).replace(' ', 'T'))
    return isNaN(t) ? null : new Date(t)
  }
  function dateParts(raw) {
    var d = parseDate(raw)
    if (!d) return { d: '--', m: '待定' }
    return { d: ('0' + d.getDate()).slice(-2), m: (d.getMonth() + 1) + '月' }
  }
  function initialOf(s) { return String(s || '?').trim().slice(0, 1).toUpperCase() || '?' }
  function makeCaptcha() {
    var chars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789', out = ''
    for (var i = 0; i < 4; i++) out += chars[Math.floor(Math.random() * chars.length)]
    return out
  }

  /* ============ 状态 ============ */
  var state = {
    user: null,
    view: 'dashboard',
    activities: [],
    registrations: [],
    attendances: [],
    loading: false,
    online: true,
    filter: '',
    statusFilter: 'all',
    authTab: 'login',
    authError: '',
    authBusy: false,
    captcha: makeCaptcha(),
    loginStudent: '',
    regStudent: '',
    modal: null,
    pendingConfirm: null,
    saving: false,
    confirmBusy: false
  }
  var STORAGE_KEY = 'clubhub.currentUser.v1'

  /* ============ 请求 ============ */
  function api(path, opts) {
    opts = opts || {}
    var init = { method: opts.method || 'GET', headers: {} }
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(opts.body)
    }
    return fetch(path, init).then(function (res) {
      return res.text().then(function (text) {
        var data = {}
        try { data = text ? JSON.parse(text) : {} } catch (e) { data = { raw: text } }
        state.online = true
        if (!res.ok || data.ok === false) {
          var err = new Error(data.error || ('请求失败（HTTP ' + res.status + '）'))
          err.status = res.status
          throw err
        }
        return data
      })
    }, function () {
      state.online = false
      throw new Error('无法连接服务，请确认后端已启动')
    })
  }

  function toast(msg, type) {
    type = type || 'ok'
    var box = document.getElementById('toasts')
    if (!box) return
    var el = document.createElement('div')
    el.className = 'toast ' + type
    var ic = type === 'err' ? 'alert' : (type === 'info' ? 'info' : 'check')
    el.innerHTML = '<span class="t-ic">' + icon(ic, 17) + '</span><span>' + esc(msg) + '</span>'
    box.appendChild(el)
    setTimeout(function () {
      el.classList.add('out')
      setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el) }, 240)
    }, 3200)
  }

  /* ============ 数据 ============ */
  function myRegs() {
    if (!state.user) return []
    return state.registrations.filter(function (r) { return String(r.student_id) === String(state.user.student_id) })
  }
  function regCount(aid) {
    return state.registrations.filter(function (r) { return num(r.activity_id) === num(aid) }).length
  }
  function isRegistered(aid) {
    if (!state.user) return false
    return state.registrations.some(function (r) {
      return num(r.activity_id) === num(aid) && String(r.student_id) === String(state.user.student_id)
    })
  }
  function attendanceOf(aid) {
    if (!state.user) return null
    return state.attendances.find(function (a) {
      return num(a.activity_id) === num(aid) && String(a.student_id) === String(state.user.student_id)
    }) || null
  }
  function isChecked(aid) { return !!attendanceOf(aid) }
  function activityById(id) {
    return state.activities.find(function (a) { return num(a.id) === num(id) }) || null
  }
  function statusClass(st) {
    if (st === '活跃') return 'st-active'
    if (st === '已结束') return 'st-ended'
    if (st === '取消') return 'st-cancel'
    return 'st-draft'
  }
  function statusBadge(st) {
    return '<span class="badge ' + statusClass(st) + '">' + esc(st || '未知') + '</span>'
  }
  function capPct(a) {
    var cap = num(a.capacity) || 0
    if (cap <= 0) return 0
    return Math.min(100, Math.round(regCount(a.id) / cap * 100))
  }
  function sortedActivities() {
    return state.activities.slice().sort(function (a, b) {
      var ta = parseDate(a.start_time), tb = parseDate(b.start_time)
      return (ta ? ta.getTime() : 0) - (tb ? tb.getTime() : 0)
    })
  }

  function refresh(silent) {
    if (!state.user) return Promise.resolve()
    if (!silent) state.loading = true
    return Promise.all([
      api('/api/activity_management'),
      api('/api/registration'),
      api('/api/attendance/list')
    ]).then(function (res) {
      state.activities = (res[0] && res[0].items) || []
      state.registrations = (res[1] && res[1].items) || []
      state.attendances = (res[2] && res[2].items) || []
      state.loading = false
      if (state.modal && state.modal.type === 'activity') return
      render()
    }).catch(function (e) {
      state.loading = false
      if (!silent) toast(e.message, 'err')
      render()
    })
  }

  /* ============ 渲染：登录/注册 ============ */
  function authHTML() {
    var tab = state.authTab
    var heroPoints = [
      { ic: 'ticket', b: '活动广场', s: '浏览社团活动，名额实时可见，在线一键报名' },
      { ic: 'shield', b: '账号安全', s: 'PBKDF2 加盐哈希存储密码，连续 5 次失败自动锁定' },
      { ic: 'check-circle', b: '签到与记录', s: '已报名活动可现场签到，报名/取消/签到全程可查' }
    ]
    var points = heroPoints.map(function (p) {
      return '<div class="hero-point"><span class="hp-ic">' + icon(p.ic, 16) + '</span><div><b>' + p.b + '</b><small>' + p.s + '</small></div></div>'
    }).join('')
    return '' +
      '<div class="auth-wrap">' +
        '<section class="auth-hero">' +
          '<div class="hero-brand"><span class="hero-logo">' + icon('spark', 19) + '</span>社团活动中心</div>' +
          '<h1 class="hero-title">让每一场社团活动<br /><span>报名与签到更简单</span></h1>' +
          '<p class="hero-sub">面向学生与社团管理者的活动报名平台：发布活动、在线报名、名额实时校验、取消释放名额、现场签到一站式完成。</p>' +
          '<div class="hero-points">' + points + '</div>' +
        '</section>' +
        '<section class="auth-panel">' +
          '<div class="auth-card">' +
            '<h1>' + (tab === 'login' ? '欢迎回来 👋' : '创建你的账号') + '</h1>' +
            '<p class="auth-lead">' + (tab === 'login' ? '使用学号与密码登录，继续查看和报名社团活动。' : '使用学号注册，密码需至少 8 位且同时包含字母和数字。') + '</p>' +
            '<div class="auth-tabs">' +
              '<button type="button" data-act="auth-tab" data-tab="login" class="' + (tab === 'login' ? 'active' : '') + '">登录</button>' +
              '<button type="button" data-act="auth-tab" data-tab="register" class="' + (tab === 'register' ? 'active' : '') + '">注册</button>' +
            '</div>' +
            (state.authError ? '<div class="auth-err">' + icon('alert', 16) + '<span>' + esc(state.authError) + '</span></div>' : '') +
            (tab === 'login' ? loginFormHTML() : registerFormHTML()) +
          '</div>' +
        '</section>' +
      '</div>'
  }

  function loginFormHTML() {
    return '' +
      '<form id="login-form" class="auth-form" autocomplete="off" novalidate>' +
        '<div class="field"><label for="login-student">学号</label>' +
          '<input id="login-student" name="student_id" type="text" placeholder="请输入学号，如 S2026001" value="' + esc(state.loginStudent) + '" required /></div>' +
        '<div class="field"><label for="login-password">密码</label>' +
          '<input id="login-password" name="password" type="password" placeholder="请输入密码" required /></div>' +
        '<button type="submit" class="btn primary lg btn-block" ' + (state.authBusy ? 'disabled' : '') + '>' +
          (state.authBusy ? '登录中…' : '登 录' + '') + '</button>' +
        '<p class="auth-note">还没有账号？<a href="#" data-act="auth-tab" data-tab="register"><b>立即注册</b></a></p>' +
      '</form>'
  }

  function registerFormHTML() {
    var captchaSpans = state.captcha.split('').map(function (ch) { return '<span>' + ch + '</span>' }).join('')
    return '' +
      '<form id="register-form" class="auth-form" autocomplete="off" novalidate>' +
        '<div class="field"><label for="reg-student">学号 <em>登录账号，需唯一</em></label>' +
          '<input id="reg-student" name="student_id" type="text" placeholder="如 S2026001" value="' + esc(state.regStudent) + '" required /></div>' +
        '<div class="field"><label for="reg-password">设置密码 <em>≥8 位，含字母和数字</em></label>' +
          '<input id="reg-password" name="password" type="password" placeholder="请输入密码" required />' +
          '<div id="pwd-meter" class="pwd-meter"><i></i><i></i><i></i></div></div>' +
        '<div class="field"><label for="reg-confirm">确认密码</label>' +
          '<input id="reg-confirm" name="confirm" type="password" placeholder="请再次输入密码" required /></div>' +
        '<div class="field"><label for="reg-captcha">验证码 <em>点击右图可更换</em></label>' +
          '<div class="captcha-row">' +
            '<input id="reg-captcha" name="captcha" type="text" maxlength="4" placeholder="输入右侧字符" required />' +
            '<div class="captcha-box" data-act="refresh-captcha" title="点击更换验证码">' + captchaSpans + '</div>' +
          '</div></div>' +
        '<button type="submit" class="btn primary lg btn-block" ' + (state.authBusy ? 'disabled' : '') + '>' +
          (state.authBusy ? '注册中…' : '注 册') + '</button>' +
        '<p class="auth-note">已有账号？<a href="#" data-act="auth-tab" data-tab="login"><b>直接登录</b></a></p>' +
      '</form>'
  }

  /* ============ 渲染：主壳层 ============ */
  var NAV = [
    { key: 'dashboard', label: '概览', ic: 'grid' },
    { key: 'activities', label: '活动广场', ic: 'ticket' },
    { key: 'manage', label: '活动管理', ic: 'calendar' },
    { key: 'my', label: '我的报名', ic: 'clipboard' },
    { key: 'attendance', label: '活动签到', ic: 'check-circle' },
    { key: 'status', label: '活动状态', ic: 'bar-chart' }
  ]
  var VIEW_META = {
    dashboard: { title: '概览', sub: '社团活动数据总览与快捷入口' },
    activities: { title: '活动广场', sub: '浏览全部社团活动，在线报名与取消' },
    manage: { title: '活动管理', sub: '发布、编辑、取消与维护社团活动' },
    my: { title: '我的报名', sub: '查看已报名活动、取消报名与签到入口' },
    attendance: { title: '活动签到', sub: '为已报名活动完成现场签到' },
    status: { title: '活动状态', sub: '按状态查看活动分布并调整活动状态' }
  }

  function shellHTML() {
    var user = state.user
    var openCount = state.activities.filter(function (a) { return a.status === '活跃' }).length
    var mine = myRegs().length
    var navs = NAV.map(function (n) {
      var badge = ''
      if (n.key === 'activities' && openCount) badge = '<span class="n-badge">' + openCount + '</span>'
      if (n.key === 'my' && mine) badge = '<span class="n-badge">' + mine + '</span>'
      return '<button type="button" class="nav-item ' + (state.view === n.key ? 'active' : '') + '" data-act="nav" data-view="' + n.key + '">' +
        icon(n.ic, 17) + '<span>' + n.label + '</span>' + badge + '</button>'
    }).join('')
    var meta = VIEW_META[state.view] || VIEW_META.dashboard
    return '' +
      '<div class="shell">' +
        '<aside class="sidebar">' +
          '<div class="brand"><div class="brand-logo">' + icon('spark', 19) + '</div>' +
            '<div class="brand-text"><b>社团活动中心</b><small>CLUB ACTIVITY HUB</small></div></div>' +
          '<nav class="nav"><div class="nav-label">导航</div>' + navs + '</nav>' +
          '<div class="side-foot">' +
            '<div class="sf-row"><span class="dot ' + (state.online ? '' : 'off') + '"></span>后端服务 · ' + (state.online ? '在线' : '离线') + '</div>' +
            '<p>数据来自真实接口，报名 / 签到实时写入 SQLite。</p>' +
          '</div>' +
        '</aside>' +
        '<div class="main">' +
          '<header class="topbar">' +
            '<div class="crumb"><span class="crumb-brand">社团活动中心</span><i>/</i><b>' + meta.title + '</b></div>' +
            '<div class="topbar-right">' +
              '<button type="button" class="icon-btn" data-act="refresh" title="刷新数据">' + icon('refresh', 17) + '</button>' +
              '<div class="user-chip"><div class="avatar">' + esc(initialOf(user.student_id)) + '</div>' +
                '<div><b>' + esc(user.student_id) + '</b><small>已登录 · 学生</small></div></div>' +
              '<button type="button" class="icon-btn" data-act="logout" title="退出登录">' + icon('logout', 17) + '</button>' +
            '</div>' +
          '</header>' +
          '<main class="page">' + pageHTML() + '</main>' +
        '</div>' +
      '</div>'
  }

  function pageHTML() {
    switch (state.view) {
      case 'activities': return activitiesPageHTML()
      case 'manage': return managePageHTML()
      case 'my': return myPageHTML()
      case 'attendance': return attendancePageHTML()
      case 'status': return statusPageHTML()
      default: return dashboardHTML()
    }
  }

  function emptyBox(title, text, cta) {
    return '<div class="empty"><div class="empty-art">' + icon('ticket', 28) + '</div><b>' + esc(title) + '</b><p>' + esc(text) + '</p>' + (cta || '') + '</div>'
  }

  /* ============ 页面：概览 ============ */
  function dashboardHTML() {
    var acts = state.activities
    var open = acts.filter(function (a) { return a.status === '活跃' })
    var mine = myRegs()
    var checked = state.attendances.filter(function (a) { return String(a.student_id) === String(state.user.student_id) }).length
    var hour = new Date().getHours()
    var greet = hour < 11 ? '上午好' : (hour < 14 ? '中午好' : (hour < 18 ? '下午好' : '晚上好'))
    var dateStr = new Date().toLocaleDateString('zh-CN', { year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' })

    function statCard(cls, ic, numv, label) {
      return '<div class="stat-card"><div class="stat-ic ' + cls + '">' + icon(ic, 20) + '</div>' +
        '<div><div class="stat-num">' + numv + '</div><div class="stat-label">' + label + '</div></div></div>'
    }
    var upcoming = sortedActivities().filter(function (a) { return a.status === '活跃' }).slice(0, 4)
    var todo = upcoming.length ? upcoming.map(function (a) {
      var dp = dateParts(a.start_time)
      var registered = isRegistered(a.id)
      var full = num(a.capacity) > 0 && regCount(a.id) >= num(a.capacity)
      var btn = registered
        ? '<span class="badge soft-ok">' + icon('check', 12) + ' 已报名</span>'
        : (full ? '<button class="btn sm" disabled>名额已满</button>'
          : '<button class="btn primary sm" data-act="signup" data-id="' + esc(a.id) + '">立即报名</button>')
      return '<div class="todo-item"><div class="todo-date"><b>' + dp.d + '</b><small>' + dp.m + '</small></div>' +
        '<div class="todo-main"><b>' + esc(a.title) + '</b><small>' + esc(a.location || '地点待定') + ' · ' + esc(fmtTime(a.start_time)) + ' · 已报名 ' + regCount(a.id) + '/' + (num(a.capacity) || 0) + '</small></div>' +
        btn + '</div>'
    }).join('') : emptyBox('暂无可报名活动', '当前没有状态为「活跃」的活动，可以到活动管理里发布一场新活动。')

    var counts = { '活跃': 0, '已结束': 0, '取消': 0 }
    acts.forEach(function (a) { if (counts[a.status] != null) counts[a.status]++; else counts['活跃'] += 0 })
    var total = acts.length || 1
    function sbar(label, cls, val) {
      var pct = Math.round(val / total * 100)
      return '<div class="sbar-row"><span>' + label + '</span><div class="sbar"><i class="' + cls + '" style="width:' + pct + '%"></i></div><span class="sbar-num">' + val + '</span></div>'
    }

    return '' +
      '<div class="page-head"><div><h1>' + greet + '，' + esc(state.user.student_id) + '</h1>' +
        '<p>' + dateStr + ' · 今天也来看看有哪些精彩的社团活动吧</p></div>' +
        '<div class="page-actions"><button class="btn" data-act="refresh">' + icon('refresh', 15) + ' 刷新数据</button>' +
        '<button class="btn primary" data-act="open-create">' + icon('plus', 16) + ' 发布新活动</button></div></div>' +
      '<div class="stats-grid">' +
        statCard('i1', 'calendar', acts.length, '活动总数') +
        statCard('i2', 'ticket', open.length, '可报名活动') +
        statCard('i3', 'clipboard', mine.length, '我的报名') +
        statCard('i4', 'check-circle', checked, '我已签到') +
      '</div>' +
      '<div class="two-col">' +
        '<div class="panel"><div class="panel-head"><h3>' + icon('clock', 16) + ' 近期可报名活动 <span class="sub">按开始时间排序</span></h3>' +
          '<button class="btn sm ghost" data-act="nav" data-view="activities">查看全部 ' + icon('arrow-right', 14) + '</button></div>' +
          '<div class="todo-list">' + todo + '</div></div>' +
        '<div class="panel"><div class="panel-head"><h3>' + icon('bar-chart', 16) + ' 活动状态分布</h3></div>' +
          '<div class="status-bars">' + sbar('活跃', 'c-active', counts['活跃']) + sbar('已结束', 'c-ended', counts['已结束']) + sbar('取消', 'c-cancel', counts['取消']) + '</div>' +
          '<div style="margin-top:16px">' +
            '<div class="stat-line"><span>我的报名</span><b>' + mine.length + ' 个活动</b></div>' +
            '<div class="stat-line"><span>已签到</span><b>' + checked + ' 次</b></div>' +
            '<div class="stat-line"><span>当前账号</span><b>' + esc(state.user.student_id) + '</b></div>' +
          '</div>' +
          '<div style="margin-top:16px;display:flex;gap:8px"><button class="btn sm" data-act="nav" data-view="my">我的报名</button>' +
          '<button class="btn sm" data-act="nav" data-view="attendance">去签到</button></div>' +
        '</div>' +
      '</div>'
  }

  /* ============ 页面：活动广场 ============ */
  function filteredActivities() {
    var list = sortedActivities()
    var q = (state.filter || '').trim().toLowerCase()
    if (q) {
      list = list.filter(function (a) {
        return (String(a.title || '') + ' ' + String(a.location || '') + ' ' + String(a.description || '')).toLowerCase().indexOf(q) >= 0
      })
    }
    var f = state.statusFilter
    if (f === 'open') list = list.filter(function (a) { return a.status === '活跃' && regCount(a.id) < (num(a.capacity) || Infinity) })
    else if (f === 'full') list = list.filter(function (a) { return num(a.capacity) > 0 && regCount(a.id) >= num(a.capacity) })
    else if (f === 'mine') list = list.filter(function (a) { return isRegistered(a.id) })
    return list
  }
  function activityCardHTML(a) {
    var cap = num(a.capacity) || 0
    var used = regCount(a.id)
    var pct = capPct(a)
    var remain = Math.max(0, cap - used)
    var registered = isRegistered(a.id)
    var foot = ''
    if (a.status === '取消') foot = '<button class="btn" disabled style="flex:1">活动已取消</button>'
    else if (a.status === '已结束') foot = '<button class="btn" disabled style="flex:1">活动已结束</button>'
    else if (registered) {
      foot = '<span class="badge soft-ok" style="padding:7px 11px">' + icon('check', 13) + ' 已报名</span>' +
        '<button class="btn danger sm solo" data-act="cancelsignup" data-id="' + esc(a.id) + '">取消报名</button>'
    } else if (cap > 0 && used >= cap) foot = '<button class="btn" disabled style="flex:1">名额已满（' + used + '/' + cap + '）</button>'
    else foot = '<button class="btn primary" data-act="signup" data-id="' + esc(a.id) + '">' + icon('ticket', 15) + ' 立即报名</button>'
    return '<article class="act-card">' +
      '<div class="act-top">' + statusBadge(a.status) + '<span class="act-id">#' + esc(a.id) + '</span></div>' +
      '<h3 class="act-title">' + esc(a.title) + '</h3>' +
      '<p class="act-desc">' + esc(a.description || '暂无活动简介') + '</p>' +
      '<div class="act-meta"><span>' + icon('pin', 14) + esc(a.location || '地点待定') + '</span>' +
        '<span>' + icon('clock', 14) + esc(fmtTime(a.start_time)) + '</span></div>' +
      '<div class="cap"><div class="cap-row"><span>报名进度</span><span><b>' + used + '</b> / ' + cap + ' 人 · 剩余 ' + remain + '</span></div>' +
        '<div class="cap-bar"><i class="' + (pct >= 100 ? 'full' : '') + '" style="width:' + pct + '%"></i></div></div>' +
      '<div class="act-foot">' + foot + '</div>' +
    '</article>'
  }
  function activitiesGridHTML() {
    var list = filteredActivities()
    if (!list.length) return '<div class="panel">' + emptyBox('没有匹配的活动', '换个关键词，或切换上方筛选条件试试。') + '</div>'
    return list.map(activityCardHTML).join('')
  }
  function activitiesPageHTML() {
    var segs = [['all', '全部'], ['open', '可报名'], ['full', '已报满'], ['mine', '我的报名']]
    return '' +
      '<div class="page-head"><div><h1>活动广场</h1><p>共 ' + state.activities.length + ' 场活动，当前展示 <b id="act-count">' + filteredActivities().length + '</b> 场</p></div>' +
        '<div class="page-actions"><button class="btn primary" data-act="open-create">' + icon('plus', 16) + ' 发布新活动</button></div></div>' +
      '<div class="toolbar">' +
        '<div class="search">' + icon('search', 16) + '<input id="act-search" type="text" placeholder="搜索活动名称、地点或简介…" value="' + esc(state.filter) + '" /></div>' +
        '<div class="seg">' + segs.map(function (s) {
          return '<button type="button" data-act="filter-status" data-val="' + s[0] + '" class="' + (state.statusFilter === s[0] ? 'active' : '') + '">' + s[1] + '</button>'
        }).join('') + '</div>' +
      '</div>' +
      '<div class="act-grid" id="act-grid">' + activitiesGridHTML() + '</div>'
  }

  /* ============ 页面：活动管理 ============ */
  function managePageHTML() {
    var list = sortedActivities()
    var body
    if (!list.length) {
      body = '<div class="panel">' + emptyBox('还没有任何活动', '点击右上角「发布新活动」创建第一场社团活动。') + '</div>'
    } else {
      var rows = list.map(function (a) {
        var cap = num(a.capacity) || 0, used = regCount(a.id), pct = capPct(a)
        var actions = '<button class="btn sm" data-act="edit-activity" data-id="' + esc(a.id) + '">' + icon('edit', 13) + ' 编辑</button>'
        if (a.status === '活跃') actions += '<button class="btn sm danger" data-act="cancel-activity" data-id="' + esc(a.id) + '">取消活动</button>'
        if (a.status === '取消') actions += '<button class="btn sm success" data-act="restore-activity" data-id="' + esc(a.id) + '">重新发布</button>'
        if (a.status !== '已结束') actions += '<button class="btn sm" data-act="end-activity" data-id="' + esc(a.id) + '">标记结束</button>'
        actions += '<button class="btn sm danger" data-act="delete-activity" data-id="' + esc(a.id) + '">' + icon('trash', 13) + '</button>'
        return '<tr>' +
          '<td><div class="td-title">' + esc(a.title) + '</div><div class="td-sub">#' + esc(a.id) + ' · ' + esc(String(a.description || '').slice(0, 26)) + '</div></td>' +
          '<td>' + esc(a.location || '—') + '</td>' +
          '<td class="num">' + esc(fmtTime(a.start_time) || '—') + '</td>' +
          '<td><div class="td-sub" style="margin:0 0 4px">' + used + ' / ' + cap + ' 人</div><div class="cap-bar" style="width:110px"><i class="' + (pct >= 100 ? 'full' : '') + '" style="width:' + pct + '%"></i></div></td>' +
          '<td>' + statusBadge(a.status) + '</td>' +
          '<td><div class="td-actions">' + actions + '</div></td>' +
        '</tr>'
      }).join('')
      body = '<div class="table-wrap"><table><thead><tr><th>活动</th><th>地点</th><th>开始时间</th><th>报名进度</th><th>状态</th><th style="text-align:right">操作</th></tr></thead><tbody>' + rows + '</tbody></table></div>'
    }
    return '' +
      '<div class="page-head"><div><h1>活动管理</h1><p>发布新活动、修改活动信息，或取消 / 结束一场活动</p></div>' +
        '<div class="page-actions"><button class="btn primary" data-act="open-create">' + icon('plus', 16) + ' 发布新活动</button></div></div>' +
      body
  }

  /* ============ 页面：我的报名 ============ */
  function myPageHTML() {
    var mine = myRegs()
    if (!mine.length) {
      return '<div class="page-head"><div><h1>我的报名</h1><p>你报名参与的活动会显示在这里</p></div></div>' +
        '<div class="panel">' + emptyBox('还没有报名任何活动', '去活动广场看看有哪些感兴趣的活动吧。',
          '<div style="margin-top:14px"><button class="btn primary" data-act="nav" data-view="activities">前往活动广场 ' + icon('arrow-right', 15) + '</button></div>') + '</div>'
    }
    var cards = mine.map(function (r) {
      var a = activityById(r.activity_id)
      var title = a ? a.title : ('活动 #' + r.activity_id)
      var st = a ? a.status : '已取消'
      var checkedRow = attendanceOf(r.activity_id)
      var actions = ''
      if (a && a.status === '活跃') {
        actions += '<button class="btn danger sm" data-act="cancelsignup" data-id="' + esc(r.activity_id) + '">取消报名</button>'
        if (!checkedRow) actions += '<button class="btn primary sm" data-act="checkin" data-id="' + esc(r.activity_id) + '">' + icon('check-circle', 14) + ' 去签到</button>'
      }
      return '<article class="act-card">' +
        '<div class="act-top">' + statusBadge(st) + '<span class="act-id">报名于 ' + esc(fmtTime(r.created_at) || '—') + '</span></div>' +
        '<h3 class="act-title">' + esc(title) + '</h3>' +
        '<p class="act-desc">' + esc(a ? (a.description || '') : '该活动可能已被删除') + '</p>' +
        '<div class="act-meta"><span>' + icon('pin', 14) + esc(a ? (a.location || '地点待定') : '—') + '</span>' +
          '<span>' + icon('clock', 14) + esc(a ? fmtTime(a.start_time) : '—') + '</span></div>' +
        '<div>' + (checkedRow ? '<span class="badge soft-ok">' + icon('check', 12) + ' 已签到 · ' + esc(checkedRow.checked_at || '') + '</span>'
          : '<span class="badge soft-warn">未签到</span>') + '</div>' +
        (actions ? '<div class="act-foot">' + actions + '</div>' : '') +
      '</article>'
    }).join('')
    return '' +
      '<div class="page-head"><div><h1>我的报名</h1><p>共报名 ' + mine.length + ' 场活动，其中 ' + mine.filter(function (r) { return isChecked(r.activity_id) }).length + ' 场已签到</p></div>' +
        '<div class="page-actions"><button class="btn primary" data-act="nav" data-view="activities">' + icon('ticket', 15) + ' 继续报名活动</button></div></div>' +
      '<div class="act-grid">' + cards + '</div>'
  }

  /* ============ 页面：活动签到 ============ */
  function attendancePageHTML() {
    var mine = myRegs()
    var checkedCount = mine.filter(function (r) { return isChecked(r.activity_id) }).length
    if (!mine.length) {
      return '<div class="page-head"><div><h1>活动签到</h1><p>报名活动后即可在这里完成签到</p></div></div>' +
        '<div class="panel">' + emptyBox('暂无可签到的活动', '请先到活动广场报名一场活动。',
          '<div style="margin-top:14px"><button class="btn primary" data-act="nav" data-view="activities">前往活动广场 ' + icon('arrow-right', 15) + '</button></div>') + '</div>'
    }
    var cards = mine.map(function (r) {
      var a = activityById(r.activity_id)
      var at = attendanceOf(r.activity_id)
      var title = a ? a.title : ('活动 #' + r.activity_id)
      var foot
      if (at) {
        foot = '<span class="badge soft-ok" style="padding:7px 11px">' + icon('check', 13) + ' 已签到 · ' + esc(at.checked_at || '') + '</span>' +
          '<button class="btn sm ghost solo" data-act="cancelcheckin" data-id="' + esc(r.activity_id) + '">撤销签到</button>'
      } else if (a && a.status === '活跃') {
        foot = '<button class="btn primary" data-act="checkin" data-id="' + esc(r.activity_id) + '">' + icon('check-circle', 15) + ' 立即签到</button>'
      } else {
        foot = '<button class="btn" disabled style="flex:1">活动' + esc(a ? a.status : '不可用') + '，无法签到</button>'
      }
      return '<article class="act-card">' +
        '<div class="act-top">' + (at ? '<span class="badge soft-ok">已签到</span>' : '<span class="badge soft-warn">待签到</span>') +
          '<span class="act-id">#' + esc(r.activity_id) + '</span></div>' +
        '<h3 class="act-title">' + esc(title) + '</h3>' +
        '<div class="act-meta"><span>' + icon('pin', 14) + esc(a ? (a.location || '地点待定') : '—') + '</span>' +
          '<span>' + icon('clock', 14) + esc(a ? fmtTime(a.start_time) : '—') + '</span></div>' +
        '<div class="act-foot">' + foot + '</div>' +
      '</article>'
    }).join('')
    return '' +
      '<div class="page-head"><div><h1>活动签到</h1><p>已签到 ' + checkedCount + ' / ' + mine.length + ' 场，仅已报名活动可签到</p></div></div>' +
      '<div class="act-grid">' + cards + '</div>'
  }

  /* ============ 页面：活动状态 ============ */
  function statusPageHTML() {
    var list = sortedActivities()
    var counts = { '活跃': [], '已结束': [], '取消': [] }
    list.forEach(function (a) { (counts[a.status] || counts['活跃']).push(a) })
    var total = list.length || 1
    var desc = {
      '活跃': '已发布、开放报名；学生可报名与取消，名额实时扣减',
      '已结束': '活动已举办完成；停止报名，保留历史记录供查询',
      '取消': '主办方取消活动；不再接受新报名，可重新发布恢复'
    }
    var blocks = ['活跃', '已结束', '取消'].map(function (st) {
      var arr = counts[st]
      var cls = st === '活跃' ? 'c-active' : (st === '已结束' ? 'c-ended' : 'c-cancel')
      var items = arr.length ? arr.map(function (a) {
        var acts = []
        if (st !== '活跃') acts.push('<button class="btn sm success" data-act="set-status" data-id="' + esc(a.id) + '" data-status="活跃">重新发布</button>')
        if (st === '活跃') {
          acts.push('<button class="btn sm" data-act="set-status" data-id="' + esc(a.id) + '" data-status="已结束">标记结束</button>')
          acts.push('<button class="btn sm danger" data-act="set-status" data-id="' + esc(a.id) + '" data-status="取消">取消活动</button>')
        }
        if (st === '已结束') acts.push('<button class="btn sm danger" data-act="set-status" data-id="' + esc(a.id) + '" data-status="取消">取消活动</button>')
        return '<tr><td><div class="td-title">' + esc(a.title) + '</div><div class="td-sub">#' + esc(a.id) + ' · ' + esc(fmtTime(a.start_time) || '时间待定') + '</div></td>' +
          '<td>' + esc(a.location || '—') + '</td><td class="num">' + regCount(a.id) + ' / ' + (num(a.capacity) || 0) + ' 人</td>' +
          '<td><div class="td-actions">' + acts.join('') + '</div></td></tr>'
      }).join('') : '<tr><td colspan="4"><div class="empty" style="padding:22px"><p>暂无「' + st + '」状态的活动</p></div></td></tr>'
      return '<div class="panel"><div class="panel-head"><h3>' + statusBadge(st) + ' <span class="sub">' + arr.length + ' 场 · ' + desc[st] + '</span></h3></div>' +
        '<div class="table-wrap"><table><thead><tr><th>活动</th><th>地点</th><th>报名进度</th><th style="text-align:right">状态操作</th></tr></thead><tbody>' + items + '</tbody></table></div></div>'
    }).join('')
    var bars = ['活跃', '已结束', '取消'].map(function (st) {
      var cls = st === '活跃' ? 'c-active' : (st === '已结束' ? 'c-ended' : 'c-cancel')
      var val = counts[st].length
      return '<div class="sbar-row"><span>' + st + '</span><div class="sbar"><i class="' + cls + '" style="width:' + Math.round(val / total * 100) + '%"></i></div><span class="sbar-num">' + val + '</span></div>'
    }).join('')
    return '' +
      '<div class="page-head"><div><h1>活动状态</h1><p>活动状态分为 活跃 / 已结束 / 取消，状态变更即时影响报名入口</p></div></div>' +
      '<div class="panel"><div class="panel-head"><h3>' + icon('bar-chart', 16) + ' 状态分布</h3></div><div class="status-bars">' + bars + '</div></div>' +
      blocks
  }

  /* ============ 弹窗 ============ */
  function renderModal() {
    var root = document.getElementById('modal-root')
    if (!root) return
    var m = state.modal
    if (!m) { root.innerHTML = ''; return }
    if (m.type === 'confirm') {
      root.innerHTML = '<div class="mask" data-mask="1"><div class="dialog sm">' +
        '<div class="dialog-head"><div><h3>' + esc(m.title) + '</h3></div>' +
        '<button class="icon-btn" data-act="close-modal" type="button">' + icon('x', 16) + '</button></div>' +
        '<div class="dialog-body"><p class="confirm-text">' + esc(m.message) + '</p>' +
        (m.warn ? '<p class="confirm-warn">' + esc(m.warn) + '</p>' : '') + '</div>' +
        '<div class="dialog-foot"><button class="btn" data-act="close-modal" type="button">取消</button>' +
        '<button class="btn ' + (m.danger ? 'danger' : 'primary') + '" data-act="confirm-ok" type="button" ' + (state.confirmBusy ? 'disabled' : '') + '>' + esc(state.confirmBusy ? '处理中…' : (m.okText || '确认')) + '</button></div>' +
        '</div></div>'
      return
    }
    if (m.type === 'activity') {
      var a = m.data || {}
      var isEdit = !!a.id
      var statuses = ['活跃', '已结束', '取消']
      root.innerHTML = '<div class="mask" data-mask="1"><div class="dialog">' +
        '<div class="dialog-head"><div><h3>' + (isEdit ? '编辑活动' : '发布新活动') + '</h3>' +
        '<p>' + (isEdit ? '修改活动信息后立即生效，已报名记录不受影响。' : '填写活动信息，发布后状态默认为「活跃」，学生即可报名。') + '</p></div>' +
        '<button class="icon-btn" data-act="close-modal" type="button">' + icon('x', 16) + '</button></div>' +
        '<form id="activity-form" class="dialog-body" novalidate>' +
        '<input type="hidden" name="id" value="' + esc(isEdit ? a.id : '') + '" />' +
        '<div class="form-grid">' +
          '<div class="field full"><label>活动标题 *</label><input name="title" type="text" placeholder="例如：迎新晚会、摄影分享会" value="' + esc(a.title || '') + '" required /></div>' +
          '<div class="field"><label>活动地点 *</label><input name="location" type="text" placeholder="例如：大学生活动中心 301" value="' + esc(a.location || '') + '" required /></div>' +
          '<div class="field"><label>开始时间 *</label><input name="start_time" type="datetime-local" value="' + esc(String(a.start_time || '').replace(' ', 'T').slice(0, 16)) + '" required /></div>' +
          '<div class="field"><label>报名容量（人）*</label><input name="capacity" type="number" min="1" step="1" placeholder="例如：50" value="' + esc(a.capacity != null ? Math.round(num(a.capacity) || 0) || '' : '') + '" required /></div>' +
          '<div class="field"><label>活动状态 *</label><select name="status">' + statuses.map(function (s) {
            return '<option value="' + s + '" ' + ((a.status || '活跃') === s ? 'selected' : '') + '>' + s + '</option>'
          }).join('') + '</select></div>' +
          '<div class="field full"><label>活动简介 *</label><textarea name="description" rows="3" placeholder="简要介绍活动内容、参与对象与注意事项" required>' + esc(a.description || '') + '</textarea></div>' +
        '</div>' +
        '<div class="dialog-foot" style="padding:10px 0 6px">' +
          '<button type="button" class="btn" data-act="close-modal">取消</button>' +
          '<button type="submit" class="btn primary" ' + (state.saving ? 'disabled' : '') + '>' + (state.saving ? '保存中…' : '保存活动') + '</button>' +
        '</div>' +
        '</form>' +
        '</div></div>'
    }
  }

  function openConfirm(opts, fn) {
    state.pendingConfirm = fn
    state.confirmBusy = false
    state.modal = { type: 'confirm', title: opts.title, message: opts.message, warn: opts.warn || '', okText: opts.okText || '确认', danger: !!opts.danger }
    renderModal()
  }
  function closeModal() {
    state.modal = null
    state.pendingConfirm = null
    state.saving = false
    state.confirmBusy = false
    renderModal()
  }

  /* ============ 业务动作 ============ */
  function doLogin(studentId, password) {
    state.authBusy = true
    state.authError = ''
    state.loginStudent = studentId
    render()
    return api('/api/user_account/login', { method: 'POST', body: { student_id: studentId, password: password } })
      .then(function (data) {
        state.authBusy = false
        state.user = { student_id: data.student_id || studentId }
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state.user)) } catch (e) { /* ignore */ }
        state.view = 'dashboard'
        toast('欢迎回来，' + state.user.student_id, 'ok')
        return refresh(true)
      })
      .catch(function (e) {
        state.authBusy = false
        state.authError = e.message
        render()
      })
  }

  function doRegister(studentId, password, confirm, captcha) {
    if (!studentId) { state.authError = '请输入学号'; render(); return Promise.resolve() }
    if (!/^(?=.*[A-Za-z])(?=.*\d).{8,}$/.test(password)) { state.authError = '密码需至少 8 位，且同时包含字母和数字'; render(); return Promise.resolve() }
    if (password !== confirm) { state.authError = '两次输入的密码不一致'; render(); return Promise.resolve() }
    if (!captcha || captcha.toUpperCase() !== state.captcha) { state.authError = '验证码不正确，请重新输入'; state.captcha = makeCaptcha(); render(); return Promise.resolve() }
    state.authBusy = true
    state.authError = ''
    state.regStudent = studentId
    render()
    return api('/api/user_account/register', { method: 'POST', body: { student_id: studentId, password: password, captcha: captcha.toUpperCase() } })
      .then(function () {
        toast('注册成功，正在自动登录…', 'ok')
        return api('/api/user_account/login', { method: 'POST', body: { student_id: studentId, password: password } })
      })
      .then(function (data) {
        state.authBusy = false
        state.user = { student_id: (data && data.student_id) || studentId }
        try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state.user)) } catch (e) { /* ignore */ }
        state.view = 'dashboard'
        toast('欢迎加入社团活动中心，' + state.user.student_id, 'ok')
        return refresh(true)
      })
      .catch(function (e) {
        state.authBusy = false
        state.authError = e.message
        state.captcha = makeCaptcha()
        render()
      })
  }

  function signup(aid) {
    if (!state.user) return
    api('/api/registration/sign_up', { method: 'POST', body: { activity_id: num(aid), student_id: state.user.student_id } })
      .then(function () {
        toast('报名成功，可在「我的报名」查看', 'ok')
        return refresh(true)
      }).catch(function (e) { toast(e.message, 'err') })
  }
  function cancelSignup(aid) {
    var a = activityById(aid)
    openConfirm({
      title: '取消报名？', okText: '确认取消报名', danger: true,
      message: '取消后将释放你在「' + (a ? a.title : ('活动 #' + aid)) + '」的名额，其他同学可以报名；如仍想参加需要重新报名。'
    }, function () {
      return api('/api/registration/cancel_sign_up', { method: 'POST', body: { activity_id: num(aid), student_id: state.user.student_id } })
        .then(function () { toast('已取消报名，名额已释放', 'ok'); return refresh(true) })
    })
  }
  function checkIn(aid) {
    api('/api/attendance/check_in', { method: 'POST', body: { activity_id: num(aid), student_id: state.user.student_id } })
      .then(function () { toast('签到成功', 'ok'); return refresh(true) })
      .catch(function (e) { toast(e.message, 'err') })
  }
  function cancelCheckIn(aid) {
    openConfirm({ title: '撤销签到？', okText: '确认撤销', danger: true, message: '撤销后将清除本次签到记录，需要重新签到。' }, function () {
      return api('/api/attendance/cancel_check_in', { method: 'POST', body: { activity_id: num(aid), student_id: state.user.student_id } })
        .then(function () { toast('已撤销签到', 'info'); return refresh(true) })
    })
  }
  function setActivityStatus(aid, status) {
    var a = activityById(aid)
    var label = a ? a.title : ('活动 #' + aid)
    var warn = status === '取消' ? '取消后该活动将不再接受新报名，已有报名记录仍会保留。' : ''
    openConfirm({
      title: '将活动状态改为「' + status + '」？', okText: '确认修改', danger: status === '取消',
      message: '「' + label + '」的状态将从「' + (a ? a.status : '—') + '」变更为「' + status + '」。', warn: warn
    }, function () {
      return api('/api/activity_management/' + aid, { method: 'PUT', body: { status: status } })
        .then(function () { toast('活动状态已更新为「' + status + '」', 'ok'); return refresh(true) })
    })
  }
  function editActivity(aid) {
    var a = activityById(aid)
    if (!a) return toast('活动不存在', 'err')
    state.modal = { type: 'activity', data: Object.assign({}, a, { start_time: String(a.start_time || '').replace(' ', 'T').slice(0, 16) }) }
    renderModal()
  }
  function deleteActivity(aid) {
    var a = activityById(aid)
    openConfirm({
      title: '删除活动？', okText: '确认删除', danger: true,
      warning: '',
      message: '将永久删除「' + (a ? a.title : ('活动 #' + aid)) + '」' + (regCount(aid) ? '，且已有 ' + regCount(aid) + ' 条报名记录会残留。' : '，此操作不可恢复。'),
      warn: '删除为不可恢复操作，建议优先使用「取消活动」保留记录。'
    }, function () {
      return api('/api/activity_management/' + aid, { method: 'DELETE' })
        .then(function () { toast('活动已删除', 'ok'); return refresh(true) })
    })
  }

  function submitActivityForm(form) {
    var f = new FormData(form)
    var id = String(f.get('id') || '').trim()
    var body = {
      title: String(f.get('title') || '').trim(),
      location: String(f.get('location') || '').trim(),
      start_time: String(f.get('start_time') || '').trim(),
      capacity: num(f.get('capacity')),
      status: String(f.get('status') || '活跃'),
      description: String(f.get('description') || '').trim()
    }
    if (!body.title || !body.location || !body.start_time || !body.description) { toast('请完整填写活动标题、地点、时间与简介', 'err'); return }
    if (!body.capacity || body.capacity < 1) { toast('报名容量必须为正整数', 'err'); return }
    state.saving = true
    renderModal()
    var p = id
      ? api('/api/activity_management/' + id, { method: 'PUT', body: body })
      : api('/api/activity_management', { method: 'POST', body: body })
    p.then(function () {
      state.saving = false
      state.modal = null
      renderModal()
      toast(id ? '活动已保存' : '活动已发布', 'ok')
      return refresh(true)
    }).catch(function (e) {
      state.saving = false
      renderModal()
      toast(e.message, 'err')
    })
  }

  /* ============ 事件委托 ============ */
  function onClick(e) {
    var mask = e.target.closest && e.target.closest('.mask')
    if (mask && e.target === mask) { closeModal(); return }
    var el = e.target.closest('[data-act]')
    if (!el) return
    var act = el.getAttribute('data-act')
    if (act === 'auth-tab') {
      e.preventDefault()
      var tab = el.getAttribute('data-tab')
      if (tab && tab !== state.authTab) {
        state.authTab = tab
        state.authError = ''
        if (tab === 'register') state.captcha = makeCaptcha()
        render()
      }
      return
    }
    if (act === 'refresh-captcha') { state.captcha = makeCaptcha(); render(); return }
    if (act === 'nav') { state.view = el.getAttribute('data-view') || 'dashboard'; state.modal = null; render(); refresh(true); return }
    if (act === 'logout') {
      state.user = null
      state.view = 'dashboard'
      state.activities = []; state.registrations = []; state.attendances = []
      state.authTab = 'login'; state.authError = ''; state.authBusy = false
      state.loginStudent = ''
      try { localStorage.removeItem(STORAGE_KEY) } catch (err) { /* ignore */ }
      render()
      toast('已退出登录', 'info')
      return
    }
    if (act === 'refresh') { refresh(false).then(function () { toast('数据已刷新', 'info') }); return }
    if (act === 'open-create') { state.modal = { type: 'activity', data: {} }; renderModal(); return }
    if (act === 'close-modal') { closeModal(); return }
    if (act === 'confirm-ok') {
      if (!state.pendingConfirm || state.confirmBusy) return
      state.confirmBusy = true
      renderModal()
      Promise.resolve()
        .then(function () { return state.pendingConfirm() })
        .then(function () { state.confirmBusy = false; closeModal() })
        .catch(function (err) { state.confirmBusy = false; renderModal(); toast(err.message || '操作失败', 'err') })
      return
    }
    if (act === 'filter-status') {
      state.statusFilter = el.getAttribute('data-val') || 'all'
      var grid = document.getElementById('act-grid')
      if (grid) {
        grid.innerHTML = activitiesGridHTML()
        var cnt = document.getElementById('act-count')
        if (cnt) cnt.textContent = filteredActivities().length
      }
      Array.prototype.forEach.call(document.querySelectorAll('[data-act="filter-status"]'), function (b) {
        b.classList.toggle('active', b === el)
      })
      return
    }
    var id = el.getAttribute('data-id')
    if (act === 'signup') return signup(id)
    if (act === 'cancelsignup') return cancelSignup(id)
    if (act === 'checkin') return checkIn(id)
    if (act === 'cancelcheckin') return cancelCheckIn(id)
    if (act === 'edit-activity') return editActivity(id)
    if (act === 'delete-activity') return deleteActivity(id)
    if (act === 'cancel-activity') return setActivityStatus(id, '取消')
    if (act === 'restore-activity') return setActivityStatus(id, '活跃')
    if (act === 'end-activity') return setActivityStatus(id, '已结束')
    if (act === 'set-status') return setActivityStatus(id, el.getAttribute('data-status'))
  }

  function onSubmit(e) {
    var form = e.target
    if (!form || !form.getAttribute) return
    // 注意：活动表单内有 name="id" 的隐藏域，会遮蔽 form.id 属性，这里用 getAttribute 取真实 id
    var fid = form.getAttribute('id')
    if (!fid) return
    e.preventDefault()
    if (fid === 'login-form') {
      var sid = String((form.querySelector('[name="student_id"]') || {}).value || '').trim()
      var pwd = String((form.querySelector('[name="password"]') || {}).value || '')
      if (!sid || !pwd) { state.authError = '请输入学号和密码'; render(); return }
      doLogin(sid, pwd)
    } else if (fid === 'register-form') {
      var rsid = String((form.querySelector('[name="student_id"]') || {}).value || '').trim()
      var rpwd = String((form.querySelector('[name="password"]') || {}).value || '')
      var rc = String((form.querySelector('[name="confirm"]') || {}).value || '')
      var rcap = String((form.querySelector('[name="captcha"]') || {}).value || '').trim()
      doRegister(rsid, rpwd, rc, rcap)
    } else if (fid === 'activity-form') {
      submitActivityForm(form)
    }
  }

  function onInput(e) {
    var t = e.target
    if (!t) return
    if (t.id === 'act-search') {
      state.filter = t.value
      var grid = document.getElementById('act-grid')
      if (grid) {
        grid.innerHTML = activitiesGridHTML()
        var cnt = document.getElementById('act-count')
        if (cnt) cnt.textContent = filteredActivities().length
      }
      return
    }
    if (t.id === 'reg-password') {
      var v = t.value || ''
      var score = 0
      if (v.length >= 8) score++
      if (/[A-Za-z]/.test(v) && /\d/.test(v)) score++
      if (/[^A-Za-z0-9]/.test(v) || v.length >= 12) score++
      var meter = document.getElementById('pwd-meter')
      if (meter) meter.className = 'pwd-meter' + (v ? (score <= 1 ? ' lv1' : (score === 2 ? ' lv2' : ' lv3')) : '')
    }
  }

  /* ============ 启动 ============ */
  function init() {
    try {
      var saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null')
      if (saved && saved.student_id) state.user = saved
    } catch (e) { /* ignore */ }
    document.addEventListener('click', onClick)
    document.addEventListener('submit', onSubmit)
    document.addEventListener('input', onInput)
    render()
    if (state.user) refresh(true)
    setInterval(function () {
      if (state.user && !state.modal) refresh(true)
    }, 10000)
  }

  function render() {
    var app = document.getElementById('app')
    if (!app) return
    app.innerHTML = state.user ? shellHTML() : authHTML()
    renderModal()
    var pwd = document.getElementById('reg-password')
    if (pwd && pwd.value) onInput({ target: pwd })
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init)
  else init()
})()
