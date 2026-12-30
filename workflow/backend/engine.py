"""engine.py — Scheduler 调度引擎（角色 A 交付物之二，编排层的核心）

职责：把 TaskGraph 里的任务真正「跑起来」——每轮循环处理变更、重算就绪集、
按优先级派发给 AgentPool 认领执行、回收结果、处理失败重试、判定收敛。

调度循环（与《设计方案》4.2 一致，⑦ 步）：

    ① apply_changes()      处理 ChangeManager 队列中的待应用变更（C 提供）
    ② poll_finished()      回收上一轮派发出去的执行结果（异步执行天然如此）
    ③ refresh_ready()      pending 且依赖全 done → ready，发 task_ready
    ④ dispatch()           按 priority 升序 / attempts 少者先，受全局并行度约束，
                           交 pool.claim() 认领（B 提供），在线程池里执行
    ⑤ review_hook()        coding 类任务完成后自动补关联 review 任务（可关）
    ⑥ handle_failures()    failed 且 attempts < 上限 → ready 重试；否则 cancelled + 告警
    ⑦ converged()          全部终态且无在飞任务、无待处理变更 → 收敛，发 run_finished

并行度：全局默认 3（max_parallel），单类智能体并发由 B 的 AgentPool 自己控制。

与 B 的接口（B 的签名已冻结，本文件不做任何改动，只按契约调用）：
    pool.claim(task)  -> Agent | None
    pool.execute(agent, task) -> ExecutionResult
    pool.pool_status() -> dict

与 C 的接口：
    change_manager.apply_pending() -> List[ChangeResult]
    change_manager.pending_count() -> int

事件：本文件只发 task_ready / run_finished / 调度层告警；
claimed / running / done / failed 由 B 在执行过程中自己发，避免重复。
"""
from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
from typing import Any, Callable, Dict, List, Optional

import state as st
from graph import TaskGraph, TaskNode
import gate
import router


# =====================================================================
# 无 B 时的降级桩（第 5 天 Mock 自测用；联调时一定用 B 的 AgentPool）
# =====================================================================
class _StubAgent:
    """极简 Agent：只为验证 A 的调度循环，不承担任何真实智能体职责。"""

    def __init__(self, agent_id: str, agent_type: str, max_concurrency: int = 2):
        self.agent_id = agent_id
        self.agent_type = agent_type
        self.max_concurrency = max_concurrency
        self.running_tasks: List[str] = []
        self.delay = 0.02

    @property
    def is_available(self) -> bool:
        return len(self.running_tasks) < self.max_concurrency

    def claim(self, task) -> bool:
        if task.type != self.agent_type or not self.is_available:
            return False
        self.running_tasks.append(task.id)
        task.status = st.CLAIMED
        return True

    def execute(self, task):
        task.status = st.RUNNING
        time.sleep(self.delay)
        task.status = st.DONE
        task.artifact = f"[stub:{self.agent_type}] {task.name} 完成"
        task.attempts += 1
        if task.id in self.running_tasks:
            self.running_tasks.remove(task.id)
        return {"task_id": task.id, "status": "done", "artifact": task.artifact}


class StubAgentPool:
    """降级池：A 单独自测时冒充 B 的 AgentPool，接口与 B 完全一致。"""

    def __init__(self, llm_mode: str = "mock"):
        self.agents: Dict[str, _StubAgent] = {}
        for t in ("architect", "coding", "review", "test", "doc", "integrate"):
            self.register(_StubAgent(f"{t}-stub", t))

    def register(self, agent: _StubAgent) -> str:
        self.agents[agent.agent_id] = agent
        return agent.agent_id

    def claim(self, task):
        for a in self.agents.values():
            if a.claim(task):
                return a
        return None

    def execute(self, agent, task):
        return agent.execute(task)

    def pool_status(self) -> Dict[str, Any]:
        return {aid: {"type": a.agent_type, "running": list(a.running_tasks),
                      "available": a.is_available} for aid, a in self.agents.items()}

    def set_event_sink(self, sink) -> None:  # 与 B 同签名，占位
        return None


