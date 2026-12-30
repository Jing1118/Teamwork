"""node_repair.py — 调度图逐节点「让 AI 修」+ 明确回退位置。

用户点选调度图里某个过不去 / 失败 / 被卡住的节点时：
  1. 汇总该节点的真实错误证据（issues、审计 failures、测试失败明细）；
  2. 调真实模型（OpenAI 兼容）给出根因与可执行改法；
  3. 计算「回退到哪个节点」及下游闭包，生成 REDO 变更 ops；
  4. 返回可读的 rollback_note，界面直接告诉用户「出错 → 回退到 T-XXX · 名称 → 重跑哪些节点」。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import audit
import config
from failure_fix import _extract_json, get_llm


def _node_brief(n: Any) -> Dict[str, Any]:
    return {
        "id": getattr(n, "id", ""),
        "name": getattr(n, "name", ""),
        "type": getattr(n, "type", ""),
        "status": getattr(n, "status", ""),
        "dod": getattr(n, "dod", ""),
        "deps": list(getattr(n, "deps", []) or []),
        "issues": [str(i.get("text") or i) if isinstance(i, dict) else str(i)
                   for i in (getattr(n, "issues", []) or [])],
        "attempts": getattr(n, "attempts", 0),
        "artifact": getattr(n, "artifact", "") or getattr(n, "artifact_path", ""),
    }


def _rollback_target(graph: Any, task_id: str, scope: str = "node") -> Dict[str, Any]:
    """决定回退起点：默认回退到该节点自身；scope=upstream 时回退到最近的上游依赖。"""
    n = graph.nodes.get(task_id)
    if n is None:
        return {"id": task_id, "name": "（节点不存在）", "reason": "未找到节点"}
    if scope == "upstream" and n.deps:
        candidates = [graph.nodes[d] for d in reversed(list(n.deps)) if d in graph.nodes]
        done = [c for c in candidates if getattr(c, "status", "") == "done"]
        pool = done or candidates
        if pool:
            p = pool[0]
            return {"id": p.id, "name": p.name,
                    "reason": "按依赖上溯到最近%s上游节点，修完再重放下游" % ("已完成" if done else "")}
    return {"id": n.id, "name": n.name,
            "reason": "只回退该节点自身（含其下游闭包重新排队），不整轮重跑"}


def _evidence(graph: Any, task_id: str) -> Dict[str, Any]:
    n = graph.nodes.get(task_id)
    if n is None:
        return {}
    meta = getattr(n, "meta", {}) or {}
    tr = meta.get("test_result") or {}
    fails = [str(f.get("trace") or f.get("message") or f.get("test") or "")[:400]
             for f in (tr.get("failures") or [])[:4]]
    rec = audit.LEDGER.get(task_id) or {}
    afails = rec.get("failures") or []
    return {
        "node": _node_brief(n),
        "audit_failures": [str(x)[:300] for x in afails[:5]],
        "test_failures": fails,
        "upstream": [_node_brief(graph.nodes[d]) for d in (n.deps or []) if d in graph.nodes],
        "downstream": [_node_brief(graph.nodes[d]) for d in graph.downstream_closure(task_id)[:8]
                       if d in graph.nodes],
    }


def plan(graph: Any, store: Any, spec: Optional[Dict[str, Any]], task_id: str,
         *, instruction: str = "", scope: str = "node") -> Dict[str, Any]:
    """给单个节点做诊断 + 生成回退/重做计划（不直接改图，由调用方 apply_ops）。"""
    t0 = time.time()
    if task_id not in graph.nodes:
        return {"ok": False, "error": "任务不存在：%s" % task_id, "changes": []}
    ev = _evidence(graph, task_id)
    rb = _rollback_target(graph, task_id, scope)
    affected = [rb["id"]] + [x for x in graph.downstream_closure(rb["id"]) if x != rb["id"]]
    default_cause = (("；".join(ev["node"]["issues"][:3]) if ev["node"]["issues"] else
                      "；".join(ev["test_failures"][:2]) if ev["test_failures"] else
                      "；".join(ev["audit_failures"][:2]) if ev["audit_failures"] else
                      "节点未达到完成判据（DOD），或前置依赖未满足"))

    root_cause, fix, model_used = default_cause, "", False
    if config.real_enabled():
        system = (
            "你是 AI 软件工厂的流水线调试专家。只针对指定节点做诊断与回退建议。\n"
            "只输出一个 JSON 对象，不要 Markdown：\n"
            '{"root_cause":"真实出错原因（一句话，引用证据）",'
            '"fix":"具体到函数/路由/字段/文档章节的改法",'
            '"rollback_to":"建议回退到的任务号 T-xxx"}'
        )
        user = (
            "目标节点与证据：\n%s\n\n项目规格摘要：\n%s\n\n用户补充：%s"
            % (json.dumps(ev, ensure_ascii=False)[:7000],
               json.dumps({"title": (spec or {}).get("title"),
                           "features": (spec or {}).get("features")}, ensure_ascii=False)[:2000],
               instruction or "无")
        )
        try:
            raw = get_llm().generate_text(user, system=system, max_tokens=700) or ""
            obj = _extract_json(raw)
            if isinstance(obj, dict) and obj.get("root_cause"):
                root_cause = str(obj.get("root_cause"))[:500]
                fix = str(obj.get("fix") or "")[:900]
                sug = str(obj.get("rollback_to") or "").strip()
                if re.match(r"^T-\d+$", sug) and sug in graph.nodes:
                    rb = {"id": sug, "name": graph.nodes[sug].name,
                          "reason": "模型建议回退到该节点（%s）" % sug}
                    affected = [rb["id"]] + [x for x in graph.downstream_closure(rb["id"])
                                             if x != rb["id"]]
                model_used = True
        except Exception as e:  # noqa: BLE001
            root_cause = default_cause + "（模型诊断失败：%s）" % e

    if not fix:
        fix = ("按该节点 DOD「%s」补齐缺失项：%s；回退到 %s 后由调度器重跑并校验下游 %d 个节点。"
               % (getattr(graph.nodes[task_id], "dod", "") or "完成判据",
                  default_cause[:160], rb["id"], max(0, len(affected) - 1)))

    note = ("%s 出错/卡住 → 回退到 %s · %s → 重跑 %d 个节点（含下游闭包）"
            % (task_id, rb["id"], rb["name"], len(affected)))
    return {
        "ok": True,
        "task_id": task_id,
        "task_name": getattr(graph.nodes[task_id], "name", ""),
        "root_cause": root_cause,
        "fix": fix,
        "rollback_to": rb,
        "affected": affected,
        "rollback_note": note,
        "model_used": model_used,
        "duration_ms": int((time.time() - t0) * 1000),
        "changes": [{"type": "REDO", "task_id": rb["id"]}],
        "evidence": ev,
    }
