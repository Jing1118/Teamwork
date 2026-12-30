"""codegen.py — 真实代码生成器（DesignSpec → 可运行工程）

与旧版 `llm.MockLLM.build_artifact()` 的区别：
  · 旧版：一个任务生成一个 36 行 `module_T_xxx.py` 骨架，finalizer 拼成“模块卡片”页；
  · 新版：按 DesignSpec 的**文件计划**写真实工程：
        main.py / app/db.py / app/registry.py / app/server.py
        app/features/<feature>.py
        web/index.html / web/app.js / web/style.css
        tests/test_T_xxx.py
    每个编码任务写自己负责的文件；每个测试任务真跑 unittest。

当前生成器面向“个人小助手”这一类应用（记录/分类/统计/提醒/导出/搜索），
不依赖大模型，保证课堂演示可复现。接真实模型后，只需替换本文件的
write_feature()/scaffold()，任务图、测试、错误路由、人工门禁都不用改。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from artifacts import check_python_code
import visual_web

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _write(root: str, rel: str, content: str) -> str:
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    return rel


def _slug(task_id: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", task_id or "task").strip("_") or "task"


def _read(root: str, rel: str) -> str:
    try:
        with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def _check_all(root: str, files: List[str]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for rel in files:
        if not rel.endswith(".py"):
            continue
        code = _read(root, rel)
        result = check_python_code(code)
        for issue in result.get("issues", []):
            issues.append({"file": rel, **issue})
    return issues


# ---------------------------------------------------------------------------
# 参考实现模板包：社团活动报名与签到平台
# ---------------------------------------------------------------------------
# 当 DesignSpec 属于“社团活动 / 报名 / 签到”类应用时，直接使用
# templates/club_activity 下的完整参考实现（安全注册登录、活动管理、报名容量
# 校验、签到、现代化前端 SPA），避免重新编排时退回旧版“个人小助手”模板。
CLUB_PACK_KEYS = {"user_registration", "activity_management", "registration", "activity_status"}


def _club_pack_dir() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "club_activity")


def _use_club_pack(spec: Dict[str, Any]) -> bool:
    if not os.path.isfile(os.path.join(_club_pack_dir(), "web", "app.js")):
        return False
    keys = set(spec.get("feature_keys") or [])
    if not keys:
        keys = {f.get("key") for f in (spec.get("features") or []) if isinstance(f, dict)}
    name = str((spec.get("project") or {}).get("name") or "")
    return CLUB_PACK_KEYS.issubset(keys) or "社团" in name


def _scaffold_from_club_pack(root: str, spec: Dict[str, Any],
                             design: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    pack = _club_pack_dir()
    files: List[str] = []
    # 切换到模板包时清掉上一轮遗留的通用功能模块，避免注册重复/冲突路由
    feat_dir = os.path.join(root, "app", "features")
    if os.path.isdir(feat_dir):
        for fn in os.listdir(feat_dir):
            if fn.endswith(".py") and not fn.startswith("__"):
                try:
                    os.remove(os.path.join(feat_dir, fn))
                except OSError:
                    pass
    for dirpath, dirnames, filenames in os.walk(pack):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in filenames:
            if fn.endswith((".pyc", ".pyo")):
                continue
            src = os.path.join(dirpath, fn)
            rel = os.path.relpath(src, pack).replace("\\", "/")
            dst = os.path.join(root, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            files.append(rel)
    design = design or {}
    theme = design.get("theme") or {}
    ai_ok = bool(design.get("ai_generated"))
    if ai_ok and theme:
        # AI 设计契约落到品牌变量与定制样式，让同一模板包按项目呈现不同视觉主题
        css_path = os.path.join(root, "web", "style.css")
        with open(css_path, "a", encoding="utf-8") as f:
            f.write("\n/* ---- AI 按本项目定制的视觉主题 ---- */\n"
                    ":root { --brand: %s; --brand-2: %s; --bg: %s; }\n"
                    ".sidebar { background: linear-gradient(145deg, %s 0%%, %s 46%%, %s 100%%) !important; }\n"
                    ".btn.primary { background: linear-gradient(135deg, %s, %s) !important; }\n"
                    "%s\n" % (
                        theme.get("primary", "#4f46e5"),
                        theme.get("secondary", "#7c3aed"),
                        theme.get("surface", "#f3f5fb"),
                        theme.get("hero_from", "#3730a3"),
                        theme.get("primary", "#4f46e5"),
                        theme.get("hero_to", "#7c3aed"),
                        theme.get("primary", "#4f46e5"),
                        theme.get("secondary", "#7c3aed"),
                        design.get("custom_css", "")))
        files.append(_write(root, "web/design_meta.json", json.dumps({
            "ai_generated": True,
            "design_note": design.get("design_note", ""),
            "hero_title": design.get("hero_title", ""),
            "theme": theme,
            "visual_engine": "visual_web.py",
        }, ensure_ascii=False, indent=1)))
    initial_manifest = {
        "project": spec["project"]["name"],
        "spec_version": spec.get("version", "DESIGN-SPEC-V1"),
        "features": spec.get("features", []),
        "feature_keys": spec.get("feature_keys", []),
        "entry": "main.py",
        "run": "python main.py",
        "template_pack": "club_activity",
        "visual_designer": "llm" if ai_ok else "baseline",
        "design_note": design.get("design_note", ""),
    }
    files.append(_write(root, "project_manifest.json",
                        json.dumps(initial_manifest, ensure_ascii=False, indent=1)))
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    issues = _check_all(root, files)
    # 框架文件（server.py / db.py）本身就要调用底层数据层函数，不适用 feature 模块的禁用规则
    issues = [i for i in issues
              if not (str(i.get("file", "")) in ("app/server.py", "app/db.py", "app/registry.py")
                      and "feature 模块禁止使用" in str(i.get("text", "")))]
    return {"ok": not any(i.get("level") == "blocker" for i in issues),
            "files": files, "issues": issues, "pack": "club_activity",
            "ai_visual_design": ai_ok}


def _club_pack_feature(root: str, key: str, task_id: str) -> Optional[Dict[str, Any]]:
    """模板包内的功能模块：已有实现直接复用（不覆盖已生成的工程文件）。"""
    pack_feature = os.path.join(_club_pack_dir(), "app", "features", "%s.py" % key)
    if not os.path.isfile(pack_feature):
        return None
    files: List[str] = []
    rel = "app/features/%s.py" % key
    dst = os.path.join(root, *rel.split("/"))
    if not os.path.isfile(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(pack_feature, dst)
    files.append(rel)
    test_rel = "tests/test_%s.py" % _slug(task_id)
    test_dst = os.path.join(root, *test_rel.split("/"))
    if not os.path.isfile(test_dst):
        pack_test = os.path.join(_club_pack_dir(), *test_rel.split("/"))
        if os.path.isfile(pack_test):
            shutil.copyfile(pack_test, test_dst)
            files.append(test_rel)
    issues = _check_all(root, files)
    return {"ok": not any(i.get("level") == "blocker" for i in issues),
            "files": files, "issues": issues, "feature": key, "pack": "club_activity"}


# ---------------------------------------------------------------------------
# 生成的工程：基础文件
# ---------------------------------------------------------------------------
APP_INIT = '''"""个人小助手应用包。"""
'''


APP_DB = r'''"""SQLite 数据访问层（标准库，无第三方依赖）。"""
import os
import sqlite3

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("APP_DB") or os.path.join(BASE, "data", "app.db")


def init(path=None):
    """切换数据库路径（测试用临时库）。"""
    global DB_PATH
    if path:
        DB_PATH = os.path.abspath(path)
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    return DB_PATH


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = connect()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT '未分类',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                remind_at TEXT,
                done INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def query(sql, params=()):
    conn = connect()
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def execute(sql, params=()):
    conn = connect()
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 稳定数据层 API（feature 模块只能调用这三个 + remove，避免手写 SQL 签名出错）
# ---------------------------------------------------------------------------
def all_rows(table):
    """取整表，按 id 倒序 → list[dict]。"""
    return query("SELECT * FROM %s ORDER BY id DESC" % table)


def find(table, **where):
    """按等值条件取多条 → list[dict]（自动按 id 倒序）。"""
    keys = list(where.keys())
    if not keys:
        return all_rows(table)
    sql = "SELECT * FROM %s WHERE %s ORDER BY id DESC" % (
        table, " AND ".join("%s = ?" % k for k in keys))
    return query(sql, tuple(where[k] for k in keys))


def put(table, data, id=None):
    """写入一条记录：不传 id 为新增（返回新 id），传 id 为更新（返回该 id）。"""
    keys = list(data.keys())
    if not keys:
        raise ValueError("put 需要至少一个字段")
    if id is None:
        sql = "INSERT INTO %s(%s) VALUES(%s)" % (
            table, ", ".join(keys), ", ".join("?" for _ in keys))
        return execute(sql, tuple(data[k] for k in keys))
    sql = "UPDATE %s SET %s WHERE id = ?" % (table, ", ".join("%s = ?" % k for k in keys))
    execute(sql, tuple(data[k] for k in keys) + (id,))
    return id


def remove(table, id):
    """按 id 删除一条记录。"""
    execute("DELETE FROM %s WHERE id = ?" % table, (id,))
    return id
'''


APP_REGISTRY = r'''"""极简路由注册表：把各 feature 模块注册的 handler 串起来。"""
import json
import re


class Response:
    def __init__(self, body="", status=200,
                 content_type="application/json; charset=utf-8", headers=None):
        self.body = body
        self.status = status
        self.content_type = content_type
        self.headers = headers or {}


class Registry:
    def __init__(self):
        self.routes = []

    def add(self, method, pattern, handler):
        regex = "^" + re.sub(r"<(\w+)>", r"(?P<\1>[^/]+)", pattern) + "$"
        self.routes.append((method.upper(), re.compile(regex), handler))

    def dispatch(self, method, path, query, body):
        for m, regex, handler in self.routes:
            if m != method.upper():
                continue
            match = regex.match(path)
            if not match:
                continue
            try:
                result = handler(match.groupdict(), query, body)
            except Exception as exc:
                return Response(
                    json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                               ensure_ascii=False), 500)
            if isinstance(result, Response):
                return result
            if isinstance(result, tuple):
                return Response(json.dumps(result[1], ensure_ascii=False, default=str), result[0])
            return Response(json.dumps(result, ensure_ascii=False, default=str), 200)
        return Response(json.dumps({"ok": False, "error": "not found: " + path},
                                   ensure_ascii=False), 404)
'''


APP_SERVER = r'''"""HTTP 服务：静态页面 + JSON API + 动态加载 feature 模块。"""
import importlib.util
import json
import os
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(BASE, "web")
FEATURES = os.path.join(BASE, "app", "features")

if BASE not in sys.path:
    sys.path.insert(0, BASE)

from app import db  # noqa: E402
from app.registry import Registry  # noqa: E402

REGISTRY = None
LOADED_FEATURES = []


def _load_features(registry):
    loaded = []
    if not os.path.isdir(FEATURES):
        return loaded
    for name in sorted(os.listdir(FEATURES)):
        if not name.endswith(".py") or name.startswith("_"):
            continue
        path = os.path.join(FEATURES, name)
        mod_name = "app.features." + name[:-3]
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            continue
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as exc:
            print("[feature] 加载失败 %s: %s" % (name, exc))
            continue
        if hasattr(mod, "register"):
            try:
                mod.register(registry)
                loaded.append(name[:-3])
            except Exception as exc:
                print("[feature] 注册失败 %s: %s" % (name, exc))
    return loaded


def _meta(params, query, body):
    manifest = {}
    try:
        with open(os.path.join(BASE, "project_manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception:
        pass
    features = manifest.get("features") or []
    return {
        "ok": True,
        "title": manifest.get("project") or "个人小助手",
        "features": features,
        "feature_keys": [f.get("key") for f in features],
        "loaded_features": LOADED_FEATURES,
        "version": manifest.get("spec_version") or "DESIGN-SPEC-V1",
    }


def build_registry():
    registry = Registry()
    registry.add("GET", "/api/health", lambda *a: {"ok": True, "service": "assistant"})
    registry.add("GET", "/api/meta", _meta)
    global LOADED_FEATURES
    LOADED_FEATURES = _load_features(registry)
    return registry


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, response):
        body = response.body
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in response.headers.items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        if path in ("/", "/index.html"):
            return self._serve_file(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
        if path in ("/app.js", "/style.css"):
            ctype = "application/javascript; charset=utf-8" if path.endswith(".js") else "text/css; charset=utf-8"
            return self._serve_file(os.path.join(WEB, path.lstrip("/")), ctype)
        if path == "/manifest.json":
            return self._serve_file(os.path.join(WEB, "manifest.json"),
                                    "application/manifest+json; charset=utf-8")
        if path == "/sw.js":
            return self._serve_file(os.path.join(WEB, "sw.js"),
                                    "application/javascript; charset=utf-8")
        body = {}
        if self.command in ("POST", "PUT", "PATCH"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                body = json.loads(raw or "{}")
            except Exception:
                body = {}
        global REGISTRY
        if REGISTRY is None:
            REGISTRY = build_registry()
        response = REGISTRY.dispatch(self.command, path, query, body)
        self._send(response)

    def _serve_file(self, path, content_type):
        from app.registry import Response
        try:
            with open(path, "rb") as f:
                body = f.read()
            self._send(Response(body, 200, content_type))
        except FileNotFoundError:
            self._send(Response("not found", 404, "text/plain; charset=utf-8"))

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def do_PUT(self):
        self._handle()

    def do_DELETE(self):
        self._handle()


def create_server(port=8080, host="127.0.0.1"):
    global REGISTRY
    db.init_db()
    REGISTRY = build_registry()
    return ThreadingHTTPServer((host, port), Handler)


def main():
    port = 8080
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    server = create_server(port)
    url = "http://127.0.0.1:%d/" % port
    print("=" * 56)
    print("  个人小助手已启动：%s" % url)
    print("  已加载功能：%s" % ", ".join(LOADED_FEATURES))
    print("  按 Ctrl+C 退出")
    print("=" * 56)
    # 被编排器作为预览子进程拉起时（APP_NO_BROWSER=1）不再额外弹系统浏览器
    if not os.environ.get("APP_NO_BROWSER"):
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("已退出")


if __name__ == "__main__":
    main()
'''


MAIN_PY = r'''# -*- coding: utf-8 -*-
"""个人小助手启动入口：python main.py [端口]"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from app.server import main

