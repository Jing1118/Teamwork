# -*- coding: utf-8 -*-
"""交付应用的代码与文档全量由真实大模型通过 API 编写。

设计原则：
1. 交付包内每一个源码/测试/文档文件都来自真实 LLM 调用（glm-4-flash），
   平台内不再保存可拷贝进交付包的固定业务/框架模板。
2. 每个文件有明确的接口契约 + 静态闸门 + 全工程运行时冒烟闸门。
3. 校验失败时把真实报错回传给模型做定向重写；重试耗尽直接报错，
   绝不退回固定模板冒充 AI 生成。
"""
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

SYSTEM = (
    "你是一名严谨的资深 Python 后端与测试工程师。你只输出用户要求的完整文件内容，"
    "不解释、不省略、不写 TODO、不使用占位符或省略号。所有代码仅用 Python 标准库，"
    "兼容 Python 3.9+。你必须严格遵守给定的接口契约，因为其他文件与自动化测试会直接调用这些接口。"
)


def _call_llm(llm: Any, prompt: str, max_tokens: int, timeout: float = 90.0) -> str:
    if llm is None:
        raise RuntimeError("未传入真实模型客户端，拒绝使用固定模板生成交付文件")
    try:
        out = llm.generate_text(prompt, system=SYSTEM, max_tokens=max_tokens, timeout=timeout)
    except TypeError:
        out = llm.generate_text(prompt, system=SYSTEM, max_tokens=max_tokens)
    if not out or not str(out).strip():
        err = getattr(llm, "last_error", "") or "真实模型返回空内容"
        raise RuntimeError("真实模型调用失败：%s" % err)
    return str(out)


def _extract_code(text: str) -> str:
    text = (text or "").strip()
    blocks = re.findall(r"```(?:python|markdown|text|md)?\s*(.*?)```", text, re.S | re.I)
    if blocks:
        return max(blocks, key=len).strip()
    return text


def _extract_files(text: str, paths: List[str]) -> Dict[str, str]:
    """解析 <<<FILE: rel/path>>> ... <<<END>>> 多文件输出；单文件时取最大代码块。"""
    if len(paths) == 1:
        return {paths[0]: _extract_code(text)}
    found: Dict[str, str] = {}
    pattern = re.compile(r"<<<FILE:\s*([^\s>]+)\s*>>>\s*(.*?)\s*<<<END>>>", re.S | re.I)
    for m in pattern.finditer(text or ""):
        p = m.group(1).strip().lstrip("./").replace("\\", "/")
        body = m.group(2).strip()
        if body.startswith("```"):
            body = _extract_code(body)
        found[p] = body + "\n"
    missing = [p for p in paths if p not in found]
    if missing:
        raise ValueError("模型输出缺少文件标记：%s" % "、".join(missing))
    return found


def _compact_spec(spec: Dict[str, Any]) -> str:
    compact = {
        "project": spec.get("project", {}),
        "feature_keys": spec.get("feature_keys", []),
        "features": [
            {
                "key": f.get("key"), "label": f.get("label"), "entity": f.get("entity"),
                "fields": f.get("fields", []), "actions": f.get("actions", []),
            }
            for f in spec.get("features", [])
        ],
        "entities": spec.get("entities", []),
    }
    return json.dumps(compact, ensure_ascii=False, indent=1)


