"""view.py — 任务图 → 画布投影（角色 A 交付，专门为 D 的 Canvas.vue / E 的面板服务）

为什么要这一层：
  后端业务模型是 TaskGraph(nodes/edges/phases)，D 的画布要的是 Vue Flow 的
  nodes/edges（带 position、type 必须是 PASSNODE/VERIFYNODE/GATESNODE/
  DECISIONNODE/TASKGRAPH 五种之一）。如果让 F 在中间手写转换，最容易踩的坑就是
  D 反复强调的那句：「后端返回的 type 叫 pass，你写的是 PASSNODE，节点就渲染成
  默认小方块」。所以由 A 直接产出画布投影，F 拿到就能塞给 loadGraph()，
  一次转换、全组无歧义。

五类节点的业务映射（可改 NODE_TYPE_MAP，改完画布立刻变）：
    test     -> GATESNODE    （质量门禁：Lint / Test 放行）
    review   -> DECISIONNODE （评审裁决：pass / fail 分支）
    architect-> VERIFYNODE   （规格与架构校验）
    coding / doc / integrate -> TASKGRAPH（任务组，可展开子任务）
    合成节点 -> PASSNODE     （Start / End）

布局：按拓扑层级（最长路径）自上而下分层，同层水平居中，
      保证箭头只往下走、不互相穿插，18 任务在一屏内可读。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import state as st
from graph import TaskGraph, TaskNode

NODE_TYPE_MAP: Dict[str, str] = {
    "test": "GATESNODE",
    "review": "DECISIONNODE",
    "architect": "VERIFYNODE",
    "coding": "TASKGRAPH",
    "doc": "TASKGRAPH",
    "integrate": "TASKGRAPH",
}

#: E 的旧版面板用 high/medium/low，这里给出映射，后端枚举保持 P0/P1/P2
PRIORITY_LABEL: Dict[str, str] = {"P0": "high", "P1": "medium", "P2": "low"}

#: 画布几何参数
LAYER_HEIGHT = 150
NODE_GAP_X = 240
START_Y = 40
START_X = 400


def node_type_of(task_type: str) -> str:
    return NODE_TYPE_MAP.get(task_type, "TASKGRAPH")


def _node_data(node: TaskNode, graph: TaskGraph) -> Dict[str, Any]:
    if node.children:
        total = len(node.children)
        done = sum(1 for c in node.children
                   if (graph.get_node(c) or node).status == st.DONE)
    else:
        total, done = 1, (1 if node.status == st.DONE else 0)
    view = st.STATE_VIEW.get(node.status, st.STATE_VIEW[st.PENDING])
    return {
        # ---- D 的画布必须字段 ----
        "id": node.id,
        "name": node.name,
        "type": node.type,
        "status": node.status,
        "doneCount": done,
        "totalCount": total,
        # ---- E 的详情面板 / 进度用 ----
        "description": node.description or node.artifact or node.name,
        "phase": node.phase,
        "priority": node.priority,
        "priorityLabel": PRIORITY_LABEL.get(node.priority, "medium"),
        "assignee_type": node.assignee_type or node.type,
        "artifact": node.artifact,
        "artifact_path": node.artifact_path,
        "artifact_meta": dict(node.artifact_meta or {}),
        # 测试节点能力增强：把用例明细透传给前端详情面板展示
        "test_result": (node.meta or {}).get("test_result"),
        "collected_cases": (node.meta or {}).get("collected_cases"),
        # 测试节点内嵌的 Benchmark 模型裁判结果（测试环节的一部分，非独立评测）
        "benchmark": (node.meta or {}).get("benchmark_result") or (node.meta or {}).get("benchmark"),
        "benchmark_checked": bool((node.meta or {}).get("benchmark_checked")),
        "benchmark_checkpoint": (node.meta or {}).get("benchmark_checkpoint"),
        # AI 自修复闭环摘要（错误回传 → 改源码 → 复测通过）
        "self_heal": (lambda sh: {"ok": bool(sh.get("ok")), "rounds": sh.get("rounds", 0),
                                  "reason": sh.get("reason", "")}
                      if isinstance(sh, dict) else None)((node.meta or {}).get("self_heal")),
        # 软件工程环节（第2/6/9讲）结构化数据透传，供详情面板展示
        "se_stage": (node.meta or {}).get("se_stage"),
        "se_data": (node.meta or {}).get("se_data"),
        "check": (node.meta or {}).get("check"),
        "issues": list(node.issues or []),
        "dod": node.dod,
        "attempts": node.attempts,
        "deps": list(node.deps),
        "one_shot": node.one_shot,
        "statusLabel": st.describe(node.status),
        "statusColor": view["color"],
        "children": list(node.children),
    }


def to_canvas(graph: TaskGraph, *, highlight: Optional[List[str]] = None) -> Dict[str, Any]:
    """TaskGraph → {nodes, edges}（Vue Flow 可直接消费）。

    highlight：C 返回的 affected 列表，命中节点加 highlight=True，
    D 的 Canvas 只要给这类节点挂 .node-affected（橙色边框闪烁）即可。
    """
    highlight = set(highlight or [])
    ranks = graph.ranks()
    by_rank: Dict[int, List[TaskNode]] = {}
    for n in graph.nodes.values():
        by_rank.setdefault(ranks.get(n.id, 0), []).append(n)

    nodes: List[Dict[str, Any]] = []
    # Start 合成节点
    nodes.append({
        "id": "__start__",
        "type": "PASSNODE",
        "position": {"x": START_X, "y": START_Y},
        "data": {"id": "__start__", "name": "项目启动", "status": st.DONE,
                 "type": "start", "doneCount": 1, "totalCount": 1,
                 "statusLabel": "已完成", "description": "编排流程起点"},
    })

    max_rank = max(ranks.values()) if ranks else 0
    for rank in range(max_rank + 1):
        row = sorted(by_rank.get(rank, []), key=lambda n: n.id)
        width = len(row)
        for i, node in enumerate(row):
            x = START_X + (i - (width - 1) / 2.0) * NODE_GAP_X
            data = _node_data(node, graph)
            if node.id in highlight:
                data["highlight"] = True
                data["affected"] = True
            nodes.append({
                "id": node.id,
                "type": node_type_of(node.type),
                "position": {"x": round(x), "y": START_Y + (rank + 1) * LAYER_HEIGHT},
                "data": data,
            })

    # End 合成节点
    end_y = START_Y + (max_rank + 2) * LAYER_HEIGHT
    ends = [n.id for n in graph.nodes.values() if not graph.successors(n.id)]
    nodes.append({
        "id": "__end__",
        "type": "PASSNODE",
        "position": {"x": START_X, "y": end_y},
        "data": {"id": "__end__", "name": "阶段交付", "type": "end",
                 "status": st.DONE if all((graph.get_node(e) or TaskNode()).status
                                          in st.TERMINAL_STATES for e in ends)
                           else st.PENDING,
                 "doneCount": 0, "totalCount": 1, "statusLabel": "进行中",
                 "description": "编排流程终点"},
    })

    edges: List[Dict[str, Any]] = []
    for i, n in enumerate(graph.nodes.values()):
        if not n.deps:
            edges.append({"id": f"e-start-{n.id}", "source": "__start__",
                          "target": n.id, "label": "logic", "animated": False})
    for e in graph.edges:
        src = graph.get_node(e["from"])
        running = bool(src and src.status in (st.RUNNING, st.CLAIMED))
        edges.append({
            "id": f"e-{e['from']}-{e['to']}",
            "source": e["from"],
            "target": e["to"],
            "label": e.get("type", "logic"),
            "animated": running,
            "type": "smoothstep",
        })
    for tid in ends:
        edges.append({"id": f"e-end-{tid}", "source": tid, "target": "__end__",
                      "label": "logic", "animated": False})

    return {
        "nodes": nodes,
        "edges": edges,
        "legend": {
            "PASSNODE": "起点/终点",
            "VERIFYNODE": "规格校验",
            "GATESNODE": "质量门禁",
            "DECISIONNODE": "评审裁决",
            "TASKGRAPH": "任务组",
        },
        "version": graph.version,
    }


def to_task_list(graph: TaskGraph) -> List[Dict[str, Any]]:
    """扁平任务列表，E 的 TaskListPanel / DetailPanel / ProgressBar 直接吃。

    字段与 E 现有 tasks 数组完全一致，多给了 statusLabel / priorityLabel，
    E 只需把 priority 换成 priorityLabel 即可无缝替换 mock 数据。
    """
    result: List[Dict[str, Any]] = []
    for n in graph.nodes.values():
        d = _node_data(n, graph)
        d.pop("highlight", None)
        result.append(d)
    return result


def to_payload(graph: TaskGraph, *, highlight: Optional[List[str]] = None) -> Dict[str, Any]:
    """/api/graph 的完整响应体：业务图 + 画布投影 + 面板数据 + 进度，四合一。"""
    return {
        "graph": graph.to_dict(),
        "canvas": to_canvas(graph, highlight=highlight),
        "tasks": to_task_list(graph),
        "phases": graph.phase_groups(),
        "progress": graph.progress(),
        "version": graph.version,
    }


if __name__ == "__main__":
    import json

    from demo_graph import build_demo_graph

    g = build_demo_graph()
    payload = to_payload(g)
    print("画布节点数：", len(payload["canvas"]["nodes"]),
          "边数：", len(payload["canvas"]["edges"]))
    print("节点类型分布：", sorted({n["type"] for n in payload["canvas"]["nodes"]}))
    print(json.dumps(payload["canvas"]["nodes"][1], ensure_ascii=False, indent=1))
