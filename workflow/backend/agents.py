
"""
agents.py (完善版) — AgentPool + 5个MockAgent
B 负责核心文件：注册中心 + MockAgent 实现 + 状态流转 + 失败重试 + 事件回调(对接F)
依赖：llm.py
"""
import os
import re
import json
import time
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from typing import Optional, Callable, List, Dict, Any
from enum import Enum

import config
from llm import LLMBase, get_llm, call_stats
import audit as audit_mod
import benchmark_model
from artifacts import get_store, check_python_code
import codegen
import generic_codegen
import engineering_practices
import se_stages
import test_runner
import self_heal
import verdict


def _tag_issues(issues):
    """给每条 issue 打上判据分级，台账/审计/manifest 均可直接统计。"""
    for i in (issues or []):
        if isinstance(i, dict) and "verdict_class" not in i:
            i["verdict_class"] = verdict.classify_issue(i)
    return issues


def _code_excerpt_for_judge(max_files: int = 3, max_chars: int = 1100) -> str:
    """给第三方裁判模型看的代码片段：取生成工程里几个 feature 模块（截断）。"""
    import glob as _glob
    try:
        root = get_store().abs_path("final_project")
    except Exception:  # noqa: BLE001
        return ""
    files = sorted(_glob.glob(os.path.join(root, "app", "features", "*.py")))[:max_files]
    out = []
    for p in files:
        try:
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
        except Exception:  # noqa: BLE001
            continue
        out.append("### %s\n%s" % (os.path.relpath(p, root).replace("\\", "/"), text[:max_chars]))
    return "\n\n".join(out)

# 演示开关：设环境变量 FAST=1 时几乎无延迟，方便快速跑通/录屏
FAST = os.environ.get("FAST") == "1"


# ===================== 数据结构（与共享契约对齐） =====================
class TaskStatus(str, Enum):
    PENDING = "pending"; READY = "ready"; CLAIMED = "claimed"; RUNNING = "running"
    REVIEW = "review"; DONE = "done"; FAILED = "failed"; CANCELLED = "cancelled"


@dataclass
class TaskNode:
    """任务节点 —— 结构由 A 定义维护，B 只读写 status / artifact / attempts。"""
    id: str = ""
    name: str = ""
    type: str = ""            # architect / coding / review / test / doc
    phase: str = ""
    deps: list = field(default_factory=list)
    assignee_type: str = ""
    status: str = "pending"
    priority: str = "P1"
    artifact: str = ""
    dod: str = ""
    attempts: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TaskNode":
        """对接 A：A 多半用 JSON/dict 传任务，这里反序列化成 dataclass。"""
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class ExecutionResult:
    task_id: str
    agent_id: str
    status: str          # done / failed
    artifact: str
    conclusion: str
    duration_sec: float
    attempts: int
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)   # 对接 A/F：返回前转 dict，便于 JSON 序列化上链路


# ===================== Agent 基类 =====================
class AgentBase(ABC):
    def __init__(self, agent_id, agent_type, capabilities, max_concurrency=1):
        self.agent_id, self.agent_type = agent_id, agent_type
        self.capabilities, self.max_concurrency = capabilities, max_concurrency
        self.running_tasks: list[str] = []
        self.llm: Optional[LLMBase] = None
        self.fail_rate: float = 0.0          # 演示失败/重试路径时临时调高
        self.on_event: Optional[Callable[[str, dict], None]] = None  # 埋点：对接 F 展示执行过程
        self.pool: Optional["AgentPool"] = None   # 回注所属池，便于访问图/产物仓库
        self.store = get_store()

    @property
    def is_available(self) -> bool:
        return len(self.running_tasks) < self.max_concurrency

    def can_handle(self, task_type: str) -> bool:
        return task_type in self.capabilities

    def _emit(self, event: str, payload: dict):
        if self.on_event:
            self.on_event(event, payload)

    @abstractmethod
    def claim(self, task: TaskNode) -> bool: ...

    @abstractmethod
    def execute(self, task: TaskNode) -> ExecutionResult: ...


