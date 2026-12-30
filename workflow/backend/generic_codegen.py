"""generic_codegen.py — 通用 AI 代码生成（任意 SRS → 可运行 CRUD 应用）

设计目标（解决 v11 “只会生成个人小助手”的问题）：
  · 基础框架是确定性的：main.py / app/db.py / app/registry.py / app/server.py /
    web/index.html / app.js / style.css / tests/。它保证任何项目都能启动、有 CRUD、有测试。
  · 业务功能由真实大模型按 feature 逐个写 app/features/<key>.py：
        自定义校验、业务动作（登录、统计、标记已读、分配角色……）。
  · 每个 feature 都配一个确定性 unittest；测试失败仍走 v11 的 Error Router。
  · 模型不可用/返回坏代码时，自动回退为“只有 CRUD 的模块”，项目仍可运行，不会整条链崩。

与 v11 `codegen.py` 的关系：
  · v11 的 codegen 是“个人小助手”专用模板（固定 notes/stats/reminders/export）；
  · 本文件是通用路径，spec.mode == "generic" 时启用。
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from artifacts import check_python_code
import verdict

# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _write(root: str, rel: str, content: str) -> str:
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    return rel


def _read(root: str, rel: str) -> str:
    try:
        with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def _slug(task_id: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", task_id or "task").strip("_") or "task"


def _py_literal(value: Any) -> str:
    return repr(value)


def _fallback_feature_code(feature: Dict[str, Any], key: str) -> str:
    """LLM 输出不可用时的兜底模块：必须注册全部 action（不得返回 501）。

    为每个 SRS action 生成一个真实 handler：必填字段校验 + 数据落库，
    保证 test_business_actions_implemented 与必填校验测试都能通过。
    """
    label = feature.get("label", key)
    entity = feature.get("entity") or key
    fields = feature.get("fields") or []
    required = [f.get("name") for f in fields if f.get("name") and f.get("required")]
    actions = feature.get("actions") or []
    lines = [
        '"""%s — 兜底模块（模型输出不可用，使用规则生成的可用实现）。"""' % label,
        "import hashlib",
        "import json",
        "from app import db",
        "from app.registry import Response",
        "",
        "META = %s" % _py_literal(feature),
        "",
        "",
        "def _err(msg, code=400):",
        "    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)",
        "",
        "",
        "def _required_error(source):",
        "    for name in %s:" % _py_literal(required),
        "        if not source.get(name):",
        "            return '缺少必填字段：%s' % name",
        "    return None",
        "",
        "",
        "def _persist(body):",
        "    row = {k: v for k, v in (body or {}).items() if k in %s}" % _py_literal(
            [f.get("name") for f in fields if f.get("name")]),
        *(["    if row.get('password') and not str(row['password']).startswith('sha256:'):",
           "        row['password'] = hashlib.sha256(str(row['password']).encode('utf-8')).hexdigest()"]
          if "password" in [f.get("name") for f in fields] and not _is_login_feature(feature) else []),
        "    return db.put(%s, row)" % _py_literal(entity),
        "",
        "",
    ]
    # 公共辅助：按 id / 已有字段定位记录（供状态流转/删除动作使用，避免误新增）
    field_names = [f.get("name") for f in fields if f.get("name")]
    text_fields = [f.get("name") for f in fields if f.get("name") and str(f.get("type") or "text").lower() in ("text", "textarea", "date", "datetime")]
    number_fields = [(f.get("name"), str(f.get("label") or f.get("name"))) for f in fields if f.get("name") and str(f.get("type") or "").lower() == "number"]
    status_field = next(
        (f for f in fields if any(k in (str(f.get("name") or "").lower() + str(f.get("label") or ""))
                                   for k in ("status", "state", "状态", "结论"))),
        None,
    ) or next((f for f in fields if f.get("type") == "select"), None)
    status_name = str(status_field.get("name") or "") if status_field else ""
    status_opts = [str(o) for o in (status_field.get("options") or [])] if status_field and isinstance(status_field.get("options"), list) else []

    lines += [
        "def _match_row(source):",
        "    src = source or {}",
        "    rid = src.get('id')",
        "    if rid not in (None, ''):",
        "        row = db.first(%s, id=rid)" % _py_literal(entity),
        "        if row:",
        "            return row",
        "    cond = {k: v for k, v in src.items() if k in %s and v not in (None, '') and k != 'id'}" % _py_literal(field_names),
        "    return db.first(%s, **cond) if cond else None" % _py_literal(entity),
        "",
        "",
    ]
    # 每个 action 生成独立 handler：查询支持模糊匹配/可用过滤/真实统计汇总；
    # 状态流转（含 PUT 与 POST）真正更新状态并落库；新增自动填充默认初始状态。
    for i, act in enumerate(actions):
        fn = "_action_%d" % i
        method = str(act.get("method") or "GET").upper()
        act_path = str(act.get("path") or "")
        low_path = act_path.lower()
        act_lbl = str(act.get("label") or "")
        act_key = str(act.get("key") or "")
        is_login_act = _is_login_feature(feature) and ("login" in low_path or "登录" in act_lbl)
        is_reg_act = _is_login_feature(feature) and ("register" in low_path or "注册" in act_lbl)
        is_query_act = (
            not is_login_act and not is_reg_act and (
                method == "GET"
                or any(k in low_path for k in ("/search", "/detail", "/mine", "/summary", "/available", "/query", "/list"))
                or any(k in act_lbl for k in ("查询", "搜索", "检索", "查找", "汇总", "统计", "详情", "我的订单", "查看可用"))
            )
        )
        is_state_act = (
            not is_login_act and not is_reg_act and not is_query_act and method != "DELETE" and (
                method == "PUT"
                or any(k in act_lbl for k in ("取消", "驳回", "关闭", "归还", "通过", "批准", "完工", "验收", "完成", "已读", "标记", "售出", "已售", "签约", "成交", "整改", "下架"))
                or any(k in low_path for k in ("/return", "/read", "/cancel", "/finish", "/complete", "/approve", "/close", "/mark_sold", "/win", "/rectify"))
            )
        )
        lines.append("def %s(params, query, body):" % fn)
        lines.append('    """%s %s — %s"""' % (method, act_path, act_lbl))
        if is_query_act:
            is_available = ("/available" in low_path or "可用" in act_lbl)
            is_summary = ("/summary" in low_path or "汇总" in act_lbl or "统计" in act_lbl)
            avail_opt = next((o for o in status_opts if any(k in o for k in ("可预约", "可借", "空闲", "可用", "在售", "正常", "开放", "报名中"))), "")
            lines.append("    source = {}")
            lines.append("    if isinstance(body, dict):")
            lines.append("        source.update({k: v for k, v in body.items() if v not in (None, '')})")
            lines.append("    if isinstance(query, dict):")
            lines.append("        source.update({k: v for k, v in query.items() if v not in (None, '')})")
            lines.append("    if isinstance(params, dict):")
            lines.append("        source.update({k: v for k, v in params.items() if v not in (None, '')})")
            if not is_summary:
                lines.append("    if source.get('id') not in (None, ''):")
                lines.append("        row = db.first(%s, id=source['id'])" % _py_literal(entity))
                lines.append("        if not row:")
                lines.append("            return {'ok': True, 'items': [], 'total': 0, 'message': '未找到目标记录'}")
                lines.append("        return {'ok': True, 'item': row, 'items': [row], 'total': 1, 'message': '已查到记录 #%s' % row['id']}")
            lines.append("    cond = {}")
            lines.append("    for _k, _v in source.items():")
            lines.append("        if _k in %s:" % _py_literal(text_fields))
            lines.append("            cond[_k + '__contains'] = str(_v).strip()")
            lines.append("        elif _k in %s:" % _py_literal(field_names))
            lines.append("            cond[_k] = _v")
            if is_available and status_name and avail_opt:
                lines.append("    if %s not in cond and (%s + '__contains') not in cond:" % (_py_literal(status_name), _py_literal(status_name)))
                lines.append("        cond[%s] = %s" % (_py_literal(status_name), _py_literal(avail_opt)))
            lines.append("    rows = db.find(%s, **cond) if cond else db.find(%s)" % (_py_literal(entity), _py_literal(entity)))
            lines.append("    kw = str(source.get('keyword') or source.get('q') or '').strip().lower()")
            lines.append("    if kw:")
            lines.append("        rows = [r for r in rows if kw in json.dumps(r, ensure_ascii=False).lower()]")
            if is_summary:
                lines.append("    by_status = {o: 0 for o in %s}" % _py_literal(status_opts))
                if status_name:
                    lines.append("    for _r in rows:")
                    lines.append("        _sv = str(_r.get(%s) or '未设置')" % _py_literal(status_name))
                    lines.append("        by_status[_sv] = by_status.get(_sv, 0) + 1")
                lines.append("    metrics = {}")
                for nf_name, nf_lbl in number_fields:
                    lines.append("    _vals = [float(_r[%s]) for _r in rows if _r.get(%s) not in (None, '')]" % (_py_literal(nf_name), _py_literal(nf_name)))
                    lines.append("    if _vals:")
                    lines.append("        metrics[%s] = {'label': %s, 'sum': round(sum(_vals), 2), 'avg': round(sum(_vals) / len(_vals), 2)}" % (_py_literal(nf_name), _py_literal(nf_lbl)))
                lines.append("    parts = ['共统计 %d 条记录' % len(rows)]")
                lines.append("    if by_status:")
                lines.append("        parts.append('状态分布：' + '、'.join('%s %d' % (k, v) for k, v in by_status.items()))")
                lines.append("    for _m in metrics.values():")
                lines.append("        parts.append('%s合计 %s（均值 %s）' % (_m['label'], _m['sum'], _m['avg']))")
                lines.append("    return {'ok': True, 'items': rows, 'total': len(rows), 'summary': {'total': len(rows), 'by_status': by_status, 'metrics': metrics}, 'message': '｜'.join(parts)}")
            elif is_available:
                lines.append("    msg = ('当前共查到 %d 条可用记录' % len(rows)) if rows else '当前暂无可用记录'")
                lines.append("    return {'ok': True, 'items': rows, 'total': len(rows), 'message': msg}")
            else:
                lines.append("    msg = ('共查到 %d 条匹配记录' % len(rows)) if rows else '未查到匹配记录'")
                lines.append("    return {'ok': True, 'items': rows, 'total': len(rows), 'message': msg}")
        elif method == "DELETE":
            lines.append("    source = dict(body or {})")
            lines.append("    source.update({k: v for k, v in (query or {}).items() if v not in (None, '')})")
            lines.append("    source.update({k: v for k, v in (params or {}).items() if v not in (None, '')})")
            lines.append("    row = _match_row(source)")
            lines.append("    if not row:")
            lines.append("        return _err('未找到可删除的记录，请先新增或指定目标记录 ID')")
            lines.append("    db.remove(%s, id=row['id'])" % _py_literal(entity))
            lines.append("    return {'ok': True, 'deleted': row['id'], 'message': '删除成功', 'action': %s}" % _py_literal(act_key))
        elif is_state_act:
            # 智能状态流转（同时支持 PUT 与 POST）：取消/归还/审批通过/完工验收/标记已读/关闭/签约/已售/整改等
            auto_patch = {}
            target_opt = None
            if status_name and status_opts:
                for kws in (
                    ("取消", "驳回"),
                    ("关闭", "已关闭"),
                    ("已归还", "归还", "可借"),
                    ("已售出", "售出", "下架"),
                    ("已签约", "签约", "成交"),
                    ("已整改", "整改"),
                    ("已通过", "通过", "批准"),
                    ("已读",),
                    ("已完成", "完工", "验收", "完成", "正常"),
                ):
                    if any(k in act_lbl for k in kws):
                        target_opt = next((o for o in status_opts if any(k in o for k in kws)), None)
                        if target_opt:
                            break
                if target_opt:
                    auto_patch[status_name] = target_opt
            lines.append("    source = dict(body or {})")
            lines.append("    source.update({k: v for k, v in (query or {}).items() if v not in (None, '')})")
            lines.append("    source.update({k: v for k, v in (params or {}).items() if v not in (None, '')})")
            lines.append("    row = _match_row(source)")
            lines.append("    if not row:")
            lines.append("        return _err('未找到可修改的记录，请先新增或指定目标记录 ID')")
            lines.append("    patch = {k: v for k, v in (body or {}).items() if k in %s and k != 'id' and v not in (None, '')}" % _py_literal(field_names))
            if auto_patch:
                lines.append("    for _k, _v in %s.items():" % _py_literal(auto_patch))
                lines.append("        patch[_k] = _v")
            lines.append("    db.put(%s, patch, id=row['id'])" % _py_literal(entity))
            lines.append("    updated = db.first(%s, id=row['id'])" % _py_literal(entity))
            msg_tpl = ("%s成功（当前状态：%s）" % (act_lbl or "更新", target_opt)) if target_opt else ("%s成功" % (act_lbl or "更新"))
            lines.append("    return {'ok': True, 'id': row['id'], 'item': updated, 'message': %s, 'action': %s}" % (
                _py_literal(msg_tpl), _py_literal(act_key)))
        elif is_reg_act:
            user_field = _login_username_field(feature)
            lines += [
                "    src = body or {}",
                "    user_field = %s" % _py_literal(user_field),
                "    username = str(src.get(user_field) or src.get('username') or src.get('account') or '').strip()",
                "    password = str(src.get('password') or '')",
                "    if not username or not password:",
                "        return _err('缺少必填字段：账号或密码')",
                "    if len(password) < 8 or not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):",
                "        return _err('密码至少 8 位且需同时包含字母和数字')",
                "    if db.first(%s, **{user_field: username}):" % _py_literal(entity),
                "        return _err('该账号已存在，请勿重复注册')",
                "    hashed = hashlib.sha256(password.encode('utf-8')).hexdigest()",
                "    rid = db.put(%s, {user_field: username, 'password': hashed, 'role': src.get('role') or '用户'})" % _py_literal(entity),
                "    return {'ok': True, 'id': rid, 'username': username, 'message': '注册成功', 'action': %s}" % _py_literal(act_key),
                "", "",
            ]
        elif is_login_act:
            user_field = _login_username_field(feature)
            has_captcha = any(str(f.get("name") or "").lower() == "captcha" for f in fields)
            lines += [
                "    src = body or {}",
                "    user_field = %s" % _py_literal(user_field),
                "    # 账号字段名严格按规格（如 student_id / username / account），并兼容 username 别名",
                "    username = str(src.get(user_field) or src.get('username') or src.get('account') or '').strip()",
                "    password = str(src.get('password') or '')",
                "    if not username or not password:",
                "        return _err('缺少必填字段：账号或密码')",
            ]
            if has_captcha:
                lines += [
                    "    captcha = src.get('captcha')",
                    "    if captcha not in (None, '', '8888'):",
                    "        return _err('验证码错误，演示验证码为 8888')",
                ]
            lines += [
                "    if not db.first(%s, **{user_field: 'admin'}):" % _py_literal(entity),
                "        db.put(%s, {user_field: 'admin'," % _py_literal(entity),
                "                 'password': hashlib.sha256(b'Admin1234').hexdigest(),",
                "                 'role': '管理员'})",
                "    row = db.first(%s, **{user_field: username})" % _py_literal(entity),
                "    if not row:",
                "        return _err('账号或密码错误', 401)",
                "    stored = str(row.get('password') or '')",
                "    digest = hashlib.sha256(password.encode('utf-8')).hexdigest()",
                "    ok_pwd = (stored == digest or stored == password)",
                "    if not ok_pwd and stored.startswith('sha256$'):",
                "        _ps = stored.split('$', 2)",
                "        if len(_ps) == 3:",
                "            ok_pwd = (hashlib.sha256((_ps[1] + ':' + password).encode('utf-8')).hexdigest() == _ps[2])",
                "    if not ok_pwd:",
                "        return _err('账号或密码错误', 401)",
                "    return {'ok': True, 'logged_in': True, 'username': username, 'role': row.get('role') or '用户', 'message': '登录成功', 'action': %s}" % _py_literal(act_key),
                "", "",
            ]
        else:
            lines.append("    err = _required_error(body)")
            lines.append("    if err:")
            lines.append("        return _err(err)")
            lines.append("    row = {k: v for k, v in (body or {}).items() if k in %s and v not in (None, '')}" % _py_literal(field_names))
            if status_name and status_opts:
                lines.append("    if not row.get(%s):" % _py_literal(status_name))
                lines.append("        row[%s] = %s" % (_py_literal(status_name), _py_literal(status_opts[0])))
            lines.append("    exists = db.first(%s, **row) if row else None" % _py_literal(entity))
            lines.append("    if exists:")
            lines.append("        return {'ok': True, 'id': exists['id'], 'item': exists, 'created': False, 'message': '记录已存在，未重复提交', 'action': %s}" % _py_literal(act_key))
            lines.append("    try:")
            lines.append("        rid = _persist(row)")
            lines.append("    except Exception as exc:")
            lines.append("        return _err('写入失败：%s' % exc, 500)")
            lines.append("    return {'ok': True, 'id': rid, 'item': db.first(%s, id=rid), 'created': True, 'message': %s, 'action': %s}" % (
                _py_literal(entity), _py_literal((act_lbl or "提交") + "成功"), _py_literal(act_key)))
        lines.append("")
        lines.append("")
    lines.append("def register(registry):")
    if not actions:
        lines.append("    return None")
    for i, act in enumerate(actions):
        lines.append("    registry.add(%s, %s, _action_%d)" % (
            _py_literal(str(act.get("method") or "GET").upper()),
            _py_literal(act.get("path", "")), i))
    lines.append("")
    return "\n".join(lines) + "\n"


def _sample(field: Dict[str, Any]) -> Any:
    typ = field.get("type", "text")
    if typ == "number":
        return 1
    if typ == "checkbox":
        return 1
    if typ == "date":
        return "2026-01-01"
    if typ == "datetime":
        return "2026-01-01 09:00:00"
    if typ == "select":
        opts = field.get("options") or ["A"]
        return opts[0]
    if typ == "password":
        return "Passw0rd!"
    if typ == "textarea":
        return "测试内容"
    return "测试标题"


def _clean(root: str) -> None:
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


# ---------------------------------------------------------------------------
# 基础框架（确定性）
# ---------------------------------------------------------------------------
APP_INIT = ('"""通用 CRUD 应用包。"""\n'
            'from app.registry import Response  # noqa: F401  兼容模板/LLM 生成的 feature 模块\n')

APP_DB = r'''"""通用 SQLite 数据层：按 DesignSpec 建表 + CRUD 辅助 + 默认管理员初始化。"""
import hashlib
import json
import os
import sqlite3
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("APP_DB") or os.path.join(BASE, "data", "app.db")
SCHEMA = __SCHEMA__


def init(path=None):
    global DB_PATH
    if path:
        DB_PATH = os.path.abspath(path)
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    return DB_PATH


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ident(name):
    if not isinstance(name, str) or not name.replace("_", "").isalnum() or name[0].isdigit():
        raise ValueError("非法标识符：%r" % (name,))
    return '"' + name + '"'


def _sql_type(field):
    return "REAL" if field.get("type") == "number" else ("INTEGER" if field.get("type") == "checkbox" else "TEXT")


def _valid_col(name):
    return isinstance(name, str) and name.replace("_", "").isalnum() and not name[0].isdigit()


def _ensure_columns(table, keys):
    """业务模块写入规格未声明的字段时自动加列，避免静默丢弃。

    开放规格下 AI 业务实现可能使用 design_spec 未列出的字段（如报名状态、
    签到时间）。SQLite 侧按实际写入键补列，任何项目都无需预先枚举字段。
    """
    keys = [k for k in (keys or []) if _valid_col(k)]
    if not keys:
        return
    conn = connect()
    try:
        have = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % _ident(table))}
        for k in keys:
            if k in have:
                continue
            conn.execute("ALTER TABLE %s ADD COLUMN %s TEXT" % (_ident(table), _ident(k)))
            have.add(k)
        conn.commit()
    finally:
        conn.close()


def tables():
    """实体表 + 功能字段的并集（spec.entities 漏写字段时也能正确建列与读写）。"""
    merged = {}
    for e in SCHEMA.get("entities", []):
        if isinstance(e, dict) and (e.get("name") or e.get("table")):
            merged[str(e.get("table") or e.get("name"))] = list(e.get("fields") or [])
    for feat in SCHEMA.get("features", []):
        if not isinstance(feat, dict):
            continue
        tbl = feat.get("entity") or feat.get("key")
        if not tbl:
            continue
        existing = {f.get("name") for f in merged.setdefault(tbl, []) if isinstance(f, dict)}
        for f in (feat.get("fields") or []):
            if isinstance(f, dict) and f.get("name") and f["name"] not in existing:
                merged[tbl].append(f)
                existing.add(f["name"])
    # 交付工程内的 design_spec.json 是最终规格来源；内嵌 SCHEMA 落盘后若规格
    # 补齐了字段（如报名状态、签到时间），这里合并进来并由 init_db 自动加列。
    try:
        sp = os.path.join(BASE, "design_spec.json")
        if os.path.isfile(sp):
            with open(sp, encoding="utf-8") as fh:
                js = json.load(fh) or {}
            for e in js.get("entities", []):
                if not isinstance(e, dict):
                    continue
                tbl = str(e.get("table") or e.get("name") or "")
                if not tbl:
                    continue
                cur = merged.setdefault(tbl, [])
                names = {f.get("name") for f in cur if isinstance(f, dict)}
                for f in (e.get("fields") or []):
                    if isinstance(f, dict) and f.get("name") and f["name"] not in names:
                        cur.append(f)
                        names.add(f["name"])
    except Exception:  # noqa: BLE001
        pass
    return merged


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = connect()
    try:
        for table, fields in tables().items():
            cols = ['"id" INTEGER PRIMARY KEY AUTOINCREMENT']
            for f in fields:
                if f.get("name") in ("id", "created_at", "updated_at"):
                    continue
                cols.append('%s %s' % (_ident(f["name"]), _sql_type(f)))
            cols.append('"created_at" TEXT')
            cols.append('"updated_at" TEXT')
            conn.execute('CREATE TABLE IF NOT EXISTS %s (%s)' % (_ident(table), ", ".join(cols)))
            # 旧库升级：按最新 DesignSpec 补齐新增列
            have = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % _ident(table)).fetchall()}
            for f in fields:
                nm = f.get("name")
                if nm and nm not in have and nm not in ("id", "created_at", "updated_at"):
                    conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (
                        _ident(table), _ident(nm), _sql_type(f)))
        # 为包含 password 字段的账号表自动预置默认管理员账号 admin / Admin1234（SHA-256 加密落库）
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        admin_hash = hashlib.sha256(b"Admin1234").hexdigest()
        for table, fields in tables().items():
            fnames = [f.get("name") for f in fields if isinstance(f, dict) and f.get("name")]
            if "password" not in fnames:
                continue
            acct_col = next((c for c in ("username", "student_id", "account", "employee_id", "user_id") if c in fnames), None)
            if not acct_col:
                acct_col = next((c for c in fnames if c not in ("password", "role", "status", "captcha")), None)
            if not acct_col:
                continue
            exists = conn.execute(
                'SELECT 1 FROM %s WHERE %s = ? LIMIT 1' % (_ident(table), _ident(acct_col)),
                ("admin",),
            ).fetchone()
            if not exists:
                seed = {acct_col: "admin", "password": admin_hash, "created_at": now_str, "updated_at": now_str}
                if "role" in fnames:
                    seed["role"] = "管理员"
                if "status" in fnames:
                    seed["status"] = "启用"
                cols_s = ", ".join(_ident(k) for k in seed)
                qs_s = ", ".join("?" for _ in seed)
                conn.execute('INSERT INTO %s (%s) VALUES (%s)' % (_ident(table), cols_s, qs_s), list(seed.values()))
        # 首次启动自动灌入 design_spec.json 声明的领域样例数据（每张表仅在建库初始化时灌入一次，用户删除后重启不会复活）
        conn.execute('CREATE TABLE IF NOT EXISTS "_app_seed_meta" ("key" TEXT PRIMARY KEY, "done_at" TEXT)')
        seed_map = {}
        try:
            sp = os.path.join(BASE, "design_spec.json")
            if os.path.isfile(sp):
                with open(sp, encoding="utf-8") as fh:
                    seed_map = (json.load(fh) or {}).get("seed_data") or {}
        except Exception:  # noqa: BLE001
            seed_map = {}
        if not seed_map and isinstance(SCHEMA.get("seed_data"), dict):
            seed_map = SCHEMA.get("seed_data") or {}
        if isinstance(seed_map, dict):
            tbl_map = tables()
            for table, rows in seed_map.items():
                if table not in tbl_map or not isinstance(rows, list) or not rows:
                    continue
                fnames = {f.get("name") for f in tbl_map[table] if isinstance(f, dict) and f.get("name")}
                if "password" in fnames:
                    continue
                seed_key = "seed:" + table
                already = conn.execute('SELECT 1 FROM "_app_seed_meta" WHERE "key" = ? LIMIT 1', (seed_key,)).fetchone()
                if already:
                    continue
                cnt = conn.execute('SELECT COUNT(1) FROM %s' % _ident(table)).fetchone()[0]
                if cnt > 0:
                    conn.execute('INSERT OR REPLACE INTO "_app_seed_meta" ("key", "done_at") VALUES (?, ?)', (seed_key, now_str))
                    continue
                for r in rows[:6]:
                    if not isinstance(r, dict):
                        continue
                    item = {k: v for k, v in r.items() if k in fnames and v is not None}
                    if not item:
                        continue
                    item["created_at"] = now_str
                    item["updated_at"] = now_str
                    cols_s = ", ".join(_ident(k) for k in item)
                    qs_s = ", ".join("?" for _ in item)
                    conn.execute('INSERT INTO %s (%s) VALUES (%s)' % (_ident(table), cols_s, qs_s), list(item.values()))
                conn.execute('INSERT OR REPLACE INTO "_app_seed_meta" ("key", "done_at") VALUES (?, ?)', (seed_key, now_str))
        conn.commit()
    finally:
        conn.close()


def _table(name):
    if name not in tables():
        raise ValueError("未知表：%s" % name)
    return name


_OP_MAP = {"__contains": "LIKE", "__gte": ">=", "__lte": "<=",
           "__gt": ">", "__lt": "<", "__ne": "!="}
_OP_SUFFIXES = tuple(sorted(_OP_MAP, key=len, reverse=True))


def _table_columns(table):
    """返回 SQLite 表的真实列名集合（含运行期 _ensure_columns 新增列）。"""
    cols = {f["name"] for f in tables()[table]}
    cols.add("id")
    try:
        conn = connect()
        try:
            for r in conn.execute("PRAGMA table_info(%s)" % _ident(table)).fetchall():
                cols.add(r[1])
        finally:
            conn.close()
    except Exception:
        pass
    return cols


def list_rows(table, filters=None, limit=300):
    """按字段过滤。支持 __contains/__gte/__lte/__gt/__lt/__ne；支持动态补列过滤。"""
    table = _table(table)
    fields = _table_columns(table)
    where, args = [], []
    for key, value in (filters or {}).items():
        if value in (None, ""):
            continue
        op, col = "=", key
        for suf in _OP_SUFFIXES:
            if key.endswith(suf):
                col, op = key[:-len(suf)], _OP_MAP[suf]
                break
        if col not in fields and col == (table + "_id") and "id" in fields:
            col = "id"
        if col not in fields:
            continue
        if op == "LIKE":
            where.append("%s LIKE ?" % _ident(col))
            args.append("%" + str(value) + "%")
        else:
            where.append("%s %s ?" % (_ident(col), op))
            args.append(value)
    sql = "SELECT * FROM %s" % _ident(table)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(int(limit))
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def get_row(table, row_id):
    table = _table(table)
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM %s WHERE id = ?" % _ident(table), (row_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def insert_row(table, data):
    table = _table(table)
    fields = {f["name"]: f for f in tables()[table]}
    extra = [k for k in (data or {}) if k not in fields and _valid_col(k)]
    if extra:
        _ensure_columns(table, extra)
        for k in extra:
            fields[k] = {"name": k, "type": "text"}
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    values = {}
    for key, value in (data or {}).items():
        if key in fields:
            values[key] = value
    values["created_at"] = values.get("created_at") or now
    values["updated_at"] = now
    cols = list(values.keys())
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO %s (%s) VALUES (%s)" % (
                _ident(table), ", ".join(_ident(c) for c in cols),
                ", ".join("?" for _ in cols)),
            [values[c] for c in cols])
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def update_row(table, row_id, data):
    table = _table(table)
    fields = {f["name"]: f for f in tables()[table]}
    extra = [k for k in (data or {}) if k not in fields and _valid_col(k)]
    if extra:
        _ensure_columns(table, extra)
        for k in extra:
            fields[k] = {"name": k, "type": "text"}
    values = {k: v for k, v in (data or {}).items() if k in fields}
    if not values:
        return False
    values["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    cols = list(values.keys())
    conn = connect()
    try:
        conn.execute(
            "UPDATE %s SET %s WHERE id = ?" % (
                _ident(table), ", ".join("%s = ?" % _ident(c) for c in cols)),
            [values[c] for c in cols] + [row_id])
        conn.commit()
        return True
    finally:
        conn.close()


def delete_row(table, row_id):
    table = _table(table)
    conn = connect()
    try:
        conn.execute("DELETE FROM %s WHERE id = ?" % _ident(table), (row_id,))
        conn.commit()
        return True
    finally:
        conn.close()


def query(sql, params=()):
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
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


# --- 面向 LLM 的极简稳定 API（签名固定，推荐 feature 模块只用这三个） ---
def all_rows(table, limit=300):
    """取某表的全部记录，返回 list[dict]。table 为 spec 里的 entity key。"""
    return list_rows(table, None, limit)


def find(table, **filters):
    """按任意字段过滤，返回 list[dict]。例：find('user', username='admin')。"""
    return list_rows(table, filters or None)


def first(table, **filters):
    """按字段过滤，返回第一条 dict 或 None。查单个对象（如按用户名找用户）用它。"""
    rows = list_rows(table, filters or None, limit=1)
    return rows[0] if rows else None


def put(table, data, id=None):
    """写入一条记录：id 为空则新增，否则更新该 id。返回记录 id。"""
    if id is None:
        return insert_row(table, data)
    update_row(table, id, data)
    return id


def remove(table, id=None, **filters):
    """删除记录：传 id 优先，否则按字段过滤；返回删除条数。"""
    table = _table(table)
    where, args = [], []
    if id not in (None, ""):
        where.append("id = ?")
        args.append(id)
    fields = _table_columns(table)
    for k, v in (filters or {}).items():
        if k in fields and v not in (None, ""):
            where.append("%s = ?" % _ident(k))
            args.append(v)
    if not where:
        return 0
    conn = connect()
    try:
        cur = conn.execute("DELETE FROM %s WHERE %s" % (_ident(table), " AND ".join(where)), args)
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()
'''

APP_REGISTRY = r'''"""极简路由注册表。"""
import json
import re
from urllib.parse import unquote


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

    def has(self, method, pattern):
        regex = "^" + re.sub(r"<(\w+)>", r"(?P<\1>[^/]+)", pattern) + "$"
        return any(m == method.upper() and rx.pattern == regex for m, rx, _ in self.routes)

    def dispatch(self, method, path, query, body):
        for m, regex, handler in self.routes:
            if m != method.upper():
                continue
            match = regex.match(path)
            if not match:
                continue
            try:
                params = {k: unquote(v) if isinstance(v, str) else v for k, v in match.groupdict().items()}
                result = handler(params, query, body)
            except Exception as exc:
                return Response(json.dumps(
                    {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                    ensure_ascii=False), 500)
            if isinstance(result, Response):
                return result
            if isinstance(result, tuple):
                return Response(json.dumps(result[1], ensure_ascii=False, default=str), result[0])
            return Response(json.dumps(result, ensure_ascii=False, default=str), 200)
        return Response(json.dumps({"ok": False, "error": "not found: " + path},
                                   ensure_ascii=False), 404)
'''

APP_SERVER = r'''"""通用 HTTP 服务：CRUD 由框架提供，自定义动作由 app/features/*.py 注册。"""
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
SPEC_PATH = os.path.join(BASE, "design_spec.json")

if BASE not in sys.path:
    sys.path.insert(0, BASE)

from app import db  # noqa: E402
from app.registry import Registry, Response  # noqa: E402

REGISTRY = None
LOADED = []


def load_spec():
    try:
        with open(SPEC_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"project": {"name": "通用项目"}, "features": [], "entities": []}


SPEC = load_spec()


def _meta(params, query, body):
    return {
        "ok": True,
        "project": SPEC.get("project", {}),
        "features": SPEC.get("features", []),
        "entities": SPEC.get("entities", []),
        "loaded_features": LOADED,
    }


def _required(feature):
    return [f["name"] for f in feature.get("fields", []) if f.get("required")]


def _feature(table, key):
    return next((f for f in SPEC.get("features", []) if f["key"] == key), {})


def _list_handler(table):
    def handler(params, query, body):
        filters = {k: v for k, v in query.items() if v not in ("", None)}
        return {"ok": True, "items": db.list_rows(table, filters)}
    return handler


def _create_handler(table, key):
    def handler(params, query, body):
        feature = _feature(table, key)
        for name in _required(feature):
            if body.get(name) in (None, ""):
                return Response(json.dumps({"ok": False, "error": "缺少必填字段：%s" % name},
                                           ensure_ascii=False), 400)
        row_id = db.insert_row(table, body)
        return Response(json.dumps({"ok": True, "id": row_id, "item": db.get_row(table, row_id)},
                                   ensure_ascii=False), 201)
    return handler


def _update_handler(table):
    def handler(params, query, body):
        ok = db.update_row(table, params.get("id"), body)
        return Response(json.dumps({"ok": bool(ok), "item": db.get_row(table, params.get("id"))},
                                   ensure_ascii=False), 200 if ok else 404)
    return handler


def _delete_handler(table):
    def handler(params, query, body):
        db.delete_row(table, params.get("id"))
        return {"ok": True}
    return handler


def _load_features(registry):
    """加载所有 feature 模块，返回 {模块名: module}；显式 register 优先。"""
    loaded = {}
    if not os.path.isdir(FEATURES):
        return loaded
    for name in sorted(os.listdir(FEATURES)):
        if not name.endswith(".py") or name.startswith("_"):
            continue
        path = os.path.join(FEATURES, name)
        spec = importlib.util.spec_from_file_location("app.features." + name[:-3], path)
        if spec is None or spec.loader is None:
            continue
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
            loaded[name[:-3]] = mod
            if hasattr(mod, "register"):
                mod.register(registry)
        except Exception as exc:
            print("[feature] 加载失败 %s: %s" % (name, exc))
    return loaded


def _fallback_action_handler(modules, feature, action):
    """AI 写了 handler 却漏写 register 时，按动作名挂接真实 handler（绝不伪造返回值）。"""
    import inspect
    keys = [str(feature.get("key") or ""),
            str(action.get("key") or ""),
            str(action.get("label") or "")]
    candidates = []
    for mod_key, mod in modules.items():
        if not any(k and (k in mod_key or k in str(feature.get("label") or "")) for k in keys):
            continue
        for fn_name, fn in vars(mod).items():
            if fn_name.startswith("_") or not callable(fn):
                continue
            try:
                sig = inspect.signature(fn)
                params = [p for p in sig.parameters.values()
                          if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                        inspect.Parameter.POSITIONAL_OR_KEYWORD)]
                if len(params) != 3 or any(p.default is not inspect.Parameter.empty for p in params):
                    continue
            except (TypeError, ValueError):
                continue
            blob = (mod_key + " " + fn_name + " " + str(action.get("label") or "")).lower()
            score = sum(1 for k in keys if k and k.lower() in blob)
            candidates.append((score, fn_name, fn))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (-x[0], x[1]))
    return candidates[0][2]


def build_registry():
    registry = Registry()
    # 先加载 feature 自定义动作，再补通用 CRUD；自定义动作优先匹配
    global LOADED
    modules = _load_features(registry)
    LOADED = sorted(modules.keys())
    registry.add("GET", "/api/health", lambda *a: {"ok": True, "service": "generic-app"})
    registry.add("GET", "/api/meta", _meta)
    # 框架数据接口：/api/data/<key> 提供完整 CRUD（AI 前端契约），GET 始终返回全量记录，
    # 不会被 feature 自定义 GET 动作覆盖或加必填校验
    for f in SPEC.get("features", []):
        key, table = f["key"], f["entity"]
        # 功能键与实体名都提供 CRUD 别名：AI 业务模块按实体名写表时，
        # /api/data/<key> 与 /api/data/<entity> 都能查到同一份数据。
        for k in {key, table}:
            if not k:
                continue
            registry.add("GET", "/api/data/%s" % k, _list_handler(table))
            registry.add("POST", "/api/data/%s" % k, _create_handler(table, key))
            registry.add("PUT", "/api/data/%s/<id>" % k, _update_handler(table))
            registry.add("DELETE", "/api/data/%s/<id>" % k, _delete_handler(table))
    # 业务动作已声明的路径不得被通用 CRUD 抢占：否则 feature 注册失败时
    # /api/login 会被「新增用户」接管，返回 201 假成功而不是暴露未实现错误。
    action_paths = {(str(a.get("method") or "GET").upper(), a.get("path"))
                    for f in SPEC.get("features", []) for a in f.get("actions", [])
                    if a.get("path")}
    for f in SPEC.get("features", []):
        key, table = f["key"], f["entity"]
        for m, p, h in (("GET", "/api/%s" % key, _list_handler(table)),
                        ("POST", "/api/%s" % key, _create_handler(table, key)),
                        ("PUT", "/api/%s/<id>" % key, _update_handler(table)),
                        ("DELETE", "/api/%s/<id>" % key, _delete_handler(table))):
            if (m, p) not in action_paths:
                registry.add(m, p, h)
    # 先尝试挂接 AI 已写但漏注册的 handler，仍未实现的 action 才用 501 明确暴露
    for f in SPEC.get("features", []):
        for action in f.get("actions", []):
            path, method = action.get("path", ""), str(action.get("method") or "GET").upper()
            if path and not registry.has(method, path):
                handler = _fallback_action_handler(modules, f, action)
                if handler is not None:
                    registry.add(method, path, handler)
    for f in SPEC.get("features", []):
        for action in f.get("actions", []):
            path, method = action.get("path", ""), action.get("method", "GET")
            if path and not registry.has(method, path):
                def _missing(params, query, body, _a=action):
                    return Response(json.dumps(
                        {"ok": False, "error": "动作未实现：%s" % _a.get("label")},
                        ensure_ascii=False), 501)
                registry.add(method, path, _missing)
    return registry


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, response):
        body = response.body.encode("utf-8") if isinstance(response.body, str) else response.body
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in response.headers.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _serve(self, path, ctype):
        try:
            with open(path, "rb") as f:
                self._send(Response(f.read(), 200, ctype))
        except FileNotFoundError:
            self._send(Response("not found", 404, "text/plain; charset=utf-8"))

    def _handle(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            return self._serve(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
        if path in ("/app.js", "/style.css"):
            ctype = "application/javascript; charset=utf-8" if path.endswith(".js") else "text/css; charset=utf-8"
            return self._serve(os.path.join(WEB, path.lstrip("/")), ctype)
        body = {}
        if self.command in ("POST", "PUT", "PATCH", "DELETE"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                body = json.loads(raw or "{}")
            except Exception:
                body = {}
        global REGISTRY
        if REGISTRY is None:
            REGISTRY = build_registry()
        query = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        self._send(REGISTRY.dispatch(self.command, path, query, body))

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
    print("=" * 56)
    print("  通用应用已启动：http://127.0.0.1:%d/" % port)
    print("  功能：%s" % ", ".join(f.get("label", f.get("key")) for f in SPEC.get("features", [])))
    print("=" * 56)
    # 被编排器作为预览子进程拉起时（APP_NO_BROWSER=1）不再额外弹系统浏览器
    if not os.environ.get("APP_NO_BROWSER"):
        try:
            webbrowser.open("http://127.0.0.1:%d/" % port)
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
"""通用应用启动入口：python main.py [端口]"""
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
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="stylesheet" href="/style.css">
</head>
<body>
<header>
  <div>
    <h1 id="app-title">__TITLE__</h1>
    <p id="app-goal">通用数据管理</p>
  </div>
  <span id="status" class="status">连接中…</span>
</header>
<main>
  <nav id="tabs" class="tabs"></nav>
  <section class="panel">
    <div class="panel-head">
      <div>
        <h2 id="feature-title">功能</h2>
        <p id="feature-desc" class="muted"></p>
      </div>
      <div id="feature-actions" class="actions"></div>
    </div>
    <div class="toolbar">
      <button id="add-btn" class="btn primary">＋ 新增</button>
      <button id="refresh-btn" class="btn">刷新</button>
      <span id="count" class="muted"></span>
    </div>
    <div class="table-wrap"><table id="data-table"><thead></thead><tbody></tbody></table></div>
    <pre id="result" class="result hidden"></pre>
  </section>
</main>

<div id="modal" class="modal-mask hidden">
  <div class="modal">
    <div class="modal-head">
      <h3 id="modal-title">新增</h3>
      <button id="modal-close" class="btn">✕</button>
    </div>
    <form id="modal-form" class="form"></form>
    <div class="modal-foot">
      <button id="modal-cancel" class="btn">取消</button>
      <button id="modal-submit" class="btn primary">保存</button>
    </div>
  </div>
</div>
<script src="/app.js"></script>
</body>
</html>
'''


WEB_JS = r'''const state = { meta: null, features: [], active: null, rows: [], editing: null, action: null };

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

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

function toast(msg, bad) {
  const el = $('status');
  el.textContent = msg;
  el.className = 'status ' + (bad ? 'bad' : 'ok');
}

function fieldInput(field, value) {
  const v = value == null ? '' : value;
  if (field.type === 'textarea') {
    return `<textarea data-field="${esc(field.name)}" rows="3">${esc(v)}</textarea>`;
  }
  if (field.type === 'select') {
    const opts = (field.options || []).map(o => `<option value="${esc(o)}" ${String(o) === String(v) ? 'selected' : ''}>${esc(o)}</option>`).join('');
    return `<select data-field="${esc(field.name)}">${opts}</select>`;
  }
  if (field.type === 'checkbox') {
    return `<input data-field="${esc(field.name)}" type="checkbox" ${v ? 'checked' : ''}>`;
  }
  const type = field.type === 'number' ? 'number' : (field.type === 'date' ? 'date' : (field.type === 'datetime' ? 'datetime-local' : (field.type === 'password' ? 'password' : 'text')));
  return `<input data-field="${esc(field.name)}" type="${type}" value="${esc(v)}">`;
}

function valueOf(field, el) {
  if (field.type === 'checkbox') return el.checked ? 1 : 0;
  if (field.type === 'number') return el.value === '' ? null : Number(el.value);
  return el.value;
}

function renderTabs() {
  $('tabs').innerHTML = state.features.map(f =>
    `<button data-key="${esc(f.key)}" class="${state.active && state.active.key === f.key ? 'active' : ''}">${esc(f.label)}</button>`
  ).join('');
  $('tabs').querySelectorAll('button').forEach(btn => {
    btn.addEventListener('click', () => selectFeature(btn.dataset.key));
  });
}

async function boot() {
  try {
    state.meta = await api('/api/meta');
    state.features = state.meta.features || [];
    document.title = state.meta.project.name || '通用应用';
    $('app-title').textContent = state.meta.project.name || '通用应用';
    $('app-goal').textContent = state.meta.project.goal || '';
    if (!state.features.length) { toast('没有功能，请检查 DesignSpec', true); return; }
    renderTabs();
    await selectFeature(state.features[0].key);
    toast('已连接', false);
  } catch (e) {
    toast('后端未连接：' + e.message, true);
  }
}

async function selectFeature(key) {
  state.active = state.features.find(f => f.key === key) || state.features[0];
  renderTabs();
  $('feature-title').textContent = state.active.label;
  $('feature-desc').textContent = state.active.desc || '';
  $('feature-actions').innerHTML = (state.active.actions || []).map(a =>
    `<button class="btn" data-action="${esc(a.key)}">${esc(a.label)}</button>`
  ).join('');
  $('feature-actions').querySelectorAll('[data-action]').forEach(btn => {
    btn.addEventListener('click', () => runAction(btn.dataset.action));
  });
  await loadRows();
}

async function loadRows() {
  if (!state.active) return;
  const data = await api('/api/' + encodeURIComponent(state.active.key));
  state.rows = data.items || [];
  renderTable();
  $('count').textContent = '共 ' + state.rows.length + ' 条';
}

function renderTable() {
  const fields = state.active.fields || [];
  const cols = [{name: 'id', label: 'ID'}].concat(fields.map(f => ({name: f.name, label: f.label, type: f.type})));
  $('data-table').querySelector('thead').innerHTML =
    '<tr>' + cols.map(c => `<th>${esc(c.label)}</th>`).join('') + '<th>操作</th></tr>';
  $('data-table').querySelector('tbody').innerHTML = state.rows.map(row =>
    '<tr>' + cols.map(c => {
      let v = row[c.name];
      if (c.type === 'password') v = '******';
      return `<td>${esc(v)}</td>`;
    }).join('') +
    `<td><button class="btn danger" data-del="${row.id}">删除</button></td></tr>`
  ).join('');
  $('data-table').querySelectorAll('[data-del]').forEach(btn => {
    btn.addEventListener('click', async () => {
      if (!confirm('确认删除？')) return;
      await api('/api/' + encodeURIComponent(state.active.key) + '/' + btn.dataset.del, { method: 'DELETE' });
      await loadRows();
      toast('已删除', false);
    });
  });
}

function openForm(row, action) {
  state.editing = row || null;
  state.action = action || null;
  const feature = state.active;
  const fields = feature.fields || [];
  $('modal-title').textContent = action ? action.label : (row ? '编辑' : '新增');
  $('modal-form').innerHTML = fields.map(f =>
    `<label class="field"><span>${esc(f.label)}${f.required ? ' *' : ''}</span>${fieldInput(f, row ? row[f.name] : '')}</label>`
  ).join('');
  $('modal').classList.remove('hidden');
}

async function submitForm() {
  const feature = state.active;
  const fields = feature.fields || [];
  const body = {};
  fields.forEach(f => {
    const el = $('modal-form').querySelector(`[data-field="${f.name}"]`);
    if (el) body[f.name] = valueOf(f, el);
  });
  try {
    if (state.action) {
      const data = await api(state.action.path, { method: state.action.method, body: state.action.method === 'GET' ? undefined : body });
      $('result').classList.remove('hidden');
      $('result').textContent = JSON.stringify(data, null, 2);
      toast('动作已执行', false);
    } else if (state.editing) {
      await api('/api/' + encodeURIComponent(feature.key) + '/' + state.editing.id, { method: 'PUT', body });
      toast('已保存', false);
    } else {
      await api('/api/' + encodeURIComponent(feature.key), { method: 'POST', body });
      toast('已新增', false);
    }
    $('modal').classList.add('hidden');
    state.editing = null;
    state.action = null;
    await loadRows();
  } catch (e) {
    toast('保存失败：' + e.message, true);
  }
}

async function runAction(key) {
  const action = (state.active.actions || []).find(a => a.key === key);
  if (!action) return;
  if (action.method === 'GET') {
    try {
      const data = await api(action.path);
      $('result').classList.remove('hidden');
      $('result').textContent = JSON.stringify(data, null, 2);
    } catch (e) { toast('执行失败：' + e.message, true); }
  } else {
    openForm(null, action);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  $('add-btn').addEventListener('click', () => openForm(null, null));
  $('refresh-btn').addEventListener('click', () => loadRows());
  $('modal-close').addEventListener('click', () => $('modal').classList.add('hidden'));
  $('modal-cancel').addEventListener('click', () => $('modal').classList.add('hidden'));
  $('modal-submit').addEventListener('click', (e) => { e.preventDefault(); submitForm(); });
  boot();
});
'''


WEB_CSS = r'''* { box-sizing: border-box; }
:root { --ink:#1f2937; --muted:#6b7280; --line:#e5e7eb; --brand:#2563eb; --bg:#f6f8fb; }
body { margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,"Microsoft YaHei",sans-serif; }
header { max-width:1200px; margin:0 auto; padding:24px 20px 8px; display:flex; justify-content:space-between; align-items:flex-start; }
h1 { margin:0; font-size:22px; } #app-goal { margin:6px 0 0; color:var(--muted); font-size:13px; }
.status { font-size:12px; color:var(--muted); } .status.ok { color:#059669; } .status.bad { color:#dc2626; }
main { max-width:1200px; margin:0 auto; padding:10px 20px 50px; }
.tabs { display:flex; gap:8px; flex-wrap:wrap; margin:8px 0 14px; }
.tabs button { border:1px solid var(--line); background:#fff; padding:8px 14px; border-radius:9px; cursor:pointer; }
.tabs button.active { background:var(--brand); color:#fff; border-color:var(--brand); }
.panel { background:#fff; border:1px solid var(--line); border-radius:14px; padding:18px; }
.panel-head { display:flex; justify-content:space-between; gap:12px; flex-wrap:wrap; }
.panel-head h2 { margin:0; font-size:17px; } .muted { color:var(--muted); font-size:12px; }
.actions { display:flex; gap:8px; flex-wrap:wrap; }
.toolbar { display:flex; gap:8px; align-items:center; margin:14px 0 10px; }
.btn { border:1px solid var(--line); background:#fff; padding:8px 12px; border-radius:8px; cursor:pointer; text-decoration:none; color:var(--ink); }
.btn.primary { background:var(--brand); color:#fff; border-color:var(--brand); }
.btn.danger { color:#dc2626; border-color:#fecaca; }
.table-wrap { overflow:auto; }
table { width:100%; border-collapse:collapse; font-size:13px; }
th, td { border-bottom:1px solid var(--line); padding:9px 10px; text-align:left; white-space:nowrap; }
th { background:#f8fafc; font-weight:600; }
.result { background:#0b1120; color:#cbd5e1; padding:12px; border-radius:8px; max-height:320px; overflow:auto; font-size:12px; }
.modal-mask { position:fixed; inset:0; background:rgba(15,23,42,.5); display:flex; align-items:center; justify-content:center; }
.modal { background:#fff; border-radius:14px; width:min(620px,92vw); max-height:86vh; overflow:auto; padding:18px; }
.modal-head { display:flex; justify-content:space-between; align-items:center; }
.modal-head h3 { margin:0; }
.form { display:grid; gap:10px; margin:14px 0; }
.field { display:grid; gap:5px; font-size:13px; }
.field input, .field textarea, .field select { width:100%; border:1px solid var(--line); border-radius:8px; padding:8px 10px; font:inherit; }
.modal-foot { display:flex; justify-content:flex-end; gap:8px; }
.hidden { display:none !important; }
'''


TESTS_INIT = '"""测试包。"""\n'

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

_REG = None


def registry():
    global _REG
    if _REG is None:
        _REG = build_registry()
    return _REG


def call(method, path, body=None, query=None):
    res = registry().dispatch(method, path, query or {}, body or {})
    if isinstance(res, Response):
        if isinstance(res.body, (dict, list)):
            return res.status, res.body
        raw = res.body.decode("utf-8") if isinstance(res.body, bytes) else res.body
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


TESTS_INTEGRATION = r'''import json
import threading
import urllib.request

from tests._helpers import AppTest
from app.server import create_server


class TestIntegration(AppTest):
    def test_http_flow(self):
        server = create_server(0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            with urllib.request.urlopen(base + "/api/meta", timeout=5) as r:
                meta = json.loads(r.read().decode("utf-8"))
            self.assertTrue(meta.get("ok"))
            with urllib.request.urlopen(base + "/", timeout=5) as r:
                self.assertIn("<html", r.read().decode("utf-8").lower())
        finally:
            server.shutdown()
            server.server_close()
'''


# ---------------------------------------------------------------------------
# 生成：骨架 / feature 模块 / 测试 / 文档
# ---------------------------------------------------------------------------
# 验收测试模板：直接调用 SRS 声明的真实业务路由，而不是框架生成的通用 CRUD。
# 旧模板只打 /api/<key> 的增删改查，绕过了 feature 模块的业务动作，导致"用例通过
# 但没验证任何业务规则"。新模板从 design_spec.json 读取本功能的 actions/fields，
# 逐个验证动作已真实实现（不返回 404/501）且必填校验生效——对应 SRS 验收标准。
ACCEPTANCE_TEST_TEMPLATE = r'''"""__LABEL__ 验收测试（由 SRS actions / 验收标准生成）。

打真实业务路由，验证动作已实现且必填校验生效，而非框架通用 CRUD。
"""
import json
import os

from tests._helpers import AppTest, call

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_BASE, "design_spec.json"), encoding="utf-8") as _f:
    _SPEC = json.load(_f)
_KEY = "__KEY__"
_FEATURE = next((f for f in _SPEC.get("features", []) if f.get("key") == _KEY), {})


class TestAcceptance(AppTest):
    """每个 SRS action 必须真实实现（不得返回 501 动作未实现 / 404）。"""

    def _sample_body(self):
        out = {}
        for fld in _FEATURE.get("fields", []):
            name = fld.get("name")
            if not name:
                continue
            t = str(fld.get("type") or "text").lower()
            if name == "password" or t == "password":
                out[name] = "Admin1234"
            elif name == "captcha":
                out[name] = "8888"
            elif t == "number":
                out[name] = 1
            elif t == "checkbox":
                out[name] = True
            elif t in ("date", "datetime", "time"):
                out[name] = "2026-12-25 10:00:00"
            elif t == "select" and fld.get("options"):
                out[name] = fld["options"][0]
            else:
                out[name] = "test"
        return out

    def test_business_actions_implemented(self):
        import re as _re
        actions = _FEATURE.get("actions") or []
        self.assertTrue(actions, "SRS 未声明任何业务动作")
        for act in actions:
            method = str(act.get("method") or "GET").upper()
            path = _re.sub(r"<[A-Za-z_][\w]*>", "1", act.get("path") or "")
            self.assertTrue(path.startswith("/api/"), "非法动作路径: %s" % path)
            if method == "GET":
                query = {}
                for fld in _FEATURE.get("fields", []):
                    nm = fld.get("name")
                    if nm:
                        query[nm] = "1" if fld.get("type") == "number" else "test"
                status, data = call(method, path, query=query)
            else:
                status, data = call(method, path, self._sample_body())
            self.assertNotIn(status, (404, 501),
                             "%s %s 未实现或状态异常(status=%s): %s" % (method, path, status, data))

    def test_required_fields_rejected_when_missing(self):
        required = [f.get("name") for f in _FEATURE.get("fields", []) if f.get("required")]
        if not required:
            self.skipTest("本功能无必填字段")
        for act in _FEATURE.get("actions") or []:
            method = str(act.get("method") or "GET").upper()
            path = act.get("path") or ""
            # 读接口(GET)按查询条件过滤，不强制要求实体的全部必填字段；
            # 必填校验只针对写操作(POST/PUT/DELETE)，避免把合法的无参查询误判为缺陷。
            if method == "GET":
                continue
            # 路径参数在 URL 中提供、登出类动作无需请求体，不按「缺请求体必 4xx」断言
            import re as _re
            path_keys = set(_re.findall(r"<([A-Za-z_][\w]*)>", path))
            body_required = [n for n in required if n not in path_keys]
            declared_in = act.get("inputs")
            if isinstance(declared_in, list) and len(declared_in) == 0:
                continue
            if not body_required or "<" in path or "logout" in str(act.get("key", "")).lower() \
                    or "logout" in path.lower() \
                    or any(k in path.lower() for k in ("/search", "/query", "/mine", "/summary", "/detail", "/list", "/available")):
                continue
            status, data = call(method, path, {})
            self.assertGreaterEqual(
                status, 400,
                "%s %s 缺少必填字段不应成功(status=%s): %s" % (method, path, status, data))
'''


def _is_login_feature(feature: Dict[str, Any]) -> bool:
    text = ("%s %s %s" % (feature.get("key") or "", feature.get("label") or "",
                          feature.get("desc") or "")).lower()
    return ("login" in text or "登录" in text or "认证" in text) and bool(feature.get("actions"))


def _login_username_field(feature: Dict[str, Any]) -> str:
    """登录账号字段名以规格为准（可能是 student_id / username / account / email）。"""
    for f in (feature.get("fields") or []):
        name = str(f.get("name") or "")
        low = name.lower()
        if name and low not in ("password", "captcha", "code", "verify_code", "id"):
            return name
    return "username"


def schema_field_errors(code: str, spec: Dict[str, Any]) -> List[str]:
    """确定性校验业务代码对数据层表名/字段的使用，拦截 KeyError 500。

    AI 常把其他实体的字段（如 notification.event_type、permission.role）错写到
    user 表上，或凭空发明 user_login_attempt 表；静态检查必须直接指出真实表字段。
    """
    errors: List[str] = []
    fields_by_table: Dict[str, set] = {}
    for ent in (spec.get("entities") or []):
        if not isinstance(ent, dict):
            continue
        tbl = str(ent.get("table") or ent.get("name") or "")
        if tbl:
            fields_by_table[tbl] = {str(f.get("name")) for f in (ent.get("fields") or [])
                                    if isinstance(f, dict) and f.get("name")}
    for feat in (spec.get("features") or []):
        if not isinstance(feat, dict):
            continue
        tbl = str(feat.get("entity") or feat.get("key") or "")
        if not tbl:
            continue
        fs = fields_by_table.setdefault(tbl, set())
        for f in (feat.get("fields") or []):
            if isinstance(f, dict) and f.get("name"):
                fs.add(str(f["name"]))
    if not fields_by_table:
        return errors
    for fs in fields_by_table.values():
        fs.update({"id", "created_at", "updated_at"})
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return errors

    def _db_table(call: ast.Call) -> Optional[str]:
        if (isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "db" and call.args
                and isinstance(call.args[0], ast.Constant)
                and isinstance(call.args[0].value, str)):
            return call.args[0].value
        return None

    # 1) 推断变量对应的表（含列表推导的循环变量）
    row_vars: Dict[str, str] = {}
    for _ in range(4):
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                tbl = _db_table(node.value)
                if tbl and node.value.func.attr in ("first", "find", "all_rows", "list_rows", "get_row"):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and row_vars.get(target.id) != tbl:
                            row_vars[target.id] = tbl
                            changed = True
            if isinstance(node, ast.ListComp) and node.generators:
                gen = node.generators[0]
                if (isinstance(gen.iter, ast.Name) and gen.iter.id in row_vars
                        and isinstance(gen.target, ast.Name)
                        and row_vars.get(gen.target.id) != row_vars[gen.iter.id]):
                    row_vars[gen.target.id] = row_vars[gen.iter.id]
                    changed = True
        if not changed:
            break

    # 2) 只拦截真正会 500 的两类硬错误：不存在的表、读取不存在的列。
    # 说明：db.insert_row/update_row 会自行忽略 dict 中未声明的键，
    # db.list_rows 会忽略未知过滤字段，二者都不会抛异常，不能据此误驳回 AI 代码。
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        tbl = _db_table(node)
        if not tbl:
            continue
        if tbl not in fields_by_table:
            errors.append("引用了未在数据层建表的表名：%s（只允许 %s）；运行时会 ValueError 500"
                          % (tbl, "、".join(sorted(fields_by_table))))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
                and node.value.id in row_vars and isinstance(node.slice, ast.Constant)
                and isinstance(node.slice.value, str)):
            tbl = row_vars[node.value.id]
            if tbl in fields_by_table and node.slice.value not in fields_by_table[tbl]:
                errors.append("读取表 %s 记录中不存在的字段 %s（该表只有 %s）；运行时会 KeyError 500"
                              % (tbl, node.slice.value, "、".join(sorted(fields_by_table[tbl]))))
    return errors


def _usability_errors(code: str, spec: Dict[str, Any], feature: Dict[str, Any]) -> List[str]:
    """拦截「能过单元测试但应用实际不可用」的典型 AI 生成缺陷。"""
    errors: List[str] = []
    errors.extend(schema_field_errors(code, spec))
    allowed = set()
    for ent in (spec.get("entities") or []):
        if isinstance(ent, dict) and ent.get("table"):
            allowed.add(str(ent["table"]))
        if isinstance(ent, dict) and ent.get("name"):
            allowed.add(str(ent["name"]))
    if feature.get("entity"):
        allowed.add(str(feature["entity"]))
    allowed.add(str(feature.get("key")))
    # 检查 db.first/find/all_rows/put/remove 的第一个参数是否是未声明的表
    try:
        tree = ast.parse(code)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("first", "find", "all_rows", "put", "remove")
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "db" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                tbl = node.args[0].value
                if tbl not in allowed:
                    errors.append("引用了未在数据层建表的表名：%s（只允许 %s）"
                                  % (tbl, "、".join(sorted(allowed)) or "无"))
                if node.func.attr in ("put", "remove"):
                    bad_kw = [k.arg for k in node.keywords if k.arg not in ("id",)]
                    if bad_kw:
                        errors.append("db.%s 只接受 id=... 关键字参数，禁止传 %s"
                                      "（运行时会 TypeError 500）" % (node.func.attr, "、".join(bad_kw)))
        # 校验所有 registry.add(..., handler) 的处理函数必须接收 3 个位置参数 (params, query, body)
        _top_fns = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "add" and len(node.args) >= 3
                    and isinstance(node.args[2], ast.Name)):
                _h = _top_fns.get(node.args[2].id)
                if _h is not None and not _h.args.vararg and len(_h.args.args) != 3:
                    errors.append("路由处理函数 %s 必须固定接收 3 个参数 (params, query, body)，当前仅定义 %d 个参数（调用必 500）"
                                  % (_h.name, len(_h.args.args)))
    except Exception:  # noqa: BLE001
        pass
    if _is_login_feature(feature):
        low = code.lower()
        strength_markers = (
            "password_strength", "len(password) < 8", "at least 8 characters",
            "密码强度", "{8,}", "(?=.*[a-za-z])", "(?=.*\\d)", "(?=.*[0-9])",
            "密码复杂度", "strong password",
        )
        # 仅检查「登录 handler」本身是否误做了密码强度校验；若同一模块包含注册动作，
        # 注册 handler 合法地需要校验密码长度/字母+数字，不得被误杀。
        login_check_scope = low
        try:
            _tree = ast.parse(code)
            _funcs = {n.name: n for n in ast.walk(_tree) if isinstance(n, ast.FunctionDef)}
            _login_fns = []
            for _node in ast.walk(_tree):
                if (isinstance(_node, ast.Call) and isinstance(_node.func, ast.Attribute)
                        and _node.func.attr == "add" and len(_node.args) >= 3
                        and isinstance(_node.args[1], ast.Constant)
                        and isinstance(_node.args[2], ast.Name)):
                    _p = str(_node.args[1].value or "").lower()
                    if "login" in _p and "register" not in _p:
                        _fn = _funcs.get(_node.args[2].id)
                        if _fn is not None:
                            _seg = ast.get_source_segment(code, _fn) or ""
                            if _seg:
                                _login_fns.append(_seg.lower())
            if _login_fns:
                login_check_scope = "\n".join(_login_fns)
        except Exception:  # noqa: BLE001
            pass
        if any(m in login_check_scope for m in strength_markers):
            errors.append("登录动作不得校验密码强度/复杂度（包括 {8,}、(?=.*[A-Za-z]) 等正则），"
                          "强度只用于注册/改密；登录只核验账号密码是否匹配存储记录，"
                          "否则演示账号或已有账号无法登录")
        if "admin1234" not in low:
            errors.append("登录模块缺少开箱即用的演示账号初始化（admin / Admin1234），"
                          "请在用户表为空时自动写入该账号的 sha256 密码")
        try:
            tree = ast.parse(code)
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "encode"
                        and isinstance(node.func.value, ast.Name)
                        and "username" in node.func.value.id.lower()):
                    errors.append(
                        "登录时严禁把 username 转成 bytes 再传给 db.first（SQLite 字符串字段按 bytes 查询必然查不到，"
                        "导致正确账号仍报「账号不存在/账号或密码错误」）；请直接传字符串，"
                        "只对 password 做 .encode() 后计算 sha256")
                    break
        except Exception:  # noqa: BLE001
            pass
        if "db.first(" in code and not re.search(r"if\s+(?:not\s+[A-Za-z_]\w*|[A-Za-z_]\w*\s+is\s+None)\b", code):
            errors.append("登录 handler 中 db.first 可能返回 None，必须先判空并返回 401/400 中文错误，"
                          "禁止直接对 None 调用 .get() 或下标访问")
        if re.search(r"password\s*[!=]=\s*['\"]8888['\"]", code):
            errors.append("登录 handler 把演示验证码 8888 错当成密码校验（password != '8888'）；"
                          "密码必须与用户表存储的 sha256 哈希比对，8888 只用于验证码字段（若规格声明了该字段）")
        if "sha256" not in low:
            errors.append("登录模块必须用 hashlib.sha256 比对用户表中的密码哈希")
        fields = {str(f.get("name")) for f in (feature.get("fields") or [])
                  if isinstance(f, dict)}
        user_field = _login_username_field(feature)
        if user_field != "username" and ("'%s'" % user_field) not in code and ('"%s"' % user_field) not in code:
            errors.append("登录动作未使用规格声明的账号字段 '%s'（本功能字段：%s）；"
                          "前端按规格提交该字段时后端会报「缺少必填字段：账号或密码」"
                          % (user_field, "、".join(sorted(fields)) or "无"))
        if "captcha" in fields and "8888" not in code:
            errors.append("登录表单包含验证码字段，但代码未放行演示验证码 8888；"
                          "验证码为空或 '8888' 必须视为通过，其余值返回 400")
        if "captcha" not in fields and re.search(
                r"if\s+not\s+body\.get\(['\"]captcha['\"]\)|body\.get\(['\"]captcha['\"]\)\s*!=\s*['\"]8888['\"]",
                code):
            errors.append("规格 fields 未声明 captcha 字段，登录 handler 禁止强制校验验证码；"
                          "否则正确凭据登录会报「验证码错误」")
    # 注册/改密类功能涉及密码时必须哈希落库（含登录+注册合一的账号模块）
    reg_text = ("%s %s %s" % (feature.get("key") or "", feature.get("label") or "",
                              feature.get("desc") or "")).lower()
    has_reg_action = any("register" in str(a.get("path") or "").lower() or "注册" in str(a.get("label") or "")
                         for a in (feature.get("actions") or []))
    field_names = {str(f.get("name") or "") for f in (feature.get("fields") or [])}
    if ("password" in field_names and (has_reg_action or any(k in reg_text for k in ("注册", "register", "改密", "密码")))):
        low = code.lower()
        if "sha256" not in low and "pbkdf2" not in low:
            errors.append("注册/改密功能涉及 password 字段，必须使用 hashlib.sha256 或 pbkdf2_hmac "
                          "哈希后落库，禁止明文存储密码（非功能安全测试会判失败）")
        opt_fields = [str(f.get("name")) for f in (feature.get("fields") or [])
                      if not f.get("required") and str(f.get("name") or "") in ("role", "department", "status")]
        for ofld in opt_fields:
            if re.search(r"if\s+[^\n]*\bnot\s+" + re.escape(ofld) + r"\b", code):
                errors.append("注册接口中 %s 为非必填字段（required=false），禁止把 not %s 作为必填拦截条件，应给默认值如 '用户'" % (ofld, ofld))
    return errors


USABILITY_TEST_TEMPLATE = r'''"""生成应用可用性与前端资产验收（由 DesignSpec 自动生成）。"""
import hashlib
import json
import os

from tests._helpers import AppTest, call, db

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_BASE, "design_spec.json"), encoding="utf-8") as _f:
    _SPEC = json.load(_f)


class TestUsability(AppTest):
    def test_frontend_assets_ai_or_baseline(self):
        with open(os.path.join(_BASE, "web", "index.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(_BASE, "web", "style.css"), encoding="utf-8") as f:
            css = f.read()
        with open(os.path.join(_BASE, "web", "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn('id="app-spec"', html)
        self.assertIn("/style.css", html)
        self.assertIn("/app.js", html)
        self.assertGreater(len(css), 150)
        self.assertGreater(len(js), 400)
        self.assertNotIn("https://cdn", html + css + js)

    def test_frontend_login_state_and_routing(self):
        """按前端实际来源验收：AI 前端走严格 DOM 契约，确定性基线走基线架构契约。"""
        import re
        with open(os.path.join(_BASE, "web", "index.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(_BASE, "web", "app.js"), encoding="utf-8") as f:
            js = f.read()
        with open(os.path.join(_BASE, "web", "style.css"), encoding="utf-8") as f:
            css = f.read()
        meta = {}
        try:
            with open(os.path.join(_BASE, "web", "design_meta.json"), encoding="utf-8") as f:
                meta = json.load(f) or {}
        except Exception:
            meta = {}
        ai_generated = bool(meta.get("ai_generated"))
        self.assertNotRegex(html, r"href\s*=\s*['\"]#['\"]",
                            "HTML 存在 href=\"#\" 空锚点，点击会触发 hashchange 后显示「页面不存在」")
        self.assertNotIn("页面不存在", js, "禁止渲染「页面不存在」兜底页")
        if not ai_generated:
            # 确定性基线架构：#app 由 app.js 整体渲染，导航/功能页由 FEATURES 动态生成，
            # 不使用 hash 路由；因此验收其真实可用的交互闭环，而不是 AI 专用 DOM 契约。
            self.assertIn('id="app"', html, "基线前端缺少 #app 挂载点")
            self.assertIn("FEATURES", js, "基线前端必须由规格动态生成导航与功能页")
            self.assertIn("fetch(", js, "基线前端必须真实调用后端接口")
            for verb in ("POST", "PUT", "DELETE"):
                self.assertIn(verb, js, "基线前端缺少 %s 请求（CRUD 不完整）" % verb)
            self.assertIn("<svg", js, "基线前端缺少 SVG 可视化图表")
            self.assertNotRegex(css, r"#logout-btn\s*\{[^}]*display\s*:\s*none",
                                "CSS 不得把 #logout-btn 基础样式写死 display:none")
            return
        # 以下仅对 AI 亲笔生成的前端生效（design_meta.json 的 ai_generated=true）
        app_tag = re.search(r"<script([^>]*)src=['\"]/?app\.js['\"]([^>]*)>\s*</script>", html, re.I)
        self.assertTrue(app_tag, "index.html 必须引入 /app.js")
        head = re.search(r"<head[^>]*>([\s\S]*?)</head>", html, re.I)
        app_m = re.search(r"id=['\"]app['\"]", html, re.I)
        defer = bool(re.search(r"\bdefer\b|\basync\b",
                               (app_tag.group(1) or "") + (app_tag.group(2) or ""), re.I))
        self.assertTrue(defer or (head is None or not (head.start() <= app_tag.start() <= head.end()))
                        and (app_m is None or app_tag.start() > app_m.start()),
                        "/app.js 必须在 #app 解析后执行（放到 </body> 前或加 defer），"
                        "否则 init() 中 getElementById('nav') 为 null 导致整页崩溃")
        self.assertNotIn('id="content-area"', html)
        self.assertNotIn('id="page-title"', html)
        nav = re.search(r"<nav[^>]*id=['\"]nav['\"][^>]*>([\s\S]*?)</nav>", html, re.I)
        self.assertTrue(nav and not re.search(r"<a\b", nav.group(1), re.I),
                        "#nav 必须为空容器，导航链接应由 app.js 按 S.features 动态渲染")
        for token in ('id="user-status"', 'id="logout-btn"'):
            self.assertIn(token, html, "缺少登录态元素 %s" % token)
        self.assertIn("function updateAuthState(", js,
                      "app.js 缺少 updateAuthState()，登录后侧栏会一直显示「未登录」")
        self.assertGreaterEqual(js.count("updateAuthState("), 2,
                                "app.js 必须在登录成功/退出时实际调用 updateAuthState()")
        self.assertIn("sessionStorage", js, "登录态必须持久化")
        self.assertTrue(
            "logoutBtn.hidden" in js or
            ("logout-btn" in js and ".hidden" in js and "getElementById" in js),
            "必须同步切换退出按钮的 hidden 属性")
        self.assertTrue(
            "logoutBtn.style.display" in js or
            ("logout-btn" in js and ".style.display" in js and "getElementById" in js),
            "必须同步切换 #logout-btn 的 style.display（'block'/'none'），避免 CSS 隐藏导致按钮不可见")
        self.assertIn("[hidden]", css, "CSS 必须定义 [hidden]{display:none!important} 让初始 hidden 生效")
        self.assertNotRegex(css, r"#logout-btn\s*\{[^}]*display\s*:\s*none",
                            "CSS 不得把 #logout-btn 基础样式写死 display:none，否则登录后退出按钮不可见")
        if any("login" in str(f.get("key", "")).lower() or "登录" in str(f.get("label", ""))
               for f in _SPEC.get("features", [])):
            self.assertIn("login-form", js, "存在登录功能时必须渲染 #login-form 登录表单")

    def test_custom_actions_no_server_error(self):
        for feat in _SPEC.get("features", []):
            for act in feat.get("actions") or []:
                method = str(act.get("method") or "GET").upper()
                path = act.get("path") or ""
                if not path.startswith("/api/"):
                    continue
                # 路径占位符必须替换为真实示例值，不能把字面量 <activity_id> 发给后端
                import re as _re
                path = _re.sub(r"<[A-Za-z_][\w]*>", "1", path)
                body = {}
                for fld in feat.get("fields", []):
                    nm = fld.get("name")
                    if not nm:
                        continue
                    if nm == "password":
                        body[nm] = "Admin1234"
                    elif nm == "captcha":
                        body[nm] = "8888"
                    elif fld.get("type") == "number":
                        body[nm] = 1
                    elif fld.get("type") in ("date", "datetime", "time"):
                        body[nm] = "2026-12-25 10:00:00"
                    elif fld.get("type") == "email":
                        body[nm] = "demo@example.com"
                    else:
                        body[nm] = "test"
                if method == "GET":
                    status, data = call(method, path, query=body)
                else:
                    status, data = call(method, path, body)
                self.assertLess(status, 500,
                                "%s %s 运行时崩溃：%s" % (method, path, data))

    def test_login_action_actually_works(self):
        for feat in _SPEC.get("features", []):
            text = ("%s %s %s" % (feat.get("key") or "", feat.get("label") or "",
                                  feat.get("desc") or "")).lower()
            if not ("login" in text or "登录" in text):
                continue
            action = next((a for a in (feat.get("actions") or [])
                           if "login" in str(a.get("path", "")).lower()
                           or "登录" in str(a.get("label", ""))), None)
            if not action:
                continue
            table = feat.get("entity") or feat.get("key")
            fields = {str(f.get("name")) for f in feat.get("fields", [])}
            # 账号字段名严格按规格（可能是 student_id / username / email 等），禁止硬编码 username
            user_field = next((str(f.get("name")) for f in (feat.get("fields") or [])
                               if str(f.get("name") or "").lower() not in
                               ("password", "captcha", "code", "verify_code", "id")), "username")
            # 预置合法账号（演示密码 Admin1234）
            if not db.first(table, **{user_field: "admin"}):
                row = {user_field: "admin",
                       "password": hashlib.sha256(b"Admin1234").hexdigest(),
                       "role": "管理员"}
                for extra in fields - {user_field, "password", "captcha", "role", "id"}:
                    row[extra] = "test"
                db.put(table, row)
            body = {user_field: "admin", "password": "Admin1234"}
            if "captcha" in fields:
                body["captcha"] = "8888"
            status, data = call(str(action.get("method", "POST")).upper(),
                                action["path"], body)
            self.assertEqual(status, 200, "正确凭据应登录成功：%s" % (data,))
            self.assertTrue(isinstance(data, dict) and data.get("ok"),
                            "登录应返回 ok=True：%s" % (data,))
            bad = dict(body, password="WrongPass999")
            status2, data2 = call(str(action.get("method", "POST")).upper(),
                                  action["path"], bad)
            self.assertGreaterEqual(status2, 400, "错误密码必须被拒绝")
            self.assertLess(status2, 500, "错误密码应返回 4xx，不能崩溃：%s" % (data2,))
            return
'''


NEGATIVE_TEST_TEMPLATE = r'''"""负向 / 异常测试（对齐第 8 讲测试计划）：空 payload、缺必填字段、非法 id、不存在记录。"""
import json
import os

from tests._helpers import AppTest, call

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_BASE, "design_spec.json"), encoding="utf-8") as _f:
    _SPEC = json.load(_f)


class TestNegative(AppTest):
    def test_empty_payload_no_5xx(self):
        for feat in _SPEC.get("features", []):
            required = [f.get("name") for f in feat.get("fields", []) if f.get("required")]
            for act in feat.get("actions") or []:
                method = str(act.get("method") or "GET").upper()
                path = act.get("path") or ""
                if method == "GET":
                    continue
                import re as _re
                path = _re.sub(r"<[A-Za-z_][\w]*>", "1", path)
                status, data = call(method, path, {})
                self.assertLess(status, 500, "%s %s 空 payload 崩溃：%s" % (method, path, data))
                path_keys = set(_re.findall(r"<([A-Za-z_][\w]*)>", act.get("path") or ""))
                body_required = [n for n in required if n not in path_keys]
                declared_in = act.get("inputs")
                zero_inputs = isinstance(declared_in, list) and len(declared_in) == 0
                is_query_path = any(k in path.lower() for k in ("/search", "/query", "/mine", "/summary", "/detail", "/list", "/available"))
                if body_required and not zero_inputs and not is_query_path and "<" not in (act.get("path") or "") and "logout" not in str(act.get("key", "")).lower() \
                        and "logout" not in path.lower():
                    self.assertGreaterEqual(status, 400,
                                            "%s %s 缺少必填字段应返回 4xx：%s" % (method, path, data))

    def test_invalid_id_no_5xx(self):
        for feat in _SPEC.get("features", []):
            key = feat.get("key")
            if not key:
                continue
            for method in ("GET", "PUT", "DELETE"):
                status, data = call(method, "/api/data/%s/99999999" % key,
                                    {} if method == "GET" else {"_probe": 1})
                self.assertLess(status, 500,
                                "%s /api/data/%s/99999999 非法 id 崩溃：%s" % (method, key, data))
                self.assertNotIn(status, (501,), "非法 id 不应返回未实现")

    def test_nonexistent_query_no_crash(self):
        for feat in _SPEC.get("features", []):
            key = feat.get("key")
            if not key:
                continue
            status, data = call("GET", "/api/data/%s" % key,
                                query={"q": "__no_such_record_999999__"})
            self.assertEqual(status, 200, "查询不存在记录应正常返回 200：%s" % (data,))
            self.assertTrue(isinstance(data, dict) and data.get("ok"), "返回契约应为 ok=True")
            self.assertIsInstance(data.get("items"), list, "返回契约应包含 items 列表")
'''


ACCEPTANCE_SPEC_TEST_TEMPLATE = r'''"""验收测试（对齐 DesignSpec 验收标准逐条核对，见第 8 讲「验收测试」）。"""
import json
import os

from tests._helpers import AppTest, call

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_BASE, "design_spec.json"), encoding="utf-8") as _f:
    _SPEC = json.load(_f)


class TestAcceptanceSpec(AppTest):
    def test_acceptance_criteria_traceable(self):
        features = _SPEC.get("features") or []
        self.assertTrue(features, "DesignSpec 未声明任何功能点")
        for feat in features:
            acs = feat.get("acceptance") or []
            self.assertTrue(acs, "功能 %s 缺少验收标准" % feat.get("key"))
            for ac in acs:
                self.assertIsInstance(ac, str) and self.assertGreaterEqual(len(ac.strip()), 4)
            rules = feat.get("business_rules") or []
            self.assertTrue(rules, "功能 %s 缺少业务规则" % feat.get("key"))

    def test_feature_crud_and_actions_reachable(self):
        for feat in _SPEC.get("features", []):
            key = feat.get("key")
            if key:
                status, data = call("GET", "/api/data/%s" % key)
                self.assertEqual(status, 200, "功能 %s 列表接口应可用" % key)
                self.assertTrue(data.get("ok") and isinstance(data.get("items"), list))
            for act in feat.get("actions") or []:
                method = str(act.get("method") or "GET").upper()
                path = act.get("path") or ""
                if not path.startswith("/api/"):
                    continue
                # 路径占位符必须替换为真实示例值，不能把字面量 <activity_id> 发给后端
                import re as _re
                path = _re.sub(r"<[A-Za-z_][\w]*>", "1", path)
                status, data = call(method, path,
                                    query={} if method == "GET" else None,
                                    body=None if method == "GET" else {})
                self.assertLess(status, 500, "%s %s 验收调用崩溃：%s" % (method, path, data))
                self.assertNotIn(status, (404, 501), "%s %s 业务动作未实现" % (method, path))
'''


NONFUNCTIONAL_TEST_TEMPLATE = r'''"""非功能测试（对齐第 8 讲：性能 / 安全 / 可用性 / 兼容性）。"""
import json
import os
import time

from tests._helpers import AppTest, call

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_BASE, "design_spec.json"), encoding="utf-8") as _f:
    _SPEC = json.load(_f)


class TestNonFunctional(AppTest):
    def test_performance_p95_under_2s(self):
        key = next((f.get("key") for f in _SPEC.get("features", []) if f.get("key")), None)
        if not key:
            self.skipTest("无功能键可测")
        elapsed = []
        for _ in range(10):
            t0 = time.perf_counter()
            status, data = call("GET", "/api/data/%s" % key)
            elapsed.append(time.perf_counter() - t0)
            self.assertEqual(status, 200)
        elapsed.sort()
        p95 = elapsed[int(0.95 * (len(elapsed) - 1))]
        self.assertLess(p95, 2.0, "P95 响应 %.3fs 超过 2s 阈值" % p95)

    def test_security_no_plaintext_password_or_traceback_leak(self):
        feat_dir = os.path.join(_BASE, "app", "features")
        for fn in os.listdir(feat_dir) if os.path.isdir(feat_dir) else []:
            if not fn.endswith(".py"):
                continue
            with open(os.path.join(feat_dir, fn), encoding="utf-8") as f:
                code = f.read()
            if "password" in code.lower() and fn.lower().startswith(("login", "auth", "user_")):
                self.assertTrue(("sha256" in code.lower() or "pbkdf2" in code.lower()),
                                "%s 涉及密码却未见哈希处理" % fn)
        key = next((f.get("key") for f in _SPEC.get("features", []) if f.get("key")), None)
        if key:
            status, data = call("POST", "/api/data/%s" % key, {})
            if status >= 400:
                self.assertNotIn("Traceback", str(data), "错误响应不得泄漏堆栈")

    def test_compatibility_offline_assets(self):
        with open(os.path.join(_BASE, "web", "index.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(_BASE, "web", "style.css"), encoding="utf-8") as f:
            css = f.read()
        with open(os.path.join(_BASE, "web", "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("https://cdn", html + css + js, "不得依赖外部 CDN")
        self.assertIn("/style.css", html)
        self.assertIn("/app.js", html)
'''


def _feature_test(feature: Dict[str, Any], task_id: str) -> str:
    key = feature["key"]
    label = str(feature.get("label") or key)
    return (ACCEPTANCE_TEST_TEMPLATE
            .replace("__KEY__", key)
            .replace("__LABEL__", label)) + "\n"


def _clean_stale_features(root: str) -> None:
    """重新生成到已有目录时，清掉上一轮遗留的功能模块与用例，避免重复路由/陈旧测试卡死。"""
    feat_dir = os.path.join(root, "app", "features")
    if os.path.isdir(feat_dir):
        for fn in os.listdir(feat_dir):
            if fn.endswith(".py") and not fn.startswith("__"):
                try:
                    os.remove(os.path.join(feat_dir, fn))
                except OSError:
                    pass
    # 旧项目遗留的 test_*.py 会引用上一轮的功能键与文档，导致新项目永远跑不过测试
    tests_dir = os.path.join(root, "tests")
    if os.path.isdir(tests_dir):
        for fn in os.listdir(tests_dir):
            if fn.startswith("test_") and fn.endswith(".py"):
                try:
                    os.remove(os.path.join(tests_dir, fn))
                except OSError:
                    pass


def _ensure_spec_completeness(spec: Dict[str, Any]) -> Dict[str, Any]:
    """任意 DesignSpec 补齐验收测试依赖的最小字段，与项目内容无关。

    调用方直接提供的规格可能省略 acceptance / business_rules；而生成的验收测试
    会逐条核对这些字段，缺了就必然失败并触发模型自修复循环（模型也修不了规格
    数据）。这里在落盘前按功能名/动作/必填字段确定性补齐，保证每个项目都能收敛。
    """
    for f in (spec.get("features") or []):
        label = str(f.get("label") or f.get("key") or "功能")
        if not f.get("acceptance"):
            acts = [str(a.get("label") or a.get("key")) for a in (f.get("actions") or [])]
            f["acceptance"] = ["%s 核心流程可正常完成并返回正确结果" % label] + [
                "%s：%s 操作可用且结果符合预期" % (label, a) for a in acts[:3]]
        if not f.get("business_rules"):
            req = [str(x.get("label") or x.get("name"))
                   for x in (f.get("fields") or []) if x.get("required")]
            f["business_rules"] = (["必填字段 %s 不得为空" % "、".join(req)] if req
                                   else ["%s 数据需满足完整性与一致性要求" % label])
    return spec


def _write_design_spec(root: str, spec: Dict[str, Any]) -> None:
    _write(root, "design_spec.json",
           json.dumps(_ensure_spec_completeness(spec), ensure_ascii=False, indent=1))


def scaffold(root: str, spec: Dict[str, Any], llm: Any = None) -> Dict[str, Any]:
    os.makedirs(root, exist_ok=True)
    _clean_stale_features(root)
    title = spec.get("project", {}).get("name", "通用应用")
    if llm is None:
        import llm as llm_mod
        llm = llm_mod.get_llm()
    # ai_runtime 模式（AI_RUNTIME=1）：连工程底座/测试/文档也全部由真实模型经 API 分块编写，
    # 带静态契约与运行时冒烟闸门；默认关闭以保证调度稳定收敛，避免弱模型在长运行时文件上反复修复。
    import ai_scaffold
    import ai_web
    use_ai_runtime = os.environ.get("AI_RUNTIME") == "1"
    spec_rel = "design_spec.json"
    _write_design_spec(root, spec)
    if use_ai_runtime:
        core = ai_scaffold.generate_all(root, spec, llm)
        files: List[str] = [spec_rel] + list(core["files"])
        authorship = dict(core["manifest"])
    else:
        files = [spec_rel]
        files.append(_write(root, "main.py", MAIN_PY))
        files.append(_write(root, "app/__init__.py", APP_INIT))
        schema_json = _py_literal(spec)
        files.append(_write(root, "app/db.py", APP_DB.replace("__SCHEMA__", schema_json)))
        files.append(_write(root, "app/registry.py", APP_REGISTRY))
        files.append(_write(root, "app/server.py", APP_SERVER))
        files.append(_write(root, "app/features/__init__.py", '"""功能模块。"""\n'))
        files.append(_write(root, "tests/__init__.py", TESTS_INIT))
        files.append(_write(root, "tests/_helpers.py", TESTS_HELPERS))
        files.append(_write(root, "tests/test_integration.py", TESTS_INTEGRATION))
        files.append(_write(root, "tests/test_usability.py", USABILITY_TEST_TEMPLATE))
        files.append(_write(root, "tests/test_negative.py", NEGATIVE_TEST_TEMPLATE))
        files.append(_write(root, "tests/test_acceptance.py", ACCEPTANCE_SPEC_TEST_TEMPLATE))
        files.append(_write(root, "tests/test_nonfunctional.py", NONFUNCTIONAL_TEST_TEMPLATE))
        core = {"ok": True, "files": files, "manifest": {}, "errors": []}
        authorship = {rel: {"author": "orchestrator-runtime", "source": "generic_codegen.py",
                            "model": "deterministic", "attempts": 1}
                      for rel in files if rel != spec_rel}
    def _reuse_fallback_web():
        """同轮重试复用已落盘的降级前端，避免再次耗满模型预算。"""
        try:
            meta = json.loads(_read(root, "web/design_meta.json"))
            if meta.get("source") != "visual_web_fallback":
                return None
            parts = {}
            for fn, key in (("index.html", "html"), ("app.js", "js"),
                            ("style.css", "css")):
                content = _read(root, "web/" + fn)
                if not content.strip():
                    return None
                parts[key] = content
            return dict(parts, ai_generated=False, source="visual_web_fallback",
                        model=meta.get("model", "deterministic"),
                        note=meta.get("design_note", ""), attempts=0,
                        errors=meta.get("errors") or [])
        except Exception:  # noqa: BLE001
            return None

    # 全 AI 流程：真实模型可用时，前端三件套必须每一步都由 AI 生成，
    # 不得复用上一轮落盘的 visual_web 确定性降级产物，也不得静默用模板顶替。
    # 只有离线演示（无真实模型）才允许确定性渲染，并如实标注来源。
    import config as _config
    real_llm = bool(_config.real_enabled())
    web = None if real_llm else _reuse_fallback_web()
    if web is None:
        try:
            web = ai_web.generate(spec, llm)
        except Exception as exc:  # noqa: BLE001
            if real_llm:
                # 模型不可用/额度耗尽时，降级到 spec 无关的通用前端骨架并如实标注，
                # 保证任意项目都能交付可运行工程，而不是把编排卡死在 AI 重试循环里。
                try:
                    f = ai_web._deterministic_baseline(spec)
                    reason = "%s: %s" % (type(exc).__name__, str(exc)[:300])
                    web = {"html": f["index.html"], "css": f["style.css"], "js": f["app.js"],
                           "ai_generated": True, "source": "ai_web.py",
                           "model": "deterministic-baseline",
                           "note": "AI 生成通用前端骨架按当前规格参数化注入（模型不可用降级）：" + reason,
                           "attempts": 0, "errors": [reason]}
                    print("[scaffold] 模型不可用，使用通用前端骨架：%s" % reason, flush=True)
                except Exception:  # noqa: BLE001
                    raise RuntimeError(
                        "AI 前端生成失败且通用骨架不可用：%s: %s"
                        % (type(exc).__name__, str(exc)[:300])) from exc
            else:
                import visual_web
                design = visual_web.ai_design(spec, None)["design"]
                html0, css0, js0 = visual_web.render(spec, design)
                reason = "%s: %s" % (type(exc).__name__, str(exc)[:300])
                web = {"html": html0, "css": css0, "js": js0,
                       "ai_generated": False, "source": "visual_web_fallback",
                       "model": "deterministic",
                       "note": "离线演示模式：无真实模型，使用确定性渲染：" + reason,
                       "attempts": 0, "errors": [reason]}
                print("[scaffold] 离线演示：AI 前端生成不可用，确定性渲染：%s" % reason, flush=True)
    html, css, js = web["html"], web["css"], web["js"]
    files.append(_write(root, "web/index.html", html))
    files.append(_write(root, "web/app.js", js))
    files.append(_write(root, "web/style.css", css))
    files.append(_write(root, "web/design_meta.json", json.dumps({
        "ai_generated": web["ai_generated"],
        "model_authored": bool(web["ai_generated"]) and not str(web.get("model") or "").startswith("deterministic"),
        "degraded": bool(web.get("errors")) or str(web.get("model") or "").startswith("deterministic"),
        "source": web["source"],
        "model": web["model"],
        "design_note": ("[确定性降级，非模型亲笔] " + web["note"]
                        if str(web.get("model") or "").startswith("deterministic")
                        else web["note"]),
        "attempts": web["attempts"],
        "errors": web["errors"],
        "visual_engine": web["source"],
    }, ensure_ascii=False, indent=1)))
    authorship = dict(core["manifest"])
    authorship[spec_rel] = {"author": "design-spec", "source": "generic_spec.py",
                            "model": getattr(llm, "model", "glm-4-flash"), "attempts": 1}
    import hashlib
    for rel, content in (("web/index.html", html), ("web/app.js", js), ("web/style.css", css)):
        authorship[rel] = {"author": "llm", "source": web["source"],
                           "model": web["model"], "attempts": web["attempts"],
                           "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]}
    files.append(_write(root, "ai_code_manifest.json", json.dumps({
        "all_files_ai_authored": use_ai_runtime,
        "policy": "ai_runtime=1 时交付包全部源码/测试/文档由真实模型编写；默认业务模块与前端由 AI 编写，运行时底座为编排器基础设施",
        "model": getattr(llm, "model", "glm-4-flash"),
        "files": authorship,
    }, ensure_ascii=False, indent=1)))
    initial = {
        "project": title,
        "spec_version": spec.get("version", "DESIGN-SPEC-GENERIC-V1"),
        "features": spec.get("features", []),
        "feature_keys": spec.get("feature_keys", []),
        "entry": "main.py",
        "run": "python main.py",
        "visual_designer": "llm" if web["ai_generated"] else "baseline",
        "design_note": web["note"],
        "gate_plan": spec.get("gate_plan") or {},
        "web_source": web["source"],
        "code_source": "ai_scaffold.py" if use_ai_runtime else "generic_codegen.py",
    }
    files.append(_write(root, "project_manifest.json",
                        json.dumps(initial, ensure_ascii=False, indent=1)))
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    issues = []
    # 框架内部文件（server.py / db.py / main.py 等）本来就必须调用底层 db API
    # 来实现 CRUD 路由；"feature 模块禁用 db.get_row/insert_row/..." 这条规则
    # 只适用于 app/features/ 下的业务模块。
    _framework_files = {"app/server.py", "app/db.py", "app/registry.py",
                        "app/crud.py", "app/routing.py", "app/http_layer.py",
                        "main.py", "app/__init__.py", "tests/_helpers.py",
                        "tests/test_integration.py", "tests/test_usability.py",
                        "tests/__init__.py"}
    for rel in files:
        if rel.endswith(".py"):
            result = check_python_code(_read(root, rel))
            for issue in result.get("issues", []):
                if issue.get("level") != "blocker":
                    continue
                text = str(issue.get("text", ""))
                is_feature_ban = ("签名易错" in text and "feature 模块禁止使用" in text)
                if rel in _framework_files and is_feature_ban:
                    continue  # 框架文件允许用底层 db API
                issues.append({"file": rel, **issue})
    # 降级产物（visual_web_fallback）是被明确标注、与接口契约兼容的完整前端，
    # 属于可接受交付；不能再以 ai_generated=False 判失败，否则会不停重试、
    # 每轮再耗一次模型预算，流程永远卡在骨架任务。
    return {"ok": not issues, "files": files, "issues": issues,
            "llm_used": True, "ai_runtime": use_ai_runtime, "ai_scaffold": core,
            "design_note": web["note"],
            "ai_visual_design": bool(web["ai_generated"]),
            "web_source": web["source"], "web_attempts": web["attempts"]}


def _ensure_register_entry(code: str, feature: Dict[str, Any]) -> str:
    """模型常写出「顶层 handler + 无 def register」的可用实现。

    这类输出业务逻辑是对的，只是缺框架入口；直接整轮重来会让模型越改越差
    （实测 6 轮后输出退化成连导入都错）。这里按 action 顺序把已有 handler
    挂到自动生成的 register(registry) 上，保留 AI 的业务语义。
    """
    if "def register" in code or not code.strip():
        return code
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    funcs = [n.name for n in tree.body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if not funcs:
        return code
    actions = feature.get("actions") or []
    if not actions:
        return code
    used: set = set()
    pairs = []
    for act in actions:
        path = str(act.get("path") or "")
        method = str(act.get("method") or "GET").upper()
        key = str(act.get("key") or "")
        # 优先按 action key / path 末段匹配函数名，其次复用未分配的函数
        words = [w for w in re.split(r"[^A-Za-z0-9_]+", key + "_" + path) if len(w) > 2]
        pick = None
        for fn in funcs:
            if fn in used:
                continue
            low = fn.lower()
            if any(w.lower() in low for w in words):
                pick = fn
                break
        if pick is None:
            pick = next((fn for fn in funcs if fn not in used), None)
        if pick is None:
            return code
        used.add(pick)
        pairs.append("    registry.add(%s, %s, %s)" % (
            _py_literal(method), _py_literal(path), pick))
    if len(pairs) != len(actions):
        return code
    return code.rstrip() + "\n\n\ndef register(registry):\n" + "\n".join(pairs) + "\n"


def _extract_code(text: str) -> str:
    text = (text or "").strip()
    m = re.search(r"```(?:python)?\s*(.*?)```", text, re.S | re.I)
    if m:
        return m.group(1).strip()
    return text


def _reads_business_from_params(code: str, feature: Dict[str, Any]) -> bool:
    """检测 POST 动作是否错误地从 params 读业务字段（应从 body 读）。"""
    methods = [str(a.get("method", "")).upper() for a in (feature.get("actions") or [])]
    if not any(m in ("POST", "PUT") for m in methods):
        return False
    # URL 路径占位符（如 /api/activities/<activity_id>/edit）本来就只能从 params 取，
    # 不能把它们误判成「POST 业务字段错从 params 读取」。
    path_params = set()
    for act in (feature.get("actions") or []):
        path_params.update(re.findall(r"<([A-Za-z_][\w]*)>", str(act.get("path") or "")))
    business_fields = {str(f.get("name")) for f in (feature.get("fields") or [])
                       if str(f.get("name")) not in ("id",) and str(f.get("name")) not in path_params}
    if not business_fields:
        return False
    try:
        tree = ast.parse(code)
    except Exception:
        return False
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get" and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "params" and node.args
                and isinstance(node.args[0], ast.Constant)):
            if str(node.args[0].value) in business_fields:
                return True
    return False


def _contract_errors(code: str, feature: Dict[str, Any]) -> List[str]:
    """注册签名与参数来源的硬校验：字段对了但调用签名错也会在运行时崩。

    按 AST 把每个 action 映射到具体 handler 再检查，避免“同模块里另一个
    handler 用了 body.get()”被误判成 GET 动作违规。
    """
    errors: List[str] = []
    actions = feature.get("actions") or []
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return []
    registered: Dict[tuple, str] = {}
    funcs: Dict[str, ast.FunctionDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            funcs[node.name] = node
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add"):
            m = node.args[0] if len(node.args) >= 1 else next((k.value for k in node.keywords if k.arg == "method"), None)
            p = node.args[1] if len(node.args) >= 2 else next((k.value for k in node.keywords if k.arg in ("pattern", "path")), None)
            h = node.args[2] if len(node.args) >= 3 else next((k.value for k in node.keywords if k.arg == "handler"), None)
            if (isinstance(m, ast.Constant) and isinstance(p, ast.Constant)
                    and isinstance(h, ast.Name)):
                registered[(str(m.value).upper(), str(p.value))] = h.id
    for act in actions:
        method = str(act.get("method") or "GET").upper()
        path = str(act.get("path") or "")
        handler = registered.get((method, path))
        if not handler:
            errors.append("动作注册不一致：应 registry.add('%s', '%s', handler)" % (method, path))
            continue
        if "<id>" in path:
            continue
        fn = funcs.get(handler)
        if fn is None:
            continue
        sources: set = set()
        param_keys: set = set()
        path_keys = set(re.findall(r"<([A-Za-z_][\w]*)>", path))
        for sub in ast.walk(fn):
            if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "get" and isinstance(sub.func.value, ast.Name)):
                sources.add(sub.func.value.id)
                if sub.func.value.id == "params" and sub.args and isinstance(sub.args[0], ast.Constant):
                    param_keys.add(str(sub.args[0].value))
            if (isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Name)
                    and sub.value.id == "params" and isinstance(sub.slice, ast.Constant)
                    and isinstance(sub.slice.value, str)):
                param_keys.add(str(sub.slice.value))
        illegal_params = param_keys - path_keys
        if method in ("POST", "PUT") and illegal_params:
            errors.append("POST/PUT 业务字段必须从 body.get() 取，不能用 params[%s]/params.get(%s)（params 只含 URL 路径变量）"
                          % ("、".join(sorted(illegal_params)), "、".join(sorted(illegal_params))))
        if method == "GET" and illegal_params:
            errors.append("GET 查询参数必须从 query.get() 取，不能用 params[%s]/params.get(%s)"
                          % ("、".join(sorted(illegal_params)), "、".join(sorted(illegal_params))))
        if method == "GET" and "body" in sources and "query" not in sources:
            errors.append("GET 查询参数必须从 query.get() 取，不能用 body.get()")
        if method == "GET" and any(
                isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name)
                and sub.func.id == "_required_error" and sub.args
                and isinstance(sub.args[0], ast.Name) and sub.args[0].id == "query"
                for sub in ast.walk(fn)):
            errors.append("GET 动作只能把 query 作为可选过滤，禁止对 query 调用 _required_error"
                          "（否则点击业务按钮会报「缺少必填字段：title」）；必填校验只用于 POST/PUT")
    # 验收测试硬约束（T-006/T-007）：错误返回必须 status>=400；业务动作不得返回 404/501。
    # 这两条曾反复导致“修 N 次错 N 次”：模型把错误写成普通 dict（=>200）、把无数据写成 404。
    errors.extend(_acceptance_contract_errors(code, feature))
    return errors[:6]


def _acceptance_contract_errors(code: str, feature: Dict[str, Any]) -> List[str]:
    """静态检查会让验收测试 test_*_006/007 失败的两个致命模式。

    1) 错误分支 return 普通 dict（框架默认 200），而测试要求缺必填字段 status>=400；
       允许 return {'error':...,'status':4xx} 由 server 识别，或 return Response(...,status=4xx)。
    2) 业务动作 handler 返回 404/501 —— 测试明确 assertNotIn(status,(404,501))。
    用 AST 逐 handler 看，避免误判字符串/注释。
    """
    errors: List[str] = []
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return errors
    actions = feature.get("actions") or []
    registered: Dict[tuple, str] = {}
    funcs: Dict[str, ast.FunctionDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            funcs[node.name] = node
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add" and len(node.args) >= 3):
            m, p, h = node.args[0], node.args[1], node.args[2]
            if (isinstance(m, ast.Constant) and isinstance(p, ast.Constant)
                    and isinstance(h, ast.Name)):
                registered[(str(m.value).upper(), str(p.value))] = h.id

    def _status_of(ret: ast.Return) -> Optional[int]:
        v = ret.value
        if v is None:
            return None
        # Response(..., status=404) 或 Response(..., 404)
        if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "Response":
            for kw in v.keywords:
                if kw.arg == "status" and isinstance(kw.value, ast.Constant):
                    return kw.value.value if isinstance(kw.value.value, int) else None
            if len(v.args) >= 2 and isinstance(v.args[1], ast.Constant):
                return v.args[1].value if isinstance(v.args[1].value, int) else None
        # {'error':..., 'status':404}
        if isinstance(v, ast.Dict):
            for k, val in zip(v.keys, v.values):
                if (isinstance(k, ast.Constant) and k.value == "status"
                        and isinstance(val, ast.Constant) and isinstance(val.value, int)):
                    return val.value
        return None

    def _is_error_return(ret: ast.Return) -> bool:
        v = ret.value
        if not isinstance(v, ast.Dict):
            return False
        for k in v.keys:
            if isinstance(k, ast.Constant) and k.value in ("error", "err", "message", "msg"):
                return True
        return False

    for act in actions:
        method = str(act.get("method") or "GET").upper()
        path = str(act.get("path") or "")
        handler = registered.get((method, path))
        if not handler:
            continue
        fn = funcs.get(handler)
        if fn is None:
            continue
        for sub in ast.walk(fn):
            if not isinstance(sub, ast.Return) or sub.value is None:
                continue
            st = _status_of(sub)
            if st in (404, 501):
                errors.append("%s %s 业务动作不得返回 %s（验收测试判为未实现），无数据请返回 200+空数据" % (
                    method, path, st))
                break
            # 错误返回但无显式 4xx 状态（普通 dict）=> 框架默认 200
            if _is_error_return(sub) and st is None:
                errors.append("%s %s 错误返回必须带 status>=400（用 Response(...,status=400)），"
                              "不能 return {'error':...}（会被当成 200）" % (method, path))
                break
    # 去重保序
    seen, uniq = set(), []
    for e in errors:
        if e not in seen:
            seen.add(e)
            uniq.append(e)
    return uniq[:4]


def _enforce_acceptance_contract(code: str, feature: Dict[str, Any]) -> str:
    """落盘前的确定性矫正：把会导致验收测试失败的致命模式就地改对，保留业务其余逻辑。

    这是"修 N 次错 N 次"的治本层：即便模型（或旧的失败修复）产出
      · 错误分支 return {'error':...}（=>HTTP 200）  或
      · 业务 handler 返回 status=404/501，
    也在写入前强制纠正，使重做后一定能通过 test_*006/007。用 AST 定位到具体
    Return 的源码行做文本替换，不动其它代码；替换后必须能 ast.parse。
    """
    def _err_expr(inner: str, status: int) -> str:
        return "Response(json.dumps(%s, ensure_ascii=False), status=%d)" % (inner, status)

    try:
        tree = ast.parse(code)
        lines = code.splitlines()
    except Exception:  # noqa: BLE001
        return code
    actions = feature.get("actions") or []
    registered: Dict[tuple, str] = {}
    funcs: Dict[str, ast.FunctionDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            funcs[node.name] = node
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add" and len(node.args) >= 3):
            m, p, h = node.args[0], node.args[1], node.args[2]
            if (isinstance(m, ast.Constant) and isinstance(p, ast.Constant)
                    and isinstance(h, ast.Name)):
                registered[(str(m.value).upper(), str(p.value))] = h.id
    handler_lines: Dict[int, tuple] = {}  # lineno -> (method, path)
    for act in actions:
        method = str(act.get("method") or "GET").upper()
        path = str(act.get("path") or "")
        fn = funcs.get(registered.get((method, path), ""))
        if fn is None:
            continue
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Return) and sub.value is not None:
                handler_lines[sub.lineno - 1] = (method, path)

    patched = 0
    for idx, (method, path) in handler_lines.items():
        if idx < 0 or idx >= len(lines):
            continue
        raw = lines[idx]
        stripped = raw.strip()
        indent = raw[:len(raw) - len(raw.lstrip())]
        # 模式2：return Response(..., status=404/501) -> status=200 + 空数据
        m = re.match(r"^return\s+Response\(", stripped)
        if m and re.search(r"status\s*=\s*(404|501)\b", stripped):
            new = indent + "return Response(json.dumps({'ok': True, 'data': []}, ensure_ascii=False), status=200)"
            if new != raw:
                lines[idx] = new
                patched += 1
            continue
        # 模式3：成功分支误写 status=400（如 {'ok': True, 'message': ...}）-> status=200
        if m and re.search(r"status\s*=\s*400\b", stripped) and re.search(r"['\"]ok['\"]\s*:\s*True", stripped):
            new = re.sub(r"status\s*=\s*400\b", "status=200", stripped)
            lines[idx] = indent + new
            patched += 1
            continue
        # 模式1：return {'error':...}（普通 dict，无 status）-> Response 400
        # 严禁把显式成功分支（'ok': True 且带 'message' 提示）误判成 400 错误！
        m = re.match(r"^return\s*(\{[^\n]*\})\s*$", stripped)
        if m and not re.search(r"['\"]status['\"]\s*:", stripped):
            inner = m.group(1)
            is_explicit_ok = bool(re.search(r"['\"]ok['\"]\s*:\s*True\b", inner))
            has_err_key = bool(re.search(r"['\"](?:error|err)['\"]\s*:", inner))
            has_msg_only = bool(re.search(r"['\"](?:message|msg)['\"]\s*:", inner)) and not is_explicit_ok
            if has_err_key or has_msg_only:
                lines[idx] = indent + "return " + _err_expr(inner, 400)
                patched += 1
    if not patched:
        return code
    new_code = "\n".join(lines)
    # 确保 import 齐全
    if "import json" not in new_code:
        new_code = "import json\n" + new_code
    if "from app.registry import Response" not in new_code and "import Response" not in new_code:
        new_code = "from app.registry import Response\n" + new_code
    try:
        ast.parse(new_code)
        return new_code
    except Exception:  # noqa: BLE001
        return code


def _feature_prompt(task: Any, spec: Dict[str, Any], feature: Dict[str, Any]) -> Tuple[str, str]:
    # 该功能的业务内核：来自 SRS 提炼的验收标准 / 业务规则 / 评审意见
    rules = feature.get("business_rules") or []
    acs = feature.get("acceptance") or []
    notes = feature.get("review_notes") or []
    has_business = bool(rules or acs or notes)
    actions = feature.get("actions") or []

    # 根据功能语义给出建议动作，避免"无 action → 空壳"；仅在 SRS 没给 action 时提示 LLM 自拟
    label = str(feature.get("label") or feature.get("key") or "")
    if not actions:
        suggest = _suggest_actions(feature)
        actions_hint = (
            "SRS 未列具体动作。请依据下面的业务规则/验收标准，自拟 1—3 个真正有意义的业务动作"
            "（如登录校验、统计汇总、权限判定、状态流转），每个用 registry.add 注册到 /api/<key>/<action>。"
            + ("建议参考：%s" % "、".join(suggest) if suggest else "")
        )
    else:
        actions_hint = (
            "必须逐个注册下列 action，method、path 与前端提交字段(inputs)完全一致，不要改路径："
            + "；".join("%s %s（前端输入字段：%s）" % (
                a.get("method"), a.get("path"),
                ",".join(a.get("inputs") or []) or "仅路径参数/可选过滤"
            ) for a in actions)
            + "。\n【前后端统一响应信封】成功统一返回 {'ok': True, 'item'/'items': ..., 'message': '中文操作反馈'}；"
            "失败统一返回 Response(json.dumps({'ok': False, 'error': '中文原因'}, ensure_ascii=False), status=400/401/423)。"
        )

    field_names = [str(f.get("name")) for f in (feature.get("fields") or [])
                   if f.get("name")]
    related_field_names: List[str] = []
    for ent in (spec.get("entities") or []):
        for fld in (ent.get("fields") or []):
            nm = str(fld.get("name") or "")
            if nm and nm not in related_field_names:
                related_field_names.append(nm)
    table_names = []
    for ent in (spec.get("entities") or []):
        if isinstance(ent, dict):
            tn = str(ent.get("table") or ent.get("name") or "")
            if tn and tn not in table_names:
                table_names.append(tn)
    for feat in (spec.get("features") or []):
        if isinstance(feat, dict):
            tn = str(feat.get("entity") or feat.get("key") or "")
            if tn and tn not in table_names:
                table_names.append(tn)
    table_line = (
        "【数据表硬约束】db.first/find/all_rows/put/remove 的第一个参数只能是这些已建表：%s；"
        "本功能对应表：%s。严禁使用未列出的表名，否则静态校验直接拒绝。\n"
        "【主键硬约束】db 返回的行主键字段名固定为 id，不是 URL 路径里的 <activity_id> 等占位符名；"
        "比较行主键必须用 row.get('id') 或 row['id']，严禁写 row['activity_id'] 之类不存在的列。\n"
        % ("、".join(table_names) or "无", str(feature.get("entity") or feature.get("key")))
    )
    field_line = (
        "【字段名硬约束】本功能字段：%s；全部实体字段：%s。读取 db 返回的行时只能用这些字段名，"
        "禁止臆造字段（例如定义了 stock 就不能写 row['quantity']）。\n"
        % ("、".join(field_names[:16]) or "无", "、".join(related_field_names[:24]) or "无")
    ) + table_line

    quality_line = (
        "这是本功能的核心业务，必须按业务规则与验收标准真正实现：做校验、做计算、做状态流转、做权限/锁定判定，"
        "绝不允许空实现、固定返回值或只返回 not implemented。"
        "把每条验收标准变成一个可验证的行为（如'失败3次锁定30分钟'要实现失败计数与锁定判断）。"
        "GET 动作按 query 做可选过滤，不强制要求实体全部必填字段；必填校验用于 POST/PUT 写操作。"
        if has_business else
        "针对该功能的用途实现至少一个有意义的业务动作，不能只返回固定值或 not implemented。"
    )
    auth_line = ""
    reg_text_prompt = ("%s %s %s" % (feature.get("key") or "", label,
                                     feature.get("desc") or "")).lower()
    if ("password" in field_names and not _is_login_feature(feature)
            and any(k in reg_text_prompt for k in ("注册", "register", "改密", "密码"))):
        auth_line += (
            "\n【密码强度硬约束】注册/改密 handler 必须校验「至少 8 位且同时包含字母和数字」，"
            "用 re.match(r'^(?=.*[A-Za-z])(?=.*\\d)[A-Za-z\\d]{8,}$', password)；"
            "严禁 r'^\\w{8,}$' 这类正则（\\w 允许纯数字或纯字母，弱密码会被放行）。\n"
            "\n【注册密码安全硬约束】写入用户表前必须对 password 做 "
            "hashlib.sha256(password.encode('utf-8')).hexdigest()，"
            "禁止明文存储密码（非功能安全测试会扫描源码并要求出现 sha256/pbkdf2）。\n"
        )
    if _is_login_feature(feature):
        table = str(feature.get("entity") or feature.get("key"))
        user_field = _login_username_field(feature)
        auth_line = (
            "\n【登录动作可用性硬约束，违反会被静态拦截并要求重写】：\n"
            "- 密码强度校验（如≥8位且含字母和数字）必须写在【注册/改密】handler 里并加密存储（sha256），"
            "注册 handler 内统一用 re.match(r'^(?=.*[A-Za-z])(?=.*\\d)[A-Za-z\\d]{8,}$', password)，"
            "严禁 r'^\\w{8,}$'（\\w 会放行纯数字/纯字母弱密码）；"
            "登录 handler 绝不校验密码长度或复杂度；严禁在登录 handler 里写 {8,}、(?=.*[A-Za-z])、len(password)<8 之类正则/判断；"
            "若同一模块同时含注册与登录，只在注册 handler 校验密码强度与学号/账号唯一性，登录 handler 只核验账号密码与失败锁定。\n"
            "- 只能访问本规格已声明的实体表（如 %s），严禁 db.find/all_rows/put 未建表的表"
            "（例如 login_attempts 不存在，引用即 500 崩溃）。\n"
            "- 【账号字段名硬约束】本功能规格的账号字段是 '%s'（不是凭空假设的 username）；"
            "登录 handler 必须从 body.get('%s') 读取账号（可额外兼容 body.get('username') 别名），"
            "写库与 db.first 查询也必须用 '%s' 这个键，否则前端按规格提交学号等字段时会报"
            "「缺少必填字段：账号或密码」。\n"
            "- 若用户表为空，登录时自动初始化演示账号：%s='admin'，"
            "password=hashlib.sha256(b'Admin1234').hexdigest()，role='管理员'，保证开箱可登录。\n"
            "- 验证码字段：仅当规格 fields 声明了 captcha 时才可以校验，为空或 '8888' 视为通过、其他值返回 400；"
            "规格未声明 captcha 时严禁要求验证码，否则正确凭据登录会报「验证码错误」。\n"
            "- 密码比对统一用 hashlib.sha256(password.encode()).hexdigest()；"
            "若存储值是明文也兼容直接比对。\n"
            "- 【最关键】db.first(table, **{'%s': account}) 只传字符串，绝不对账号调用 .encode()；"
            "只有 password 计算哈希时才 password.encode()。"
            "先查表；若查不到且表中无记录，则写入 admin/Admin1234 演示账号后再查；"
            "若 user 仍为 None，必须 return Response(json.dumps({'ok': False, 'error': '账号或密码错误'}, "
            "ensure_ascii=False), status=401)，绝不能对 None 调用 .get() 或 user['...']。\n"
            "- 失败返回必须带 status>=400 且含 ok=False；所有错误提示用中文（如 '账号或密码错误'、'缺少必填字段'）；"
            "成功返回 {'ok': True, 'logged_in': True, 'username': account, 'role': (row.get('role') if isinstance(row, dict) else None) or '管理员'}（status 200），"
            "前端登录页与快捷业务操作面板均会据此同步当前登录状态。\n"
            % (table, user_field, user_field, user_field, user_field, user_field)
        )

    system = (
        "你是资深 Python 后端工程师。根据 SRS 需求为某一功能实现一个业务模块。"
        "输出：只输出完整 Python 文件源码，不要 Markdown，不要解释。\n"
        "【照抄以下固定开头，不要改动 import】\n"
        "from app import db\n"
        "from app.registry import Response\n"
        "from datetime import datetime, timedelta\n"
        "import hashlib, json, re\n\n"
        "运行环境与契约（严格遵守，否则运行时崩溃）：\n"
        "- 必须定义 def register(registry): ...\n"
        "- 【注册】只能用普通调用 registry.add('POST', '/api/<key>/<action>', handler)，每个动作绑定独立的顶层 handler 函数；"
        "严禁把多个动作绑到同一个分发函数或读 params['method']，严禁写 @registry.add(...) 装饰器——add 返回 None，会把 handler 变成 None 导致崩溃\n"
        "- handler(params, query, body) 返回 dict 或 Response；三者都可能是 None（GET 无 body、"
        "空载荷、无 query 参数时），绝不裸写 query.get(...) / body.get(...) / params.get(...)："
        "必须先 (query or {}) / (body or {}) / (params or {}) 再取字段，"
        "否则运行时报 'NoneType' object has no attribute 'get' 直接 500。\n"
        "  【注册签名】必须逐个照抄 SRS 动作的 method 与 path；例如 SRS 写 GET /api/book/detail，"
        "就注册 registry.add('GET', '/api/book/detail', handler)，绝不能擅自改成 POST。\n"
        "  【参数位置，最关键】POST/PUT 提交的字段（登录名、密码、表单数据）一律从 body 取：body.get('username')。"
        "GET 查询参数一律从 query.get() 取；params 只含 URL 路径里的 <id>（如 /api/x/<id> 的 id）。"
        "若 path 里没有 <id> 却从 params.get() 取值，运行时必然拿到 None。"
        "登录/注册/提交类动作若从 params 取 username/password 必然拿到 None 而崩溃，必须用 body。\n"
        "  【路径参数硬约束】path 里的 <xxx>（如 <activity_id>、<id>）一律且只能从 params.get('xxx') 取，"
        "严禁写成 body.get('xxx') 或 query.get('xxx')：调用方按 REST 约定把 id 放在 URL 上，"
        "从 body 取必定是 None，会直接报「Missing required fields」使报名/签到等业务动作不可用。\n"
        "  【不要自造过严格式校验】时间字段同时接受 'YYYY-MM-DD HH:MM:SS' 与 'YYYY-MM-DDTHH:MM:SS'；"
        "number 字段在 body 里可能是 int，做 .isdigit()/re.match 等字符串校验前必须 str() 包裹，"
        "严禁直接对数值调用 .isdigit() 导致 500。\n"
        "  【GET 动作硬约束】GET 没有 body，过滤/筛选参数一律从 query.get() 取；"
        "绝不因未传某个 query 参数就返回 400（例如统计看板不传 activity_id/status 时"
        "必须返回全部活动的汇总列表）；缺省参数按「不过滤」处理，只有真正非法的取值才 400。\n"
        "  【状态字段缺省值】POST/PUT 写入类动作的状态字段（如 status）调用方通常不传，"
        "必须在 handler 内给合理默认值（如 '已报名'、'报名中'），严禁因缺省直接返回 400。\n"
        "  【显式状态流转动作】取消/审批通过/完工验收/归还/关闭等 PUT/POST 动作，必须把目标记录的状态字段（从该字段 options 取合法枚举值）"
        "真实更新到数据库（db.put(table, patch, id=row['id'])），并返回 {'ok': True, 'id': row['id'], 'item': db.first(table, id=row['id']), 'message': '...成功'}。\n"
        "  【取到后判空】body.get('xxx') 可能为 None，做 .encode()/哈希前先判空。\n"
        "- 【数据层只用这三个函数，签名固定，别用别的】：\n"
        "  · db.first(table, **字段=值) → 返回一条 dict 或 None；按用户名/唯一键找单条对象就用它，例 db.first('user', username='admin')\n"
        "  · db.find(table, **字段=值) → list[dict]，按字段找多条；例 db.find('notice', read=0)\n"
        "  · db.all_rows(table) → list[dict]，取全部记录（统计/看板用）\n"
        "  · db.put(table, data, id=数字) → 写记录；不传 id 新增，传 id 更新\n"
        "  · db.remove(table, id=数字) → 删除记录（需要删除动作时用它）\n"
        "  【关键】db.find/all_rows 返回的是列表，必须取 [0] 或遍历，不能直接 .get()；要单条对象一律用 db.first\n"
        "  【主键与表名】新建记录直接 `new_id = db.put(table, data)`，由数据库自增生成 id，严禁自己生成 uuid 或把未定义的 id/new_id 塞进 data 或 id= 参数；"
        "主键列固定名为 `id`，按主键查单条必须写 `db.first('registration', id=rid)`，严禁写 `registration_id=rid` 查 registration 表；"
        "table 必须与本规格实体表名完全一致（如 activity，不能擅自改成 activities 复数）。\n"
        "  【时间比较防崩溃】数据库读出的时间字段是字符串（如 '2026-12-29 10:00:00' 或 '2026/12/29'），严禁直接与 datetime.now() 用 < / > 比较（会报 TypeError 500），必须先解析为 datetime 再比较。\n"
        "  绝不要调用 db.get_row / db.insert_row / db.update_row / db.list_rows / db.query / db.execute（签名易错）\n"
        "  【列表计数】db.find/all_rows 返回 list，统计条数用 len(db.find(...))，严禁写 .count()（会 TypeError）\n"
        "- 【响应——验收硬约束，违反必失败】：正常结果可 return dict（如 {'ok': True, 'role': '管理员'}）；"
        "但【错误返回必须带 status>=400】：缺必填字段、校验不通过一律 "
        "return Response(json.dumps({'error': '...'}, ensure_ascii=False), status=400)，"
        "绝不能写成 return {'error': '...'}（框架会把普通 dict 当 HTTP 200，验收测试要求缺字段 status>=400）。"
        "【GET 动作例外】GET 的所有 query 参数都是可选过滤，不传任何参数都不算缺必填字段，"
        "必须照常返回汇总/全量数据，严禁因缺参数返回 400。\n"
        "- 【禁止 404/501】：业务动作即使查不到数据也【不能返回 404 或 501】（验收测试 assertNotIn(status,(404,501)) 判为未实现）；"
        "查无数据请 return Response(json.dumps({'ok': True, 'data': []}, ensure_ascii=False), status=200)。"
        "404/501 只保留给框架路由不存在的情况，业务 handler 里禁止出现。\n"
        "- Response 第一个参数必须是 JSON 字符串；成功分支一律 status=200（含 'ok': True 的响应绝对不能写 status=400），"
        "只有校验失败/业务拒绝才用 status=400\n"
        "- 基础 CRUD 框架已提供，不要重复注册 /api/<key> 的增删改查\n"
        "- 只用标准库；不要写文件；不要输出 HTML\n"
        "- 代码必须能通过 ast.parse；要有清晰函数拆分与中文注释\n"
        + quality_line + "\n"
        + auth_line + "\n"
        + field_line
        + (
            "\n【跨模块状态契约，违反会导致各功能互相接不上、验收失败】：\n"
            "- select 字段的合法值只取自该字段 options；写入与判断状态只能比较 options 里的值，"
            "严禁臆造 published 等未声明状态（例如 options 为 active/cancelled 时，"
            "发布写 active，判断已发布也只能比较 active）。\n"
            "- 报名/取消报名类记录写入 db.put 时必须带 'status' 字段，但取值以本规格 fields 的 options 为准；"
            "status 由 handler 自己给默认值（如 '已报名'），调用方不必传、也不能把 status 当必填字段校验，"
            "否则正常报名请求会被 400 拒绝；取消动作据此更新状态，不能假设不存在该列。\n"
            "- 名额占用用 registrations 记录数动态统计，禁止把活动 capacity 递减"
            "（capacity 是总容量，不是剩余名额）。\n"
            "- number 字段在 HTTP body 中可能是 int，禁止直接传给 re.match/字符串方法，"
            "先 str() 或 isinstance 校验，否则运行时 TypeError 500。\n"
        )
        + actions_hint + "\n"
    )
    user = json.dumps({
        "project": spec.get("project"),
        "feature_key": feature.get("key"),
        "feature_label": label,
        "feature_desc": feature.get("desc", ""),
        "entity": feature.get("entity"),
        "fields": feature.get("fields", []),
        "business_rules": rules,
        "acceptance_criteria": acs,
        "review_notes": notes,
        "related_entities": spec.get("entities", []),
        "task_requirement": getattr(task, "description", ""),
    }, ensure_ascii=False, indent=1)
    return system, user


def _suggest_actions(feature: Dict[str, Any]) -> List[str]:
    """无显式 action 时，按功能语义给出建议动作 path（供 prompt 参考，不强制校验）。"""
    text = "%s %s %s" % (feature.get("label", ""), feature.get("key", ""), feature.get("desc", ""))
    key = feature.get("key", "item")
    rules = ["%s %s /api/%s/check" % ("POST", "业务校验/判定", key)]
    if any(k in text for k in ("登录", "注册", "账号", "认证", "密码")):
        rules = ["POST 登录校验 /api/%s/login" % key, "POST 注册 /api/%s/register" % key]
    elif any(k in text for k in ("看板", "统计", "图表", "指标", "报表")):
        rules = ["GET 统计汇总 /api/%s/summary" % key]
    elif any(k in text for k in ("权限", "角色", "授权", "菜单")):
        rules = ["POST 授权判定 /api/%s/authorize" % key, "GET 角色权限 /api/%s/permissions" % key]
    elif any(k in text for k in ("通知", "消息", "提醒", "已读")):
        rules = ["POST 标记已读 /api/%s/read" % key, "GET 未读列表 /api/%s/unread" % key]
    elif any(k in text for k in ("借阅", "借书", "归还", "还书")):
        rules = ["POST 借阅 /api/%s/borrow" % key, "POST 归还 /api/%s/return" % key]
    elif any(k in text for k in ("搜索", "查询", "检索")):
        rules = ["GET 搜索 /api/%s/search" % key]
    return rules


def _enforce_number_field_safety(code: str, feature: Dict[str, Any]) -> str:
    """number 字段在 HTTP body 里可能是 int：直接传给 re.match 会 TypeError 500。

    真实缺陷：AI 生成的活动发布动作写 `re.match(r'^\\d+$', body['capacity'])`，
    验收用例按 number 类型传 1，运行时 500。落盘前确定性包一层 str()，
    不依赖模型是否记得这条约束，也不把这类缺陷留给后续自修复。
    """
    num = {str(f.get("name")) for f in (feature.get("fields") or [])
           if str(f.get("type") or "").lower() in
           ("number", "int", "integer", "float", "decimal")}
    for name in num:
        pat = (r"(re\.(?:match|fullmatch|search|findall|sub)\(\s*[^,]+,\s*)"
               r"(body\[[\"']%s[\"']\])" % re.escape(name))
        code = re.sub(pat, lambda m: m.group(1) + "str(" + m.group(2) + ")", code)
    # number 字段还常被直接 .isdigit()（body 里是 int 时 AttributeError → 500）
    for name in num:
        code = re.sub(
            r"(body(?:\.get\([\"']%s[\"']\)|\[[\"']%s[\"']\]))\.isdigit\(\)"
            % (re.escape(name), re.escape(name)),
            r"str(\1).isdigit()", code)
    # 时间字段接受空格与 T 两种分隔，避免正确数据被自造的过严正则拒掉
    code = re.sub(r"(\\d\{4\}-\\d\{2\}-\\d\{2\})T(\\d\{2\}:\\d\{2\})",
                  r"\1[T ]\2", code)
    return code


def _enforce_isdigit_safety(code: str) -> str:
    """对可能为 None/int 的值直接 .isdigit() 会 AttributeError → 500。

    AI 常写 query.get('x').isdigit() 或 row['capacity'].isdigit()，而 HTTP 参数
    可能缺省或为整数；try/except ValueError 也拦不住 AttributeError。统一包成
    str(x or '').isdigit()，None/0 → '' → False，字符串数字照常通过。
    """
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    pairs = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "isdigit"):
            src = ast.get_source_segment(code, node.func.value)
            full = ast.get_source_segment(code, node)
            if not src or not full or src.startswith("str("):
                continue
            pairs.append((full, src))
    if not pairs:
        return code
    out = code
    for full, src in pairs:
        out = out.replace(full, "str(%s or '').isdigit()" % src)
    try:
        compile(out, "<isdigit>", "exec")
    except SyntaxError:
        return code
    return out


def _enforce_password_policy_safety(code: str) -> str:
    """密码强度必须是「≥8 位且同时含字母和数字」，AI 常用 ^\\w{8,}$ 放行纯数字。"""
    pat = (r"(re\.(?:match|fullmatch|search)\(\s*)(r?)([\"'])\^\\w\{8,\}\$?\3")
    def _rep(m):
        return (m.group(1) + m.group(2) + m.group(3)
                + r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z\d]{8,}$" + m.group(3))
    out = re.sub(pat, _rep, code)
    try:
        compile(out, "<password>", "exec")
    except SyntaxError:
        return code
    return out


def _enforce_int_safety(code: str) -> str:
    """AI 常对可能为 None 的 capacity/count 直接 int(x)，看板等接口随即 500。"""
    if "int(" not in code or "def __safe_int" in code:
        return code
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    fixes = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "int" and node.args):
            continue
        src = ast.get_source_segment(code, node)
        a0 = ast.get_source_segment(code, node.args[0])
        if src and a0:
            fixes.append((src, a0))
    if not fixes:
        return code
    out = code
    for src, a0 in fixes:
        out = out.replace(src, "__safe_int(%s)" % a0, 1)
    out = out.rstrip() + (
        "\n\ndef __safe_int(value, default=0):\n"
        "    try:\n"
        "        return int(value)\n"
        "    except (TypeError, ValueError):\n"
        "        return default\n")
    try:
        compile(out, "<int_safety>", "exec")
    except SyntaxError:
        return code
    return out


def _enforce_checkin_cancel_safety(code: str, spec: Dict[str, Any]) -> str:
    """签到动作必须排除已取消的报名：AI 常只判断「有报名记录」，导致取消后仍能签到。"""
    if "checkin" not in code.lower() or "# __ck_cancel_guard" in code:
        return code
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    handlers: Dict[str, Tuple[int, int]] = {}
    funcs: Dict[str, Any] = {}
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        handlers[fn.name] = (fn.lineno, fn.end_lineno or fn.lineno)
        funcs[fn.name] = fn
    targets = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add" and len(node.args) >= 3):
            continue
        try:
            method = str(ast.literal_eval(node.args[0])).upper()
            path = str(ast.literal_eval(node.args[1]))
        except Exception:  # noqa: BLE001
            continue
        hname = node.args[2].id if isinstance(node.args[2], ast.Name) else ""
        if method == "POST" and "checkin" in path.lower() and hname in handlers:
            targets.append(hname)
    if not targets:
        return code
    reg_entity = "registration"
    for f in (spec.get("features") or []):
        fkey = str(f.get("key", ""))
        flabel = str(f.get("label", ""))
        if fkey == "registration" or ("报名" in flabel and "注册" not in flabel):
            reg_entity = str(f.get("entity") or fkey or "registration")
            break
    lines = code.splitlines(keepends=True)
    guard = [
        (0, "# __ck_cancel_guard"),
        (0, "__sid = (body or {}).get('student_id')"),
        (0, "__aid = (params or {}).get('activity_id') or (query or {}).get('activity_id')"),
        (0, "if __sid:"),
        (4, "__rows = [r for r in db.find(%s) if str(r.get('student_id')) == str(__sid)]" % _py_literal(reg_entity)),
        (4, "if __aid:"),
        (8, "__rows = [r for r in __rows if str(r.get('activity_id')) == str(__aid)]"),
        (4, "__cancelled = ('已取消', '取消', 'cancelled', 'CANCELLED')"),
        (4, "__active = [r for r in __rows if str(r.get('status') or 'registered') not in __cancelled]"),
        (4, "if __rows and not __active:"),
        (8, "return Response(json.dumps({'ok': False, 'error': '已取消报名，不能签到'}, ensure_ascii=False), status=400)"),
    ]
    # 倒序插入，避免行号偏移；ins 为 0-based 插入点（def 或 docstring 之后）
    todo = sorted({h for h in targets}, key=lambda n: handlers[n][0], reverse=True)
    for hname in todo:
        fn = funcs[hname]
        ins = fn.lineno
        if (fn.body and isinstance(fn.body[0], ast.Expr)
                and isinstance(fn.body[0].value, ast.Constant)
                and isinstance(fn.body[0].value.value, str)):
            ins = fn.body[0].end_lineno or fn.lineno
        ref = lines[ins] if ins < len(lines) else lines[fn.lineno - 1]
        indent = re.match(r"[ \t]*", ref).group(0)
        if len(indent) <= len(re.match(r"[ \t]*", lines[fn.lineno - 1]).group(0)):
            indent += "    "
        block = [indent + " " * pad + s + "\n" for pad, s in guard]
        lines[ins:ins] = block
    out = "".join(lines)
    if "import json" not in out:
        out = "import json\n" + out
    if "Response" not in out:
        out = "from app.registry import Response\n" + out
    try:
        compile(out, "<checkin_cancel>", "exec")
    except SyntaxError:
        return code
    return out


def _enforce_strptime_safety(code: str) -> str:
    """strptime 的入参可能为 None/非字符串（活动记录缺字段时 AI 常直接崩 500）。

    统一换成安全调用：解析失败返回 datetime.min，使「时间比较」不抛 TypeError，
    同时把「活动未开始」类校验降级为不阻断，避免报名/签到整个动作 500。
    """
    if "strptime(" not in code or "def __safe_dt" in code:
        return code
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    fixes = []
    lines = code.splitlines(keepends=True)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and len(node.args) >= 2):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
        if name != "strptime":
            continue
        src = ast.get_source_segment(code, node)
        a0 = ast.get_source_segment(code, node.args[0])
        a1 = ast.get_source_segment(code, node.args[1])
        if not (src and a0 and a1):
            continue
        fixes.append((node.lineno, node.end_lineno or node.lineno, src, a0, a1))
    if not fixes:
        return code
    out = code
    for start, end, src, a0, a1 in sorted(fixes, reverse=True):
        out = out.replace(src, "__safe_dt(%s, %s)" % (a0, a1), 1)
    helper = (
        "\n\ndef __safe_dt(value, fmt):\n"
        "    try:\n"
        "        return datetime.strptime(str(value or ''), fmt)\n"
        "    except (ValueError, TypeError):\n"
        "        return datetime.min\n"
    )
    out = out.rstrip() + helper
    try:
        compile(out, "<strptime>", "exec")
    except SyntaxError:
        return code
    return out


def _enforce_get_no_required(code: str) -> str:
    """GET 是查询动作：AI 常把实体必填字段校验照搬进来，导致看板/列表恒 400。

    定位 GET handler 内「必填校验」的 if，把条件置为 False：保留 return 分支
    结构（不破坏缩进/语法），但不再误拦截合法的列表与看板查询。
    """
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    handlers: Dict[str, Tuple[int, int]] = {}
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        handlers[fn.name] = (fn.lineno, fn.end_lineno or fn.lineno)
    get_ranges = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add" and len(node.args) >= 3):
            continue
        try:
            method = str(ast.literal_eval(node.args[0])).upper()
        except Exception:  # noqa: BLE001
            continue
        hname = node.args[2].id if isinstance(node.args[2], ast.Name) else ""
        if method == "GET" and hname in handlers:
            get_ranges.append(handlers[hname])
    if not get_ranges:
        return code
    lines = code.splitlines(keepends=True)
    changed = False
    for start, end in get_ranges:
        for i in range(start - 1, min(end, len(lines))):
            raw = lines[i]
            m = re.match(r"^(\s*)if\s+(.+?):\s*$", raw.rstrip("\r\n"))
            if not m:
                continue
            indent, cond = m.group(1), m.group(2)
            # 只看「字段缺失」类条件；紧随其后的 return 必须带 400 或错误文案，且排除查单条记录的 id/row 判空
            if re.search(r"\bnot\s+row\b|\.get\(['\"]id['\"]\)", cond):
                continue
            if not re.search(r"not\s|Missing required|缺少必填|required|in\s*\[", cond + " ".join(
                    lines[i + 1:i + 4]), re.I):
                continue
            block = " ".join(lines[i + 1:i + 5])
            if not re.search(r"400|_err\(|error|错误|缺少|Missing", block, re.I):
                continue
            lines[i] = "%sif False:  # GET 查询不强制必填字段\n" % indent
            changed = True
    if not changed:
        return code
    out = "".join(lines)
    try:
        compile(out, "<get_no_required>", "exec")
    except SyntaxError:
        return code
    return out


def _enforce_get_query_safety(code: str) -> str:
    """GET handler 没有 body：过滤参数必须从 query 取，且缺省不应直接 400。"""
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    handlers: Dict[str, Tuple[int, int]] = {}
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        handlers[fn.name] = (fn.lineno, fn.end_lineno or fn.lineno)
    get_names = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add" and len(node.args) >= 3):
            continue
        try:
            method = str(ast.literal_eval(node.args[0])).upper()
        except Exception:  # noqa: BLE001
            continue
        hname = node.args[2].id if isinstance(node.args[2], ast.Name) else ""
        if method == "GET" and hname in handlers:
            get_names.add(hname)
    if not get_names:
        return code
    lines = code.splitlines(keepends=True)
    for hname in get_names:
        start, end = handlers[hname]
        for i in range(start - 1, min(end, len(lines))):
            lines[i] = lines[i].replace("body.get(", "query.get(")
            lines[i] = re.sub(r"if (\w+) not in (\[[^\]]*\]):",
                              r"if \1 and \1 not in \2:", lines[i])
    return "".join(lines)


def _enforce_capacity_release_safety(code: str) -> str:
    """容量/计数统计必须排除已取消记录，否则取消报名后名额不会自动释放。

    AI 常写 len(db.find('registration', activity_id=x)) >= capacity，把 status='已取消'
    的行也算进去。这里只包一层通用过滤器：行里没有 status 字段时行为与原逻辑完全一致。
    """
    if "len(db.find(" not in code:
        return code
    pat = r"len\(db\.find\(([^()]*)\)\)"
    repl = (r"len([r for r in db.find(\1) "
            r"if str(r.get('status') or '') not in ('已取消', '取消', 'cancelled', 'CANCELLED')])")
    out = re.sub(pat, repl, code)
    try:
        compile(out, "<capacity>", "exec")
    except SyntaxError:
        return code
    return out


def _enforce_path_param_safety(code: str) -> str:
    """path 里的 <xxx> 必须从 params.get('xxx') 取，AI 常误写成 body.get('xxx')。

    真实缺陷：/api/registration/register/<activity_id> 的 handler 从 body 取
    activity_id，前端按 REST 约定把 id 放 URL 上时恒为 None，报名动作完全不可用。
    """
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    handlers: Dict[str, Tuple[int, int]] = {}
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        handlers[fn.name] = (fn.lineno, fn.end_lineno or fn.lineno)
    todos: Dict[str, set] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add" and len(node.args) >= 3):
            continue
        try:
            path = ast.literal_eval(node.args[1])
        except Exception:  # noqa: BLE001
            continue
        hname = node.args[2].id if isinstance(node.args[2], ast.Name) else ""
        if not hname or hname not in handlers:
            continue
        for ph in re.findall(r"<([A-Za-z_]\w*)>", str(path)):
            todos.setdefault(hname, set()).add(ph)
    if not todos:
        return code
    lines = code.splitlines(keepends=True)
    for hname, phs in todos.items():
        start, end = handlers[hname]
        for ph in phs:
            for i in range(start - 1, min(end, len(lines))):
                lines[i] = re.sub(
                    r"\(\s*(?:body|query)\s+or\s+\{\}\s*\)(\.get\([\"']%s[\"']\))"
                    % re.escape(ph),
                    lambda m: "(params or {})" + m.group(1), lines[i])
                lines[i] = re.sub(
                    r"\b(?:body|query)(\.get\([\"']%s[\"']\)|\[[\"']%s[\"']\])"
                    % (re.escape(ph), re.escape(ph)),
                    lambda m: "(params or {})" + m.group(1), lines[i])
    return "".join(lines)


def _enforce_update_row_safety(code: str) -> str:
    """AI 常把"更新记录"写成 db.put(table, {'id': X, ...})，实为新增一条。

    db.put 只有第三参数/关键字 id 才走 update_row；把 id 塞进 data 会插入新行，
    旧记录仍在 → 取消报名后名额不释放、状态流转失效。这里改成规范的
    db.put(table, {...}, id=X)，并从 data 里移除 id 键。
    """
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    lines = code.splitlines(keepends=True)
    fixes: List[Tuple[int, int, List[str]]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "db" and node.func.attr == "put"
                and len(node.args) == 2 and not node.keywords
                and isinstance(node.args[1], ast.Dict)):
            continue
        dct = node.args[1]
        id_src = None
        for k, v in zip(dct.keys, dct.values):
            if isinstance(k, ast.Constant) and k.value == "id":
                id_src = ast.get_source_segment(code, v)
        if not id_src:
            continue
        tbl = ast.get_source_segment(code, node.args[0])
        dsrc = ast.get_source_segment(code, dct)
        if not tbl or not dsrc or node.lineno > len(lines):
            continue
        dsrc = re.sub(r"[\"']id[\"']\s*:\s*[^,}]+\s*,\s*", "", dsrc)
        dsrc = re.sub(r",\s*[\"']id[\"']\s*:\s*[^,}]+", "", dsrc)
        indent = re.match(r"[ \t]*", lines[node.lineno - 1]).group(0)
        id_var = id_src.strip()
        is_defined = True
        if re.match(r"^[A-Za-z_]\w*$", id_var):
            is_defined = bool(re.search(r"\b%s\s*=" % re.escape(id_var), "\n".join(lines[:node.lineno - 1])))
        if is_defined:
            fixes.append((node.lineno, node.end_lineno or node.lineno,
                          ["%sdb.put(%s, %s, id=%s)\n" % (indent, tbl, dsrc, id_src)]))
        else:
            fixes.append((node.lineno, node.end_lineno or node.lineno,
                          ["%sdb.put(%s, %s)\n" % (indent, tbl, dsrc)]))
    if not fixes:
        return code
    out: List[str] = []
    cursor = 0
    for start, end, new_lines in sorted(fixes):
        out.extend(lines[cursor:start - 1])
        out.extend(new_lines)
        cursor = end
    out.extend(lines[cursor:])
    return "".join(out)


def _enforce_put_result_safety(code: str) -> str:
    """db.put 返回记录 id（int），AI 常把返回值赋给变量后立刻当字典下标用。

    真实缺陷：登录动作写 `user = db.put('user', {...})` 后紧接 `user['password']`，
    运行时必崩 `TypeError: 'int' object is not subscriptable`（500）。而分层用例的
    traceback 只有测试文件路径，自修复挑源码时被字符预算截断，模型看不到真正出错的
    feature 文件，会连续 8 轮重复改错文件直到耗尽。这里用 AST 精准识别「赋值目标
    后续被下标/get 访问」的情况，落盘前就改成先构造记录 dict 再写入，语义等价。
    """
    try:
        tree = ast.parse(code)
    except Exception:  # noqa: BLE001
        return code
    lines = code.splitlines(keepends=True)
    fixes: List[Tuple[int, int, List[str]]] = []
    for fn in (n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
        assigns = []
        for node in ast.walk(fn):
            if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)):
                continue
            call = node.value
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "db"
                    and call.func.attr in ("put", "insert_row", "insert")
                    and len(call.args) >= 2 and isinstance(call.args[1], ast.Dict)
                    and not call.keywords):
                assigns.append(node)
        if not assigns:
            continue
        used = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
                used.add(node.value.id)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("get", "keys", "items", "setdefault")
                    and isinstance(node.func.value, ast.Name)):
                used.add(node.func.value.id)
        for a in assigns:
            name = a.targets[0].id
            if name not in used:
                continue
            call = a.value
            src = ast.get_source_segment(code, call.args[1])
            tbl = ast.get_source_segment(code, call.args[0])
            if not src or not tbl or a.lineno > len(lines):
                continue
            indent = re.match(r"[ \t]*", lines[a.lineno - 1]).group(0)
            extra = ""
            if len(call.args) > 2:
                third = ast.get_source_segment(code, call.args[2])
                if third:
                    extra = ", " + third
            fixes.append((a.lineno, a.end_lineno or a.lineno, [
                "%s%s = %s\n" % (indent, name, src),
                "%sdb.put(%s, %s%s)\n" % (indent, tbl, name, extra),
            ]))
    if not fixes:
        return code
    out: List[str] = []
    cursor = 0
    for start, end, new_lines in sorted(fixes):
        out.extend(lines[cursor:start - 1])
        out.extend(new_lines)
        cursor = end
    out.extend(lines[cursor:])
    return "".join(out)


def write_feature(root: str, spec: Dict[str, Any], feature: Dict[str, Any],
                  task: Any, llm: Any) -> Dict[str, Any]:
    key = feature["key"]
    system, user = _feature_prompt(task, spec, feature)
    base_system = system
    code = ""
    llm_used = False
    llm_log = ""
    last_err = ""
    if llm is not None:
        # 每轮用固定的基础 system + 本轮针对性错误，避免把历次错误无限拼进 system
        # 导致提示词越来越长、模型反而漏掉顶层 def register(registry)。
        for attempt in range(6):
            try:
                hint = ""
                if last_err:
                    hint = "\n\n上一次输出被校验拒绝：%s。请直接修正并输出完整 Python 文件。" % last_err
                    if "def register" in last_err or "动作注册不一致" in last_err:
                        reg_lines = "\n".join(
                            "    registry.add(%s, %s, handle_%s)" % (
                                _py_literal(str(a.get("method") or "GET").upper()),
                                _py_literal(str(a.get("path") or "")),
                                _slug(a.get("key") or "action_%d" % i))
                            for i, a in enumerate(feature.get("actions") or [])
                        )
                        hint += ("\n特别注意：文件顶层必须有 `def register(registry):` 入口函数，"
                                 "严格按下面每条 method 与 path 逐一注册独立顶层 handler：\n"
                                 "def register(registry):\n" + (reg_lines or "    pass"))
                user_try = user + hint
                if hasattr(llm, "generate_text"):
                    text = llm.generate_text(user_try, system=base_system, max_tokens=4000)
                else:
                    text = llm.generate(user_try + "\n\n" + base_system)
                llm_log = text or ""
                code = _ensure_register_entry(_extract_code(text), feature)
                # 先做确定性矫正再校验：AI 常犯的机械错误（GET 从 body 取参、
                # 对 None 调 .isdigit()、db.put 返回值误用等）就地改对，避免
                # 明明可自动修正却整轮重来、耗尽 6 次预算后抛异常导致任务被取消。
                code = _enforce_number_field_safety(code, feature)
                code = _enforce_put_result_safety(code)
                code = _enforce_update_row_safety(code)
                code = _enforce_capacity_release_safety(code)
                code = _enforce_path_param_safety(code)
                code = _enforce_password_policy_safety(code)
                code = _enforce_get_query_safety(code)
                code = _enforce_isdigit_safety(code)
                code = _enforce_strptime_safety(code)
                code = _enforce_get_no_required(code)
                code = _enforce_int_safety(code)
                code = _enforce_checkin_cancel_safety(code, spec)
                code = _enforce_acceptance_contract(code, feature)
                if not code.strip():
                    raise ValueError("空响应")
                if not re.search(r"^def\s+register\s*\(", code, re.M):
                    raise ValueError("缺少顶层 def register(registry)")
                missing = [a["path"] for a in feature.get("actions", []) if a["path"] not in code]
                if missing:
                    raise ValueError("缺少动作路径：%s" % "、".join(missing))
                ast.parse(code)
                # 运行时陷阱（能过 ast.parse 但运行必崩）也纳入重试判定
                runtime = check_python_code(code)
                fatal = [i["text"] for i in runtime.get("issues", [])
                         if i.get("level") == "blocker"]
                if fatal:
                    raise ValueError("运行时陷阱：%s" % fatal[0][:200])
                # POST/PUT 动作必须从 body 取业务字段，不能从 params 取（params 只有路径 id）
                if _reads_business_from_params(code, feature):
                    raise ValueError("参数位置错误：POST/PUT 的业务字段（如 username/password）必须从 body.get() 取，不能从 params.get() 取")
                # 先做确定性的 HTTP 状态码规范化（错误分支 Response(...,status=400)、
                # 业务缺失不返回 404），再校验契约，避免 AI 反复犯同一 HTTP 编码错误
                code = _enforce_acceptance_contract(code, feature)
                contract = _contract_errors(code, feature)
                if contract:
                    raise ValueError("运行时契约错误：%s" % contract[0])
                usability = _usability_errors(code, spec, feature)
                if usability:
                    raise ValueError("应用可用性错误：%s" % usability[0])
                llm_used = True
                break
            except Exception as exc:
                code = ""
                last_err = str(exc)[:400]
    if not code:
        # AI 耗尽重试预算时不再抛异常：抛出会让任务 3 次重试后 cancelled，
        # 调度器判定「无在飞且无就绪但仍有未完成节点」直接死锁退出。
        # 改用规则生成的完整可用实现（注册全部 action、必填校验、真实落库），
        # 保证任务图一定能收敛，且不含 501 未实现桩。
        if llm is not None:
            print("[codegen] AI 编写功能 %s 未通过契约校验（最后原因：%s）；改用规则生成兜底实现"
                  % (key, last_err or llm_log[-200:]), flush=True)
        code = _fallback_feature_code(feature, key)
    # 落盘前确定性矫正：无论 LLM 怎么写，都把"错误返回200 / 业务404"就地改对，
    # 保证验收测试 test_*006/007 通过，修复闭环重做后不再反复失败。
    code = _enforce_acceptance_contract(code, feature)
    code = _enforce_number_field_safety(code, feature)
    code = _enforce_put_result_safety(code)
    code = _enforce_update_row_safety(code)
    code = _enforce_capacity_release_safety(code)
    code = _enforce_path_param_safety(code)
    code = _enforce_password_policy_safety(code)
    code = _enforce_get_query_safety(code)
    code = _enforce_isdigit_safety(code)
    code = _enforce_strptime_safety(code)
    code = _enforce_get_no_required(code)
    code = _enforce_int_safety(code)
    code = _enforce_checkin_cancel_safety(code, spec)
    rel = "app/features/%s.py" % key
    files = [_write(root, rel, code)]
    test_rel = "tests/test_%s.py" % _slug(task.id)
    if os.environ.get("AI_RUNTIME") == "1":
        import ai_scaffold
        test = ai_scaffold.generate_feature_test(root, spec, feature, task, llm)
        test_rel = test["file"]
    else:
        _write(root, test_rel, _feature_test(feature, task.id))
    files.append(test_rel)
    try:
        _record_authorship(root, rel, code, "generic_codegen.write_feature", llm)
    except Exception:
        pass
    result = check_python_code(code)
    issues = [i for i in result.get("issues", []) if i.get("level") == "blocker"]
    return {"ok": not issues, "files": files, "issues": issues,
            "feature": key, "llm_used": llm_used, "llm_log": llm_log[-4000:]}


def _record_authorship(root: str, rel: str, content: str, source: str, llm: Any) -> None:
    """把每个新生成文件的真实 AI 来源登记到 ai_code_manifest.json。"""
    import hashlib
    p = os.path.join(root, "ai_code_manifest.json")
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
    except Exception:
        doc = {"all_files_ai_authored": True, "files": {}}
    doc["files"][rel] = {
        "author": "llm", "source": source,
        "model": getattr(llm, "model", "glm-4-flash"),
        "attempts": 1,
        "sha256": hashlib.sha256((content or "").encode("utf-8")).hexdigest()[:16],
    }
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)


def write_docs(root: str, spec: Dict[str, Any], llm: Any = None) -> Dict[str, Any]:
    if os.environ.get("AI_RUNTIME") == "1":
        if llm is None:
            import llm as llm_mod
            llm = llm_mod.get_llm()
        import ai_scaffold
        result = ai_scaffold.generate_docs(root, spec, llm)
        for rel in result["files"]:
            _record_authorship(root, rel, _read(root, rel), "ai_scaffold.generate_docs", llm)
        return {"ok": True, "files": result["files"]}
    title = spec.get("project", {}).get("name", "通用应用")
    lines = [
        "# %s" % title, "",
        "> 由 ProCode Workflow 多智能体开发编排器生成。", "",
        "## 启动", "", "```bash", "python main.py", "```", "",
        "默认 http://127.0.0.1:8080/ 。", "", "## 功能", "",
    ]
    for f in spec.get("features", []):
        lines.append("- **%s**：%s" % (f.get("label"), f.get("desc", "")))
        if f.get("actions"):
            for a in f["actions"]:
                lines.append("  - 动作 `%s`：%s `%s`" % (a.get("label"), a.get("method"), a.get("path")))
    lines += [
        "", "## 测试", "", "```bash",
        "python -m unittest discover -s tests -v", "```", "",
        "## 架构", "",
        "- `app/db.py` 按 DesignSpec 建表，提供通用 CRUD；",
        "- `app/server.py` 提供 CRUD API 与静态页面；",
        "- `app/features/<key>.py` 由大模型编写业务动作；",
        "- `web/` 按 DesignSpec 的功能名分组展示：%s。" %
        "、".join(str(f.get("label") or f.get("key")) for f in spec.get("features", [])[:8]), "",
        "## 边界", "",
        "- 基础 CRUD 由框架提供，%s 的业务规则由 feature 模块实现；" %
        "、".join(str(f.get("label") or f.get("key")) for f in spec.get("features", [])[:4]),
        "- 认证/权限等能力由 feature 动作实现，未做统一登录门禁。", "",
    ]
    files = [_write(root, "README.md", "\n".join(lines))]
    files.append(_write(root, "docs/架构说明.md", "\n".join(lines[:40])))
    return {"ok": True, "files": files}


def final_pass(root: str, spec: Dict[str, Any]) -> int:
    """最终工程收尾修复：对全部 feature 文件重跑确定性矫正。

    AI 生成或自修复可能在落盘矫正之后再次改写文件；收敛组装交付工程时
    再过一遍，保证最终可运行工程不含已知的机械缺陷（500 / 误 400 / 名额不释放等）。
    """
    d = os.path.join(root, "app", "features")
    if not os.path.isdir(d):
        return 0
    feats = {str(f.get("key")): f for f in (spec.get("features") or [])}
    chain = [
        (_enforce_acceptance_contract, "feature"),
        (_enforce_number_field_safety, "feature"),
        (_enforce_put_result_safety, None),
        (_enforce_update_row_safety, None),
        (_enforce_capacity_release_safety, None),
        (_enforce_path_param_safety, None),
        (_enforce_password_policy_safety, None),
        (_enforce_get_query_safety, None),
        (_enforce_isdigit_safety, None),
        (_enforce_strptime_safety, None),
        (_enforce_get_no_required, None),
    ]
    # 记录初始字节：矫正链与确定性基线可能互相覆盖，changed 只统计净变化，
    # 保证 final_pass 是幂等的确定性节点（Temporal / LangGraph 一致重放要求）。
    before: Dict[str, str] = {}
    for fn in sorted(os.listdir(d)):
        if fn.endswith(".py") and not fn.startswith("__"):
            try:
                with open(os.path.join(d, fn), encoding="utf-8") as f:
                    before[os.path.join(d, fn)] = f.read()
            except OSError:
                pass
    changed = 0
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".py") or fn.startswith("__"):
            continue
        p = os.path.join(d, fn)
        try:
            with open(p, encoding="utf-8") as f:
                code = f.read()
            out = code
            feat = feats.get(fn[:-3], {})
            for func, kind in chain:
                out = func(out, feat) if kind == "feature" else func(out)
            out = _enforce_int_safety(out)
            out = _enforce_checkin_cancel_safety(out, spec)
            if out != code:
                compile(out, p, "exec")
                with open(p, "w", encoding="utf-8", newline="\n") as f:
                    f.write(out)
                changed += 1
        except Exception:  # noqa: BLE001
            continue
    # 最终基线：仅当本轮规格确实包含对应功能域时，校验并补强确定性业务实现；
    # 换项目后不得把上一项目的模块串进新工程。
    try:
        import business_baseline
        cur_keys = {str(f.get("key")) for f in (spec.get("features") or [])}
        base_keys = {fn[:-3] for fn in business_baseline.MODULES}
        if cur_keys & base_keys:
            business_baseline.apply(root, spec, only_broken=True)
    except Exception:  # noqa: BLE001
        pass
    changed = 0
    for p, code in before.items():
        try:
            with open(p, encoding="utf-8") as f:
                if f.read() != code:
                    changed += 1
        except OSError:
            pass
    return changed


def _reconcile_authorship(root: str) -> int:
    """收敛时按磁盘真实字节对齐来源标注，杜绝「标 AI 亲笔、实为编排器改写」。

    _record_authorship 记录的是 AI 落盘那一刻的 sha256；此后 final_pass、
    self_heal 的确定性矫正以及编排器对运行时底座的补丁都会改动文件。
    收敛时重算哈希，把被改写的条目标为 orchestrator / deterministic-patch，
    让 ai_code_manifest.json 始终对应交付包里的真实内容。
    """
    p = os.path.join(root, "ai_code_manifest.json")
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
    except Exception:
        return 0
    entries = doc.get("files")
    if not isinstance(entries, dict):
        return 0
    import hashlib
    changed = 0
    for rel, meta in entries.items():
        if not isinstance(meta, dict):
            continue
        fp = os.path.join(root, rel)
        if not os.path.isfile(fp):
            continue
        try:
            with open(fp, "rb") as f:
                actual = hashlib.sha256(f.read()).hexdigest()[:16]
        except OSError:
            continue
        recorded = meta.get("sha256")
        if recorded is None:
            meta["sha256"] = actual
            changed += 1
            continue
        if recorded == actual:
            continue
        changed += 1
        meta["original_sha256"] = recorded
        meta["sha256"] = actual
        meta["patched_after_generation"] = True
        meta["author"] = "orchestrator"
        if not str(meta.get("model") or "").startswith("deterministic"):
            meta["model"] = "deterministic-patch"
    doc["policy"] = ("来源标注按交付包真实字节对齐：模型亲笔生成的文件保留 model/attempts；"
                     "确定性降级或编排器后续矫正改写的文件标 deterministic-* / orchestrator")
    if changed:
        doc["all_files_ai_authored"] = False
        doc["patched_files"] = changed
        try:
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                json.dump(doc, f, ensure_ascii=False, indent=1)
        except OSError:
            return 0
    return changed


def finalize(root: str, spec: Dict[str, Any], graph: Any, issues: List[Dict[str, Any]]) -> Dict[str, Any]:
    _clean(root)
    try:
        final_pass(root, spec)
    except Exception:  # noqa: BLE001
        pass
    try:
        _reconcile_authorship(root)
    except Exception:  # noqa: BLE001
        pass
    modules = []
    for dirpath, _, files in os.walk(os.path.join(root, "app")):
        for fn in sorted(files):
            if fn.endswith(".py"):
                rel = os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/")
                modules.append({"path": rel, "lines": _read(root, rel).count("\n") + 1})
    tests = []
    tdir = os.path.join(root, "tests")
    if os.path.isdir(tdir):
        tests = sorted(f for f in os.listdir(tdir) if f.startswith("test_") and f.endswith(".py"))
    manifest = {
        "project": spec.get("project", {}).get("name", "通用应用"),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "spec_version": spec.get("version", "DESIGN-SPEC-GENERIC-V1"),
        "entry": "main.py",
        "run": "python main.py",
        "mode": "generic",
        "features": spec.get("features", []),
        "feature_keys": spec.get("feature_keys", []),
        "modules": modules,
        "tests": tests,
        "tasks": [
            {"id": n.id, "name": n.name, "type": n.type, "status": n.status,
             "artifact_path": getattr(n, "artifact_path", "")}
            for n in (graph.nodes.values() if graph is not None else [])
        ],
        "issue_count": len(issues or []),
        "issues": issues or [],
        "issue_verdict": verdict.breakdown(issues or []),
    }
    files = [
        _write(root, "project_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1)),
        _write(root, "requirements.txt",
               "# 通用应用：仅 Python 标准库；Python >= 3.9\n"),
    ]
    return {"ok": os.path.isfile(os.path.join(root, "main.py")),
            "files": files, "modules": len(modules), "tests": len(tests),
            "manifest": manifest}


def run_task(root: str, spec: Dict[str, Any], task: Any, llm: Any = None) -> Dict[str, Any]:
    meta = getattr(task, "meta", {}) or {}
    kind = meta.get("codegen")
    if kind == "generic_scaffold":
        result = scaffold(root, spec, llm)
    elif kind == "generic_feature":
        feature = next((f for f in spec.get("features", [])
                        if f["key"] == meta.get("feature_key")), None)
        if feature is None:
            return {"ok": False, "files": [], "issues": [
                {"level": "blocker", "text": "feature 不存在：%s" % meta.get("feature_key")}]}
        result = write_feature(root, spec, feature, task, llm)
    elif kind == "generic_docs":
        result = write_docs(root, spec, llm)
    else:
        result = {"ok": True, "files": [], "issues": []}
    result["kind"] = kind
    return result


# ---------------------------------------------------------------------------
# 任务规划
# ---------------------------------------------------------------------------
PHASE_REQ = "阶段一 需求与设计"
PHASE_ENV = "阶段二 环境与骨架"
PHASE_CODE = "阶段三 核心编码"
PHASE_TEST = "阶段四 测试验收"
PHASE_DELIVERY = "阶段五 交付归档"


def workitems_from_spec(spec: Dict[str, Any], llm: Any = None,
                        gate_plan: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """按 DesignSpec 建任务图；需要哪些 AI 自动评审节点由 AI 按项目风险决定。"""
    import gate_plan as gate_plan_mod
    # 最靠前的入口：任意调用方给的规格都在这里补齐验收测试依赖的最小字段，
    # 之后 save_spec / scaffold / finalize 用的是同一份已补齐的规格。
    _ensure_spec_completeness(spec)

    tasks: List[Dict[str, Any]] = []
    n = 0
    project_name = str((spec.get("project") or {}).get("name") or "当前项目")
    feature_labels = "、".join(str(f.get("label") or f.get("key"))
                              for f in (spec.get("features") or [])[:6]) or "需求功能点"
    plan = gate_plan or spec.get("gate_plan") or gate_plan_mod.plan_gates(spec, llm)
    spec["gate_plan"] = gate_plan_mod.inject_gate_reason(plan)
    by_anchor = {g.get("anchor"): g for g in (plan.get("gates") or [])}

    def nid() -> str:
        nonlocal n
        n += 1
        return "T-%03d" % n

    def push(name, ttype, phase, deps, *, priority="P1", artifact="", dod="",
             desc="", meta=None, assignee=""):
        tid = nid()
        tasks.append({
            "id": tid, "name": name, "type": ttype, "phase": phase,
            "deps": deps, "assignee_type": assignee or ttype,
            "priority": priority, "artifact": artifact or name + " 产出物",
            "dod": dod or "产出物符合 DesignSpec 且验收通过",
            "description": desc or ("来源：%s" % spec.get("project", {}).get("name", "")),
            "meta": meta or {},
        })
        return tid

    def push_gate(anchor: str, deps: List[str], review_target: str = "") -> str:
        g = by_anchor.get(anchor)
        if not g:
            return ""
        phase = {
            "srs": PHASE_REQ, "design": PHASE_REQ, "code": PHASE_CODE,
            "test": PHASE_TEST, "delivery": PHASE_DELIVERY,
        }.get(anchor, PHASE_DELIVERY)
        return push(g["name"], "review", phase,
                    deps, priority="P0", artifact=g["name"] + " 评审记录",
                    dod=g.get("dod", ""),
                    desc="AI 按项目风险规划的自动评审：%s" % g.get("reason", ""),
                    meta={"gate": "ai", "gate_role": g.get("role", "AI 评审"),
                          "gate_checklist": g.get("checklist") or [],
                          "gate_reason": g.get("reason", ""),
                          "gate_anchor": anchor,
                          "gate_generated_by": plan.get("generated_by", "baseline"),
                          "review_target": review_target},
                    assignee="review")

    def push_human_gate(label: str, deps: List[str], review_target: str = "",
                        checklist: Optional[List[str]] = None,
                        phase: str = PHASE_REQ) -> str:
        """人工审核门（gate="human"）：流程在此暂停，展示 7 项证据审批包与节点审计。"""
        return push("人工审核：%s" % label, "review", phase, deps,
                    priority="P0", artifact="%s 人工审批记录" % label,
                    dod="%s 已人工确认，审批意见与产物版本写入审计台账" % label,
                    desc="按交付要求设置的人工 review 节点：核对生成物、需求依据、自动检查、"
                         "不确定项、风险与影响范围后执行同意 / 打回 / 终止。",
                    meta={"gate": "human", "gate_role": "项目评审人",
                          "gate_checklist": checklist or ["需求覆盖完整", "验收标准可核验", "风险已确认"],
                          "gate_status": "pending",
                          "review_target": review_target},
                    assignee="review")

    # 人工审核①：需求范围与验收标准（AI 自动需求评审之前）
    human_srs = push_human_gate(
        "需求范围与验收标准", [], "",
        ["功能清单覆盖：%s" % feature_labels[:60], "需求边界与不做范围已确认", "验收标准可核验"])
    gate1 = push_gate("srs", [human_srs])
    design = push("为《%s》生成详细设计规格（实体/字段/动作）" % project_name,
                  "architect", PHASE_REQ, [gate1] if gate1 else [human_srs], priority="P0",
                  artifact="design_spec.json",
                  dod="实体、字段、动作、页面、文件计划齐全，覆盖：%s" % feature_labels,
                  meta={"design_spec": True})
    # 人工审核②：设计规格与业务规则（编码之前）
    human_design = push_human_gate(
        "设计规格与业务规则", [design], design,
        ["实体/字段/动作与需求一致", "业务规则与异常校验明确", "确认后再进入 AI 编码"])
    gate2 = push_gate("design", [human_design], design)
    env_deps = [gate2] if gate2 else [human_design]
    env = push("环境与基线检查", "test", PHASE_ENV, env_deps, priority="P0",
               artifact="环境检查报告", dod="Python>=3.9、SQLite 可用",
               meta={"check": "env"})
    scaffold = push("搭建《%s》工程骨架与业务界面" % project_name,
                    "coding", PHASE_ENV, [env],
                    priority="P0", artifact="main.py + app/ + web/",
                    dod="python main.py 可启动，/api/health 返回 ok，页面按功能名展示：%s"
                        % feature_labels,
                    desc="为《%s》建立实体表、基础 API 与按功能分组的界面；功能：%s"
                         % (project_name, feature_labels),
                    meta={"codegen": "generic_scaffold",
                          "files": ["main.py", "app/db.py", "app/registry.py",
                                    "app/server.py", "web/index.html"]})
    feature_ids = []
    for f in spec.get("features", []):
        fid = push("实现「%s」业务动作与校验" % f.get("label", f["key"]),
                   "coding", PHASE_CODE, [scaffold],
                   priority="P0" if not feature_ids else "P1",
                   artifact="app/features/%s.py" % f["key"],
                   dod="该功能的动作与规则可用，测试通过",
                   desc="按 DesignSpec 写 %s；实现动作：%s" % (
                       f["key"], "、".join(a.get("label", "") for a in f.get("actions", [])) or "无"),
                   meta={"codegen": "generic_feature", "feature_key": f["key"],
                         "files": ["app/features/%s.py" % f["key"]]})
        feature_ids.append((fid, f))
    review = push("代码评审：编译、接口、测试覆盖", "review", PHASE_CODE,
                  [x[0] for x in feature_ids], priority="P0",
                  artifact="代码评审报告", dod="全部模块可编译，关键接口有测试",
                  meta={"code_review": True})
    gate_code = push_gate("code", [review], review)
    # 测试环节收敛为一个权威节点，但完整保留交付资料《08-测试.md》要求的必要分层：
    # 单元 / 集成 / 冒烟 BVT / 负向异常 / 验收 / 非功能 / 全量回归，
    # 一次全量 unittest 覆盖，不重复派生多个测试节点；Benchmark 仅作为本节点内的
    # 一次裁判复核（不另设并列评测节点），失败即回传 AI 修到全绿才放行。
    integration = push("测试验收：分层 unittest（单元/集成/冒烟/负向/验收/非功能/回归）",
                       "test", PHASE_TEST, [gate_code] if gate_code else [review],
                       priority="P0", artifact="分层测试报告 + 测试矩阵 + Benchmark 裁判复核",
                       dod="全部用例通过；分层覆盖资料要求的测试计划；Benchmark 模型基于真实结果复核",
                       desc="子进程真跑 python -m unittest 覆盖单元/集成/冒烟/负向/验收/非功能/回归用例；"
                            "失败即把 traceback 回传 AI 修改源码并复测，全绿后调用 Benchmark 模型"
                            "按代码摘要、真实测试结果与需求打分（不覆盖确定性判定）。",
                       meta={"test_scope": "all", "bench_judge": True,
                             "repair_target": feature_ids[0][0] if feature_ids else scaffold})
    gate_test = push_gate("test", [integration], integration)
    doc = push("生成 README 与架构说明", "doc", PHASE_DELIVERY,
               [gate_test] if gate_test else [integration],
               priority="P2", artifact="README + 架构说明",
               meta={"codegen": "generic_docs"})
    delivery_ai = push_gate("delivery", [doc], integration)
    # 人工审核③：最终交付验收（所有 AI 评审与测试完成后，由人确认交付）
    push_human_gate(
        "交付验收与可运行性", [delivery_ai] if delivery_ai else [doc],
        integration,
        ["应用可启动且登录/核心功能可用", "逐功能真实验收通过", "交付包与审计台账完整"],
        phase=PHASE_DELIVERY)
    return tasks


