"""EventBus + TraceRecorder（角色 C 交付物之一）。

对接契约（来自 B 模块对接说明）：
- C 通过 set_event_sink(callback) 注册回调，接收 B 吐出的事件；
- 事件名首日统一：claimed / running / done / failed（B 侧），
  C 内部统一为 task_* / change_* 命名，两种命名都兼容；
- 回调必须「不抛异常、不阻塞 IO」，因此 EventBus 内部对 subscriber 异常做捕获吞掉；
- 事件按序写入 trace/events.jsonl，含 ts / event / task_id / agent / payload；
- 同时提供面向 F 的事件出口 recent_events() / get_events_since()，
  F 轮询 /api/events 即可取到事件流。

事件类型全集（见设计方案第六章）：
task_created / task_ready / task_claimed / task_running /
task_done / task_failed / task_redone / task_cancelled /
change_applied / change_rejected / agent_registered / run_finished
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


# B 侧事件名 -> C 侧标准事件名的兼容映射
_B_EVENT_ALIASES = {
    "claimed": "task_claimed",
    "running": "task_running",
    "done": "task_done",
    "failed": "task_failed",
}

DEFAULT_EVENTS = (
    "task_created", "task_ready", "task_claimed", "task_running",
    "task_done", "task_failed", "task_redone", "task_cancelled",
    "change_applied", "change_rejected", "agent_registered", "run_finished",
)


EventCallback = Callable[[Dict[str, Any]], None]


@dataclass
class Event:
    event: str
    ts: float = field(default_factory=time.time)
    task_id: Optional[str] = None
    agent: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)
    seq: int = 0
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event": self.event,
            "ts": self.ts,
            "task_id": self.task_id,
            "agent": self.agent,
            "payload": self.payload,
            "seq": self.seq,
            "event_id": self.event_id,
        }


class TraceRecorder:
    """把事件按序写入 JSONL 文件；线程安全，append-only。"""

    def __init__(self, trace_path: str) -> None:
        self.trace_path = trace_path
        os.makedirs(os.path.dirname(trace_path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        # 新建（或清空）trace 文件，保证一次运行一份完整记录
        with open(self.trace_path, "w", encoding="utf-8") as f:
            f.write("")

    def write(self, ev: Event) -> None:
        line = json.dumps(ev.to_dict(), ensure_ascii=False)
        with self._lock:
            with open(self.trace_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")


class EventBus:
    """事件总线：订阅/发布 + trace 持久化 + 对外事件出口。"""

    def __init__(self, trace_path: str = "trace/events.jsonl") -> None:
        self._subscribers: List[EventCallback] = []
        self._events: List[Event] = []
        self._seq = 0
        self._lock = threading.Lock()
        self.recorder = TraceRecorder(trace_path)

    # ---------- 订阅 ----------
    def subscribe(self, callback: EventCallback) -> None:
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: EventCallback) -> None:
        with self._lock:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

    # B 模块对接：set_event_sink(callback) 注册回调接收 B 吐出的事件
    def set_event_sink(self, callback: EventCallback) -> None:
        """供 B 调用：B 执行过程中把事件回调到这里。

        约定：callback 不抛异常、不阻塞 IO；这里再做一层兜底捕获。
        """
        self.subscribe(callback)

    # ---------- 发布 ----------
    def publish(
        self,
        event: str,
        *,
        task_id: Optional[str] = None,
        agent: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Event:
        event = _B_EVENT_ALIASES.get(event, event)
        with self._lock:
            self._seq += 1
            ev = Event(
                event=event,
                task_id=task_id,
                agent=agent,
                payload=payload or {},
                seq=self._seq,
            )
            self._events.append(ev)
            subs = list(self._subscribers)
        # 持久化（在锁外写盘，但 recorder 自带锁）
        self.recorder.write(ev)
        # 通知订阅者：逐个调用，异常吞掉，保证不阻塞其它订阅者 / 不影响发布者
        for cb in subs:
            try:
                cb(ev.to_dict())
            except Exception:  # noqa: BLE001  契约要求回调不抛，这里兜底
                pass
        return ev

    # ---------- 面向 F 的事件出口 ----------
    def recent_events(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            return [e.to_dict() for e in self._events[-limit:]]

    def get_events_since(self, seq: int) -> List[Dict[str, Any]]:
        """F 轮询用：返回 seq 之后的事件（含 seq+1）。"""
        with self._lock:
            return [e.to_dict() for e in self._events if e.seq > seq]

    def all_events(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [e.to_dict() for e in self._events]

    @property
    def trace_path(self) -> str:
        return self.recorder.trace_path