# ===================== 5个 MockAgent =====================
class MockAgentBase(AgentBase):
    delay_range = (1.0, 2.0)
    response_text = "任务已完成。"

    def claim(self, task: TaskNode) -> bool:
        if not self.can_handle(task.type) or not self.is_available:
            return False
        self.running_tasks.append(task.id)
        task.status = TaskStatus.CLAIMED.value
        self._emit("claimed", {"task_id": task.id, "agent_id": self.agent_id})
        return True

    def execute(self, task: TaskNode) -> ExecutionResult:
        task.status = TaskStatus.RUNNING.value
        self._emit("running", {"task_id": task.id, "agent_id": self.agent_id})
        audit_mod.LEDGER.status(task.id, "running", "%s 开始执行" % self.agent_id)
        delay = 0.05 if FAST else random.uniform(*self.delay_range)
        start = time.time()
        failed = random.random() < self.fail_rate
        before_stats = call_stats()
        try:
            time.sleep(delay)
            if failed:
                # 失败路径：不清产出，attempts+1，交回 A 决定重试
                task.status = TaskStatus.FAILED.value
                task.attempts += 1
                self._emit("failed", {"task_id": task.id, "agent_id": self.agent_id})
                audit_mod.LEDGER.record(
                    task.id, task_name=task.name, agent_id=self.agent_id,
                    agent_type=self.agent_type or task.type,
                    model_version=self._model_version(),
                    input_summary=self._input_summary(task),
                    output_summary="随机失败注入，等待重试",
                    failures=["随机失败注入（演示用）"],
                    duration_ms=int((time.time() - start) * 1000),
                    tool_calls=[], llm_used=False)
                audit_mod.LEDGER.status(task.id, "failed", "执行失败，等待重试")
                return ExecutionResult(task.id, self.agent_id, "failed", "",
                                       f"[{self.agent_type}] 执行失败，等待重试",
                                       round(time.time() - start, 2), task.attempts)
            # ---- 真实执行：codegen / test_runner / env / review / 旧 Mock ----
            saved, summary, issues, meta, detail = self._execute_real(task)
            _tag_issues(issues)
            blockers = [i for i in issues if i.get("level") == "blocker"]
            if self.agent_type in ("review", "test"):
                # 评审/测试：问题即产出，不能因 blocker 判失败卡死任务图。
                # 但运行时真缺陷（测试失败/编译错误/契约违背）不再被无声豁免：
                # 发事件并写入 detail，交给下游自修复与台账追踪。
                ok = bool(detail.get("ok", True))
                rb = verdict.runtime_blockers(issues)
                if rb:
                    self._emit("runtime_blocker_detected", {
                        "task_id": task.id, "agent_id": self.agent_id,
                        "count": len(rb),
                        "evidence": [str(i.get("text") or "")[:200] for i in rb[:5]]})
                    detail = dict(detail or {})
                    detail["verdict"] = verdict.llm_verdict(issues)
                    meta = dict(meta or {})
                    meta["verdict"] = detail["verdict"]
            else:
                ok = bool(detail.get("ok", True)) and not blockers
            task.status = TaskStatus.DONE.value if ok else TaskStatus.FAILED.value
            task.artifact = summary
            task.artifact_path = saved.get("rel", "")
            task.artifact_meta = meta
            task.issues = issues
            task.attempts += 1
            self._audit_after_execute(task, saved, summary, issues, meta, detail,
                                      start, before_stats, ok)
            if ok:
                self._emit("done", {"task_id": task.id, "agent_id": self.agent_id,
                                    "artifact": saved.get("rel", ""),
                                    "issues": len(issues)})
            else:
                self._emit("failed", {"task_id": task.id, "agent_id": self.agent_id,
                                      "artifact": saved.get("rel", ""),
                                      "issues": len(issues)})
            return ExecutionResult(
                task.id, self.agent_id, "done" if ok else "failed", summary,
                f"[{self.agent_type}] {task.name} " + ("执行完成" if ok else "执行失败")
                + (f"；问题 {len(issues)} 条" if issues else ""),
                round(time.time() - start, 2), task.attempts, detail=detail)
        finally:
            # 关键健壮性：无论成功/异常，都释放并发槽位，防止 Agent 永久占满
            if task.id in self.running_tasks:
                self.running_tasks.remove(task.id)

    # ---------------- 可观测性：节点审计记录 ----------------
    def _model_version(self) -> str:
        llm = getattr(self, "llm", None)
        if llm is None or llm.__class__.__name__ == "MockLLM":
            return "mock/rule"
        model = getattr(llm, "model", "") or config.model()
        transport = getattr(llm, "transport", "") or ""
        return "%s%s" % (model, ("·" + transport) if transport else "")

    @staticmethod
    def _input_summary(task: TaskNode) -> str:
        parts = []
        if getattr(task, "name", ""):
            parts.append(str(task.name))
        if getattr(task, "dod", ""):
            parts.append("判据：" + str(task.dod)[:120])
        if getattr(task, "description", ""):
            parts.append(str(task.description)[:160])
        deps = getattr(task, "deps", None) or []
        if deps:
            parts.append("依赖：" + ",".join(map(str, deps[:8])))
        return "；".join(parts)[:300] or "（无输入描述）"

    def _audit_after_execute(self, task, saved, summary, issues, meta, detail,
                             start, before_stats, ok) -> None:
        try:
            after = call_stats()
            d_prompt = max(0, int(after.get("tokens_prompt", 0)) - int(before_stats.get("tokens_prompt", 0)))
            d_comp = max(0, int(after.get("tokens_completion", 0)) - int(before_stats.get("tokens_completion", 0)))
            d_cost = round(max(0.0, float(after.get("cost_cny", 0.0)) - float(before_stats.get("cost_cny", 0.0))), 6)
            llm_used = bool((meta or {}).get("llm_used")) or (d_prompt + d_comp) > 0
            tool_calls = self._tool_calls_from(task, detail)
            failures = [("%s：%s" % (i.get("level", "warn"), i.get("text", "")))[:200]
                        for i in (issues or [])][:8]
            rec = audit_mod.LEDGER.record(
                task.id, task_name=task.name, agent_id=self.agent_id,
                agent_type=self.agent_type or task.type,
                model_version=self._model_version() if llm_used else "deterministic/rule",
                llm_mode=config.llm_mode() if llm_used else "rule",
                llm_used=llm_used,
                input_summary=self._input_summary(task),
                output_summary=str(summary or "")[:260],
                tokens={"prompt": d_prompt, "completion": d_comp, "total": d_prompt + d_comp},
                duration_ms=int((time.time() - start) * 1000),
                cost={"cny": d_cost, "pricing": "reference" if d_cost else "none",
                      "note": "按参考单价估算，实际以账单为准"},
                tool_calls=tool_calls,
                failures=failures,
            )
            rel = (saved or {}).get("rel", "") or ""
            if rel:
                root = getattr(self.store, "root", "") if getattr(self, "store", None) else ""
                audit_mod.LEDGER.artifact(task.id, rel, version="v%d" % max(1, int(task.attempts or 1)),
                                          root=root)
            audit_mod.LEDGER.status(task.id, "done" if ok else "failed",
                                    "输出：%s" % str(summary or "")[:120])
            return rec
        except Exception:  # noqa: BLE001 - 审计失败不影响主流程
            return None

    def _tool_calls_from(self, task: TaskNode, detail: Dict[str, Any]) -> List[Dict[str, Any]]:
        calls: List[Dict[str, Any]] = []
        kind = (getattr(task, "meta", {}) or {}).get("codegen")
        if self.agent_type == "coding":
            calls.append({"tool": "codegen:%s" % (kind or "template"),
                          "status": "ok" if (detail or {}).get("ok", True) else "failed",
                          "detail": "生成文件 %d 个" % len((detail or {}).get("files") or [])})
        elif self.agent_type == "test":
            tr = (task.meta or {}).get("test_result") or {}
            calls.append({"tool": "unittest(subprocess)",
                          "status": "ok" if tr.get("ok") else "failed",
                          "detail": "通过 %s/%s，日志 %s" % (tr.get("passed", 0), tr.get("total", 0),
                                                         tr.get("log_path", ""))})
            if (task.meta or {}).get("benchmark_result"):
                br = task.meta["benchmark_result"]
                calls.append({"tool": "benchmark_model",
                              "status": "ok" if br.get("ok") else "failed",
                              "detail": br.get("message") or br.get("error") or ""})
        elif self.agent_type == "review":
            calls.append({"tool": "static_review+llm" if (detail or {}).get("llm_used") else "static_review",
                          "status": "ok" if (detail or {}).get("ok", True) else "failed",
                          "detail": "问题 %d 条" % len(getattr(task, "issues", []) or [])})
        else:
            calls.append({"tool": "%s_agent" % self.agent_type, "status": "ok",
                          "detail": str((detail or {}).get("kind") or "")})
        return calls

    # ---------------- 真实执行分支 ----------------
    def _root(self) -> str:
        root = getattr(self.pool, "workspace", "") if self.pool else ""
        return root or (self.store or get_store()).abs_path("final_project")

    def _spec(self) -> Dict[str, Any]:
        spec = getattr(self.pool, "spec", None) if self.pool else None
        return spec or {}

    def _save_report(self, task: TaskNode, text: str, ext: str = "md"):
        return (self.store or get_store()).save_task(
            task.id, task.name, text, ext, extra_meta={"executor": self.agent_type})

    def _execute_real(self, task: TaskNode):
        meta = getattr(task, "meta", {}) or {}
        if self.agent_type == "coding" and meta.get("codegen"):
            return self._run_codegen(task)
        if self.agent_type == "test" and meta.get("check") == "env":
            return self._run_env(task)
        if self.agent_type == "test":
            # 修复：此前只有建图时写了 meta["test_scope"] 才真跑测试，
            # 内置演示图 / 手工加的任务没有该字段 → 静默走占位报告、test_result 为空。
            # 现在 test 类型任务一律真跑测试，scope 缺省为 all（由 _run_tests 兜底）。
            return self._run_tests(task)
        if self.agent_type == "review" and meta.get("code_review"):
            return self._run_code_review(task)
        if self.agent_type == "architect" and meta.get("design_spec"):
            return self._run_design(task)
        # ---- 软件工程环节（课程第 2/6/9 讲）：真实执行，产出报告+结构化数据 ----
        if meta.get("se_stage") == "estimate":
            return self._run_se_stage(task, "estimate")
        if meta.get("se_stage") == "risk":
            return self._run_se_stage(task, "risk")
        if meta.get("se_stage") == "metrics":
            return self._run_se_stage(task, "metrics")
        if self.agent_type == "doc" and meta.get("codegen") in ("docs", "generic_docs"):
            return self._run_docs(task)
        saved, summary, issues, m = self._produce(task)
        _tag_issues(issues)
        blockers = [i for i in issues if i.get("level") == "blocker"]
        # 评审/测试节点的职责就是「发现问题并如实报告」——发现 blocker 是正常产出，
        # 问题写入台账即可，节点本身应判 done，否则真评审一发现缺陷就把图卡死在
        # failed → 下游全部「无法推进」。只有执行类节点（coding 等）的 blocker
        # 才代表本次生成失败，需要重试/打回。
        if self.agent_type in ("review", "test"):
            ok = True
            rb = verdict.runtime_blockers(issues)
            if rb:
                self._emit("runtime_blocker_detected", {
                    "task_id": task.id, "agent_id": self.agent_id,
                    "count": len(rb),
                    "evidence": [str(i.get("text") or "")[:200] for i in rb[:5]]})
                m = dict(m or {})
                m["verdict"] = verdict.llm_verdict(issues)
        else:
            ok = not blockers
        return saved, summary, issues, m, {"ok": ok}

    @staticmethod
    def _verify_static_and_tests(root: str, scope: str = "all") -> Dict[str, Any]:
        """编码节点的自修复复验：静态检查无 blocker + 若有用例则 unittest 全绿。"""
        issues = []
        review = codegen.review_code(root)
        for i in (review.get("issues") or []):
            if i.get("level") == "blocker":
                issues.append({"test": "静态检查", "node": "", "trace": str(i.get("text") or "")})
        tr = test_runner.run_tests(root, scope)
        if tr.get("failed"):
            issues += [{"test": f.get("test", ""), "node": f.get("node", ""),
                        "trace": str(f.get("trace") or "")[:1200]}
                       for f in (tr.get("failures") or [])]
        ok = (not issues) and bool(tr.get("ok"))
        return {"ok": ok, "total": tr.get("total", 0) + len(issues),
                "passed": tr.get("passed", 0), "failed": len(issues),
                "failures": issues, "stdout": tr.get("stdout", ""),
                "stderr": tr.get("stderr", "")}

    def _run_codegen(self, task: TaskNode):
        root = self._root()
        spec = self._spec()
        kind = (getattr(task, "meta", {}) or {}).get("codegen")
        if kind in ("generic_scaffold", "generic_feature"):
            result = generic_codegen.run_task(root, spec, task, self.llm)
        else:
            result = codegen.run_task(root, spec, task, self.llm)
        files = result.get("files") or []
        issues = [i for i in (result.get("issues") or [])
                  if i.get("level") in ("blocker", "warn")
                  and not str(i.get("file", "")).endswith("__init__.py")]
        if kind == "generic_scaffold":
            # server.py 是框架内部，本来就该用底层 db API；该限制只针对 feature 模块。
            issues = [i for i in issues
                      if not (str(i.get("file", "")).startswith("app/server.py")
                              and "feature 模块禁止使用" in str(i.get("text", "")))]
        # 静态检查有 blocker：把报错回传 AI 直接改源码，复验通过才继续
        if config.real_enabled() and any(i.get("level") == "blocker" for i in issues):
            self._emit("codegen_blocked_before_heal", {
                "task_id": task.id, "agent_id": self.agent_id,
                "issues": [str(i.get("text"))[:300] for i in issues[:5]]})
            healed = self_heal.heal(
                root, spec, issues=issues, tag="C-%s" % task.id,
                on_event=self._emit, verify_fn=self._verify_static_and_tests)
            task.meta["self_heal"] = healed
            if healed.get("ok"):
                issues = []
                result = dict(result)
                result["ok"] = True
                result["llm_used"] = True
        first = files[0] if files else ""
        report = "# %s\n\n- 执行器：%s\n- LLM 使用：%s\n- 生成文件：\n" % (
            task.name, result.get("kind", "codegen"),
            "是" if result.get("llm_used") else "否")
        report += "\n".join("- `%s`" % x for x in files) + "\n"
        if result.get("llm_log"):
            report += "\n## LLM 输出摘要\n```\n%s\n```\n" % result["llm_log"][-3000:]
        if issues:
            report += "\n## 静态检查问题\n" + "\n".join(
                "- [%s] %s %s" % (i.get("level"), i.get("file", ""), i.get("text", ""))
                for i in issues) + "\n"
        saved = self._save_report(task, report, "md")
        # 让详情面板直接打开真实代码文件（相对 artifacts 根）
        if first:
            saved["rel"] = "final_project/" + first
        meta = {"kind": result.get("kind"), "files": files, "lines": len(files),
                "llm_used": bool(result.get("llm_used"))}
        task.meta["generated_files"] = files
        task.meta["llm_used"] = bool(result.get("llm_used"))
        for issue in issues:
            self.store.record_issue({"task_id": task.id, "agent": self.agent_id,
                                     "stage": "coding", **issue})
        summary = "生成 %d 个文件：%s" % (len(files), "、".join(os.path.basename(f) for f in files[:4]))
        return saved, summary, issues, meta, {"ok": bool(result.get("ok")), "files": files}

    def _run_design(self, task: TaskNode):
        root = self._root()
        spec = self._spec()
        result = codegen.write_architecture(root, spec)
        files = result.get("files") or []
        saved = self._save_report(task, "# 设计规格确认\n\n" + "\n".join(
            "- `%s`" % x for x in files), "md")
        task.meta["generated_files"] = files
        return saved, "设计规格：%d 个文件" % len(files), [], {
            "kind": "design", "files": files}, {"ok": True, "files": files}

    def _run_se_stage(self, task: TaskNode, stage: str):
        """执行软件工程环节（第2讲度量 / 第6讲估算 / 第9讲风险）。

        真实计算 → 报告落盘 → 结构化数据写入 task.meta，
        由 view.py 透传前端详情面板展示。
        """
        root = self._root()
        spec = self._spec()
        if stage == "estimate":
            # 估算读取度量阶段的真实 LOC（若已跑过），否则按 spec 规模粗估
            loc = 0
            metrics_path = os.path.join(root, "records", "psp_metrics.json")
            if os.path.isfile(metrics_path):
                try:
                    import json
                    loc = json.load(open(metrics_path, encoding="utf-8")).get("totals", {}).get("loc", 0)
                except (OSError, ValueError):
                    loc = 0
            report, data = se_stages.run_estimate(spec, loc=loc)
            summary = "PERT %.1f±%.1f 人日 · 关键路径 %s · 成本¥%.0f" % (
                data["pert_total_days"], data["pert_std_dev"],
                "→".join(data["cpm_critical_path"]), data["estimated_cost"])
        elif stage == "risk":
            report, data = se_stages.run_risk(spec)
            summary = "识别 %d 条风险（高 %d 条）· 首要：%s" % (
                data["count"], data["high_count"], data["top_risk"])
        else:  # metrics
            report, data = se_stages.run_metrics(root, spec)
            summary = "LOC %d · %d 函数 · %d 用例 · 注释率 %.1f%%" % (
                data["loc"], data["functions"], data["test_cases"],
                data["comment_ratio"] * 100)

        saved = self._save_report(task, report, "md")
        task.meta["se_stage"] = stage
        task.meta["se_data"] = data
        meta = {"kind": "se_stage", "se_stage": stage, **{
            k: v for k, v in data.items()
            if k in ("pert_total_days", "pert_std_dev", "estimated_cost",
                     "cpm_critical_path", "count", "high_count", "top_risk",
                     "loc", "functions", "test_cases", "comment_ratio")
        }}
        return saved, summary, [], meta, {"ok": True, "se_stage": stage, "data": data}

    def _run_docs(self, task: TaskNode):
        root = self._root()
        spec = self._spec()
        if spec.get("mode") == "generic":
            result = generic_codegen.write_docs(root, spec)
        else:
            result = codegen.write_docs(root, spec)
        files = result.get("files") or []
        # 软件工程 10 讲工程实践：度量/质量门禁/代码审查/估算/PERT/风险/CI + 10 份文档
        practice = engineering_practices.build(root, spec)
        practice_files = practice.get("files") or []
        files = files + practice_files
        meta = {"kind": "docs", "files": files,
                "engineering_practices": {
                    "count": practice.get("count", 0),
                    "lectures": practice.get("lectures", 0),
                    "coverage": practice.get("coverage", []),
                    "alignment": practice.get("alignment", {}),
                }}
        saved = self._save_report(task, "# 交付文档\n\n" + "\n".join(
            "- `%s`" % x for x in files) + "\n\n## 软件工程 10 讲实践落地\n\n"
            + "本工程已落地 %d 讲、%d 个实践文件（度量/门禁/审查/估算/风险/CI + 文档）。\n"
            % (practice.get("lectures", 0), practice.get("count", 0)), "md")
        task.meta["generated_files"] = files
        task.meta["engineering_practices"] = meta["engineering_practices"]
        return saved, "文档：%d 个文件（含 10 讲实践 %d 个）" % (
            len(files), len(practice_files)), [], meta, {"ok": True, "files": files}

    def _run_env(self, task: TaskNode):
        root = self._root()
        result = codegen.env_check(root)
        text = "# 环境与基线检查\n\n" + "\n".join(
            "- [%s] %s：%s" % ("OK" if c["ok"] else "FAIL", c["name"], c["detail"])
            for c in result.get("checks", []))
        saved = self._save_report(task, text, "md")
        task.meta["env_result"] = result
        for issue in result.get("issues", []):
            self.store.record_issue({"task_id": task.id, "agent": self.agent_id,
                                     "stage": "env", **issue})
        return saved, "环境检查：%d 项，问题 %d 条" % (
            len(result.get("checks", [])), len(result.get("issues", []))), \
            result.get("issues", []), {"checks": result.get("checks")}, \
            {"ok": bool(result.get("ok")), "env_result": result}

    def _run_tests(self, task: TaskNode):
        root = self._root()
        # 精简测试流程：通过/失败由真实 unittest 与 Benchmark 裁判判定，
        # 不再另起一次主观 LLM 测试分析；保留字段以兼容报告元数据。
        llm_text, llm_used = "", False
        scope = (task.meta or {}).get("test_scope", "all")
        run_id = (task.meta or {}).get("run_id") or time.strftime("%Y%m%d-%H%M%S")
        log_dir = os.path.join(self.store.root, "runs", run_id, "logs")
        # 测试节点能力增强：跑前先收集用例清单，报告里展示「将执行哪些用例」
        collected: Dict[str, Any] = {"ok": False, "count": 0, "cases": []}
        try:
            collected = test_runner.collect_cases(root, scope)
        except Exception:
            pass
        result = test_runner.run_tests(root, scope, log_dir=log_dir)
        # ---- 失败即回传 AI：把真实报错喂给模型改源码，复测通过才放行 ----
        if result.get("failed"):
            self._emit("test_failed_before_heal", {
                "task_id": task.id, "agent_id": self.agent_id,
                "failed": result.get("failed", 0), "total": result.get("total", 0),
                "failures": (result.get("failures") or [])[:5],
            })
            healed = self_heal.heal(
                root, self._spec(), failures=result.get("failures"),
                stdout=result.get("stdout", ""), stderr=result.get("stderr", ""),
                scope=scope, log_dir=log_dir, tag="T-%s" % task.id,
                on_event=self._emit)
            task.meta["self_heal"] = healed
            if healed.get("ok"):
                result = healed.get("verify_result") or result
                self._emit("test_healed", {"task_id": task.id, "agent_id": self.agent_id,
                                           "rounds": healed.get("rounds", 0),
                                           "passed": result.get("passed", 0),
                                           "total": result.get("total", 0)})
        task.meta["test_result"] = result
        task.meta["collected_cases"] = collected.get("cases", [])
        lines = ["# %s · 测试报告" % task.name, "",
                 "- 范围：`%s`" % scope,
                 "- 结果：%s" % ("通过" if result.get("ok") else "失败"),
                 "- 收集到用例：%d 个" % collected.get("count", 0),
                 "- 执行：%d 个，通过 %d，失败 %d" % (
                     result.get("total", 0), result.get("passed", 0), result.get("failed", 0)),
                 "- 日志：`%s`" % result.get("log_path", ""), ""]
        cases = result.get("cases") or []
        if cases:
            # 对齐交付资料《08-测试.md》的测试计划分层与测试矩阵
            try:
                from test_runner import TEST_LAYERS
            except Exception:  # noqa: BLE001
                TEST_LAYERS = ("单元测试", "集成测试", "冒烟/BVT", "负向/异常", "验收测试", "非功能测试", "回归测试")
            layer_stat = {k: [0, 0] for k in TEST_LAYERS}
            for c in cases:
                lay = c.get("layer") or test_runner.layer_of(c.get("module", ""))
                if lay not in layer_stat:
                    layer_stat[lay] = [0, 0]
                layer_stat[lay][1] += 1
                if c.get("status") == "passed":
                    layer_stat[lay][0] += 1
            lines += ["## 测试计划分层（对齐第 8 讲《08-测试.md》）", "",
                      "| 层级 | 范围 | 用例数 | 通过 | 执行方式 |",
                      "| --- | --- | --- | --- | --- |"]
            scope_note = {
                "单元测试": "每个 feature 一个 tests/test_T_*.py",
                "集成测试": "HTTP 服务启动 + 核心链路",
                "冒烟/BVT": "前端资产、登录态、导航路由契约",
                "负向/异常": "空 payload / 缺必填字段 / 非法 id / 不存在记录",
                "验收测试": "逐条对照 DesignSpec 验收标准与业务规则",
                "非功能测试": "性能 P95 / 安全不泄漏 / 离线兼容性",
                "回归测试": "scope=all 全量重跑历史用例检查退化",
            }
            for lay in TEST_LAYERS:
                p, t = layer_stat.get(lay, [0, 0])
                if t:
                    lines.append("| %s | %s | %d | %d | 子进程真跑 unittest |" %
                                 (lay, scope_note.get(lay, "—"), t, p))
            lines += ["", "## 用例明细", "",
                      "| 用例 | 层级 | 模块 | 归属节点 | 结果 |",
                      "| --- | --- | --- | --- | --- |"]
            for c in cases[:80]:
                lines.append("| %s | %s | %s | %s | %s |" % (
                    c.get("name"), c.get("layer") or test_runner.layer_of(c.get("module", "")),
                    c.get("module"), c.get("node") or "—",
                    "通过" if c.get("status") == "passed" else c.get("status")))
            if len(cases) > 80:
                lines.append("| …（共 %d 个，仅显示前 80） | | | | |" % len(cases))
            lines += ["", "## 测试矩阵与缺陷闭环", "",
                      "- 黑盒：HTTP 接口输入输出（单元/集成/负向/验收用例）；"
                      "白盒：静态扫描与语法检查（`tools/code_review.py` / `tools/quality_gate.py`）。",
                      "- 负向与非功能清单：`tests/test_negative.py`、`tests/test_nonfunctional.py`；"
                      "组合维度见 `tools/pairwise.py` 与 `tools/test_matrix.py`。",
                      "- Bug 生命周期：报告症状 → 定级/分流（Sev1–Sev3）→ 修复根因 → 代码审查 → 回归验证 → 关闭。",
                      "- 错误分级路由：E0 环境 / E1 语法 / E2 断言 / E3 集成 / E4 运行时 / E5 设计 / E6 需求 / E7 交付；"
                      "真实 traceback 回传 AI 修到全绿才进入下一步。", ""]
        if result.get("failures"):
            lines += ["## 失败用例", ""]
            for f in result["failures"]:
                lines.append("### %s（节点 %s）" % (f.get("test"), f.get("node") or "未定位"))
                lines += ["```", (f.get("trace") or "")[:2000], "```", ""]
        # 验收口径透明化：用例是 AI/模板生成的，判定是子进程真跑的，不混淆
        lines += ["", "## 验收口径与用例来源", "",
                  "- 用例来源：AI / 模板按需求与 feature 生成，位于 `final_project/tests/test_*.py`；",
                  "- 判定方式：**子进程真实执行 `python -m unittest discover`**，通过/失败以真实退出码与用例结果为准，不是 AI 主观打分；",
                  "- 本次执行：%d 个用例，通过 %d、失败 %d，退出码 %s，耗时 %.2fs；" % (
                      result.get("total", 0), result.get("passed", 0), result.get("failed", 0),
                      result.get("returncode", 0), float(result.get("duration") or 0)),
                  "- 模型分析：下方「真实模型测试分析」只帮助解释失败原因，不替代真跑结果；",
                  "- 失败回退：在「调度图」选中本节点点「🤖 让 AI 修这个节点」，会给出具体回退到哪个节点及重跑闭包。", ""]
        if result.get("failed"):
            task.meta["rollback_hint"] = (
                "测试有 %d 条失败 → 回退到 %s（或模型建议的上游编码节点），"
                "用调度图「🤖 让 AI 修这个节点」执行逐节点修复" % (result.get("failed"), task.id))
        # 精简口径：不再额外调用一次「测试分析模型」，统一由下方 Benchmark 模型
        # 基于「代码 + 真实 unittest 结果 + 需求」做一次裁判复核，避免重复打分。
        llm_used = False

        # ---- Benchmark 模型检查点：执行到测试节点时提示并调用 Benchmark 模型 ----
        bench_status = benchmark_model.status()
        bench_result: Dict[str, Any] = {}
        if bench_status.get("awaiting_api"):
            bench_result = {
                "ok": False, "awaiting_api": True,
                "message": bench_status.get("checkpoint_message") or benchmark_model.CHECKPOINT_MESSAGE,
                "status": bench_status,
            }
            task.meta["benchmark_checkpoint"] = bench_status
            lines += ["", "## Benchmark 模型评测（等待 API）", "",
                      "> " + str(bench_result["message"]), "",
                      "- 当前状态：" + str(bench_status.get("reason") or "未配置"),
                      "- 已填主模型 API（llm_config.json）时 Benchmark 自动复用，无需重复填写；也可单独配置",
                      "- 需要创建并填写：`base_url`（OpenAI 兼容地址）、`api_key`、`model`",
                      "- 配置位置：`benchmark_config.json`，或界面「📊 测试 → Benchmark 模型」保存后热加载"]
            try:
                self._emit("benchmark_checkpoint", {
                    "task_id": task.id, "agent_id": self.agent_id,
                    "message": bench_result["message"],
                    "status": bench_status,
                })
            except Exception:  # noqa: BLE001
                pass
        else:
            # 已配置 Benchmark 模型：默认按「第三方裁判（LLM-as-Judge）」把本次生成的代码 +
            # 真实测试结果交给它按评分标准打分；config.mode=sut 时退回「缺陷题答题」评测。
            try:
                mode = str((config.benchmark_config() or {}).get("mode") or "judge").lower()
                if mode == "sut":
                    import bench_service
                    sample = (bench_service._cases() or [])[:2]
                    bench_result = benchmark_model.evaluate_cases(sample)
                else:
                    excerpt = _code_excerpt_for_judge()
                    bench_result = benchmark_model.judge_submission(
                        test_result=result, code_excerpt=excerpt,
                        requirement=task.name + "；" + (task.dod or ""))
            except Exception as e:  # noqa: BLE001
                bench_result = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
            task.meta["benchmark_result"] = bench_result
            lines += ["", "## Benchmark 模型评分（第三方裁判 · LLM-as-Judge）", "",
                      "- 模型：`%s`" % bench_status.get("model", ""),
                      "- 输入：本次生成的 feature 代码 + 真实 unittest 结果（通过 %s/%s）" % (
                          result.get("passed", 0), result.get("total", 0)),
                      "- 结果：%s" % ("已评分" if bench_result.get("ok") else "失败"),
                      "- 耗时：%sms" % bench_result.get("elapsed_ms", 0)]
            if bench_result.get("ok"):
                lines += ["- 裁判总分：**%s / 100**" % bench_result.get("total"),
                          "- 评语：%s" % (bench_result.get("comment") or "—")]
                for k, v in (bench_result.get("scores") or {}).items():
                    lines.append("- %s：%s" % (k, v))
                for b in (bench_result.get("blocking") or [])[:5]:
                    lines.append("- 阻塞问题：%s" % b)
                lines.append("- 口径：裁判分为主观复核，不覆盖确定性判分（unittest / AST 硬校验）")
            else:
                lines.append("- 错误：%s" % (bench_result.get("error") or "—"))
            for br in (bench_result.get("results") or []):
                lines.append("- %s %s：%s" % (br.get("id"), br.get("title", ""),
                                             "PASS" if br.get("passed") else "FAIL"))
        task.meta["benchmark_checked"] = True
        saved = self._save_report(task, "\n".join(lines), "md")
        issues = []
        for f in result.get("failures", []):
            issues.append({"level": "blocker", "text": "测试失败：%s" % f.get("test"),
                           "node": f.get("node"), "test": f.get("test")})
            self.store.record_issue({"task_id": task.id, "agent": self.agent_id,
                                     "stage": "test", "level": "blocker",
                                     "text": "测试失败：%s（%s）" % (f.get("test"), f.get("node"))})
        meta = {"test_result": result, "llm_used": llm_used,
                "llm_excerpt": (llm_text or "")[:400],
                "benchmark": bench_result,
                "benchmark_awaiting_api": bool(bench_result.get("awaiting_api"))}
        if llm_used:
            task.meta["llm_used"] = True
        return saved, "测试：%d/%d 通过" % (result.get("passed", 0), result.get("total", 0)), \
            issues, meta, {"ok": bool(result.get("ok")),
                           "status": "done" if result.get("ok") else "failed",
                           "test_result": result}

    def _run_code_review(self, task: TaskNode):
        root = self._root()
        result = codegen.review_code(root)
        lines = ["# 代码评审报告", "",
                 "- 结论：%s" % ("通过" if result.get("ok") else "存在问题"),
                 "- 测试文件：%s" % "、".join(result.get("test_files", [])),
                 "- TODO：%d" % result.get("todos", 0), ""]
        if result.get("issues"):
            lines += ["## 静态检查问题", ""]
            for i in result["issues"]:
                lines.append("- [%s] %s" % (i.get("level"), i.get("text")))
        llm_text, llm_used = "", False
        llm = getattr(self, "llm", None)
        if llm is not None:
            user = json.dumps({
                "project": self._spec().get("project") or {},
                "task": {"id": task.id, "name": task.name, "dod": getattr(task, "dod", "")},
                "static_review": result,
            }, ensure_ascii=False, indent=1)
            try:
                out = llm.generate_text(
                    user,
                    system="你是代码评审 Agent。依据静态检查事实与需求，给出具体可核验的问题与最小修复，"
                           "禁止套话。1—5 行，每行 [BLOCKER|ADVISORY] 文件#位置 证据 | 缺陷 | 最小修复；"
                           "三段都要写具体内容，禁止输出“缺陷 | 最小修复”占位符；"
                           "确无问题输出 APPROVE 并写出核验过的具体证据。",
                    max_tokens=900) or ""
                if len(out.strip()) >= 20:
                    llm_text, llm_used = out.strip(), True
            except Exception:  # noqa: BLE001
                pass
        if llm_text:
            lines += ["", "## 真实模型评审意见", "", llm_text]
        saved = self._save_report(task, "\n".join(lines), "md")
        for i in result.get("issues", []):
            self.store.record_issue({"task_id": task.id, "agent": self.agent_id,
                                     "stage": "review", **i})
        meta = {"review": result, "llm_used": llm_used,
                "llm_excerpt": llm_text[:400]}
        if llm_used:
            task.meta["llm_used"] = True
        prefix = "真实模型驱动代码评审" if llm_used else "代码评审"
        return saved, "%s：%d 个问题" % (prefix, len(result.get("issues", []))), \
            result.get("issues", []), meta, {"ok": bool(result.get("ok"))}

    # ---------------- 产物生成 / 校验 / 落盘 ----------------
    def _upstream_nodes(self, task: TaskNode) -> List[Any]:
        """经 pool 拿到上游依赖节点（review/test 要读上游产物做真实检查）。

        人工门禁节点（gate）本身没有代码产物；若它带 review_target，
        则顺着门禁追溯到被审批的真实产物，避免评审报告落到
        “上游尚未产出可检查的文件”这种空壳结论。
        """
        graph = getattr(self.pool, "graph", None) if self.pool else None
        if graph is None:
            return []
        out: List[Any] = []
        for dep in getattr(task, "deps", []) or []:
            node = graph.get_node(dep)
            if node is None:
                continue
            meta = getattr(node, "meta", {}) or {}
            target_id = meta.get("review_target")
            if not getattr(node, "artifact_path", "") and target_id:
                target = graph.get_node(target_id)
                if target is not None:
                    out.append(target)
                    continue
            out.append(node)
        return out

    def _produce(self, task: TaskNode):
        """返回 (saved_meta, artifact_summary, issues, meta)。"""
        store = self.store or get_store()
        bundle = (self.llm.build_artifact(task) if self.llm is not None
                  else {"ext": "md", "content": self.response_text})
        ext, content = bundle.get("ext", "md"), bundle.get("content", "")
        if self.agent_type == "review":
            # 不再沿用 MockLLM 的“review 记录模板”抬头，直接写真实评审依据。
            engine = "真实模型" if getattr(self, "llm", None) is not None else "规则引擎"
            content = ("# %s\n\n- 评审 Agent：%s\n- 依据：上游产物真实片段 + 静态检查 + %s\n"
                       % (task.name, self.agent_id, engine))
        issues: List[Dict[str, Any]] = []
        meta: Dict[str, Any] = {}

        if self.agent_type == "coding":
            check = check_python_code(content)
            meta = {k: check[k] for k in ("syntax_ok", "functions", "classes",
                                          "lines", "comment_lines", "code_lines")}
            issues = check["issues"]
            saved = store.save_task(task.id, task.name, content, ext, extra_meta=meta)
            meta["size"] = saved.get("size")
            summary = (f"代码 {saved.get('name')} · {meta.get('functions', 0)} 个函数 · "
                       f"{meta.get('lines', 0)} 行")
            if not check["ok"]:
                summary += " · 存在阻塞问题"
            for iss in issues:
                store.record_issue({"task_id": task.id, "agent": self.agent_id,
                                     "stage": "coding", **iss})

        elif self.agent_type in ("review", "test"):
            content, issues, meta = self._assess_upstream(task, content)
            saved = store.save_task(task.id, task.name, content, "md", extra_meta=meta)
            meta["size"] = saved.get("size")
            verb = "评审" if self.agent_type == "review" else "测试"
            prefix = "%s驱动%s" % ("真实模型" if meta.get("llm_used") else "规则", verb)
            summary = f"{prefix} {saved.get('name')} · 问题 {len(issues)} 条"
            if meta.get("llm_used"):
                task.meta["llm_used"] = True
                task.meta["llm_findings"] = meta.get("llm_findings", 0)
            for iss in issues:
                store.record_issue({"task_id": task.id, "agent": self.agent_id,
                                    "stage": self.agent_type, **iss})
        else:
            saved = store.save_task(task.id, task.name, content, ext, extra_meta=meta)
            meta.update({"size": saved.get("size"), "lines": saved.get("lines", 0)})
            summary = f"{saved.get('name')} · {saved.get('lines', 0)} 行"

        return saved, summary, issues, meta

    def _llm_review(self, task: TaskNode, rows: List[Dict[str, Any]],
                    issues: List[Dict[str, Any]],
                    checks: List[Dict[str, Any]]) -> tuple[str, List[Dict[str, Any]], bool]:
        """让真实模型基于上游证据给出具体评审意见，失败时静默降级为规则评审。"""
        llm = getattr(self, "llm", None)
        if llm is None:
            return "", [], False
        spec = self._spec()
        feature_brief = [{
            "label": f.get("label"), "key": f.get("key"),
            "business_rules": f.get("business_rules") or [],
            "acceptance": f.get("acceptance") or [],
            "review_notes": f.get("review_notes") or [],
            "actions": [a.get("path") for a in (f.get("actions") or [])],
        } for f in (spec.get("features") or [])]
        user = json.dumps({
            "project": spec.get("project") or {},
            "task": {"id": task.id, "name": task.name,
                     "dod": getattr(task, "dod", ""),
                     "description": getattr(task, "description", ""),
                     "meta": getattr(task, "meta", {}) or {}},
            "features": feature_brief,
            "upstream": rows,
            "static_checks": checks[:12],
            "deterministic_issues": issues[:8],
        }, ensure_ascii=False, indent=1)
        system = (
            "你是软件工程的评审 Agent。只依据给出的上游真实产物片段、静态检查和 SRS 需求评审，"
            "给出专业、具体、可核验的评审意见。禁止复述“发现N条问题”“无硬伤通过”“已修复闭环”等套话；"
            "必须引用具体文件/接口/字段名/需求编号或证据片段，并指出真实缺陷与最小修复。\n"
            "输出 1—5 行，每行严格按：\n"
            "[BLOCKER|ADVISORY] 文件#位置 证据 | 缺陷 | 最小修复\n"
            "三段都必须写具体文字，禁止输出“缺陷 | 最小修复”这类占位符，也不要在下一行补充说明。\n"
            "若确实没有实质问题，输出：APPROVE 具体理由（指出核验过的证据，不要只写通过）。"
        )
        try:
            text = llm.generate_text(user, system=system, max_tokens=900) or ""
        except Exception:  # noqa: BLE001
            return "", [], False
        text = text.strip()
        if len(text) < 20:
            return "", [], False
        return text, self._parse_llm_findings(text), True

    @staticmethod
    def _parse_llm_findings(text: str) -> List[Dict[str, Any]]:
        """解析 LLM 评审意见；兼容“占位符 + 下一行说明”的常见输出。"""
        out: List[Dict[str, Any]] = []
        lines = (text or "").splitlines()
        i = 0
        placeholder = {"缺陷", "最小修复", "问题描述", "修复建议"}
        while i < len(lines):
            s = lines[i].strip(" -*")
            i += 1
            if not s or s.upper().startswith("APPROVE") or s.startswith("##"):
                continue
            m = re.match(
                r"^\[(BLOCKER|ADVISORY|WARN)(?:\|(?:BLOCKER|ADVISORY|WARN))?\]"
                r"\s*(.*?)\s*\|\s*(.*?)\s*\|\s*(.+)$", s, re.I)
            if not m:
                continue
            level = "blocker" if m.group(1).upper() == "BLOCKER" else "warn"
            loc, defect, fix = m.group(2).strip(), m.group(3).strip(), m.group(4).strip()
            defect = re.sub(r"^缺陷[:：]\s*", "", defect)
            fix = re.sub(r"^最小修复[:：]\s*", "", fix)
            if defect in placeholder or fix in placeholder or not defect:
                # 模型把说明写在下一行：把“证据+缺陷+最小修复”从下一行拆回来。
                while i < len(lines) and not lines[i].strip():
                    i += 1
                if i < len(lines) and not lines[i].strip().startswith("["):
                    detail_line = lines[i].strip(" -*")
                    i += 1
                    parts = re.split(r"最小修复(?:是|：|:)?\s*", detail_line, maxsplit=1)
                    defect = parts[0].strip(" ，,。;；")
                    fix = parts[1].strip(" ，,。;；") if len(parts) > 1 else ""
            if not defect:
                continue
            out.append({"level": level, "source": "llm", "file": loc,
                        "text": "%s | 建议：%s" % (defect, fix or "按证据修复"),
                        "detail": defect, "minimalFix": fix})
        return out[:5]

    def _llm_test_analysis(self, task: TaskNode, rows: List[Dict[str, Any]],
                           checks: List[Dict[str, Any]], verdict: str) -> tuple[str, bool]:
        """测试节点：让真实模型基于上游证据与确定性用例给出覆盖分析。

        只做分析，不改写 check_python_code 得出的确定性判定（生成与放行分离）。
        """
        llm = getattr(self, "llm", None)
        if llm is None:
            return "", False
        spec = self._spec()
        user = json.dumps({
            "project": spec.get("project") or {},
            "task": {"id": task.id, "name": task.name,
                     "dod": getattr(task, "dod", "")},
            "features": [{"label": f.get("label"), "key": f.get("key"),
                          "acceptance": f.get("acceptance") or []}
                         for f in (spec.get("features") or [])],
            "upstream": rows,
            "deterministic_cases": checks[:20],
            "deterministic_verdict": verdict,
        }, ensure_ascii=False, indent=1)
        system = (
            "你是测试 Agent。只依据给出的上游真实产物片段、SRS 验收标准与已执行的确定性检查用例，"
            "指出测试覆盖缺口、边界/异常分支风险与应补充的具体用例。必须引用具体文件/函数/字段，"
            "禁止『覆盖全面』『建议加强测试』一类套话。\n"
            "只输出 3—6 行，每行严格按：\n"
            "[GAP|RISK|CASE] 证据 | 缺口或风险 | 可执行的补充用例与量化判据\n"
            "确定性判定由工具给出，你不得改写或宣称通过/失败。"
        )
        try:
            text = (llm.generate_text(user, system=system, max_tokens=900) or "").strip()
        except Exception:  # noqa: BLE001
            return "", False
        return (text, True) if len(text) >= 20 else ("", False)

    def _llm_test_run_analysis(self, task: TaskNode,
                               result: Dict[str, Any]) -> tuple[str, bool]:
        """测试节点（真跑 unittest）：让真实模型对真实执行结果做失败归因与用例补充。"""
        llm = getattr(self, "llm", None)
        if llm is None:
            return "", False
        failures = [{k: str(f.get(k) or "")[:600]
                     for k in ("test", "node", "trace")}
                    for f in (result.get("failures") or [])][:8]
        user = json.dumps({
            "task": {"id": task.id, "name": task.name,
                     "dod": getattr(task, "dod", "")},
            "real_unittest_result": {
                "total": result.get("total", 0), "passed": result.get("passed", 0),
                "failed": result.get("failed", 0), "ok": result.get("ok"),
                "failures": failures,
                "cases": (result.get("cases") or [])[:20],
            },
            "features": [{"label": f.get("label"), "key": f.get("key"),
                          "acceptance": f.get("acceptance") or []}
                         for f in (self._spec().get("features") or [])],
        }, ensure_ascii=False, indent=1)
        system = (
            "你是测试 Agent。下面是 pytest/unittest 的真实执行结果，请据此做失败归因、"
            "定位到具体用例与代码位置，并给出应补充的边界/异常用例与量化判据。"
            "必须引用真实用例名或 trace 片段，禁止套话，禁止编造未执行的用例结果。\n"
            "只输出 2—5 行，每行严格按：[FAIL|CASE] 证据 | 归因或风险 | 最小修复/补充用例。"
            "执行结果与通过率由确定性工具给出，你不得改写。"
        )
        try:
            text = (llm.generate_text(user, system=system, max_tokens=900,
                                      timeout=15.0) or "").strip()
        except Exception:  # noqa: BLE001
            return "", False
        return (text, True) if len(text) >= 20 else ("", False)

    def _assess_upstream(self, task: TaskNode, base_md: str):
        """读取上游 coding 产物，跑真实静态检查，生成评审 / 测试报告。"""
        store = self.store or get_store()
        upstreams = self._upstream_nodes(task)
        rows: List[Dict[str, Any]] = []
        issues: List[Dict[str, Any]] = []
        checks: List[Dict[str, Any]] = []

        for up in upstreams:
            rel = getattr(up, "artifact_path", "") or ""
            if not rel:
                rows.append({"id": up.id, "name": up.name, "status": "无产物",
                             "detail": "上游尚未产出可检查的文件"})
                continue
            code = ""
            try:
                code = store.read(rel)
            except Exception as e:  # noqa: BLE001
                rows.append({"id": up.id, "name": up.name, "status": "读取失败",
                             "detail": str(e)})
                continue
            check = check_python_code(code) if rel.endswith(".py") else {
                "ok": True, "syntax_ok": True, "functions": 0, "classes": 0,
                "lines": code.count("\n") + 1, "comment_lines": 0, "code_lines": 0,
                "has_try": True, "issues": []}
            excerpt = "\n".join(code.splitlines()[:35])[:1800]
            rows.append({"id": up.id, "name": up.name, "status": check["syntax_ok"],
                         "detail": f"{check.get('functions', 0)} 函数 / "
                                   f"{check.get('lines', 0)} 行",
                         "rel": rel, "excerpt": excerpt})
            for iss in check["issues"]:
                issues.append({"task_id": up.id, **iss})
            # 把静态检查映射成可展示的测试 / 评审用例
            checks.extend(self._check_cases(up.id, check))

        if self.agent_type == "review":
            llm_text, llm_findings, llm_used = self._llm_review(
                task, rows, issues, checks)
            issues = issues + [{"task_id": f.get("file") or task.id, **f}
                               for f in llm_findings]
            if any(i.get("level") == "blocker" for i in issues):
                verdict = "打回修改"
            elif any(i.get("level") == "warn" for i in issues):
                verdict = "通过（附建议）"
            elif llm_used:
                verdict = "通过（LLM 核验）"
            else:
                verdict = "通过"
            body = self._render_review(task, rows, issues, verdict,
                                       llm_text=llm_text, llm_used=llm_used)
            meta = {"upstream": [u.id for u in upstreams], "issue_count": len(issues),
                    "verdict": verdict, "llm_used": llm_used,
                    "llm_findings": len(llm_findings),
                    "llm_excerpt": (llm_text or "")[:400]}
        else:
            failed = [c for c in checks if not c["pass"]]
            verdict = "全部通过" if not failed else f"{len(failed)} 条未通过"
            llm_text, llm_used = self._llm_test_analysis(task, rows, checks, verdict)
            body = self._render_test(task, rows, checks, verdict,
                                     llm_text=llm_text, llm_used=llm_used)
            meta = {"upstream": [u.id for u in upstreams], "cases": len(checks),
                    "passed": len(checks) - len(failed), "failed": len(failed),
                    "verdict": verdict, "llm_used": llm_used,
                    "llm_excerpt": (llm_text or "")[:400]}
            if llm_used:
                task.meta["llm_used"] = True
        return base_md + body, issues, meta

    @staticmethod
    def _check_cases(up_id: str, check: Dict[str, Any]) -> List[Dict[str, Any]]:
        cases = [
            ("语法可解析", check.get("syntax_ok", True),
             "AST 解析通过" if check.get("syntax_ok") else "存在语法错误"),
            ("存在可调用单元", (check.get("functions", 0) + check.get("classes", 0)) > 0,
             f"函数 {check.get('functions', 0)} / 类 {check.get('classes', 0)}"),
            ("注释充分", (check.get("comment_lines", 0) / max(1, check.get("code_lines", 1))) >= 0.1,
             f"注释行 {check.get('comment_lines', 0)} / 代码行 {check.get('code_lines', 0)}"),
            ("含异常处理", bool(check.get("has_try", False)),
             "代码含 try/except 分支" if check.get("has_try") else "未见 try/except 分支"),
            ("实现充实", check.get("code_lines", 0) >= 5,
             f"有效代码 {check.get('code_lines', 0)} 行"),
        ]
        return [{"task_id": up_id, "name": name, "pass": ok, "detail": detail}
                for name, ok, detail in cases]

    def _render_review(self, task, rows, issues, verdict, *,
                       llm_text: str = "", llm_used: bool = False) -> str:
        lines = ["", "## 上游产物检查", ""]
        for r in rows:
            mark = "✅" if r["status"] is True else ("➖" if r["status"] == "无产物" else "❌")
            lines.append(f"- {mark} {r['id']} {r['name']}：{r['detail']}")
            if r.get("excerpt"):
                lines.append("  <details><summary>证据片段：%s</summary>" % r.get("rel", ""))
                lines.append("")
                lines.append("```")
                lines.append(r["excerpt"])
                lines.append("```")
                lines.append("</details>")
        lines += ["", "## 发现的问题", ""]
        if issues:
            for i in issues:
                src = "（%s）" % i.get("source") if i.get("source") == "llm" else ""
                lines.append(f"- [{i['level']}] {i.get('task_id', task.id)}：{i['text']}{src}")
        elif llm_used:
            lines.append("- 规则检查未发现阻塞项；下方 LLM 评审意见已逐条核验，无实质缺陷。")
        else:
            lines.append("- 规则检查未发现阻塞项。")
        if llm_text:
            lines += ["", "## 真实模型评审意见", "", llm_text]
        elif llm_used:
            lines += ["", "## 真实模型评审意见", "", "模型调用成功但有效正文过短，已回退规则结论。"]
        lines += ["", f"## 评审结论：**{verdict}**", ""]
        return "\n".join(lines)

    def _render_test(self, task, rows, checks, verdict, *,
                     llm_text: str = "", llm_used: bool = False) -> str:
        lines = ["", "## 被测对象", ""]
        for r in rows:
            lines.append(f"- {r['id']} {r['name']}（{r['detail']}）")
        lines += ["", "## 测试用例执行结果", "",
                  "| 用例 | 结果 | 说明 |", "| --- | --- | --- |"]
        for c in checks:
            lines.append(f"| {c['task_id']} · {c['name']} | "
                         f"{'通过' if c['pass'] else '失败'} | {c['detail']} |")
        if not checks:
            lines.append("| 无可执行用例（上游无代码产物） | 跳过 | — |")
        passed = sum(1 for c in checks if c["pass"])
        lines += ["", f"## 汇总：{passed}/{len(checks)} 用例通过；结论：**{verdict}**", ""]
        if llm_text:
            lines += ["## 真实模型测试分析（覆盖缺口 / 补充用例）", "", llm_text, ""]
        elif llm_used:
            lines += ["## 真实模型测试分析", "", "模型调用成功但有效正文过短，已保留确定性结论。", ""]
        return "\n".join(lines)


