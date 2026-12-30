"""self_heal.py — 错误回传 → AI 修真实源码 → 复测通过 → 才进入下一步。

背景：旧的 Error Router 只把失败回退到上游编码节点，编码节点重跑时拿不到
具体报错，仍按同一份规格生成同样的代码，于是反复失败 → 转人工门 / 达到
重试上限而卡住。

本模块把失败当成「给 AI 的反馈」：
  1. 汇总真实失败证据（unittest traceback、静态检查 blocker、stdout 尾部）；
  2. 读取相关源码与需求规则，调用真实 LLM 输出需要覆盖的文件全文；
  3. 校验路径安全（禁止改 tests/ 作弊、禁止改数据/规格）、Python 语法与静态陷阱；
  4. 备份后原子写盘，重新执行 unittest 验证；
  5. 不通过就把新错误继续回传，最多 max_rounds 轮，直到全绿才放行。

所有轮次写入 artifacts/audit/self_heal.jsonl 并广播事件，前端可见修复轨迹。
"""
from __future__ import annotations

import ast
import json
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import config
import test_runner
from artifacts import check_python_code
from failure_fix import _extract_json

LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "artifacts", "audit", "self_heal.jsonl")
BACKUP_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "artifacts", "self_heal", "backups")

ALLOWED_PREFIXES = ("app/", "web/", "main.py", "requirements.txt", "README.md")
FORBIDDEN_PARTS = ("__pycache__", "data/", "artifacts/", ".git", "tests/",
                   "app/registry.py", "app/server.py", "app/db.py")
DEFAULT_MAX_ROUNDS = 8
MAX_FILES_PER_ROUND = 2

SYSTEM_PROMPT = (
    "你是软件工程自动修复引擎。测试或静态检查失败了，你要**直接修改真实源码文件**把错误修好，"
    "不是只给建议。\n"
    "优先只输出一个合法 JSON 对象，不要解释文字，格式：\n"
    '{"root_cause":"一句话根因（引用具体报错）","fix":"一句话修法",'
    '"files":[{"path":"app/features/xxx.py","content":"该文件的完整最新内容"}]}\n'
    "硬性规则：\n"
    "1. 只能修改 app/ 或 web/ 下的业务源码，一次最多给 %d 个文件；content 必须是完整文件内容，不用 diff。"
    "若 JSON 转义困难，可直接按 `=== FILE: <相对路径> ===` 后跟代码块输出每个完整文件，系统同样接受。\n"
    "2. 严禁修改 tests/ 下的任何测试文件来绕过失败，严禁伪造返回值、吞掉异常或用 try/except 掩盖错误。\n"
    "3. 严禁删除路由、放宽必填校验或清空数据来制造「通过」；必须按业务规则真正修好实现。\n"
    "4. Python 文件必须语法正确；feature 模块只用 db.all_rows / db.find / db.first / db.put / db.remove，"
    "禁止 db.query / db.execute。\n"
    "5. 上一轮如果已尝试仍未通过，必须结合新的报错换一种改法，不要重复输出相同内容。\n"
    "6. 遇到 501/动作未实现/路由未注册时，往往不是 handler 逻辑问题，而是 feature 模块缺少 "
    "def register(registry): registry.add('METHOD', '/api/path', handler)；"
    "必须补齐注册并把完整文件输出，不能只改 handler 内部。\n"
    "7. 登录失败（「账号或密码错误」、「账号不存在」、'NoneType' object has no attribute 'get'、POST /api/login 500）时，"
    "绝对禁止对 username 调用 .encode() 或把 bytes 传给 db.first（SQLite 字符串字段按 bytes 查询必然查不到，"
    "会被静态检查直接驳回）；username 必须原样传字符串，只有 password 才 encode 算 sha256；"
    "严禁用 password != '8888' 之类的验证码当密码校验（密码必须比用户表 sha256）；"
    "db.put/db.remove 只接受 id=... 关键字参数，禁止传 user_id 等业务字段；"
    "db.first 的表名必须为本规格已建表；user 为 None 时先 return Response(..., status=401)；"
    "失败响应必须 status>=400 且含 ok=False，成功响应必须 200 且 ok=True。\n"
    "8. 若失败用例名含 frontend / login_state / routing / usability，或报错来自 "
    "tests/test_usability.py，这是**前端契约问题**：只能改 web/index.html、web/style.css、web/app.js，"
    "严禁去改 app/features/*.py 或后端登录逻辑（那不会让前端断言通过）。"
    "按报错逐条补齐：#nav 空容器、id=\"user-status\" / id=\"logout-btn\"、"
    "function updateAuthState( 且至少调用 2 次（登录页登录、快捷动作面板返回 logged_in:true、退出均须同步 #user-status 与 #logout-btn）、sessionStorage、logoutBtn.hidden 与 "
    "logoutBtn.style.display、CSS 的 [hidden]{display:none!important}、#login-form 表单、"
    "href=\"#\" 与「页面不存在」及内部「对标...」设计参考文案清零；web/design_meta.json 标注为基线来源时按基线架构（#app + FEATURES + CRUD + <svg>）验收。"
    "【硬性】AI 前端（design_meta.json 的 ai_generated=true）必须输出 index.html / style.css / app.js 的**完整全文**，"
    "严禁只输出 updateAuthState 等单个函数片段；片段会被前端完整契约与真实 Chrome 验收直接驳回。\n"
    "9. KeyError: 'event_type' / 'role' / 'metric' 或「未知表」说明把别的实体的字段或凭空发明的表"
    "（如 user_login_attempt）用到了当前实体上；只能使用 design_spec.json 中该实体已声明的字段与已建表，"
    "登录失败计数如需记录，须用已建表已有字段或进程内字典，禁止往 user 表写不存在的列，"
    "禁止读取 user['role'] 等不存在的列；错误前先核对下方「相关源码」里的 db.py tables()。\n"
    "10. handler 签名固定为 (params, query, body)，且 query / body / params 在 GET、空载荷等请求下"
    "可能为 None：必须先写 (query or {}) / (body or {}) / (params or {}) 再 .get(...)，"
    "严禁裸写 query.get(...) / body.get(...) / params.get(...)，否则运行时报 "
    "'NoneType' object has no attribute 'get' 直接 500。\n"
    "11. 收到「上一轮原始输出」时，先对照它修正输出格式（合法 JSON 或 === FILE: ... === 完整文件块），"
    "再改代码；不要重复输出同样无法解析的内容。\n"
    "12. 数据层 API 契约（与生成阶段同源，违反必被静态检查驳回）：\n"
    "  · db.first(table, **字段=值) → 一条 dict 或 None；db.find(table, **字段=值) → list[dict]；\n"
    "  · db.all_rows(table) → list[dict]，**只接受一个位置参数 table**，"
    "严禁 db.all_rows(table, where=...) / db.all_rows(table, activity_id=...) 等任何关键字或多余参数；\n"
    "  · db.put(table, data, id=数字) 写记录；db.remove(table, id=数字, **filters) 删记录；\n"
    "  · 需要按字段过滤时，先取回 list 再用 Python 列表推导筛选，"
    "禁止调用 db.query / db.execute / db.list_rows 等运行时底座未暴露的函数；\n"
    "  · 每个 feature 模块必须保留文件顶层的 def register(registry)，"
    "严禁在改写时把它删掉（否则报 name 'register' is not defined，模块加载失败）。\n"
    % MAX_FILES_PER_ROUND
)


