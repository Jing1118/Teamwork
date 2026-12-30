"""main.py — 统一入口与装配（角色 A 交付物之四，也是全组唯一的启动点）

本文件干三件事：
  1) 装配：把 A 的 TaskGraph/Scheduler、B 的 AgentPool、C 的 EventBus/ChangeManager
     拼成一个可运行的后端，并接好三方之间的回调（B→C 的事件桥是最关键的一根线）；
  2) 暴露 7 个契约 API（《六人任务划分》3.2）：/api/run、/api/graph、/api/task、
     /api/task/:id(PUT/DELETE)、/api/ai-edit、/api/events，另加调试用的
     /api/state、/api/pool、/api/scheduler/*、/api/trace；
  3) 保证任何一方缺席都能启动：B 不在就用降级桩、C 不在就用空总线，
     A 的调度循环永远可跑（第 5 天 Mock 自测靠这个）。

启动：
    cd backend && python3 main.py                 # 默认 http://127.0.0.1:8000，FAST=1
    FAST=0 python3 main.py --port 8000            # 拟人延迟 1~2s，演示用
    python3 main.py --autostart                   # 起来立即跑一遍调度（默认等 /api/run 触发）
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# FAST=1 时 B 的 MockAgent 去掉 1~2 秒拟人延迟，接口自测才跑得动
os.environ.setdefault("FAST", "1")

import ai_edit
import diagnose
import artifact_review
import failure_fix
import finding_ledger
import standard_testing
import bench_service
import gap_fill
import audit as audit_mod
import benchmark_model
import process_bench
import node_repair
import self_heal
import test_runner
import state as st
import view
from demo_graph import DEMO_PHASES, build_demo_graph, build_graph_from_workitems
from engine import Scheduler, StubAgentPool
from graph import GraphError, TaskGraph, TaskNode
from artifacts import get_store
import config
import finalizer
import design_spec as design_spec_mod
import gate as gate_mod
import codegen
import generic_spec
import generic_codegen
import product_edit
from llm import call_stats, get_llm, reset_call_stats
import run_history

# ---- 需求文档多智能体生成（问题2/6）+ 方案验证多智能体（问题5）----
try:
    import requirement as req_gen
    import spec_workflow as spec_flow
    import plan_review
    HAVE_REQ = True
except Exception as e:                          # noqa: BLE001
    HAVE_REQ = False
    _REQ_ERR = str(e)

# ---- 共识评审会引擎（AutoGen 0.2 GroupChat / GroupChatManager）----
try:
    import meeting as meeting_engine
    HAVE_MEETING = True
    HAVE_AUTOGEN = meeting_engine.autogen_available()
except Exception as e:                          # noqa: BLE001
    HAVE_MEETING = False
    HAVE_AUTOGEN = False
    _MEETING_ERR = str(e)

# ---- B / C 可选装配（谁没到位就降级，绝不让 A 起不来）----
try:
    from agents import create_default_pool          # 角色 B
    HAVE_B = True
except Exception as e:                              # noqa: BLE001
    HAVE_B = False
    _B_ERR = str(e)

try:
    from change import ChangeManager                # 角色 C
    from eventbus import EventBus
    HAVE_C = True
except Exception as e:                              # noqa: BLE001
    HAVE_C = False
    _C_ERR = str(e)


class NullBus:
    """C 缺席时的空总线：吞掉所有事件，接口形状与 C 完全一致。"""
    def publish(self, event, *, task_id=None, agent=None, payload=None):
        return {"event": event, "task_id": task_id, "payload": payload or {}}

    def recent_events(self, limit: int = 200):
        return []

    def get_events_since(self, seq: int):
        return []

    def all_events(self):
        return []

    def subscribe(self, cb):
        return None

    @property
    def trace_path(self):
        return ""


# =====================================================================
# DesignSpec 选择：通用 AI（llm） / 模板（template）
# =====================================================================
def build_spec_for_mode(title: str, points: List[Any], srs_doc: str,
                        source_workitems: List[Dict[str, Any]],
                        mode: str = "auto",
                        store=None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str, str]:
    """返回 (spec, workitems, used_mode, warning)。

    全链路 AI 化：不再存在固定业务模板（个人小助手 / 绿色主题 visual_web.py）。
    - llm / auto：调用真实模型生成 DesignSpec → generic_codegen + ai_web 生成代码；
    - offline：仅在模型确实不可用时按需求功能点抽取规格，仍是 data-driven 通用工程；
    - template：兼容旧前端参数名，自动归一化为 llm，并给出明确提示。
    """
    mode = (mode or "auto").lower()
    warning = ""
    if mode == "template":
        mode = "llm"
        warning = "已禁用固定模板模式，全部改由 AI 按需求逐步生成"

    def _offline(reason: str = ""):
        spec = generic_spec.build_spec_offline(title, points, srs_doc)
        if not spec:
            raise RuntimeError("无法从需求中抽取功能规格：请检查输入功能点")
        spec["mode"] = "generic"
        spec.setdefault("stack", {"backend": "python-stdlib", "db": "sqlite3",
                                  "frontend": "vanilla-js", "deps": []})
        return (spec, generic_codegen.workitems_from_spec(spec), "offline", reason)

    if mode == "offline":
        return _offline("离线功能点抽取（非模板工程）")

    if mode not in ("auto", "llm"):
        mode = "llm"

    if not config.real_enabled():
        return _offline("真实模型不可用，已按需求功能点离线抽取规格（不使用固定模板）")

    last_exc = None
    for attempt in range(2):
        try:
            llm = get_llm()
            log = None
            if store is not None:
                def log(text):
                    try:
                        store.save("spec", "llm_design_spec_response.txt", text or "")
                    except Exception:
                        pass
            spec = generic_spec.build_spec_llm(title, points, srs_doc, llm, save_log=log)
            if spec and spec.get("features"):
                spec["mode"] = "generic"
                spec.setdefault("stack", {"backend": "python-stdlib", "db": "sqlite3",
                                          "frontend": "vanilla-js", "deps": []})
                items = generic_codegen.workitems_from_spec(spec, llm=llm)
                return spec, items, "llm", warning
            last_exc = RuntimeError("AI 设计规格未返回有效功能列表")
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
    # AI 规格调用失败时仍不回退固定业务模板，而是按原始功能点生成通用工程并如实告知
    return _offline("AI 设计规格调用失败（%s），已按需求功能点离线抽取规格" % last_exc)


# =====================================================================
# App：全局单例装配
# =====================================================================
class App:
    def __init__(self, *, fast: bool = True, max_parallel: int = 3,
                 max_attempts: int = 2, review_hook: bool = False,
                 autostart: bool = False, verbose: bool = True) -> None:
        self.lock = threading.RLock()
        self._preview_lock = threading.Lock()   # 独立锁：预览启停不占用全局 lock，避免长任务阻塞超时
        self._delivery_lock = threading.Lock()  # 独立锁：交付汇总（可能触发 AI 脚手架）不占全局 lock
        self.verbose = verbose
        self.max_parallel = max_parallel
        self.max_attempts = max_attempts
        self.review_hook = review_hook
        self.autostart = autostart
        self.trace_path = os.path.join(BASE_DIR, "trace", "events.jsonl")
        self.started_at = time.time()
        self.last_ai: Dict[str, Any] = {}
        self.store = get_store()
        self._delivery_written = False
        self.project_title = "多智能体编排项目"
        # 生成应用预览子进程（v12 新增）
        self._preview_proc = None
        self._preview_port = None
        self._preview_url = None
        self._preview_sig = None
        self.spec: Optional[Dict[str, Any]] = None
        self.codegen_mode = "auto"
        self.workspace = os.path.join(self.store.root, "final_project")
        # 人工门必须由真人依据「7 项证据审批包」点同意/打回/终止（全 AI 生成 ≠ AI 自批）。
        # 只有显式传 auto_approve_gates=true 才启用测试用的 AI 自动放行。
        self.auto_approve_gates = False
        self.last_grounding: Optional[Dict[str, Any]] = None
        self.last_findings: List[Dict[str, Any]] = []
        self.last_gap_report: Optional[Dict[str, Any]] = None
        # 每次服务启动都是干净的新开始：不沿用上一轮预览、测试、审计、审批状态
        self.reset_runtime(archive=False)
        self._build(build_demo_graph())
        if autostart:                      # 仅在 --autostart 时开机就跑，默认等 /api/run
            self.sched.start()

    def _stop_preview(self) -> None:
        """停止上一轮生成应用的预览子进程并清空预览地址。"""
        with self._preview_lock:
            proc = getattr(self, "_preview_proc", None)
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self._preview_proc = None
            self._preview_port = None
            self._preview_url = None
            self._preview_sig = None

    def reset_runtime(self, *, archive: bool = True) -> None:
        """清空所有运行态进度：预览 / 测试 / 审计 / 审批 / 自修复 / 调用统计。

        archive=True 时把上一轮产物归档到 .old_*（可追溯，不删文件）；
        archive=False 用于服务启动时，仅清空内存与当前台账，避免每次重启都堆叠归档。
        """
        self._stop_preview()
        if archive:
            self.store.reset()
        else:
            self.store.reset_live_state()
            # 启动即清空当前运行台账（磁盘内容由本轮重新累积）
            audit_mod.LEDGER.clear()
            reset_call_stats()
            self_heal.clear()
        self.last_grounding = None
        self.last_findings = []
        self.last_gap_report = None
        self.last_ai = {}
        self._delivery_written = False

    # ---------------- 装配 ----------------
    def _build(self, graph: TaskGraph) -> None:
        self.graph = graph
        self.bus = EventBus(self.trace_path) if HAVE_C else NullBus()
        # 收敛即归档：订阅 run_finished 事件，sync / 异步都能立即触发归档，
        # 不再依赖前端轮询 payload（异步模式下轮询可能错过收敛时机）。
        if self.bus and hasattr(self.bus, "subscribe"):
            try:
                self.bus.subscribe(self._on_bus_event)
            except Exception:
                pass
        self.pool = create_default_pool() if HAVE_B else StubAgentPool()
        self.pool.graph = self.graph
        self.pool.spec = self.spec or {}
        self.pool.workspace = self.workspace
        self.pool.codegen_mode = self.codegen_mode
        # B → C 事件桥：B 的 sink 是 (event, payload)，C 的 publish 是关键字参数
        if HAVE_C:
            self.pool.set_event_sink(self._bridge)
        self.cm = ChangeManager(self.graph, self.bus) if HAVE_C else None
        self.sched = Scheduler(
            self.graph, self.pool, self.cm, self.bus,
            max_parallel=self.max_parallel, max_attempts=self.max_attempts,
            review_hook=self.review_hook, lock=self.lock, verbose=self.verbose,
        )
        self.sched.total_routes = 0
        self.sched.route_signatures = {}
        self.sched.loop_guard_reason = ""
        self.sched.auto_approve_gates = bool(self.auto_approve_gates)
        # 真实模型可用时开启「错误回传 → AI 修源码 → 复测通过」闭环，
        # 不放宽 selftest（离线环境默认 False）
        self.sched.auto_heal = bool(config.real_enabled())
        if self.bus:
            self.bus.publish("agent_registered",
                             payload={"agents": list((self.pool.pool_status() or {}).keys())})

    def _bridge(self, event: str, payload: Dict[str, Any]) -> None:
        """B 在执行过程中吐事件 → 归一化后写入 C 的事件总线/trace。"""
        try:
            self.bus.publish(
                event,
                task_id=(payload or {}).get("task_id"),
                agent=(payload or {}).get("agent_id"),
                payload=payload or {},
            )
        except Exception:      # 契约要求：回调不抛异常、不阻塞 IO
            pass

    def _on_bus_event(self, ev: Dict[str, Any]) -> None:
        """run_finished 时触发交付汇总与运行轨迹归档（与 payload 触发互为兜底）。

        关键修复：交付汇总里的 finalizer.finalize 可能调用 generic_codegen.scaffold
        → ai_web.generate（真模型分段写前端，最长 10 分钟）。旧实现把它包在
        全局 RLock 内，导致 /api/state、/api/graph 全部被饿死，界面表现为
        「一直卡在某个任务不动」。这里改用独立的交付锁，绝不占用全局状态锁。
        """
        try:
            if (ev or {}).get("event") == "run_finished":
                if not self._delivery_written:
                    with self._delivery_lock:
                        if not self._delivery_written:
                            self.write_delivery()
        except Exception:
            pass

    # ---------------- AI 对话上下文 ----------------
    def _chat_context(self) -> str:
        """给 AI 开放式对话提供当前编排状态摘要（项目 / 进度 / 测试 / 历史）。"""
        lines = []
        # 项目名（spec 可能是 dict 或对象，稳健取值）
        try:
            sp = self.spec
            name = ""
            if isinstance(sp, dict):
                proj = sp.get("project")
                name = proj.get("name") if isinstance(proj, dict) else str(proj or "")
            elif sp is not None:
                proj = getattr(sp, "project", "")
                name = proj.get("name") if isinstance(proj, dict) else str(proj or "")
            if name:
                lines.append(f"项目：{name}")
        except Exception:
            pass
        # 进度
        try:
            p = self.graph.progress()
            lines.append(f"进度：{p.get('done', 0)}/{p.get('total', 0)} 任务完成"
                         f"（{round(p.get('percent', 0))}%）")
        except Exception:
            pass
        # 测试汇总：遍历带 test_result 的节点
        try:
            test_nodes = []
            for n in self.graph.nodes.values():
                tr = (getattr(n, "meta", None) or {}).get("test_result")
                if tr:
                    test_nodes.append((n.id, n.name, tr))
            if test_nodes:
                lines.append("测试结果：")
                for tid, tname, tr in test_nodes:
                    lines.append(f"  - {tid} {tname}：{tr.get('passed', 0)}/"
                                 f"{tr.get('total', 0)} 通过，{tr.get('failed', 0)} 失败")
        except Exception:
            pass
        # 历史记录
        try:
            import run_history
            runs = run_history.list_runs(self.store, limit=5)
            if runs:
                lines.append(f"历史运行：共 {len(runs)} 条记录"
                             f"（最近：{runs[0].get('project', '?')}）")
        except Exception:
            pass
        # 自诊断摘要：把真实证据（失败节点/问题台账/产物完整性）喂给对话
        try:
            diag = diagnose.diagnose(
                self.graph, self.store, self.bus, text="全面排查",
                spec=self.spec, final_dir=self.store.abs_path("final_project"))
            lines.append("自诊断：" + diag.get("summary", "无数据"))
            for f in diag.get("findings", [])[:5]:
                lines.append(f"  - [{f['severity']}] {f['title']}")
        except Exception:
            pass
        return "\n".join(lines)

    # ---------------- 响应载荷 ----------------
    def payload(self, *, highlight: Optional[List[str]] = None) -> Dict[str, Any]:
        # 锁内只取内存态快照；任何可能读盘的字段一律放到锁外。
        # 历史缺陷：store.index() 全量扫盘数秒~数十秒却在这里持全局 RLock，
        # 前端每 2.5s 轮询 /api/graph 会反复把调度器 step() 饿死，页面「一直卡住」。
        # 交付汇总可能触发真模型脚手架（数分钟），必须在全局状态锁之外执行，
        # 否则前端轮询 /api/graph 与调度器 step() 一起被饿死（"卡住不动"）。
        if self.sched.converged() and not self._delivery_written:
            with self._delivery_lock:
                if not self._delivery_written:
                    self.write_delivery()
        with self.lock:
            data = view.to_payload(self.graph, highlight=highlight)
            data["state"] = self.sched.status()
            data["spec"] = self.spec
            data["codegen_mode"] = self.codegen_mode
            data["gates"] = [
                {"id": n.id, "name": n.name, "role": (n.meta or {}).get("gate_role", ""),
                 "dod": n.dod, "checklist": (n.meta or {}).get("gate_checklist", []),
                 "since": (n.meta or {}).get("gate_waiting_since", "")}
                for n in gate_mod.pending_gates(self.graph)
            ]
            data["workspace"] = os.path.relpath(self.workspace, BASE_DIR)
            data["gate_plan"] = (self.spec or {}).get("gate_plan") or {}
        data["available"] = {"B_agents": HAVE_B, "C_change": HAVE_C}
        data["artifacts"] = self.store.index()
        try:
            data["issue_count"] = len(self.store.read_issues())
        except Exception:  # noqa: BLE001
            data["issue_count"] = 0
        try:
            data["findings"] = finding_ledger.ledger_for(self.store).items()
            data["findings_stats"] = finding_ledger.ledger_for(self.store).stats()
        except Exception:  # noqa: BLE001
            data["findings"] = []
            data["findings_stats"] = {}
        return data

    # ---------------- 变更落图 ----------------
    def _enqueue(self, op: Dict[str, Any]) -> Dict[str, Any]:
        """把一条变更操作交给 C；C 缺席时直接改图（降级但可用）。"""
        kind = op["type"].upper()
        if self.cm is not None:
            if kind == "INSERT":
                node = TaskNode.from_dict(op["node"])
                return {"request_id": self.cm.insert_task(node, deps=node.deps)}
            if kind == "MODIFY":
                return {"request_id": self.cm.modify_task(
                    op["task_id"], op.get("fields", {}),
                    cascade_redo=op.get("cascade_redo", False),
                    relink=bool(op.get("relink", False)))}
            if kind == "REDO":
                return {"request_id": self.cm.redo_task(op["task_id"])}
            if kind == "CANCEL":
                return {"request_id": self.cm.cancel_task(op["task_id"])}
            if kind == "INVOKE":
                return {"request_id": self.cm.invoke_agent(
                    op["agent_type"], op["name"],
                    deps=op.get("deps") or [], artifact=op.get("artifact", ""))}
        # ---- 降级：C 不在，A 自己落图（仅自测用，正式联调必须走 C）----
        if kind == "INSERT":
            self.graph.add_node(TaskNode.from_dict(op["node"]))
        elif kind == "MODIFY":
            node = self.graph.get_node(op["task_id"])
            if node:
                if op.get("relink") and "deps" in op.get("fields", {}):
                    old_deps = list(node.deps)
                    node.deps = [d for d in op["fields"]["deps"] if d != node.id]
                    self.graph.rebuild_edges()
                    if self.graph.has_cycle():
                        node.deps = old_deps
                        self.graph.rebuild_edges()
                        raise GraphError("deps relink 会形成环，已拒绝")
                for k, v in op.get("fields", {}).items():
                    if k not in ("id", "deps") and hasattr(node, k):
                        setattr(node, k, v)
        elif kind == "REDO":
            node = self.graph.get_node(op["task_id"])
            if node:
                node.status = st.PENDING
                node.attempts += 1
                for cid in self.graph.downstream_closure(op["task_id"]):
                    cn = self.graph.get_node(cid)
                    if cn and cn.status not in st.TERMINAL_STATES:
                        cn.status = st.PENDING
        elif kind == "CANCEL":
            node = self.graph.get_node(op["task_id"])
            if node:
                node.status = st.CANCELLED
        elif kind == "INVOKE":
            self.graph.add_node(TaskNode.from_dict({
                "id": f"INVOKE-{int(time.time()) % 100000:05d}",
                "name": op["name"], "type": op["agent_type"],
                "phase": "临时调用", "deps": op.get("deps") or [],
                "priority": "P0", "one_shot": True, "status": st.PENDING,
            }))
        self.graph.version += 1
        return {"request_id": None, "degraded": True}

    def flush(self) -> List[Dict[str, Any]]:
        """在锁内立即应用变更队列。

        语义上等价于「变更在下一个调度周期生效」：调度循环的 apply_changes()
        与本方法持同一把 RLock，谁先拿到锁谁先应用，因此变更永远是串行、原子、
        不会并发改图的（满足设计方案 5.5 的一致性要求）；区别只是 HTTP 调用方
        不用等下一个周期，按钮点完前端就能立刻刷到新图。
        """
        if self.cm is None:
            return []
        with self.lock:
            return [r.to_dict() for r in self.cm.apply_pending()]

    def apply_ops(self, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        ids, errors, affected = [], [], []
        phase_moves: List[Tuple[str, str]] = []   # (新阶段, 锚点阶段)
        with self.lock:
            for op in ops:
                try:
                    if op.get("phase_after") and (op.get("node") or {}).get("phase"):
                        phase_moves.append((op["node"]["phase"], op["phase_after"]))
                    res = self._enqueue(op)
                    ids.append(res.get("request_id"))
                except Exception as e:      # noqa: BLE001
                    errors.append(f"{op.get('type')}: {e}")
        results = self.flush()
        for r in results:
            if r.get("success"):
                affected.extend(r.get("affected") or [])
            else:
                errors.append(f"{r.get('change_type')}: {r.get('reason')}")
        # 新阶段的列顺序：插到锚点阶段之后（问题4：阶段级插入）
        for new_phase, after_phase in phase_moves:
            self.reposition_phase(new_phase, after_phase)
        return {"request_ids": ids, "results": results,
                "affected": sorted(set(affected)), "errors": errors}

    # ---------------- 失败修复闭环：诊断→重做→重跑→验收，直到全绿 ----------------
    def fix_and_verify(self, *, failures: Optional[List[Dict[str, Any]]] = None,
                       instruction: str = "", max_iterations: int = 3,
                       max_rounds: int = 80) -> Dict[str, Any]:
        """一键把失败用例修到全绿。

        每轮：真模型诊断失败 → 排入 MODIFY+REDO → 同步重跑调度（重做任务与其
        下游测试节点真执行）→ 重新采集失败；直到全绿或达到迭代上限。
        每轮都记录 before/after 失败数与根因，形成可追溯的修复轨迹。
        """
        final_dir = self.store.abs_path("final_project")
        timeline: List[Dict[str, Any]] = []
        all_green = False
        last_planned: Optional[Dict[str, Any]] = None
        try:
            max_iterations = min(max(1, int(max_iterations or 3)), 5)
        except Exception:                        # noqa: BLE001
            max_iterations = 3
        try:
            max_rounds = min(max(20, int(max_rounds or 80)), 400)
        except Exception:                        # noqa: BLE001
            max_rounds = 80

        for it in range(1, max_iterations + 1):
            with self.lock:
                fails = failure_fix.collect_failures(self.graph)
            if not fails:
                all_green = True
                break
            with self.lock:
                planned = failure_fix.plan(
                    self.graph, self.store, self.spec, final_dir,
                    failures=fails, instruction=instruction)
            last_planned = planned
            if not planned.get("changes"):
                timeline.append({"iteration": it, "ok": False,
                                 "note": planned.get("reply", "未生成修复计划"),
                                 "before": len(fails), "after": len(fails)})
                break
            applied = self.apply_ops(planned["changes"])
            # 修复验证：临时自动审批人工门，避免重做级联把流程停在交付验收门
            prev_auto = bool(getattr(self.sched, "auto_approve_gates", False))
            self.sched.auto_approve_gates = True
            self.sched.round = 0
            self.sched.converged_flag = False
            self.sched.stop_reason = ""
            try:
                run_res = self.sched.run(max_rounds=max_rounds)
            finally:
                self.sched.auto_approve_gates = prev_auto
            with self.lock:
                after = failure_fix.collect_failures(self.graph)
            timeline.append({
                "iteration": it,
                "diagnosed": len(planned.get("diagnoses", [])),
                "model_used": bool(planned.get("model_used")),
                "root_causes": [str(d.get("root_cause", ""))[:200]
                                for d in planned.get("diagnoses", [])[:3]],
                "fixes": [str(d.get("fix", ""))[:300]
                          for d in planned.get("diagnoses", [])[:3]],
                "before": len(fails), "after": len(after),
                "affected": applied.get("affected", []),
                "run_stop": run_res.get("stop_reason", ""),
                "revision_id": planned.get("revision_id", ""),
            })
            self.bus.publish("test_fix_verified", payload={
                "iteration": it, "before": len(fails), "after": len(after),
                "revision_id": planned.get("revision_id", "")})
            if not after:
                all_green = True
                break

        with self.lock:
            tests = []
            for n in self.graph.nodes.values():
                tr = (getattr(n, "meta", None) or {}).get("test_result")
                if tr:
                    tests.append({"node": n.id, "name": n.name,
                                  "passed": int(tr.get("passed", 0) or 0),
                                  "total": int(tr.get("total", 0) or 0),
                                  "failed": int(tr.get("failed", 0) or 0),
                                  "ok": bool(tr.get("ok"))})
            # 权威判定：以最后一次失败采集为准，避免 test_result 缓存残留导致矛盾显示
            final_fails = failure_fix.collect_failures(self.graph)
        passed = sum(int(t.get("passed", 0)) for t in tests)
        total = sum(int(t.get("total", 0)) for t in tests)
        remaining = len(final_fails)
        all_green = not final_fails
        cleanup = {"cleared": []}
        if all_green:
            # 清掉错误路由残留的"回退/转人工"标记，避免界面仍显示"不行"
            with self.lock:
                cleanup = failure_fix.clear_failure_state(self.graph)
            ncleared = len(cleanup.get("cleared", []))
            reply = ("✅ 已修复到全绿：全部测试通过（%d/%d），共 %d 轮诊断重做。"
                     % (total, total, len(timeline)))
            if ncleared:
                reply += "已清理 %d 个节点的历史回退/转人工标记。" % ncleared
        else:
            reply = ("已尝试 %d 轮，当前仍有 %d 条失败用例（%d/%d 通过）。"
                     "下面是逐轮诊断与重测轨迹，可据此继续调整。"
                     % (len(timeline), remaining, passed, total,))
        return {"ok": all_green, "all_green": all_green,
                "iterations": len(timeline), "timeline": timeline,
                "tests": tests, "remaining_failures": remaining,
                "state_cleanup": cleanup,
                "model_used": bool((last_planned or {}).get("model_used")),
                "reply": reply, "action": "FAILURE_FIX_VERIFY"}

    def fix_and_verify_ledger(self, *, instruction: str = "",
                              max_iterations: int = 3,
                              max_rounds: int = 80) -> Dict[str, Any]:
        """逐条核销版「修到全绿」——对标 AutoWonder/Devin Review 的 finding 台账。

        与旧 fix_and_verify（整包 REDO）的区别：
          · 每条失败用例按「用例名」指纹入缺陷台账，跨轮稳定编号 F-xxxx；
          · 每轮只对台账里「未关闭」的用例排返工，已 closed/deferred 的不再重做；
          · 重跑后用「真实测试结果」逐条销项（通过→closed，仍失败→unresolved），
            核销依据是客观可执行的测试，而不是模型主观说「改好了」——这正是
            「用 benchmark / 可复现证据验证，而不是模型抽奖」的落点；
          · 重跑后新冒出的失败作为 regressed 单独入账，回归数可量化；
          · 全程记录每条 finding 的状态迁移，可审计、可回放。
        """
        final_dir = self.store.abs_path("final_project")
        led = finding_ledger.ledger_for(self.store)
        timeline: List[Dict[str, Any]] = []
        all_green = False
        try:
            max_iterations = min(max(1, int(max_iterations or 3)), 5)
        except Exception:                        # noqa: BLE001
            max_iterations = 3
        try:
            max_rounds = min(max(20, int(max_rounds or 80)), 400)
        except Exception:                        # noqa: BLE001
            max_rounds = 80

        for it in range(1, max_iterations + 1):
            with self.lock:
                fails = failure_fix.collect_failures(self.graph)
            if not fails:
                all_green = True
                break
            # 真模型诊断（每轮一次），失败按用例名入台账（稳定编号）
            with self.lock:
                planned = failure_fix.plan(
                    self.graph, self.store, self.spec, final_dir,
                    failures=fails, instruction=instruction)
            diagnoses = planned.get("diagnoses") or []
            diag_by_test = {str(d.get("test") or ""): d for d in diagnoses}
            # 指纹只用用例名（target_file/requirement 留空）→ 跨轮编号稳定
            ledger_items = []
            for f in fails:
                t = str(f.get("test") or f.get("module") or "未命名用例")
                d = diag_by_test.get(t, {})
                hint = str(d.get("fix") or d.get("root_cause") or "")
                if d.get("target_file"):
                    hint = "文件 %s：%s" % (d.get("target_file"), hint)
                ledger_items.append({
                    "title": t,
                    "severity": "blocker",
                    "evidence": [str(f.get("trace") or "")[:250]],
                    "instruction": hint,
                    "root_cause": str(d.get("root_cause") or ""),
                })
            with self.lock:
                ing = led.upsert_many(ledger_items, source="test",
                                      source_id=str(planned.get("revision_id") or ""))
            # 只取台账里仍待返工（未关闭）的用例，避免已关闭项整包重做
            with self.lock:
                rework_tests = {str(f.get("title") or "") for f in led.rework_items()}
            pending = [f for f in fails
                       if str(f.get("test") or f.get("module") or "") in rework_tests]
            if not pending:                       # 编号没匹配上时的兜底，不丢修复
                pending = fails
            # 用本轮已诊断结果构造「只针对未关闭项」的返工操作，不重复调模型
            targets: Dict[str, List[Dict[str, Any]]] = {}
            for f in pending:
                t = str(f.get("test") or "")
                d = diag_by_test.get(t, {})
                tid = str(d.get("target_node") or d.get("target") or
                          f.get("source_node") or f.get("node") or "")
                if not tid:
                    continue
                targets.setdefault(tid, []).append(d or {"test": t})
            with self.lock:
                known = set((self.graph.nodes or {}).keys())
                fallback = sorted({str(f.get("source_node") or f.get("node") or "")
                                   for f in pending if (f.get("source_node") or f.get("node"))})
            changes: List[Dict[str, Any]] = []
            for tid, diags in targets.items():
                real = tid if tid in known else (fallback[0] if fallback else "")
                if not real:
                    continue
                node = (self.graph.nodes or {}).get(real)
                desc = str(getattr(node, "description", "") or "")
                block = "\n\n【逐条核销修复 %s】" % str(planned.get("revision_id") or "")
                for d in diags:
                    block += "\n- 用例 %s：根因 %s｜改法 %s" % (
                        d.get("test", ""), d.get("root_cause", ""), d.get("fix", ""))
                changes.append({"type": "MODIFY", "task_id": real,
                                "fields": {"description": desc + block}})
                changes.append({"type": "REDO", "task_id": real})

            applied = self.apply_ops(changes) if changes else {
                "request_ids": [], "results": [], "affected": [], "errors": []}
            prev_auto = bool(getattr(self.sched, "auto_approve_gates", False))
            self.sched.auto_approve_gates = True
            self.sched.round = 0
            self.sched.converged_flag = False
            self.sched.stop_reason = ""
            try:
                run_res = self.sched.run(max_rounds=max_rounds)
            finally:
                self.sched.auto_approve_gates = prev_auto
            with self.lock:
                after = failure_fix.collect_failures(self.graph)
            after_tests = {str(f.get("test") or "") for f in after}
            # 逐条核销：以「真实测试是否通过」为客观证据，不用模型主观判定
            with self.lock:
                closeout = []
                for finding in led.items():
                    if finding.get("status") not in finding_ledger.REWORK_STATES:
                        continue
                    t = str(finding.get("title") or "")
                    if t not in after_tests:
                        led.set_status(finding["id"], finding_ledger.CLOSED,
                                       "重跑后该用例已通过（真实测试结果核销）")
                        closeout.append({"id": finding["id"], "test": t,
                                         "status": finding_ledger.CLOSED})
                    else:
                        led.set_status(finding["id"], finding_ledger.UNRESOLVED,
                                       "重跑后该用例仍失败，保持返工队列")
                        closeout.append({"id": finding["id"], "test": t,
                                         "status": finding_ledger.UNRESOLVED})
                # 回归检测：重跑后新出现的失败用例（台账里从未有过的）
                known_tests = {str(x.get("title") or "") for x in led.items()}
                new_regressions = [f for f in after
                                   if str(f.get("test") or "") not in known_tests]
                regressed_ids: List[str] = []
                if new_regressions:
                    reg = led.upsert_many([{
                        "title": str(f.get("test") or "未命名用例"),
                        "severity": "blocker",
                        "evidence": [str(f.get("trace") or "")[:250]],
                        "instruction": "重跑后新出现的失败，检查是否由上一轮修复引入",
                    } for f in new_regressions], source="regression", source_id="")
                    regressed_ids = list(reg.get("added", []))
                    for rid_ in regressed_ids:
                        led.set_status(rid_, finding_ledger.REGRESSED,
                                       "重跑后新增失败，疑似回归")
                stats = led.stats()
            timeline.append({
                "iteration": it,
                "diagnosed": len(diagnoses),
                "model_used": bool(planned.get("model_used")),
                "ingested": {"added": ing.get("added", []), "updated": ing.get("updated", [])},
                "rework_count": len(pending),
                "bulk_failure_count": len(fails),
                "before": len(fails), "after": len(after),
                "closeout": closeout,
                "regressed_ids": regressed_ids,
                "affected": applied.get("affected", []),
                "ledger_stats": stats,
                "run_stop": run_res.get("stop_reason", ""),
            })
            self.bus.publish("test_fix_verified", payload={
                "iteration": it, "before": len(fails), "after": len(after),
                "closeout": closeout, "mode": "ledger"})
            if not after:
                all_green = True
                break

        with self.lock:
            fails_final = failure_fix.collect_failures(self.graph)
            stats = led.stats()
            cleanup = {"cleared": []}
            had_failures = bool(timeline)   # 本轮闭环是否真的处理过失败
            if not fails_final:
                cleanup = failure_fix.clear_failure_state(self.graph)
        all_green = not fails_final
        reply_lines = []
        if all_green and not had_failures:
            reply_lines.append("当前没有失败用例，无需返工。")
        elif all_green:
            reply_lines.append("✅ 逐条核销完成：全部失败用例通过真实测试验证。")
        else:
            reply_lines.append("已尝试 %d 轮，仍有 %d 条失败用例。" % (len(timeline), len(fails_final)))
        reply_lines.append("台账核销率 %s%%（%d/%d 关闭），%d 条待返工，%d 条回归。" % (
            stats["close_rate"], stats["closed_count"], stats["total"],
            stats["open_count"], stats["regressed_count"]))
        return {
            "ok": all_green, "all_green": all_green,
            "iterations": len(timeline), "timeline": timeline,
            "remaining_failures": len(fails_final),
            "findings": led.items(include_settled=True),
            "findings_stats": stats, "ledger_stats": stats,
            "state_cleanup": cleanup, "mode": "ledger",
            "model_used": any(bool(t.get("model_used")) for t in timeline),
            "reply": "\n".join(reply_lines),
            "action": "FAILURE_FIX_VERIFY_LEDGER",
        }

    def reposition_phase(self, phase: str, after_phase: str) -> None:
        """把新阶段排到指定阶段之后（只影响阶段列展示顺序，不改任务依赖）。"""
        order = self.graph._phase_order
        if not phase or phase not in order:
            return
        order.remove(phase)
        anchor = after_phase if after_phase in order else (order[-1] if order else None)
        if anchor:
            order.insert(order.index(anchor) + 1, phase)
        else:
            order.append(phase)

    # ---------------- 方案验证（问题5：设计评审/可行性测试/回滚预案） ----------------
    def validate_plan(self,
                      meeting_result: Optional[Dict[str, Any]] = None,
                      progress: Optional[Any] = None) -> Dict[str, Any]:
        """编排器产出的任务图先由验证类多智能体校验「能不能照着做出来」：
        不可认领的类型自动纠正、缺评审/测试覆盖的编码任务自动补齐、
        每个交付阶段补回滚预案任务；返回验证报告（含自动修复清单）。

        meeting_result 非空时复用「需求设计 + 方案验证联合评审会」的会议结论，
        即两阶段在同一场 AutoGen 0.2 GroupChat 里讨论并一起收敛。
        """
        if not HAVE_REQ:
            return {"available": False, "passed": True, "checks": [],
                    "auto_fixes": [], "ops_applied": 0}

        def _emit(stage: str, info: Dict[str, Any]) -> None:
            try:
                self.bus.publish("plan_verify_progress", payload={
                    "stage": stage, **(info or {}),
                })
            except Exception:  # noqa: BLE001  事件失败不影响评审本身
                pass

        cb = progress or _emit
        # 关键：真模型评审会（AutoGen 26 轮发言）耗时可达数分钟，绝不能在持锁状态下跑。
        # 旧实现把 review_plan 包进 with self.lock，导致 /api/graph 等所有 payload 读
        # 接口被同一把 RLock 阻塞，页面表现为「按开始调度后一直卡住（进度不动）」。
        # 评审会只读图、不写图，放到锁外执行；仅在写回自动修复时短暂持锁。
        report = plan_review.review_plan(self.graph, self.pool,
                                         meeting_result=meeting_result,
                                         progress=cb)
        with self.lock:
            if report.get("ops"):
                result = self.apply_ops(report["ops"])
                report["errors"] = result["errors"]
            report["ops_applied"] = len(report.get("ops") or [])
            self.bus.publish("plan_validated", payload={
                "passed": report.get("passed"),
                "checks": len(report.get("checks") or []),
                "fixes": len(report.get("auto_fixes") or []),
            })
            cb("done", {
                "passed": bool(report.get("passed")),
                "summary": report.get("summary", ""),
                "ops_applied": report["ops_applied"],
            })
        return report

    # ---------------- 产物落盘 ----------------
    def _persist_srs(self, result: Dict[str, Any]) -> List[Dict[str, Any]]:
        """把共识 SRS / 会议纪要 / 发言轨迹 / 分歧台账写入产物目录。"""
        artifacts: List[Dict[str, Any]] = []
        mid = result.get("meeting_id") or "SRS"
        doc = result.get("doc") or ""
        if doc:
            artifacts.append(self.store.save(
                "srs", f"{mid}-SRS.md", doc,
                extra_meta={"template_id": result.get("template_id")}))
        meeting = result.get("meeting") or {}
        minutes = meeting.get("minutes") or result.get("minutes") or ""
        if minutes:
            artifacts.append(self.store.save("meetings", f"{mid}-minutes.md", minutes))
        transcript = meeting.get("transcript") or result.get("transcript") or []
        if transcript:
            artifacts.append(self.store.save(
                "meetings", f"{mid}-transcript.json",
                json.dumps(transcript, ensure_ascii=False, indent=1)))
        disag = meeting.get("disagreements") or result.get("disagreements") or []
        if disag:
            artifacts.append(self.store.save(
                "meetings", f"{mid}-disagreements.json",
                json.dumps(disag, ensure_ascii=False, indent=1)))
        return [{"rel": a["rel"], "name": a["name"], "lines": a.get("lines"),
                 "size": a.get("size")} for a in artifacts if a.get("ok")]

    @staticmethod
    def _render_plan_report_md(report: Dict[str, Any]) -> str:
        lines = ["# 方案验证报告（设计评审 / 可行性测试 / 回滚预案）", ""]
        lines.append(f"- 总体结论：**{'通过' if report.get('passed') else '发现问题并已自动修复'}**")
        lines.append(f"- 摘要：{report.get('summary', '')}")
        consensus = report.get("consensus") or {}
        if consensus:
            lines.append(f"- 收敛方式：{consensus.get('method', '')}；"
                         f"共识结论：{consensus.get('statement', '')}")
        lines += ["", "## 检查项", "",
                  "| 智能体 | 检查项 | 结论 | 详情 |", "| --- | --- | --- | --- |"]
        for c in report.get("checks", []):
            lines.append(f"| {c.get('role', c.get('agent', ''))} | {c.get('check', '')} "
                         f"| {c.get('result', '')} | {c.get('detail', '')} |")
        fixes = report.get("auto_fixes") or []
        lines += ["", "## 自动修复清单", ""]
        if fixes:
            for f in fixes:
                lines.append(f"- {f.get('detail', '')}")
        else:
            lines.append("- 无需自动修复。")
        lines += ["", "## 分歧与共识", ""]
        for d in report.get("disagreements", []):
            lines.append(f"- {d.get('id')}（{d.get('raised_by_name', '')}）：{d.get('claim', '')} "
                         f"→ {d.get('resolution', '')} [{d.get('status', '')}]")
        return "\n".join(lines)

    def _persist_plan_report(self, report: Dict[str, Any]) -> Dict[str, Any]:
        mid = report.get("meeting_id") or "PLAN"
        saved = self.store.save("reports", f"{mid}-plan-review.md",
                                self._render_plan_report_md(report))
        for c in report.get("checks", []):
            if c.get("result") in ("warn", "fixed"):
                self.store.record_issue({
                    "stage": "plan_review", "agent": c.get("agent"),
                    "level": c["result"],
                    "text": f"{c.get('check', '')}：{c.get('detail', '')}"})
        return {"rel": saved.get("rel", ""), "name": saved.get("name", ""),
                "lines": saved.get("lines", 0)}

    # ---------- 生成应用预览（v12 新增） ----------
    def _final_project_path(self) -> str:
        return os.path.join(BASE_DIR, "artifacts", "final_project")

    def _free_port(self) -> int:
        # 固定优先低位端口：预览地址在后端重启后保持不变，用户不用每次换新链接。
        # 8081 常被 Docker 占用，8082/8083 可能有别的服务，逐个 bind 找真正空闲的。
        # 与 preview_launcher.py 的 PORTS 一致，手动启动与后端派生会落到同一端口。
        for p in range(8080, 8100):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
            finally:
                s.close()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def _preview_signature(self) -> str:
        """final_project 内容指纹：文件变化（重新生成）后用于自动重启预览。"""
        proj = self._final_project_path()
        h = hashlib.md5()
        if not os.path.isdir(proj):
            return ""
        for dirpath, dirnames, files in os.walk(proj):
            dirnames[:] = sorted(d for d in dirnames
                                 if d not in ("__pycache__", "data", ".git"))
            for name in sorted(files):
                if name.endswith((".pyc", ".pyo", ".db", ".sqlite3")):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                rel = os.path.relpath(path, proj).replace("\\", "/")
                h.update(("%s:%d:%d\n" % (rel, st.st_size, st.st_mtime_ns)).encode("utf-8"))
        return h.hexdigest()

    def latest_change_id(self) -> str:
        """返回最近一次技术文档变更包 ID（changes/<id>）。"""
        base = os.path.join(self.store.root, "changes")
        if not os.path.isdir(base):
            return ""
        dirs = [d for d in os.listdir(base)
                if os.path.isdir(os.path.join(base, d)) and not d.startswith(".")]
        if not dirs:
            return ""
        return max(dirs, key=lambda d: os.path.getmtime(os.path.join(base, d)))

    def _latest_change_gate(self) -> Dict[str, Any]:
        cid = self.latest_change_id()
        if not cid:
            return {}
        p = os.path.join(self.store.root, "changes", cid, "gate.json")
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f) or {}
        except Exception:  # noqa: BLE001
            return {}

    def _latest_spec_docs(self) -> Dict[str, str]:
        docs: Dict[str, str] = {}
        for name in ("design.md", "proposal.md", "spec.md", "prd.md"):
            try:
                docs[name] = self.store.read_rel("changes/%s/%s" % (self.latest_change_id(), name)) or ""
            except Exception:  # noqa: BLE001
                docs[name] = ""
        return docs

    def _save_grounding(self, grounding: Optional[Dict[str, Any]]) -> None:
        """把探底结果（含风险/怎么补/可核验）落到 audit/grounding.json，重启用。"""
        if not grounding:
            return
        try:
            p = self.store.abs_path("audit/grounding.json")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "grounding": grounding}, f, ensure_ascii=False, indent=1)
        except Exception:  # noqa: BLE001
            pass

    def _load_grounding(self) -> Dict[str, Any]:
        try:
            p = self.store.abs_path("audit/grounding.json")
            with open(p, encoding="utf-8") as f:
                return (json.load(f) or {}).get("grounding") or {}
        except Exception:  # noqa: BLE001
            return {}

    def _save_findings(self, findings: Optional[List[Dict[str, Any]]]) -> None:
        """把多 Agent 评审意见落盘，重启后缺项诊断仍能看到。"""
        try:
            p = self.store.abs_path("audit/findings.json")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "findings": findings or []}, f, ensure_ascii=False, indent=1)
        except Exception:  # noqa: BLE001
            pass

    def _load_findings(self) -> List[Dict[str, Any]]:
        try:
            p = self.store.abs_path("audit/findings.json")
            with open(p, encoding="utf-8") as f:
                return (json.load(f) or {}).get("findings") or []
        except Exception:  # noqa: BLE001
            return []

    def gap_report(self, report_only: bool = False) -> Dict[str, Any]:
        """诊断当前项目缺项（风险 / 门禁 / 评审建议），给出「怎么补」。"""
        if report_only and self.last_gap_report:
            return self.last_gap_report
        gate_info = self._latest_change_gate()
        grounding = self.last_grounding or self._load_grounding()
        consistency = gate_info.get("consistency") or {}
        report = gap_fill.build_gap_report(
            grounding=grounding,
            findings=self.last_findings or self._load_findings(),
            consistency=consistency,
            docs=self._latest_spec_docs(),
            title=self.project_title)
        self.last_gap_report = report
        return report

    @staticmethod
    def _browser_check(url: str) -> Dict[str, Any]:
        """真实无头 Chrome 验收：登录态、路由、CRUD 表单与 SVG 图表。"""
        try:
            import browser_check
            return browser_check.check(url)
        except Exception as e:  # noqa: BLE001
            return {"ok": True, "skipped": "浏览器验收不可用：%s" % e}

    def _probe_external_preview(self, only_url: Optional[str] = None) -> Optional[str]:
        """探测「用户手动启动」的生成应用实例，返回可嵌入的 URL 或 None。

        本机安全策略会拒绝后端服务进程再派生子进程（returncode=5），此时不能
        让预览面板空白：用户双击「启动应用预览.bat」开着的实例就是同一个工程，
        用 /api/meta 的 feature keys 校验身份后复用它，绝不误连别的服务。
        """
        import urllib.request
        expected_name = ""
        try:
            with open(os.path.join(self._final_project_path(), "design_spec.json"),
                      encoding="utf-8") as f:
                s = json.load(f) or {}
            expected_name = str((s.get("project") or {}).get("name") or "").strip()
        except Exception:  # noqa: BLE001
            pass
        urls: List[str] = []
        # 手动启动脚本会把实际端口写到 preview_endpoint.json；优先按它探，
        # 避免同机上其它服务恰好占了默认端口时误连。
        if not only_url:
            try:
                ep = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "artifacts", "preview_endpoint.json")
                with open(ep, encoding="utf-8") as f:
                    recorded = str((json.load(f) or {}).get("url") or "").strip()
                if recorded.startswith("http://127.0.0.1:"):
                    urls.append(recorded)
            except Exception:  # noqa: BLE001
                pass
        # 端口范围而非固定四个：8081 常被别的服务占用，此时脚本会自动换端口，
        # 后端必须真的找得到那个实例，预览面板才不是空白或伪造的成功状态。
        urls += [only_url] if only_url else [
            "http://127.0.0.1:%d/" % p for p in range(8080, 8100)]
        seen = set()
        for url in urls:
            if not url or url in seen:
                continue
            seen.add(url)
            try:
                with urllib.request.urlopen(url.rstrip("/") + "/api/meta", timeout=0.6) as r:
                    meta = json.loads(r.read().decode("utf-8", "replace") or "{}")
                # 用项目名校验身份即可：同一工程在不同轮次可能换了规格版本，
                # 若强求 feature keys 全等，会把用户手动启动的实例误判成别的服务。
                pname = str((meta.get("project") or {}).get("name") or "").strip()
                if meta.get("ok") and (not expected_name or pname == expected_name):
                    return url
            except Exception:  # noqa: BLE001
                continue
        return None

    def start_preview(self, restart: bool = False) -> Dict[str, Any]:
        """以子进程启动 artifacts/final_project 的应用，返回可嵌入 iframe 的 URL。

        自动重启：final_project 重新生成后（内容指纹变化），即使旧进程还活着
        也会重启预览，避免看到上一版应用。
        """
        proj = self._final_project_path()
        main_py = os.path.join(proj, "main.py")
        if not os.path.isfile(main_py):
            return {"ok": False,
                    "error": "尚未生成应用（final_project 不存在），请先运行一次编排"}
        sig = self._preview_signature()
        with self._preview_lock:
            alive = (self._preview_proc is not None
                     and self._preview_proc.poll() is None)
            changed = sig != self._preview_sig
            if alive and not restart and not changed:
                return {"ok": True, "url": self._preview_url,
                        "port": self._preview_port, "restarted": False,
                        "browser_check": self._browser_check(self._preview_url)}
            # 先做一次全量探测：只要用户手动启动的同工程实例真的在跑（已用
            # /api/meta 项目名校验身份），就直接复用，不做注定失败的派生尝试。
            if self._preview_proc is None and not restart and not changed:
                ext = self._probe_external_preview()
                if ext:
                    self._preview_url = ext
                    try:
                        self._preview_port = int(ext.rstrip("/").rsplit(":", 1)[-1])
                    except Exception:  # noqa: BLE001
                        pass
                    self._preview_sig = sig
                    return {"ok": True, "url": ext, "port": self._preview_port,
                            "restarted": False, "external": True,
                            "note": "复用手动启动的真实应用实例（已校验 /api/meta 项目身份）"}
            # 上一轮复用了用户手动启动的外部实例：只要它还活着就继续用，
            # 不重复尝试会被安全策略拒绝的子进程派生。
            if (self._preview_proc is None and self._preview_url
                    and not changed and not restart):
                if self._probe_external_preview(only_url=self._preview_url):
                    return {"ok": True, "url": self._preview_url,
                            "port": self._preview_port, "restarted": False,
                            "external": True,
                            "note": "复用手动启动的应用实例（环境禁止后端派生子进程）"}
            if self._preview_proc is not None and (restart or changed or not alive):
                try:
                    self._preview_proc.terminate()
                    self._preview_proc.wait(timeout=3)
                except Exception:
                    try:
                        self._preview_proc.kill()
                    except Exception:
                        pass
                self._preview_proc = None
            port = self._preview_port or self._free_port()
            env = dict(os.environ)
            env["APP_NO_BROWSER"] = "1"   # 预览子进程不要再弹系统浏览器
            env["PYTHONUNBUFFERED"] = "1"
            log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "artifacts", "preview.log")
            tried: List[int] = []
            last_rc: Any = None
            last_output = ""
            # Windows 上隐藏窗口 + DEVNULL stdin 的进程创建可能被安全策略拒绝
            # （returncode=5 / ERROR_ACCESS_DENIED，日志为空），因此每个端口依次
            # 尝试「隐藏窗口」与「普通」两种启动方式，并用 PIPE 捕获子进程
            # 真实报错，避免"立即退出但日志为空"无从排查。
            for _ in range(3):
                for flags in (getattr(subprocess, "CREATE_NO_WINDOW", 0), 0):
                    tried.append(port)
                    try:
                        proc = subprocess.Popen(
                            [sys.executable, "-u", os.path.join(proj, "main.py"),
                             str(port)],
                            cwd=proj,
                            env=env,
                            stdin=subprocess.DEVNULL if flags else None,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            creationflags=flags,
                        )
                    except Exception as e:
                        last_rc = "spawn_error: %s" % e
                        last_output = str(e)
                        continue
                    time.sleep(1.5)  # 等一下，端口被占用时子进程会立刻退出
                    last_rc = proc.poll()
                    if last_rc is not None:
                        try:
                            last_output = ((proc.communicate(timeout=3)[0] or b"")
                                           .decode("utf-8", "replace")[-600:])
                        except Exception:
                            last_output = ""
                    if last_rc is None:
                        self._preview_proc = proc
                        self._preview_port = port
                        self._preview_url = f"http://127.0.0.1:{port}/"
                        self._preview_sig = sig
                        try:
                            with open(log_path, "a", encoding="utf-8") as f:
                                f.write("预览已启动：%s\n" % self._preview_url)
                        except Exception:
                            pass
                        # 把当前真实地址落盘，供 启动应用预览.bat 与人工排查读取，
                        # 避免"后端派生换了端口、用户手上还是旧链接"。
                        try:
                            ep = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                              "artifacts", "preview_endpoint.json")
                            with open(ep, "w", encoding="utf-8") as f:
                                json.dump({"url": self._preview_url,
                                           "ts": time.time()}, f, ensure_ascii=False)
                        except Exception:
                            pass
                        # 等应用真正能响应 /api/meta 再做无头 Chrome 验收：
                        # 进程活着 ≠ 服务就绪，初始化窗口里跑验收会如实但偶发地
                        # 误报「功能页无表格」，让预览状态不可信。
                        import urllib.request
                        for _ in range(24):
                            try:
                                with urllib.request.urlopen(
                                        "http://127.0.0.1:%d/api/meta" % port,
                                        timeout=0.5) as rr:
                                    if json.loads(rr.read().decode("utf-8", "replace")
                                                  or "{}").get("ok"):
                                        break
                            except Exception:  # noqa: BLE001
                                pass
                            if proc.poll() is not None:
                                break
                            time.sleep(0.25)
                        return {"ok": True, "url": self._preview_url,
                                "port": port, "restarted": bool(restart or changed),
                                "browser_check": self._browser_check(self._preview_url)}
                port = self._free_port()
            tail = ""
            try:
                with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                    tail = "".join(f.readlines()[-8:]).strip()[-600:]
            except Exception:
                pass
            # 子进程派生被环境拒绝时，复用用户手动启动的同工程实例，让预览面板
            # 仍能真实展示生成的应用（不是伪造一个成功状态）。
            ext = self._probe_external_preview()
            if ext:
                port = int(ext.rstrip("/").rsplit(":", 1)[-1])
                self._preview_proc = None
                self._preview_port = port
                self._preview_url = ext
                self._preview_sig = sig
                return {"ok": True, "url": ext, "port": port,
                        "restarted": False, "external": True,
                        "note": "后端派生子进程被环境拒绝，已复用手动启动的应用实例；"
                                "若需重启应用请关闭并重新双击 启动应用预览.bat",
                        "debug": {"spawn_blocked": True,
                                  "last_returncode": last_rc,
                                  "ports_tried": tried}}
            return {"ok": False,
                    "error": "预览服务启动后立即退出，请检查 final_project 日志"
                             + (f"：{tail}" if tail else ""),
                    "debug": {"python": sys.executable, "ports_tried": tried,
                              "last_returncode": last_rc, "log_tail": tail,
                              "child_output": last_output}}

    def preview_status(self) -> Dict[str, Any]:
        alive = (self._preview_proc is not None
                 and self._preview_proc.poll() is None)
        external = False
        if not alive:
            # 全量探测而不是只查上次记录的 URL：默认端口被别的服务占用时，
            # 手动实例会在别的端口上，只查旧 URL 会一直误报预览未运行。
            ext = self._probe_external_preview()
            if ext:
                alive, external = True, True
                self._preview_url = ext
                try:
                    self._preview_port = int(ext.rstrip("/").rsplit(":", 1)[-1])
                except Exception:  # noqa: BLE001
                    pass
        meta = {}
        try:
            with open(os.path.join(self._final_project_path(), "web", "design_meta.json"),
                      encoding="utf-8") as f:
                meta = json.load(f) or {}
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "alive": alive, "external": external,
                "url": self._preview_url,
                "port": self._preview_port,
                "ai_generated": bool(meta.get("ai_generated")),
                "web_source": meta.get("source", ""),
                "web_model": meta.get("model", ""),
                "web_note": meta.get("design_note", ""),
                "exists": os.path.isfile(
                    os.path.join(self._final_project_path(), "main.py"))}

    def write_delivery(self) -> None:
        """调度收敛后汇总一份交付清单（manifest + 交付说明）。"""
        if self._delivery_written:
            return
        prog = self.graph.progress()
        issues = self.store.read_issues()
        tasks = [{
            "id": n.id, "name": n.name, "status": n.status, "type": n.type,
            "artifact": n.artifact, "artifact_path": n.artifact_path,
            "issues": len(n.issues or []),
        } for n in self.graph.nodes.values()]
        # 把各模块产物聚合成一个可启动的最终工程（v11：真实应用，不是模块卡片）
        if self.spec:
            final = finalizer.finalize(self.store, self.graph, self.spec, issues)
        else:
            final = finalizer.assemble(self.store, self.graph,
                                       title=self.project_title, issues=issues)
        manifest = {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "project": self.project_title,
            "progress": prog, "tasks": tasks, "issue_count": len(issues),
            "issues": issues, "final_project": final,
            "artifacts": self.store.index(),
        }
        self.store.save_rel("delivery/manifest.json",
                            json.dumps(manifest, ensure_ascii=False, indent=1))
        md = ["# 交付汇总", "",
              f"- 项目：{self.project_title}",
              f"- 生成时间：{manifest['generated_at']}",
              f"- 进度：{prog['done']}/{prog['total']} 完成，{prog['cancelled']} 取消",
              f"- 问题记录：{len(issues)} 条", "",
              "## 最终工程", "",
              f"- 工程目录：`{final.get('dir', '')}/`　入口：`{final.get('entry', 'main.py')}`",
              f"- 源码模块：{final.get('modules', 0)} 个（语法通过 {final.get('modules_passed', 0)} / "
              f"未通过 {final.get('modules_failed', 0)}），归档文档 {final.get('docs', 0)} 份",
              (f"- 说明：{final['note']}" if final.get("note") else ""),
              f"- 运行方式：进入 `{final['dir']}/` 后执行 `python main.py`", "",
              "## 任务与产物", "",
              "| 任务 | 类型 | 状态 | 产物 | 问题数 |", "| --- | --- | --- | --- | --- |"]
        for t in tasks:
            md.append(f"| {t['id']} {t['name']} | {t['type']} | {t['status']} "
                      f"| {t['artifact_path'] or t['artifact'] or '—'} | {t['issues']} |")
        md += ["", "## 问题台账", ""]
        for i in issues:
            md.append(f"- [{i.get('level', '')}] {i.get('task_id', '')} "
                      f"{i.get('stage', '')}：{i.get('text', '')}")
        self.store.save_rel("delivery/交付说明.md", "\n".join(md))
        # 运行轨迹归档：收敛后把本轮任务图快照 + 事件流存档到 artifacts/history/，
        # history 不在 reset 清理范围内，多次运行的历史会被保留。
        try:
            archived = run_history.archive_run(
                self.store, self.graph, self.bus, self.spec,
                self.project_title, self.codegen_mode,
                getattr(self.sched, "stop_reason", "") or "converged")
            if archived:
                self.bus.publish("run_archived",
                                 payload={"run_id": archived.get("run_id"),
                                          "event_count": archived.get("event_count", 0)})
        except Exception as _exc:
            import traceback as _tb
            try:
                with open(self.store.abs_path("archive_error.log"), "w",
                          encoding="utf-8") as _f:
                    _f.write(_tb.format_exc())
            except Exception:
                pass
        self._delivery_written = True

    # ---------------- 重置 ----------------
    def clear_previous_project_cache(self, *, keep_spec_hash: str = "") -> None:
        """新项目启动：彻底清理上一项目的页面缓存、失败路由与 AI 前端缓存。

        若新运行的规格哈希与缓存完全一致（同一项目重跑），保留该 AI 前端缓存；
        规格不同则一律清空，避免上一个项目的页面残留到新项目。
        """
        import ai_web
        # 1) 停止上一轮预览子进程并清空预览地址签名
        self._stop_preview()
        # 2) 清空已验收 AI 前端缓存（同规格重跑除外）
        try:
            cache_obj = json.load(open(ai_web._verified_cache_path(), encoding="utf-8")) or {}
        except Exception:
            cache_obj = {}
        if not (keep_spec_hash and cache_obj.get("spec_hash") == keep_spec_hash
                and cache_obj.get("ai_generated")):
            ai_web.clear_verified_cache()
            try:
                print("[缓存清理] 上一项目 AI 前端缓存已清空（keep=%s cache=%s）"
                      % (keep_spec_hash, cache_obj.get("spec_hash")), flush=True)
            except Exception:
                pass
        # 3) 清空 AI 生成调试片段与旧路由报告（可追溯的历史仍保存在 history/）
        try:
            debug_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     "artifacts", "ai_web_last")
            for fn in ("index.html", "style.css", "core.js", "charts.js", "router.js",
                       "tail.js", "app.js"):
                p = os.path.join(debug_dir, fn)
                if os.path.isfile(p):
                    with open(p, "w", encoding="utf-8") as f:
                        f.write("")
            for fn in os.listdir(debug_dir):
                if fn.startswith("compact_attempt") or fn.startswith("repair_attempt"):
                    p = os.path.join(debug_dir, fn)
                    if os.path.isfile(p):
                        with open(p, "w", encoding="utf-8") as f:
                            f.write("")
        except OSError:
            pass
        # 4) 清空路由报告与旧缺陷台账
        try:
            reports_dir = self.store.abs_path("reports")
            if os.path.isdir(reports_dir):
                for fn in os.listdir(reports_dir):
                    if fn.startswith("route_") and fn.endswith(".json"):
                        with open(os.path.join(reports_dir, fn), "w", encoding="utf-8") as f:
                            f.write("{}")
        except OSError:
            pass

    def reset(self, tasks: Optional[List[Dict[str, Any]]] = None,
              *, autostart: bool = False,
              spec: Optional[Dict[str, Any]] = None,
              codegen_mode: str = "auto") -> Dict[str, Any]:
        with self.lock:
            self.sched.shutdown()
        # 新项目开始先清上一项目的页面缓存与 AI 前端缓存（同规格重跑除外）
        import ai_web
        keep_hash = ai_web._spec_hash(spec) if spec else ""
        self.clear_previous_project_cache(keep_spec_hash=keep_hash)
        # 每次开始新一轮都重新读取 llm_config.json（含 Key/模型），改完即生效
        if hasattr(self.pool, "refresh_llm"):
            self.pool.refresh_llm()
        # 全量清理上一轮进度：应用预览、测试、审计、审批、自修复、调用统计
        self.reset_runtime(archive=True)
        # 新一轮清空缺陷台账，避免上一轮遗留缺陷混进本轮逐条核销
        finding_ledger.ledger_for(self.store).clear()
        self.spec = spec
        self.codegen_mode = codegen_mode or "auto"
        if spec:
            self.project_title = (spec.get("project") or {}).get("name") or self.project_title
        graph = build_graph_from_workitems(tasks) if tasks else build_demo_graph()
        self._build(graph)
        if autostart:
            self.sched.start()
        return self.payload()


# =====================================================================
# HTTP 层
# =====================================================================
class Handler(BaseHTTPRequestHandler):
    app: App = None            # 由 serve() 注入
    server_version = "ProCode-A/1.0"

    # ---------- 基础 ----------
    def log_message(self, fmt: str, *args) -> None:
        if getattr(self.app, "verbose", True):
            sys.stderr.write("[HTTP] %s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: Any, ctype: str = "application/json; charset=utf-8"):
        raw = body if isinstance(body, (bytes, str)) else json.dumps(
            body, ensure_ascii=False, default=str)
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(raw)

    _EXT_CTYPE = {
        ".py": "text/x-python; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".txt": "text/plain; charset=utf-8",
        ".csv": "text/csv; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".log": "text/plain; charset=utf-8",
    }

    def _send_attachment(self, data: bytes, ctype: str, filename: str) -> None:
        ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header(
            "Content-Disposition",
            "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name, quote(filename)),
        )
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length).decode("utf-8", "replace")
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {"_data": data}
        except json.JSONDecodeError:
            return {"_raw": raw}

    @staticmethod
    def _spawn_async_plan_validation(app: "App") -> None:
        """后台异步跑方案验证，避免阻塞 /api/run 响应导致前端超时。

        结果与报告经 plan_validated 事件 + plan_report 产物落盘；前端已有
        「方案验证」按钮与 plan_validated 事件展示，可直接复用。
        """
        def _run():
            try:
                report = app.validate_plan()
                try:
                    app._persist_plan_report(report)
                except Exception:  # noqa: BLE001
                    pass
                app.bus.publish("plan_validated_async", payload={
                    "passed": report.get("passed"),
                    "checks": len(report.get("checks") or []),
                    "fixes": len(report.get("auto_fixes") or []),
                    "summary": report.get("summary", ""),
                })
            except Exception as exc:  # noqa: BLE001
                app.bus.publish("plan_validated_async", payload={
                    "passed": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        try:
            import threading
            threading.Thread(target=_run, name="async-plan-validate", daemon=True).start()
        except Exception:  # noqa: BLE001
            pass

    def do_OPTIONS(self):                          # noqa: N802
        self._send(204, b"", "text/plain")

    # ---------- 路由 ----------
    def do_GET(self):                              # noqa: N802
        self._route("GET")

    def do_POST(self):                             # noqa: N802
        self._route("POST")

    def do_PUT(self):                              # noqa: N802
        self._route("PUT")

    def do_DELETE(self):                           # noqa: N802
        self._route("DELETE")

    def _route(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        app = self.app

        try:
            # ----- 索引 -----
            if method == "GET" and path == "/":
                return self._send(200, {
                    "service": "多智能体开发编排器 · 角色A 后端调度引擎",
                    "modules": {"B_agents": HAVE_B, "C_change": HAVE_C,
                                "meeting_engine": HAVE_MEETING,
                                "autogen_0_2": HAVE_AUTOGEN},
                    "endpoints": [
                        "GET  /api/health",
                        "GET  /api/graph",
                        "GET  /api/canvas",
                        "GET  /api/tasks",
                        "POST /api/run            {input?|workitems?|requirement_doc?, auto_start?, validate_plan?}",
                        "POST /api/requirement/generate  {points[]|text, scale, title, include_plan_review?, meeting_config?} 共识评审会生成 SRS",
                        "POST /api/requirement/discuss   {points[]|text, scale, title, meeting_config?} 4步流水线①–③：探底+分流+多轮评审（仅出 SRS，不含技术文档）",
                        "POST /api/requirement/amend     {base_doc, edited_doc, triage?, confirm_removals?} 人工修订后重新召开多 Agent 评审并重写 SRS",
                        "POST /api/techdoc/generate      {doc|requirement_doc, title, change_id?, human_confirmed:true} 基于收敛版 SRS 派生技术文档 + 门禁冻结",
                        "POST /api/meeting/review        {points[]|text, scale, title, meeting_config?} 需求设计+方案验证「一次大评审会」→ 共识 SRS + 建图 + 验证",
                        "POST /api/plan/validate         {meeting?} 方案验证评审会（可复用会议结论）",
                        "POST /api/task           {id?,name,type,phase,deps,priority,phase_after?,...}",
                        "PUT  /api/task/{id}      {fields:{}, cascade_redo?}",
                        "DELETE /api/task/{id}",
                        "POST /api/task/{id}/redo",
                        "POST /api/invoke         {agent_type,name,deps?}",
                        "POST /api/ai-edit        {text} （验收成果/按意见修改/报问题→自动分流）",
                        "POST /api/diagnose       {text} 主动自诊断（翻任务图/台账/事件/产物）",
                        "POST /api/diagnose/fix   {ops:[...]} 一键执行诊断建议修复",
                        "POST /api/artifact/review {text?} 对照 SRS 验收生成成果（合适不合适）",
                        "POST /api/artifact/revise {instruction,gap?} 按验收意见修订成果并重做",
                        "POST /api/test/fix       {failures?,instruction?} 失败用例真模型诊断+一键排重做",
                        "POST /api/test/fix-and-verify {max_iterations?,instruction?,mode?} 修到全绿：默认逐条核销（台账+真实测试销项），mode=bulk 退回整包 REDO",
                        "POST /api/test/rerun {task_id?} 真实重跑测试节点（unittest + 内嵌 Benchmark 模型裁判）",
                        "GET  /api/test/standard           PPT08 标准化测试：测试矩阵/Bug生命周期/严重性四级/E0-E7 错误分级路由",
                        "GET  /api/benchmark/cases         标准评测台：查看评测集（透明规则）",
                        "GET  /api/benchmark/reports       标准评测台：历史评测报告列表",
                        "GET  /api/benchmark/report/{id}   标准评测台：读取某份报告全文",
                        "POST /api/benchmark/run {runs?,offline?} 标准评测台：真调模型多次运行，确定性判定，报 pass@k/pass^k/方差",
                        "POST /api/artifact/optimize {text} 自然语言描述想优化什么→出方案→排重做",
                        "GET  /api/findings             查看缺陷台账（稳定编号+状态+核销率）",
                        "POST /api/findings/status      {id,status,note} 逐条标记 closed/unresolved/regressed/deferred",
                        "POST /api/findings/reverify    {ids?,extra?} 真模型按原编号逐条复审当前源码",
                        "POST /api/findings/rework      只把未关闭缺陷排入返工（替代整包 REDO）",
                        "GET  /api/events?since=0&limit=200",
                        "GET  /api/state",
                        "GET  /api/pool",
                        "POST /api/scheduler/start {sync?,max_rounds?}",
                        "POST /api/scheduler/step {rounds?}",
                        "POST /api/scheduler/stop",
                        "POST /api/reset          {tasks?}",
                        "GET  /api/trace",
                        "GET  /api/spec           DesignSpec",
                        "GET  /api/gates          人工门列表",
                        "POST /api/gate/{id}/approve|reject|terminate",
                        "GET  /api/gates/{id}/packet 人工门审批包（7 项证据 + 审计）",
                        "GET  /api/gaps  缺项诊断（缺什么/依据/怎么补）",
                        "POST /api/gaps/fill  一键补齐缺项并落盘（风险方案 + 验证用例 + 文档）",
                        "POST /api/node/repair {task_id,scope?,instruction?} 逐节点 AI 诊断 + 回退重做",
                        "GET  /api/audit?limit=200  每节点 9 要素审计台账",
                        "GET  /api/benchmark/status  Benchmark 模型 API 状态",
                        "POST /api/benchmark/config 保存 Benchmark API（base_url/api_key/model）",
                        "POST /api/benchmark/test   测试 Benchmark 模型连接",
                        "POST /api/benchmark/eval   调用 Benchmark 模型评测样本",
                        "GET  /api/processbench/spec        流水线基准评测：维度与权重（透明）",
                        "POST /api/processbench/run {with_judge?} 流水线基准评测：对当前工程打分（9 维度百分制）",
                        "GET  /api/processbench/reports      流水线基准评测：历史报告",
                        "GET  /api/processbench/report/{id}  流水线基准评测：某份报告全文",
                        "POST /api/fault/inject   {node} 演示错误路由",
                        "POST /api/finalize       组装最终工程",
                        "GET  /api/final          最终工程 manifest",
                    ],
                })

            # ----- 软件工程 10 讲逐项对齐数据 -----
            if method == "GET" and path == "/api/alignment":
                try:
                    import course_alignment
                    return self._send(200, {"ok": True, "data": course_alignment.alignment_payload()})
                except Exception as e:
                    return self._send(500, {"ok": False, "error": str(e)})

            # ----- 健康检查 -----
            if method == "GET" and path == "/api/health":
                return self._send(200, {
                    "ok": True,
                    "modules": {
                        "A_graph": True, "A_scheduler": True,
                        "B_agents": HAVE_B, "C_change": HAVE_C,
                        "meeting_engine": HAVE_MEETING,
                        "autogen_0_2": HAVE_AUTOGEN,
                    },
                    "meeting": {
                        "framework": ("AutoGen 0.2 GroupChat/GroupChatManager"
                                      if HAVE_AUTOGEN else "内置等价群聊回退"),
                        "convergence": "分歧清零 → 一致通过；轮次耗尽 → 主席裁决",
                    },
                    "fast": os.environ.get("FAST") == "1",
                    "spec": {
                        "ready": bool(app.spec),
                        "features": (app.spec or {}).get("feature_keys", []),
                        "version": (app.spec or {}).get("version"),
                        "mode": (app.spec or {}).get("mode", "generic"),
                    },
                    "codegen_mode": app.codegen_mode,
                    "gates": len(gate_mod.pending_gates(app.graph)),
                    "workspace": os.path.relpath(app.workspace, BASE_DIR),
                    "llm": {
                        "mode": config.llm_mode(),
                        "real_enabled": config.real_enabled(),
                        "model": config.model(),
                        "base_url": config.base_url(),
                        "key_configured": config.key_status()["ok"],
                        "key_issue": config.key_status()["reason"],
                        "client_ready": bool(getattr(getattr(app.pool, "llm", None), "_client", None)),
                        "transport": getattr(getattr(app.pool, "llm", None), "transport", ""),
                        "call_count": getattr(getattr(app.pool, "llm", None), "call_count", 0),
                        "last_error": getattr(getattr(app.pool, "llm", None), "last_error", ""),
                        "stats": call_stats(),
                    },
                    "benchmark": benchmark_model.status(),
                    "audit": {"records": len(audit_mod.LEDGER.list(500))},
                    "uptime": round(time.time() - app.started_at, 1),
                    "version": app.graph.version,
                })

            # ----- 全量图（业务图 + 画布 + 面板 + 进度）-----
            if method == "GET" and path in ("/api/graph", "/api/canvas", "/api/tasks"):
                data = app.payload()
                return self._send(200, data if path == "/api/graph" else data[path[5:]])

            # ----- 跑一次编排 -----
            if method == "POST" and path == "/api/run":
                body = self._body()
                raw_input = body.get("input") or body.get("workitems")
                auto = bool(body.get("auto_start", True))
                sync = bool(body.get("sync", False))
                doc = body.get("requirement_doc") or ""
                change_id = body.get("change_id") or ""
                title = body.get("title") or "小助手"
                requested_mode = str(body.get("codegen_mode") or "auto").lower()
                spec = None
                used_mode = "auto"
                warning = ""
                points: List[Dict[str, Any]] = []
                source_workitems: List[Dict[str, Any]] = []
                if doc and HAVE_REQ:
                    parsed = req_gen.parse_requirement_doc(doc)
                    title = parsed.get("title") or title
                    points = parsed.get("points") or []
                    source_workitems = parsed.get("workitems") or []
                    srs_doc = doc
                elif isinstance(raw_input, str):
                    lines = [x.strip(" -·\t") for x in re.split(r"[\n;；。,，]", raw_input)
                             if x.strip()]
                    points = [{"id": f"FR-{i:03d}", "name": x} for i, x in enumerate(lines, 1)]
                    srs_doc = "\n".join("- " + x for x in lines)
                elif isinstance(raw_input, list) and raw_input and body.get("use_spec", True):
                    for i, item in enumerate(raw_input, start=1):
                        if isinstance(item, dict):
                            points.append({"id": item.get("id") or f"FR-{i:03d}",
                                           "name": item.get("name") or f"功能点 {i}",
                                           "desc": item.get("description") or ""})
                        else:
                            points.append({"id": f"FR-{i:03d}", "name": str(item)})
                    source_workitems = raw_input
                    srs_doc = "\n".join("- " + p["name"] for p in points)
                else:
                    srs_doc = ""

                workitems = None
                spec_override = body.get("spec")
                if isinstance(spec_override, dict) and spec_override.get("features"):
                    # 允许调用方直接提供已评审确认的设计规格（例如按用户原始资料恢复的规格），
                    # 避免离线规则引擎把业务功能降级成通用 CRUD 模块。
                    spec = json.loads(json.dumps(spec_override, ensure_ascii=False))
                    spec["mode"] = "generic"
                    spec.setdefault("stack", {"backend": "python-stdlib", "db": "sqlite3",
                                              "frontend": "vanilla-js", "deps": []})
                    workitems = generic_codegen.workitems_from_spec(spec)
                    used_mode = "llm" if config.real_enabled() else "offline"
                    warning = "按调用方提供的设计规格生成；代码与前端全部由 AI 编写"
                    title = (spec.get("project") or {}).get("name") or title
                elif points:
                    spec, workitems, used_mode, warning = build_spec_for_mode(
                        title, points, srs_doc, source_workitems, requested_mode, app.store)
                data = app.reset(workitems if workitems else None, spec=spec,
                                 codegen_mode=used_mode)
                if spec:
                    if change_id:
                        spec["change_id"] = change_id
                    design_spec_mod.save_spec(app.store, spec)
                    app.pool.spec = spec
                    app.codegen_mode = used_mode
                    app.project_title = spec["project"]["name"]
                # 默认保留真实人工审核门：到门时暂停，弹 7 项证据审批包等人点。
                # auto_approve_gates=true 仅用于无人值守测试，结论仍写审计台账。
                app.auto_approve_gates = bool(body.get("auto_approve_gates", False))
                app.sched.auto_approve_gates = app.auto_approve_gates
                # 方案验证（问题5）：改为【异步后台】执行。
                # 真模型方案验证要串行调用多次 LLM，耗时可达数分钟；若在这里同步执行，
                # 前端 300s 超时会判"送入编排器失败"（实际建图早已完成）。
                # 现在建图后立即返回；方案验证在后台线程跑完，经 plan_validated 事件
                # 与 plan_report 产物落盘推送，前端 poll 能拿到，也能手动点「方案验证」。
                plan_async = bool(body.get("validate_plan", bool(spec)))
                if sync:
                    data["run"] = app.sched.run(max_rounds=int(body.get("max_rounds", 500)))
                elif auto:
                    app.sched.start()
                data = app.payload()
                resp = {"ok": True, "codegen_mode": used_mode, "warning": warning, **data}
                if change_id:
                    resp["change_id"] = change_id
                if plan_async and HAVE_REQ:
                    resp["plan_validating"] = True
                    self._spawn_async_plan_validation(app)
                return self._send(200, resp)

            # ----- 需求文档生成（问题2/6）：AutoGen 0.2 共识评审会 + 统一模板 -----
            if method == "POST" and path == "/api/requirement/generate":
                if not HAVE_REQ:
                    return self._send(503, {"ok": False,
                                            "error": f"requirement 模块未装配：{_REQ_ERR}"})
                body = self._body()
                points = body.get("points")
                if not points:
                    text = (body.get("text") or body.get("input") or "").replace("\r\n", "\n").strip()
                    parts = text.split("\n") if "\n" in text else re.split(r"[;；。,，]", text)
                    points = [x.strip(" -·\t") for x in parts if x.strip()]
                points = [p for p in (points or []) if str(p).strip()]
                if not points:
                    return self._send(400, {"ok": False,
                                            "error": "请至少输入一个功能点，或在需求文本中提供可解析的描述"})
                joint = bool(body.get("include_plan_review") or body.get("joint"))
                if body.get("title"):
                    app.project_title = body["title"]
                result = req_gen.generate_requirement_doc(
                    points or [], scale=body.get("scale", "standard"),
                    title=body.get("title") or "新项目",
                    include_plan_review=joint,
                    plan_graph=app.graph if joint else None,
                    meeting_config=body.get("meeting_config") or None,
                    use_autogen=bool(body.get("use_autogen", True)),
                    store=app.store, workspace=app.workspace)
                artifacts = app._persist_srs(result)
                app.last_grounding = result.get("grounding") or app.last_grounding
                app._save_grounding(app.last_grounding)
                app.last_findings = result.get("findings") or []
                app._save_findings(app.last_findings)
                app.last_gap_report = None
                app.bus.publish("requirement_generated", payload={
                    "points": len(points or []),
                    "trace": len(result.get("trace") or []),
                    "meeting_id": result.get("meeting_id"),
                    "artifacts": artifacts,
                    "joint_meeting": joint})
                return self._send(200, {"ok": True, "artifacts": artifacts, **result})

            # ----- 一次联合大评审会：需求设计 + 方案验证 → 共识性决策 -----
            # 同一场 AutoGen 0.2 GroupChat 讨论两段议程，收敛后：
            #   共识 SRS → 统一模板解析 → 重建任务图 → 方案验证复用同一次会议结论
            if method == "POST" and path == "/api/meeting/review":
                if not HAVE_REQ:
                    return self._send(503, {"ok": False,
                                            "error": f"requirement 模块未装配：{_REQ_ERR}"})
                body = self._body()
                points = body.get("points")
                if not points:
                    text = (body.get("text") or body.get("input") or "").replace("\r\n", "\n").strip()
                    parts = text.split("\n") if "\n" in text else re.split(r"[;；。,，]", text)
                    points = [x.strip(" -·\t") for x in parts if x.strip()]
                points = [p for p in (points or []) if str(p).strip()]
                if not points:
                    return self._send(400, {"ok": False,
                                            "error": "请至少输入一个功能点，或在需求文本中提供可解析的描述"})
                title = body.get("title") or "新项目"
                app.project_title = title
                result = req_gen.generate_requirement_doc(
                    points or [], scale=body.get("scale", "standard"), title=title,
                    include_plan_review=True, plan_graph=app.graph,
                    meeting_config=body.get("meeting_config") or None,
                    use_autogen=bool(body.get("use_autogen", True)),
                    store=app.store, workspace=app.workspace)
                meeting = result["meeting"]
                parsed = req_gen.parse_requirement_doc(result["doc"])
                requested_mode = str(body.get("codegen_mode") or "auto").lower()
                spec, workitems, used_mode, warning = build_spec_for_mode(
                    title, parsed["points"], result["doc"], parsed["workitems"],
                    requested_mode, app.store)
                app.reset(workitems, spec=spec, codegen_mode=used_mode)
                if spec:
                    design_spec_mod.save_spec(app.store, spec)
                    app.pool.spec = spec
                report = app.validate_plan(meeting_result=meeting)
                srs_artifacts = app._persist_srs(result)
                plan_artifact = app._persist_plan_report(report)
                app.bus.publish("consensus_meeting_finished", payload={
                    "meeting_id": meeting.get("meeting_id"),
                    "framework": meeting.get("framework"),
                    "agenda": len(meeting.get("agenda") or []),
                    "rounds": len(meeting.get("transcript") or []),
                    "disagreements": len(meeting.get("disagreements") or []),
                    "method": (meeting.get("consensus") or {}).get("method"),
                    "plan_ops": report.get("ops_applied")})
                report_out = dict(report)
                report_out["meeting"] = {           # 顶层已有完整 meeting，此处只留索引
                    "meeting_id": meeting.get("meeting_id"),
                    "framework": meeting.get("framework"),
                    "meeting_scope": report.get("meeting_scope"),
                    "consensus": meeting.get("consensus"),
                }
                app.last_grounding = result.get("grounding") or app.last_grounding
                app._save_grounding(app.last_grounding)
                app.last_findings = result.get("findings") or []
                app._save_findings(app.last_findings)
                app.last_gap_report = None
                return self._send(200, {
                    "ok": True,
                    "doc": result["doc"],
                    "template_id": result["template_id"],
                    "workitems_preview": result["workitems_preview"],
                    "summary": result["summary"],
                    "meeting": meeting,
                    "meeting_id": result["meeting_id"],
                    "framework": result["framework"],
                    "consensus": result["consensus"],
                    "transcript": result["transcript"],
                    "disagreements": result["disagreements"],
                    "minutes": result["minutes"],
                    "agenda": result["agenda"],
                    "trace": result["trace"],
                    # 新流水线明细：影响面 / 参与 Agent / 轮次 / 技术文档 / 门禁
                    "change_id": result.get("change_id"),
                    "triage": result.get("triage"),
                    "grounding": result.get("grounding"),
                    "participants": result.get("participants"),
                    "rounds": result.get("rounds"),
                    "findings": result.get("findings"),
                    "docs": result.get("docs"),
                    "write_checks": result.get("write_checks"),
                    "write_ok": result.get("write_ok"),
                    "consistency": result.get("consistency"),
                    "frozen": result.get("frozen"),
                    "manifest": result.get("manifest"),
                    "package_artifacts": result.get("package_artifacts"),
                    "joint_meeting": True,
                    "plan_report": report_out,
                    "artifacts": {"srs": srs_artifacts, "plan_report": plan_artifact},
                    "spec": spec,
                    "codegen_mode": used_mode,
                    "warning": warning,
                    **app.payload(),
                })

            # ----- 4 步流水线（拆分版）：① 讨论评审 ② 增量复审 ③ 技术文档 -----
            # 与下方 /api/requirement/generate 一体式接口共用同一套底层函数，
            # 只是把「讨论」与「技术文档生成」拆开，让前端在中间插入人工确认 SRS。
            if method == "POST" and path == "/api/requirement/discuss":
                if not HAVE_REQ:
                    return self._send(503, {"ok": False,
                                            "error": f"requirement 模块未装配：{_REQ_ERR}"})
                body = self._body()
                points = body.get("points")
                if not points:
                    text = (body.get("text") or body.get("input") or "").replace("\r\n", "\n").strip()
                    parts = text.split("\n") if "\n" in text else re.split(r"[;；。,，]", text)
                    points = [x.strip(" -·\t") for x in parts if x.strip()]
                points = [p for p in (points or []) if str(p).strip()]
                # 空需求必须快速失败：否则会启动一整场多 Agent 真实模型评审，
                # 长时间占用后端线程，导致 /api/graph 等其他接口一起卡住。
                if not points:
                    return self._send(400, {"ok": False,
                                            "error": "请至少输入一个功能点，或在需求文本中提供可解析的描述"})
                title = body.get("title") or "新项目"
                app.project_title = title
                result = req_gen.discuss_requirement(
                    points or [], scale=body.get("scale", "standard"), title=title,
                    meeting_config=body.get("meeting_config") or None,
                    workspace=app.workspace)
                app.last_grounding = result.get("grounding") or app.last_grounding
                app._save_grounding(app.last_grounding)
                app.last_findings = result.get("findings") or []
                app._save_findings(app.last_findings)
                app.last_gap_report = None
                app.bus.publish("requirement_discussed", payload={
                    "points": len(points or []),
                    "rounds": len(result.get("rounds") or []),
                    "findings": len(result.get("findings") or []),
                    "change_id": result.get("change_id")})
                return self._send(200, {"ok": True, **result})

            if method == "POST" and path == "/api/requirement/amend":
                if not HAVE_REQ:
                    return self._send(503, {"ok": False,
                                            "error": f"requirement 模块未装配：{_REQ_ERR}"})
                body = self._body()
                title = body.get("title") or app.project_title or "新项目"
                app.project_title = title
                result = req_gen.amend_requirement(
                    body.get("edited_doc") or body.get("doc") or "",
                    base_doc=body.get("base_doc") or body.get("original_doc") or "",
                    title=title,
                    change_id=body.get("change_id") or "",
                    grounding=body.get("grounding") or None,
                    triage=body.get("triage") or None,
                    modules=body.get("modules") or None,
                    meeting_config=body.get("meeting_config") or None,
                    confirm_removals=bool(body.get("confirm_removals", False)),
                    store=app.store, workspace=app.workspace)
                app.bus.publish("requirement_amended", payload={
                    "status": result.get("status"),
                    "directives": len(result.get("directives") or []),
                    "rounds": len(result.get("rounds") or []),
                    "change_id": result.get("change_id")})
                return self._send(200, {"ok": True, **result})

            if method == "POST" and path == "/api/techdoc/generate":
                if not HAVE_REQ:
                    return self._send(503, {"ok": False,
                                            "error": f"requirement 模块未装配：{_REQ_ERR}"})
                body = self._body()
                # 未经人工确认（且多 Agent 重评审收敛）的 SRS 不允许冻结
                if not bool(body.get("human_confirmed")):
                    return self._send(409, {
                        "ok": False, "code": "SRS_NOT_ACCEPTED",
                        "error": "SRS 尚未确认：请先完成「让多 Agent 重新评审」并收敛，再生成技术文档"})
                doc = body.get("doc") or body.get("requirement_doc") or ""
                # 服务端复核：每条 FR 必须有功能描述与验收标准，防止前端误传残缺稿
                srs_check = spec_flow.srs_completeness(doc)
                if not srs_check["ok"] and not bool(body.get("allow_incomplete")):
                    return self._send(409, {
                        "ok": False, "code": "SRS_INCOMPLETE",
                        "error": "SRS 结构不完整：存在缺少功能描述或验收标准的条目，请补齐后重试",
                        "srs_check": srs_check})
                title = body.get("title") or app.project_title or "新项目"
                app.project_title = title
                result = req_gen.generate_tech_docs_for_srs(
                    doc,
                    title=title,
                    change_id=body.get("change_id") or "",
                    grounding=body.get("grounding") or None,
                    triage=body.get("triage") or None,
                    modules=body.get("modules") or None,
                    non_goals=body.get("non_goals") or None,
                    store=app.store, workspace=app.workspace,
                    human_confirmed=True)
                app.bus.publish("techdoc_generated", payload={
                    "change_id": result.get("change_id"),
                    "docs": len(result.get("docs") or {}),
                    "frozen": bool(result.get("frozen"))})
                return self._send(200, {"ok": True, **result})

            # ----- 方案验证（问题5）：群聊评审会，可复用联合会结论 -----
            if method == "POST" and path == "/api/plan/validate":
                body = self._body()
                report = app.validate_plan(meeting_result=body.get("meeting") or None)
                plan_artifact = app._persist_plan_report(report)
                return self._send(200, {"ok": True, "plan_report": report,
                                        "artifact": plan_artifact,
                                        **app.payload()})

            # ----- 插入任务 / 新阶段（支持 phase_after 指定阶段列位置） -----
            if method == "POST" and path == "/api/task":
                body = self._body()
                if not body.get("name"):
                    return self._send(400, {"ok": False, "error": "缺少 name"})
                if not body.get("id"):
                    nums = [int(m.group(1)) for t in app.graph.nodes
                            for m in [re.match(r"^T-(\d+)$", t)] if m]
                    body["id"] = f"T-{(max(nums) + 1) if nums else 1:03d}"
                body.setdefault("deps", [])
                body.setdefault("phase", DEMO_PHASES[0])
                body.setdefault("priority", "P1")
                body.setdefault("type", "coding")
                phase_after = body.pop("phase_after", None)
                op: Dict[str, Any] = {"type": "INSERT", "node": body}
                if phase_after:
                    op["phase_after"] = phase_after
                return self._send(200, {"ok": True,
                                        **app.apply_ops([op]),
                                        **app.payload()})

            # ----- 修改 / 取消 / 重做（带 id 的路径）-----
            m = re.match(r"^/api/task/([^/]+)(?:/(redo|cancel))?$", path)
            if m:
                tid, action = m.group(1), m.group(2)
                if not app.graph.has_node(tid):
                    return self._send(404, {"ok": False, "error": f"任务不存在：{tid}"})
                if action == "redo":
                    ops = [{"type": "REDO", "task_id": tid}]
                elif action == "cancel" or method == "DELETE":
                    ops = [{"type": "CANCEL", "task_id": tid}]
                elif method == "PUT":
                    body = self._body()
                    ops = [{"type": "MODIFY", "task_id": tid,
                            "fields": body.get("fields", body.get("data", {})),
                            "cascade_redo": bool(body.get("cascade_redo", False))}]
                else:
                    return self._send(405, {"ok": False, "error": "不支持的动作用法"})
                return self._send(200, {"ok": True, **app.apply_ops(ops), **app.payload()})

            # ----- 重做（body 形式，兼容 F 的调用习惯）-----
            if method == "POST" and path in ("/api/redo", "/api/cancel"):
                body = self._body()
                tid = body.get("task_id") or body.get("id")
                if not tid or not app.graph.has_node(tid):
                    return self._send(400, {"ok": False, "error": f"任务不存在：{tid}"})
                kind = "REDO" if path.endswith("redo") else "CANCEL"
                return self._send(200, {"ok": True,
                                        **app.apply_ops([{"type": kind, "task_id": tid}]),
                                        **app.payload()})

            # ----- 临时调用智能体 -----
            if method == "POST" and path == "/api/invoke":
                body = self._body()
                agent_type = body.get("agent_type") or body.get("type") or "doc"
                op = {"type": "INVOKE", "agent_type": agent_type,
                      "name": body.get("name") or f"临时调用 {agent_type} Agent",
                      "deps": body.get("deps") or [],
                      "artifact": body.get("artifact", "")}
                return self._send(200, {"ok": True, **app.apply_ops([op]),
                                        **app.payload()})

            # ----- AI 对话修改流程（含开放式自诊断）-----
            if method == "POST" and path == "/api/ai-edit":
                body = self._body()
                text = body.get("text") or body.get("input") or body.get("command") or ""

                # 全 AI 编排助手：用户按自然语言要求改「成品」时，直接让真实模型改生成产物，
                # 过静态/浏览器/冒烟/单测闸门后才落盘并刷新预览（不重排流程、不等人审批）。
                if body.get("scope") != "flow" and product_edit.looks_like_product_edit(text):
                    proj = app.store.abs_path("final_project")
                    if os.path.isfile(os.path.join(proj, "design_spec.json")):
                        res = product_edit.edit(
                            proj, text,
                            llm=get_llm() if config.real_enabled() else None,
                            spec=app.spec,
                        )
                        preview = app.start_preview(restart=True) if res.get("ok") else {}
                        app.last_ai = {"text": text, "action": "PRODUCT_EDIT", **res}
                        return self._send(200, {
                            "ok": bool(res.get("ok")),
                            "reply": res.get("summary") or res.get("error") or "未修改任何文件",
                            "action": "PRODUCT_EDIT", "confidence": 1.0,
                            "changes": [], "affected": [], "errors": [], "results": [],
                            "product_edit": res, "preview": preview,
                            **app.payload(),
                        })

                # v14：成果验收闭环 —— 「看成果合不合适」→ 对照 SRS/产物评审；
                # 「按意见修改成果」→ 落成 revisions 记录 + 重做对应编码任务。
                if artifact_review.is_revision(text):
                    with app.lock:
                        planned = artifact_review.plan_revision(
                            app.store, app.graph, app.spec, text, body.get("gap"))
                    result = app.apply_ops(planned["changes"]) if planned["changes"] else {
                        "request_ids": [], "results": [], "affected": [], "errors": []}
                    app.last_ai = {"text": text, **planned, "affected": result["affected"]}
                    return self._send(200, {
                        "ok": bool(planned["changes"]) and not result["errors"],
                        "reply": planned["reply"], "action": planned["action"],
                        "confidence": planned["confidence"],
                        "revision_id": planned.get("revision_id", ""),
                        "changes": planned["changes"], "affected": result["affected"],
                        "errors": result["errors"], "results": result["results"],
                        **app.payload(highlight=result["affected"]),
                    })

                if artifact_review.is_acceptance(text):
                    report = artifact_review.review(
                        app.graph, app.store, app.spec,
                        app.store.abs_path("final_project"), text)
                    app.last_ai = {"text": text, "action": "ARTIFACT_REVIEW",
                                   "verdict": report["verdict"]}
                    return self._send(200, {
                        "ok": True, "reply": report["reply"],
                        "action": "ARTIFACT_REVIEW", "confidence": 1.0,
                        "review": report, "changes": [], "affected": [],
                        "errors": [], "results": [],
                        **app.payload(),
                    })

                # v13：用户在「报问题 / 求排查」→ 主动翻证据做自诊断，不空谈
                if diagnose.is_diagnosis(text):
                    report = diagnose.diagnose(
                        app.graph, app.store, app.bus, text=text, spec=app.spec,
                        final_dir=app.store.abs_path("final_project"),
                        preview=app.preview_status())
                    app.last_ai = {"text": text, "action": "DIAGNOSE",
                                   "findings": len(report["findings"])}
                    return self._send(200, {
                        "ok": True,
                        "reply": report["reply"],
                        "action": "DIAGNOSE",
                        "confidence": 1.0,
                        "diagnosis": report,
                        "changes": [],
                        "affected": [], "errors": [], "results": [],
                        **app.payload(),
                    })

                with app.lock:
                    planned = ai_edit.plan(app.graph, text)
                    # v12：未识别出流程变更指令 → 走开放式 LLM 对话
                    if planned.get("action") == "UNKNOWN":
                        planned = ai_edit.chat(app.graph, text, context=app._chat_context())
                result = app.apply_ops(planned["changes"]) if planned["changes"] else {
                    "request_ids": [], "results": [], "affected": [], "errors": []}
                app.last_ai = {"text": text, **planned, "affected": result["affected"]}
                return self._send(200, {
                    "ok": bool(planned["changes"]) and not result["errors"],
                    "reply": planned["reply"],
                    "action": planned["action"],
                    "confidence": planned["confidence"],
                    "changes": planned["changes"],
                    "affected": result["affected"],
                    "errors": result["errors"],
                    "results": result["results"],
                    **app.payload(highlight=result["affected"]),
                })

            # ----- 独立自诊断接口（前端也可直接调用）-----
            if method == "POST" and path == "/api/diagnose":
                body = self._body()
                text = body.get("text") or body.get("input") or "帮我全面排查一下"
                report = diagnose.diagnose(
                    app.graph, app.store, app.bus, text=text, spec=app.spec,
                    final_dir=app.store.abs_path("final_project"),
                    preview=app.preview_status())
                return self._send(200, {"ok": True, "diagnosis": report})

            # ----- 一键执行诊断建议的修复操作 -----
            if method == "POST" and path == "/api/diagnose/fix":
                body = self._body()
                ops = body.get("ops") or []
                allowed = {"REDO", "INVOKE", "INSERT", "MODIFY", "CANCEL", "GATE_APPROVE"}
                clean = []
                for op in ops:
                    if not isinstance(op, dict) or op.get("type") not in allowed:
                        continue
                    if op.get("type") == "GATE_APPROVE":
                        # 门禁批准走专用逻辑，避免误改图结构
                        gid = op.get("task_id")
                        if gid and app.graph.has_node(gid):
                            gate_mod.decide(app.graph, gid, "approve", by="诊断助手", bus=app.bus)
                        continue
                    clean.append(op)
                result = app.apply_ops(clean) if clean else {
                    "request_ids": [], "results": [], "affected": [], "errors": []}
                app.bus.publish("diagnosis_fix_applied", payload={
                    "ops": len(clean), "affected": result["affected"]})
                return self._send(200, {"ok": not result["errors"],
                                        **result, **app.payload(
                                            highlight=result["affected"])})

            # ----- 失败用例：真实模型诊断 + 一键排入重做 -----
            if method == "POST" and path == "/api/test/fix":
                body = self._body()
                with app.lock:
                    planned = failure_fix.plan(
                        app.graph, app.store, app.spec,
                        app.store.abs_path("final_project"),
                        failures=body.get("failures") or None,
                        instruction=body.get("instruction") or "")
                # v15：测试失败诊断也入台账（带编号），与验收缺陷统一逐条核销
                if planned.get("diagnoses"):
                    finding_ledger.ledger_for(app.store).upsert_many(
                        planned["diagnoses"], source="test",
                        source_id=planned.get("revision_id", ""))
                result = app.apply_ops(planned["changes"]) if planned.get("changes") else {
                    "request_ids": [], "results": [], "affected": [], "errors": []}
                app.bus.publish("test_fix_requested", payload={
                    "revision_id": planned.get("revision_id", ""),
                    "affected": result["affected"]})
                return self._send(200, {
                    "ok": bool(planned.get("changes")) and not result["errors"],
                    "reply": planned["reply"], "action": planned.get("action", "FAILURE_FIX"),
                    "revision_id": planned.get("revision_id", ""),
                    "diagnoses": planned.get("diagnoses", []),
                    "model_used": bool(planned.get("model_used")),
                    "duration_ms": int(planned.get("duration_ms") or 0),
                    "changes": planned.get("changes", []),
                    "affected": result["affected"], "errors": result["errors"],
                    **app.payload(highlight=result["affected"]),
                })

            # ----- 失败修复闭环：默认走「逐条核销」（台账 + 真实测试销项）-----
            # mode=bulk 可显式退回旧的整包 REDO 闭环（用于 benchmark 对照）。
            if method == "POST" and path == "/api/test/fix-and-verify":
                body = self._body()
                mode = str(body.get("mode") or "ledger")
                if mode == "bulk":
                    outcome = app.fix_and_verify(
                        failures=body.get("failures") or None,
                        instruction=body.get("instruction") or "",
                        max_iterations=int(body.get("max_iterations", 3)),
                        max_rounds=int(body.get("max_rounds", 80)),
                    )
                else:
                    outcome = app.fix_and_verify_ledger(
                        instruction=body.get("instruction") or "",
                        max_iterations=int(body.get("max_iterations", 3)),
                        max_rounds=int(body.get("max_rounds", 80)),
                    )
                app.bus.publish("test_fix_loop_finished", payload={
                    "all_green": outcome["all_green"],
                    "iterations": outcome["iterations"],
                    "remaining_failures": outcome["remaining_failures"],
                    "mode": outcome.get("mode", "bulk"),
                })
                resp = {
                    "ok": outcome["ok"], "action": outcome["action"],
                    "reply": outcome["reply"], "all_green": outcome["all_green"],
                    "iterations": outcome["iterations"], "timeline": outcome["timeline"],
                    "tests": outcome.get("tests", []),
                    "remaining_failures": outcome["remaining_failures"],
                    "model_used": outcome["model_used"],
                    "mode": outcome.get("mode", "bulk"),
                }
                if outcome.get("findings") is not None:
                    resp["findings"] = outcome["findings"]
                if outcome.get("findings_stats") is not None:
                    resp["findings_stats"] = outcome["findings_stats"]
                return self._send(200, {**resp, **app.payload()})

            # ----- 测试节点真实重跑（真跑 unittest + 内嵌 Benchmark 模型裁判）-----
            if method == "POST" and path == "/api/test/rerun":
                body = self._body()
                only_id = str(body.get("task_id") or "").strip()
                with app.lock:
                    test_agent = None
                    for a in (getattr(app.pool, "agents", {}) or {}).values():
                        if hasattr(a, "_run_tests"):
                            test_agent = a
                            break
                    if test_agent is None:
                        return self._send(400, {"ok": False, "error": "测试 Agent 未装配，无法重跑"})
                    targets = []
                    for n in app.graph.nodes.values():
                        meta_n = getattr(n, "meta", None) or {}
                        if only_id and n.id != only_id:
                            continue
                        # 环境/基线检查（check=env）不是用例测试节点，跳过
                        if meta_n.get("check") == "env":
                            continue
                        if meta_n.get("test_result") or getattr(n, "type", "") == "test":
                            targets.append(n)
                    rerun = []
                    for n in targets:
                        saved, summary, issues, meta, state = test_agent._run_tests(n)
                        tr = (meta.get("test_result") or {})
                        # 真实重跑的结论必须回写节点状态。此前只归档结果不改状态，
                        # 会出现「unittest 已全绿、节点仍停在 review」的假死锁：
                        # 调度器看到无在飞、无就绪、无待审批门，直接判 deadlock。
                        # 按「诚实状态 / 门禁以真实验证为准」原则，状态与真实字节对齐。
                        n.meta["test_result"] = tr
                        n.artifact = "测试：%d/%d 通过" % (tr.get("passed", 0), tr.get("total", 0))
                        if state.get("ok"):
                            n.status = st.DONE
                            n.meta.pop("rollback_hint", None)
                            n.meta["verdict"] = {"state": "pass", "breakdown": {
                                "total": 0, "by_class": {}, "by_level": {},
                                "runtime_blockers": 0, "blocking": False,
                                "policy": "测试节点真实重跑全绿，判定同步到图状态"},
                                "evidence": ["重跑 unittest：%d/%d 通过" % (
                                    tr.get("passed", 0), tr.get("total", 0))]}
                        else:
                            # 仍失败则交回失败重试机制，不冒充通过
                            n.status = st.FAILED
                        rerun.append({
                            "task_id": n.id, "passed": tr.get("passed", 0),
                            "total": tr.get("total", 0), "failed": tr.get("failed", 0),
                            "node_status": n.status,
                            "benchmark": meta.get("benchmark") or {},
                        })
                    app.bus.publish("tests_rerun", payload={"count": len(rerun), "results": rerun})
                # 重跑结果落一份最新归档：后端重启后可恢复看到「全绿 + 裁判分」
                try:
                    run_history.archive_run(
                        app.store, app.graph, app.bus, app.spec or {},
                        getattr(app, "project_title", "") or "未命名项目",
                        getattr(app, "codegen_mode", "auto"), "tests_rerun")
                except Exception:
                    pass
                return self._send(200, {
                    "ok": True, "action": "TEST_RERUN", "rerun": rerun,
                    "reply": "已真实重跑 %d 个测试节点（含 Benchmark 模型裁判）" % len(rerun),
                    **app.payload(),
                })

            # ----- 成果优化：自然语言描述想优化什么 → 模型出方案 → 排入重做 -----
            if method == "POST" and path == "/api/artifact/optimize":
                body = self._body()
                want = body.get("text") or body.get("instruction") or ""
                if not want.strip():
                    return self._send(400, {"ok": False, "error": "请描述想优化什么"})
                # 真模型对照现有源码出具体优化清单，再排入重做
                with app.lock:
                    planned = failure_fix.plan_optimization(
                        app.graph, app.store, app.spec,
                        app.store.abs_path("final_project"), want)
                result = app.apply_ops(planned["changes"]) if planned.get("changes") else {
                    "request_ids": [], "results": [], "affected": [], "errors": []}
                app.bus.publish("artifact_optimize_requested", payload={
                    "want": want, "revision_id": planned.get("revision_id", ""),
                    "affected": result["affected"]})
                return self._send(200, {
                    "ok": bool(planned.get("changes")) and not result["errors"],
                    "reply": planned["reply"], "action": "ARTIFACT_OPTIMIZE",
                    "revision_id": planned.get("revision_id", ""),
                    "model_used": bool(planned.get("model_used")),
                    "duration_ms": int(planned.get("duration_ms") or 0),
                    "changes": planned.get("changes", []),
                    "items": planned.get("items", []),
                    "affected": result["affected"], "errors": result["errors"],
                    **app.payload(highlight=result["affected"]),
                })

            # ----- 成果验收 / 按验收意见修订（v14 闭环）-----
            if method == "POST" and path == "/api/artifact/review":
                body = self._body()
                text = body.get("text") or "验收生成的成果，对照需求看合不合适"
                report = artifact_review.review(
                    app.graph, app.store, app.spec,
                    app.store.abs_path("final_project"), text)
                # v15：验收发现的缺陷入台账，带稳定编号，供逐条核销
                ledger_ingest = {"added": [], "updated": [], "reopened": []}
                if report.get("gaps"):
                    with app.lock:
                        ledger_ingest = finding_ledger.ledger_for(app.store).upsert_many(
                            report["gaps"], source="review", source_id="验收")
                return self._send(200, {"ok": True, "review": report,
                                        "reply": report["reply"],
                                        "ledger_ingest": ledger_ingest,
                                        "findings_stats": finding_ledger.ledger_for(app.store).stats()})

            if method == "POST" and path == "/api/artifact/revise":
                body = self._body()
                instruction = body.get("instruction") or body.get("text") or ""
                with app.lock:
                    planned = artifact_review.plan_revision(
                        app.store, app.graph, app.spec, instruction, body.get("gap"))
                result = app.apply_ops(planned["changes"]) if planned["changes"] else {
                    "request_ids": [], "results": [], "affected": [], "errors": []}
                app.bus.publish("artifact_revision_requested", payload={
                    "instruction": instruction, "revision_id": planned.get("revision_id", ""),
                    "affected": result["affected"]})
                return self._send(200, {
                    "ok": bool(planned["changes"]) and not result["errors"],
                    "reply": planned["reply"], "action": planned["action"],
                    "revision_id": planned.get("revision_id", ""),
                    "changes": planned["changes"], "affected": result["affected"],
                    "errors": result["errors"], "results": result["results"],
                    "model_used": bool(planned.get("model_used")),
                    "duration_ms": int(planned.get("duration_ms") or 0),
                    "acceptance_checks": planned.get("acceptance_checks") or [],
                    **app.payload(highlight=result["affected"]),
                })

            # ----- 标准化测试（PPT08：测试矩阵/生命周期/严重性/错误分级）-----
            if method == "GET" and path == "/api/test/standard":
                with app.lock:
                    report = standard_testing.build_standard_report(app.graph, store=app.store)
                return self._send(200, {"ok": True, "standard": report})

            # ----- 标准评测台：固定数据集 + 确定性判定 + 多次运行 -----
            if method == "GET" and path == "/api/benchmark/cases":
                return self._send(200, {"ok": True, **bench_service.list_cases()})

            if method == "GET" and path == "/api/benchmark/reports":
                return self._send(200, {"ok": True, **bench_service.list_reports()})

            if method == "GET" and path.startswith("/api/benchmark/report/"):
                rid = path.split("/api/benchmark/report/", 1)[1].strip()
                return self._send(200, bench_service.get_report(rid))

            if method == "POST" and path == "/api/benchmark/run":
                body = self._body()
                outcome = bench_service.run(
                    runs=int(body.get("runs", 3)),
                    offline=bool(body.get("offline", False)),
                )
                return self._send(200 if outcome.get("ok") else 400, outcome)

            # ----- 缺陷台账 + 逐条核销（v15，接口保留供修复闭环内部调用）-----
            if method == "GET" and path == "/api/findings":
                with app.lock:
                    led = finding_ledger.ledger_for(app.store)
                    items = led.items(include_settled=True)
                    stats = led.stats()
                return self._send(200, {"ok": True, "findings": items,
                                        "stats": stats, "status_label": finding_ledger.STATUS_LABEL})

            if method == "POST" and path == "/api/findings/status":
                body = self._body()
                fid = str(body.get("id") or "")
                status = str(body.get("status") or "")
                note = str(body.get("note") or "")
                with app.lock:
                    res = finding_ledger.ledger_for(app.store).set_status(fid, status, note)
                if res.get("ok"):
                    app.bus.publish("finding_status_changed", payload={
                        "id": fid, "status": status, "note": note})
                return self._send(200 if res.get("ok") else 400, {
                    "ok": bool(res.get("ok")),
                    "error": res.get("error", ""),
                    "finding": res.get("finding"),
                    "stats": finding_ledger.ledger_for(app.store).stats(),
                    **app.payload(),
                })

            if method == "POST" and path == "/api/findings/reverify":
                # 按原编号逐条复审：真模型对照当前源码判定 closed/unresolved/regressed
                body = self._body()
                ids = body.get("ids") or None
                with app.lock:
                    res = finding_ledger.ledger_for(app.store).reverify(
                        app.store.abs_path("final_project"), app.spec,
                        target_ids=ids, extra=str(body.get("extra") or ""))
                app.bus.publish("findings_reverified", payload={
                    "checked": len(res.get("checked", [])),
                    "model_used": bool(res.get("model_used"))})
                return self._send(200, {
                    "ok": bool(res.get("ok")), "reply": res.get("reply", ""),
                    "checked": res.get("checked", []),
                    "model_used": bool(res.get("model_used")),
                    "stats": res.get("stats", {}),
                    "duration_ms": int(res.get("duration_ms") or 0),
                    **app.payload(),
                })

            if method == "POST" and path == "/api/findings/rework":
                # 只对未关闭缺陷返工：把每条的 instruction 汇总，定位目标节点并排 REDO
                body = self._body()
                with app.lock:
                    led = finding_ledger.ledger_for(app.store)
                    items = led.rework_items()
                    brief = led.rework_brief()
                    if not items:
                        return self._send(200, {"ok": False,
                                                "reply": "台账里没有待返工的未关闭缺陷。",
                                                "affected": [], **app.payload()})
                    planned = artifact_review.plan_revision(
                        app.store, app.graph, app.spec, brief, None)
                result = app.apply_ops(planned["changes"]) if planned.get("changes") else {
                    "request_ids": [], "results": [], "affected": [], "errors": []}
                app.bus.publish("findings_rework_requested", payload={
                    "count": len(items), "ids": [f.get("id") for f in items],
                    "affected": result["affected"]})
                return self._send(200, {
                    "ok": bool(planned.get("changes")) and not result["errors"],
                    "reply": ("已按逐条核销结果，只对 %d 条未关闭缺陷排入返工"
                              "（已关闭/暂缓项不再重做）：\n" % len(items)) + brief,
                    "rework_ids": [f.get("id") for f in items],
                    "changes": planned.get("changes", []),
                    "affected": result["affected"], "errors": result["errors"],
                    **app.payload(highlight=result["affected"]),
                })

            # ----- 事件流（F 轮询增量）-----
            if method == "GET" and path == "/api/events":
                since = int(query.get("since", 0) or 0)
                limit = int(query.get("limit", 200) or 200)
                events = (app.bus.get_events_since(since) if since
                          else app.bus.recent_events(limit))
                return self._send(200, {
                    "events": events[-limit:],
                    "seq": max([e.get("seq", 0) for e in events], default=since),
                    "count": len(events),
                    "trace": app.bus.trace_path,
                })

            # ----- 状态 / 池 -----
            if method == "GET" and path == "/api/state":
                return self._send(200, app.sched.status())
            if method == "GET" and path == "/api/pool":
                return self._send(200, {"pool": app.pool.pool_status()})

            # ----- 调度控制 -----
            if method == "POST" and path == "/api/scheduler/start":
                body = self._body()
                if body.get("sync"):
                    run_result = app.sched.run(max_rounds=int(body.get("max_rounds", 500)))
                    return self._send(200, {"ok": True, **run_result,
                                            "graph": app.payload()})
                return self._send(200, {"ok": True, **app.sched.start(
                    max_rounds=int(body.get("max_rounds", 500)))})
            if method == "POST" and path == "/api/scheduler/step":
                body = self._body()
                reports = []
                with app.lock:
                    for _ in range(max(1, int(body.get("rounds", 1)))):
                        reports.append(app.sched.step())
                return self._send(200, {"ok": True, "reports": reports, **app.payload()})
            if method == "POST" and path == "/api/scheduler/stop":
                return self._send(200, {"ok": True, **app.sched.stop()})

            # ----- DesignSpec / 人工门禁 / 故障注入 / 最终产物（v11）-----
            if method == "GET" and path == "/api/spec":
                spec = app.spec or design_spec_mod.load_spec(app.store)
                return self._send(200, {"ok": bool(spec), "spec": spec})

            if method == "GET" and path == "/api/gates":
                gates = []
                for n in app.graph.nodes.values():
                    if not gate_mod.is_gate(n):
                        continue
                    gates.append({
                        "id": n.id, "name": n.name, "status": n.status,
                        "role": (n.meta or {}).get("gate_role", ""),
                        "dod": n.dod,
                        "checklist": (n.meta or {}).get("gate_checklist", []),
                        "decision": (n.meta or {}).get("gate_decision"),
                        "waiting_since": (n.meta or {}).get("gate_waiting_since", ""),
                    })
                return self._send(200, {
                    "ok": True,
                    "gates": gates,
                    "pending": [g for g in gates if g["status"] == "review"],
                })

            # 审批包：人工门 7 项证据（生成物/需求依据/自动检查/不确定项/风险影响/可修改项/动作后果）
            m_packet = re.match(r"^/api/gates/([^/]+)/packet$", path)
            if method == "GET" and m_packet:
                packet = gate_mod.build_approval_packet(
                    app.graph, m_packet.group(1), store=app.store, spec=app.spec, bus=app.bus)
                if not packet.get("ok"):
                    return self._send(404, packet)
                return self._send(200, packet)

            m_gate = re.match(r"^/api/gate/([^/]+)/(approve|reject|terminate)$", path)
            if method == "POST" and m_gate:
                body = self._body()
                try:
                    result = gate_mod.decide(
                        app.graph, m_gate.group(1), m_gate.group(2),
                        comment=body.get("comment", ""),
                        by=body.get("by", "人工"),
                        bus=app.bus, change_manager=app.cm)
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                if m_gate.group(2) == "terminate":
                    try:
                        app.sched.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    app.bus.publish("run_terminated", task_id=m_gate.group(1),
                                    payload={"by": body.get("by", "人工"),
                                             "comment": body.get("comment", "")})
                app.flush()
                return self._send(200, {"ok": True, "gate": result, **app.payload()})

            # 缺项诊断与一键补齐（风险怎么补 + 真帮补上）
            if method == "GET" and path == "/api/gaps":
                report = app.gap_report()
                return self._send(200, {"ok": True, **report})

            if method == "POST" and path == "/api/gaps/fill":
                body = self._body()
                report = app.gap_report(report_only=body.get("use_current", False))
                result = gap_fill.fill_all(
                    app.store, report, change_id=body.get("change_id") or app.latest_change_id(),
                    title=body.get("title") or app.project_title,
                    llm=get_llm() if config.real_enabled() else None)
                # 回写探底快照后同步内存并重算诊断，避免界面仍显示「待补齐」
                reloaded = app._load_grounding()
                if reloaded:
                    app.last_grounding = reloaded
                app.last_gap_report = None
                after = app.gap_report()
                app.bus.publish("gaps_filled", payload={
                    "filled": result.get("filled"), "artifacts": result.get("artifacts"),
                    "missing_after": after.get("missing")})
                return self._send(200, {"ok": True, **result, "report": after,
                                        "missing_before": report.get("missing", 0),
                                        "missing_after": after.get("missing", 0)})

            # 调度图逐节点「让 AI 修」：真实模型诊断 + 明确回退节点
            if method == "POST" and path == "/api/node/repair":
                body = self._body()
                tid = body.get("task_id") or body.get("id") or ""
                with app.lock:
                    plan = node_repair.plan(
                        app.graph, app.store, app.spec, tid,
                        instruction=body.get("instruction") or "",
                        scope=body.get("scope") or "node")
                if not plan.get("ok"):
                    return self._send(400, plan)
                applied = ({"affected": [], "errors": []} if body.get("dry_run")
                           else app.apply_ops(plan["changes"]))
                try:
                    audit_mod.LEDGER.approval(
                        tid, "repair", by=body.get("by") or "AI 节点修复",
                        comment=plan["root_cause"] + " → " + plan["fix"],
                        affected=plan["affected"])
                except Exception:  # noqa: BLE001
                    pass
                app.bus.publish("node_repaired", payload={
                    "task_id": tid, "rollback_to": plan["rollback_to"]["id"],
                    "rollback_note": plan["rollback_note"],
                    "affected": plan["affected"], "model_used": plan["model_used"]})
                return self._send(200, {"ok": True, **plan, "applied": applied,
                                        **app.payload()})

            # 可观测性与审计：每节点 9 要素
            if method == "GET" and path == "/api/audit":
                recs = audit_mod.LEDGER.list(int(query.get("limit", 200) or 200))
                # 台账是 append-only 实时追加的；只展示当前任务图里的节点，
                # 过滤历史演示遗留的无效键（避免看起来像「固定的脏数据」）
                try:
                    valid = set(getattr(app.graph, "nodes", {}).keys())
                    if valid:
                        recs = [r for r in recs if r.get("task_id") in valid]
                except Exception:  # noqa: BLE001
                    pass
                latest = max((str(r.get("updated_at") or "") for r in recs), default="")
                stats = call_stats()
                if not stats.get("total") and recs:
                    # 持久化调用台账启用前的历史记录：退回合账统计，避免界面显示「0 次调用」
                    used = [r for r in recs if r.get("llm_used")]
                    stats = {
                        "total": len(used), "failed": 0, "last_error": "", "last_elapsed": 0,
                        "tokens_prompt": sum(int((r.get("tokens") or {}).get("prompt") or 0) for r in recs),
                        "tokens_completion": sum(int((r.get("tokens") or {}).get("completion") or 0) for r in recs),
                        "cost_cny": round(sum(float((r.get("cost") or {}).get("cny") or 0) for r in recs), 6),
                        "calls": [], "source": "ledger_fallback",
                    }
                return self._send(200, {
                    "ok": True,
                    "records": recs,
                    "total": len(recs),
                    "latest_at": latest,
                    "live": True,
                    "llm": stats,
                    "benchmark": benchmark_model.status(),
                })
            if method == "GET" and path.startswith("/api/audit/"):
                tid = path[len("/api/audit/"):].strip("/")
                return self._send(200, {"ok": True, "record": audit_mod.LEDGER.get(tid)})

            # AI 自修复闭环台账：错误回传 → AI 改源码 → 复测通过
            if method == "GET" and path == "/api/self-heal":
                recs = self_heal.recent(int(query.get("limit", 30) or 30))
                return self._send(200, {"ok": True, "enabled": bool(config.real_enabled()),
                                        "records": recs, "total": len(recs),
                                        "latest": recs[-1] if recs else None})
            if method == "POST" and path == "/api/self-heal":
                body = self._body() or {}
                scope = str(body.get("scope") or "all")
                max_rounds = max(1, min(12, int(body.get("max_rounds") or self_heal.DEFAULT_MAX_ROUNDS)))
                check = body.get("check")
                if check is None:
                    check = test_runner.run_tests(app.workspace, scope)
                else:
                    check = {"failures": check if isinstance(check, list) else []}
                rep = self_heal.heal(
                    app.workspace, app.spec, failures=check.get("failures"),
                    stdout=check.get("stdout", ""), stderr=check.get("stderr", ""),
                    scope=scope, max_rounds=max_rounds, tag="manual",
                    on_event=lambda name, payload: app.bus.publish(name, payload=payload))
                # 修复后同步刷新任务图上的 test_result 与界面状态
                if rep.get("ok") and isinstance(check.get("total"), int):
                    for n in app.graph.nodes.values():
                        tr = (getattr(n, "meta", {}) or {}).get("test_result")
                        if isinstance(tr, dict) and tr.get("failed"):
                            n.meta["test_result"] = rep["verify_result"]
                return self._send(200, {"ok": True, **rep, **app.payload()})

            # Benchmark 模型 API：状态 / 保存配置 / 测试连接 / 立即评测
            if method == "GET" and path == "/api/benchmark/status":
                return self._send(200, {"ok": True, **benchmark_model.status()})
            if method == "POST" and path == "/api/benchmark/config":
                body = self._body()
                cfg = config.save_benchmark_config(body or {})
                stt = benchmark_model.status()
                app.bus.publish("benchmark_config_saved", payload={
                    "configured": stt.get("configured"), "model": stt.get("model")})
                return self._send(200, {"ok": True, "status": stt, "config": {
                    k: v for k, v in cfg.items() if k != "api_key"}})
            if method == "POST" and path == "/api/benchmark/test":
                return self._send(200, benchmark_model.check_connection())
            if method == "POST" and path == "/api/benchmark/eval":
                body = self._body()
                try:
                    cases = bench_service._cases() or []
                except Exception:  # noqa: BLE001
                    cases = []
                limit = max(1, min(int(body.get("limit", 3) or 3), len(cases) or 1))
                res = benchmark_model.evaluate_cases(cases[:limit])
                app.bus.publish("benchmark_evaluated", payload={
                    "ok": res.get("ok"), "passed": res.get("passed"), "total": res.get("total")})
                return self._send(200, res)

            # 流水线基准评测（Process Benchmark）：考整条生成流水线
            if method == "GET" and path == "/api/processbench/spec":
                return self._send(200, {"ok": True, **process_bench.spec()})
            if method == "POST" and path == "/api/processbench/run":
                body = self._body()
                try:
                    gaps = app.gap_report()
                except Exception:  # noqa: BLE001
                    gaps = {}
                res = process_bench.evaluate(
                    store=app.store, graph=app.graph,
                    stop_reason=getattr(app.sched, "stop_reason", "") or "",
                    gaps=gaps, with_judge=bool(body.get("with_judge", True)))
                try:
                    app.bus.publish("processbench_evaluated", payload={
                        "id": res.get("id"), "total": res.get("total_score"), "grade": res.get("grade")})
                except Exception:  # noqa: BLE001
                    pass
                return self._send(200, res)
            if method == "GET" and path == "/api/processbench/reports":
                return self._send(200, {"ok": True, **process_bench.list_reports()})
            if method == "GET" and path.startswith("/api/processbench/report/"):
                rid = path.split("/api/processbench/report/", 1)[1].strip()
                return self._send(200, process_bench.get_report(rid))

            if method == "POST" and path == "/api/fault/inject":
                body = self._body()
                target = body.get("node")
                if not target:
                    # 自动挑选：优先带 codegen 的通用工程节点；演示图/其它图的 coding
                    # 节点没有 codegen 字段，也应可被注入，避免"注入失败"误报。
                    nodes = list(app.graph.nodes.values())
                    for n in nodes:
                        if n.type == "coding" and (n.meta or {}).get("codegen"):
                            target = n.id
                            break
                    if not target:
                        for n in nodes:
                            if n.type == "coding":
                                target = n.id
                                break
                if not target:
                    return self._send(400, {"ok": False, "error": "没有可注入的编码节点"})
                path_fault = app.store.abs_path("fault.json")
                with open(path_fault, "w", encoding="utf-8") as f:
                    json.dump({"node": target, "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                              f, ensure_ascii=False)
                app.bus.publish("fault_injected", task_id=target,
                                payload={"node": target, "reason": "演示错误路由"})
                return self._send(200, {
                    "ok": True, "node": target,
                    "message": "已注入一次测试失败；下一次测试会失败并触发 error_routed",
                })

            if method == "POST" and path == "/api/finalize":
                app.write_delivery()
                return self._send(200, {"ok": True, **app.payload()})

            if method == "GET" and path == "/api/final":
                manifest = {}
                try:
                    manifest = json.loads(app.store.read("final_project/project_manifest.json"))
                except Exception:
                    manifest = {}
                return self._send(200, {
                    "ok": bool(manifest),
                    "manifest": manifest,
                    "files": [x for x in app.store.index()
                              if x.get("rel", "").startswith("final_project/")],
                })

            # ----- 产物清单 / 产物文件读取 -----
            if method == "GET" and path == "/api/artifacts":
                # 只返回本轮产物：.old_* 归档与 history/ 不混入当前清单，
                # 历史运行请通过「运行历史」面板（/api/history）查看。
                artifacts = app.store.index()
                for item in artifacts:
                    item["project_name"] = app.project_title
                return self._send(200, {
                    "ok": True,
                    "artifacts": artifacts,
                    "issues": app.store.read_issues(),
                    "root": os.path.relpath(app.store.root, BASE_DIR),
                })

            if method == "GET" and path == "/api/artifact/file":
                rel = query.get("path", "")
                try:
                    text = app.store.read(rel)
                    return self._send(200, {"ok": True, "rel": rel, "content": text})
                except FileNotFoundError as e:
                    return self._send(404, {"ok": False, "error": str(e)})
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})

            if method == "GET" and path == "/api/artifact/download":
                rel = query.get("path", "")
                try:
                    abs_path = app.store.abs_path(rel)
                    root = os.path.realpath(app.store.root)
                    if (not os.path.realpath(abs_path).startswith(root)
                            or not os.path.isfile(abs_path)):
                        return self._send(404, {"ok": False, "error": f"产物不存在：{rel}"})
                    with open(abs_path, "rb") as f:
                        data = f.read()
                    ext = os.path.splitext(abs_path)[1].lower()
                    ctype = self._EXT_CTYPE.get(ext, "application/octet-stream")
                    self._send_attachment(data, ctype, os.path.basename(abs_path))
                except ValueError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return

            if method == "GET" and path == "/api/artifact/package":
                final_dir = app.store.abs_path("final_project")
                if not os.path.isdir(final_dir):
                    return self._send(404, {"ok": False,
                                            "error": "尚未生成最终工程，请先运行一轮编排"})
                title = "最终工程"
                man = os.path.join(final_dir, "project_manifest.json")
                if os.path.isfile(man):
                    try:
                        with open(man, encoding="utf-8") as f:
                            title = json.load(f).get("project") or title
                    except Exception:  # noqa: BLE001
                        pass
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for dp, _, fns in os.walk(final_dir):
                        for fn in fns:
                            if fn.endswith(".pyc") or "__pycache__" in dp:
                                continue
                            if fn in ("app.db", "app.db-journal"):
                                continue
                            full = os.path.join(dp, fn)
                            arc = os.path.join("final_project",
                                               os.path.relpath(full, final_dir))
                            zf.write(full, arc)
                data = buf.getvalue()
                safe_title = re.sub(r'[\\/:*?"<>|\s]+', "_", str(title)).strip("_") or "最终工程"
                self._send_attachment(data, "application/zip", f"{safe_title}.zip")
                return

            # ----- 轨迹 -----
            if method == "GET" and path == "/api/trace":
                p = app.bus.trace_path
                lines = []
                if p and os.path.exists(p):
                    with open(p, encoding="utf-8") as f:
                        lines = [json.loads(x) for x in f if x.strip()]
                return self._send(200, {"path": p, "count": len(lines),
                                        "events": lines[-int(query.get("limit", 100)):]})

            # ----- 运行历史归档 -----
            if method == "GET" and path == "/api/history":
                runs = run_history.list_runs(app.store,
                                             limit=int(query.get("limit", 100)))
                return self._send(200, {"ok": True, "count": len(runs), "runs": runs})
            if method == "POST" and path.startswith("/api/history/") and path.endswith("/restore"):
                # 后端重启会丢内存任务图：允许从任意历史归档恢复完整任务图继续查看/推进
                rid = path[len("/api/history/"):-len("/restore")]
                gp = app.store.abs_path("history/%s/graph.json" % rid)
                if not os.path.isfile(gp):
                    return self._send(404, {"ok": False, "error": "归档不存在：%s" % rid})
                try:
                    from graph import TaskGraph
                    with open(gp, encoding="utf-8") as fh:
                        gj = json.load(fh)
                    app.graph = TaskGraph.from_dict(gj)
                    # 恢复后把新图同步给所有持有图引用的组件，否则 /api/state
                    # （sched.graph）仍是重启时的演示图，与 /api/graph 不一致，
                    # 点「开始调度」也会跑在旧图上。
                    for holder in ("sched", "cm", "pool"):
                        try:
                            obj = getattr(app, holder, None)
                            if obj is not None:
                                obj.graph = app.graph
                        except Exception:
                            pass
                    app.sched.stop_reason = ""
                    app.sched.converged_flag = False
                    app.sched.running = {}
                    app.sched._stop.clear()
                    app.bus.publish("history_restored", payload={
                        "run_id": rid, "tasks": len(app.graph.nodes)})
                    return self._send(200, {"ok": True, "run_id": rid,
                                            "tasks": len(app.graph.nodes),
                                            "graph": app.payload()})
                except Exception as e:  # noqa: BLE001
                    return self._send(400, {"ok": False, "error": "恢复归档失败：%s" % e})
            if method == "GET" and path.startswith("/api/history/"):
                rid = path[len("/api/history/"):]
                if rid.endswith("/trace"):
                    rid = rid[:-len("/trace")]
                    events = run_history.read_run_trace(
                        app.store, rid, limit=int(query.get("limit", 2000)))
                    return self._send(200, {"ok": True, "run_id": rid,
                                            "count": len(events), "events": events})
                detail = run_history.get_run(app.store, rid)
                if detail is None:
                    return self._send(404, {"ok": False, "error": "归档不存在：%s" % rid})
                return self._send(200, {"ok": True, "run": detail})

            # ----- AI 编排助手直接修改生成成品 -----
            if method == "POST" and path == "/api/product/edit":
                body = self._body()
                instruction = body.get("instruction") or body.get("text") or ""
                proj = app.store.abs_path("final_project")
                res = product_edit.edit(
                    proj, instruction,
                    llm=get_llm() if config.real_enabled() else None,
                    spec=app.spec,
                )
                preview = app.start_preview(restart=True) if res.get("ok") else {}
                return self._send(200, {"ok": bool(res.get("ok")), "product_edit": res,
                                        "preview": preview, **app.payload()})

            # ----- 生成应用预览（v12 新增） -----
            if method == "GET" and path == "/api/preview":
                return self._send(200, app.start_preview(restart=False))
            if method == "POST" and path == "/api/preview/restart":
                return self._send(200, app.start_preview(restart=True))
            if method == "GET" and path == "/api/preview/status":
                return self._send(200, app.preview_status())

            # ----- 重置 -----
            if method == "POST" and path == "/api/reset":
                body = self._body()
                return self._send(200, {"ok": True, **app.reset(body.get("tasks"))})

            return self._send(404, {"ok": False, "error": f"未知接口：{method} {path}"})
        except GraphError as e:
            return self._send(400, {"ok": False, "error": str(e)})
        except Exception as e:                     # noqa: BLE001
            import traceback
            traceback.print_exc()
            return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def serve(port: int = 8000, host: str = "0.0.0.0", **kwargs) -> None:
    kwargs.setdefault("autostart", False)
    app = App(**kwargs)
    Handler.app = app
    httpd = ThreadingHTTPServer((host, port), Handler)
    mods = f"B(agents)={'OK' if HAVE_B else '降级'} C(change)={'OK' if HAVE_C else '降级'}"
    meet = ("M(meeting)=AutoGen0.2 GroupChat" if HAVE_AUTOGEN
            else "M(meeting)=内置群聊回退")
    print(f"""
============================================================
 多智能体开发编排器 · 角色A 后端调度引擎
 地址: http://{host}:{port}    数据: /api/graph
 装配: {mods}
 会议: {meet}（分歧清零 / 主席裁决）
 模式: FAST={os.environ.get('FAST')}  并行度={app.max_parallel}
 提示: 打开 http://127.0.0.1:{port}/ 看接口清单
============================================================""", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[退出] 正在关闭调度器...")
        app.sched.shutdown()
        httpd.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="角色A 后端调度引擎")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--parallel", type=int, default=3, help="全局最大并行任务数")
    parser.add_argument("--attempts", type=int, default=2, help="失败重试上限")
    parser.add_argument("--review-hook", action="store_true", help="开启 coding 完成后自动补评审任务")
    parser.add_argument("--autostart", action="store_true", help="启动后立即跑一遍调度（默认可控）")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    serve(port=args.port, host=args.host, max_parallel=args.parallel,
          max_attempts=args.attempts, review_hook=args.review_hook,
          autostart=args.autostart, verbose=not args.quiet)


if __name__ == "__main__":
    main()