class ArchitectAgent(MockAgentBase):
    delay_range = (1.5, 2.5); response_text = "【架构设计】完成系统架构设计，确定模块划分和技术选型。"
    def __init__(self, agent_id="architect-01"):
        super().__init__(agent_id, "architect", ["architect"], 1)

class CodingAgent(MockAgentBase):
    delay_range = (1.0, 2.0); response_text = "【代码实现】代码编写完成，已通过语法检查。"
    def __init__(self, agent_id="coding-01"):
        super().__init__(agent_id, "coding", ["coding"], 2)

class ReviewAgent(MockAgentBase):
    delay_range = (1.0, 1.5); response_text = "【代码审查】审查完成，发现 0 个阻塞问题，通过。"
    def __init__(self, agent_id="review-01"):
        super().__init__(agent_id, "review", ["review"], 2)

class TestAgent(MockAgentBase):
    delay_range = (1.5, 2.0); response_text = "【测试报告】全部用例通过，覆盖率达标。"
    def __init__(self, agent_id="test-01"):
        # 串行跑测试：多个 unittest discover 并发写同一工程的 __pycache__
        # 会互相干扰（读到半截文件 / 空输出），导致假失败→错误回退死循环。
        super().__init__(agent_id, "test", ["test"], 1)

class DocAgent(MockAgentBase):
    delay_range = (1.0, 2.0); response_text = "【文档产出】文档编写完成，已提交。"
    def __init__(self, agent_id="doc-01"):
        super().__init__(agent_id, "doc", ["doc"], 1)