def _safe_rel(path: str) -> Optional[str]:
    """把模型给的路径限制在生成工程源码区内，防止越权或改测试作弊。"""
    p = str(path or "").strip().replace("\\", "/").lstrip("/")
    if not p or p.startswith("..") or ".." in p.split("/"):
        return None
    if not any(p == x or p.startswith(x) for x in ALLOWED_PREFIXES):
        return None
    if any(x in p for x in FORBIDDEN_PARTS):
        return None
    if p.endswith((".pyc", ".db", ".json")) and p.startswith("web/"):
        return None
    return p


def _append_log(rec: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - 审计失败不影响修复
        pass


def clear() -> None:
    """新一轮开始时清空自修复轨迹，不显示上一轮修复轮次。"""
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "w", encoding="utf-8") as f:
            f.write("")
    except Exception:  # noqa: BLE001
        pass


def recent(limit: int = 30) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        if not os.path.isfile(LOG_PATH):
            return out
        with open(LOG_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:  # noqa: BLE001
                        continue
        return out[-limit:]
    except Exception:  # noqa: BLE001
        return out


def _evidence_brief(failures: List[Dict[str, Any]], issues: Optional[List[Dict[str, Any]]] = None,
                    stdout: str = "", stderr: str = "") -> Dict[str, Any]:
    fails = []
    for f in (failures or [])[:8]:
        if isinstance(f, dict):
            fails.append({
                "test": str(f.get("test") or ""),
                "node": str(f.get("node") or ""),
                "trace": str(f.get("trace") or f.get("message") or "")[:1800],
            })
        else:
            fails.append({"trace": str(f)[:1800]})
    return {
        "failures": fails,
        "static_issues": [str(i.get("text") or i)[:300]
                          for i in (issues or [])[:8] if i.get("level") == "blocker"],
        "stdout_tail": str(stdout or "")[-1600:],
        "stderr_tail": str(stderr or "")[-800:],
    }


def _spec_brief(spec: Optional[Dict[str, Any]]) -> str:
    if not isinstance(spec, dict):
        return ""
    proj = spec.get("project") or {}
    name = proj.get("name") if isinstance(proj, dict) else str(proj)
    feats = []
    for f in (spec.get("features") or [])[:12]:
        if isinstance(f, dict):
            feats.append({
                "key": f.get("key"), "label": f.get("label"), "entity": f.get("entity"),
                "fields": [x.get("name") for x in (f.get("fields") or []) if isinstance(x, dict)],
                "actions": [{"method": a.get("method"), "path": a.get("path"),
                             "inputs": a.get("inputs")}
                            for a in (f.get("actions") or [])],
                "business_rules": list(f.get("business_rules") or [])[:4],
                "acceptance": list(f.get("acceptance") or [])[:4],
            })
    return json.dumps({"project": name, "features": feats}, ensure_ascii=False)[:5500]


def _action_contract_brief(spec: Optional[Dict[str, Any]]) -> str:
    """把规格冻结后的动作注册契约显式写进修复 prompt（门禁不再让模型猜）。

    Harnessless 式做法：验收门禁的判定依据必须与其所约束的执行方共享同一份规格，
    而不是藏在 Python 校验器里、只以「动作注册不一致」一句话打回。
    """
    actions = []
    for f in ((spec or {}).get("features") or []):
        if not isinstance(f, dict):
            continue
        for a in (f.get("actions") or []):
            if isinstance(a, dict) and a.get("path"):
                actions.append((str(f.get("key") or ""),
                                str(a.get("method") or "GET").upper(), str(a["path"])))
    if not actions:
        return ""
    lines = [
        "动作注册契约（规格冻结，验收门禁按此逐条比对，路径必须逐字一致）：",
        "- 每个 app/features/<feature>.py 必须定义 def register(registry)，并为下列每条动作写 "
        "registry.add('METHOD', 'PATH', handler)；PATH 不得增删路径参数或擅自加 <activity_id> 等占位符。",
        "- handler 签名固定 (params, query, body)，返回 dict 或 Response；"
        "query / body / params 可能为 None，必须先 (query or {}) 再 .get(...)。",
    ]
    for key, method, path in actions:
        lines.append("- %s: registry.add('%s', '%s', <handler>)" % (key, method, path))
    return "\n".join(lines)


def _route_registration_hint(evidence: Dict[str, Any], spec: Optional[Dict[str, Any]]) -> str:
    """把 501/路由未实现错误精准指向「缺少 register(registry) 注册」，避免 AI 反复改 handler。"""
    blob = " ".join(str(f.get("trace") or "") for f in (evidence.get("failures") or []))
    blob += " " + str(evidence.get("stdout_tail") or "")
    if not any(k in blob for k in ("501", "动作未实现", "未实现或状态异常", "404")):
        return ""
    actions = []
    for f in ((spec or {}).get("features") or []):
        if not isinstance(f, dict):
            continue
        for a in (f.get("actions") or []):
            if isinstance(a, dict) and a.get("path"):
                actions.append((f.get("key"), str(a.get("method") or "GET").upper(), a["path"]))
    lines = ["出现未实现/501 动作的报错，优先检查 feature 模块是否实现了 register(registry) 并注册了下面所有动作："]
    for key, method, path in actions:
        lines.append("- %s: registry.add('%s', '%s', <对应handler函数名>)" % (key, method, path))
    lines.append("示例：def register(registry):\n    registry.add('GET', '/api/xxx', handler)\n"
                 "修改后请输出该 feature 模块的完整文件内容（包含现有 handler 与 register）。")
    return "\n".join(lines)


def _referenced_files(root: str, evidence: Dict[str, Any]) -> List[str]:
    """按 traceback 与文件名挑最相关的源码，避免把整个工程塞进 prompt。"""
    blob = " ".join(str(f.get("trace") or "") for f in evidence["failures"])
    blob += " " + evidence["stdout_tail"] + " " + evidence["stderr_tail"]
    hits: List[str] = []
    for m in re.finditer(r'(?:File\s+")?((?:app|tests)/[\w./-]+\.py|main\.py)', blob):
        rel = m.group(1).lstrip("./")
        if rel not in hits and os.path.isfile(os.path.join(root, rel)):
            hits.append(rel)
    # 再补上 app/features 与 tests 的主文件，保证动作注册与用例约定可见
    for folder in ("app/features", "tests"):
        d = os.path.join(root, folder)
        if os.path.isdir(d):
            for fn in sorted(os.listdir(d)):
                if fn.endswith(".py") and not fn.startswith("__"):
                    rel = folder + "/" + fn
                    if rel not in hits:
                        hits.append(rel)
    for base in ("app/server.py", "app/db.py", "app/registry.py", "main.py"):
        if os.path.isfile(os.path.join(root, base)) and base not in hits:
            hits.append(base)
    return hits[:16]


def _enforce_none_arg_safety(code: str) -> str:
    """一次性矫正 AI 生成模块里两类必崩的机械缺陷（确定性规则，如实留痕）。

    1) handler 的 query/body/params 可能为 None，裸 .get() 会 500；
    2) db.first(...) 查不到时返回 None，紧接 .get('field') 会
       AttributeError: 'NoneType' object has no attribute 'get'。
    这两条契约在生成/修复 prompt 里都已显式化，此处只用于矫正已有产物。
    """
    for name in ("query", "body", "params"):
        code = re.sub(r"(?<![\w.])" + name + r"\.get\(", "(%s or {}).get(" % name, code)
    code = re.sub(r"(db\.first\([^()\n]*\))\.get\(", r"(\1 or {}).get(", code)
    for var in set(re.findall(r"(\w+)\s*=\s*db\.first\(", code)):
        code = re.sub(r"(?<![\w.])" + re.escape(var) + r"\.get\(",
                      "(%s or {}).get(" % var, code)
    return code


def _enforce_register_entry_safety(code: str) -> str:
    """清掉 AI 修复常写的「先调用 register 再定义」与顶层残留 registry.add。

    feature 模块由 server._load_features 统一调用 def register(registry)；
    顶层残留 register(registry) 会在定义前执行，报 name 'register' is not defined，
    整个模块加载失败且测试日志只留一行警告，极难定位。
    """
    if "def register(" not in code:
        return code
    out, in_def, def_indent = [], False, 0
    for line in code.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("def register("):
            in_def, def_indent = True, len(line) - len(line.lstrip())
            out.append(line)
            continue
        if in_def:
            indent = len(line) - len(line.lstrip())
            if stripped and indent <= def_indent:
                in_def = False
            else:
                out.append(line)
                continue
        if stripped.startswith("register(") or stripped.startswith("registry.add("):
            continue
        out.append(line)
    return "".join(out)


def _deterministic_pass(root: str) -> List[str]:
    """模型修复前先就地消除 AI 生成代码里的确定性机械缺陷。

    真实教训：登录动作把 db.put 返回的 int 当 dict 下标，分层用例报错只在测试文件里，
    源码按文件名排序 + 字符预算截断后，真正出错的 feature 文件根本没进 prompt，
    弱模型连续 8 轮重复改同一个无关文件直到耗尽轮次、测试任务死锁。
    """
    try:
        import generic_codegen
    except ImportError:
        return []
    d = os.path.join(root, "app", "features")
    if not os.path.isdir(d):
        return []
    try:
        with open(os.path.join(root, "design_spec.json"), encoding="utf-8") as f:
            spec = json.load(f) or {}
    except Exception:  # noqa: BLE001
        spec = {}
    feats = {str(x.get("key")): x for x in (spec.get("features") or [])
             if isinstance(x, dict)}
    patches: List[Tuple[str, str]] = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".py") or fn.startswith("__"):
            continue
        rel = "app/features/" + fn
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
                code = f.read()
            fixed = generic_codegen._enforce_number_field_safety(code, feats.get(fn[:-3], {}))
            fixed = generic_codegen._enforce_put_result_safety(fixed)
            fixed = generic_codegen._enforce_update_row_safety(fixed)
            fixed = generic_codegen._enforce_capacity_release_safety(fixed)
            fixed = generic_codegen._enforce_path_param_safety(fixed)
            fixed = generic_codegen._enforce_password_policy_safety(fixed)
            fixed = generic_codegen._enforce_get_query_safety(fixed)
            fixed = generic_codegen._enforce_isdigit_safety(fixed)
            fixed = generic_codegen._enforce_strptime_safety(fixed)
            fixed = generic_codegen._enforce_get_no_required(fixed)
            fixed = generic_codegen._enforce_int_safety(fixed)
            fixed = generic_codegen._enforce_checkin_cancel_safety(fixed, {})
            fixed = _enforce_none_arg_safety(fixed)
            fixed = _enforce_register_entry_safety(fixed)
            if fixed != code:
                compile(fixed, rel, "exec")
                patches.append((rel, fixed))
        except Exception:  # noqa: BLE001
            continue
    return _apply_patch(root, patches, "deterministic") if patches else []