if __name__ == "__main__":
    main()
'''


WEB_HTML = r'''<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<meta name="theme-color" content="#4f46e5">
<link rel="manifest" href="/manifest.json">
<link rel="stylesheet" href="/style.css">
</head>
<body>
<div class="app-shell">
  <aside class="sidebar" id="sidebar">
    <div class="brand">
      <div class="brand-mark"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg></div>
      <div><div class="brand-title" id="app-title">__TITLE__</div><div class="brand-sub">GUI 交付工作台</div></div>
    </div>
    <nav class="nav" id="main-nav"></nav>
    <div class="sidebar-foot">
      <div class="conn" id="status"><i class="dot"></i><span>连接中…</span></div>
      <button class="theme-btn" id="theme-btn" title="切换深浅色">◐ 深色模式</button>
    </div>
  </aside>
  <div class="main-wrap">
    <header class="topbar">
      <div class="topbar-left">
        <button class="icon-btn mobile-menu" id="mobile-menu" title="菜单">☰</button>
        <div><div class="crumb">__TITLE__ / <span id="crumb-view">概览</span></div><h1 id="page-title">概览</h1></div>
      </div>
      <div class="topbar-right">
        <div class="search-box"><span>⌕</span><input id="top-q" type="search" placeholder="搜索当前页面…"></div>
        <button class="btn primary" id="quick-new">＋ 新建</button>
      </div>
    </header>
    <main class="content" id="content"><div class="empty-state"><b>正在加载项目数据…</b></div></main>
  </div>
</div>
<div class="toast" id="toast"></div>
<div class="confirm-mask hidden" id="confirm-mask">
  <div class="confirm-box">
    <h4 id="confirm-title">确认操作</h4><p id="confirm-text"></p>
    <div class="confirm-actions"><button class="btn" id="confirm-no">取消</button><button class="btn danger" id="confirm-yes">确认</button></div>
  </div>
</div>
<div class="modal-mask hidden" id="form-mask">
  <div class="form-modal">
    <div class="card-head"><h3 id="form-title">新建记录</h3><button class="icon-btn" id="form-close">✕</button></div>
    <form id="dynamic-form"><div id="form-fields" class="form-grid"></div>
      <div class="form-actions"><button class="btn" type="button" id="form-cancel">取消</button><button class="btn primary" type="submit">保存</button></div>
    </form>
  </div>
</div>
<script src="/app.js"></script>
</body>
</html>
'''


WEB_JS = r'''const state = {
  meta:null, features:[], entities:[], view:'overview', feature:null,
  items:[], editingId:null, confirmCb:null, q:'', counts:{}
};

async function api(path, options) {
  const opts = options || {};
  const res = await fetch(path, {
    method: opts.method || 'GET',
    headers: opts.body ? { 'Content-Type': 'application/json' } : undefined,
    body: opts.body ? JSON.stringify(opts.body) : undefined
  });
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { raw: text }; }
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}
function $(id) { return document.getElementById(id); }
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function setConn(msg, bad) {
  const el = $('status');
  el.className = 'conn ' + (bad ? 'bad' : 'ok');
  el.innerHTML = '<i class="dot"></i><span>' + esc(msg) + '</span>';
}
let toastTimer = null;
function toast(msg, bad) {
  const el = $('toast');
  el.textContent = msg;
  el.className = 'toast show ' + (bad ? 'bad' : 'ok');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2800);
}
function askConfirm(title, text, cb) {
  $('confirm-title').textContent = title;
  $('confirm-text').textContent = text;
  state.confirmCb = cb;
  $('confirm-mask').classList.remove('hidden');
}
function fmt(v) {
  if (v == null || v === '') return '<span class="muted">—</span>';
  if (typeof v === 'object') return esc(JSON.stringify(v));
  return esc(String(v).replace('T', ' ').slice(0, 60));
}

function featureByKey(k) { return state.features.find(f => f.key === k) || null; }
function fieldLabel(f, name) {
  const x = (f.fields || []).find(t => t.name === name);
  return x ? (x.label || x.name) : name;
}

