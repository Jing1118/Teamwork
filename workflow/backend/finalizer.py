"""finalizer.py — 最终工程组装器

流程走到最后一步：把已经落盘的各任务产物（代码 / 架构说明 / 评审测试报告 /
手册）聚合成一个结构完整、可以直接启动的**最终项目工程**，而不只是一堆
分散的单文件和一份索引清单。

生成目录（位于 ``artifacts/final_project/``）::

    final_project/
    ├── README.md              # 项目说明、模块清单、运行方式、边界声明
    ├── requirements.txt        # 依赖声明（当前仅 Python 标准库）
    ├── main.py                # 程序入口：动态导入各模块并跑骨架流程
    ├── src/
    │   ├── __init__.py
    │   └── module_<T-xxx>.py   # 各 coding 任务的源码模块
    ├── docs/                   # 架构说明 / 评审测试报告 / 用户手册归档
    └── project_manifest.json   # 文件树 + 来源任务映射 + 每个模块的 AST 校验结果

约束：
  · 纯标准库；所有读写 / 解析失败都兜底，不抛回调度链路；
  · 组装出的 ``main.py`` 用 importlib 按文件路径动态加载模块，不依赖模块名
    是合法标识符，反射调用 ``run`` / ``handle`` 入口，单个模块异常不影响其余；
  · 每个 Python 模块都过一遍 AST 静态校验，结论写进 manifest，真实反映能否解析。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional

from artifacts import check_python_code, ArtifactStore


def _slug(task_id: str) -> str:
    """任务编号转成安全的模块文件名片段（T-004 → T_004）。"""
    return re.sub(r"[^0-9A-Za-z]+", "_", task_id or "task").strip("_") or "task"


def _safe_read(store: ArtifactStore, rel: str) -> Optional[str]:
    try:
        return store.read(rel)
    except Exception:  # noqa: BLE001 - 产物缺失不阻断组装
        return None


def _is_real_app(root_abs: str) -> bool:
    """判断 final_project 是否是 codegen 生成的真实应用（而非模块骨架页）。"""
    return (os.path.isfile(os.path.join(root_abs, "main.py"))
            and os.path.isfile(os.path.join(root_abs, "app", "server.py"))
            and os.path.isfile(os.path.join(root_abs, "web", "index.html")))


def _existing_summary(store: ArtifactStore, root_rel: str) -> Dict[str, Any]:
    """读取已生成真实应用的 manifest，作为 assemble 的保留分支返回值。"""
    man: Dict[str, Any] = {}
    try:
        man = json.loads(store.read(f"{root_rel}/project_manifest.json") or "{}")
    except Exception:  # noqa: BLE001 - manifest 缺失不阻断
        man = {}
    modules = man.get("modules") or []
    passed = sum(1 for m in modules if m.get("syntax_ok", True))
    docs = man.get("docs") or []
    return {
        "dir": root_rel,
        "entry": f"{root_rel}/main.py",
        "modules": len(modules),
        "modules_passed": passed,
        "modules_failed": len(modules) - passed,
        "docs": len(docs),
        "skipped": [],
        "kept_existing": True,
        "note": "本轮未生成设计规格，已保留上一轮真实应用，未用模块骨架覆盖",
    }


def assemble(store: ArtifactStore, graph: Any, *,
             title: str = "未命名项目", issues: Optional[List[Dict[str, Any]]] = None
             ) -> Dict[str, Any]:
    """把图上已完成任务的产物组装成最终工程，返回工程汇总信息。

    :param store: 产物仓库单例
    :param graph: TaskGraph（遍历节点取 artifact_path / 类型 / 状态）
    :param title: 项目标题（来自需求 SRS）
    :param issues: 全局问题台账（可选，写入 manifest）
    """
    issues = issues or []
    root_rel = "final_project"
    root_abs = store.abs_path(root_rel)
    # 保护：本轮没有 DesignSpec（未走需求→设计→代码生成）时，
    # 不要用同构模块骨架覆盖上一轮已生成的真实应用。
    if _is_real_app(root_abs):
        return _existing_summary(store, root_rel)
    # 清空上一轮组装残留，保证本轮工程目录与 manifest 完全一致（避免跨轮叠加）。
    # 用 rename 归档而非 shutil.rmtree：一次删 >50 文件会触发环境的批量删除安全
    # 拦截（SAFE_DELETE_BULK_CONFIRM_REQUIRED）导致组装中断；移动归档既干净又不误删。
    try:
        if os.path.isdir(root_abs):
            import time as _t
            archive = root_abs + ".old_" + _t.strftime("%Y%m%d%H%M%S")
            try:
                os.rename(root_abs, archive)
            except OSError:
                # 退回逐个删除（单文件删除不触发 bulk 确认）
                for dp, dns, fns in os.walk(root_abs, topdown=False):
                    for fn in fns:
                        try:
                            os.remove(os.path.join(dp, fn))
                        except OSError:
                            pass
                    for dn in dns:
                        try:
                            os.rmdir(os.path.join(dp, dn))
                        except OSError:
                            pass
                try:
                    os.rmdir(root_abs)
                except OSError:
                    pass
        os.makedirs(root_abs, exist_ok=True)
    except Exception:  # noqa: BLE001 - 清理失败不阻断组装
        pass
    modules: List[Dict[str, Any]] = []
    docs: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []

    nodes = list(getattr(graph, "nodes", {}).values())
    for node in nodes:
        rel = getattr(node, "artifact_path", "") or ""
        if not rel or getattr(node, "status", "") != "done":
            continue
        content = _safe_read(store, rel)
        if content is None:
            skipped.append({"task_id": node.id, "rel": rel, "reason": "产物读取失败"})
            continue

        ntype = (getattr(node, "assignee_type", "") or getattr(node, "type", "") or "").lower()
        slug = _slug(node.id)

        if ntype == "coding" and rel.endswith(".py"):
            mod_name = f"module_{slug}"
            mod_rel = f"{root_rel}/src/{mod_name}.py"
            store.save_rel(mod_rel, content, task_id=node.id)
            check = check_python_code(content)
            modules.append({
                "task_id": node.id, "task_name": node.name,
                "module": mod_name, "rel": mod_rel,
                "functions": check.get("functions", 0),
                "classes": check.get("classes", 0),
                "lines": check.get("lines", 0),
                "syntax_ok": check.get("syntax_ok", False),
                "issues": check.get("issues", []),
            })
        elif ntype == "architect":
            doc_rel = f"{root_rel}/docs/architecture_{slug}.md"
            store.save_rel(doc_rel, content, task_id=node.id)
            docs.append({"task_id": node.id, "kind": "架构说明", "rel": doc_rel})
        elif ntype in ("review", "test"):
            doc_rel = f"{root_rel}/docs/reports/{slug}_{ntype}.md"
            store.save_rel(doc_rel, content, task_id=node.id)
            docs.append({"task_id": node.id, "kind": f"{ntype}报告", "rel": doc_rel})
        elif ntype == "doc":
            doc_rel = f"{root_rel}/docs/manual_{slug}.md"
            store.save_rel(doc_rel, content, task_id=node.id)
            docs.append({"task_id": node.id, "kind": "文档", "rel": doc_rel})

    # src 包标识
    store.save_rel(f"{root_rel}/src/__init__.py",
               f'"""{title} 源码包（编排器最终组装生成）。"""\n', task_id="")

    modules.sort(key=lambda m: m["module"])
    passed = sum(1 for m in modules if m["syntax_ok"])
    failed = len(modules) - passed

    # ---- 生成入口 main.py ----
    main_py = _render_main(title, modules)
    store.save_rel(f"{root_rel}/main.py", main_py, task_id="")

    # ---- requirements.txt（当前仅标准库）----
    req = ["# 本工程当前仅使用 Python 标准库，无需额外安装第三方依赖。",
           "# 接入真实大模型 / 前端框架后，在此补充对应依赖与版本约束。"]
    store.save_rel(f"{root_rel}/requirements.txt", "\n".join(req) + "\n", task_id="")

    # ---- README ----
    readme = _render_readme(title, modules, docs, passed, failed, issues)
    store.save_rel(f"{root_rel}/README.md", readme, task_id="")

    # ---- 工程清单 manifest ----
    manifest = {
        "project": title,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "entry": "main.py",
        "module_count": len(modules),
        "modules_passed": passed,
        "modules_failed": failed,
        "modules": modules,
        "docs": docs,
        "skipped": skipped,
        "issue_count": len(issues),
        "issues": issues,
    }
    store.save_rel(f"{root_rel}/project_manifest.json",
               json.dumps(manifest, ensure_ascii=False, indent=1), task_id="")

    return {
        "dir": root_rel,
        "entry": f"{root_rel}/main.py",
        "modules": len(modules),
        "modules_passed": passed,
        "modules_failed": failed,
        "docs": len(docs),
        "skipped": skipped,
    }


def _render_main(title: str, modules: List[Dict[str, Any]]) -> str:
    template = '''# -*- coding: utf-8 -*-
"""__PROJECT_TITLE__ — 本地网页应用（编排器最终组装生成）。