def _sources(root: str, evidence: Dict[str, Any], max_chars: int = 26000) -> Dict[str, str]:
    out: Dict[str, str] = {}
    total = 0
    for rel in _referenced_files(root, evidence):
        try:
            with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except Exception:  # noqa: BLE001
            continue
        chunk = text[:3200]
        if total + len(chunk) > max_chars and out:
            break
        out[rel] = chunk
        total += len(chunk)
    return out


def _login_patch_errors(content: str) -> Optional[str]:
    """确定性拦截会破坏登录可用性或运行必崩的 AI 改法（避免反复修错）。"""
    try:
        import ast
        tree = ast.parse(content)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "db"):
                if node.func.attr in ("put", "remove"):
                    bad_kw = [k.arg for k in node.keywords if k.arg not in ("id",)]
                    if bad_kw:
                        return ("db.%s 只接受 id=... 关键字参数，禁止传 %s"
                                "（运行时会 TypeError 500）" % (node.func.attr, "、".join(bad_kw)))
                if (node.func.attr == "encode"
                        and isinstance(node.func.value, ast.Name)
                        and "username" in node.func.value.id.lower()):
                    return ("禁止对 username 调用 .encode()：SQLite 字符串字段按 bytes 查询必然查不到，"
                            "会导致正确账号登录失败；请直接把字符串 username 传给 db.first，"
                            "仅 password 计算 sha256 时才 .encode()")
    except Exception:  # noqa: BLE001
        pass
    if re.search(r"password\s*[!=]=\s*['\"]8888['\"]", content):
        return ("禁止把演示验证码 8888 当作密码校验；密码必须与用户表存储的 sha256 哈希比对，"
                "8888 只用于验证码字段（若规格声明了该字段）")
    return None


