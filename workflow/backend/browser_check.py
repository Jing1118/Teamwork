"""browser_check.py — 用真实无头 Chrome 验证生成应用的登录、路由、CRUD 与 SVG 可视化。

作为预览启动后的真实浏览器验收，避免「Node DOM 桩通过但浏览器里整页崩溃」。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

CHECK_JS = r"""
(async () => {
  const problems = [];
  const errors = [];
  let actionCardsTotal = 0;
  let actionClicks = 0;
  window.addEventListener('error', e => errors.push(String(e.message || e.error)));
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const specEl = document.getElementById('app-spec');
  if (!specEl) return { ok: false, problems: ['缺少 #app-spec 规格容器'], errors: [], svg: 0, features: 0 };
  const S = JSON.parse(specEl.textContent);
  const features = S.features || [];
  const aiMode = !!document.getElementById('main');
  const mainSel = () => aiMode ? document.getElementById('main') : document.getElementById('feature-body');
  const main = mainSel();
  if (!main) return { ok: false, problems: ['缺少主区域容器（#main 或 #feature-body）'], errors: [], svg: 0, features: features.length, mode: aiMode ? 'ai' : 'baseline' };
  await wait(400);

  // 样式体系必须真实生效（禁止类名错位导致退化为浏览器默认样式）
  const cssRules = Array.from(document.styleSheets).reduce((n, s) => {
    try { return n + (s.cssRules ? s.cssRules.length : 0); } catch (e) { return n; }
  }, 0);
  if (cssRules < 20) problems.push('style.css 规则过少（' + cssRules + ' 条），未形成完整后台视觉体系');

  if (!aiMode) {
    /* ===== 确定性基线前端（visual_web.py）严格契约 ===== */
    if (!document.querySelector('.shell') || !document.querySelector('.sidebar')) {
      problems.push('基线前端缺少 .shell / .sidebar 布局容器');
    }
    const hero = mainSel().querySelector('.hero');
    const kpiCards = mainSel().querySelectorAll('.kpi');
    if (!hero) problems.push('概览页缺少 .hero 标题区');
    else if (parseFloat(getComputedStyle(hero).paddingTop) < 8) problems.push('.hero 未应用内边距样式');
    if (kpiCards.length < features.length) {
      problems.push('概览页 KPI 卡片不足：' + kpiCards.length + '/' + features.length);
    } else {
      for (const c of kpiCards) {
        const st = getComputedStyle(c);
        const val = (c.querySelector('.kpi-val') || {}).textContent || '';
        if (parseFloat(st.paddingTop) < 8 || !/\d/.test(val)) {
          problems.push('KPI 卡片未应用样式或未显示真实数量：' + (c.textContent || '').slice(0, 40));
          break;
        }
      }
    }

    const chartsBtn = document.querySelector('[data-act="nav"][data-view="charts"]');
    if (!chartsBtn) problems.push('找不到数据可视化导航按钮');
    else { chartsBtn.click(); await wait(600); }
    const chartSvgs = Array.from(mainSel().querySelectorAll('svg[role="img"]'));
    const svgCount = chartSvgs.length;
    if (svgCount < 3) problems.push('可视化页 SVG 图表不足：' + svgCount);
    if (mainSel().querySelectorAll('.panel-title').length < 3) problems.push('可视化页缺少图表卡片标题');
    chartSvgs.forEach((s, i) => {
      if (!s.getAttribute('viewBox')) problems.push('第 ' + (i + 1) + ' 张 SVG 缺少 viewBox，会溢出容器');
      if (!s.querySelector('text')) problems.push('第 ' + (i + 1) + ' 张 SVG 缺少 <text> 坐标轴/数值/图例标签');
    });
    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 4) {
      problems.push('可视化页出现横向溢出滚动条');
    }

    for (const f of features) {
      const navBtn = document.querySelector('[data-act="nav-feature"][data-key="' + f.key + '"]');
      if (!navBtn) { problems.push('功能页 ' + f.key + ' 缺少侧栏导航入口'); continue; }
      navBtn.click();
      await wait(350);
      const title = (mainSel().querySelector('.sec-head h2') || {}).textContent || '';
      if (!title.includes(String(f.label || ''))) problems.push('功能页 ' + f.key + ' 标题不匹配：' + title);
      const addBtn = document.querySelector('[data-act="add"]');
      if (!addBtn) { problems.push('功能页 ' + f.key + ' 找不到新增按钮'); continue; }
      addBtn.click();
      await wait(150);
      const form = document.getElementById('modal-form');
      if (!form) { problems.push('功能页 ' + f.key + ' 点击新增后未弹出表单'); continue; }
      for (const fld of (f.fields || [])) {
        const inp = form.querySelector('[name="' + fld.name + '"]');
        if (!inp) { problems.push('功能页 ' + f.key + ' 表单缺少字段 ' + fld.name); continue; }
        const low = (fld.name + ' ' + (fld.type || '')).toLowerCase();
        if (inp.type === 'date') inp.value = '2026-12-25';
        else if (inp.type === 'datetime-local') inp.value = '2026-12-25T10:00';
        else if (inp.type === 'number') inp.value = '2';
        else if (inp.type === 'password') inp.value = 'Admin1234';
        else if (inp.tagName === 'SELECT' && inp.options.length) inp.value = inp.options[0].value;
        else inp.value = /date|time|日期|时间/.test(low) ? '2026-12-25 10:00:00' : '自测数据';
      }
      const save = document.querySelector('[data-act="save"]');
      if (save) save.click();
      else form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await wait(500);
      const toast = (document.getElementById('toasts') || {}).textContent || '';
      if (/异常|失败|错误|undefined|not defined/.test(toast)) {
        problems.push('功能页 ' + f.key + ' 新增提交提示异常：' + toast.slice(0, 120));
      }
      const table = mainSel().querySelector('table');
      if (!table) {
        problems.push('功能页 ' + f.key + ' 未使用 <table> 呈现数据列表（新增后仍无表格）');
      } else {
        const thead = (table.querySelector('thead') || {}).textContent || '';
        const row = table.querySelector('tbody tr');
        if ((f.fields || []).length && !f.fields.some(x => thead.includes(String(x.label || x.name)))) {
          problems.push('功能页 ' + f.key + ' 表头未展示规格字段名称');
        }
        if (row) {
          const cells = Array.from(row.querySelectorAll('td')).map(td => (td.textContent || '').trim());
          const values = cells.filter(t => t && !/^(编辑|删除|新增|操作)$/.test(t));
          if (!values.length) problems.push('功能页 ' + f.key + ' 列表行只有按钮、没有真实字段值（空卡片占位）');
        }
      }
      if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 4) {
        problems.push('功能页 ' + f.key + ' 出现横向溢出滚动条');
      }
    }
    return { ok: !problems.length && !errors.length, mode: 'baseline',
             problems, errors: errors.slice(0, 5), svg: svgCount,
             css_rules: cssRules, kpi_cards: kpiCards.length,
             status: '已连接', features: features.length };
  }

  /* ===== AI 亲笔前端（ai_web.py）严格契约 ===== */
  // 1. 未登录应显示登录表单，填写规格字段并真正提交
  const loginFeat = features.find(f => /login|signin|sign_in|regist|auth|登录|注册|账号/i.test(f.key + ' ' + f.label));
  if (loginFeat && !document.querySelector('#login-form')) {
    problems.push('未登录时未显示 #login-form');
  } else if (loginFeat) {
    const fieldNames = (loginFeat.fields || []).map(f => f.name);
    for (const nm of fieldNames) {
      const inp = document.querySelector('#' + nm) || document.querySelector('[name="' + nm + '"]');
      if (inp) inp.value = nm.toLowerCase().includes('password') ? 'Admin1234' : 'admin';
    }
    document.querySelector('#login-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await wait(600);
    const st = document.getElementById('user-status').textContent || '';
    if (!st.includes('已登录') || st.includes('未登录')) problems.push('登录成功后 #user-status 仍为：' + st);
    const lb = document.getElementById('logout-btn');
    if (lb.hidden || lb.style.display === 'none') problems.push('登录成功后退出按钮仍隐藏');
  }

  // 2. 总览页 KPI 必须是带样式的卡片，而非纯文本堆叠，且严禁泄漏“对标...”内部设计文案或重复渲染区块
  location.hash = '#overview';
  await wait(700);
  if ((document.body.innerText || '').includes('对标')) {
    problems.push('页面可见文案泄漏了内部设计参考“对标...”字样，请从界面隐藏');
  }
  if (main.querySelectorAll('#overview-stats-board').length > 1) {
    problems.push('总览页 #overview-stats-board 被重复渲染了 ' + main.querySelectorAll('#overview-stats-board').length + ' 次');
  }
  const hero = main.querySelector('.hero');
  const kpiCards = main.querySelectorAll('.kpi-card');
  if (!hero) problems.push('总览页缺少 .hero 标题区（与 style.css 类名不一致）');
  else if (parseFloat(getComputedStyle(hero).paddingTop) < 8) problems.push('.hero 未应用内边距样式');
  if (kpiCards.length < features.length) {
    problems.push('总览页 KPI 卡片不足：' + kpiCards.length + '/' + features.length + '（缺少 .kpi-card 网格）');
  } else {
    for (const c of kpiCards) {
      const st = getComputedStyle(c);
      const val = (c.querySelector('.kpi-value') || {}).textContent || '';
      if (parseFloat(st.paddingTop) < 8 || !/\d/.test(val)) {
        problems.push('KPI 卡片未应用样式或未显示真实数量：' + (c.textContent || '').slice(0, 40));
        break;
      }
    }
  }

  // 3. 可视化页必须真实绘制带标签、自适应不溢出的 SVG
  const navEl = document.getElementById('nav');
  if (!navEl) problems.push('缺少 #nav 导航容器（AI 前端 DOM 契约不满足）');
  else navEl.querySelectorAll('a,button').forEach(el => {
    const href = el.getAttribute('href') || '';
    if (href === '#visualizations') el.click();
  });
  location.hash = '#visualizations';
  await wait(900);
  const svgCount = document.querySelectorAll('svg').length;
  if (svgCount < 3) problems.push('可视化页 SVG 数量不足：' + svgCount);
  if (main.querySelectorAll('.chart-card').length < 3 || main.querySelectorAll('.chart-title').length < 3) {
    problems.push('可视化页缺少 .chart-card / .chart-title 卡片与中文标题');
  }
  Array.from(document.querySelectorAll('svg')).forEach((s, i) => {
    if (!s.getAttribute('viewBox')) problems.push('第 ' + (i + 1) + ' 张 SVG 缺少 viewBox，会溢出容器');
    if (!s.querySelector('text')) problems.push('第 ' + (i + 1) + ' 张 SVG 缺少 <text> 坐标轴/数值/图例标签');
  });
  if (main.innerHTML.includes('页面不存在')) problems.push('可视化页出现「页面不存在」');
  if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 4) {
    problems.push('可视化页出现横向溢出滚动条（图表必须使用 viewBox + width:100% 自适应）');
  }

  // 4. 逐功能路由 + 表格真实字段内容 + 新增表单真实提交
  for (const f of features) {
    // login 功能键对应登录卡片页，已在登录态断言中单独验收，不按 CRUD 表格断言
    if (f.key === 'login') continue;
    location.hash = '#' + f.key;
    await wait(400);
    const html = main.innerHTML;
    if (!html || html.includes('页面不存在')) { problems.push('功能页 ' + f.key + ' 渲染异常'); continue; }

    // 4a. 业务动作面板门禁：卡片数须与 spec 声明一致，且至少一个无占位符动作能点通。
    // 只查「界面能否触达后端业务动作」，不把合理的业务错误（如活动不存在）误判为缺陷。
    const acts = f.actions || [];
    const actCards = main.querySelectorAll('#action-panel .action-card');
    actionCardsTotal += actCards.length;
    if (acts.length && actCards.length !== acts.length) {
      problems.push('功能页 ' + f.key + ' 业务动作卡片数 ' + actCards.length + '/' + acts.length + '（与规格声明不符）');
    }
    const clickable = Array.from(actCards).find(c => !c.querySelector('.action-param'));
    if (acts.length && clickable) {
      const abtn = clickable.querySelector('button');
      if (!abtn) problems.push('功能页 ' + f.key + ' 业务动作卡片缺少执行按钮');
      else {
        const cardTitle = (clickable.querySelector('.action-title') || {}).textContent || '';
        const isLoginCard = /登录|login/i.test(cardTitle) && !/注册|register/i.test(cardTitle);
        if (isLoginCard) {
          const lb = document.getElementById('logout-btn');
          if (lb && !lb.hidden && lb.style.display !== 'none') {
            lb.click();
            await wait(250);
            location.hash = '#' + f.key;
            await wait(350);
          }
          const freshCard = Array.from(main.querySelectorAll('#action-panel .action-card')).find(c =>
            /登录|login/i.test(((c.querySelector('.action-title') || {}).textContent || '')) && !/注册|register/i.test(((c.querySelector('.action-title') || {}).textContent || ''))
          );
          if (freshCard) {
            freshCard.querySelectorAll('.action-body').forEach(inp => {
              const fn = String(inp.dataset.field || '').toLowerCase();
              if (fn.includes('pass') || inp.type === 'password') inp.value = 'Admin1234';
              else if (fn.includes('captcha')) inp.value = '8888';
              else if (inp.tagName === 'INPUT') inp.value = 'admin';
            });
            const fbtn = freshCard.querySelector('button');
            if (fbtn) {
              fbtn.click();
              await wait(600);
              const ares = (document.getElementById('action-result') || {}).textContent || '';
              if (!ares.trim()) problems.push('功能页 ' + f.key + ' 点击登录业务动作后无结果展示');
              else if (/undefined|not defined|Internal Server Error|Traceback/.test(ares)) {
                problems.push('功能页 ' + f.key + ' 业务动作返回运行时错误：' + ares.slice(0, 120));
              } else {
                actionClicks++;
                const stAfter = (document.getElementById('user-status') || {}).textContent || '';
                if (!stAfter.includes('已登录') || stAfter.includes('未登录')) {
                  problems.push('功能页 ' + f.key + ' 快捷操作执行登录成功后 #user-status 未同步更新，仍为：' + stAfter);
                }
              }
            }
          }
        } else {
          abtn.click();
          await wait(600);
          const ares = (document.getElementById('action-result') || {}).textContent || '';
          if (!ares.trim()) problems.push('功能页 ' + f.key + ' 点击业务动作后无结果展示');
          else if (/undefined|not defined|Internal Server Error|Traceback/.test(ares)) {
            problems.push('功能页 ' + f.key + ' 业务动作返回运行时错误：' + ares.slice(0, 120));
          } else actionClicks++;
        }
      }
    }

    if (!html.includes(String(f.label || '')) && !/新增|添加|新建/.test(html)) {
      problems.push('功能页 ' + f.key + ' 未渲染对应功能（检查 featureKey 提取方式，须用 hash.slice(1)）');
      continue;
    }
    const table = main.querySelector('#data-list table');
    if (!table) {
      problems.push('功能页 ' + f.key + ' 未使用 <table> 呈现数据列表（严禁空卡片/省略实现）');
    } else {
      const thead = (table.querySelector('thead') || {}).textContent || '';
      const row = table.querySelector('tbody tr');
      if ((f.fields || []).length && !f.fields.some(x => thead.includes(String(x.label || x.name)))) {
        problems.push('功能页 ' + f.key + ' 表头未展示规格字段名称');
      }
      if (row) {
        const cells = Array.from(row.querySelectorAll('td')).map(td => (td.textContent || '').trim());
        const values = cells.filter(t => t && !/^(编辑|删除|新增|操作)$/.test(t));
        if (!values.length) problems.push('功能页 ' + f.key + ' 列表行只有按钮、没有真实字段值（空卡片占位）');
      }
    }
    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 4) {
      problems.push('功能页 ' + f.key + ' 出现横向溢出滚动条');
    }
    const addBtn = Array.from(main.querySelectorAll('button')).find(b =>
      /新增|添加|新建/.test(b.textContent || ''));
    if (!addBtn) { problems.push('功能页 ' + f.key + ' 找不到新增按钮'); continue; }
    addBtn.click();
    await wait(150);
    const form = main.querySelector('form');
    if (!form) { problems.push('功能页 ' + f.key + ' 点击新增后未弹出表单'); continue; }
    let markerField = null;
    let markerVal = '';
    for (const fld of (f.fields || [])) {
      const inp = form.querySelector('#' + fld.name) || form.querySelector('[name="' + fld.name + '"]');
      if (!inp || inp.tagName !== 'INPUT' && inp.tagName !== 'TEXTAREA' && inp.tagName !== 'SELECT') {
        problems.push('功能页 ' + f.key + ' 表单缺少字段 ' + fld.name + ' 的真实输入控件');
        continue;
      }
      if (inp.readOnly) {
        problems.push('功能页 ' + f.key + ' 表单字段 ' + fld.name + ' 被错误设为 readOnly，用户无法填写或选择');
        continue;
      }
      const low = (fld.name + ' ' + (fld.type || '')).toLowerCase();
      if (inp.tagName === 'SELECT') {
        const opt = Array.from(inp.options || []).find(o => o.value) || (inp.options && inp.options[0]);
        if (opt) inp.value = opt.value;
      } else if (/date|time|日期|时间/.test(low)) {
        inp.value = String(inp.type || '').toLowerCase() === 'date' ? '2026-12-25' : '2026-12-25 10:00:00';
      } else if (String(fld.type || '').toLowerCase() === 'number') {
        inp.value = '2';
      } else if (/pass|pwd|密码/.test(low)) {
        inp.value = 'Test1234';
      } else {
        const val = !markerField ? ('自测新增_' + f.key) : '自测数据';
        inp.value = val;
        if (!markerField) { markerField = fld.name; markerVal = val; }
      }
    }
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await wait(600);
    const toast = (document.getElementById('toast') || {}).textContent || '';
    if (/异常|失败|错误|undefined|not defined/.test(toast)) {
      problems.push('功能页 ' + f.key + ' 新增提交提示异常：' + toast.slice(0, 120));
    }
    // 真实校验：新增提交后，下方数据表格必须真正显示刚新增的记录（跳过只读聚合统计看板页）
    const isReadonlyStats = /stat|看板/i.test(String(f.key || '') + ' ' + String(f.label || ''));
    if (markerVal && !isReadonlyStats) {
      const tblText = (main.querySelector('#data-list') || {}).textContent || '';
      if (!tblText.includes(markerVal)) {
        problems.push('功能页 ' + f.key + ' 新增提交后下方表格未显示刚新增记录（' + markerVal + '），检查 POST 是否真正落库及 loadDataList 是否刷新表格');
      } else {
        // 顺带验证编辑(PUT)不会因为 form.method='PUT' 变成 GET 崩溃，且表格真实更新
        const targetTr = Array.from(main.querySelectorAll('#data-list tbody tr'))
          .find(tr => (tr.textContent || '').includes(markerVal));
        const rowBtns = targetTr ? Array.from(targetTr.querySelectorAll('button')) : [];
        const editBtn = rowBtns.find(b => (b.textContent || '').trim() === '编辑')
          || rowBtns.find(b => /编辑|修改/.test(b.textContent || ''));
        if (editBtn) {
          editBtn.click();
          await wait(200);
          const eform = main.querySelector('form');
          const einp = eform && (eform.querySelector('#' + markerField) || eform.querySelector('[name="' + markerField + '"]'));
          if (eform && einp) {
            const updVal = markerVal + '_已改';
            einp.value = updVal;
            eform.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
            await wait(600);
            const tblAfterEdit = (main.querySelector('#data-list') || {}).textContent || '';
            if (!tblAfterEdit.includes(updVal)) {
              problems.push('功能页 ' + f.key + ' 编辑提交后下方表格未更新为 ' + updVal + '（检查是否误用 form.method="PUT" 导致浏览器变成 GET 崩溃）');
            }
          }
        }
      }
    }
  }

  // 5. 总览页
  location.hash = '#overview';
  await wait(400);
  if (main.innerHTML.includes('页面不存在')) problems.push('总览页出现「页面不存在」');

  return { ok: !problems.length && !errors.length, mode: 'ai',
           problems, errors: errors.slice(0, 5), svg: svgCount,
           action_cards: actionCardsTotal, action_clicks: actionClicks,
           css_rules: cssRules, kpi_cards: kpiCards.length,
           status: (document.getElementById('user-status') || {}).textContent || '',
           features: features.length };
})()
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _chrome() -> str:
    for p in CHROME_CANDIDATES:
        if os.path.isfile(p):
            return p
    return ""