# =====================================================================
# 认领视图：让 A 的 assignee_type 覆盖真正生效，且不改 B 的一行代码
# =====================================================================
class _ClaimView:
    """交给 B 的 AgentPool 看的轻量视图。

    B 的 claim()/execute() 只按 `task.type` 匹配能力，而契约里真正决定
    「谁来干」的是 assignee_type（例如 AI 指令“这个任务交给测试 Agent”只改
    assignee_type）。本视图把 assignee 映射成 type 交给 B，其余读写全部
    透传到真实节点，保证状态/产物/次数仍落在同一个 TaskNode 上。
    """

    def __init__(self, node: TaskNode):
        object.__setattr__(self, "_node", node)
        object.__setattr__(self, "id", node.id)
        object.__setattr__(self, "name", node.name)
        object.__setattr__(self, "type", node.assignee or node.type)

    def __getattr__(self, item: str):
        return getattr(object.__getattribute__(self, "_node"), item)

    def __setattr__(self, key: str, value: Any) -> None:
        if key in ("_node", "id", "name", "type"):
            object.__setattr__(self, key, value)
        else:
            setattr(object.__getattribute__(self, "_node"), key, value)


# =====================================================================
# Scheduler
# =====================================================================
class Scheduler:
    def __init__(
        self,
        graph: TaskGraph,
        pool: Any = None,
        change_manager: Any = None,
        bus: Any = None,
        *,
        max_parallel: int = 3,
        max_attempts: int = 2,
        review_hook: bool = True,
        lock: Optional[threading.RLock] = None,
        tick: float = 0.05,
        verbose: bool = True,
    ) -> None:
        self.graph = graph
        self.pool = pool if pool is not None else StubAgentPool()
        self.change_manager = change_manager
        self.bus = bus
        self.max_parallel = max_parallel
        self.max_attempts = max_attempts
        self.review_hook = review_hook
        self.lock = lock or threading.RLock()
        self.tick = tick
        self.verbose = verbose

        self.round = 0
        self.running: Dict[str, Future] = {}
        self.rounds_log: List[Dict[str, Any]] = []
        self.stop_reason: str = ""
        self.converged_flag = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._executor = ThreadPoolExecutor(max_workers=max(1, max_parallel),
                                            thread_name_prefix="agent")
        self._stuck = 0
        self.agent_of: Dict[str, str] = {}
        self.auto_approve_gates = False
        # 停滞检测（借鉴 AutoGen Magentic-One 的 max_stalls / progress ledger 与
        # TimeoutTermination）：语义终止 + 硬预算之外，再识别「一直在跑但进度不变」
        # 的空转。必须大于单任务硬预算（AI 前端 _AI_WEB_HARD_BUDGET=480s），
        # 避免真模型长任务在正常分段推进时被 240s 误杀。
        self.stall_timeout: float = 600.0
        self._last_progress_sig: Optional[tuple] = None
        self._last_progress_at: float = 0.0
        self._stall_rounds = 0

    # ---------------- 事件 ----------------
    def _emit(self, event: str, *, task_id: Optional[str] = None,
              agent: Optional[str] = None, payload: Optional[Dict] = None) -> None:
        if not self.bus:
            return
        try:
            self.bus.publish(event, task_id=task_id, agent=agent, payload=payload or {})
        except Exception:  # 事件失败绝不影响调度
            pass

    def _log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    # ---------------- ① 处理变更 ----------------
    def apply_changes(self) -> List[Dict[str, Any]]:
        if not self.change_manager:
            return []
        results = []
        for r in self.change_manager.apply_pending():
            d = r.to_dict() if hasattr(r, "to_dict") else dict(r)
            results.append(d)
            self._log(f"  [变更] {d['change_type']} success={d['success']} "
                      f"affected={d.get('affected')} reason={d.get('reason', '')}")
        return results

    # ---------------- ② 回收执行结果 ----------------
    def poll_finished(self) -> List[Dict[str, Any]]:
        finished: List[Dict[str, Any]] = []
        for tid, fut in list(self.running.items()):
            node = self.graph.get_node(tid)
            # 兜底回收：node 已是终态但 future 仍占用 running（例如同一 agent 并发
            # 执行真模型任务时，ThreadPoolExecutor 的 Future 未正常置 done，但
            # agent.execute() 内部已把 node.status 写成 done/failed 并发出事件）。
            # 节点状态是流程的权威来源；future 只是执行句柄，不能让它把图卡死。
            node_terminal = node is not None and node.status in st.TERMINAL_STATES
            if not fut.done() and not node_terminal:
                continue
            del self.running[tid]
            if not fut.done():
                # future 卡住但节点已终态：按节点状态回收，不再等 future。
                self._log(f"  [兜底回收] {tid} future 未 done 但节点已 {node.status}，"
                          f"按节点终态回收（避免死锁）")
                finished.append({"task_id": tid, "status": node.status,
                                 "recovered": True})
                if node.status == "done":
                    self._maybe_review_hook(node)
                continue
            try:
                result = fut.result()
            except Exception as e:  # 智能体内部异常 → 计一次失败
                if node:
                    node.status = st.FAILED
                    node.attempts += 1
                    self._emit("task_failed", task_id=tid,
                               payload={"reason": f"agent exception: {e}"})
                finished.append({"task_id": tid, "status": "failed", "error": str(e)})
                continue
            status = (result.get("status") if isinstance(result, dict)
                      else getattr(result, "status", "done"))
            finished.append({"task_id": tid, "status": status})
            if node and status == "done":
                self._maybe_review_hook(node)
            elif node and status == "failed" and node.type == "test" \
                    and not (getattr(node, "meta", {}) or {}).get("routed"):
                # v11：测试失败 → 错误分级 → 回退到具体节点（不是原地重试）
                if router.route_failure(self, node, result):
                    finished[-1]["status"] = "routed"
                    self._log(f"  [错误路由] {tid} 失败 → 已回退到 "
                              f"{(getattr(node, 'meta', {}) or {}).get('route_to', '?')}")
        return finished

    # ---------------- ③ 重算就绪集 ----------------
    def refresh_ready(self) -> List[str]:
        new_ready = self.graph.recompute_ready()
        for tid in new_ready:
            self._emit("task_ready", task_id=tid, payload={"round": self.round})
        return new_ready

    # ---------------- ④ 派发 ----------------
    def _candidates(self) -> List[TaskNode]:
        nodes = [n for n in self.graph.nodes.values() if n.status == st.READY]
        return sorted(nodes, key=lambda n: (st.priority_rank(n.priority),
                                            n.attempts, n.id))

    def dispatch(self) -> List[str]:
        dispatched: List[str] = []
        free = self.max_parallel - len(self.running)
        if free <= 0:
            return dispatched
        for node in self._candidates():
            if free <= 0:
                break
            agent = self.pool.claim(_ClaimView(node))
            if agent is None:
                continue          # 该类型智能体占满 / 无此能力，下一轮再试
            fut = self._executor.submit(self._execute_one, agent, node)
            self.running[node.id] = fut
            self.agent_of[node.id] = getattr(agent, "agent_id", str(agent))
            dispatched.append(node.id)
            free -= 1
            self._log(f"  [派发] {node.id} -> {self.agent_of[node.id]}"
                      f" (优先级 {node.priority}, 第 {node.attempts + 1} 次)")
        return dispatched

    def _execute_one(self, agent: Any, node: TaskNode) -> Any:
        return self.pool.execute(agent, _ClaimView(node))

    # ---------------- ⑤ 评审钩子 ----------------
    def _maybe_review_hook(self, node: TaskNode) -> None:
        """coding 任务完成且下游没有 review/test 时，自动补一个评审任务。"""
        if not self.review_hook or node.type != "coding" or node.one_shot:
            return
        downstream = self.graph.downstream_closure(node.id)
        if any((self.graph.get_node(d) or node).type in ("review", "test")
               for d in downstream):
            return
        new_id = f"R-{node.id}"
        if self.graph.has_node(new_id):
            return
        review_node = TaskNode(
            id=new_id,
            name=f"评审：{node.name}",
            type="review",
            phase=node.phase,
            deps=[node.id],
            assignee_type="review",
            status=st.PENDING,
            priority=node.priority,
            artifact="评审意见（自动生成）",
            dod="评审结论 pass 或列出打回项",
            description=f"评审钩子：{node.id} 完成后自动生成",
        )
        try:
            if self.change_manager:
                self.change_manager.insert_task(review_node, deps=[node.id])
            else:
                self.graph.add_node(review_node)
            self._log(f"  [评审钩子] {node.id} 完成 → 自动补 {new_id}")
        except Exception as e:  # 钩子失败不能影响主流程
            self._log(f"  [评审钩子] 跳过：{e}")

    # ---------------- ⑥ 失败处理 ----------------
    def handle_failures(self) -> Dict[str, List[str]]:
        retried: List[str] = []
        given_up: List[str] = []
        for n in self.graph.nodes.values():
            if n.status != st.FAILED:
                continue
            if n.id in self.running:
                continue
            # 已由 Error Router 回退的节点：等 ChangeManager 下一轮重排，不再原地重试
            if (getattr(n, "meta", {}) or {}).get("routed"):
                continue
            # AI 自修复也必须有明确上限：单个任务最多 3 次，避免 8×5 次模型调用的空转循环
            limit = (min(max(self.max_attempts, 3), 3) if getattr(self, "auto_heal", False)
                     else self.max_attempts)
            if n.attempts < limit:
                n.status = st.READY
                retried.append(n.id)
                self._emit("task_ready", task_id=n.id,
                           payload={"retry": True, "attempts": n.attempts,
                                    "auto_heal": bool(getattr(self, "auto_heal", False))})
                self._log(f"  [重试] {n.id} 第 {n.attempts} 次失败，转 ready 重排")
            else:
                n.status = st.CANCELLED
                given_up.append(n.id)
                self._emit("task_failed", task_id=n.id,
                           payload={"give_up": True, "attempts": n.attempts})
                self._log(f"  [放弃] {n.id} 已失败 {n.attempts} 次，置为 cancelled 并告警")
        return {"retried": retried, "given_up": given_up}

    # ---------------- ⑦ 收敛判定 ----------------
    def converged(self) -> bool:
        if self.running:
            return False
        if self.change_manager and self.change_manager.pending_count():
            return False
        for n in self.graph.nodes.values():
            if n.status not in st.TERMINAL_STATES:
                return False
        return True

    def _open_tasks(self) -> List[TaskNode]:
        return [n for n in self.graph.nodes.values()
                if n.status not in st.TERMINAL_STATES]

    # ---------------- 单轮 ----------------
    def step(self) -> Dict[str, Any]:
        self.round += 1
        with self.lock:
            changes = self.apply_changes()
            finished = self.poll_finished()
            gates = gate.check_gates(self.graph, self.bus)
            new_ready = self.refresh_ready()
        dispatched = self.dispatch()
        with self.lock:
            failures = self.handle_failures()
            done_rank = self.graph.progress()
        report = {
            "round": self.round,
            "changes": changes,
            "finished": finished,
            "gates": gates,
            "new_ready": new_ready,
            "dispatched": dispatched,
            "retried": failures["retried"],
            "given_up": failures["given_up"],
            "running": list(self.running.keys()),
            "progress": done_rank,
            "converged": self.converged(),
        }
        self.rounds_log.append(report)
        if self.verbose:
            p = done_rank
            self._log(f"[第 {self.round} 轮] 完成 {p['done']}/{p['total']} "
                      f"({p['percent']}%) 在飞 {len(self.running)} "
                      f"就绪 {len(new_ready)} 派发 {len(dispatched)}"
                      + (f" 待审批 {len(gates)}" if gates else ""))
        return report

    # ---------------- 停滞检测 ----------------
    def _progress_sig(self, report: Dict[str, Any]) -> tuple:
        p = report.get("progress") or {}
        attempts_sum = sum(getattr(n, "attempts", 0) for n in self.graph.nodes.values())
        return (p.get("done"), p.get("failed"), p.get("cancelled"),
                p.get("total"), len(report.get("running") or []),
                len(report.get("gates") or []), attempts_sum)

    def _check_stall(self, report: Dict[str, Any]) -> bool:
        """连续无进展判定：签名变化即刷新，超过 stall_timeout 秒返回 True。"""
        now = time.time()
        sig = self._progress_sig(report)
        if sig != self._last_progress_sig:
            self._last_progress_sig = sig
            self._last_progress_at = now
            self._stall_rounds = 0
            return False
        self._stall_rounds += 1
        limit = max(self.stall_timeout, 600.0) if (report.get("running") or []) else self.stall_timeout
        return (now - self._last_progress_at) >= limit

    # ---------------- 循环 ----------------
    def run(self, max_rounds: int = 500, on_round: Optional[Callable] = None) -> Dict[str, Any]:
        """阻塞跑完整个流程（脚本 / 自测 / /api/run?sync=1 用）。"""
        self._stop.clear()
        self._last_progress_sig = None
        self._last_progress_at = time.time()
        self._stall_rounds = 0
        start = time.time()
        while self.round < max_rounds:
            if self._stop.is_set():
                self.stop_reason = getattr(self, "loop_guard_reason", "") or "stopped"
                break
            # 全局轮次熔断：真模型任务耗时长、自动修复还会额外占轮次，
            # 30 轮容易误伤正常流程；放宽到 60 轮，仍足以阻断无效循环。
            round_cap = 60 if getattr(self, "auto_heal", False) else 30
            if self.round >= round_cap and not self.converged_flag:
                self.loop_guard_reason = "round_guard"
                self.stop_reason = "loop_guard"
                self._log("[熔断] 第 %d 轮仍未收敛，停止修复循环" % self.round)
                self.stop()
                break
            # 人工门：全 AI 流程下由 AI 按审批包证据自动放行（结论写审计台账），
            # 不再 sleep 等人；显式关闭自动审批时保留原人工等待语义。
            if not self.running and gate.pending_gates(self.graph):
                if getattr(self, "auto_approve_gates", False):
                    approved = 0
                    for g in gate.pending_gates(self.graph):
                        try:
                            gate.decide(self.graph, g.id, "approve",
                                        by="AI 自动审批（全 AI 流程）",
                                        comment="全 AI 流程：依据审批包证据与完成判据自动放行，结论写入审计台账",
                                        bus=self.bus, change_manager=self.change_manager)
                            approved += 1
                            self._emit("gate_auto_approved", task_id=g.id,
                                       payload={"name": g.name,
                                                "by": "AI 自动审批（全 AI 流程）"})
                        except Exception as e:  # 例如测试未全绿禁止放行：如实记录并停止空转
                            self._log(f"  [人工门] {g.id} 自动审批被拒：{e}")
                            self._emit("gate_auto_blocked", task_id=g.id,
                                       payload={"name": g.name, "reason": str(e)})
                    self._log(f"  [人工门] 全 AI 自动放行 {approved} 个门")
                    if not approved:
                        # 一个都放不出去时不要无限空转，明确停机并留痕
                        self.stop_reason = "gate_blocked"
                        self.stop()
                        break
                    continue
                time.sleep(max(self.tick, 0.5))
                continue
            report = self.step()
            if on_round:
                on_round(report)
            if self._check_stall(report):
                self.stop_reason = "stalled"
                self._log("[停滞] 连续 %d 轮、%.0fs 进度签名无变化，判定停滞退出"
                          % (self._stall_rounds, self.stall_timeout))
                self._emit("stall_detected", payload={
                    "round": self.round,
                    "stall_rounds": self._stall_rounds,
                    "stall_timeout": self.stall_timeout,
                    "progress": report.get("progress"),
                    "running": report.get("running"),
                })
                self.stop()
                break
            if report["converged"]:
                self.converged_flag = True
                self.stop_reason = "converged"
                break
            # 死锁检测：无在飞、无就绪、无待审批门、仍有未终态任务
            if not self.running and not self.graph.ready_set() \
                    and not gate.pending_gates(self.graph) \
                    and not (self.change_manager and self.change_manager.pending_count()):
                self._stuck += 1
                if self._stuck >= 3:
                    self.stop_reason = "deadlock"
                    self._log("  [警告] 无在飞任务且无就绪任务，仍有未完成节点，判定死锁退出")
                    break
            else:
                self._stuck = 0
            # 关键修复：有在飞任务时，不要每 tick 空转一轮（真模型任务要几十秒，
            # 0.05s/tick 会在任务完成前把 max_rounds 耗尽，导致任务完成后再无人回收、
            # 图卡死在"在飞 N"）。改为阻塞等待至少一个 future 完成，让轮次只在
            # 有实际进展时递增；无在飞任务时才用短 sleep 让位给变更/门禁轮询。
            in_flight = [fut for fut in self.running.values()]
            if in_flight:
                # 等待在飞任务完成，但不消耗调度轮次：真模型单个任务可达几十秒，
                # 若每 0.5s 空转一轮，几百轮就会在任务完成前耗尽 max_rounds，任务
                # 完成后再无人回收、图卡死。这里分段 wait，至少留出一个 future
                # 完成的时机；分段是为了能及时响应 stop 信号。
                wait_deadline = time.time() + 600.0  # 单个任务最长等 10 分钟
                while in_flight and not self._stop.is_set() and time.time() < wait_deadline:
                    done_set, _ = wait(in_flight, timeout=2.0,
                                       return_when=FIRST_COMPLETED)
                    if done_set:
                        break
                    in_flight = [f for f in self.running.values() if not f.done()]
            else:
                time.sleep(self.tick)
        if self.converged_flag or self.stop_reason in (
                "converged", "deadlock", "stopped", "stalled", "loop_guard", "gate_blocked"):
            self._emit("run_finished", payload={
                "rounds": self.round,
                "stop_reason": self.stop_reason or "max_rounds",
                "progress": self.graph.progress(),
                "elapsed": round(time.time() - start, 2),
            })
        result = {
            "rounds": self.round,
            "stop_reason": self.stop_reason or "max_rounds",
            "converged": self.graph.progress()["done"] + self.graph.progress()["cancelled"]
                         == self.graph.progress()["total"],
            "elapsed": round(time.time() - start, 2),
            "progress": self.graph.progress(),
            "snapshot": self.graph.snapshot(),
        }
        return result

    # ---------------- 异步（供 HTTP 接口用） ----------------
    def start(self, max_rounds: int = 500) -> Dict[str, Any]:
        if self._thread and self._thread.is_alive():
            return {"started": False, "reason": "already running"}
        self._stop.clear()
        self.stop_reason = ""
        self.converged_flag = False

        def loop():
            try:
                self.run(max_rounds=max_rounds)
            finally:
                self._log(f"[调度结束] {self.stop_reason} | 共 {self.round} 轮")

        self._thread = threading.Thread(target=loop, name="scheduler", daemon=True)
        self._thread.start()
        return {"started": True, "round": self.round}

    def stop(self) -> Dict[str, Any]:
        self._stop.set()
        return {"stopping": True}

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def shutdown(self) -> None:
        self._stop.set()
        self._executor.shutdown(wait=False)

    # ---------------- 状态快照 ----------------
    def status(self) -> Dict[str, Any]:
        with self.lock:
            prog = self.graph.progress()
            pool_status: Dict[str, Any] = {}
            try:
                pool_status = self.pool.pool_status()
            except Exception:
                pass
            return {
                "round": self.round,
                "running_now": list(self.running.keys()),
                "is_running": self.is_running,
                "converged": self.converged(),
                "stop_reason": self.stop_reason,
                "stall_rounds": self._stall_rounds,
                "stall_timeout": self.stall_timeout,
                "max_parallel": self.max_parallel,
                "max_attempts": self.max_attempts,
                "progress": prog,
                "version": self.graph.version,
                "pool": pool_status,
                "pending_changes": (self.change_manager.pending_count()
                                    if self.change_manager else 0),
                # 诊断：每个在飞 future 的 done() 与节点真实状态（排查 future 卡死）
                "fut_diag": [
                    {"id": tid, "future_done": fut.done(),
                     "node_status": (self.graph.get_node(tid).status
                                     if self.graph.get_node(tid) else None)}
                    for tid, fut in list(self.running.items())
                ],
            }


# =====================================================================
# 便捷入口
# =====================================================================
def run_graph(graph: TaskGraph, pool: Any = None, **kwargs) -> Dict[str, Any]:
    return Scheduler(graph, pool, **kwargs).run()


if __name__ == "__main__":
    from demo_graph import build_demo_graph

    g = build_demo_graph()
    sched = Scheduler(g, StubAgentPool(), max_parallel=3, verbose=True)
    out = sched.run()
    print("\n结果：", out["stop_reason"], out["progress"])