def _import_patch_errors(root: str, content: str) -> Optional[str]:
    """拦截模型幻觉出不存在的 app 子模块（导入失败会导致整个 feature 注册不上）。"""
    mods = set()
    for m in re.finditer(r"from\s+app\.(\w+)\s+import\s+", content):
        mods.add(m.group(1))
    for m in re.finditer(r"import\s+app\.(\w+)", content):
        mods.add(m.group(1))
    for m in re.finditer(r"from\s+app\s+import\s+([^\n#]+)", content):
        for name in m.group(1).split(","):
            name = name.strip().split(" as ")[0].strip()
            if name and re.fullmatch(r"\w+", name) and name not in ("Response",):
                mods.add(name)
    app_dir = os.path.join(root, "app")
    for mod in mods:
        if os.path.isfile(os.path.join(app_dir, mod + ".py")) or \
           os.path.isfile(os.path.join(app_dir, mod, "__init__.py")):
            continue
        return ("引用了不存在的模块 app.%s：生成工程里没有该文件，import 会直接失败，"
                "导致整个 feature 无法注册、接口被兜底成 CRUD（登录会假成功返回 201）。"
                "请只使用 db / registry / Response 等真实存在的模块，把逻辑写在本文件内。" % mod)
    return None


def _frontend_patch_errors(root: str, ready: List[Tuple[str, str]]) -> Optional[str]:
    """AI 前端防降级闸门：自修复补丁必须是完整文件，且通过 ai_web 全量静态 + 真实 Chrome 验收。

    背景：此前自修复把 AI 输出的 updateAuthState 片段直接覆盖 13KB 的完整 app.js，
    unittest 的文本断言却误判通过，最终交付出「没有登录表单、没有图表、没有业务」的残页。
    现在任何 web/ 补丁都必须先过前端完整契约，失败即拒绝写盘，把真实错误回传给 AI。
    """
    web_patches = {rel: content for rel, content in ready if rel.startswith("web/")}
    if not web_patches:
        return None
    web_dir = os.path.join(root, "web")
    try:
        with open(os.path.join(web_dir, "design_meta.json"), encoding="utf-8") as f:
            meta = json.load(f) or {}
    except Exception:  # noqa: BLE001
        meta = {}
    if not meta.get("ai_generated"):
        return None
    names = ("index.html", "style.css", "app.js")
    files: Dict[str, str] = {}
    for name in names:
        src = web_patches.get("web/" + name)
        if src is None:
            p = os.path.join(web_dir, name)
            try:
                with open(p, encoding="utf-8") as f:
                    src = f.read()
            except OSError:
                src = ""
        files[name] = src
    for rel, content in web_patches.items():
        fname = rel.split("/", 1)[-1]
        if fname not in names:
            continue
        orig_path = os.path.join(web_dir, fname)
        try:
            with open(orig_path, encoding="utf-8") as f:
                original = f.read()
        except OSError:
            original = ""
        if original and len(content) < len(original) * 0.6:
            return ("文件 %s 仅输出了片段（%d 字符，原完整文件 %d 字符）；"
                    "严禁覆盖 AI 亲笔前端，请输出该文件完整全文" % (rel, len(content), len(original)))
    try:
        import ai_web
        spec_path = os.path.join(root, "design_spec.json")
        try:
            with open(spec_path, encoding="utf-8") as f:
                spec = json.load(f) or {}
        except Exception:  # noqa: BLE001
            spec = {}
        errs = list(ai_web._validate(files, spec) or [])
        if not errs:
            errs = list(ai_web._browser_verify(files, spec) or [])
        if errs:
            return "AI 前端完整契约/真实浏览器验收未通过，拒绝覆盖：" + "；".join(errs[:3])
    except ImportError:
        pass
    return None


