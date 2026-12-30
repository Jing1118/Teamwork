"""ChangeManager（角色 C 交付物之二）。

五类运行时变更（见设计方案第五章）：
  INSERT  - 插入任务：新节点入图、声明依赖、环检测
  MODIFY  - 修改任务：更新字段、version+1，可选级联回退
  REDO    - 重做任务：计算下游闭包，running→cancelled，done/review→pending
  CANCEL  - 取消任务：目标任务及下游 cancelled
  INVOKE  - 临时调用：生成一次性高优先级任务

设计要点：
- 变更请求先入队，串行应用（单写者），保证一致性；
- 每次变更做环检测与状态校验，非法则拒绝并发布 change_rejected；
- 变更前后都发布 change_applied / 相关 task_* 事件，写入 trace；
- 每次 apply 返回 ChangeResult，含 version、变更类型、受影响任务 id 列表，
  供 F 给画布做「受影响任务高亮」；
- A 的 Scheduler 每轮先调用 apply_pending() 处理队列里的变更。
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from eventbus import EventBus
from graph import TaskGraph, TaskNode


class ChangeType(str, Enum):
    INSERT = "INSERT"
    MODIFY = "MODIFY"
    REDO = "REDO"
    CANCEL = "CANCEL"
    INVOKE = "INVOKE"


@dataclass
class ChangeRequest:
    type: ChangeType
    payload: Dict[str, Any] = field(default_factory=dict)
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class ChangeResult:
    success: bool
    change_type: ChangeType
    version: int
    affected: List[str]           # 受影响的任务 id（F 用于高亮）
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "change_type": self.change_type.value,
            "version": self.version,
            "affected": self.affected,
            "reason": self.reason,
        }


class ChangeManager:
    def __init__(self, graph: TaskGraph, event_bus: EventBus) -> None:
        self.graph = graph
        self.bus = event_bus
        self._queue: List[ChangeRequest] = []
        self._lock = threading.Lock()

    # ---------- 入队 ----------
    def enqueue(self, req: ChangeRequest) -> str:
        with self._lock:
            self._queue.append(req)
        # 入队不发事件，真正应用时才发 change_applied，避免事件名污染
        return req.request_id

    # 便捷入口（F / AI 对话 / 手动编辑都调这些）
    def insert_task(self, node: TaskNode, deps: Optional[List[str]] = None) -> str:
        if deps is not None:
            node.deps = list(deps)
        return self.enqueue(ChangeRequest(
            ChangeType.INSERT, {"node": node.to_dict()},
        ))

    def modify_task(self, task_id: str, fields: Dict[str, Any],
                    cascade_redo: bool = False, *, relink: bool = False) -> str:
        """relink=True 时允许显式重写 deps（AI「在某任务之前插入」场景），
        仍会做存在性校验与环检测，非法则整条拒绝。"""
        return self.enqueue(ChangeRequest(
            ChangeType.MODIFY,
            {"task_id": task_id, "fields": fields,
             "cascade_redo": cascade_redo, "relink": relink},
        ))

    def redo_task(self, task_id: str) -> str:
        return self.enqueue(ChangeRequest(
            ChangeType.REDO, {"task_id": task_id},
        ))

    def cancel_task(self, task_id: str) -> str:
        return self.enqueue(ChangeRequest(
            ChangeType.CANCEL, {"task_id": task_id},
        ))

    def invoke_agent(self, agent_type: str, name: str, *,
                     deps: Optional[List[str]] = None,
                     artifact: str = "") -> str:
        one_shot = TaskNode(
            id=f"INVOKE-{uuid.uuid4().hex[:8].upper()}",
            name=name,
            type=agent_type,
            phase="临时调用",
            deps=deps or [],
            assignee_type=agent_type,
            status="pending",
            priority="P0",          # 一次性任务高优先级
            artifact=artifact,
            dod="一次性调用完成即归档",
            attempts=0,
            one_shot=True,
        )
        return self.enqueue(ChangeRequest(
            ChangeType.INVOKE, {"node": one_shot.to_dict()},
        ))

    # ---------- A 调度循环每轮调用 ----------
    def apply_pending(self) -> List[ChangeResult]:
        """串行应用队列中所有待处理变更。"""
        results: List[ChangeResult] = []
        while True:
            with self._lock:
                if not self._queue:
                    break
                req = self._queue.pop(0)
            results.append(self._apply(req))
        return results

    def pending_count(self) -> int:
        with self._lock:
            return len(self._queue)

    # ---------- 具体变更实现 ----------
    def _apply(self, req: ChangeRequest) -> ChangeResult:
        handler = {
            ChangeType.INSERT: self._do_insert,
            ChangeType.MODIFY: self._do_modify,
            ChangeType.REDO: self._do_redo,
            ChangeType.CANCEL: self._do_cancel,
            ChangeType.INVOKE: self._do_invoke,
        }[req.type]
        try:
            result = handler(req.payload)
        except Exception as e:  # noqa: BLE001
            result = ChangeResult(False, req.type, self.graph.version, [], str(e))
            self.bus.publish(
                "change_rejected",
                payload={
                    "request_id": req.request_id,
                    "change_type": req.type.value,
                    "reason": str(e),
                },
            )
        if result.success:
            self.graph.version += 1
            self.bus.publish(
                "change_applied",
                payload={
                    "request_id": req.request_id,
                    "change_type": req.type.value,
                    "affected": result.affected,
                    "version": self.graph.version,
                },
            )
        result.version = self.graph.version
        return result

    def _do_insert(self, payload: Dict[str, Any]) -> ChangeResult:
        node_data = payload["node"]
        node = TaskNode.from_dict(node_data)
        if node.id in self.graph.nodes:
            return ChangeResult(False, ChangeType.INSERT, self.graph.version,
                                [], f"task id exists: {node.id}")
        # 依赖必须存在
        for dep in node.deps:
            if dep not in self.graph.nodes:
                return ChangeResult(
                    False, ChangeType.INSERT, self.graph.version, [],
                    f"dependency not found: {dep}",
                )
        self.graph.add_node(node)
        # 环检测
        if self.graph.has_cycle():
            self.graph.remove_node(node.id)
            return ChangeResult(
                False, ChangeType.INSERT, self.graph.version, [],
                "cycle detected after insert",
            )
        self.bus.publish("task_created", task_id=node.id,
                         payload=node.to_dict())
        return ChangeResult(True, ChangeType.INSERT, self.graph.version,
                            [node.id])

    def _do_modify(self, payload: Dict[str, Any]) -> ChangeResult:
        task_id = payload["task_id"]
        fields = payload.get("fields", {})
        cascade = payload.get("cascade_redo", False)
        relink = bool(payload.get("relink", False))
        node = self.graph.get_node(task_id)
        if not node:
            return ChangeResult(False, ChangeType.MODIFY, self.graph.version,
                                [], f"task not found: {task_id}")
        # 依赖重联（显式 relink 才允许，用于「在 X 之前插入」）：
        # 校验依赖存在 → 改 deps → 重建边 → 环检测，失败则回滚并拒绝
        if relink and "deps" in fields:
            new_deps = [d for d in (fields.get("deps") or []) if d != task_id]
            missing = [d for d in new_deps if d not in self.graph.nodes]
            if missing:
                return ChangeResult(False, ChangeType.MODIFY, self.graph.version,
                                    [], f"dependency not found: {', '.join(missing)}")
            old_deps = list(node.deps)
            node.deps = list(new_deps)
            self.graph.rebuild_edges()
            if self.graph.has_cycle():
                node.deps = old_deps
                self.graph.rebuild_edges()
                return ChangeResult(False, ChangeType.MODIFY, self.graph.version,
                                    [], "cycle detected after deps relink")
            self.bus.publish("task_relinked", task_id=task_id,
                             payload={"deps": new_deps})
        # 禁止改动 id / deps 结构（依赖变更走 INSERT/删边，避免状态错乱）
        protected = {"id", "deps"}
        for k, v in fields.items():
            if k in protected:
                continue
            if hasattr(node, k):
                setattr(node, k, v)
        affected = [task_id]
        if cascade:
            closure = self.graph.downstream_closure(task_id)
            self._reset_downstream(task_id, closure)
            affected.extend(closure)
        # 字段变更后若任务已 done，回退自身为 pending 以重新执行
        if node.status == "done":
            node.status = "pending"
            node.attempts = max(0, node.attempts)
        self.bus.publish("task_ready", task_id=task_id,
                         payload={"fields": list(fields.keys())})
        return ChangeResult(True, ChangeType.MODIFY, self.graph.version,
                            affected)

    def _do_redo(self, payload: Dict[str, Any]) -> ChangeResult:
        task_id = payload["task_id"]
        node = self.graph.get_node(task_id)
        if not node:
            return ChangeResult(False, ChangeType.REDO, self.graph.version,
                                [], f"task not found: {task_id}")
        closure = self.graph.downstream_closure(task_id)
        affected = [task_id] + closure

        # 目标任务：done/review → pending，running → cancelled→pending，attempts+1
        if node.status in ("running", "claimed"):
            self._cancel_and_pending(node)
        elif node.status in ("done", "review", "failed"):
            node.status = "pending"
        node.attempts += 1
        self.bus.publish("task_redone", task_id=task_id,
                         payload={"attempts": node.attempts})

        self._reset_downstream(task_id, closure)
        return ChangeResult(True, ChangeType.REDO, self.graph.version, affected)

    def _do_cancel(self, payload: Dict[str, Any]) -> ChangeResult:
        task_id = payload["task_id"]
        node = self.graph.get_node(task_id)
        if not node:
            return ChangeResult(False, ChangeType.CANCEL, self.graph.version,
                                [], f"task not found: {task_id}")
        closure = self.graph.downstream_closure(task_id)
        affected = [task_id] + closure
        node.status = "cancelled"
        self.bus.publish("task_cancelled", task_id=task_id,
                         payload={"reason": "explicit cancel"})
        for cid in closure:
            cn = self.graph.get_node(cid)
            if cn and cn.status not in ("cancelled", "done"):
                cn.status = "cancelled"
                self.bus.publish("task_cancelled", task_id=cid,
                                 payload={"reason": "downstream of cancelled"})
        return ChangeResult(True, ChangeType.CANCEL, self.graph.version, affected)

    def _do_invoke(self, payload: Dict[str, Any]) -> ChangeResult:
        # INVOKE 本质是 INSERT 一个一次性高优先级任务
        res = self._do_insert(payload)
        res.change_type = ChangeType.INVOKE
        return res

    # ---------- 工具 ----------
    def _reset_downstream(self, task_id: str, closure: List[str]) -> None:
        """回退闭包：running→cancelled，done/review/failed→pending。"""
        for cid in closure:
            cn = self.graph.get_node(cid)
            if not cn:
                continue
            if cn.status in ("running", "claimed"):
                self._cancel_and_pending(cn)
            elif cn.status in ("done", "review", "failed"):
                cn.status = "pending"

    def _cancel_and_pending(self, node: TaskNode) -> None:
        """运行中任务先 cancelled（释放智能体语义），再 pending 以便重排。"""
        node.status = "cancelled"
        self.bus.publish("task_cancelled", task_id=node.id,
                         payload={"reason": "redo/running rollback"})
        node.status = "pending"
