"""standard_testing.py — 按 PPT08《测试》把真实测试数据标准化呈现。

四个维度（全部由当前任务图的真实数据计算，不用模板、不造假）：
  1. 测试矩阵：单元 / 集成 / 冒烟 / 验收 四类用例分布与通过率；
  2. Bug 生命周期：新建 → 指派 → 修复 → 验证 → 关闭 的阶段计数；
  3. 严重性分级：致命 / 严重 / 一般 / 轻微（按错误分级 hint 映射）；
  4. E0–E7 错误分级路由：与 router.py 的 LEVEL_LABEL / ROUTE_LABEL 对齐。

数据来源：节点的 test_result（test_runner 真跑 unittest 产出）、失败用例的
trace/hint、以及修复回退次数（router/engine 真实记录）。全部只读，不改图。
"""
from __future__ import annotations

from typing import Any, Dict, List

from router import LEVEL_LABEL, ROUTE_LABEL

# 严重性四级（PPT08：致命/严重/一般/轻微）
SEVERITY = {
    "fatal": "致命", "critical": "严重", "normal": "一般", "minor": "轻微",
}
# 错误分级 → 严重性映射：E0/E5/E6 上游问题偏严重，E2 单元断言偏一般，
# E7 交付打包偏轻微；运行时 E4 按用例失败记严重。
LEVEL_SEVERITY = {
    "E0": "critical", "E1": "normal", "E2": "normal", "E3": "critical",
    "E4": "critical", "E5": "fatal", "E6": "fatal", "E7": "minor",
}
LEVEL_ROUTE = {
    "E0": ("R1", "环境节点/人工"), "E1": ("R1", "任务修复"),
    "E2": ("R1", "任务修复"), "E3": ("R2", "接口 owner + 调用方"),
    "E4": ("R1/R2", "功能节点/integrate"), "E5": ("R2", "设计回退"),
    "E6": ("R3", "需求回退"), "E7": ("人工", "交付节点人工"),
}


def _iter_nodes(graph: Any):
    nodes = getattr(graph, "nodes", {}) or {}
    return list(nodes.values()) if isinstance(nodes, dict) else list(nodes)


def _classify_test_type(node: Any) -> str:
    """按节点名/标记判定用例属于哪个测试层次。"""
    meta = getattr(node, "meta", {}) or {}
    name = str(getattr(node, "name", "") or "")
    scope = str(meta.get("scope") or "")
    feature = str(meta.get("feature") or "")
    blob = (name + " " + scope + " " + feature).lower()
    if "集成" in blob or "integration" in blob:
        return "integration"
    if "冒烟" in blob or "smoke" in blob:
        return "smoke"
    if "验收" in blob or "acceptance" in blob or "交付" in blob or "gate" in blob:
        return "acceptance"
    return "unit"


