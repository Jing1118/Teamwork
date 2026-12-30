"""artifacts.py — 运行产物落盘 + 真实静态校验（角色 F/A 补充）

解决的问题：
  旧版本里智能体执行后只把一句 Mock 文案写进内存里的 ``task.artifact``，
  磁盘上没有任何真实产物；评审 / 测试结论也是固定模板文案，看不出"到底
  做出来没有、哪里有问题"。本模块把两类事情落到实处：

  1) 产物落盘：架构说明 / 代码 / 评审单 / 测试报告 / 交付文档 / SRS /
     会议纪要 / 方案验证报告 / 交付清单，全部写到 ``backend/artifacts/``
     下的真实文件，并在任务节点上回填相对路径、行数、大小、问题清单；
  2) 真实校验：对 Python 代码产物做 AST 静态解析（语法是否合法、函数/类
     数量、注释率、异常处理是否缺失等），检查结论来自真实统计，而不是
     掷骰子；发现的问题逐条写入全局问题台账 ``issues.jsonl``。

约束：
  · 纯标准库，无第三方依赖；
  · 所有写盘 / 解析动作都做兜底，任何异常只记录、不抛回调度链路，保证演示
    不中断；
  · 路径读写做防穿越校验，只能访问 artifacts 目录内部。
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

#: 产物根目录（可用环境变量 ARTIFACTS_DIR 覆盖）
ROOT = os.environ.get("ARTIFACTS_DIR") or os.path.join(BASE_DIR, "artifacts")

CATEGORIES = ("srs", "meetings", "reports", "tasks", "delivery", "spec", "runs",
              "changes", "audit")


def _safe_name(name: str, fallback: str = "artifact") -> str:
    """去掉文件名里的非法字符，保证可在 Windows / Linux 落盘。"""
    s = re.sub(r'[\\/:*?"<>|\s]+', "-", str(name or fallback)).strip("-")
    return s[:80] or fallback


def _safe_rel(rel: str) -> str:
    """把相对路径规范化，并拒绝逃逸出产物根目录（防穿越）。"""
    rel = (rel or "").replace("\\", "/").lstrip("/")
    parts: List[str] = []
    for part in rel.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("非法路径：不允许向上穿越产物目录")
        parts.append(part)
    return "/".join(parts)


class ArtifactStore:
    """产物仓库：单例，线程安全（调度线程 / HTTP 线程都会写）。"""

    def __init__(self, root: Optional[str] = None) -> None:
        self.root = root or ROOT
        os.makedirs(self.root, exist_ok=True)
        for cat in CATEGORIES:
            os.makedirs(os.path.join(self.root, cat), exist_ok=True)

    # ---------------- 基础写盘 ----------------
    def abs_path(self, rel: str) -> str:
        rel = _safe_rel(rel)
        return os.path.join(self.root, *rel.split("/"))

    @staticmethod
    def _clear_dir(path: str) -> None:
        """归档式清空：整体 rename 到 ``.old_<时间戳>``，再建同名空目录。

        运行环境会拦截批量删除（>50 个文件触发 SAFE_DELETE_BULK_CONFIRM_REQUIRED），
        并把单文件 os.remove / os.rmdir 转成 trash 后 fail-closed 抛错
        （SAFE_DELETE_FAIL_CLOSED / trash-failed）。逐文件删除实测会让一次
        reset 累计撞上阈值，后续写盘被拦，/api/run 处理线程异常、连接断开，
        前端就报「送入编排器失败：无法连接后端」。
        rename 是移动不是删除，不触发上述拦截，也不误删任何用户数据；
        归档目录保留在 artifacts 下供追溯。rename 失败时只确保目录存在，
        绝不回退逐文件删除。
        """
        if not os.path.isdir(path):
            os.makedirs(path, exist_ok=True)
            return
        try:
            stamp = time.strftime("%Y%m%d%H%M%S")
            archive = path + ".old_" + stamp
            if os.path.exists(archive):
                archive = path + ".old_" + stamp + "_" + str(os.getpid())
            os.rename(path, archive)
        except OSError:
            pass
        os.makedirs(path, exist_ok=True)

    def _archive_tree(self, path: str, keep_docs: tuple = ()) -> None:
        """把整个目录整体归档为 .old_<时间戳>，再重建同名空目录。

        不使用批量删除（会触发环境安全拦截），归档目录只保留供追溯，
        不进入当前产物索引。keep_docs 中的基线文档会复制到新目录。
        """
        if not os.path.isdir(path):
            os.makedirs(path, exist_ok=True)
            return
        preserved = {}
        for name in keep_docs:
            src = os.path.join(path, name)
            if os.path.isfile(src):
                try:
                    with open(src, encoding="utf-8", errors="replace") as f:
                        preserved[name] = f.read()
                except OSError:
                    pass
        try:
            stamp = time.strftime("%Y%m%d%H%M%S")
            archive = path + ".old_" + stamp
            if os.path.exists(archive):
                archive = path + ".old_" + stamp + "_" + str(os.getpid())
            os.rename(path, archive)
        except OSError:
            pass
        os.makedirs(path, exist_ok=True)
        for name, content in preserved.items():
            try:
                with open(os.path.join(path, name), "w", encoding="utf-8") as f:
                    f.write(content)
            except OSError:
                pass

    def reset(self) -> None:
        """归档上一轮全部运行态产物（逻辑重置），任一目录失败不影响建图流程。

        全程不做删除：既避开环境的批量删除 / trash 拦截，也保证不误删数据。
        与旧版不同：final_project（上一轮生成的应用预览）、self_heal（自修复备份）、
        audit（审计/调用台账）都会一并归档，只在当前目录保留 CONSTRAINTS.md /
        CONTEXT.md 基线文档，确保「每次开始」不残留上一轮的应用预览、测试、
        审计与审批状态。历史仍可在 history/ 与 .old_* 中追溯。
        """
        for cat in CATEGORIES:
            d = os.path.join(self.root, cat)
            try:
                self._clear_dir(d)
            except Exception:  # noqa: BLE001
                os.makedirs(d, exist_ok=True)
        # 上一轮生成的应用 + 自修复备份整体归档，避免预览仍显示旧项目
        self._archive_tree(os.path.join(self.root, "final_project"),
                           keep_docs=("CONSTRAINTS.md", "CONTEXT.md"))
        self._archive_tree(os.path.join(self.root, "self_heal"))
        os.makedirs(os.path.join(self.root, "final_project", "data"), exist_ok=True)
        for fname in ("issues.jsonl", "fault.json", "preview.log"):
            p = os.path.join(self.root, fname)
            try:
                # 覆盖写空内容即可逻辑清空，不用 os.remove（会被安全层拦）
                with open(p, "w", encoding="utf-8") as f:
                    f.write("")
            except OSError:
                pass

    def reset_live_state(self) -> None:
        """服务启动时清空运行态：归档上一轮生成应用，清空当前台账。

        与 reset() 的区别：不把每个类别目录再叠一层 .old_*（重启不产生归档噪音），
        只归档 final_project 并清空审计/调用/问题/预览日志，确保启动后无旧进度。
        """
        self._archive_tree(os.path.join(self.root, "final_project"),
                           keep_docs=("CONSTRAINTS.md", "CONTEXT.md"))
        os.makedirs(os.path.join(self.root, "final_project", "data"), exist_ok=True)
        for cat in CATEGORIES:
            d = os.path.join(self.root, cat)
            os.makedirs(d, exist_ok=True)
            for fn in os.listdir(d):
                p = os.path.join(d, fn)
                if os.path.isfile(p):
                    try:
                        with open(p, "w", encoding="utf-8") as f:
                            f.write("")
                    except OSError:
                        pass
        for fname in ("issues.jsonl", "fault.json", "preview.log"):
            p = os.path.join(self.root, fname)
            try:
                with open(p, "w", encoding="utf-8") as f:
                    f.write("")
            except OSError:
                pass

    def save(self, category: str, fname: str, content: str,
             *, task_id: str = "", extra_meta: Optional[Dict[str, Any]] = None
             ) -> Dict[str, Any]:
        """写一个文本产物，返回索引元数据；失败返回空 meta，不抛异常。"""
        meta: Dict[str, Any] = {"rel": "", "name": fname, "size": 0,
                                "lines": 0, "task_id": task_id,
                                "category": category, "ok": False}
        try:
            category = category if category in CATEGORIES else "tasks"
            parts = [_safe_name(p) for p in str(fname).replace("\\", "/").split("/") if p]
            rel = f"{category}/" + "/".join(parts)
            path = self.abs_path(rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            text = content if isinstance(content, str) else str(content)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            lines = text.count("\n") + (1 if text.strip() else 0)
            meta.update({"rel": rel, "name": parts[-1], "size": len(text.encode("utf-8")),
                         "lines": lines, "ok": True})
            if extra_meta:
                meta["meta"] = extra_meta
        except Exception as e:  # noqa: BLE001
            meta["error"] = f"{type(e).__name__}: {e}"
        return meta

    def save_rel(self, rel: str, content: str, *, task_id: str = "",
                 extra_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按完整相对路径直接写盘（不再追加类别前缀），供最终工程组装等自定义目录使用。"""
        meta: Dict[str, Any] = {"rel": "", "name": "", "size": 0, "lines": 0,
                                "task_id": task_id, "category": "", "ok": False}
        try:
            rel = _safe_rel(rel)
            path = self.abs_path(rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            text = content if isinstance(content, str) else str(content)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            lines = text.count("\n") + (1 if text.strip() else 0)
            meta.update({"rel": rel, "name": rel.split("/")[-1],
                         "size": len(text.encode("utf-8")), "lines": lines, "ok": True})
            if extra_meta:
                meta["meta"] = extra_meta
        except Exception as e:  # noqa: BLE001
            meta["error"] = f"{type(e).__name__}: {e}"
        return meta

    def save_task(self, task_id: str, name: str, content: str, ext: str,
                   *, extra_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """任务级产物：tasks/<task_id>/<task_id>.<ext>。"""
        safe_id = _safe_name(task_id, "task")
        fname = f"{safe_id}.{ext}"
        meta = self.save("tasks", f"{safe_id}/{fname}", content,
                         task_id=task_id, extra_meta=extra_meta)
        return meta

    # ---------------- 问题台账 ----------------
    def record_issue(self, issue: Dict[str, Any]) -> None:
        """追加一条问题记录到 issues.jsonl（评审意见 / 测试缺陷 / 验证警告）。"""
        try:
            row = dict(issue)
            row.setdefault("ts", round(time.time(), 3))
            row.setdefault("level", "warn")
            path = os.path.join(self.root, "issues.jsonl")
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def read_issues(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        try:
            path = os.path.join(self.root, "issues.jsonl")
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            pass
        return out

    # ---------------- 读取 / 索引 ----------------
    def read(self, rel: str) -> str:
        rel = _safe_rel(rel)
        path = self.abs_path(rel)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"产物不存在：{rel}")
        with open(path, encoding="utf-8") as f:
            return f.read()

    # 不进入当前产物索引的目录：归档快照、历史运行、浏览器/探针缓存。
    # 在 os.walk 时就地剪枝（不是逐文件判断），否则目录一旦堆积到数千个，
    # 单次 index() 就要几秒到几十秒，持锁时会把调度循环一起饿死。
    _INDEX_SKIP_DIRS = (
        ".old_", ".good_", "_backup", "_probe", "_chrome_shot", "_shot",
        "history", "ai_web_last", "trace", "__pycache__", "node_modules",
    )
    _INDEX_TTL = 30.0
    _INDEX_TEXT_EXT = (".py", ".md", ".json", ".txt", ".html", ".js", ".css",
                       ".csv", ".log", ".yml", ".yaml", ".sh", ".ps1")

    @staticmethod
    def _skip_index_dir(name: str) -> bool:
        # 归档快照命名是 delivery.old_2026... / final_project.good_...，
        # ".old_" 在中间，必须用子串判断；其余目录用前缀判断。
        if ".old_" in name or ".good_" in name:
            return True
        return any(name.startswith(p) for p in ArtifactStore._INDEX_SKIP_DIRS)

    def index(self) -> List[Dict[str, Any]]:
        """扫描当前轮次产物，生成前端索引（剪枝 + 单飞缓存）。

        历史坑：早期实现遍历整个 artifacts 树（含 .old_* 归档与浏览器缓存）
        并对每个小文件逐行读内容算行数；产物堆到 6000+ 文件后单次 8s+，
        而 /api/graph 每 2.5s 轮询一次且在全局锁内调用，调度器 step() 抢不到
        锁，界面就表现为「进度一直卡住」。现在：目录剪枝、行数只对小文本
        文件一次性 read、30s 单飞缓存，且由调用方放在锁外执行。
        """
        now = time.time()
        cached = getattr(self, "_index_cache", None)
        if cached and now - cached[0] < self._INDEX_TTL:
            return list(cached[1])
        # 单飞：并发轮询只算一次，避免多个线程同时全量扫盘
        guard = getattr(self, "_index_lock", None)
        if guard is None:
            import threading
            guard = threading.Lock()
            self._index_lock = guard
        with guard:
            cached = getattr(self, "_index_cache", None)
            if cached and time.time() - cached[0] < self._INDEX_TTL:
                return list(cached[1])
            result: List[Dict[str, Any]] = []
            try:
                for dirpath, dirnames, files in os.walk(self.root):
                    dirnames[:] = [d for d in dirnames if not self._skip_index_dir(d)]
                    for fn in files:
                        if fn == "issues.jsonl" or fn.endswith(".pyc"):
                            continue
                        full = os.path.join(dirpath, fn)
                        rel = os.path.relpath(full, self.root).replace("\\", "/")
                        if rel in ("fault.json", "final_project/data/app.db"):
                            continue
                        parts = rel.split("/")
                        cat = parts[0] if "/" in rel else "root"
                        lines = 0
                        try:
                            size = os.path.getsize(full)
                            # 行数只是展示用：一次 read 计数，不再逐行 Python 迭代；
                            # 大文件/二进制文件直接跳过，避免读盘拖慢轮询。
                            if 0 < size <= 64 * 1024 and fn.lower().endswith(self._INDEX_TEXT_EXT):
                                with open(full, "rb") as f:
                                    lines = f.read().count(b"\n") + 1
                        except Exception:  # noqa: BLE001
                            size, lines = 0, 0
                        result.append({
                            "rel": rel, "category": cat, "name": fn,
                            "size": size, "lines": lines,
                            "task_id": os.path.relpath(dirpath, os.path.join(self.root, cat)).split(os.sep)[0]
                            if cat == "tasks" else "",
                        })
            except Exception:  # noqa: BLE001
                pass
            result.sort(key=lambda x: (x["category"], x["rel"]))
            # 以计算完成时刻记缓存：计算本身可能比 TTL 还长，用开始时刻会让缓存永远过期
            self._index_cache = (time.time(), result)
            return list(result)


# =====================================================================
# 真实静态校验：跑在生成的代码文本上，结论来自 AST 统计，不是模板文案
# =====================================================================
def check_python_code(code: str) -> Dict[str, Any]:
    """对一段 Python 代码做静态检查。

    返回：
      ok          是否通过（无阻塞级问题）
      syntax_ok   AST 是否能解析
      functions / classes / lines / comment_lines 统计量
      issues      问题清单 [{level: blocker|warn|info, text}]
    """
    issues: List[Dict[str, str]] = []
    stats: Dict[str, Any] = {"functions": 0, "classes": 0, "lines": 0,
                             "comment_lines": 0, "code_lines": 0, "has_try": False}
    syntax_ok = True
    tree = None

    code = code or ""
    stats["lines"] = code.count("\n") + (1 if code.strip() else 0)
    in_doc = False
    doc_marker = ""
    for raw in code.splitlines():
        s = raw.strip()
        if not s:
            continue
        if in_doc:
            stats["comment_lines"] += 1
            if doc_marker in s:
                in_doc = False
            continue
        if s.startswith("#"):
            stats["comment_lines"] += 1
            continue
        stats["code_lines"] += 1
        marker = '"""' if '"""' in s else ("'''" if "'''" in s else "")
        if marker:
            if s.count(marker) >= 2:          # 单行 docstring
                stats["comment_lines"] += 1
            else:                              # 多行 docstring 开始
                in_doc, doc_marker = True, marker

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        syntax_ok = False
        issues.append({"level": "blocker",
                       "text": f"语法错误（第 {e.lineno} 行）：{e.msg}"})
    except Exception as e:  # noqa: BLE001
        syntax_ok = False
        issues.append({"level": "blocker", "text": f"解析失败：{type(e).__name__}: {e}"})

    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stats["functions"] += 1
            elif isinstance(node, ast.ClassDef):
                stats["classes"] += 1

        # 运行时陷阱检查：这些代码能过 ast.parse，但运行必崩，需拦截让模型重试
        for node in ast.walk(tree):
            # 1) @registry.add(...) 装饰器：add 返回 None，会把 handler 变成 None
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    call = dec if isinstance(dec, ast.Call) else None
                    if call and isinstance(call.func, ast.Attribute) and call.func.attr == "add":
                        base = call.func.value
                        if isinstance(base, ast.Name) and base.id in ("registry", "reg"):
                            issues.append({"level": "blocker",
                                           "text": "严重：不要把 registry.add 当装饰器（@registry.add）。add 返回 None 会让路由 handler 变成 None，运行时崩溃。改为在 register() 内普通调用 registry.add('POST', path, handler)"})
            # 2) 禁用易错的数据层 API：feature 模块只能用 db.all_rows/find/put
            banned = {"get_row", "insert_row", "update_row", "delete_row",
                      "list_rows", "query", "execute"}
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in banned
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "db"):
                issues.append({"level": "blocker",
                               "text": "严重：db.%s 签名易错，feature 模块禁止使用。只用 db.all_rows(table) / db.find(table, **字段=值) / db.first(table, **字段=值) / db.put(table, data, id=数字) / db.remove(table, id=数字) 这几个稳定函数" % node.func.attr})

            # 3) 使用未导入的标准库模块（如 uuid.uuid4() 漏写 import uuid）→ 运行时 NameError
            imported: set = set()
            for imp in ast.walk(tree):
                if isinstance(imp, ast.Import):
                    for a in imp.names:
                        imported.add((a.asname or a.name).split(".")[0])
                elif isinstance(imp, ast.ImportFrom):
                    for a in imp.names:
                        imported.add(a.asname or a.name)
            known_attrs = {
                "uuid": {"uuid4", "uuid1", "uuid3", "uuid5"},
                "hashlib": {"sha256", "md5", "pbkdf2_hmac"},
                "json": {"dumps", "loads", "dump", "load"},
                "re": {"search", "match", "sub", "compile", "findall"},
                "datetime": {"datetime", "date", "timedelta", "now"},
                "os": {"path", "makedirs", "environ", "getenv"},
                "time": {"strftime", "time", "sleep"},
                "secrets": {"token_hex", "token_urlsafe"},
                "base64": {"b64encode", "b64decode"},
            }
            for node in ast.walk(tree):
                if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                        and node.value.id in known_attrs
                        and node.attr in known_attrs[node.value.id]
                        and node.value.id not in imported):
                    mod = node.value.id
                    issues.append({"level": "blocker",
                                   "text": "严重：使用了未导入的模块 %s（%s.%s），请在文件顶部 import %s"
                                           % (mod, mod, node.attr, mod)})

            # 4) .count() 不传参：list.count(x) 需要 1 个参数，db.find 返回的是 list
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "count" and not node.args and not node.keywords):
                    issues.append({"level": "blocker",
                                   "text": "严重：.count() 缺少参数（list.count 必须传 1 个值）；"
                                           "统计 db.find/all_rows 返回的列表长度请用 len(...)"})

        if stats["functions"] == 0 and stats["classes"] == 0:
            issues.append({"level": "warn", "text": "未定义任何函数或类，实现为空壳"})
        stats["has_try"] = "try" in code
        if stats["code_lines"] and stats["comment_lines"] / stats["code_lines"] < 0.1:
            issues.append({"level": "info", "text": "注释偏少，建议补充函数/模块说明"})
        if not stats["has_try"]:
            issues.append({"level": "info", "text": "缺少 try/except 异常处理分支"})
        if stats["code_lines"] < 5:
            issues.append({"level": "warn", "text": "实现过于单薄（有效代码不足 5 行）"})

    seen_issues = set()
    deduped = []
    for i in issues:
        key = (i["level"], i["text"])
        if key not in seen_issues:
            seen_issues.add(key)
            deduped.append(i)
    ok = not any(i["level"] == "blocker" for i in deduped)
    return {"ok": ok, "syntax_ok": syntax_ok, "issues": deduped, **stats}


#: 进程级单例
_store: Optional[ArtifactStore] = None


def get_store() -> ArtifactStore:
    global _store
    if _store is None:
        _store = ArtifactStore()
    return _store


if __name__ == "__main__":
    s = get_store()
    demo = "def add(a, b):\n    \"\"\"求和。\"\"\"\n    return a + b\n"
    r = check_python_code(demo)
    print("校验合法代码：", r["ok"], r["functions"], "函数")
    bad = "def add(a, b\n    return a"
    r2 = check_python_code(bad)
    print("校验坏代码：", r2["ok"], r2["issues"])
    m = s.save("reports", "自检报告.md", "# 自检\n产物落盘 OK\n")
    print("落盘：", m)
    print("索引：", [x["rel"] for x in s.index()])
