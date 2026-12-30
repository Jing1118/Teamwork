"""artifact_review.py — 成果验收 + 按意见修订编排闭环。

用户在 AI 编排助手里说「验收一下成果 / 生成的应用合不合适」时，
本模块对照 SRS/DesignSpec 与 final_project 真实产物给出结构化验收结论；
用户指出某处不合适时，把意见落成 revisions 记录，并转成正规任务图变更
（MODIFY + REDO 或 INVOKE coding），下游测试/集成随之重跑。

只读验收、写操作只经 ChangeManager（由 main.py apply_ops 执行），不直接改图。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

from llm import get_llm
import config

# ---------------------------------------------------------------- 意图

_ACCEPT_HINTS = (
    "验收", "合适吗", "合不合适", "成果", "生成结果", "生成的应用", "生成的东西",
    "做得对不对", "做的对不对", "对不对", "评价一下", "检查成果", "对照需求",
    "看看好不好", "能不能用", "成果验收",
)
_REVISE_HINTS = (
    "修改成果", "修订成果", "按验收意见", "按意见修改", "成果改为", "生成的应用改成",
    "把生成的应用", "把成果", "重做成果", "重新生成成果",
)


def is_acceptance(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if any(h in t for h in _REVISE_HINTS):
        return False
    return any(h in t for h in _ACCEPT_HINTS) and not any(
        k in t for k in ("插入任务", "重做 T-", "取消 T-", "拆分阶段"))


def is_revision(text: str) -> bool:
    t = (text or "").strip()
    return any(h in t for h in _REVISE_HINTS)


# ---------------------------------------------------------------- 证据采集

_SKIP_DIRS = {"__pycache__", ".git", "data", "node_modules"}


def _inventory(final_dir: str, limit: int = 80) -> Dict[str, Any]:
    out: Dict[str, Any] = {"exists": False, "files": [], "feature_sources": {},
                           "tests": [], "docs": [], "total": 0}
    if not final_dir or not os.path.isdir(final_dir):
        return out
    out["exists"] = True
    for dp, dns, fns in os.walk(final_dir):
        dns[:] = [d for d in dns if d not in _SKIP_DIRS]
        for fn in sorted(fns):
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, final_dir).replace("\\", "/")
            out["total"] += 1
            if fn.startswith("test_") and fn.endswith(".py"):
                out["tests"].append(rel)
            if rel.endswith(".md"):
                out["docs"].append(rel)
            if len(out["files"]) < limit:
                out["files"].append(rel)
            # 功能实现源码摘要（只取前 1600 字，够判断真实业务是否存在）
            if rel.startswith("app/features/") and rel.endswith(".py"):
                try:
                    with open(full, encoding="utf-8") as fh:
                        out["feature_sources"][rel] = fh.read()[:1600]
                except Exception:
                    out["feature_sources"][rel] = ""
    return out


def _spec_digest(spec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(spec, dict):
        return {"project": "未知项目", "features": [], "notes": []}
    feats: List[Dict[str, Any]] = []
    for f in (spec.get("features") or []):
        if isinstance(f, dict):
            feats.append({
                "key": f.get("key") or f.get("id") or "",
                "label": f.get("label") or f.get("name") or "",
                "desc": f.get("desc") or f.get("description") or "",
                "entity": f.get("entity") or "",
                "business_rules": list(f.get("business_rules") or [])[:6],
                "acceptance": list(f.get("acceptance") or [])[:6],
                "review_notes": list(f.get("review_notes") or [])[:4],
            })
    return {
        "project": ((spec.get("project") or {}).get("name") if isinstance(spec.get("project"), dict)
                    else spec.get("project")) or "未知项目",
        "features": feats,
        "feature_keys": [str(x) for x in (spec.get("feature_keys") or [])],
        "notes": list(spec.get("unsupported") or [])[:4],
    }


def _test_digest(graph: Any) -> Dict[str, Any]:
    nodes = []
    try:
        nodes = list((graph.nodes or {}).values())
    except Exception:
        pass
    total = passed = failed = 0
    details: List[str] = []
    for n in nodes:
        tr = (getattr(n, "meta", None) or {}).get("test_result")
        if not isinstance(tr, dict):
            continue
        total += int(tr.get("total") or 0)
        passed += int(tr.get("passed") or 0)
        failed += int(tr.get("failed") or 0) + int(tr.get("errors") or 0)
        if tr.get("log_path"):
            details.append("%s: %s" % (getattr(n, "id", "?"), tr["log_path"]))
    return {"total": total, "passed": passed, "failed": failed, "logs": details[:6]}


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(cleaned[start:end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _fallback_gaps(digest: Dict[str, Any], inv: Dict[str, Any],
                   tests: Dict[str, Any], issues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """模型不可用时的规则兜底：仍然基于真实产物证据，不编造。"""
    gaps: List[Dict[str, Any]] = []
    if not inv.get("exists"):
        gaps.append({
            "id": "G1", "title": "生成工程不存在", "severity": "blocker",
            "requirement": "交付一套可部署工程", "evidence": ["final_project 目录缺失"],
            "target_file": "", "instruction": "重新生成可部署的最终工程（app + web + tests）。",
        })
        return gaps
    missing = [k for k in digest.get("feature_keys", [])
               if not any("features/%s.py" % k in p for p in inv.get("files", []))]
    if missing:
        gaps.append({
            "id": "G1", "title": "规格中的功能没有对应实现文件", "severity": "blocker",
            "requirement": "、".join(missing),
            "evidence": ["final_project/app/features/ 下未找到：" + "、".join(missing)],
            "target_file": "app/features/%s.py" % missing[0],
            "instruction": "补齐缺失功能的实现：" + "、".join(missing),
        })
    if not inv.get("tests"):
        gaps.append({
            "id": "G2", "title": "生成工程没有可执行测试", "severity": "warn",
            "requirement": "每个业务功能应有可验证的测试用例",
            "evidence": ["tests/ 下没有 test_*.py，测试面板会显示 0 用例"],
            "target_file": "tests/", "instruction": "为生成工程补测试用例，覆盖每个功能的关键业务规则与验收标准。",
        })
    blockers = [i for i in issues if str(i.get("level", "")).lower() in ("blocker", "error")]
    if blockers:
        gaps.append({
            "id": "G3", "title": "问题台账仍有未处理阻塞项", "severity": "blocker",
            "requirement": "交付前阻塞项清零",
            "evidence": [str(b.get("text", b))[:160] for b in blockers[:3]],
            "target_file": "", "instruction": "修复问题台账中的阻塞项：" + str(blockers[0].get("text", ""))[:160],
        })
    if not gaps:
        gaps.append({
            "id": "G1", "title": "产物骨架齐全，但缺少逐条业务规则的人工确认", "severity": "info",
            "requirement": "SRS 业务规则 / 验收标准",
            "evidence": ["文件清点正常，测试用例 %d 个" % len(inv.get("tests", []))],
            "target_file": "", "instruction": "请指出具体哪条业务规则不符合预期，助手会定位到对应功能并重做。",
        })
    return gaps


# ---------------------------------------------------------------- 验收

def review(graph: Any, store: Any, spec: Optional[Dict[str, Any]],
           final_dir: str, text: str = "") -> Dict[str, Any]:
    """对照规格验收生成成果，返回结构化结论 + 可直接下发的修订建议。"""
    digest = _spec_digest(spec)
    inv = _inventory(final_dir)
    tests = _test_digest(graph)
    try:
        issues = list(store.read_issues() or [])
    except Exception:
        issues = []

    gaps: List[Dict[str, Any]] = []
    strengths: List[str] = []
    verdict = "需要修改"
    score = 60
    model_used = False

    # 只要真实模型可用就调用：即使当前 spec 是旧脚手架（features 为空），
    # 也要基于文件清单/源码/台账/spec 全文给出真实点评，而不是退回固定模板。
    if config.real_enabled():
        features_brief = json.dumps(digest["features"], ensure_ascii=False)[:6000]
        # features 为空时，补上 spec 全文摘要，保证模型有真实需求可对照
        spec_fallback = ""
        if not digest["features"]:
            try:
                spec_fallback = json.dumps(spec, ensure_ascii=False)[:6000] if spec else ""
            except Exception:
                spec_fallback = str(spec)[:6000]
            features_brief = (features_brief + "\n[规格原文摘要]\n" + spec_fallback)[:7000]
        files_brief = json.dumps({
            "files": inv["files"], "tests": inv["tests"],
            "feature_sources": inv["feature_sources"],
        }, ensure_ascii=False)[:9000]
        system = (
            "你是软件工程项目的验收评审员。请严格对照需求的业务规则与验收标准，"
            "判断生成工程是否真的实现了这些业务，而不是只有 CRUD 空壳。\n"
            "只输出 JSON，不要任何解释文字，格式：\n"
            '{"verdict":"适合交付|需要修改","score":0-100,'
            '"strengths":["做得好的点"],'
            '"gaps":[{"id":"G1","title":"问题标题","severity":"blocker|warn|info",'
            '"requirement":"对应需求","evidence":"证据","target_file":"相关文件",'
            '"instruction":"可直接执行的修改指令"}],"summary":"总评"}\n'
            "要求：gaps 必须具体、可执行，禁止套话；没有明显问题就返回适合交付并给 strengths。"
        )
        user = (
            "项目：%s\n\n需求规格（含业务规则/验收标准/评审意见）：\n%s\n\n"
            "生成工程文件与源码摘要：\n%s\n\n"
            "测试证据：%d 用例 / %d 通过 / %d 失败\n\n"
            "问题台账：%s\n\n补充关注：%s"
            % (digest["project"], features_brief, files_brief,
               tests["total"], tests["passed"], tests["failed"],
               json.dumps([str(i.get("text", i))[:160] for i in issues[:10]], ensure_ascii=False),
               text or "无")
        )
        try:
            raw = get_llm().generate_text(user, system=system, max_tokens=1800) or ""
            obj = _extract_json(raw)
            if obj and isinstance(obj.get("gaps"), list):
                gaps = [g for g in obj["gaps"] if isinstance(g, dict)][:8]
                strengths = [str(s) for s in (obj.get("strengths") or [])[:5]]
                verdict = str(obj.get("verdict") or "需要修改")
                try:
                    score = max(0, min(100, int(obj.get("score", 60))))
                except Exception:
                    score = 60
                model_used = True
        except Exception:
            gaps = []

    if not gaps:
        gaps = _fallback_gaps(digest, inv, tests, issues)
        strengths = strengths or [
            "生成工程文件数：%d" % inv.get("total", 0),
            "测试用例数：%d" % len(inv.get("tests", [])),
        ]
        verdict = "适合交付" if score >= 80 and not any(
            g.get("severity") in ("blocker", "warn") for g in gaps) else verdict

    for idx, g in enumerate(gaps, 1):
        g.setdefault("id", "G%d" % idx)
        g.setdefault("severity", "info")
        g.setdefault("title", str(g.get("title") or "待确认问题"))
        g.setdefault("requirement", "")
        g.setdefault("evidence", [])
        g.setdefault("target_file", "")
        g.setdefault("instruction", str(g.get("title") or "请说明如何修改"))
        if isinstance(g["evidence"], str):
            g["evidence"] = [g["evidence"]]

    blockers = sum(1 for g in gaps if g.get("severity") == "blocker")
    warns = sum(1 for g in gaps if g.get("severity") == "warn")
    summary = "%s：%d 处阻塞、%d 处警告，匹配度 %d/100" % (verdict, blockers, warns, score)
    lines = [
        "我按 SRS 的业务规则和验收标准逐项核对了生成工程（%s）。" % summary,
        "",
    ]
    if strengths:
        lines.append("做得好的地方：")
        lines += ["  · " + s for s in strengths[:4]]
        lines.append("")
    lines.append("需要你确认/修改的地方：")
    for g in gaps:
        lines.append("  [%s] %s" % (g["severity"].upper(), g["title"]))
        lines.append("    对应需求：%s" % (g["requirement"] or "未指明"))
        lines.append("    证据：%s" % ("；".join(str(e) for e in g["evidence"][:2]) or "见产物"))
        lines.append("    修改建议：%s" % g["instruction"])
    lines.append("")
    lines.append("你可以直接说「按验收意见修改成果：……」，或点某条问题下方的「按此意见修改」。")

    return {
        "ok": True,
        "action": "ARTIFACT_REVIEW",
        "verdict": verdict,
        "score": score,
        "summary": summary,
        "model_used": model_used,
        "gaps": gaps,
        "strengths": strengths,
        "evidence": {"files": inv.get("total", 0), "tests": len(inv.get("tests", [])),
                     "features": len(digest.get("features", [])),
                     "test_total": tests["total"], "test_failed": tests["failed"]},
        "reply": "\n".join(lines),
    }


# ---------------------------------------------------------------- 修订

def _locate_task(graph: Any, gap: Optional[Dict[str, Any]]) -> Any:
    nodes = []
    try:
        nodes = list((graph.nodes or {}).values())
    except Exception:
        return None
    target_file = str((gap or {}).get("target_file") or "")
    key = ""
    m = re.search(r"features[/\\]([A-Za-z0-9_]+)\.py", target_file)
    if m:
        key = m.group(1)
    for n in nodes:
        meta = getattr(n, "meta", None) or {}
        if key and (meta.get("feature_key") == key or key in str(getattr(n, "artifact_path", "") or "")):
            return n
    if key:
        return None
    # 没有明确功能文件时：取拓扑序里最后一个 coding 任务
    order: List[str] = []
    try:
        order = list(graph.topo_order())
    except Exception:
        pass
    coding = [n for n in nodes if getattr(n, "type", "") == "coding"]
    if not coding:
        return None
    return max(coding, key=lambda n: order.index(n.id) if n.id in order else 0)


def plan_revision(store: Any, graph: Any, spec: Optional[Dict[str, Any]],
                  instruction: str, gap: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把一条验收意见转成任务图变更计划（写修订记录，改图由调用方 apply_ops 完成）。"""
    instruction = (instruction or "").strip()
    if not instruction:
        return {"action": "UNKNOWN", "changes": [], "reply": "没有收到具体修改意见。", "confidence": 0.2}

    rid = "REV-%s" % time.strftime("%Y%m%d-%H%M%S")
    record = {
        "id": rid, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "instruction": instruction, "gap": gap or {},
        "spec_project": _spec_digest(spec).get("project", ""),
    }
    try:
        store.save_rel("revisions/%s.json" % rid,
                       json.dumps(record, ensure_ascii=False, indent=2))
    except Exception:
        pass

    # ---- 真实模型规划：把一句意见变成可执行的技术修订指令 ----
    # 之前这里纯靠关键词定位 + 原文追加，0.3 秒返回、没有调用模型，
    # 用户反馈「修订也是套模板」。现在只要真模型可用就由它决定改哪个任务、
    # 具体怎么改、用什么验收条件；模型不可用时才退回规则定位。
    model_used = False
    duration_ms = 0
    reason = ""
    concrete = instruction
    checks: List[str] = []
    chosen_id = ""
    _t0 = time.time()

    if config.real_enabled():
        nodes = []
        try:
            nodes = list((graph.nodes or {}).values())
        except Exception:
            pass
        nodes_brief = json.dumps([{
            "id": getattr(n, "id", ""),
            "name": getattr(n, "name", ""),
            "type": getattr(n, "type", ""),
            "description": str(getattr(n, "description", "") or "")[:220],
            "feature_key": (getattr(n, "meta", None) or {}).get("feature_key", ""),
        } for n in nodes], ensure_ascii=False)[:6000]
        system = (
            "你是软件工程项目的修订规划器。用户对着生成成果提出不满意的具体意见，"
            "你要把它转成可执行的技术修订计划。\n"
            "只输出 JSON，不要解释文字，格式：\n"
            '{"target_task_id":"T-007","reason":"为什么改这个任务",'
            '"concrete_instruction":"给编码智能体的具体修改指令（函数/路由/校验/返回值级别）",'
            '"acceptance_checks":["可验证的验收条件"],"confidence":0.0-1.0}\n'
            "要求：target_task_id 必须从给定任务列表里选；指令必须具体到能直接改代码，禁止套话。"
        )
        user = (
            "项目：%s\n\n验收问题：\n%s\n\n用户修改意见：%s\n\n"
            "当前任务图：\n%s\n\n对应需求片段：\n%s"
            % (_spec_digest(spec).get("project", "未知项目"),
               json.dumps(gap or {}, ensure_ascii=False)[:1200],
               instruction, nodes_brief,
               json.dumps(_spec_digest(spec)["features"], ensure_ascii=False)[:3000])
        )
        try:
            raw = get_llm().generate_text(user, system=system, max_tokens=900) or ""
            obj = _extract_json(raw)
            if obj and obj.get("target_task_id"):
                valid = {getattr(n, "id", "") for n in nodes}
                if str(obj["target_task_id"]) in valid:
                    chosen_id = str(obj["target_task_id"])
                    reason = str(obj.get("reason") or "")[:300]
                    concrete = str(obj.get("concrete_instruction") or instruction)[:800]
                    checks = [str(x) for x in (obj.get("acceptance_checks") or [])[:5]]
                    confidence = float(obj.get("confidence") or 0.9)
                    model_used = True
        except Exception:
            pass
    duration_ms = int((time.time() - _t0) * 1000)

    node = None
    if chosen_id:
        try:
            node = (graph.nodes or {}).get(chosen_id)
        except Exception:
            node = None
    if node is None:
        node = _locate_task(graph, gap)

    if node is not None:
        desc = str(getattr(node, "description", "") or "")
        block = "\n\n【成果修订 %s】%s" % (rid, concrete)
        if reason:
            block += "\n修订理由：%s" % reason
        if checks:
            block += "\n验收条件：" + "；".join(checks)
        desc += block
        changes = [
            {"type": "MODIFY", "task_id": node.id, "fields": {"description": desc}},
            {"type": "REDO", "task_id": node.id},
        ]
        reply = "已把这条意见记入 %s，并定位到 %s（%s）。" % (
            rid, node.id, getattr(node, "name", ""))
        if reason:
            reply += "\n模型分析：%s" % reason
        reply += "\n具体修改：%s" % concrete
        if checks:
            reply += "\n验收条件：" + "；".join(checks)
        reply += "\n该任务及下游测试/集成会重做；点「开始调度」后新成果写入 final_project。"
        if not model_used:
            confidence = 0.9
    else:
        short = concrete[:70]
        changes = [{
            "type": "INVOKE", "agent_type": "coding",
            "name": "成果修订（%s）：%s" % (rid, short),
            "artifact": "修订说明：%s；验收条件：%s；完整记录：revisions/%s.json" % (
                concrete, "；".join(checks), rid),
            "deps": [],
        }]
        reply = (
            "已把这条意见记入 %s。当前没有找到对应的编码任务，"
            "因此新建了一个 P0 修订任务；点「开始调度」后执行，并再跑一次测试验收。"
            % rid
        )
        concrete_block = "\n具体修改：%s" % concrete
        if checks:
            concrete_block += "\n验收条件：" + "；".join(checks)
        reply += concrete_block
        if not model_used:
            confidence = 0.75

    return {"action": "ARTIFACT_REVISE", "changes": changes, "reply": reply,
            "confidence": confidence, "revision_id": rid,
            "model_used": model_used, "duration_ms": duration_ms,
            "acceptance_checks": checks, "concrete_instruction": concrete}
