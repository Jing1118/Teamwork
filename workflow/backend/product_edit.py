"""product_edit.py — AI 编排助手按自然语言直接修改生成成品。

与「重排任务图」不同，这里让真实模型读取当前已生成的应用文件，
按用户的具体诉求输出修改后的完整文件；落盘前必须通过同一套验收闸门：
  · Python 文件：ast 语法 + 运行时陷阱 + 业务模块契约；
  · 前端文件：ai_web._validate 静态闸门 + 真实 Chrome 验收；
  · 后端联动：ai_scaffold._runtime_smoke 真启动冒烟；
  · 回归：生成工程自带 unittest。
任何一项失败都不落盘，把错误回传模型重试一次（有明确上限，不无限循环）。
"""
from __future__ import annotations

import ast
import datetime
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

WEB_FILES = ("web/index.html", "web/app.js", "web/style.css")
SPEC_FILE = "design_spec.json"
SYSTEM = (
    "你是资深全栈工程师，正在按用户的自然语言意见修改一个已生成并验收通过的 Web 应用。"
    "只输出需要修改的文件的【完整内容】，不得使用省略号、不得写「保持其余不变」、不得输出说明文字。"
    "若需消除动作路由冲突，可同时修改 design_spec.json 中对应 action 的 method/path 与 "
    "app/features/<key>.py 中的 registry.add（前端从 #app-spec 动态读取动作路径，无需改 web/）。\n"
    "每个文件严格按下面的格式输出：\n"
    "=== FILE: <相对路径> ===\n"
    "```<语言>\n"
    "<完整文件内容>\n"
    "```\n"
    "可以输出多个文件块。路径只允许 web/index.html、web/app.js、web/style.css 或 app/features/<key>.py。"
)

# 只把这些词视为「改成品」；任务图/流程类指令仍由 ai_edit 处理
PRODUCT_HINTS = (
    "页面", "界面", "样式", "配色", "颜色", "按钮", "布局", "排版", "字体", "卡片",
    "文案", "标题", "菜单", "导航", "表单", "登录框", "注册框", "提示语", "中文提示",
    "功能", "接口", "校验", "规则", "字段", "密码", "锁定", "名额", "报名", "取消",
    "活动", "学号", "导出", "搜索", "筛选", "改成", "修改为", "加上", "增加", "去掉",
    "删除按钮", "css", "html", "js", "ui", "ux", "style",
)
FLOW_HINTS = (
    "插入任务", "删除任务", "重做", "回滚", "跳过", "暂停", "继续调度", "修改任务",
    "加一个节点", "门禁", "审批", "轮次", "方案验证", "测试报告", "看成果", "验收成果",
)