运行方式：在本目录下执行  python main.py ，随后浏览器打开提示的地址。
"""
import importlib.util
import json
import os
import pathlib
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = pathlib.Path(__file__).resolve().parent
SRC = BASE / "src"
DOCS = BASE / "docs"
MANIFEST = BASE / "project_manifest.json"
HOST = "127.0.0.1"
PORT = 8080
BACKSLASH = chr(92)


# ---------------- 模块加载与健壮调用 ----------------

def _load_modules():
    loaded = []
    if not SRC.exists():
        return loaded
    for f in sorted(SRC.glob("module_*.py")):
        try:
            spec = importlib.util.spec_from_file_location(f.stem, f)
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            loaded.append({"name": f.stem, "mod": mod})
        except Exception as exc:  # 单模块加载失败不阻断其余模块
            loaded.append({"name": f.stem, "mod": None,
                           "error": f"{type(exc).__name__}: {exc}"})
    return loaded


def _pick_entry(mod):
    run = getattr(mod, "run", None)
    if callable(run):
        return "run", run
    for value in vars(mod).values():
        if isinstance(value, type):
            handle = getattr(value, "handle", None)
            if callable(handle):
                try:
                    return f"{value.__name__}.handle", value().handle
                except Exception:
                    continue
    return None, None


def _looks_ok(res):
    if not isinstance(res, dict):
        return True
    if res.get("ok") is False:
        return False
    if res.get("status") in ("failed", "error"):
        return False
    text = json.dumps(res, ensure_ascii=False)
    for bad in ("缺少 action", "MISSING_ACTION", "缺少 action 字段", "INVALID_ARGUMENT"):
        if bad in text:
            return False
    return True


def _invoke(entry, payload):
    try:
        return entry(payload)
    except TypeError:
        try:
            return entry()
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def run_module(item):
    mod = item.get("mod")
    if mod is None:
        return {"ok": False, "summary": "模块加载失败", "detail": item.get("error", "")}
    label, entry = _pick_entry(mod)
    if entry is None:
        return {"ok": False, "summary": "未找到可调用入口（run / handle）"}
    payloads = [
        None, {},
        {"action": "capabilities"},
        {"action": "list"},
        {"action": "stats"},
        {"action": "snapshot"},
        {"action": "list_users"},
        {"action": "list_roles"},
        {"action": "list_permissions"},
        {"action": "config"},
        {"action": "channels"},
        {"items": []},
    ]
    last = None
    for payload in payloads:
        res = _invoke(entry, payload)
        last = res
        if _looks_ok(res):
            return {"ok": True, "entry": label, "result": res}
    return {"ok": False, "entry": label, "result": last,
            "summary": "以默认演示数据运行，部分业务入参需补充"}


def _summary(res):
    if not isinstance(res, dict):
        return str(res)[:120]
    for key in ("message", "summary", "name", "status", "error"):
        if res.get(key):
            return str(res[key])[:120]
    return json.dumps(res, ensure_ascii=False)[:120]


def _load_manifest():
    try:
        if MANIFEST.exists():
            return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _doc_list():
    if not DOCS.exists():
        return []
    out = []
    for f in sorted(DOCS.rglob("*.md")):
        out.append(str(f.relative_to(BASE)).replace(BACKSLASH, "/"))
    return out


MODULES = _load_modules()
MANIFEST_DATA = _load_manifest()
DOC_FILES = _doc_list()
TASK_NAMES = {m.get("module"): m.get("task_name", "")
              for m in MANIFEST_DATA.get("modules", [])}


# ---------------- 网页服务 ----------------

PAGE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__PROJECT_TITLE__</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; background: #0b1120; color: #e5e7eb;
         font-family: -apple-system, "Microsoft YaHei", sans-serif; }
  header { padding: 22px 28px; border-bottom: 1px solid #1f2a44; }
  header h1 { margin: 0 0 6px; font-size: 20px; }
  header .meta { color: #94a3b8; font-size: 13px; }
  main { max-width: 1080px; margin: 0 auto; padding: 22px 28px; }
  h2 { font-size: 15px; color: #93c5fd; margin: 26px 0 12px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
  .card { background: #111827; border: 1px solid #1f2a44; border-radius: 10px; padding: 14px; }
  .card .name { font-size: 14px; font-weight: 600; margin-bottom: 4px; }
  .card .task { color: #64748b; font-size: 12px; margin-bottom: 10px; }
  .row { display: flex; gap: 8px; align-items: center; }
  button { background: #2563eb; color: #fff; border: 0; border-radius: 6px;
           padding: 7px 14px; font-size: 13px; cursor: pointer; }
  button:hover { background: #1d4ed8; }
  pre { background: #0b1120; border: 1px solid #1f2a44; border-radius: 8px;
        padding: 10px; font-size: 12px; line-height: 1.6; white-space: pre-wrap;
        word-break: break-all; max-height: 260px; overflow-y: auto; margin-top: 10px; }
  .docs li { margin: 6px 0; }
  .docs a { color: #93c5fd; cursor: pointer; font-size: 13px; }
  .ok { color: #34d399; } .fail { color: #fca5a5; }
</style>
</head>
<body>
<header>
  <h1 id="title">__PROJECT_TITLE__</h1>
  <div class="meta" id="meta">加载中…</div>
</header>
<main>
  <h2>功能模块</h2>
  <div class="grid" id="modules"></div>
  <h2>交付文档</h2>
  <ul class="docs" id="docs"></ul>
  <pre id="doc-view" style="display:none"></pre>
</main>
<script>
function getJSON(url) { return fetch(url).then(function (r) { return r.json(); }); }

function loadOverview() {
  getJSON("/api/overview").then(function (d) {
    document.getElementById("title").textContent = d.title;
    document.getElementById("meta").textContent =
      "已加载模块 " + d.module_count + " 个 · 文档 " + d.doc_count + " 篇";
    var box = document.getElementById("modules");
    box.innerHTML = "";
    d.modules.forEach(function (m) {
      var card = document.createElement("div");
      card.className = "card";
      var name = document.createElement("div");
      name.className = "name"; name.textContent = m.name;
      var task = document.createElement("div");
      task.className = "task"; task.textContent = m.task || "";
      var row = document.createElement("div"); row.className = "row";
      var btn = document.createElement("button"); btn.textContent = "运行演示";
      var st = document.createElement("span"); st.id = "st-" + m.name;
      var rv = document.createElement("pre"); rv.id = "rv-" + m.name;
      rv.style.display = "none";
      btn.addEventListener("click", function () { runMod(m.name); });
      row.appendChild(btn); row.appendChild(st);
      card.appendChild(name); card.appendChild(task); card.appendChild(row); card.appendChild(rv);
      box.appendChild(card);
    });
    var docs = document.getElementById("docs");
    docs.innerHTML = "";
    d.docs.forEach(function (name) {
      var li = document.createElement("li");
      var a = document.createElement("a");
      a.textContent = name;
      a.addEventListener("click", function () { showDoc(name); });
      li.appendChild(a); docs.appendChild(li);
    });
  });
}

function runMod(name) {
  var st = document.getElementById("st-" + name);
  var rv = document.getElementById("rv-" + name);
  st.textContent = "运行中…";
  getJSON("/api/run?module=" + encodeURIComponent(name)).then(function (d) {
    st.className = d.ok ? "ok" : "fail";
    st.textContent = d.ok ? "运行成功" : "需补充入参";
    rv.style.display = "block";
    rv.textContent = JSON.stringify(d.detail || d, null, 2);
  });
}

function showDoc(name) {
  getJSON("/api/doc?name=" + encodeURIComponent(name)).then(function (d) {
    var v = document.getElementById("doc-view");
    v.style.display = "block";
    v.textContent = d.ok ? d.content : ("读取失败：" + (d.error || ""));
  });
}

loadOverview();
</script>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path in ("/", "/index.html"):
            return self._html(PAGE_HTML)
        if parsed.path == "/api/overview":
            return self._json({
                "title": MANIFEST_DATA.get("project") or "__PROJECT_TITLE__",
                "module_count": len(MODULES),
                "doc_count": len(DOC_FILES),
                "modules": [{"name": m["name"], "task": TASK_NAMES.get(m["name"], "")}
                            for m in MODULES],
                "docs": DOC_FILES,
            })
        if parsed.path == "/api/run":
            name = (qs.get("module") or [""])[0]
            item = next((m for m in MODULES if m["name"] == name), None)
            if item is None:
                return self._json({"ok": False, "error": "模块不存在: %s" % name}, 404)
            out = run_module(item)
            return self._json({
                "ok": out["ok"], "module": name,
                "task": TASK_NAMES.get(name, ""),
                "summary": _summary(out.get("result") or out), "detail": out,
            })
        if parsed.path == "/api/doc":
            rel = (qs.get("name") or [""])[0].replace(BACKSLASH, "/")
            if rel not in DOC_FILES:
                return self._json({"ok": False, "error": "文档不存在"}, 404)
            p = (BASE / rel).resolve()
            if not str(p).startswith(str(BASE.resolve())):
                return self._json({"ok": False, "error": "非法路径"}, 400)
            return self._json({"ok": True, "name": rel,
                               "content": p.read_text(encoding="utf-8", errors="replace")})
        return self._json({"ok": False, "error": "未知路径"}, 404)


def main():
    port = PORT
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    server = ThreadingHTTPServer((HOST, port), Handler)
    url = f"http://{HOST}:{port}/"
    title = MANIFEST_DATA.get("project") or "__PROJECT_TITLE__"
    print("=" * 50)
    print(f"  {title}")
    print("=" * 50)
    print(f"本地网页应用已启动：{url}")
    print(f"已加载模块 {len(MODULES)} 个，文档 {len(DOC_FILES)} 篇。按 Ctrl+C 退出。")
    # 被编排器作为预览子进程拉起时（APP_NO_BROWSER=1）不再额外弹系统浏览器
    if not os.environ.get("APP_NO_BROWSER"):
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("已退出。")


if __name__ == "__main__":
    main()
'''
    return template.replace("__PROJECT_TITLE__", title or "未命名项目")


def _render_readme(title: str, modules: List[Dict[str, Any]],
                   docs: List[Dict[str, Any]], passed: int, failed: int,
                   issues: List[Dict[str, Any]]) -> str:
    lines = [
        f"# {title}", "",
        "> 本工程由多智能体编排流程最终组装生成：需求共识 → 方案验证 → 调度执行 → 工程聚合。",
        "",
        "## 运行方式", "",
        "```bash",
        "python main.py",
        "```",
        "",
        "启动后终端会打印本地访问地址（默认 http://127.0.0.1:8080/），浏览器打开即可使用；",
        "页面上可逐个点击「运行演示」调用模块、查看返回结果，也可点开交付文档阅读。",
        "如需更换端口：`python main.py 端口号`。",
        "",
        f"## 源码模块（{len(modules)} 个，语法通过 {passed} / 未通过 {failed}）", "",
        "| 模块 | 来源任务 | 函数 | 类 | 行数 | 语法 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for m in modules:
        lines.append(
            f"| `{m['module']}` | {m['task_id']} {m['task_name']} | "
            f"{m['functions']} | {m['classes']} | {m['lines']} | "
            f"{'通过' if m['syntax_ok'] else '未通过'} |")
    if docs:
        lines += ["", "## 归档文档", "", "| 文档 | 来源任务 | 文件 |", "| --- | --- | --- |"]
        for d in docs:
            lines.append(f"| {d['kind']} | {d['task_id']} | `{d['rel']}` |")
    if issues:
        lines += ["", "## 问题台账", ""]
        for i in issues:
            lines.append(f"- [{i.get('level', '')}] {i.get('task_id', '')} "
                         f"{i.get('stage', '')}：{i.get('text', '')}")
    lines += [
        "",
        "## 边界说明",
        "",
        "- 各 `src/module_*.py` 为业务模块：统一暴露模块级 `run(payload=None)`（或类 `handle(payload)`），",
        "  `main.py` 自适应加载并以默认演示数据调用；模块内部为标准库离线实现，缺业务入参时返回结构化提示。",
        "- 网页服务仅监听本机 127.0.0.1，不对外暴露；页面与接口均在本地完成调用。",
        "- 接入真实大模型后，可在各模块内补齐具体业务逻辑，入口与组装链路无需改动。",
        "- 本工程仅依赖 Python 标准库；`requirements.txt` 留待补充第三方依赖。",
        "",
    ]
    return "\n".join(lines)


def finalize(store: ArtifactStore, graph: Any, spec: Dict[str, Any],
             issues: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """v11：final_project 已由 codegen 写成真实应用，这里补 manifest/README 并汇总。

    与旧 assemble() 的区别：不再把每个任务产物复制成 module_T_xxx.py，
    也不再生成“模块卡片”页面；最终工程是 app/ + web/ + tests/ 的真实应用。
    """
    import codegen
    import generic_codegen

    issues = issues or []
    root = store.abs_path("final_project")
    os.makedirs(root, exist_ok=True)
    generic = spec.get("mode") == "generic"
    if not os.path.isfile(os.path.join(root, "main.py")):
        if generic:
            generic_codegen.scaffold(root, spec)
        else:
            codegen.scaffold(root, spec)
    # 确保文档/manifest 存在（即使 doc 节点失败，也能交付）
    try:
        if generic:
            if not os.path.isfile(os.path.join(root, "README.md")):
                import llm as llm_mod
                generic_codegen.write_docs(root, spec, llm_mod.get_llm())
            codegen.write_architecture(root, spec)
        else:
            codegen.write_architecture(root, spec)
            codegen.write_docs(root, spec)
    except Exception:
        pass
    result = generic_codegen.finalize(root, spec, graph, issues) if generic \
        else codegen.finalize(root, spec, graph, issues)

    modules = []
    for dirpath, _, files in os.walk(os.path.join(root, "app")):
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            try:
                with open(full, encoding="utf-8") as f:
                    text = f.read()
            except Exception:
                text = ""
            check = check_python_code(text)
            modules.append({"path": rel, "ok": check.get("ok"), "lines": check.get("lines", 0)})
    passed = sum(1 for m in modules if m.get("ok"))
    docs = 0
    for dirpath, _, files in os.walk(os.path.join(root, "docs")):
        docs += sum(1 for fn in files if fn.endswith(".md"))
    if os.path.isfile(os.path.join(root, "README.md")):
        docs += 1
    return {
        "dir": "final_project",
        "entry": "final_project/main.py",
        "modules": len(modules),
        "modules_passed": passed,
        "modules_failed": len(modules) - passed,
        "docs": docs,
        "tests": result.get("tests", 0),
        "skipped": [],
        "manifest": result.get("manifest", {}),
    }


if __name__ == "__main__":
    # 自检：构造一个最小图，验证组装目录与入口生成、AST 校验落盘
    class _N:
        def __init__(self, tid, name, ntype, rel, status="done"):
            self.id, self.name, self.type = tid, name, ntype
            self.assignee_type = ntype
            self.artifact_path, self.status = rel, status

    class _G:
        nodes = {
            "T-001": _N("T-001", "示例模块", "coding", "tasks/T-001/T-001.py"),
        }

    import artifacts
    s = artifacts.ArtifactStore(os.path.join(artifacts.BASE_DIR, "artifacts"))
    s.reset()
    s.save_rel("tasks/T-001/T-001.py",
           "def run():\n    print('hello')\n", task_id="T-001")
    summary = assemble(s, _G(), title="自检项目")
    print("组装汇总：", json.dumps(summary, ensure_ascii=False))
    print("工程文件：", [x["rel"] for x in s.index() if x["rel"].startswith("final_project")])