async function boot() {
  try {
    state.meta = await api('/api/meta');
    state.features = state.meta.features || [];
    state.entities = state.meta.entities || [];
    const title = (state.meta.project && state.meta.project.name) || '__TITLE__';
    document.title = title;
    $('app-title').textContent = title;
    $('crumb-view').textContent = '概览';
    // 动态侧栏
    const nav = [];
    nav.push('<button class="nav-item active" data-view="overview"><span class="nav-ico">◈</span>项目概览</button>');
    state.features.forEach(f => nav.push(
      '<button class="nav-item" data-view="' + esc(f.key) + '"><span class="nav-ico">▤</span>' + esc(f.label || f.key) +
      '<span class="nav-badge" data-count="' + esc(f.key) + '"></span></button>'));
    nav.push('<button class="nav-item" data-view="spec"><span class="nav-ico">◎</span>规则与验收</button>');
    $('main-nav').innerHTML = nav.join('');
    $('main-nav').querySelectorAll('.nav-item').forEach(b => b.addEventListener('click', () => switchView(b.dataset.view)));
    $('quick-new').addEventListener('click', () => {
      const f = state.view === 'overview' ? state.features[0] : featureByKey(state.view);
      if (f) openForm(f, null); else toast('当前没有可新建的功能模块', true);
    });
    // 预取各功能条目数
    await Promise.all(state.features.map(async f => {
      try { const r = await api('/api/' + encodeURIComponent(f.key)); state.counts[f.key] = (r.items || []).length; }
      catch (e) { state.counts[f.key] = 0; }
    }));
    document.querySelectorAll('[data-count]').forEach(el => {
      const c = state.counts[el.dataset.count];
      el.textContent = c == null ? '' : c;
    });
    await switchView('overview');
    setConn('服务已连接', false);
  } catch (e) {
    setConn('后端未连接', true);
    toast('后端未连接：' + e.message, true);
    $('content').innerHTML = '<div class="empty-state"><div class="empty-ico">⚠</div><b>无法连接后端服务</b><span>请确认生成工程正在运行</span></div>';
  }
}

async function switchView(view) {
  state.view = view;
  state.q = '';
  $('top-q').value = '';
  $('sidebar').classList.remove('open');
  document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === view));
  const f = featureByKey(view);
  const title = view === 'overview' ? '项目概览' : view === 'spec' ? '规则与验收' : ((f && f.label) || view);
  $('crumb-view').textContent = title;
  $('page-title').textContent = title;
  $('quick-new').classList.toggle('hidden', view === 'overview' || view === 'spec');
  if (view === 'overview') await renderOverview();
  else if (view === 'spec') await renderSpec();
  else if (f) await renderFeature(f);
}

function renderOverview() {
  const proj = state.meta.project || {};
  const totalRows = Object.values(state.counts).reduce((a, b) => a + (b || 0), 0);
  const loaded = (state.meta.loaded_features || []).length;
  document.getElementById('content').innerHTML = `
    <div class="hero">
      <div><div class="hero-kicker">${esc(proj.goal || 'AI 软件工厂 · 自动生成交付工程')}</div>
        <h2>欢迎使用 ${esc(proj.name || '__TITLE__')}</h2>
        <p>${esc(proj.scope_note || '本系统由需求 → 设计 → 编码 → 测试 → 交付全链路生成，功能与数据均真实可操作。')}</p></div>
      ${state.features.length ? '<button class="btn primary lg" id="hero-start">进入第一个模块 →</button>' : ''}
    </div>
    <div class="kpi-grid">
      <div class="kpi"><div class="kpi-label">功能模块</div><div class="kpi-num">${state.features.length}</div><div class="kpi-sub">已定义业务功能</div></div>
      <div class="kpi"><div class="kpi-label">数据实体</div><div class="kpi-num">${state.entities.length}</div><div class="kpi-sub">持久化数据表</div></div>
      <div class="kpi"><div class="kpi-label">已加载代码模块</div><div class="kpi-num">${loaded}</div><div class="kpi-sub">后端真实注册</div></div>
      <div class="kpi"><div class="kpi-label">业务数据总量</div><div class="kpi-num">${totalRows}</div><div class="kpi-sub">实时统计</div></div>
    </div>
    <div class="card">
      <div class="card-head"><h3>功能导航</h3><span class="hint">点击卡片进入对应模块，直接增删改查真实数据</span></div>
      <div class="feature-grid" id="feature-grid">
        ${state.features.map((f, i) => `
          <div class="feature-card" data-key="${esc(f.key)}">
            <div class="fc-top"><span class="fc-icon">${['◈','▤','▦','◷','⇩','◉','◆'][i % 7]}</span>
              <span class="badge">${state.counts[f.key] || 0} 条</span></div>
            <h4>${esc(f.label || f.key)}</h4>
            <p>${esc(f.desc || '')}</p>
            <div class="fc-foot"><span>${(f.fields || []).length} 个字段 · ${(f.actions || []).length} 个动作</span><b>进入 →</b></div>
          </div>`).join('') || '<p class="empty">尚未定义功能模块。</p>'}
      </div>
    </div>
    ${(proj.users || []).length ? `<div class="card"><div class="card-head"><h3>目标用户</h3></div><div class="chip-row">${proj.users.map(u => '<span class="chip">' + esc(u) + '</span>').join('')}</div></div>` : ''}
  `;
  const hs = $('hero-start'); if (hs) hs.addEventListener('click', () => state.features[0] && switchView(state.features[0].key));
  document.querySelectorAll('.feature-card').forEach(el => el.addEventListener('click', () => switchView(el.dataset.key)));
}

async function loadItems(f) {
  const r = await api('/api/' + encodeURIComponent(f.key));
  state.items = r.items || [];
  state.counts[f.key] = state.items.length;
  const badge = document.querySelector('[data-count="' + f.key + '"]');
  if (badge) badge.textContent = state.items.length;
}

async function renderFeature(f) {
  await loadItems(f);
  drawFeatureTable(f);
}

function drawFeatureTable(f) {
  const fields = f.fields || [];
  const q = state.q.trim().toLowerCase();
  const rows = q ? state.items.filter(r => Object.values(r).some(v => String(v == null ? '' : v).toLowerCase().includes(q))) : state.items;
  const cols = fields.slice(0, 8);
  document.getElementById('content').innerHTML = `
    <div class="card">
      <div class="card-head"><div><h3>${esc(f.label || f.key)}</h3><p class="sub">${esc(f.desc || '')}</p></div>
        <button class="btn primary" id="add-btn">＋ 新增${esc(f.label || '记录')}</button></div>
      ${(f.business_rules || []).length ? '<div class="rule-strip">' + f.business_rules.map(r => '<span>✓ ' + esc(r) + '</span>').join('') + '</div>' : ''}
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>ID</th>${cols.map(c => '<th>' + esc(c.label || c.name) + '</th>').join('')}<th class="th-op">操作</th></tr></thead>
        <tbody>${rows.map(r => `<tr>
          <td class="mono">${esc(r.id)}</td>
          ${cols.map(c => '<td title="' + esc(r[c.name]) + '">' + fmt(r[c.name]) + '</td>').join('')}
          <td class="op-cell"><button class="btn sm" data-edit="${esc(r.id)}">编辑</button><button class="btn sm danger" data-del="${esc(r.id)}">删除</button></td>
        </tr>`).join('')}</tbody>
      </table></div>
      ${rows.length ? '' : '<div class="empty-state"><div class="empty-ico">▤</div><b>暂无数据</b><span>点击「新增」写入第一条真实数据</span></div>'}
      <div class="table-foot">显示 ${rows.length} / ${state.items.length} 条 · 数据来自后端真实持久化存储</div>
    </div>
    ${(f.acceptance || []).length ? `<div class="card"><div class="card-head"><h3>验收标准</h3></div><ul class="rule-list">${f.acceptance.map(a => '<li>' + esc(a) + '</li>').join('')}</ul></div>` : ''}
  `;
  $('add-btn').addEventListener('click', () => openForm(f, null));
  document.querySelectorAll('[data-edit]').forEach(b => b.addEventListener('click', () => {
    const row = state.items.find(x => String(x.id) === String(b.dataset.edit));
    if (row) openForm(f, row);
  }));
  document.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', () => {
    const id = b.dataset.del;
    askConfirm('删除记录', '确定删除 ID=' + id + ' 的数据？此操作不可撤销。', async () => {
      try { await api('/api/' + encodeURIComponent(f.key) + '/' + encodeURIComponent(id), { method: 'DELETE' });
        await loadItems(f); drawFeatureTable(f); toast('已删除', false); } catch (e) { toast('删除失败：' + e.message, true); }
    });
  }));
}

function openForm(f, row) {
  state.editingId = row ? row.id : null;
  $('form-title').textContent = (row ? '编辑 ' : '新增 ') + (f.label || f.key);
  $('form-fields').innerHTML = (f.fields || []).map(c => {
    const t = c.type || 'text', val = row ? (row[c.name] == null ? '' : row[c.name]) : '';
    const req = c.required ? '<em>*</em>' : '';
    let ctrl;
    if (t === 'textarea') ctrl = '<textarea name="' + esc(c.name) + '" rows="3" ' + (c.required ? 'required' : '') + '>' + esc(val) + '</textarea>';
    else if (t === 'select') ctrl = '<select name="' + esc(c.name) + '" ' + (c.required ? 'required' : '') + '><option value="">请选择</option>' +
      (c.options || []).map(o => '<option value="' + esc(o) + '"' + (String(val) === String(o) ? ' selected' : '') + '>' + esc(o) + '</option>').join('') + '</select>';
    else ctrl = '<input name="' + esc(c.name) + '" type="' + (t === 'password' ? 'password' : t === 'number' ? 'number' : t === 'datetime' ? 'datetime-local' : 'text') +
      '" value="' + esc(t === 'password' ? '' : val) + '" ' + (c.required && !row ? 'required' : '') + ' placeholder="' + esc(c.label || c.name) + '">';
    return '<label class="field"><span>' + esc(c.label || c.name) + req + '</span>' + ctrl + '</label>';
  }).join('') || '<p class="empty">该模块没有声明字段。</p>';
  $('form-mask').classList.remove('hidden');
}

