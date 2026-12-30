"""router.py — 错误分级与返回路线（老师最关心的“错误定位给谁”）

测试任务失败后，不直接原地重试，而是：
  1) 从 test_result.failures 里取失败用例 → 节点（tests/test_T_006.py → T-006）；
  2) 按 E0-E7 分类；
  3) 按 R1 任务修复 / R2 设计回退 / R3 需求回退 选择返回目标；
  4) 通过 ChangeManager.redo_task(target) 回退目标及其下游（含测试任务）；
  5) 发 error_routed 事件，前端画回退路线。

规则（与设计文档一致）：
  E0 环境      → env 节点 / 人工
  E1 语法导入  → 该 coding 节点（R1，最多 2 次）
  E2 单元测试  → 该 coding 节点（R1，最多 2 次；超限转 R2）
  E3 契约集成  → 接口 owner + 调用方（R2）
  E4 端到端    → 功能节点 / integrate（R1/R2）
  E5 设计缺陷  → design 节点（R2，人工）
  E6 需求缺陷  → requirement / 人工（R3）
  E7 打包交付  → delivery 节点（人工）
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from artifacts import get_store


LEVEL_LABEL = {
    "E0": "环境", "E1": "语法/导入", "E2": "单元测试", "E3": "契约/集成",
    "E4": "端到端/运行时", "E5": "设计", "E6": "需求", "E7": "打包/交付",
}

ROUTE_LABEL = {"R1": "任务修复", "R2": "设计回退", "R3": "需求回退"}

# 循环熔断：避免同一个确定性缺陷触发无限 REDO（例如模板 server.py 每次都报 KeyError）
MAX_ROUTES_PER_RUN = 12
MAX_SAME_SIGNATURE = 2
MAX_TASK_REPAIR = 4
MAX_TASK_REPAIR_AUTO = 5
MAX_DESIGN_REPAIR = 2


def _fail_to_human(sched: Any, node: Any, level: str, reason: str,
                   detail: str, target_id: str = "") -> bool:
    """达到熔断阈值：停止调度并记录 AI 诊断原因，不停在人工门、不继续循环重做。"""
    node.meta["gate"] = "ai"
    node.meta["gate_role"] = "AI 编排诊断"
    node.meta["gate_status"] = "loop_guard"
    node.meta["gate_reason"] = detail
    if node.status not in ("review", "done", "cancelled"):
        node.status = "review"
    _emit(sched, node, target_id, level, "R3", reason)
    sched.loop_guard_reason = "loop_guard"
    sched.stop_reason = "loop_guard"
    try:
        sched.stop()
    except Exception:
        pass
    try:
        sched._log("[循环熔断] %s：%s" % (reason, detail[:220]))
    except Exception:
        pass
    return True


def _unique(items: List[str]) -> List[str]:
    seen, out = set(), []
    for x in items:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _find_design_node(graph: Any) -> Optional[Any]:
    for n in graph.nodes.values():
        meta = getattr(n, "meta", {}) or {}
        if meta.get("design_spec"):
            return n
    for n in graph.nodes.values():
        if n.type == "architect":
            return n
    return None


def _find_env_node(graph: Any) -> Optional[Any]:
    for n in graph.nodes.values():
        if (getattr(n, "meta", {}) or {}).get("check") == "env":
            return n
    return None


def _redos(sched: Any, target_id: str) -> bool:
    cm = getattr(sched, "change_manager", None)
    if cm is not None:
        try:
            cm.redo_task(target_id)
            return True
        except Exception:
            return False
    # 降级：没有 C 时直接改图
    graph = sched.graph
    node = graph.get_node(target_id)
    if not node:
        return False
    node.status = "pending"
    node.attempts += 1
    for cid in graph.downstream_closure(target_id):
        child = graph.get_node(cid)
        if child and child.status not in ("done", "cancelled"):
            child.status = "pending"
    return True


def route_failure(sched: Any, node: Any, result: Any = None) -> bool:
    """返回 True 表示已成功路由（调用方不要再走普通重试）。"""
    graph = sched.graph
    meta = getattr(node, "meta", {}) or {}
    if meta.get("routed"):
        return True

    test_result = meta.get("test_result") or {}
    if not test_result and result is not None:
        detail = getattr(result, "detail", None) or {}
        test_result = detail.get("test_result") or {}
    failures = test_result.get("failures") or []
    level = str(test_result.get("hint") or "E4")
    if level not in LEVEL_LABEL:
        level = "E4"

    targets: List[str] = []
    for f in failures:
        if isinstance(f, dict) and f.get("node"):
            targets.append(str(f["node"]))
    targets = _unique(targets)
    if not targets:
        fallback = meta.get("repair_target") or ""
        if fallback:
            targets = [str(fallback)]

    # E0 环境失败：先回环境检查节点
    if level == "E0":
        env = _find_env_node(graph)
        if env is not None:
            targets = [env.id]

    if not targets and getattr(sched, "auto_heal", False):
        # AI 自修复模式：无法从 trace 定位时，回退到最近完成的编码节点让 AI 继续修，
        # 不把流程停在人工门上
        codings = [n for n in graph.nodes.values()
                   if getattr(n, "type", "") == "coding" and getattr(n, "status", "") == "done"]
        if codings:
            targets = [codings[-1].id]

    if not targets:
        # 无法定位：记录 AI 诊断原因并熔断，不转人工等待
        node.meta["gate"] = "ai"
        node.meta["gate_role"] = "AI 编排诊断"
        node.meta["gate_status"] = "loop_guard"
        node.meta["gate_reason"] = "测试失败但无法定位到具体节点"
        node.status = "review"
        sched.loop_guard_reason = "loop_guard"
        sched.stop_reason = "loop_guard"
        _emit(sched, node, "", level, "R3", "无法定位失败节点，AI 熔断")
        return True

    auto_heal = bool(getattr(sched, "auto_heal", False))
    max_task_repair = MAX_TASK_REPAIR_AUTO if auto_heal else MAX_TASK_REPAIR
    max_design_repair = MAX_DESIGN_REPAIR

    # 全局路由熔断：整轮运行最多允许有限次错误回退，防止无限循环
    total_routes = int(getattr(sched, "total_routes", 0) or 0)
    reason = _reason(level, failures, test_result)
    if total_routes >= MAX_ROUTES_PER_RUN:
        return _fail_to_human(sched, node, level, "错误路由次数已达上限，停止循环",
                              "累计 %d 次回退仍未收敛；最后一次：%s" % (total_routes, reason),
                              targets[0] if targets else "")

    # 相同失败签名重复出现：说明上次回退没有改变根因，直接熔断
    sig_map = getattr(sched, "route_signatures", None)
    if sig_map is None:
        sig_map = {}
        sched.route_signatures = sig_map
    sig = (targets[0] if targets else "", reason[:160])
    sig_map[sig] = int(sig_map.get(sig, 0) or 0) + 1
    if sig_map[sig] >= MAX_SAME_SIGNATURE:
        return _fail_to_human(sched, node, level, "同一缺陷重复出现，停止无效修复循环",
                              "节点 %s 连续 %d 次出现相同失败：%s" % (sig[0], sig_map[sig], reason),
                              sig[0])

    routed_any = False
    for target_id in targets:
        target = graph.get_node(target_id)
        if target is None:
            continue
        repair_count = int((target.meta or {}).get("repair_count", 0) or 0)

        # 超过单节点修复上限：升级设计回退；设计节点也用尽则转人工并熔断
        if level in ("E1", "E2", "E4") and repair_count >= max_task_repair:
            design = _find_design_node(graph)
            if design is not None and design.id != target.id:
                target = design
                target_id = design.id
                level = "E5"
            else:
                return _fail_to_human(sched, node, level, "节点修复次数用尽，停止循环",
                                      "节点 %s 已修复 %d 次仍失败：%s" % (target_id, repair_count, reason),
                                      target_id)

        # E5/E6 设计/需求问题：直接回设计节点；设计节点也只回退一次
        if level in ("E5", "E6"):
            design = _find_design_node(graph)
            if level == "E5" and design is not None:
                target = design
                target_id = design.id
            route = "R2" if level == "E5" else "R3"
        else:
            route = "R1"

        # 设计节点回退次数用尽仍失败 → 人工并熔断
        if level == "E5" and int((target.meta or {}).get("design_repair_count", 0) or 0) >= max_design_repair:
            return _fail_to_human(sched, node, "E5", "设计回退后仍失败，停止循环",
                                  "设计回退 %d 次后同一问题仍存在：%s" % (max_design_repair, reason),
                                  target_id)

        # 所有 R1 修复都计数（含 E4），否则 E4 永远不触发上限
        if route == "R1":
            target.meta["repair_count"] = repair_count + 1
        if level == "E5":
            target.meta["design_repair_count"] = int((target.meta or {}).get("design_repair_count", 0) or 0) + 1

        target.meta["repair_context"] = {
            "from": node.id,
            "level": level,
            "route": route,
            "failures": failures[:8],
            "log_path": test_result.get("log_path", ""),
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

        if _redos(sched, target_id):
            sched.total_routes = total_routes + 1
            routed_any = True
            _emit(sched, node, target_id, level, route, reason)
            _persist_route(node, target_id, level, route, failures, test_result)
            break  # 一次先回退一个主责节点；测试重跑后会继续暴露其它问题

    if routed_any:
        node.meta["routed"] = True
        node.meta["route_to"] = targets[0]
        return True

    # 找不到可回退节点：记录 AI 诊断原因并熔断，不转人工等待
    node.meta["gate"] = "ai"
    node.meta["gate_role"] = "AI 编排诊断"
    node.meta["gate_status"] = "loop_guard"
    node.meta["gate_reason"] = "失败节点不存在或已归档"
    node.status = "review"
    sched.loop_guard_reason = "loop_guard"
    sched.stop_reason = "loop_guard"
    _emit(sched, node, "", level, "R3", "找不到可回退节点，AI 熔断")
    return True


def _reason(level: str, failures: List[Dict[str, Any]], test_result: Dict[str, Any]) -> str:
    if failures:
        f = failures[0]
        trace = f.get("trace") or ""
        lines = [ln.strip() for ln in trace.splitlines()
                 if ln.strip() and not ln.strip().startswith(("----", "====", "Ran ", "FAILED", "OK"))]
        detail = ""
        for ln in reversed(lines):
            if ln.startswith(("AssertionError", "Error", "Exception")) or "Error:" in ln:
                detail = ln
                break
        if not detail and lines:
            detail = lines[-1]
        return "%s %s：%s" % (level, f.get("test", "test"), detail[:220])
    return "%s 测试失败" % level


def _emit(sched: Any, node: Any, target_id: str, level: str, route: str, reason: str) -> None:
    payload = {
        "from": node.id,
        "to": target_id,
        "level": level,
        "level_label": LEVEL_LABEL.get(level, level),
        "route": route,
        "route_label": ROUTE_LABEL.get(route, route),
        "reason": reason,
        "attempt": int((node.meta or {}).get("route_attempt", 0) or 0) + 1,
    }
    node.meta["route_attempt"] = payload["attempt"]
    try:
        if getattr(sched, "bus", None):
            sched.bus.publish("error_routed", task_id=node.id, payload=payload)
        elif hasattr(sched, "_emit"):
            sched._emit("error_routed", task_id=node.id, payload=payload)
    except Exception:
        pass


def _persist_route(node: Any, target_id: str, level: str, route: str,
                   failures: List[Dict[str, Any]], test_result: Dict[str, Any]) -> None:
    try:
        store = get_store()
        record = {
            "from": node.id,
            "to": target_id,
            "level": level,
            "route": route,
            "failures": failures[:8],
            "test_summary": {k: test_result.get(k) for k in ("total", "passed", "failed", "log_path")},
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        store.save("reports", "route_%s.json" % node.id,
                   json.dumps(record, ensure_ascii=False, indent=1))
    except Exception:
        pass