def check(url: str, timeout: float = 25.0) -> dict:
    """返回 {"ok": bool, "problems": [...], "errors": [...], "svg": int, ...}。"""
    chrome = _chrome()
    if not chrome:
        return {"ok": True, "skipped": "未找到 Chrome，跳过浏览器实测"}
    try:
        import websockets
        from websockets.sync.client import connect
    except Exception:
        return {"ok": True, "skipped": "未安装 websockets，跳过浏览器实测"}
    port = _free_port()
    profile = tempfile.mkdtemp(prefix="wb_browser_check_")
    cmd = [chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
           "--disable-dev-shm-usage", "--remote-debugging-port=%d" % port,
           "--user-data-dir=" + profile, "--window-size=1440,900", url]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        ws_url = ""
        deadline = time.time() + min(timeout, 15.0)
        while time.time() < deadline:
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json" % port, timeout=2) as r:
                    tabs = json.loads(r.read().decode("utf-8"))
                t = next((x for x in tabs if x.get("type") == "page"
                          and str(x.get("url", "")).startswith("http")), None)
                if t and t.get("webSocketDebuggerUrl"):
                    ws_url = t["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.3)
        if not ws_url:
            return {"ok": False, "problems": ["Chrome DevTools 未就绪"]}
        with connect(ws_url, max_size=8 * 1024 * 1024, open_timeout=timeout) as ws:
            exceptions = []

            def cdp(mid, method, params=None):
                ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
                # 每次 recv 必须有超时：Chrome CDP 偶发不回包时 ws.recv() 会永久阻塞，
                # 进而把整个「骨架与业务界面」编码任务挂死（表现为进度一直卡住）。
                recv_deadline = time.time() + max(5.0, timeout)
                while True:
                    left = recv_deadline - time.time()
                    if left <= 0:
                        raise TimeoutError("Chrome CDP 响应超时（%.0fs）" % timeout)
                    try:
                        raw = ws.recv(timeout=left)
                    except TypeError:      # 老版 websockets 不支持 recv(timeout=)
                        raw = ws.recv()
                    msg = json.loads(raw)
                    if msg.get("method") == "Runtime.exceptionThrown":
                        d = (msg.get("params") or {}).get("exceptionDetails") or {}
                        exceptions.append(str(d.get("text") or "") + " "
                                          + str((d.get("exception") or {}).get("description") or "")[:300])
                    if msg.get("id") == mid:
                        return msg

            cdp(1, "Runtime.enable")
            cdp(2, "Page.enable")
            cdp(3, "Page.navigate", {"url": url})
            time.sleep(1.0)
            res = cdp(4, "Runtime.evaluate", {"expression": CHECK_JS,
                                              "awaitPromise": True, "returnByValue": True})
            val = (res.get("result") or {}).get("result") or {}
            out = val.get("value") or {"ok": False, "problems": ["浏览器脚本未返回结果：%s" % str(res)[:300]]}
            if exceptions:
                out["exceptions"] = exceptions[:5]
                out["ok"] = False
            return out
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "problems": ["浏览器实测异常：%s" % e]}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except Exception:
            proc.kill()
        try:
            import shutil
            shutil.rmtree(profile, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    print(json.dumps(check(sys.argv[1]), ensure_ascii=False, indent=1))