def _db_api_errors(content: str) -> Optional[str]:
    """把数据层/类型契约变成可回传的精确断言，而不是运行时 500 后让模型猜。"""
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return None  # 语法错误由前面的 compile 分支给出更准确的报错
    # len() 的结果已经是 int，再对同一变量取 len() 必然抛
    # TypeError: object of type 'int' has no len()。小模型常写出这种自相矛盾的一行。
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        len_vars = set()
        for node in ast.walk(fn):
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name) and node.value.func.id == "len"):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        len_vars.add(t.id)
        for node in ast.walk(fn):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "len" and node.args
                    and isinstance(node.args[0], ast.Name) and node.args[0].id in len_vars):
                return ("变量 %s 已是 len(...) 的整数结果，禁止再写 len(%s)；"
                        "请直接删除这行重复取长度的代码" % (node.args[0].id, node.args[0].id))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "db"):
            continue
        fn = node.func.attr
        if fn == "all_rows" and (len(node.args) != 1 or node.keywords):
            return ("db.all_rows(table) 只接受一个位置参数 table，"
                    "禁止传 where=/字段名= 等关键字或多余参数；"
                    "请取回 list 后用 Python 列表推导过滤")
        if fn in ("query", "execute", "list_rows", "raw"):
            return ("禁止调用 db.%s(...)：运行时底座未暴露该接口，"
                    "只能用 db.first / db.find / db.all_rows / db.put / db.remove" % fn)
    return None