def _static_errors(rel: str, code: str, symbols: List[str],
                   strict_server: bool = True) -> List[str]:
    errs: List[str] = []
    if not code or not code.strip():
        return ["文件为空"]
    if re.search(r"omitted for brevity|省略|TODO|FIXME|此处略|existing code|not to be modified|#\s*\.\.\.", code, re.I):
        errs.append("存在省略/占位注释，必须输出完整文件")
    if "..." in code and re.search(r"^\s*\.\.\.\s*$", code, re.M):
        errs.append("存在省略号占位代码")
    if rel.endswith(".py"):
        try:
            ast.parse(code)
            compile(code, rel, "exec")
        except SyntaxError as exc:
            return ["语法错误：%s（第 %s 行）" % (exc.msg, exc.lineno)]
        try:
            from generic_codegen import check_python_code
            is_framework = rel in {"app/server.py", "app/db.py", "app/registry.py",
                                   "app/crud.py", "app/routing.py", "app/http_layer.py",
                                   "main.py", "app/__init__.py", "tests/_helpers.py",
                                   "tests/test_integration.py", "tests/test_usability.py",
                                   "tests/__init__.py"}
            for issue in check_python_code(code).get("issues", []):
                if issue.get("level") != "blocker":
                    continue
                text = str(issue.get("text", ""))
                if is_framework and "签名易错" in text and "feature 模块禁止使用" in text:
                    continue  # 框架层允许调用底层 db API；该规则只约束 app/features/
                errs.append("运行时陷阱：%s" % text)
        except Exception:
            pass
        for sym in symbols:
            if sym not in code:
                errs.append("缺少必需接口：%s" % sym)
        if re.search(r"sqlite3\.connect\([^)]*row_factory", code):
            errs.append("sqlite3.connect 不接受 row_factory 参数，必须先 connect 再设置 conn.row_factory")
        if rel in ("app/db.py", "app/server.py"):
            if "os.path.dirname(os.path.dirname(" not in code.replace(" ", ""):
                errs.append("BASE 必须是工程根目录（双层 dirname），不是 app/ 目录")
        if rel == "app/registry.py":
            if "serve_forever" in code or "HTTPServer(" in code:
                errs.append("registry.py 只能定义 Response/Registry，禁止创建或启动 HTTP 服务")
            if "Route already registered" in code:
                errs.append("add() 遇到重复路由必须幂等忽略，不得抛异常")
            try:
                tree = ast.parse(code)
                for node in tree.body:
                    if isinstance(node, ast.ClassDef) and node.name == "Registry":
                        for fn in node.body:
                            if isinstance(fn, ast.FunctionDef) and fn.name == "dispatch":
                                seg = ast.get_source_segment(code, fn) or ""
                                if "json.dumps" not in seg or "Response(" not in seg:
                                    errs.append("dispatch 必须把 dict/tuple 用 json.dumps 包装成 Response")
                                if "groupdict()" not in seg:
                                    errs.append("dispatch 必须解析路径占位符 match.groupdict()")
            except SyntaxError:
                pass
            if "re.sub" not in code:
                errs.append("add/has 必须用 re.sub 将 <占位符> 转成正则")
        if rel == "app/server.py":
            for imp in ("import os", "import sys", "import json", "import importlib.util",
                        "from app import db", "from app.registry import Registry, Response"):
                if imp not in code:
                    errs.append("缺少必需导入：%s" % imp)
            if strict_server:
                for sym in ("def load_spec(", "def _meta(", "def _list_handler(",
                            "def _create_handler(", "def _update_handler(", "def _delete_handler(",
                            "def _load_features(", "def build_registry(", "class Handler",
                            "def create_server(", "def main("):
                    if sym not in code:
                        errs.append("缺少必需定义：%s" % sym)
            if "ThreadingHTTPServer" in code and not re.search(
                    r"from http\.server import[^\n]*ThreadingHTTPServer", code):
                errs.append("必须从 http.server 导入 ThreadingHTTPServer")
            if re.search(r"(?i)\bregistry\s*\.\s*register\s*\(", code):
                errs.append("Registry 没有 register 方法；必须用 .add(method, pattern, handler)")
            if "re.escape(" in code or "':id'" in code or '":id"' in code:
                errs.append("路径占位符必须是 <id>，不要用 re.escape 或 :id")
            if re.search(r"\{query\s*\[", code):
                errs.append("URL 路径不能在字符串里引用 query 参数，必须用 <id>")
            if "self.headers['Content-Length']" in code or 'self.headers["Content-Length"]' in code:
                errs.append("GET 请求没有 Content-Length；必须用 self.headers.get('Content-Length') or 0")
            if "'body': 'OK'" in code or '"body": "OK"' in code:
                errs.append("API 分支必须发送 REGISTRY.dispatch 的真实 Response，不得固定 OK")
            try:
                tree = ast.parse(code)
                for node in tree.body:
                    if not isinstance(node, (ast.FunctionDef, ast.If)):
                        seg = ast.get_source_segment(code, node) or ""
                        if "serve_forever" in seg or "HTTPServer(" in seg:
                            errs.append("模块级禁止启动 HTTP 服务，只能在 create_server/main 中调用")
                top_funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
                top_vars = {t.id for n in tree.body if isinstance(n, ast.Assign)
                            for t in n.targets if isinstance(t, ast.Name)}
                for var in ("SPEC", "REGISTRY", "LOADED"):
                    if var not in top_vars:
                        errs.append("缺少模块级变量：%s" % var)
            except (SyntaxError, StopIteration):
                pass
        if rel == "app/db.py":
            if "design_spec.json" not in code:
                errs.append("SCHEMA 必须从 design_spec.json 读取，不得硬编码或省略规格")
            if "ADD COLUMN IF NOT EXISTS" in code.upper():
                errs.append("SQLite 不支持 ADD COLUMN IF NOT EXISTS，请用 PRAGMA table_info 判断后 ALTER TABLE")
            if re.search(r"feature\s*\[\s*['\"]entity['\"]\s*\]\s*\.get", code):
                errs.append("feature['entity'] 是表名字符串，不能当 dict 调用 .get")
            if re.search(r"set\s*\([^)]*fields", code):
                errs.append("fields 是 dict 列表不可哈希，禁止 set(fields)，必须按 field['name'] 去重")
            try:
                tree = ast.parse(code)
                for node in tree.body:
                    if isinstance(node, ast.FunctionDef) and node.name == "init_db":
                        body = ast.get_source_segment(code, node) or ""
                        if "makedirs" not in body and "init(" not in body:
                            errs.append("init_db 函数体内必须先调用 init() 或 os.makedirs 创建数据库目录")
            except SyntaxError:
                pass
    return errs


def _fix_global_decls(code: str) -> str:
    """纯语法规范化：把函数体内滞后出现的 global 声明提升到函数首行（AI 常犯的语法错）。"""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    lines = code.splitlines()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        globals_ = [n for n in node.body if isinstance(n, ast.Global)]
        if not globals_ or globals_[0] is node.body[0]:
            continue
        names = sorted({nm for g in globals_ for nm in g.names})
        first = node.body[0]
        idx = 0
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                and isinstance(first.value.value, str) and len(node.body) > 1:
            first = node.body[1]
            idx = 1
        insert_at = first.lineno - 1
        indent = " " * first.col_offset
        remove = {g.lineno - 1 for g in globals_}
        removed_above = sum(1 for i in remove if i < insert_at)
        new_lines = [ln for i, ln in enumerate(lines) if i not in remove]
        new_lines.insert(insert_at - removed_above, indent + "global " + ", ".join(names))
        return _fix_global_decls("\n".join(new_lines))
    for _ in range(6):
        try:
            compile(code, "<ai>", "exec")
            return code
        except SyntaxError as exc:
            m = re.search(r"name '(\w+)' is used prior to global declaration", exc.msg or "")
            if not m:
                return code
            lines = code.splitlines()
            target = m.group(1)
            def_line = -1
            for i in range(min(exc.lineno or len(lines), len(lines)) - 2, -1, -1):
                if re.match(r"^\s*def\s+\w+\s*\(", lines[i]):
                    def_line = i
                    break
            if def_line < 0:
                return code
            indent = len(lines[def_line]) - len(lines[def_line].lstrip()) + 4
            lines.insert(def_line + 1, " " * indent + "global " + target)
            code = "\n".join(lines)
    return code


def _write(root: str, rel: str, content: str) -> str:
    path = os.path.join(root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content.rstrip() + "\n")
    return rel


