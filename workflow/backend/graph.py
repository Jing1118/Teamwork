"""graph.py — TaskGraph / TaskNode（角色 A 交付物之一，也是全组共享的数据契约）

本文件是「任务图」的唯一权威实现：
  · TaskNode  —— 与《六人任务划分与开发计划》3.1 的字段表逐字段对齐，并兼容 C 扩展的 one_shot；
  · TaskGraph —— nodes / edges / phases / version 容器，支持运行时增删节点与边（动态变更的数据基础）；
  · 装载时做环检测（拓扑排序）与依赖校验，非法图直接拒绝；
  · 就绪计算 is_ready(t) = deps 全部 done；ready_set() 给出本轮的候选任务；
  · downstream_closure() 提供 REDO / CANCEL 的回退闭包；
  · to_dict() / from_dict() 是 A↔B↔C↔F 之间唯一的序列化格式。

被谁依赖：
  · B  agents.py 只读 task.type / status / artifact / attempts（鸭子类型，无需 import 本文件）；
  · C  change.py 直接 `from graph import TaskGraph, TaskNode`，用到 nodes / add_node /
    remove_node / get_node / has_cycle / downstream_closure / version；
  · F  main.py 装配、序列化后经 /api/graph 输出。
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, Iterable, List, Optional, Sequence

import state as st

#: 合法任务类型（B 的 5 个 Agent + 集成类）
TASK_TYPES: Sequence[str] = ("architect", "coding", "review", "test", "doc", "integrate")


class GraphError(ValueError):
    """图结构非法（环、依赖缺失、id 重复等）。"""


# =====================================================================
# TaskNode
# =====================================================================
@dataclass
class TaskNode:
    """任务节点。字段与共享契约 3.1 一致，末尾 3 个为 C/前端扩展字段（可选）。"""

    id: str = ""
    name: str = ""
    type: str = "coding"          # architect / coding / review / test / doc / integrate
    phase: str = ""               # 所属阶段，如 "阶段三 核心编码"
    deps: List[str] = field(default_factory=list)
    assignee_type: str = ""       # 建议认领的智能体类型；空则取 type
    status: str = st.PENDING      # 8 态之一，见 state.py
    priority: str = "P1"          # P0 / P1 / P2
    artifact: str = ""            # 产出物描述（执行后写回实际产出摘要）
    dod: str = ""                 # 完成判据
    attempts: int = 0             # 已执行次数
    # ---- 扩展字段（不影响 A/B/C 的核心逻辑）----
    one_shot: bool = False        # C 的 INVOKE 生成的一次性任务
    description: str = ""         # E 的右侧详情面板展示用
    children: List[str] = field(default_factory=list)  # 子任务 id（双击展开用）
    meta: Dict[str, Any] = field(default_factory=dict)  # 前端自由扩展（高亮/坐标等）
    # ---- 真实执行契约（v11 新增，旧数据缺省也不会破坏兼容）----
    executor: str = "agent"       # agent / tool / human
    inputs: List[Dict[str, Any]] = field(default_factory=list)   # 规格/上游产物引用
    outputs: List[str] = field(default_factory=list)             # 期望写出的文件
    acceptance: List[str] = field(default_factory=list)          # 可机器/人工验收的判据
    context_budget: int = 12000   # 本节点上下文预算（token 估算）
    error_policy: Dict[str, Any] = field(default_factory=dict)   # max_retry/route_to/escalate_to
    # ---- 真实产物落盘（artifacts.py 回填）----
    artifact_path: str = ""       # 产物文件相对 artifacts/ 的路径
    artifact_meta: Dict[str, Any] = field(default_factory=dict)  # 行数/大小/校验统计
    issues: List[Dict[str, Any]] = field(default_factory=list)  # 本任务暴露的问题清单

    # ---------- 序列化 ----------
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        # 保证 JSON 可序列化 + 字段齐全（缺省值也给前端，避免 undefined）
        d["deps"] = list(d.get("deps") or [])
        d["children"] = list(d.get("children") or [])
        d["meta"] = dict(d.get("meta") or {})
        if not d.get("assignee_type"):
            d["assignee_type"] = d.get("type", "")
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TaskNode":
        """宽松反序列化：忽略未知字段，缺失字段用默认值（对接 C 的 payload 很必要）。"""
        if isinstance(d, TaskNode):
            return copy.deepcopy(d)
        data = {k: v for k, v in dict(d).items() if k in cls.__dataclass_fields__}
        for key in ("deps", "children", "inputs", "outputs", "acceptance", "issues"):
            if key in data and data[key] is None:
                data[key] = []
        for key in ("meta", "artifact_meta", "error_policy"):
            if key in data and data[key] is None:
                data[key] = {}
        return cls(**data)

    # ---------- 便捷属性 ----------
    @property
    def assignee(self) -> str:
        return self.assignee_type or self.type

    def clone(self) -> "TaskNode":
        return copy.deepcopy(self)

    def is_done(self) -> bool:
        return self.status == st.DONE

    def is_closed(self) -> bool:
        """是否已终结（done / cancelled）——不参与就绪计算。"""
        return st.is_terminal(self.status)

    def summary(self) -> str:
        return f"{self.id}[{self.status}] {self.name}"


# =====================================================================
# TaskGraph
# =====================================================================
class TaskGraph:
    """任务图容器：nodes(dict) + edges(list) + phases(list) + version(int)。

    edges 元素格式固定为 {"from": id, "to": id, "type": "logic"}，
    与设计方案 2.3 的 TaskGraph 定义一致；D 的画布需要的 source/target
    由 view.py 做一次投影，不污染业务模型。
    """

    def __init__(
        self,
        nodes: Optional[Iterable[TaskNode]] = None,
        edges: Optional[List[Dict[str, str]]] = None,
        phase_order: Optional[List[str]] = None,
        version: int = 1,
    ) -> None:
        self.nodes: Dict[str, TaskNode] = {}
        self.edges: List[Dict[str, str]] = []
        self.version: int = version
        self._phase_order: List[str] = list(phase_order or [])
        for n in nodes or []:
            self.add_node(n, add_edges=False)
        if edges:
            for e in edges:
                self.add_edge(e["from"], e["to"], e.get("type", "logic"))
        else:
            # 依据 deps 自动补边，保证 edges 与 deps 永不脱节
            self.rebuild_edges()

    # ---------------- 节点 ----------------
    def add_node(self, node: TaskNode, *, add_edges: bool = True) -> TaskNode:
        if not node.id:
            raise GraphError("task id 不能为空")
        if node.id in self.nodes:
            raise GraphError(f"task id 重复：{node.id}")
        if not node.status:
            node.status = st.PENDING
        if not node.assignee_type:
            node.assignee_type = node.type
        self.nodes[node.id] = node
        if node.phase and node.phase not in self._phase_order:
            self._phase_order.append(node.phase)
        if add_edges:
            for dep in node.deps:
                if dep in self.nodes:
                    self.add_edge(dep, node.id)
        return node

    def remove_node(self, task_id: str) -> bool:
        """删节点 + 删掉所有关联边 + 从其它节点的 deps 里摘除。"""
        if task_id not in self.nodes:
            return False
        self.nodes.pop(task_id)
        self.edges = [e for e in self.edges
                      if e["from"] != task_id and e["to"] != task_id]
        for n in self.nodes.values():
            if task_id in n.deps:
                n.deps.remove(task_id)
        return True

    def get_node(self, task_id: str) -> Optional[TaskNode]:
        return self.nodes.get(task_id)

    def has_node(self, task_id: str) -> bool:
        return task_id in self.nodes

    def node_list(self) -> List[TaskNode]:
        return list(self.nodes.values())

    def __len__(self) -> int:
        return len(self.nodes)

    def __contains__(self, task_id: str) -> bool:
        return task_id in self.nodes

    # ---------------- 边 ----------------
    def add_edge(self, frm: str, to: str, edge_type: str = "logic") -> bool:
        if frm not in self.nodes or to not in self.nodes:
            return False
        if frm == to:
            raise GraphError(f"不允许自环：{frm}")
        for e in self.edges:
            if e["from"] == frm and e["to"] == to:
                return False
        self.edges.append({"from": frm, "to": to, "type": edge_type})
        # 保持 deps 与 edges 双向一致
        dep_node = self.nodes[to]
        if frm not in dep_node.deps:
            dep_node.deps.append(frm)
        return True

    def remove_edge(self, frm: str, to: str) -> bool:
        before = len(self.edges)
        self.edges = [e for e in self.edges
                      if not (e["from"] == frm and e["to"] == to)]
        n = self.nodes.get(to)
        if n and frm in n.deps:
            n.deps.remove(frm)
        return len(self.edges) != before

    def rebuild_edges(self) -> None:
        """完全依据各节点 deps 重建边表（装载时的标准化动作）。"""
        edges: List[Dict[str, str]] = []
        seen = set()
        for n in self.nodes.values():
            for dep in n.deps:
                if dep in self.nodes and (dep, n.id) not in seen:
                    seen.add((dep, n.id))
                    edges.append({"from": dep, "to": n.id, "type": "logic"})
        self.edges = edges

    def successors(self, task_id: str) -> List[str]:
        """直接下游。"""
        return [e["to"] for e in self.edges if e["from"] == task_id]

    def predecessors(self, task_id: str) -> List[str]:
        """直接上游（以 deps 为准，保证不会漏）。"""
        node = self.nodes.get(task_id)
        return list(node.deps) if node else []

    # ---------------- 环检测 / 拓扑 ----------------
    def has_cycle(self) -> bool:
        """Kahn 拓扑排序判环：能排完 → 无环。"""
        indeg = {tid: 0 for tid in self.nodes}
        for e in self.edges:
            if e["to"] in indeg:
                indeg[e["to"]] += 1
        queue = [tid for tid, d in indeg.items() if d == 0]
        visited = 0
        while queue:
            cur = queue.pop()
            visited += 1
            for nxt in self.successors(cur):
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    queue.append(nxt)
        return visited != len(self.nodes)

    def find_cycle(self) -> List[str]:
        """返回一条具体的环路径（报错信息里给人看），无环返回 []。"""
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {tid: WHITE for tid in self.nodes}
        stack: List[str] = []

        def dfs(u: str) -> List[str]:
            color[u] = GRAY
            stack.append(u)
            for v in self.successors(u):
                if color.get(v, BLACK) == WHITE:
                    got = dfs(v)
                    if got:
                        return got
                elif color.get(v) == GRAY:
                    idx = stack.index(v)
                    return stack[idx:] + [v]
            stack.pop()
            color[u] = BLACK
            return []

        for tid in self.nodes:
            if color[tid] == WHITE:
                got = dfs(tid)
                if got:
                    return got
        return []

    def topo_order(self) -> List[str]:
        """拓扑序；有环抛 GraphError（装载阶段必须失败）。"""
        indeg = {tid: 0 for tid in self.nodes}
        for e in self.edges:
            indeg[e["to"]] += 1
        queue = sorted([tid for tid, d in indeg.items() if d == 0])
        order: List[str] = []
        while queue:
            cur = queue.pop(0)
            order.append(cur)
            for nxt in sorted(self.successors(cur)):
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    queue.append(nxt)
            queue.sort()
        if len(order) != len(self.nodes):
            raise GraphError(f"任务图存在循环依赖：{' -> '.join(self.find_cycle())}")
        return order

    def ranks(self) -> Dict[str, int]:
        """层级（最长路径深度），供画布纵向布局。"""
        rank: Dict[str, int] = {}
        for tid in self.topo_order():
            deps = [rank[d] for d in self.predecessors(tid) if d in rank]
            rank[tid] = (max(deps) + 1) if deps else 0
        return rank

    # ---------------- 闭包 ----------------
    def downstream_closure(self, task_id: str) -> List[str]:
        """下游闭包（不含自身），BFS 序，C 的 REDO / CANCEL 直接用。"""
        if task_id not in self.nodes:
            return []
        seen: List[str] = []
        visited = {task_id}
        queue = [task_id]
        while queue:
            cur = queue.pop(0)
            for nxt in self.successors(cur):
                if nxt not in visited:
                    visited.add(nxt)
                    seen.append(nxt)
                    queue.append(nxt)
        return seen

    def upstream_closure(self, task_id: str) -> List[str]:
        """上游闭包（不含自身）。"""
        if task_id not in self.nodes:
            return []
        seen: List[str] = []
        visited = {task_id}
        queue = [task_id]
        while queue:
            cur = queue.pop(0)
            for prev in self.predecessors(cur):
                if prev not in visited:
                    visited.add(prev)
                    seen.append(prev)
                    queue.append(prev)
        return seen

    # ---------------- 就绪计算 ----------------
    def is_ready(self, task_id: str) -> bool:
        """isReady(t) = t 处于 pending 且 deps 全部 done。"""
        node = self.nodes.get(task_id)
        if not node or node.status != st.PENDING:
            return False
        for dep in node.deps:
            d = self.nodes.get(dep)
            if d is None or d.status != st.DONE:
                return False
        return True

    def ready_set(self) -> List[TaskNode]:
        """本轮就绪集：pending 且依赖全 done。"""
        return [n for n in self.nodes.values() if self.is_ready(n.id)]

    def recompute_ready(self) -> List[str]:
        """把满足条件的 pending 转 ready，返回本次新就绪的 id 列表。"""
        changed: List[str] = []
        for n in self.nodes.values():
            if n.status == st.PENDING and self.is_ready(n.id):
                # 被 Error Router 回退过的任务重新就绪时，清除一次性 routed 标记，
                # 否则它第二次失败时不会再触发路由。
                if isinstance(getattr(n, "meta", None), dict):
                    n.meta.pop("routed", None)
                n.status = st.READY
                changed.append(n.id)
        return changed

    # ---------------- 统计 ----------------
    def progress(self, *, exclude_one_shot: bool = True) -> Dict[str, Any]:
        nodes = [n for n in self.nodes.values()
                 if not (exclude_one_shot and n.one_shot)]
        total = len(nodes)
        done = sum(1 for n in nodes if n.status == st.DONE)
        cancelled = sum(1 for n in nodes if n.status == st.CANCELLED)
        counter = st.status_counter(nodes)
        return {
            "total": total,
            "done": done,
            "cancelled": cancelled,
            "percent": round(done * 100.0 / total, 1) if total else 0.0,
            "by_status": counter,
            "one_shot": sum(1 for n in self.nodes.values() if n.one_shot),
        }

    def phase_groups(self) -> List[Dict[str, Any]]:
        """按 phase 分组（顺序按首次出现），供左侧面板 / 进度条使用。"""
        groups: Dict[str, List[TaskNode]] = {}
        for n in self.nodes.values():
            groups.setdefault(n.phase or "未分组", []).append(n)
        order = [p for p in self._phase_order if p in groups]
        order += [p for p in groups if p not in order]
        result = []
        for i, phase in enumerate(order, start=1):
            items = groups[phase]
            total = len(items)
            done = sum(1 for n in items if n.status == st.DONE)
            result.append({
                "phase_id": f"P{i}",
                "name": phase,
                "tasks": [n.id for n in items],
                "total": total,
                "done": done,
                "percent": round(done * 100.0 / total, 1) if total else 0.0,
            })
        return result

    # ---------------- 校验 ----------------
    def validate(self) -> List[str]:
        """装载前的结构校验，返回问题清单（空列表=通过）。"""
        problems: List[str] = []
        for n in self.nodes.values():
            if not st.is_valid_state(n.status):
                problems.append(f"{n.id}: 非法状态 {n.status}")
            if n.priority not in st.PRIORITY_ORDER:
                problems.append(f"{n.id}: 非法优先级 {n.priority}")
            for dep in n.deps:
                if dep not in self.nodes:
                    problems.append(f"{n.id}: 依赖不存在 {dep}")
                elif dep == n.id:
                    problems.append(f"{n.id}: 依赖自身")
            if not n.name:
                problems.append(f"{n.id}: 缺少任务名")
        if self.has_cycle():
            problems.append(f"存在循环依赖：{' -> '.join(self.find_cycle())}")
        return problems

    def assert_valid(self) -> "TaskGraph":
        problems = self.validate()
        if problems:
            raise GraphError("任务图非法：" + "；".join(problems))
        return self

    # ---------------- 序列化 ----------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [dict(e) for e in self.edges],
            "phases": self.phase_groups(),
            "version": self.version,
            "progress": self.progress(),
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "TaskGraph":
        nodes = [TaskNode.from_dict(x) for x in d.get("nodes", [])]
        phases = [p.get("name") if isinstance(p, dict) else p
                  for p in d.get("phases", [])]
        return cls(nodes=nodes, edges=d.get("edges"), phase_order=phases,
                   version=int(d.get("version", 1)))

    def to_json(self, **kwargs) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, **kwargs)

    def snapshot(self) -> Dict[str, Any]:
        """变更前后快照，写 trace 用（防外部改引用）。"""
        return copy.deepcopy(self.to_dict())

    def clone(self) -> "TaskGraph":
        return TaskGraph.from_dict(self.to_dict())

    # ---------------- 调试 ----------------
    def table(self) -> str:
        rows = [f"{'id':<8}{'status':<10}{'prio':<5}{'type':<10}{'deps':<16}name"]
        for n in self.nodes.values():
            rows.append(f"{n.id:<8}{n.status:<10}{n.priority:<5}"
                        f"{n.type:<10}{','.join(n.deps)[:15]:<16}{n.name}")
        return "\n".join(rows)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<TaskGraph v{self.version} nodes={len(self.nodes)} edges={len(self.edges)}>"


# =====================================================================
# 构造工具
# =====================================================================
def build_graph(tasks: Iterable[Dict[str, Any]], *, version: int = 1) -> TaskGraph:
    """从「任务字典列表」建图：自动按 deps 生成边、按出现顺序生成 phases。"""
    graph = TaskGraph(version=version)
    for item in tasks:
        graph.add_node(TaskNode.from_dict(item), add_edges=False)
    graph.rebuild_edges()
    return graph.assert_valid()


if __name__ == "__main__":
    g = build_graph([
        {"id": "T-1", "name": "A", "type": "architect", "phase": "阶段一", "deps": []},
        {"id": "T-2", "name": "B", "type": "coding", "phase": "阶段一", "deps": ["T-1"]},
        {"id": "T-3", "name": "C", "type": "test", "phase": "阶段二", "deps": ["T-2"]},
    ])
    print(g.table())
    print("拓扑序：", g.topo_order())
    print("层级：", g.ranks())
    print("就绪集：", [n.id for n in g.ready_set()])
    print("下游闭包 T-1：", g.downstream_closure("T-1"))
    print("进度：", g.progress())
    print(g.to_json(indent=1)[:200], "...")