class EstimateAgent(MockAgentBase):
    """第6讲：项目估算与进度计划（WBS/PERT/甘特/CPM）。"""
    delay_range = (0.3, 0.6); response_text = "【估算规划】WBS/PERT 估算与关键路径已生成。"
    def __init__(self, agent_id="estimate-01"):
        super().__init__(agent_id, "estimate", ["estimate"], 2)

class RiskAgent(MockAgentBase):
    """第9讲：风险管理（识别/暴露值/RMMM）。"""
    delay_range = (0.3, 0.6); response_text = "【风险分析】风险登记与应对策略已生成。"
    def __init__(self, agent_id="risk-01"):
        super().__init__(agent_id, "risk", ["risk"], 2)

class MetricsAgent(MockAgentBase):
    """第2讲：PSP 度量（真扫描源码）。"""
    delay_range = (0.3, 0.6); response_text = "【PSP 度量】源码规模与质量数据已统计。"
    def __init__(self, agent_id="metrics-01"):
        super().__init__(agent_id, "metrics", ["metrics"], 2)


# ===================== AgentPool 注册中心（对接 A 入口） =====================
class AgentPool:
    def __init__(self, llm_mode=None):
        self.agents: dict[str, AgentBase] = {}
        self.llm = get_llm(llm_mode)
        self._event_sink: Optional[Callable[[str, dict], None]] = None
        self.graph = None                      # 装配时由 main 注入，供评审/测试读上游产物
        self.spec: Dict[str, Any] = {}         # v11：DesignSpec
        self.workspace: str = ""               # v11：最终工程工作区

    def refresh_llm(self, llm_mode=None) -> LLMBase:
        """重新读取配置并替换 LLM（改完 llm_config.json 后无需重启后端）。"""
        self.llm = get_llm(llm_mode)
        for agent in self.agents.values():
            agent.llm = self.llm
        return self.llm

    def register(self, agent: AgentBase) -> str:
        agent.llm = self.llm
        agent.on_event = self._event_sink      # 注册时挂上事件管道
        agent.pool = self
        self.agents[agent.agent_id] = agent
        return agent.agent_id

    def unregister(self, agent_id: str) -> bool:
        return self.agents.pop(agent_id, None) is not None

    def set_event_sink(self, sink: Callable[[str, dict], None]):
        """对接 F：注入事件回调，前端据此展示任务状态变化。"""
        self._event_sink = sink
        for a in self.agents.values():
            a.on_event = sink

    def get_agents_by_type(self, task_type: str) -> list[AgentBase]:
        return [a for a in self.agents.values() if a.can_handle(task_type)]

    def claim(self, task: TaskNode) -> Optional[AgentBase]:
        """A 的核心调用：找能处理且空闲的 Agent → 认领 → 返回；否则 None。"""
        for agent in self.get_agents_by_type(task.type):
            if agent.claim(task):
                return agent
        return None

    def execute(self, agent: AgentBase, task: TaskNode) -> ExecutionResult:
        return agent.execute(task)

    def pool_status(self) -> dict:
        return {aid: {"type": a.agent_type, "running": list(a.running_tasks),
                      "available": a.is_available} for aid, a in self.agents.items()}