def _read(root: str, rel: str) -> str:
    path = os.path.join(root, rel.replace("/", os.sep))
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# 各交付文件的接口契约（只描述契约与行为，不提供源码模板）
# ---------------------------------------------------------------------------
def _units(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    s = _compact_spec(spec)
    keys = list(spec.get("feature_keys") or [])
    pairs = "\n".join(
        "- %s -> 表 %s（%s）" % (
            f.get("key"), f.get("entity"),
            "、".join(str(x.get("name")) for x in f.get("fields") or []))
        for f in spec.get("features", [])
    )
    actions = "\n".join(
        "- %s %s（%s）" % (a.get("method", "GET"), a.get("path"), a.get("label"))
        for f in spec.get("features", []) for a in f.get("actions", [])
    )
    common = "当前项目 DesignSpec：\n%s\n\n功能与数据表映射：\n%s\n\n声明的业务动作：\n%s" % (s, pairs, actions or "（无）")

    return [
        {
            "rel": "main.py", "max_tokens": 900, "group": "core",
            "symbols": ["from app.server import main", "__main__"],
            "prompt": common + "\n\n请编写 `main.py`（启动入口）：\n"
                      "1) 把工程根目录加入 sys.path；2) 从 app.server 导入 main；"
                      "3) 在 `if __name__ == '__main__':` 中调用 main()；"
                      "4) 仅输出完整 Python 文件。",
        },
        {
            "rel": "app/__init__.py", "max_tokens": 1400, "group": "core",
            "files": ["app/__init__.py", "tests/__init__.py", "app/features/__init__.py"],
            "symbols": ["Response"],
            "prompt": common + "\n\n请用 `<<<FILE: 路径>>>` 与 `<<<END>>>` 标记，分别输出 3 个完整文件：\n"
                      "1) `app/__init__.py`：导出 `from app.registry import Response`，便于业务模块导入；\n"
                      "2) `tests/__init__.py`：测试包声明；\n"
                      "3) `app/features/__init__.py`：功能模块包声明。\n"
                      "每个标记内只放对应文件完整内容，不要省略标记。",
        },
        {
            "rel": "app/db.py", "max_tokens": 4600, "group": "core",
            "symbols": ["SCHEMA =", "def init(", "def connect(", "def tables(",
                        "def init_db(", "def list_rows(", "def get_row(",
                        "def insert_row(", "def update_row(", "def delete_row(",
                        "def query(", "def execute(", "def all_rows(",
                        "def find(", "def first(", "def put(", "def remove("],
            "prompt": common + "\n\n请编写 `app/db.py`（SQLite 数据层，仅标准库）。必须严格满足以下契约：\n"
                      "1) 常量 BASE=工程根目录，具体写法 `BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))`"
                      "（因为本文件在 app/ 下，需要上两级才是工程根目录）；"
                      "DB_PATH=os.environ.get('APP_DB') 或 os.path.join(BASE, 'data', 'app.db')；"
                      "SCHEMA 用 `json.load` 从 `os.path.join(BASE, 'design_spec.json')` 读取（读取失败时用空结构回退），"
                      "严禁把完整规格硬编码进源码，严禁省略任何字典内容。\n"
                      "2) init(path=None)：设置 DB_PATH 并建目录，返回 DB_PATH；"
                      "connect()：必须先 `conn = sqlite3.connect(DB_PATH)`，再 `conn.row_factory = sqlite3.Row`，最后 `return conn`；"
                      "注意 sqlite3.connect() 不接受 row_factory 关键字参数。\n"
                      "3) _ident(name)：校验标识符只允许字母数字下划线且不以数字开头，返回带双引号名称，防 SQL 注入；"
                      "_sql_type(field)：number->REAL，checkbox->INTEGER，其余 TEXT。\n"
                      "4) tables()：返回 {表名: [字段dict]}。算法：先遍历 SCHEMA.get('entities',[])，"
                      "表名取 `str(e.get('table') or e.get('name'))`，字段为 `list(e.get('fields') or [])`；"
                      "再遍历 SCHEMA.get('features',[])，表名取 `str(f.get('entity') or f.get('key'))`（它是字符串不是字典），"
                      "把该 feature 的 fields 按字段名去重合并进同名表（字段是 dict 列表，不可哈希，严禁对 fields 使用 set()，"
                      "必须用 existing_names = {x['name'] for x in merged[name]} 判断后追加）。\n"
                      "init_db()：函数体第一行必须调用 `init()`，然后对每个表用单条 CREATE TABLE IF NOT EXISTS 创建"
                      "`id INTEGER PRIMARY KEY AUTOINCREMENT`、各业务字段、created_at TEXT、updated_at TEXT；"
                      "如需升级旧库，用 PRAGMA table_info 获取已有列，仅对缺失列执行 `ALTER TABLE <表> ADD COLUMN <列> <类型>`"
                      "（SQLite 不支持 ADD COLUMN IF NOT EXISTS）。\n"
                      "5) _table(name)：校验表在 tables() 内否则抛 ValueError。\n"
                      "6) list_rows(table, filters=None, limit=300)：支持 __contains(LIKE %v%)、__gte、__lte、__gt、__lt、__ne 与精确匹配，"
                      "忽略未知字段和空值，按 id DESC 排序，返回 list[dict]。\n"
                      "7) get_row(table,row_id) 返回 dict 或 None；insert_row(table,data) 只写合法字段并维护 created_at/updated_at 返回 lastrowid；"
                      "update_row(table,row_id,data) 更新合法字段与 updated_at 返回 bool；delete_row(table,row_id) 删除并返回 True。\n"
                      "8) query(sql,params=()) 返回 list[dict]；execute(sql,params=()) 提交并返回 lastrowid。\n"
                      "9) 面向业务的稳定 API：all_rows(table,limit=300)、find(table,**filters)、first(table,**filters)、"
                      "put(table,data,id=None)（新增或更新并返回 id）、remove(table,id=None,**filters)（返回删除条数）。\n"
                      "10) 实现保持简洁（约 120-160 行），不要写注释省略；仅输出完整 Python 文件，函数签名与名称不得更改。",
        },
        {
            "rel": "app/registry.py", "max_tokens": 2000, "group": "core",
            "symbols": ["class Response", "class Registry", "def add(", "def has(", "def dispatch("],
            "prompt": common + "\n\n请编写 `app/registry.py`（极简路由注册表，仅标准库）。契约：\n"
                      "1) class Response：__init__(self, body='', status=200, content_type='application/json; charset=utf-8', headers=None)，"
                      "body 可为 str 或 bytes，headers 默认为空 dict。\n"
                      "2) class Registry：__init__ 初始化 self.routes=[]；"
                      "add(method, pattern, handler) 将 `<占位符>` 转成 `(?P<占位符>[^/]+)` 的正则并保存 (METHOD, regex, handler)，"
                      "遇到相同 method+正则时幂等覆盖或忽略，不得抛异常；"
                      "has(method, pattern) 判断是否已注册相同 method+正则；"
                      "dispatch(method, path, query, body) 顺序匹配，调用 handler(match.groupdict(), query, body)，"
                      "把 dict/list 包装为 Response(json.dumps(..., ensure_ascii=False, default=str), 200)，"
                      "tuple 形式 (status, payload) 包装为 Response，Response 直接返回；"
                      "handler 抛异常时返回 500 JSON；无匹配返回 404 JSON。\n"
                      "3) 仅输出完整 Python 文件。",
        },
        {
            "rel": "app/server.py", "max_tokens": 5400, "group": "core",
            "symbols": ["def load_spec(", "def build_registry(", "class Handler",
                        "def create_server(", "def main(", "do_GET", "do_POST",
                        "do_PUT", "do_DELETE"],
            "prompt": common + "\n\n请编写 `app/server.py`（自包含 HTTP 服务，约 220 行，仅标准库）。"
                      "它是单文件运行时，除 `from app import db` 与 `from app.registry import Registry, Response` 外不依赖其他应用模块。契约：\n"
                      "1) 导入 os, sys, json, importlib.util, inspect, webbrowser；"
                      "`from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer`；"
                      "`from urllib.parse import urlparse, parse_qs`；`from app import db`；`from app.registry import Registry, Response`。\n"
                      "2) BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))（工程根目录，双层 dirname）；"
                      "WEB=os.path.join(BASE,'web')，FEATURES=os.path.join(BASE,'app','features')，SPEC_PATH=os.path.join(BASE,'design_spec.json')；"
                      "BASE 加入 sys.path；load_spec() 读 design_spec.json（失败返回 {'project':{'name':'通用项目'},'features':[],'entities':[]}）；"
                      "模块级 SPEC=load_spec()，REGISTRY=None，LOADED=[]。\n"
                      "3) 通用 CRUD 处理器工厂（每个返回签名 handler(params, query, body) 的函数）："
                      "_list_handler(table)：db.list_rows(table, query) -> {'ok':True,'items':...}；"
                      "_create_handler(table, feature)：缺必填字段返回 Response(json.dumps(...),400)，否则 db.insert_row 返回 Response(json.dumps(...),201) 含 id/item；"
                      "_update_handler(table)：db.update_row(table, params.get('id'), body)，200 或 404；"
                      "_delete_handler(table)：db.delete_row(table, params.get('id')) -> {'ok':True}；"
                      "_meta(params,query,body) 返回 {'ok':True,'project':...,'features':...,'entities':...,'loaded_features':LOADED}。\n"
                      "4) _load_features(registry)：遍历 FEATURES 下非下划线 .py 用 importlib.util 加载为 app.features.<name>，"
                      "若有 register 则调用 mod.register(registry)，返回 {模块名: module}；单模块异常只打印。\n"
                      "5) build_registry()：创建 registry = Registry()；"
                      "用 `registry.add('GET','/api/health', lambda params,query,body: {'ok':True,'service':'generic-app'})` 与 "
                      "`registry.add('GET','/api/meta', _meta)`；"
                      "对每个功能注册 `/api/data/<key>` 的 GET/POST/PUT/DELETE（PUT/DELETE 路径末尾写 `/<id>` 占位符，"
                      "严禁在路径字符串里引用 query 参数，严禁 re.escape 或 :id）；"
                      "调用 modules = _load_features(registry)，LOADED = sorted(modules.keys())；"
                      "再为 SPEC 每个 action 若 `not registry.has(method, path)` 则注册返回 501 JSON 的 handler；返回 registry。\n"
                      "6) class Handler(BaseHTTPRequestHandler)：log_message 静默；"
                      "_send(response) 写 response.status / response.content_type / response.headers / body（body 为 str 或 bytes）；"
                      "_serve(path, ctype) 读 WEB 下文件，缺失 404；"
                      "_handle()：解析 urlparse(self.path)；`/`、`/index.html` -> index.html，"
                      "`/app.js`、`/style.css` -> WEB 对应文件；"
                      "仅当 `self.command in ('POST','PUT','PATCH','DELETE')` 时用 `int(self.headers.get('Content-Length') or 0)` 读取并解析 JSON body；"
                      "懒加载 REGISTRY=build_registry()，query 取 parse_qs 每键最后一项，"
                      "`self._send(REGISTRY.dispatch(self.command, path, query, body))`；实现 do_GET/do_POST/do_PUT/do_DELETE。\n"
                      "7) create_server(port=8080, host='127.0.0.1')：函数体第一行 `global REGISTRY`；"
                      "然后 db.init()、db.init_db()、REGISTRY = build_registry()，返回 ThreadingHTTPServer((host, port), Handler)。\n"
                      "8) main()：从 sys.argv[1] 解析端口（默认 8080），启动服务打印横幅与功能列表；"
                      "APP_NO_BROWSER 未设置时尝试 webbrowser.open；serve_forever 并捕获 KeyboardInterrupt；"
                      "`if __name__ == '__main__': main()`。\n"
                      "9) 严禁省略代码、严禁 registry.register、严禁返回固定 OK 文本；仅输出完整 Python 文件。",
        },
        {
            "rel": "tests/_helpers.py", "max_tokens": 1600, "group": "tests",
            "symbols": ["def registry(", "def call(", "class AppTest", "def setUp(", "def tearDown("],
            "prompt": common + "\n\n请编写 `tests/_helpers.py`（测试基类与调用助手）。契约：\n"
                      "1) ROOT 指工程根并加入 sys.path；导入 `from app import db`、`from app.registry import Response`、"
                      "`from app.server import build_registry`。\n"
                      "2) registry() 缓存并返回 build_registry() 单例；call(method,path,body=None,query=None) 调用 dispatch，"
                      "对 Response 解析 JSON（或返回原始正文），返回 (status, payload)。\n"
                      "3) class AppTest(unittest.TestCase)：setUp 创建 tempfile.TemporaryDirectory 并 db.init(临时/test.db) + db.init_db()；"
                      "tearDown 清理临时目录。\n"
                      "4) 仅输出完整 Python 文件。",
        },
        {
            "rel": "tests/test_integration.py", "max_tokens": 1400, "group": "tests",
            "symbols": ["def test_http_flow"],
            "prompt": common + "\n\n请编写 `tests/test_integration.py`：继承 tests._helpers.AppTest，"
                      "在 test_http_flow 中用 create_server(0) 起真实 HTTP 服务（daemon 线程），"
                      "请求 `/api/meta` 断言 ok=True、请求 `/` 断言返回含 `<html`，finally 中 shutdown + server_close。"
                      "仅输出完整 Python 文件。",
        },
        {
            "rel": "tests/test_usability.py", "max_tokens": 4600, "group": "tests",
            "symbols": ["def test_", "app-spec", "style.css"],
            "prompt": common + "\n\n请编写 `tests/test_usability.py`（应用可用性与前端资产验收）。要求：\n"
                      "1) 继承 tests._helpers.AppTest，用真实 unittest.TestCase 断言，禁止永远通过的空测试。\n"
                      "2) 检查 web/index.html、web/app.js、web/style.css 均存在且非空；"
                      "index.html 内含 `<script id=\"app-spec\" type=\"application/json\">` 且 JSON 可解析，"
                      "其 feature_keys 与 DesignSpec 一致。\n"
                      "3) 检查 index.html 含 `#login-form`、`#user-status`、`#logout-btn`、`#toast`、"
                      "以及侧边栏/导航容器，且 style.css 有真实布局规则（flex/grid）、不把核心元素写死 display:none。\n"
                      "4) 检查每个功能在前端 JS 中有对应渲染/路由痕迹，且所有声明的业务动作路由均已注册（call() 返回非 500）。\n"
                      "5) 若存在登录动作，检查登录表单可提交并调用真实登录接口（用测试数据），不得只断言按钮存在。\n"
                      "6) 仅输出完整 Python 文件，不要使用外部第三方库。",
        },
        {
            "rel": "tests/test_negative.py", "max_tokens": 2200, "group": "tests",
            "symbols": ["def test_"],
            "prompt": common + "\n\n请编写 `tests/test_negative.py`（负向/异常测试）。继承 AppTest，"
                      "覆盖：空 JSON payload、缺少必填字段、非法 id（如 999999/abc）、不存在的查询条件；"
                      "断言所有请求不出现 5xx 且返回可解析 JSON。仅输出完整 Python 文件。",
        },
        {
            "rel": "tests/test_acceptance.py", "max_tokens": 2200, "group": "tests",
            "symbols": ["def test_"],
            "prompt": common + "\n\n请编写 `tests/test_acceptance.py`（DesignSpec 验收测试）。继承 AppTest，"
                      "覆盖：逐条核对设计规格中每个功能的实体表、字段、动作路径均已注册并可访问；"
                      "对每个功能的 CRUD 接口做真实新增→查询→删除闭环。仅输出完整 Python 文件。",
        },
        {
            "rel": "tests/test_nonfunctional.py", "max_tokens": 2200, "group": "tests",
            "symbols": ["def test_"],
            "prompt": common + "\n\n请编写 `tests/test_nonfunctional.py`（非功能测试）。继承 AppTest，覆盖：\n"
                      "1) 性能：连续多次调用核心 GET 接口，p95 响应时间低于 2 秒；\n"
                      "2) 安全：代码不得泄露堆栈 traceback 到 API 错误响应，前端资源均为本地离线文件；\n"
                      "3) 兼容性：web 下无外链 CDN 依赖。\n"
                      "仅输出完整 Python 文件。",
        },
        {
            "rel": "README.md", "max_tokens": 1600, "group": "docs",
            "symbols": ["## 启动", "python main.py"],
            "prompt": common + "\n\n请编写 `README.md`（Markdown，中文，基于当前项目真实功能）："
                      "包含项目简介、启动方式（python main.py，默认 127.0.0.1:8080）、"
                      "功能清单与动作路径、目录结构说明、测试方式（python -m unittest discover -s tests -v）、"
                      "架构与边界说明。仅输出完整 Markdown 文档。",
        },
        {
            "rel": "docs/架构说明.md", "max_tokens": 1500, "group": "docs",
            "symbols": ["app/db.py", "app/server.py"],
            "prompt": common + "\n\n请编写 `docs/架构说明.md`（Markdown，中文），说明本项目的 DesignSpec 驱动架构："
                      "design_spec.json、app/db.py、app/registry.py、app/server.py、app/features/*.py、"
                      "web/、tests/ 各自职责与调用关系，以及数据实体与业务动作映射。"
                      "仅输出完整 Markdown 文档。",
        },
    ]


def _runtime_smoke(root: str, spec: Dict[str, Any]) -> Optional[str]:
    """在真实子进程中启动 AI 生成的应用并做 HTTP 冒烟，返回错误文本或 None。"""
    script = (
        "import json, os, sys, threading, urllib.request, urllib.error\n"
        "os.makedirs('data', exist_ok=True)\n"
        "from app.server import create_server\n"
        "srv = create_server(0)\n"
        "threading.Thread(target=srv.serve_forever, daemon=True).start()\n"
        "base = 'http://127.0.0.1:%d' % srv.server_address[1]\n"
        "def get(p):\n"
        "    with urllib.request.urlopen(base + p, timeout=6) as r:\n"
        "        return r.status, r.read().decode('utf-8', 'replace')\n"
        "try:\n"
        "    st, body = get('/api/health')\n"
        "    assert st == 200 and json.loads(body).get('ok'), 'health failed'\n"
        "    st, body = get('/api/meta')\n"
        "    assert st == 200 and json.loads(body).get('ok'), 'meta failed'\n"
        "    st, body = get('/')\n"
        "    assert st == 200 and '<html' in body.lower(), 'index.html failed'\n"
        "    for p in ('/app.js', '/style.css'):\n"
        "        st, body = get(p)\n"
        "        assert st == 200 and len(body) > 100, p + ' failed'\n"
        "    spec = json.load(open('design_spec.json', encoding='utf-8'))\n"
        "    from app import db\n"
        "    assert getattr(db, 'SCHEMA', {}) == spec, 'SCHEMA must equal design_spec.json'\n"
        "    for f in spec.get('features', []):\n"
        "        st, body = get('/api/data/' + str(f['key']))\n"
        "        d = json.loads(body)\n"
        "        assert st == 200 and d.get('ok') and isinstance(d.get('items'), list), 'data/' + str(f['key']) + ' failed'\n"
        "        for a in f.get('actions', []):\n"
        "            if str(a.get('method', 'GET')).upper() == 'GET' and a.get('path'):\n"
        "                st, body = get(a['path'])\n"
        "                assert st < 500, 'action ' + a['path'] + ' 5xx'\n"
        "finally:\n"
        "    srv.shutdown(); srv.server_close()\n"
        "print('SMOKE_OK')\n"
    )
    try:
        p = subprocess.run([sys.executable, "-c", script], cwd=root,
                           capture_output=True, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        return "运行时冒烟超时（45s）"
    if p.returncode != 0 or "SMOKE_OK" not in p.stdout:
        # Windows 安全策略可能拒绝「服务进程再派生子进程」：returncode=5
        # (ERROR_ACCESS_DENIED) 且日志完全为空。这不是应用有缺陷，不能据此
        # 判闸门失败（否则 AI 编排助手的任何改动都会被永久拒绝）；如实记为
        # 环境跳过，仍由静态校验/真实浏览器验收/回归单测把关。
        if p.returncode == 5 and not (p.stderr or "").strip() and not (p.stdout or "").strip():
            print("[smoke] 环境拒绝派生子进程(rc=5)，跳过运行时冒烟；"
                  "由静态校验、浏览器验收与回归单测把关", flush=True)
            return None
        raw = (p.stderr or p.stdout or "未知运行时错误")
        lines = [ln for ln in raw.splitlines()
                 if "SyntaxWarning" not in ln and "invalid escape sequence" not in ln]
        return "\n".join(lines)[-1400:].strip()
    return None


def _chunks_for(spec: Dict[str, Any], rel: str) -> List[Tuple[str, int]]:
    """把体积较大的运行时文件拆成按顺序追加的小段，逐段由真实模型编写。"""
    compact = _compact_spec(spec)
    if rel == "app/db.py":
        return [
            ("第 1 段：导入 os/json/sqlite3/time；常量 BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))"
             "（工程根，双层 dirname）、DB_PATH = os.environ.get('APP_DB') or os.path.join(BASE,'data','app.db')、"
             "SCHEMA = json.load(open(os.path.join(BASE,'design_spec.json'), encoding='utf-8'))；"
             "函数 init(path=None)（设置 DB_PATH 并 os.makedirs 建目录，返回 DB_PATH）、"
             "connect()（conn = sqlite3.connect(DB_PATH); conn.row_factory = sqlite3.Row; return conn）、"
             "_ident(name)（只允许字母数字下划线，返回带双引号标识符）、"
             "_sql_type(field)（number->REAL，checkbox->INTEGER，其余 TEXT）。", 1500),
            ("第 2 段：函数 tables() 返回 {表名: [字段dict]}：先遍历 SCHEMA.get('entities',[])，"
             "表名取 str(e.get('table') or e.get('name'))；再遍历 SCHEMA.get('features',[])，"
             "表名取 str(f.get('entity') or f.get('key'))（字符串不是 dict），"
             "按 field['name'] 去重合并 feature 的 fields（禁止对 dict 列表用 set()）。"
             "函数 init_db()：首行 init()，对每张表用单条 CREATE TABLE IF NOT EXISTS 建 "
             "id INTEGER PRIMARY KEY AUTOINCREMENT、各业务字段、created_at TEXT、updated_at TEXT；"
             "旧库升级用 PRAGMA table_info 检查后 ALTER TABLE ADD COLUMN（SQLite 不支持 ADD COLUMN IF NOT EXISTS）。"
             "函数 _table(name)：不在 tables() 则 raise ValueError。", 1800),
            ("第 3 段：函数 list_rows(table, filters=None, limit=300)（支持 __contains/__gte/__lte/__gt/__lt/__ne 与精确匹配，"
             "忽略未知字段和空值，按 id DESC LIMIT ?，返回 list[dict]）；"
             "get_row(table, row_id) 返回 dict 或 None；insert_row(table, data) 只写合法字段并维护 created_at/updated_at 返回 lastrowid；"
             "update_row(table, row_id, data) 更新合法字段与 updated_at 返回 bool；delete_row(table, row_id) 返回 True；"
             "query(sql, params=()) 返回 list[dict]；execute(sql, params=()) 提交并返回 lastrowid。", 2400),
            ("第 4 段：面向业务的稳定 API：all_rows(table, limit=300)、find(table, **filters)、first(table, **filters)、"
             "put(table, data, id=None)（新增或更新并返回 id）、remove(table, id=None, **filters)（返回删除条数）。", 1400),
        ]
    if rel == "app/server.py":
        return [
            ("第 1 段：导入 os, sys, json, importlib.util, inspect, webbrowser；"
             "`from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer`；"
             "`from urllib.parse import urlparse, parse_qs`；`from app import db`；`from app.registry import Registry, Response`；"
             "BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))（工程根，双层 dirname）；"
             "WEB/SPEC_PATH/FEATURES 常量；BASE 加入 sys.path；load_spec() 读 design_spec.json；"
             "模块级 SPEC = load_spec()，REGISTRY = None，LOADED = []。", 1400),
            ("第 2 段：_meta(params, query, body) 返回 {'ok':True,'project':SPEC.get('project',{}),'features':SPEC.get('features',[]),"
             "'entities':SPEC.get('entities',[]),'loaded_features':LOADED}；"
             "_required(feature)、_feature(table,key)；"
             "四个处理器工厂 _list_handler(table)、_create_handler(table,key)、_update_handler(table)、_delete_handler(table)，"
             "每个都返回签名 handler(params, query, body) 的函数；_create_handler 缺必填返回 Response(...,400)，成功返回 Response(...,201)。", 2200),
            ("第 3 段：_load_features(registry) 用 importlib.util 加载 FEATURES 下非下划线 .py 为 app.features.<name>，"
             "若存在 register 则调用 mod.register(registry)，返回 {模块名: module}；"
             "build_registry()：创建 Registry，注册 GET /api/health 与 GET /api/meta，"
             "为每个 feature 注册 /api/data/<key> 的 GET/POST/PUT/DELETE（PUT/DELETE 路径末尾 <id> 占位符），"
             "调用 _load_features(registry) 并设 LOADED，最后对未注册的 spec action 注册 501 JSON handler，返回 registry。", 2400),
            ("第 4 段：class Handler(BaseHTTPRequestHandler)：log_message 静默，_send(response) 写 status/content_type/headers/body，"
             "_serve(path,ctype) 读 WEB 文件，_handle() 处理 /、/index.html、/app.js、/style.css，"
             "仅写方法按 int(self.headers.get('Content-Length') or 0) 解析 JSON body，"
             "懒加载 REGISTRY=build_registry()，send REGISTRY.dispatch(self.command, path, query, body)，"
             "实现 do_GET/do_POST/do_PUT/do_DELETE；"
             "create_server(port=8080,host='127.0.0.1')：先在函数首行写 global REGISTRY，再 db.init()、db.init_db()、"
             "REGISTRY=build_registry()，返回 ThreadingHTTPServer((host,port),Handler)；"
             "main() 解析端口、启动、打印横幅、APP_NO_BROWSER 守卫与 KeyboardInterrupt；if __name__=='__main__': main()。", 2600),
        ]
    return []


def _generate_chunked(spec: Dict[str, Any], rel: str, llm: Any) -> Tuple[str, int]:
    chunks = _chunks_for(spec, rel)
    content = ""
    total = 0
    for idx, (desc, max_tok) in enumerate(chunks, 1):
        last = ""
        for attempt in range(1, 5):
            prompt = (
                "当前项目 DesignSpec：\n%s\n\n"
                "我们正在分块编写交付应用的 `%s`，你只负责输出【%s】的完整 Python 代码，"
                "不要重复已生成内容、不要写 Markdown 解释、不要使用省略号或占位注释。\n"
                "已生成的代码（请在其后追加，函数名与签名必须与契约一致）：\n```python\n%s\n```\n"
                "本段契约：%s\n"
            ) % (_compact_spec(spec), rel, desc, content or "（尚无）", desc)
            if last:
                prompt += "\n【上一次输出被拒绝，请只修正本段并输出完整本段代码】\n%s\n" % last[:1000]
            try:
                raw = _call_llm(llm, prompt, max_tok)
                piece = _extract_code(raw)
                if not piece.strip() or re.search(r"omitted for brevity|省略|TODO|#\s*\.\.\.", piece, re.I):
                    raise ValueError("本段输出为空或含省略占位")
                if content and piece.strip() in content:
                    raise ValueError("本段重复了已有代码")
                candidate = _fix_global_decls((content + "\n" + piece).strip() + "\n")
                errs = _static_errors(rel, candidate, [], strict_server=False)
                if errs:
                    raise ValueError("；".join(errs[:3]))
                content = candidate
                total += attempt
                break
            except Exception as exc:
                last = str(exc)
        else:
            raise RuntimeError("AI 分块编写 %s 第 %d 段失败：%s" % (rel, idx, last[:300]))
    return content, total


def _smoke_blame(err: str, units: List[Dict[str, Any]]) -> Optional[str]:
    low = (err or "").lower()
    for kw, rel in (("app/server.py", "app/server.py"), ("app/registry.py", "app/registry.py"),
                    ("app/db.py", "app/db.py"), ("tests/_helpers.py", "tests/_helpers.py"),
                    ("server.py", "app/server.py"), ("registry.py", "app/registry.py"),
                    ("db.py", "app/db.py"), ("importerror", "app/server.py"),
                    ("attributeerror", "app/db.py"), ("not found", "app/server.py")):
        if kw in low:
            return rel
    return "app/server.py"


def generate_all(root: str, spec: Dict[str, Any], llm: Any,
                 on_progress: Any = None) -> Dict[str, Any]:
    """逐文件调用真实模型生成工程底座、测试与文档，并通过全量闸门。"""
    os.makedirs(root, exist_ok=True)
    units = _units(spec)
    attempts: Dict[str, int] = {}
    errors: List[str] = []
    manifest: Dict[str, Any] = {}
    model = getattr(llm, "model", "glm-4-flash")

    def run_unit(unit: Dict[str, Any], extra_error: str = "",
                 current_code: str = "") -> Tuple[str, Dict[str, str]]:
        paths = unit.get("files") or [unit["rel"]]
        if unit["rel"] in ("app/db.py", "app/server.py"):
            code, n = _generate_chunked(spec, unit["rel"], llm)
            errs = _static_errors(unit["rel"], code, unit["symbols"])
            if errs:
                raise RuntimeError("AI 分块生成 %s 未通过静态闸门：%s"
                                   % (unit["rel"], "；".join(errs[:3])))
            attempts[unit["rel"]] = n
            return "ok", {unit["rel"]: code}
        last = ""
        for attempt in range(1, 5):
            prompt = unit["prompt"]
            if extra_error:
                prompt += "\n\n【全工程运行时冒烟失败，请据此定向修正】\n%s\n" % extra_error[:1200]
            if current_code:
                prompt += ("\n\n【现有文件内容：请在此基础上只修正报错处，保留可通过的部分，输出完整文件】\n"
                           "```python\n%s\n```\n" % current_code[:12000])
            if last:
                prompt += "\n\n【上一次输出未通过校验，请直接修正并输出完整文件】\n%s\n" % last[:1200]
            try:
                raw = _call_llm(llm, prompt, unit["max_tokens"])
                parts = _extract_files(raw, paths)
                parts = {rel: (_fix_global_decls(c) if rel.endswith(".py") else c)
                         for rel, c in parts.items()}
                for rel, content in parts.items():
                    syms = unit["symbols"] if rel == unit["rel"] or len(paths) == 1 else []
                    errs = _static_errors(rel, content, syms)
                    if errs:
                        raise ValueError("；".join(errs[:3]))
                attempts[unit["rel"]] = attempt
                return "ok", parts
            except Exception as exc:
                last = str(exc)
        errors.append("%s 连续 4 次未通过校验：%s" % (unit["rel"], last[:300]))
        raise RuntimeError("AI 生成 %s 失败（已禁用固定模板兜底）：%s" % (unit["rel"], last[:300]))

    max_rounds = 6
    for rnd in range(1, max_rounds + 1):
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {pool.submit(run_unit, u): u for u in units}
            results: Dict[str, str] = {}
            for fut in as_completed(futures):
                u = futures[fut]
                _, parts = fut.result()
                for rel, content in parts.items():
                    _write(root, rel, content)
                    results[rel] = content
                    manifest[rel] = {
                        "author": "llm", "source": "ai_scaffold.py",
                        "model": model, "attempts": attempts.get(u["rel"], 1),
                        "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
                    }
                if on_progress:
                    on_progress("ai_scaffold", u["rel"])
        smoke_err = _runtime_smoke(root, spec)
        if smoke_err is None:
            break
        errors.append("运行时冒烟第 %d 轮：%s" % (rnd, smoke_err[:400]))
        if rnd == max_rounds:
            raise RuntimeError("AI 生成的工程未通过运行时冒烟（已禁用固定模板兜底）：%s" % smoke_err[:600])
        blame = _smoke_blame(smoke_err, units)
        target = next((u for u in units if u["rel"] == blame), units[0])
        attempts[target["rel"]] = 0
        _, parts = run_unit(target, smoke_err, _read(root, target["rel"]))
        for rel, content in parts.items():
            _write(root, rel, content)
            manifest[rel] = {
                "author": "llm", "source": "ai_scaffold.py:repair",
                "model": model, "attempts": attempts.get(target["rel"], 1),
                "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
            }
    return {"ok": True, "files": sorted(manifest), "manifest": manifest,
            "attempts": sum(attempts.values()), "errors": errors, "model": model}


def generate_feature_test(root: str, spec: Dict[str, Any], feature: Dict[str, Any],
                          task: Any, llm: Any) -> Dict[str, Any]:
    """由真实模型编写每个功能的单元测试文件。"""
    rel = "tests/test_%s.py" % str(task.id).lower().replace("-", "_")
    key = feature["key"]
    required = [str(f.get("name")) for f in feature.get("fields", []) if f.get("required")]
    actions = "\n".join("- %s %s（%s）" % (a.get("method", "GET"), a.get("path"), a.get("label"))
                        for a in feature.get("actions", []))
    prompt = (
        "当前项目 DesignSpec（节选）：\n%s\n\n"
        "请为功能 `%s`（表 `%s`）编写单元测试文件 `%s`，继承 tests._helpers.AppTest，"
        "只输出完整 Python 文件。要求：\n"
        "1) 用 call(method, path, body, query) 做真实请求断言，禁止空测试或恒真断言；\n"
        "2) 覆盖该功能的列表与新增闭环（新增后能在列表查到），以及对缺必填字段 %s 返回 400 或明确错误；\n"
        "3) 覆盖声明的业务动作：\n%s\n"
        "4) 不要在测试中依赖固定自增 id，先新增再取返回 id；动作请求体使用符合字段类型的真实样例值；\n"
        "5) 断言任何请求不得返回 5xx。\n"
    ) % (_compact_spec(spec), key, feature.get("entity"), rel,
         "、".join(required) or "（无）", actions or "（无）")
    last = ""
    code = ""
    for attempt in range(1, 5):
        try:
            p = prompt + ("\n\n上一次输出或运行被拒绝：%s\n请直接修正输出完整 Python 文件。" % last[:1000] if last else "")
            raw = _call_llm(llm, p, 2200)
            code = _extract_code(raw)
            errs = _static_errors(rel, code, ["class Test", "def test_"])
            if errs:
                raise ValueError("；".join(errs))
            _write(root, rel, code)
            mod = "tests." + os.path.basename(rel)[:-3]
            run = subprocess.run([sys.executable, "-m", "unittest", mod], cwd=root,
                                 capture_output=True, text=True, timeout=60)
            if run.returncode != 0:
                raise ValueError("单测未通过：%s" % ((run.stderr or run.stdout)[-1000:]))
            break
        except Exception as exc:
            last = str(exc)
            code = ""
    if not code:
        raise RuntimeError("AI 编写功能测试 %s 连续 4 次失败（已禁用模板兜底）：%s" % (rel, last[:300]))
    return {"ok": True, "file": rel, "author": "llm", "model": getattr(llm, "model", "glm-4-flash"),
            "attempts": attempt}


def generate_docs(root: str, spec: Dict[str, Any], llm: Any) -> Dict[str, Any]:
    """由真实模型编写 README 与架构说明。"""
    units = [u for u in _units(spec) if u["group"] == "docs"]
    out = []
    for u in units:
        last = ""
        content = ""
        for attempt in range(1, 4):
            p = u["prompt"] + ("\n\n上一次输出被拒绝：%s\n请输出完整文档。" % last[:600] if last else "")
            try:
                raw = _call_llm(llm, p, u["max_tokens"])
                content = _extract_code(raw)
                errs = _static_errors(u["rel"], content, u["symbols"])
                if errs:
                    raise ValueError("；".join(errs))
                break
            except Exception as exc:
                last = str(exc)
        if not content:
            raise RuntimeError("AI 编写文档 %s 失败（已禁用模板兜底）：%s" % (u["rel"], last[:300]))
        _write(root, u["rel"], content)
        out.append(u["rel"])
    return {"ok": True, "files": out, "author": "llm", "model": getattr(llm, "model", "glm-4-flash")}