def _validate_patch(root: str, files: List[Any]) -> Tuple[List[Tuple[str, str]], Optional[str]]:
    """校验模型输出的文件列表，返回 [(rel, content)] 或错误说明。"""
    if not isinstance(files, list) or not files:
        return [], "模型未返回可写入的文件列表（files 为空）"
    ready: List[Tuple[str, str]] = []
    seen = set()
    for item in files[:MAX_FILES_PER_ROUND]:
        if not isinstance(item, dict):
            continue
        rel = _safe_rel(item.get("path"))
        if not rel:
            return [], "不允许修改路径：%s（仅允许 app/ 与 web/ 业务源码，禁止 tests/ 与数据文件）" % item.get("path")
        if rel in seen:
            continue
        seen.add(rel)
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            return [], "文件 %s 内容为空" % rel
        if rel.endswith(".py"):
            try:
                compile(content, rel, "exec")
            except SyntaxError as e:
                return [], "文件 %s 语法错误：%s（第 %s 行）" % (rel, e.msg, e.lineno)
            chk = check_python_code(content)
            bad = [i for i in (chk.get("issues") or []) if i.get("level") == "blocker"]
            if bad:
                return [], "文件 %s 静态检查未通过：%s" % (rel, bad[0].get("text", "")[:220])
            login_err = _login_patch_errors(content)
            if login_err:
                return [], "文件 %s 确定性运行/登录检查未通过：%s" % (rel, login_err)
            db_err = _db_api_errors(content)
            if db_err:
                return [], "文件 %s 数据层 API 契约检查未通过：%s" % (rel, db_err)
            spec_path = os.path.join(root, "design_spec.json")
            if os.path.isfile(spec_path):
                try:
                    import generic_codegen
                    spec = json.load(open(spec_path, encoding="utf-8"))
                    field_errs = generic_codegen.schema_field_errors(content, spec)
                    if field_errs:
                        return [], "文件 %s 数据层字段检查未通过：%s" % (rel, field_errs[0])
                    if rel.startswith("app/features/"):
                        feat_key = os.path.basename(rel)[:-3]
                        feature = next((x for x in (spec.get("features") or [])
                                        if str(x.get("key")) == feat_key), None)
                        if feature:
                            use_errs = generic_codegen._usability_errors(content, spec, feature)
                            if use_errs:
                                return [], "文件 %s 应用可用性检查未通过：%s" % (rel, use_errs[0])
                            con_errs = generic_codegen._contract_errors(content, feature)
                            if con_errs:
                                return [], "文件 %s 动作契约检查未通过：%s" % (rel, con_errs[0])
                except Exception:  # noqa: BLE001
                    pass
            import_err = _import_patch_errors(root, content)
            if import_err:
                return [], "文件 %s 导入检查未通过：%s" % (rel, import_err)
        ready.append((rel, content))
    if not ready:
        return [], "模型输出中没有有效文件"
    fe_err = _frontend_patch_errors(root, ready)
    if fe_err:
        return [], fe_err
    return ready, None