def build_standard_report(graph: Any, *, store: Any = None) -> Dict[str, Any]:
    """从真实任务图计算 PPT08 标准化测试报告。"""
    nodes = _iter_nodes(graph)
    test_nodes = [n for n in nodes if (
        getattr(n, "type", "") == "test"
        or (getattr(n, "meta", {}) or {}).get("test_result")
        or (getattr(n, "collected_cases", None))
    )]

    # ---- 1. 测试矩阵 ----
    matrix: Dict[str, Dict[str, int]] = {
        "unit": {"nodes": 0, "total": 0, "passed": 0, "failed": 0},
        "integration": {"nodes": 0, "total": 0, "passed": 0, "failed": 0},
        "smoke": {"nodes": 0, "total": 0, "passed": 0, "failed": 0},
        "acceptance": {"nodes": 0, "total": 0, "passed": 0, "failed": 0},
    }
    for n in test_nodes:
        t = _classify_test_type(n)
        r = (getattr(n, "meta", {}) or {}).get("test_result") or {}
        matrix[t]["nodes"] += 1
        matrix[t]["total"] += int(r.get("total") or 0)
        matrix[t]["passed"] += int(r.get("passed") or 0)
        matrix[t]["failed"] += int(r.get("failed") or 0)

    # ---- 2/3/4. 失败用例 → 严重性 + 错误分级路由 ----
    severity_count = {k: 0 for k in SEVERITY}
    level_count: Dict[str, int] = {k: 0 for k in LEVEL_LABEL}
    routes: List[Dict[str, Any]] = []
    lifecycle = {
        "new": 0, "assigned": 0, "fixing": 0, "verifying": 0, "closed": 0,
    }
    for n in test_nodes:
        r = (getattr(n, "meta", {}) or {}).get("test_result") or {}
        hint = str(r.get("hint") or "E4")
        level = hint if hint in LEVEL_LABEL else "E4"
        fails = r.get("failures") or []
        for f in fails:
            sev = LEVEL_SEVERITY.get(level, "normal")
            severity_count[sev] += 1
            level_count[level] += 1
            route, target = LEVEL_ROUTE.get(level, ("R1", "任务修复"))
            routes.append({
                "test": str(f.get("test") or ""),
                "node": str(f.get("node") or getattr(n, "id", "")),
                "level": level, "level_label": LEVEL_LABEL[level],
                "severity": sev, "severity_label": SEVERITY[sev],
                "route": route, "route_label": ROUTE_LABEL.get(route, target),
                "target": target,
                "trace": str(f.get("trace") or "")[:300],
            })
            lifecycle["new"] += 1
            # 生命周期推进：按节点当前状态与修复次数推断真实阶段
            status = str(getattr(n, "status", "") or "")
            repairs = int((getattr(n, "meta", {}) or {}).get("repair_count", 0) or 0)
            if status == "done" or r.get("ok"):
                lifecycle["closed"] += 1
            elif repairs > 0 and status in ("running", "review"):
                lifecycle["fixing"] += 1
            elif status in ("claimed", "ready"):
                lifecycle["assigned"] += 1
            elif status == "failed":
                lifecycle["verifying"] += 1
            else:
                lifecycle["new"] += 1

    # ---- 汇总 ----
    total = sum(m["total"] for m in matrix.values())
    passed = sum(m["passed"] for m in matrix.values())
    failed = sum(m["failed"] for m in matrix.values())
    rate = round(100.0 * passed / total, 1) if total else 0.0
    return {
        "ppt_source": "PPT08《测试》：测试种类、Bug 报告、严重性、生命周期、测试矩阵",
        "matrix": [
            {"key": k, "label": {"unit": "单元测试", "integration": "集成测试",
                                  "smoke": "冒烟测试", "acceptance": "验收测试"}[k],
             **matrix[k]}
            for k in ("unit", "integration", "smoke", "acceptance")
        ],
        "summary": {"total": total, "passed": passed, "failed": failed,
                    "rate": rate, "test_nodes": len(test_nodes)},
        "lifecycle": {
            "stages": [
                {"key": k, "label": lbl, "count": lifecycle[k]}
                for k, lbl in (("new", "新建"), ("assigned", "指派"),
                               ("fixing", "修复"), ("verifying", "验证"),
                               ("closed", "关闭"))
            ],
            "note": "按当前任务图真实状态推断，修复回退记录来自 router/engine",
        },
        "severity": {
            "levels": [
                {"key": k, "label": SEVERITY[k], "count": severity_count[k]}
                for k in ("fatal", "critical", "normal", "minor")
            ]
        },
        "error_routing": {
            "levels": [
                {"code": code, "label": LEVEL_LABEL[code], "count": level_count[code],
                 "route": LEVEL_ROUTE[code][0], "route_label": ROUTE_LABEL.get(LEVEL_ROUTE[code][0], LEVEL_ROUTE[code][1])}
                for code in LEVEL_LABEL
            ],
            "failures": routes,
        },
        "note": "所有数值来自当前任务图 test_result 真实统计；尚未执行时为 0，不做模板填充。",
    }