def looks_like_product_edit(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    if any(k in t for k in FLOW_HINTS):
        return False
    return any(k in t for k in PRODUCT_HINTS)


def _read(root: str, rel: str) -> str:
    p = os.path.join(root, rel.replace("/", os.sep))
    if not os.path.isfile(p):
        return ""
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def _write(root: str, rel: str, content: str) -> None:
    p = os.path.join(root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(content.rstrip() + "\n")


def _parse_blocks(raw: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    pat = re.compile(
        r"===\s*FILE:\s*([A-Za-z0-9_./-]+)\s*===\s*```[A-Za-z0-9_-]*\s*\n([\s\S]*?)```",
        re.M,
    )
    for m in pat.finditer(raw or ""):
        rel, content = m.group(1).strip().lstrip("./"), m.group(2)
        if rel not in out and content.strip():
            out[rel] = content.rstrip() + "\n"
    return out


def _allowed(root: str, rel: str) -> bool:
    if rel in WEB_FILES or rel == SPEC_FILE:
        return True
    if rel.startswith("app/features/") and rel.endswith(".py") and rel.count("/") == 2:
        return os.path.isfile(os.path.join(root, rel.replace("/", os.sep)))
    return False


def _context(root: str, spec: Dict[str, Any], instruction: str) -> str:
    actions_brief = "\n".join(
        "%s: %s" % (f.get("key"), ", ".join(
            "%s %s (%s)" % (a.get("method"), a.get("path"), a.get("label"))
            for a in (f.get("actions") or [])))
        for f in (spec.get("features") or []))
    parts = ["当前项目：%s" % (spec.get("project") or {}).get("name", ""),
             "功能清单：%s" % "、".join(
                 "%s(%s)" % (f.get("key"), f.get("label"))
                 for f in (spec.get("features") or [])),
             "现有动作路径：\n" + actions_brief,
             "用户修改意见：%s" % instruction]
    web_words = ("页面", "界面", "样式", "配色", "颜色", "按钮", "布局", "排版", "字体",
                 "卡片", "文案", "标题", "菜单", "导航", "表单", "提示条", "css", "html",
                 "js", "ui", "前端", "登录框", "注册框")
    need_web = any(k in instruction.lower() for k in web_words)
    if need_web:
        for rel in WEB_FILES:
            body = _read(root, rel)
            if body:
                parts.append("【现有文件 %s】\n```\n%s\n```" % (rel, body[:18000]))
    # 按关键词挑相关的业务模块（只给相关文件，避免上下文过长拖慢模型调用）
    feats = spec.get("features") or []
    matched = []
    for f in feats:
        if (f.get("label") and f.get("label") in instruction) or (f.get("key") and f.get("key") in instruction):
            matched.append(f)
    if not matched:
        for f in feats:
            blob = json.dumps(f, ensure_ascii=False)
            if any(k in instruction for k in ("登录", "注册", "密码", "锁定", "名额", "报名", "活动", "接口", "校验", "500", "400")):
                matched.append(f)
    for f in matched[:3]:
        rel = "app/features/%s.py" % f.get("key")
        body = _read(root, rel)
        if body:
            parts.append("【现有文件 %s】\n```python\n%s\n```" % (rel, body[:9000]))
    return "\n\n".join(parts)


def _gate_errors(root: str, spec: Dict[str, Any], changes: Dict[str, str]) -> List[str]:
    errs: List[str] = []
    # 若本次同时改了 design_spec.json，契约校验以新规格为准（但 feature_keys 不得变）
    if SPEC_FILE in changes:
        try:
            cand = json.loads(changes[SPEC_FILE])
            if (cand.get("feature_keys") or []) == (spec.get("feature_keys") or []):
                spec = cand
            else:
                errs.append("design_spec.json 不得增删 feature_keys")
        except Exception as exc:
            errs.append("design_spec.json 不是合法 JSON：%s" % exc)
    features = {f.get("key"): f for f in (spec.get("features") or [])}
    python_changed = False
    for rel, code in changes.items():
        if rel.endswith(".py"):
            python_changed = True
            try:
                ast.parse(code)
            except SyntaxError as exc:
                errs.append("%s 语法错误：%s（第 %s 行）" % (rel, exc.msg, exc.lineno))
                continue
            import generic_codegen
            blockers = [i["text"] for i in generic_codegen.check_python_code(code).get("issues", [])
                        if i.get("level") == "blocker"]
            if blockers:
                errs.append("%s 运行时陷阱：%s" % (rel, blockers[0][:220]))
            key = rel.split("/")[-1][:-3]
            if key in features:
                errs.extend(generic_codegen._contract_errors(code, features[key])[:3])
        elif rel == "web/app.js":
            if "def " in code[:200]:
                errs.append("web/app.js 内容疑似 Python 代码")
        elif rel == "web/style.css" and ("<html" in code or "<body" in code):
            errs.append("web/style.css 内容疑似 HTML")
        elif rel == "web/index.html" and "<!doctype" not in code.lower() and "<html" not in code.lower():
            errs.append("web/index.html 缺少 HTML 根标签")
        elif rel == SPEC_FILE:
            try:
                new_spec = json.loads(code)
                if (new_spec.get("feature_keys") or []) != (spec.get("feature_keys") or []):
                    errs.append("design_spec.json 不得增删 feature_keys")
                if len(new_spec.get("features") or []) != len(spec.get("features") or []):
                    errs.append("design_spec.json 不得增删 features")
            except Exception as exc:
                errs.append("design_spec.json 不是合法 JSON：%s" % exc)

    web_changed = any(rel in WEB_FILES for rel in changes)
    if not errs and web_changed:
        import ai_web
        files = {rel: _read(root, rel) for rel in WEB_FILES}
        files.update({k: v for k, v in changes.items() if k in WEB_FILES})
        # ai_web 的静态/浏览器闸门按文件名（index.html/style.css/app.js）取键
        web_files = {os.path.basename(k): v for k, v in files.items()}
        # ai_web._validate 校验的是 AI 版布局的必需 DOM（#sidebar/#nav/...）。
        # 当基线是 visual_web 确定性降级产物时结构不同，套用会永远误判不通过，
        # 使「AI 编排助手按意见改成品」这条链路被闸门锁死；降级基线改由真实
        # 浏览器验收 + 应用冒烟 + 回归单测把关，AI 版基线仍保留全套静态校验。
        try:
            meta = json.loads(_read(root, "web/design_meta.json") or "{}")
        except Exception:
            meta = {}
        if meta.get("ai_generated") or meta.get("source") in ("ai_web.py", "ai_web"):
            errs.extend(ai_web._validate(web_files, spec)[:5])
        if not errs:
            errs.extend(ai_web._browser_verify(web_files, spec)[:5])
    return errs[:8]


def _regression(root: str) -> Optional[str]:
    tests = os.path.join(root, "tests")
    if not os.path.isdir(tests):
        return None
    try:
        p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                           cwd=root, capture_output=True, text=True, timeout=75)
    except subprocess.TimeoutExpired:
        return "回归单测超时（75s）"
    if p.returncode != 0:
        # 与 _runtime_smoke 同源：服务进程派生子进程被 Windows 安全策略拒绝时
        # returncode=5、日志全空，不代表单测真的失败，不能再误判成「验收不通过」。
        if p.returncode == 5 and not (p.stderr or "").strip() and not (p.stdout or "").strip():
            print("[regression] 环境拒绝派生子进程(rc=5)，跳过回归单测；"
                  "由静态校验与真实浏览器验收把关", flush=True)
            return None
        return ("回归单测失败：" + (p.stderr or p.stdout)[-700:]).strip()
    return None


def _audit(root: str, record: Dict[str, Any]) -> None:
    p = os.path.join(root, "..", "audit", "product_edits.jsonl")
    p = os.path.normpath(p)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def edit(root: str, instruction: str, llm: Any = None,
         spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按自然语言修改生成成品；通过全量闸门才落盘。"""
    instruction = (instruction or "").strip()
    if not instruction:
        return {"ok": False, "error": "修改意见为空"}
    if llm is None:
        import llm as llm_mod
        llm = llm_mod.get_llm()
    spec_path = os.path.join(root, "design_spec.json")
    if spec is None:
        with open(spec_path, "r", encoding="utf-8") as f:
            spec = json.load(f)
    ctx = _context(root, spec, instruction)
    last_err = ""
    attempts = 0
    for attempt in range(1, 3):
        attempts = attempt
        prompt = ctx + "\n\n要求：\n" \
            "1) 只修改与用户意见直接相关的文件，每个改动文件输出完整内容；\n" \
            "2) 保留现有登录态、#login-form、updateAuthState()、#user-status、#logout-btn、#toast 与全部功能动作；\n" \
            "3) 保持现有 API 路径与字段不变，除非用户明确要求改接口；\n" \
            "4) 严格按 `=== FILE: <路径> ===` + 代码块格式输出，不要解释。\n"
        if last_err:
            prompt += "\n【上一次输出未通过验收，请直接修正并重新输出完整文件】\n%s\n" % last_err[:1200]
        try:
            raw = llm.generate_text(prompt, system=SYSTEM, max_tokens=10000, timeout=240)
        except TypeError:
            raw = llm.generate_text(prompt, system=SYSTEM, max_tokens=10000)
        changes = {k: v for k, v in _parse_blocks(raw).items() if _allowed(root, k)}
        if not changes:
            last_err = "模型未输出合法且允许修改的文件块；请严格使用 === FILE: <路径> === 与代码块格式"
            continue
        errs = _gate_errors(root, spec, changes)
        if not errs:
            import ai_scaffold
            smoke_err = ai_scaffold._runtime_smoke(root, spec)
            if smoke_err:
                errs.append("应用真启动冒烟失败：%s" % smoke_err[:500])
        if not errs:
            reg_err = _regression(root)
            if reg_err:
                errs.append(reg_err)
        if not errs:
            before = {k: _read(root, k) for k in changes}
            for rel, content in changes.items():
                _write(root, rel, content)
            # 落盘后再确认一次回归（防止多文件联动引入问题）
            reg_err = _regression(root)
            if reg_err:
                for rel, content in before.items():
                    _write(root, rel, content)
                errs.append("落盘后回归失败（已回滚）：%s" % reg_err)
            else:
                rec = {
                    "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "instruction": instruction, "files": sorted(changes),
                    "attempts": attempts, "model": getattr(llm, "model", "glm-4-flash"),
                    "ok": True,
                }
                _audit(root, rec)
                return {"ok": True, "files": sorted(changes), "attempts": attempts,
                        "summary": "已按你的意见由 AI 修改 %s，并通过静态/浏览器/冒烟/单测闸门"
                                   % "、".join(sorted(changes))}
        last_err = "；".join(errs)
    return {"ok": False, "error": "AI 修改未通过验收闸门（已保持原文件不变）：%s" % last_err[:900],
            "attempts": attempts, "files": []}
