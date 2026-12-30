"""failure_fix.py — 把测试失败变成「看得懂、能一键改」的修订计划。

用户在测试面板看到失败用例却不知道怎么改时，点「让 AI 修」：
  1. 汇总失败用例（trace / node / test）与相关源码、spec 业务规则
  2. 真实模型逐条诊断根因，给出具体到函数/路由/字段的改法
  3. 转成任务图变更（MODIFY 描述 + REDO），点「开始调度」后重做

只读证据、写操作只经 ChangeManager（由 main.py apply_ops 执行）。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import config
from llm import get_llm


def collect_failures(graph: Any) -> List[Dict[str, Any]]:
    """从任务图的 test_result 汇总失败用例（跨节点去重）。"""
    out: List[Dict[str, Any]] = []
    seen = set()
    nodes = []
    try:
        nodes = list((graph.nodes or {}).values())
    except Exception:
        return out
    for n in nodes:
        tr = (getattr(n, "meta", None) or {}).get("test_result")
        if not isinstance(tr, dict):
            continue
        for f in (tr.get("failures") or []):
            if not isinstance(f, dict):
                continue
            key = (str(f.get("node") or getattr(n, "id", "")),
                   str(f.get("test") or ""))
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "node": f.get("node") or getattr(n, "id", ""),
                "test": f.get("test") or "",
                "module": f.get("module") or "",
                "trace": str(f.get("trace") or "")[:2000],
                "source_node": getattr(n, "id", ""),
            })
    return out[:12]


def clear_failure_state(graph: Any) -> Dict[str, Any]:
    """修复到全绿后，清理任务图上残留的"失败回退/转人工"标记。

    错误路由（router.py）在测试反复失败时会给节点写入 repair_count /
    design_repair_count / routed / gate_reason="设计回退后仍失败，需要人工判断"
    等状态，并把节点停在 review。源码修好、测试全绿后这些历史标记若不清，
    界面会一直显示"需求回退/转人工/不行"，让用户误判项目仍失败。

    只清失败语义的标记；合法人工门（gate_status=approved/pending 的需求/交付门）
    不动。返回被清理的节点与字段，便于前端提示。
    """
    cleared: List[Dict[str, Any]] = []
    try:
        nodes = list((graph.nodes or {}).values())
    except Exception:
        return {"cleared": cleared}
    FAIL_WORDS = ("失败", "回退", "人工判断", "未实现", "异常")
    for n in nodes:
        meta = getattr(n, "meta", None) or {}
        changed: List[str] = []
        # 失败语义的 gate_reason 才清（合法人工门一般没有 gate_reason 或是审批文案）
        reason = str(meta.get("gate_reason") or "")
        if reason and any(w in reason for w in FAIL_WORDS):
            meta.pop("gate_reason", None)
            changed.append("gate_reason")
            # 若因此 gate=human 且未审批，视为错误升级残留，去掉 human 标记
            if meta.get("gate") == "human" and meta.get("gate_status") not in ("approved", "pending"):
                meta.pop("gate", None)
                meta.pop("gate_role", None)
                changed.extend(["gate", "gate_role"])
        for k in ("repair_count", "design_repair_count", "routed", "route_to",
                  "repair_context"):
            if meta.get(k):
                meta.pop(k, None)
                changed.append(k)
        # 测试节点若还挂着旧失败 test_result，改为全部通过的轻量摘要
        tr = meta.get("test_result")
        if isinstance(tr, dict) and tr.get("failures"):
            total = int(tr.get("total") or 0)
            meta["test_result"] = {"ok": True, "passed": total,
                                   "total": total, "failed": 0, "failures": []}
            changed.append("test_result")
        if changed:
            # 因失败升级被停在 review/pending 的节点恢复正常队列状态
            if getattr(n, "status", "") in ("review", "failed"):
                n.status = "done"
                changed.append("status->done")
            cleared.append({"node": getattr(n, "id", ""), "fields": sorted(set(changed))})
    return {"cleared": cleared}


def _source_brief(final_dir: str, limit: int = 9000) -> Dict[str, str]:
    """读取产物源码片段（feature 模块 + 测试），供模型定位。"""
    out: Dict[str, str] = {}
    if not final_dir or not os.path.isdir(final_dir):
        return out
    targets: List[str] = []
    feat = os.path.join(final_dir, "app", "features")
    if os.path.isdir(feat):
        for fn in os.listdir(feat):
            if fn.endswith(".py") and not fn.startswith("__"):
                targets.append(os.path.join(feat, fn))
    tests = os.path.join(final_dir, "tests")
    if os.path.isdir(tests):
        for fn in os.listdir(tests):
            if fn.startswith("test_") and fn.endswith(".py"):
                targets.append(os.path.join(tests, fn))
    for p in targets[:24]:
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                out[os.path.relpath(p, final_dir)] = fh.read()[:2500]
        except Exception:
            continue
    return out


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    s = re.sub(r"^```(?:json)?\s*", "", text.strip())
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        obj = json.loads(s[a:b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _spec_brief(spec: Optional[Dict[str, Any]]) -> str:
    if not isinstance(spec, dict):
        return ""
    feats = []
    for f in (spec.get("features") or []):
        if isinstance(f, dict):
            feats.append({
                "key": f.get("key"), "label": f.get("label"),
                "entity": f.get("entity"),
                "business_rules": list(f.get("business_rules") or [])[:5],
                "acceptance": list(f.get("acceptance") or [])[:5],
                "actions": [{"method": a.get("method"), "path": a.get("path")}
                            for a in (f.get("actions") or [])],
            })
    return json.dumps(feats, ensure_ascii=False)[:5000]


def plan(graph: Any, store: Any, spec: Optional[Dict[str, Any]],
         final_dir: str, failures: Optional[List[Dict[str, Any]]] = None,
         instruction: str = "") -> Dict[str, Any]:
    """生成修复计划：诊断每条失败 + 转成任务图变更 ops。"""
    fails = failures if failures is not None else collect_failures(graph)
    if not fails:
        return {"ok": False, "reply": "当前没有失败用例可供修复。",
                "changes": [], "diagnoses": [], "model_used": False}

    rid = "FIX-%s" % time.strftime("%Y%m%d-%H%M%S")
    diagnoses: List[Dict[str, Any]] = []
    model_used = False
    t0 = time.time()

    # 模型诊断（真实模型可用时）
    if config.real_enabled():
        fails_brief = json.dumps(fails, ensure_ascii=False)[:6000]
        sources = _source_brief(final_dir)
        src_brief = json.dumps(sources, ensure_ascii=False)[:9000]
        system = (
            "你是软件工程调试专家。测试失败了，请对照需求与源码诊断每条失败的根因，"
            "给出能直接落到代码的改法。\n"
            "只输出 JSON，不要解释文字，格式：\n"
            '{"diagnoses":[{"test":"用例名","node":"节点号","root_cause":"根因",'
            '"fix":"具体改法（函数/路由/字段/返回值级别）","target_node":"应重做的任务号"}],'
            '"summary":"一句话总结"}\n'
            "要求：fix 必须可执行、具体到代码，禁止「检查代码」这类套话。"
        )
        user = (
            "项目需求（业务规则/验收标准）：\n%s\n\n失败用例：\n%s\n\n"
            "相关源码：\n%s\n\n用户补充：%s"
            % (_spec_brief(spec), fails_brief, src_brief, instruction or "无")
        )
        try:
            raw = get_llm().generate_text(user, system=system, max_tokens=2200) or ""
            obj = _extract_json(raw)
            if obj and isinstance(obj.get("diagnoses"), list):
                for d in obj["diagnoses"][:12]:
                    if isinstance(d, dict):
                        diagnoses.append({
                            "test": str(d.get("test") or ""),
                            "node": str(d.get("node") or ""),
                            "root_cause": str(d.get("root_cause") or "")[:500],
                            "fix": str(d.get("fix") or "")[:800],
                            "target_node": str(d.get("target_node") or ""),
                        })
                model_used = bool(diagnoses)
        except Exception:
            pass

    # 规则兜底诊断
    if not diagnoses:
        for f in fails:
            trace = f.get("trace", "")
            if "501" in trace or "未实现" in trace:
                cause, fix = "业务动作路由未注册（返回 501）", "在对应 feature 模块的 register() 中注册该路由并实现 handler，从 body 取业务字段、做必填校验"
            elif "404" in trace:
                cause, fix = "路由不存在（404）", "检查 action 路径拼写并在 register() 注册对应方法+路径"
            elif "AssertionError" in trace:
                cause, fix = "断言失败，实际行为与预期不符", "对照 traceback 中的断言与业务规则，修正 handler 的返回状态或数据"
            else:
                cause, fix = "用例异常", "查看 traceback 定位源文件与行号，修正对应逻辑"
            diagnoses.append({"test": f.get("test", ""), "node": f.get("node", ""),
                              "root_cause": cause, "fix": fix,
                              "target_node": f.get("node", "")})
    duration_ms = int((time.time() - t0) * 1000)

    # 定位要重做的任务（按失败节点去重），把诊断指令写进任务描述
    targets = {}
    for d in diagnoses:
        tid = d.get("target_node") or d.get("node") or ""
        if not tid:
            continue
        targets.setdefault(tid, []).append(d)
    known = set()
    try:
        known = set((graph.nodes or {}).keys())
    except Exception:
        pass
    # 若模型给了不存在的节点，回退到失败用例的来源节点
    fallback_nodes = sorted({f.get("source_node") or f.get("node") for f in fails if (f.get("source_node") or f.get("node"))})
    changes: List[Dict[str, Any]] = []
    for tid, diags in targets.items():
        real = tid if tid in known else (fallback_nodes[0] if fallback_nodes else "")
        if not real:
            continue
        node = (graph.nodes or {}).get(real)
        desc = str(getattr(node, "description", "") or "")
        block = "\n\n【失败修复 %s】" % rid
        for d in diags:
            block += "\n- 用例 %s：%s\n  根因：%s\n  改法：%s" % (
                d.get("test", ""), d.get("node", ""),
                d.get("root_cause", ""), d.get("fix", ""))
        changes.append({"type": "MODIFY", "task_id": real,
                        "fields": {"description": desc + block}})
        changes.append({"type": "REDO", "task_id": real})

    # 尝试写修复记录
    try:
        store.save_rel("revisions/%s.json" % rid, json.dumps(
            {"id": rid, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
             "failures": fails, "diagnoses": diagnoses,
             "model_used": model_used}, ensure_ascii=False, indent=2))
    except Exception:
        pass

    if not changes:
        return {"ok": False, "reply": "未能定位到可重做的任务，诊断已记录但暂不改动任务图。",
                "changes": [], "diagnoses": diagnoses, "model_used": model_used,
                "duration_ms": duration_ms, "revision_id": rid}

    summary = "；".join(d.get("root_cause", "") for d in diagnoses[:3])
    reply = ("已诊断 %d 条失败用例，定位到 %d 个任务待重做。\n" % (len(fails), len(targets)))
    reply += "根因摘要：%s\n" % summary
    reply += "点「开始调度」后按改法重做对应任务，并重跑测试验证。"
    return {"ok": True, "reply": reply, "changes": changes, "diagnoses": diagnoses,
            "model_used": model_used, "duration_ms": duration_ms,
            "revision_id": rid, "action": "FAILURE_FIX"}


def plan_optimization(graph: Any, store: Any, spec: Optional[Dict[str, Any]],
                      final_dir: str, want: str) -> Dict[str, Any]:
    """成果优化：用户用大白话说想优化什么 → 真模型对照现有产物出可执行方案 → 排入重做。"""
    rid = "OPT-%s" % time.strftime("%Y%m%d-%H%M%S")
    want = (want or "").strip()
    if not want:
        return {"ok": False, "reply": "请描述想优化什么。", "changes": [],
                "model_used": False, "action": "ARTIFACT_OPTIMIZE"}

    items: List[Dict[str, str]] = []
    model_used = False
    t0 = time.time()
    if config.real_enabled():
        sources = _source_brief(final_dir)
        src_brief = json.dumps(sources, ensure_ascii=False)[:9000]
        system = (
            "你是软件工程优化顾问。用户用大白话说了想优化生成应用的地方，"
            "请对照现有源码给出具体、可执行的优化项。\n"
            "只输出 JSON，不要解释文字，格式：\n"
            '{"items":[{"title":"优化项标题","target":"涉及文件/模块",'
            '"change":"具体怎么改（代码/结构/功能级别）","acceptance":"怎么验证优化完成"}],'
            '"summary":"总体优化思路"}\n'
            "要求：每条 change 必须具体到能直接改代码，禁止「优化体验」这类空话。"
        )
        user = ("用户想优化：%s\n\n项目需求：\n%s\n\n现有源码：\n%s"
                % (want, _spec_brief(spec), src_brief))
        try:
            raw = get_llm().generate_text(user, system=system, max_tokens=2200) or ""
            obj = _extract_json(raw)
            if obj and isinstance(obj.get("items"), list):
                for it in obj["items"][:8]:
                    if isinstance(it, dict):
                        items.append({
                            "title": str(it.get("title") or "")[:200],
                            "target": str(it.get("target") or "")[:200],
                            "change": str(it.get("change") or "")[:800],
                            "acceptance": str(it.get("acceptance") or "")[:300],
                        })
                model_used = bool(items)
        except Exception:
            pass

    if not items:
        # 规则兜底：把诉求作为一条明确的优化指令（仍可执行，只是不细分）
        items = [{"title": "按用户诉求优化成果", "target": "final_project",
                  "change": want, "acceptance": "重新调度后成果体现该优化且测试通过"}]

    duration_ms = int((time.time() - t0) * 1000)
    # 找一个编码任务承载优化，找不到就新建
    nodes = []
    try:
        nodes = list((graph.nodes or {}).values())
    except Exception:
        pass
    targets = []
    for n in nodes:
        meta = getattr(n, "meta", None) or {}
        if getattr(n, "type", "") == "coding" or meta.get("feature_key"):
            targets.append(getattr(n, "id", ""))
    changes: List[Dict[str, Any]] = []
    brief = "\n".join("- %s（%s）：%s｜验收：%s" % (
        it["title"], it["target"], it["change"], it["acceptance"]) for it in items)

    if targets:
        tid = targets[-1]
        node = (graph.nodes or {}).get(tid)
        desc = str(getattr(node, "description", "") or "")
        changes.append({"type": "MODIFY", "task_id": tid,
                        "fields": {"description": desc + "\n\n【成果优化 %s】%s\n%s" % (rid, want, brief)}})
        changes.append({"type": "REDO", "task_id": tid})
    else:
        changes.append({"type": "INVOKE", "agent_type": "coding",
                        "name": "成果优化（%s）：%s" % (rid, want[:50]),
                        "artifact": "优化清单：%s\n诉求：%s" % (brief, want), "deps": []})

    try:
        store.save_rel("revisions/%s.json" % rid, json.dumps(
            {"id": rid, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
             "want": want, "items": items, "model_used": model_used},
            ensure_ascii=False, indent=2))
    except Exception:
        pass

    reply = "已生成优化方案（%s）：\n%s\n\n点「开始调度」后按方案重做，并重跑测试验收。" % (
        "真实模型" if model_used else "规则兜底", brief)
    return {"ok": True, "reply": reply, "changes": changes, "items": items,
            "model_used": model_used, "duration_ms": duration_ms,
            "revision_id": rid, "action": "ARTIFACT_OPTIMIZE"}