def create_default_pool(llm_mode: Optional[str] = None) -> AgentPool:
    pool = AgentPool(llm_mode)
    for A in (ArchitectAgent, CodingAgent, ReviewAgent, TestAgent, DocAgent,
              EstimateAgent, RiskAgent, MetricsAgent):
        pool.register(A())
    return pool


if __name__ == "__main__":
    print("=" * 54); print("B 模块自测：认领 / 执行 / 失败重试 / 事件流"); print("=" * 54)
    events: list = []
    pool = create_default_pool()
    pool.set_event_sink(lambda e, p: events.append((e, p["task_id"])))

    print(f"\n已注册 {len(pool.agents)} 个 Agent:")
    for aid, info in pool.pool_status().items():
        print(f"  - {aid}: type={info['type']}, available={info['available']}")

    tasks = [
        TaskNode("T-001", "设计系统架构", "architect"),
        TaskNode("T-002", "实现用户登录模块", "coding"),
        TaskNode("T-003", "审查登录代码", "review"),
        TaskNode("T-004", "测试登录功能", "test"),
        TaskNode("T-005", "编写 API 文档", "doc"),
    ]
    print("\n--- 正常路径 ---")
    for t in tasks:
        ag = pool.claim(t)
        if ag:
            r = pool.execute(ag, t)
            print(f"  [{t.id}] {ag.agent_id} -> {r.status}, {r.duration_sec}s, status={t.status}")

    print("\n--- 认领不存在类型 ---")
    print(f"  deploy -> {pool.claim(TaskNode('T-099', 'x', 'deploy'))} (预期 None)")

    print("\n--- 失败重试路径（coding 强制失败一次）---")
    for a in pool.get_agents_by_type("coding"):
        a.fail_rate = 1.0
    t = TaskNode("T-010", "失败演示任务", "coding")
    ag = pool.claim(t); r1 = pool.execute(ag, t)
    print(f"  第1次 attempts={r1.attempts} status={r1.status}")
    ag.fail_rate = 0.0
    ag = pool.claim(t); r2 = pool.execute(ag, t)
    print(f"  第2次 attempts={r2.attempts} status={r2.status}")

    print(f"\n--- 事件流（F 前端将收到）--- {len(events)} 条")
    print("  " + " | ".join(f"{e}:{tid}" for e, tid in events))
    print("\n自测完成！")