def _apply_patch(root: str, files: List[Tuple[str, str]], tag: str) -> List[str]:
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + str(os.getpid())
    changed: List[str] = []
    for rel, content in files:
        dest = os.path.join(root, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.isfile(dest):
            bak_dir = os.path.join(BACKUP_ROOT, stamp, tag)
            os.makedirs(bak_dir, exist_ok=True)
            try:
                with open(dest, encoding="utf-8", errors="replace") as f:
                    original = f.read()
                with open(os.path.join(bak_dir, rel.replace("/", "__")), "w", encoding="utf-8") as f:
                    f.write(original)
            except Exception:  # noqa: BLE001
                pass
        tmp = dest + ".heal.tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp, dest)
        changed.append(rel)
    return changed


def _ask_llm(evidence: Dict[str, Any], sources: Dict[str, str], spec: Dict[str, Any],
             history: List[Dict[str, Any]]) -> Dict[str, Any]:
    llm = config.get_llm() if hasattr(config, "get_llm") else None
    if llm is None:
        from llm import get_llm
        llm = get_llm()
    hint = _route_registration_hint(evidence, spec)
    contract = _action_contract_brief(spec)
    blocks = [
        "项目需求与验收口径：\n" + (_spec_brief(spec) or "（无规格）"),
        "真实失败证据：\n" + json.dumps(evidence, ensure_ascii=False)[:9000],
    ]
    if contract:
        blocks.append("验收门禁所依据的显式契约（必读）：\n" + contract)
    if hint:
        blocks.append("路由注册修复提示（必读）：\n" + hint)
    blocks += [
        "现有源码（只读参考，请给出修改后的完整文件）：\n" + json.dumps(sources, ensure_ascii=False)[:14000],
    ]
    if history:
        tail = history[-3:]
        blocks.append("前几轮修复与复测结果（不要重复无效改法）：\n"
                      + json.dumps([{
                          "round": h.get("round"), "root_cause": h.get("root_cause"),
                          "fix": h.get("fix"), "files": h.get("files"),
                          "patch_error": h.get("patch_error"),
                          "verify": h.get("verify"),
                          "remaining_failures": h.get("remaining_failures"),
                          "上一轮原始输出": h.get("raw_excerpt"),
                      } for h in tail], ensure_ascii=False)[:6000])
    raw = llm.generate_text("\n\n".join(blocks), system=SYSTEM_PROMPT, max_tokens=8000) or ""
    obj = _extract_json(raw)
    if isinstance(obj, dict):
        return obj
    # 模型经常在长文件 JSON 字符串里漏转义换行/引号而输出非合法 JSON。
    # 允许它改用「=== FILE: <path> === + 代码块」输出完整文件，并走同一套 _validate_patch 闸门。
    fallback = _extract_files_fallback(raw)
    if fallback is not None:
        return fallback
    return {"_raw": raw[:600], "_parse_failed": True}


def _extract_files_fallback(raw: str) -> Optional[Dict[str, Any]]:
    """从完整文件块格式中解析修复补丁，仍须经过 _validate_patch 严格校验。"""
    pat = re.compile(
        r"===\s*FILE:\s*([A-Za-z0-9_./-]+)\s*===\s*```[A-Za-z0-9_-]*\s*\n([\s\S]*?)```",
        re.M,
    )
    files = []
    for m in pat.finditer(raw or ""):
        rel, content = m.group(1).strip().lstrip("./"), m.group(2).rstrip() + "\n"
        if _safe_rel(rel) and content.strip():
            files.append({"path": rel, "content": content})
    if files:
        return {"root_cause": "按真实失败证据修正源码", "fix": "完整重写相关文件", "files": files}
    m = re.search(r"(app/features/[A-Za-z0-9_]+\.py|web/[A-Za-z0-9_./-]+)", raw or "")
    cb = re.search(r"```(?:python|javascript|js|css|html)?\s*\n([\s\S]*?)```", raw or "")
    if m and cb and cb.group(1).strip():
        return {"root_cause": "按真实失败证据修正源码", "fix": "完整修正目标文件",
                "files": [{"path": m.group(1), "content": cb.group(1).rstrip() + "\n"}]}
    return None


def heal(root: str, spec: Optional[Dict[str, Any]], *,
         failures: Optional[List[Dict[str, Any]]] = None,
         issues: Optional[List[Dict[str, Any]]] = None,
         stdout: str = "", stderr: str = "",
         scope: str = "all", max_rounds: int = DEFAULT_MAX_ROUNDS,
         tag: str = "test", on_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
         log_dir: Optional[str] = None,
         verify_fn: Optional[Callable[[str, str], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """自动把失败修到 unittest 全绿；返回 {ok, rounds, attempts, result}。"""
    root = os.path.abspath(root)
    t0 = time.time()
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + tag
    evidence = _evidence_brief(failures, issues, stdout, stderr)
    history: List[Dict[str, Any]] = []
    result: Dict[str, Any] = {"ok": False, "total": 0, "passed": 0, "failed": 0,
                              "failures": list(failures or [])}

    def emit(name: str, payload: Dict[str, Any]) -> None:
        if on_event:
            try:
                on_event(name, payload)
            except Exception:  # noqa: BLE001
                pass

    if config.real_enabled():
        emit("self_heal_start", {"tag": tag, "scope": scope, "max_rounds": max_rounds,
                                 "failures": len(evidence["failures"]),
                                 "static_issues": len(evidence["static_issues"])})
        # 先用确定性规则修掉机械缺陷，再跑一遍真实测试：能全绿就直接收敛，
        # 不把 8 轮模型预算浪费在「模型看不到出错文件」的死循环上。
        deterministic = _deterministic_pass(root)
        if deterministic:
            result = (verify_fn(root, scope) if verify_fn else
                      test_runner.run_tests(root, scope, log_dir=log_dir))
            evidence = _evidence_brief(result.get("failures"), None,
                                       result.get("stdout", ""), result.get("stderr", ""))
            if result.get("ok"):
                rec = {"ok": True, "run_id": run_id, "tag": tag, "scope": scope,
                       "rounds": 0, "attempts": [{"round": 0, "root_cause": "确定性规则预修复",
                                                   "fix": "就地矫正 AI 生成代码的机械缺陷",
                                                   "files": deterministic,
                                                   "verify": {"ok": True,
                                                              "passed": result.get("passed", 0),
                                                              "total": result.get("total", 0),
                                                              "failed": 0}}],
                       "result": {"ok": True, "passed": result.get("passed", 0),
                                  "total": result.get("total", 0), "failed": 0},
                       "model": "deterministic", "elapsed_ms": int((time.time() - t0) * 1000),
                       "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                _append_log(rec)
                emit("self_heal_success", {"tag": tag, "scope": scope, "rounds": 0,
                                           "files": deterministic,
                                           "verify": rec["result"]})
                return {**rec, "verify_result": result}
        for rnd in range(1, max_rounds + 1):
            sources = _sources(root, evidence)
            try:
                obj = _ask_llm(evidence, sources, spec or {}, history)
            except Exception as e:  # noqa: BLE001
                obj = {"_error": "%s: %s" % (type(e).__name__, e)}
            root_cause = str(obj.get("root_cause") or "")[:500]
            fix = str(obj.get("fix") or "")[:800]
            patch_err = obj.get("_error") or (
                "模型输出不是合法 JSON" if obj.get("_parse_failed") else None)
            files, patch_err2 = _validate_patch(root, obj.get("files"))
            patch_err = patch_err or patch_err2
            changed: List[str] = []
            if not patch_err:
                changed = _apply_patch(root, files, "round%d" % rnd)
                result = (verify_fn(root, scope) if verify_fn else
                          test_runner.run_tests(root, scope, log_dir=log_dir))
                evidence = _evidence_brief(result.get("failures"), None,
                                           result.get("stdout", ""), result.get("stderr", ""))
            attempt = {
                "round": rnd, "root_cause": root_cause, "fix": fix,
                "files": changed, "patch_error": str(patch_err)[:600] if patch_err else None,
                # 保留真实工具轨迹：解析失败时把模型上一轮原样输出回传，
                # 避免连续多轮「模型输出不是合法 JSON」却看不到自己写了什么。
                "raw_excerpt": str(obj.get("_raw") or "")[:1200],
                "verify": {"ok": bool(result.get("ok")), "passed": result.get("passed", 0),
                           "total": result.get("total", 0), "failed": result.get("failed", 0)},
                "remaining_failures": [str(f.get("test") or f.get("trace") or "")[:160]
                                       for f in evidence["failures"][:3]],
                "elapsed_ms": 0,
            }
            history.append(attempt)
            emit("self_heal_attempt", {"tag": tag, "scope": scope, **attempt})
            if not patch_err and result.get("ok"):
                rec = {"ok": True, "run_id": run_id, "tag": tag, "scope": scope,
                       "rounds": rnd, "attempts": history, "result": attempt["verify"],
                       "model": config.model(), "elapsed_ms": int((time.time() - t0) * 1000),
                       "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                _append_log(rec)
                emit("self_heal_success", {"tag": tag, "scope": scope, "rounds": rnd,
                                           "files": changed, "verify": attempt["verify"]})
                return {**rec, "verify_result": result}
            # 若校验失败，把错误直接作为下一轮首要证据，逼模型修正输出
            if patch_err:
                evidence["static_issues"] = [str(patch_err)] + evidence["static_issues"][:4]

    rec = {"ok": False, "run_id": run_id, "tag": tag, "scope": scope,
           "rounds": len(history), "attempts": history,
           "last_failures": evidence["failures"][:5],
           "reason": ("未配置真实 LLM，无法执行 AI 自修复" if not config.real_enabled()
                      else "已连续 %d 轮 AI 修复仍未通过测试" % len(history)),
           "model": config.model(), "elapsed_ms": int((time.time() - t0) * 1000),
           "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    _append_log(rec)
    emit("self_heal_exhausted", {"tag": tag, "scope": scope, "rounds": len(history),
                                 "reason": rec["reason"], "last_failures": rec["last_failures"]})
    return {**rec, "verify_result": result}