async function renderSpec() {
  document.getElementById('content').innerHTML = `
    <div class="card"><div class="card-head"><h3>业务规则与验收口径</h3><span class="hint">来自 design_spec.json，与后端实现一一对应</span></div>
      ${state.features.map(f => `
        <div class="spec-block">
          <div class="spec-head"><h4>${esc(f.label || f.key)}</h4><span class="badge">${esc(f.entity || '')}</span></div>
          <p class="sub">${esc(f.desc || '')}</p>
          ${(f.business_rules || []).length ? '<div class="spec-row"><b>业务规则</b><ul>' + f.business_rules.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul></div>' : ''}
          ${(f.acceptance || []).length ? '<div class="spec-row"><b>验收标准</b><ul>' + f.acceptance.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul></div>' : ''}
          ${(f.review_notes || []).length ? '<div class="spec-row"><b>评审备注</b><ul>' + f.review_notes.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul></div>' : ''}
          ${(f.actions || []).length ? '<div class="spec-row"><b>业务动作</b><div class="chip-row">' + f.actions.map(a =>
            '<span class="chip mono">' + esc(a.method) + ' ' + esc(a.path) + ' · ' + esc(a.label) + '</span>').join('') + '</div></div>' : ''}
        </div>`).join('') || '<p class="empty">暂无规格说明。</p>'}
    </div>
  `;
}

document.addEventListener('DOMContentLoaded', () => {
  const savedTheme = localStorage.getItem('genapp-theme') || 'light';
  document.documentElement.dataset.theme = savedTheme;
  $('theme-btn').textContent = savedTheme === 'dark' ? '☀ 浅色模式' : '◐ 深色模式';
  $('theme-btn').addEventListener('click', () => {
    const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = t;
    localStorage.setItem('genapp-theme', t);
    $('theme-btn').textContent = t === 'dark' ? '☀ 浅色模式' : '◐ 深色模式';
  });
  $('mobile-menu').addEventListener('click', () => $('sidebar').classList.toggle('open'));
  $('top-q').addEventListener('input', () => {
    state.q = $('top-q').value;
    const f = featureByKey(state.view);
    if (f) drawFeatureTable(f);
  });
  $('confirm-no').addEventListener('click', () => $('confirm-mask').classList.add('hidden'));
  $('confirm-yes').addEventListener('click', async () => {
    $('confirm-mask').classList.add('hidden');
    const cb = state.confirmCb; state.confirmCb = null;
    if (cb) await cb();
  });
  ['form-close', 'form-cancel'].forEach(id => $(id).addEventListener('click', () => $('form-mask').classList.add('hidden')));
  $('form-mask').addEventListener('click', e => { if (e.target === $('form-mask')) $('form-mask').classList.add('hidden'); });
  $('dynamic-form').addEventListener('submit', async e => {
    e.preventDefault();
    const f = featureByKey(state.view);
    if (!f) return;
    const fd = new FormData(e.target);
    const body = {};
    for (const [k, v] of fd.entries()) {
      if (v !== '' && !(state.editingId && v === '')) body[k] = v;
    }
    try {
      const url = '/api/' + encodeURIComponent(f.key) + (state.editingId ? '/' + encodeURIComponent(state.editingId) : '');
      await api(url, { method: state.editingId ? 'PUT' : 'POST', body });
      $('form-mask').classList.add('hidden');
      e.target.reset();
      await loadItems(f); drawFeatureTable(f);
      toast(state.editingId ? '已保存修改' : '已新增记录', false);
    } catch (err) { toast('保存失败：' + err.message, true); }
  });
  boot();
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
});
'''


WEB_CSS = r'''* { box-sizing: border-box; }
:root {
  color-scheme: light;
  --ink:#111827; --muted:#6b7280; --line:#e5e7eb; --soft:#f8fafc; --card:#ffffff;
  --bg:#f3f5f9; --brand:#4f46e5; --brand-2:#6366f1; --brand-soft:#eef2ff;
  --danger:#dc2626; --ok:#059669; --shadow:0 1px 3px rgba(15,23,42,.06),0 8px 24px rgba(15,23,42,.04);
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --ink:#e5e7eb; --muted:#94a3b8; --line:#273449; --soft:#111a2b; --card:#162033;
  --bg:#0b1220; --brand:#818cf8; --brand-2:#6366f1; --brand-soft:#1e293b;
  --danger:#f87171; --ok:#34d399; --shadow:0 1px 3px rgba(0,0,0,.3);
}
body { margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; font-size:14px; line-height:1.55; }
.app-shell { display:flex; min-height:100vh; }
.sidebar { width:246px; flex:0 0 246px; background:var(--card); border-right:1px solid var(--line); display:flex; flex-direction:column; position:sticky; top:0; height:100vh; }
.brand { display:flex; align-items:center; gap:11px; padding:22px 18px; border-bottom:1px solid var(--line); }
.brand-mark { width:38px; height:38px; border-radius:10px; background:linear-gradient(135deg,var(--brand),#7c3aed); color:#fff; display:flex; align-items:center; justify-content:center; }
.brand-title { font-weight:700; font-size:15px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:150px; }
.brand-sub { color:var(--muted); font-size:11px; }
.nav { padding:14px 10px; display:grid; gap:4px; }
.nav-item { border:0; background:transparent; color:var(--muted); text-align:left; padding:10px 12px; border-radius:9px; font:inherit; font-size:13px; cursor:pointer; display:flex; align-items:center; gap:10px; }
.nav-item:hover { background:var(--soft); color:var(--ink); }
.nav-item.active { background:var(--brand-soft); color:var(--brand); font-weight:600; }
.nav-ico { width:18px; text-align:center; font-size:15px; }
.sidebar-foot { margin-top:auto; padding:14px 16px; border-top:1px solid var(--line); display:grid; gap:8px; }
.conn { display:flex; align-items:center; gap:8px; font-size:12px; color:var(--muted); }
.dot { width:8px; height:8px; border-radius:50%; background:#f59e0b; display:inline-block; }
.conn.ok .dot { background:var(--ok); } .conn.bad .dot { background:var(--danger); }
.theme-btn { border:1px solid var(--line); background:var(--soft); color:var(--muted); border-radius:8px; padding:7px 10px; font:inherit; font-size:12px; cursor:pointer; }
.main-wrap { flex:1; min-width:0; }
.topbar { height:68px; background:var(--card); border-bottom:1px solid var(--line); padding:0 26px; display:flex; align-items:center; justify-content:space-between; gap:16px; position:sticky; top:0; z-index:5; }
.topbar-left { display:flex; align-items:center; gap:12px; }
.crumb { font-size:11px; color:var(--muted); }
.topbar h1 { margin:0; font-size:18px; font-weight:700; }
.topbar-right { display:flex; align-items:center; gap:10px; }
.search-box { display:flex; align-items:center; gap:7px; background:var(--soft); border:1px solid var(--line); border-radius:9px; padding:0 10px; color:var(--muted); }
.search-box input { border:0; background:transparent; outline:0; padding:8px 0; width:190px; color:var(--ink); font:inherit; font-size:13px; }
.mobile-menu { display:none; }
.content { max-width:1220px; padding:26px; margin:0 auto; display:grid; gap:20px; }
.view { display:grid; gap:18px; }
.hero { background:linear-gradient(120deg,var(--brand),#7c3aed); color:#fff; border-radius:16px; padding:26px 28px; display:flex; align-items:center; justify-content:space-between; gap:20px; flex-wrap:wrap; }
.hero-kicker { font-size:12px; opacity:.85; margin-bottom:6px; }
.hero h2 { margin:0 0 6px; font-size:22px; }
.hero p { margin:0; opacity:.85; font-size:13px; }
.hero .btn.lg { background:#fff; color:var(--brand); border-color:#fff; }
.kpi-grid { display:grid; grid-template-columns:repeat(4,1fr); gap:14px; }
.kpi { background:var(--card); border:1px solid var(--line); border-radius:13px; padding:16px 18px; box-shadow:var(--shadow); }
.kpi-label { color:var(--muted); font-size:12px; }
.kpi-num { font-size:30px; font-weight:700; margin:4px 0 2px; line-height:1.1; font-variant-numeric:tabular-nums; }
.kpi-sub { color:var(--muted); font-size:11px; }
.two-col { display:grid; grid-template-columns:1fr 1fr; gap:16px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; box-shadow:var(--shadow); }
.card-head { display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; margin-bottom:14px; }
.card-head h3 { margin:0; font-size:15px; font-weight:700; }
.hint { color:var(--muted); font-size:12px; }
.link-btn { border:0; background:transparent; color:var(--brand); font:inherit; font-size:12px; cursor:pointer; }
.badge { display:inline-block; background:var(--brand-soft); color:var(--brand); border-radius:999px; padding:1px 8px; font-size:11px; font-weight:600; margin-left:4px; }
.btn { display:inline-flex; align-items:center; justify-content:center; gap:6px; border:1px solid var(--line); background:var(--card); color:var(--ink); border-radius:9px; padding:9px 14px; font:inherit; font-size:13px; cursor:pointer; text-decoration:none; white-space:nowrap; }
.btn:hover { border-color:var(--brand); color:var(--brand); }
.btn.primary { background:var(--brand); border-color:var(--brand); color:#fff; font-weight:600; }
.btn.primary:hover { background:var(--brand-2); color:#fff; }
.btn.danger { color:var(--danger); border-color:transparent; }
.btn.danger:hover { background:color-mix(in srgb,var(--danger) 10%,transparent); }
.btn.ghost { background:transparent; }
.btn.sm { padding:5px 10px; font-size:12px; }
.icon-btn { border:1px solid var(--line); background:var(--card); color:var(--ink); border-radius:8px; padding:6px 10px; cursor:pointer; }
textarea, input, select { border:1px solid var(--line); border-radius:9px; padding:9px 12px; font:inherit; font-size:13px; background:var(--card); color:var(--ink); outline:0; }
textarea:focus, input:focus, select:focus { border-color:var(--brand); box-shadow:0 0 0 3px var(--brand-soft); }
textarea { width:100%; resize:vertical; min-height:76px; }
.compose-row, .toolbar { display:flex; gap:9px; align-items:center; flex-wrap:wrap; }
.compose-row input:first-child { flex:1; min-width:160px; }
.toolbar input, .toolbar select { width:auto; min-width:120px; }
.toolbar .btn { margin-left:auto; }
.sm-select { padding:6px 10px; font-size:12px; }
.list { display:grid; gap:10px; }
.list.compact { gap:6px; }
.note-item { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; border:1px solid var(--line); border-radius:11px; padding:12px 14px; background:var(--soft); }
.note-item.editing { border-color:var(--brand); }
.note-item.done { opacity:.6; }
.note-body { min-width:0; flex:1; }
.note-body p { margin:0 0 7px; white-space:pre-wrap; word-break:break-word; }
.note-actions { display:flex; gap:6px; align-items:center; flex-shrink:0; }
.meta { display:flex; gap:10px; align-items:center; color:var(--muted); font-size:11px; }
.tag { background:var(--brand-soft); color:var(--brand); border-radius:999px; padding:2px 9px; font-size:11px; font-weight:600; }
.tag.ok { background:#d1fae5; color:#065f46; }
.mini-row { padding:7px 0; border-bottom:1px dashed var(--line); }
.mini-row:last-child { border-bottom:0; }
.mini-row p { margin:0 0 3px; font-size:13px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.bars { display:grid; gap:10px; }
.bar-row { display:grid; grid-template-columns:110px 1fr 36px; gap:10px; align-items:center; font-size:12px; }
.bar { height:9px; background:var(--brand-soft); border-radius:999px; overflow:hidden; }
.bar i { display:block; height:100%; background:linear-gradient(90deg,var(--brand),#a855f7); border-radius:999px; }
.cat-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(210px,1fr)); gap:12px; }
.cat-card { border:1px solid var(--line); border-radius:11px; padding:13px 14px; background:var(--soft); cursor:pointer; }
.cat-card:hover { border-color:var(--brand); }
.cat-top { display:flex; justify-content:space-between; margin-bottom:10px; font-size:13px; }
.cat-top span, .cat-pct { color:var(--muted); font-size:11px; }
.cat-pct { margin-top:6px; }
.empty, .empty-state { color:var(--muted); font-size:13px; text-align:center; padding:22px 10px; }
.empty-state { display:grid; gap:4px; justify-items:center; }
.empty-ico { font-size:28px; opacity:.4; }
.lead { color:var(--muted); margin:0 0 14px; }
.export-box { display:flex; justify-content:space-between; align-items:center; gap:12px; border:1px solid var(--line); border-radius:11px; padding:14px 16px; background:var(--soft); }
.export-box div { display:grid; gap:2px; }
.export-box span { color:var(--muted); font-size:12px; }
.kv { display:grid; gap:8px; }
.kv-row { display:flex; justify-content:space-between; gap:12px; border-bottom:1px dashed var(--line); padding-bottom:7px; font-size:12px; }
.kv-row span { color:var(--muted); }
.kv-row b { word-break:break-all; text-align:right; }
.toast { position:fixed; right:22px; bottom:22px; padding:10px 16px; border-radius:10px; color:#fff; font-size:13px; box-shadow:var(--shadow); opacity:0; transform:translateY(10px); transition:.2s; pointer-events:none; z-index:40; }
.toast.show { opacity:1; transform:translateY(0); }
.toast.ok { background:#0f766e; } .toast.bad { background:#b91c1c; }
.confirm-mask { position:fixed; inset:0; background:rgba(15,23,42,.5); display:flex; align-items:center; justify-content:center; z-index:50; padding:20px; }
.confirm-box { background:var(--card); border-radius:14px; padding:22px; max-width:380px; width:100%; box-shadow:var(--shadow); }
.confirm-box h4 { margin:0 0 8px; }
.confirm-box p { color:var(--muted); font-size:13px; margin:0 0 18px; }
.confirm-actions { display:flex; justify-content:flex-end; gap:8px; }
.hidden { display:none !important; }
@media (max-width:960px) {
  .sidebar { position:fixed; left:0; top:0; z-index:30; transform:translateX(-100%); transition:.2s; }
  .sidebar.open { transform:translateX(0); }
  .mobile-menu { display:inline-block; }
  .kpi-grid { grid-template-columns:repeat(2,1fr); }
  .two-col { grid-template-columns:1fr; }
  .topbar { padding:0 16px; }
  .content { padding:16px; }
  .search-box input { width:120px; }
}
@media (max-width:600px) {
  .topbar-right .search-box { display:none; }
  .note-item { flex-direction:column; }
  .kpi-grid { grid-template-columns:1fr 1fr; }
}
/* ---- 通用数据管理界面 ---- */
.nav-badge { margin-left:auto; background:var(--brand-soft); color:var(--brand); border-radius:999px; padding:1px 7px; font-size:11px; font-weight:600; }
.feature-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(250px,1fr)); gap:14px; }
.feature-card { border:1px solid var(--line); border-radius:12px; padding:15px; background:var(--soft); cursor:pointer; transition:.15s; }
.feature-card:hover { border-color:var(--brand); transform:translateY(-2px); box-shadow:var(--shadow); }
.fc-top { display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; }
.fc-icon { width:32px; height:32px; border-radius:8px; background:var(--brand-soft); color:var(--brand); display:flex; align-items:center; justify-content:center; font-size:16px; }
.feature-card h4 { margin:0 0 6px; font-size:15px; }
.feature-card p { margin:0 0 12px; color:var(--muted); font-size:12px; min-height:34px; line-height:1.5; }
.fc-foot { display:flex; justify-content:space-between; align-items:center; font-size:11px; color:var(--muted); border-top:1px dashed var(--line); padding-top:9px; }
.fc-foot b { color:var(--brand); }
.chip-row { display:flex; flex-wrap:wrap; gap:8px; }
.chip { background:var(--soft); border:1px solid var(--line); border-radius:999px; padding:4px 11px; font-size:12px; color:var(--ink); }
.sub { margin:4px 0 0; color:var(--muted); font-size:12px; }
.muted { color:var(--muted); }
.rule-strip { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:14px; }
.rule-strip span { background:var(--brand-soft); color:var(--brand); border-radius:7px; padding:4px 10px; font-size:11px; }
.table-wrap { overflow-x:auto; border:1px solid var(--line); border-radius:10px; }
.data-table { width:100%; border-collapse:collapse; font-size:12px; }
.data-table th { text-align:left; background:var(--soft); color:var(--muted); font-weight:600; padding:10px 12px; border-bottom:1px solid var(--line); white-space:nowrap; }
.data-table td { padding:10px 12px; border-bottom:1px dashed var(--line); max-width:220px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.data-table tr:last-child td { border-bottom:0; }
.data-table tr:hover td { background:var(--soft); }
.data-table .mono, .mono { font-family:Consolas,monospace; }
.th-op, .op-cell { text-align:right; white-space:nowrap; }
.table-foot { margin-top:10px; color:var(--muted); font-size:11px; }
.rule-list { margin:0; padding-left:20px; color:var(--muted); font-size:12px; line-height:1.9; }
.spec-block { border-top:1px dashed var(--line); padding:16px 0; }
.spec-block:first-of-type { border-top:0; }
.spec-head { display:flex; align-items:center; gap:10px; }
.spec-head h4 { margin:0; font-size:14px; }
.spec-row { margin-top:10px; font-size:12px; }
.spec-row b { color:var(--brand); }
.spec-row ul { margin:6px 0 0; padding-left:20px; color:var(--muted); line-height:1.8; }
.modal-mask { position:fixed; inset:0; background:rgba(15,23,42,.55); display:flex; align-items:center; justify-content:center; z-index:45; padding:20px; }
.form-modal { background:var(--card); border-radius:14px; padding:20px 22px; width:100%; max-width:560px; max-height:88vh; overflow:auto; box-shadow:var(--shadow); }
.form-grid { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
.field { display:grid; gap:5px; font-size:12px; }
.field span { color:var(--muted); font-weight:600; }
.field em { color:var(--danger); font-style:normal; }
.field textarea { min-height:64px; }
.form-actions { display:flex; justify-content:flex-end; gap:8px; margin-top:18px; }
@media (max-width:600px) { .form-grid { grid-template-columns:1fr; } }

'''




WEB_MANIFEST = r'''{
  "name": "__TITLE__",
  "short_name": "__TITLE__",
  "start_url": "/",
  "display": "standalone",
  "background_color": "#f6f8fb",
  "theme_color": "#2563eb",
  "icons": []
}
'''


WEB_SW = r'''const CACHE = "assistant-v1";
self.addEventListener("install", (event) => {
  self.skipWaiting();
});
self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
'''


# ---------------------------------------------------------------------------
# 生成的测试：公共 helper + 每个 feature 的测试
# ---------------------------------------------------------------------------
TESTS_INIT = '''"""测试包。"""
'''

TESTS_HELPERS = r'''import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import db  # noqa: E402
from app.registry import Response  # noqa: E402
from app.server import build_registry  # noqa: E402

_REGISTRY = None


def registry():
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = build_registry()
    return _REGISTRY


def call(method, path, body=None, query=None):
    res = registry().dispatch(method, path, query or {}, body or {})
    if isinstance(res, Response):
        raw = res.body
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        if "application/json" in res.content_type:
            return res.status, json.loads(raw)
        return res.status, raw
    return 200, res


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.init(os.path.join(self.tmp.name, "test.db"))
        db.init_db()

    def tearDown(self):
        self.tmp.cleanup()
'''

TESTS_FAULT = r'''import json
import os


def maybe_fail(node):
    """演示用：/api/fault/inject 写入 fault.json 后，对应节点测试第一次失败。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "fault.json")
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    if data.get("node") == node:
        try:
            os.remove(path)
        except OSError:
            pass
        raise AssertionError("故障注入：%s 的测试被强制失败（演示错误路由）" % node)
'''


TESTS_INTEGRATION = r'''import json
import threading
import urllib.request

from tests._helpers import AppTest
from app.server import create_server


class TestIntegration(AppTest):
    def test_http_flow(self):
        server = create_server(0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            with urllib.request.urlopen(base + "/api/meta", timeout=5) as resp:
                meta = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(meta.get("ok"))
            req = urllib.request.Request(
                base + "/api/notes",
                data=json.dumps({"content": "集成测试记录", "category": "测试"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 201)
            with urllib.request.urlopen(base + "/api/notes", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(x["content"] == "集成测试记录" for x in data["items"]))
            with urllib.request.urlopen(base + "/", timeout=5) as resp:
                html = resp.read().decode("utf-8")
            self.assertIn("<html", html.lower())
        finally:
            server.shutdown()
            server.server_close()
'''


# ---------------------------------------------------------------------------
# feature 模板
# ---------------------------------------------------------------------------
FEATURE_HEADER = r'''"""__DESC__（由编码节点 __TASK__ 生成）。"""
import json
from datetime import datetime

from app import db
from app.registry import Response


def _json(payload, status=200):
    return Response(json.dumps(payload, ensure_ascii=False), status)


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
'''


FEATURE_NOTES = r'''
def list_notes(params, query, body):
    rows = db.all_rows("notes")          # 已按 id 倒序
    month = (query.get("month") or "").strip()
    if month:
        rows = [r for r in rows if str(r.get("created_at") or "")[:7] == month]
    category = (query.get("category") or "").strip()
    if category and category != "全部":
        rows = [r for r in rows if r.get("category") == category]
    q = (query.get("q") or "").strip()
    if q:
        rows = [r for r in rows if q.lower() in str(r.get("content") or "").lower()]
    return _json({"ok": True, "items": rows})


def create_note(params, query, body):
    content = str(body.get("content") or "").strip()
    if not content:
        return _json({"ok": False, "error": "content 不能为空"}, 400)
    category = str(body.get("category") or "未分类").strip() or "未分类"
    now = _now()
    nid = db.put("notes", {"content": content, "category": category,
                           "created_at": now, "updated_at": now})
    item = db.find("notes", id=nid)
    return _json({"ok": True, "id": nid, "item": item[0] if item else None}, 201)


def update_note(params, query, body):
    nid = params.get("id")
    existing = db.find("notes", id=nid)
    if not existing:
        return _json({"ok": False, "error": "记录不存在"}, 404)
    content = body.get("content")
    category = body.get("category")
    if content is None and category is None:
        return _json({"ok": False, "error": "没有要修改的字段"}, 400)
    now = _now()
    patch = {"updated_at": now}
    if content is not None:
        content = str(content).strip()
        if not content:
            return _json({"ok": False, "error": "content 不能为空"}, 400)
        patch["content"] = content
    if category is not None:
        patch["category"] = str(category).strip() or "未分类"
    db.put("notes", patch, id=nid)
    return _json({"ok": True, "item": db.find("notes", id=nid)[0]})


def delete_note(params, query, body):
    nid = params.get("id")
    db.remove("notes", nid)
    return _json({"ok": True, "deleted": nid})


def register(registry):
    registry.add("GET", "/api/notes", list_notes)
    registry.add("POST", "/api/notes", create_note)
    registry.add("PUT", "/api/notes/<id>", update_note)
    registry.add("DELETE", "/api/notes/<id>", delete_note)
'''


FEATURE_CATEGORIES = r'''
def list_categories(params, query, body):
    counts = {}
    for row in db.all_rows("notes"):
        key = row.get("category") or "未分类"
        counts[key] = counts.get(key, 0) + 1
    items = [{"category": k, "count": v} for k, v in counts.items()]
    items.sort(key=lambda x: (-x["count"], x["category"]))
    return _json({"ok": True, "items": items})


def register(registry):
    registry.add("GET", "/api/categories", list_categories)
'''


FEATURE_STATS = r'''
def stats(params, query, body):
    month = (query.get("month") or datetime.now().strftime("%Y-%m")).strip()
    rows = [r for r in db.all_rows("notes")
            if str(r.get("created_at") or "")[:7] == month]
    by_cat, by_day = {}, {}
    for r in rows:
        cat = r.get("category") or "未分类"
        by_cat[cat] = by_cat.get(cat, 0) + 1
        day = str(r.get("created_at") or "")[:10]
        by_day[day] = by_day.get(day, 0) + 1
    by_category = [{"category": k, "count": v} for k, v in
                   sorted(by_cat.items(), key=lambda kv: (-kv[1], kv[0]))]
    by_day_list = [{"day": k, "count": v} for k, v in sorted(by_day.items())]
    return _json({
        "ok": True, "month": month,
        "total": len(rows),
        "by_category": by_category,
        "by_day": by_day_list,
    })


def register(registry):
    registry.add("GET", "/api/stats", stats)
'''


FEATURE_REMINDERS = r'''
def list_reminders(params, query, body):
    done = (query.get("done") or "").strip()
    rows = db.all_rows("reminders")        # 已按 id 倒序
    if done in ("0", "1"):
        rows = [r for r in rows if int(r.get("done") or 0) == int(done)]
    else:
        # 未完成在前，其次按 id 倒序
        rows = sorted(rows, key=lambda r: (int(r.get("done") or 0), -int(r.get("id") or 0)))
    return _json({"ok": True, "items": rows})


def create_reminder(params, query, body):
    content = str(body.get("content") or "").strip()
    if not content:
        return _json({"ok": False, "error": "content 不能为空"}, 400)
    remind_at = str(body.get("remind_at") or "").strip()
    nid = db.put("reminders", {"content": content, "remind_at": remind_at,
                               "done": 0, "created_at": _now()})
    return _json({"ok": True, "id": nid}, 201)


def complete_reminder(params, query, body):
    rid = params.get("id")
    db.put("reminders", {"done": 1}, id=rid)
    return _json({"ok": True, "id": rid})


def register(registry):
    registry.add("GET", "/api/reminders", list_reminders)
    registry.add("POST", "/api/reminders", create_reminder)
    registry.add("PUT", "/api/reminders/<id>", complete_reminder)
'''


FEATURE_EXPORT = r'''
def export_csv(params, query, body):
    import csv
    import io
    rows = sorted(db.all_rows("notes"), key=lambda r: int(r.get("id") or 0))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "content", "category", "created_at"])
    for row in rows:
        writer.writerow([row.get("id"), row.get("content"), row.get("category"), row.get("created_at")])
    return Response(buf.getvalue(), 200, "text/csv; charset=utf-8",
                    {"Content-Disposition": "attachment; filename=notes.csv"})


def register(registry):
    registry.add("GET", "/api/export.csv", export_csv)
'''


FEATURE_SEARCH = r'''
def search(params, query, body):
    q = (query.get("q") or "").strip()
    if not q:
        return _json({"ok": True, "items": []})
    needle = q.lower()
    rows = [r for r in db.all_rows("notes")
            if needle in str(r.get("content") or "").lower()
            or needle in str(r.get("category") or "").lower()]
    return _json({"ok": True, "items": rows})


def register(registry):
    registry.add("GET", "/api/search", search)
'''


FEATURE_TEMPLATES = {
    "notes": FEATURE_NOTES,
    "categories": FEATURE_CATEGORIES,
    "stats": FEATURE_STATS,
    "reminders": FEATURE_REMINDERS,
    "export": FEATURE_EXPORT,
    "search": FEATURE_SEARCH,
}


# ---------------------------------------------------------------------------
# 测试模板
# ---------------------------------------------------------------------------
TEST_NOTES = r'''from tests._helpers import AppTest, call
from tests._fault import maybe_fail


class TestNotes(AppTest):
    def test_create_and_list(self):
        maybe_fail("__TASK__")
        status, data = call("POST", "/api/notes", {"content": "买牛奶", "category": "生活"})
        self.assertEqual(status, 201)
        self.assertTrue(data.get("ok"))
        status, data = call("GET", "/api/notes")
        self.assertEqual(status, 200)
        self.assertTrue(any(x["content"] == "买牛奶" for x in data["items"]))

    def test_reject_empty(self):
        status, data = call("POST", "/api/notes", {"content": "   "})
        self.assertEqual(status, 400)
        self.assertFalse(data.get("ok"))

    def test_update_and_delete(self):
        _, created = call("POST", "/api/notes", {"content": "旧内容"})
        nid = created["id"]
        status, data = call("PUT", "/api/notes/%s" % nid, {"content": "新内容"})
        self.assertEqual(status, 200)
        self.assertEqual(data["item"]["content"], "新内容")
        status, _ = call("DELETE", "/api/notes/%s" % nid)
        self.assertEqual(status, 200)
        _, data = call("GET", "/api/notes")
        self.assertFalse(any(x["id"] == nid for x in data["items"]))
'''

TEST_CATEGORIES = r'''from tests._helpers import AppTest, call
from tests._fault import maybe_fail


class TestCategories(AppTest):
    def test_default_and_filter(self):
        maybe_fail("__TASK__")
        call("POST", "/api/notes", {"content": "默认分类"})
        call("POST", "/api/notes", {"content": "工作记录", "category": "工作"})
        status, data = call("GET", "/api/categories")
        self.assertEqual(status, 200)
        cats = {x["category"]: x["count"] for x in data["items"]}
        self.assertEqual(cats.get("未分类"), 1)
        self.assertEqual(cats.get("工作"), 1)
        status, data = call("GET", "/api/notes", query={"category": "工作"})
        self.assertTrue(all(x["category"] == "工作" for x in data["items"]))
'''

TEST_STATS = r'''from tests._helpers import AppTest, call
from tests._fault import maybe_fail


class TestStats(AppTest):
    def test_month_stats(self):
        maybe_fail("__TASK__")
        call("POST", "/api/notes", {"content": "一", "category": "生活"})
        call("POST", "/api/notes", {"content": "二", "category": "工作"})
        status, data = call("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["total"], 2)
        self.assertTrue(data["by_category"])
        self.assertTrue(data["by_day"])
'''

TEST_REMINDERS = r'''from tests._helpers import AppTest, call
from tests._fault import maybe_fail


class TestReminders(AppTest):
    def test_create_list_done(self):
        maybe_fail("__TASK__")
        status, data = call("POST", "/api/reminders",
                            {"content": "喝水", "remind_at": "2026-12-01T10:00"})
        self.assertEqual(status, 201)
        rid = data["id"]
        status, data = call("GET", "/api/reminders")
        self.assertEqual(status, 200)
        self.assertTrue(any(x["id"] == rid for x in data["items"]))
        status, _ = call("PUT", "/api/reminders/%s" % rid, {"done": 1})
        self.assertEqual(status, 200)
        _, data = call("GET", "/api/reminders", query={"done": "1"})
        self.assertTrue(any(x["id"] == rid for x in data["items"]))
'''

TEST_EXPORT = r'''from tests._helpers import AppTest, call
from tests._fault import maybe_fail


class TestExport(AppTest):
    def test_csv(self):
        maybe_fail("__TASK__")
        call("POST", "/api/notes", {"content": "导出内容", "category": "导出"})
        status, body = call("GET", "/api/export.csv")
        self.assertEqual(status, 200)
        self.assertIn("content", body)
        self.assertIn("导出内容", body)
'''

TEST_SEARCH = r'''from tests._helpers import AppTest, call
from tests._fault import maybe_fail


class TestSearch(AppTest):
    def test_search(self):
        maybe_fail("__TASK__")
        call("POST", "/api/notes", {"content": "周末去爬山"})
        status, data = call("GET", "/api/search", query={"q": "爬山"})
        self.assertEqual(status, 200)
        self.assertTrue(any("爬山" in x["content"] for x in data["items"]))
        _, data = call("GET", "/api/search", query={"q": "不存在"})
        self.assertEqual(data["items"], [])
'''

TEST_TEMPLATES = {
    "notes": TEST_NOTES,
    "categories": TEST_CATEGORIES,
    "stats": TEST_STATS,
    "reminders": TEST_REMINDERS,
    "export": TEST_EXPORT,
    "search": TEST_SEARCH,
}


# ---------------------------------------------------------------------------
# 对外 API
# ---------------------------------------------------------------------------
def scaffold(root: str, spec: Dict[str, Any], llm: Any = None) -> Dict[str, Any]:
    """写工程骨架：入口、DB、路由、HTTP 服务、前端、测试 helper。"""
    os.makedirs(root, exist_ok=True)
    ai = visual_web.ai_design(spec, llm)
    if _use_club_pack(spec):
        res = _scaffold_from_club_pack(root, spec, ai["design"])
        res["llm_used"] = bool(ai["llm_used"])
        res["design_note"] = ai["design"].get("design_note", "")
        return res
    files: List[str] = []
    files.append(_write(root, "main.py", MAIN_PY))
    files.append(_write(root, "app/__init__.py", APP_INIT))
    files.append(_write(root, "app/db.py", APP_DB))
    files.append(_write(root, "app/registry.py", APP_REGISTRY))
    files.append(_write(root, "app/server.py", APP_SERVER))
    files.append(_write(root, "app/features/__init__.py", '"""功能模块。"""\n'))
    files.append(_write(root, "web/index.html", WEB_HTML.replace("__TITLE__", spec["project"]["name"])))
    files.append(_write(root, "web/app.js", WEB_JS))
    files.append(_write(root, "web/style.css", WEB_CSS))
    files.append(_write(root, "web/manifest.json",
                        WEB_MANIFEST.replace("__TITLE__", spec["project"]["name"])))
    files.append(_write(root, "web/sw.js", WEB_SW))
    files.append(_write(root, "tests/__init__.py", TESTS_INIT))
    files.append(_write(root, "tests/_helpers.py", TESTS_HELPERS))
    files.append(_write(root, "tests/_fault.py", TESTS_FAULT))
    files.append(_write(root, "tests/test_integration.py", TESTS_INTEGRATION))
    # 初始 manifest：让 /api/meta 在 finalize 之前也能读到 features（前端据此显隐区块）
    initial_manifest = {
        "project": spec["project"]["name"],
        "spec_version": spec.get("version", "DESIGN-SPEC-V1"),
        "features": spec.get("features", []),
        "feature_keys": spec.get("feature_keys", []),
        "entry": "main.py",
        "run": "python main.py",
    }
    files.append(_write(root, "project_manifest.json",
                        json.dumps(initial_manifest, ensure_ascii=False, indent=1)))
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    issues = _check_all(root, files)
    return {"ok": not any(i.get("level") == "blocker" for i in issues),
            "files": files, "issues": issues}


def write_feature(root: str, spec: Dict[str, Any], key: str, task_id: str) -> Dict[str, Any]:
    """写一个 feature 模块 + 对应测试文件。"""
    if _use_club_pack(spec):
        packed = _club_pack_feature(root, key, task_id)
        if packed is not None:
            return packed
    key = key if key in FEATURE_TEMPLATES else "notes"
    meta = next((f for f in spec.get("features", []) if f["key"] == key), None)
    desc = (meta or {}).get("desc") or key
    header = FEATURE_HEADER.replace("__DESC__", desc).replace("__TASK__", task_id)
    content = header + FEATURE_TEMPLATES[key]
    rel = "app/features/%s.py" % key
    files = [_write(root, rel, content)]
    test_rel = "tests/test_%s.py" % _slug(task_id)
    test_content = TEST_TEMPLATES.get(key, TEST_NOTES).replace("__TASK__", task_id)
    files.append(_write(root, test_rel, test_content))
    issues = _check_all(root, files)
    return {"ok": not any(i.get("level") == "blocker" for i in issues),
            "files": files, "issues": issues, "feature": key}


def review_code(root: str) -> Dict[str, Any]:
    """代码评审：编译 + 测试文件 + TODO 统计。"""
    issues: List[Dict[str, Any]] = []
    app_dir = os.path.join(root, "app")
    if not os.path.isdir(app_dir):
        return {"ok": False, "issues": [{"level": "blocker", "text": "app/ 目录不存在"}]}
    # 语法校验：在内存里逐个 py_compile 源码，避免 subprocess compileall
    # 在并发写文件收尾瞬间读到半截文件（.pyc 竞争）而误报失败。
    # 语义与 compileall 一致——逐个 .py 做真正的语法编译，失败给出具体文件。
    import py_compile
    compile_errors = []
    for dirpath, _, files in os.walk(app_dir):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            fp = os.path.join(dirpath, fn)
            try:
                with open(fp, "r", encoding="utf-8") as fh:
                    source = fh.read()
                compile(source, fp, "exec")   # 纯内存语法编译，不落 .pyc
            except (SyntaxError, OSError, UnicodeDecodeError) as exc:
                compile_errors.append("%s: %s" % (os.path.relpath(fp, root), exc))
    if compile_errors:
        issues.append({"level": "blocker", "text": "语法编译失败：" + "；".join(compile_errors)[:600]})
    tests_dir = os.path.join(root, "tests")
    test_files = [f for f in os.listdir(tests_dir) if f.startswith("test_") and f.endswith(".py")] \
        if os.path.isdir(tests_dir) else []
    if not test_files:
        issues.append({"level": "blocker", "text": "tests/ 下没有 test_*.py"})
    todos = 0
    for dirpath, _, files in os.walk(app_dir):
        for fn in files:
            if fn.endswith(".py"):
                text = _read(root, os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/"))
                todos += text.count("TODO")
    if todos:
        issues.append({"level": "warn", "text": "代码中仍有 %d 处 TODO" % todos})
    return {"ok": not any(i["level"] == "blocker" for i in issues),
            "issues": issues, "test_files": sorted(test_files), "todos": todos}


def env_check(root: str) -> Dict[str, Any]:
    """环境与基线检查。"""
    import socket
    checks = []

    def add(name, ok, detail, level="blocker"):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "level": level})

    add("Python >= 3.9", sys.version_info >= (3, 9), sys.version.split()[0])
    try:
        import sqlite3
        add("sqlite3 可用", True, sqlite3.sqlite_version)
    except Exception as exc:
        add("sqlite3 可用", False, str(exc))
    try:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 8080))
        sock.close()
        add("8080 端口可绑定", True, "127.0.0.1:8080")
    except OSError as exc:
        add("8080 端口可绑定", False, str(exc), level="warn")
    for cmd, name, level in ((["git", "--version"], "git", "warn"),
                             (["node", "--version"], "node", "warn")):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            add(name + " 可用", proc.returncode == 0, (proc.stdout or "").strip(), level=level)
        except Exception as exc:
            add(name + " 可用", False, str(exc), level=level)
    issues = [{"level": c["level"], "text": c["name"] + "：" + c["detail"]}
              for c in checks if not c["ok"]]
    return {"ok": not any(i["level"] == "blocker" for i in issues),
            "checks": checks, "issues": issues, "root": root}


def write_architecture(root: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """把 DesignSpec 写成架构说明 + 原始 JSON，供评审/交付查看。"""
    title = spec["project"]["name"]
    lines = [
        "# %s · 架构与设计规格" % title,
        "",
        "> 模板：DESIGN-SPEC-V1　生成时间：%s" % spec.get("generated_at", ""),
        "",
        "## 1. 目标与范围",
        "",
        "- 目标：%s" % spec["project"].get("goal", ""),
        "- 用户：%s" % "、".join(spec["project"].get("users", [])),
        "- 边界：%s" % spec["project"].get("scope_note", ""),
        "",
        "## 2. 技术栈",
        "",
        "- 后端：%s" % (spec.get("stack") or {}).get("backend", "python-stdlib"),
        "- 数据库：%s" % (spec.get("stack") or {}).get("db", "sqlite3"),
        "- 前端：%s" % (spec.get("stack") or {}).get("frontend", "vanilla-js"),
        "- 第三方依赖：无（Python 标准库）",
        "",
        "## 3. 实体",
        "",
    ]
    for e in spec.get("entities", []):
        fields = "、".join("%s:%s" % (f["name"], f["type"]) for f in e.get("fields", []))
        lines.append("- **%s**（%s）：%s" % (e["name"], e.get("table"), fields))
    lines += ["", "## 4. API", "", "| 方法 | 路径 | 说明 |", "| --- | --- | --- |"]
    for a in spec.get("apis", []):
        lines.append("| %s | `%s` | %s |" % (a.get("method"), a.get("path"), a.get("desc")))
    lines += ["", "## 5. 文件计划", "", "| 文件 | 职责 |", "| --- | --- |"]
    for f in spec.get("files", []):
        lines.append("| `%s` | %s |" % (f.get("path"), f.get("responsibility")))
    lines += ["", "## 6. 测试计划", ""]
    for t in spec.get("test_plan", []):
        lines.append("- **%s**：%s" % (t.get("scope"), "；".join(t.get("cases", []))))
    if spec.get("unsupported"):
        lines += ["", "## 7. 本版不实现", ""]
        for u in spec["unsupported"]:
            lines.append("- %s：%s" % (u.get("key"), u.get("reason")))
    files = [
        _write(root, "docs/architecture.md", "\n".join(lines) + "\n"),
        _write(root, "design_spec.json", json.dumps(spec, ensure_ascii=False, indent=1)),
    ]
    return {"ok": True, "files": files}


def write_docs(root: str, spec: Dict[str, Any], graph: Any = None) -> Dict[str, Any]:
    title = spec["project"]["name"]
    features = spec.get("features", [])
    lines = [
        "# %s" % title,
        "",
        "> 由 ProCode Workflow 根据 DesignSpec 自动生成，可本地运行。",
        "",
        "## 启动",
        "",
        "```bash",
        "python main.py",
        "```",
        "",
        "默认访问 http://127.0.0.1:8080/ ；换端口：`python main.py 9000`。",
        "",
        "## 功能",
        "",
    ]
    for f in features:
        lines.append("- **%s**：%s" % (f.get("label"), f.get("desc")))
    if spec.get("unsupported"):
        lines += ["", "## 本版未实现（列入后续迭代）", ""]
        for u in spec["unsupported"]:
            lines.append("- %s：%s" % (u.get("key"), u.get("reason")))
    lines += [
        "", "## 测试", "",
        "```bash",
        "python -m unittest discover -s tests -v",
        "```",
        "",
        "## 目录", "",
        "```",
        "main.py               启动入口",
        "app/db.py             SQLite 数据层",
        "app/server.py         HTTP 服务与静态文件",
        "app/features/*.py     各功能模块",
        "web/                  页面",
        "tests/                自动化测试",
        "```",
        "",
        "## 边界", "",
        "- 单用户本地应用，不含登录/多租户/支付。",
        "- 仅使用 Python 标准库，无需 pip install。",
    ]
    files = [_write(root, "README.md", "\n".join(lines) + "\n")]
    manual = "# %s 用户手册\n\n1. 启动 `python main.py`。\n2. 在首页写一条记录并选择分类。\n3. 用月份/分类/关键词筛选。\n4. 统计页查看本月趋势；提醒页添加提醒。\n5. 点右上角「导出 CSV」备份。\n" % title
    files.append(_write(root, "docs/用户手册.md", manual))
    deploy = "# 部署说明\n\n- 环境：Python 3.9+，无需第三方依赖。\n- 启动：`python main.py`。\n- 数据：`data/app.db`，删除即重置。\n- 端口：`python main.py 9000`。\n"
    files.append(_write(root, "docs/部署说明.md", deploy))
    apk = (
        "# APK / PWA 打包说明\n\n"
        "本工程是**移动端适配的 Web/PWA**，可先用手机浏览器访问电脑局域网地址：\n\n"
        "1. 电脑启动 `python main.py`；\n"
        "2. 手机与电脑同一 Wi-Fi，访问 `http://<电脑IP>:8080/`；\n"
        "3. Android Chrome 菜单「添加到主屏幕」，即得到类 App 入口（PWA）。\n\n"
        "如需真正的 APK，可用 Capacitor 套壳（需 JDK 17 + Android SDK）：\n\n"
        "```bash\n"
        "npm init -y\n"
        "npm i @capacitor/core @capacitor/cli @capacitor/android\n"
        "npx cap init \"小助手\" com.example.assistant --web-dir=web\n"
        "npx cap add android\n"
        "npx cap sync android\n"
        "cd android && ./gradlew assembleDebug\n"
        "```\n\n"
        "把本工程的 `web/` 作为 `web-dir`；APK 只负责展示页面，数据仍由 `python main.py` 提供。\n"
        "若要让 APK 完全离线，需要把 SQLite/HTTP 改成移动端本地存储，属于 P2 工作。\n"
    )
    files.append(_write(root, "docs/APK打包说明.md", apk))
    return {"ok": True, "files": files}


def clean(root: str) -> None:
    """删除 __pycache__ / *.pyc / 运行数据库，保证交付包干净。"""
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        for d in list(dirnames):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(dirpath, d), ignore_errors=True)
                dirnames.remove(d)
        for fn in filenames:
            if fn.endswith(".pyc"):
                try:
                    os.remove(os.path.join(dirpath, fn))
                except OSError:
                    pass
    for rel in ("data/app.db", "data/app.db-journal"):
        try:
            os.remove(os.path.join(root, *rel.split("/")))
        except OSError:
            pass


def _portable_test_result(result: Any) -> Any:
    """manifest 里不要出现本机绝对路径，便于打包/换机。"""
    if not isinstance(result, dict):
        return result
    out = dict(result)
    log = str(out.get("log_path") or "")
    if log:
        marker = "artifacts" + os.sep
        if marker in log:
            log = log.split(marker, 1)[1]
        out["log_path"] = log.replace("\\", "/")
    return out


def finalize(root: str, spec: Dict[str, Any], graph: Any, issues: List[Dict[str, Any]]) -> Dict[str, Any]:
    """写 manifest / requirements，返回最终工程摘要。"""
    clean(root)
    modules = []
    for dirpath, _, files in os.walk(os.path.join(root, "app")):
        for fn in sorted(files):
            if fn.endswith(".py"):
                rel = os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/")
                modules.append({"path": rel, "lines": _read(root, rel).count("\n") + 1})
    test_files = []
    tests_dir = os.path.join(root, "tests")
    if os.path.isdir(tests_dir):
        test_files = sorted(f for f in os.listdir(tests_dir) if f.startswith("test_") and f.endswith(".py"))
    manifest = {
        "project": spec["project"]["name"],
        "generated_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "spec_version": spec.get("version", "DESIGN-SPEC-V1"),
        "entry": "main.py",
        "run": "python main.py",
        "features": spec.get("features", []),
        "feature_keys": spec.get("feature_keys", []),
        "modules": modules,
        "tests": test_files,
        "tasks": [
            {"id": n.id, "name": n.name, "type": n.type, "status": n.status,
             "artifact_path": getattr(n, "artifact_path", ""),
             "test_result": _portable_test_result((getattr(n, "meta", {}) or {}).get("test_result"))}
            for n in (graph.nodes.values() if graph is not None else [])
        ],
        "issue_count": len(issues or []),
        "issues": issues or [],
        "unsupported": spec.get("unsupported", []),
    }
    files = [
        _write(root, "project_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1)),
        _write(root, "requirements.txt",
               "# 本工程仅使用 Python 标准库，无需第三方依赖。\n# Python >= 3.9\n"),
    ]
    return {"ok": os.path.isfile(os.path.join(root, "main.py")),
            "files": files, "modules": len(modules), "tests": len(test_files),
            "manifest": manifest}


def run_task(root: str, spec: Dict[str, Any], task: Any, llm: Any = None) -> Dict[str, Any]:
    """执行一个 coding/doc 任务的真实代码生成。"""
    meta = getattr(task, "meta", {}) or {}
    kind = meta.get("codegen")
    if kind == "scaffold":
        result = scaffold(root, spec, llm)
    elif kind == "feature":
        result = write_feature(root, spec, meta.get("feature", "notes"), task.id)
    elif kind == "docs":
        result = write_docs(root, spec)
    elif kind == "finalize":
        result = finalize(root, spec, None, [])
    else:
        result = {"ok": True, "files": [], "issues": []}
    result["kind"] = kind
    return result
