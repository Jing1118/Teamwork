"""gate.py — 人工门禁（老师要求：流程里尽量多增加人工 review 节点）

设计：
  · 任务 meta.gate == "human" 表示这是人工门，不是自动 review Agent；
  · 当它的依赖全部完成、自身 pending/ready 时，engine 把它置为 review（待评审）；
  · 调度器不会派发 review 状态的任务，因此流程会暂停等人；
  · 前端「待审批」面板调用 /api/gate/<id>/approve|reject：
        approve → done，继续下游
        reject  → 回退到 meta.review_target 及其下游，重新执行
"""
from __future__ import annotations

import hashlib
import os
import time
from typing import Any, Dict, List, Optional

import audit as audit_mod


def is_gate(node: Any) -> bool:
    return (getattr(node, "meta", {}) or {}).get("gate") == "human"


def pending_gates(graph: Any) -> List[Any]:
    out = []
    for n in graph.nodes.values():
        if not is_gate(n):
            continue
        if n.status == "review" and (n.meta or {}).get("gate_status") in ("", "pending", None):
            out.append(n)
    return out


def check_gates(graph: Any, bus: Any = None) -> List[Dict[str, Any]]:
    """把已就绪的人工门置为 review，并广播 gate_waiting。"""
    changed: List[Dict[str, Any]] = []
    for n in graph.nodes.values():
        if not is_gate(n):
            continue
        if n.status not in ("pending", "ready"):
            continue
        if (n.meta or {}).get("gate_status") in ("approved", "rejected"):
            continue
        if not graph.is_ready(n.id):
            continue
        n.status = "review"
        n.meta["gate_status"] = "pending"
        n.meta["gate_waiting_since"] = time.strftime("%Y-%m-%d %H:%M:%S")
        payload = {
            "task_id": n.id,
            "name": n.name,
            "role": (n.meta or {}).get("gate_role", "负责人"),
            "checklist": (n.meta or {}).get("gate_checklist", []),
            "dod": n.dod,
        }
        try:
            role = payload["role"]
            checklist = payload["checklist"] or []
            audit_mod.LEDGER.record(
                n.id, task_name=n.name, agent_id="human-gate:%s" % role,
                agent_type="human", model_version="人工审批（无模型）",
                llm_mode="human", llm_used=False,
                input_summary="完成判据：%s；核对项：%s" % (
                    n.dod or "—", "、".join(map(str, checklist)) or "—"),
                output_summary="等待人工审批（不自动通过）", tool_calls=[],
                duration_ms=0, tokens={"prompt": 0, "completion": 0, "total": 0})
            audit_mod.LEDGER.status(n.id, "review", "到达人工门，等待审批")
        except Exception:  # noqa: BLE001
            pass
        changed.append(payload)
        try:
            if bus:
                bus.publish("gate_waiting", task_id=n.id, payload=payload)
        except Exception:
            pass
    return changed


def decide(graph: Any, task_id: str, decision: str, *,
           comment: str = "", by: str = "人工", bus: Any = None,
           change_manager: Any = None) -> Dict[str, Any]:
    """审批一个人工门。decision: approve | reject。"""
    node = graph.get_node(task_id)
    if node is None:
        raise ValueError("任务不存在：%s" % task_id)
    if not is_gate(node):
        raise ValueError("该任务不是人工门：%s" % task_id)
    if node.status != "review":
        raise ValueError("当前状态不是待审批：%s（%s）" % (task_id, node.status))

    decision = (decision or "").lower()
    if decision not in ("approve", "reject", "terminate", "approved", "rejected", "terminated"):
        raise ValueError("decision 必须是 approve、reject 或 terminate")

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    approved = decision in ("approve", "approved")
    # 测试失败绝不允许通过审批放行：必须把真实 traceback 回传 AI 修复并复测全绿
    tr = (node.meta or {}).get("test_result")
    if approved and isinstance(tr, dict) and tr.get("ok") is False:
        raise ValueError("测试未全绿（%s/%s 通过，失败 %s），禁止审批放行；"
                         "请先把真实报错回传 AI 修复并复测全绿" % (
                             tr.get("passed", 0), tr.get("total", 0), tr.get("failed", 0)))
    terminated = decision in ("terminate", "terminated")
    node.meta["gate_decision"] = {
        "decision": "approved" if approved else ("terminated" if terminated else "rejected"),
        "by": by, "comment": comment, "at": now,
    }
    node.artifact = ("人工审批通过：%s（%s）" % (by, now)) if approved else \
                    ("人工终止本轮：%s（%s）" % (by, now) if terminated else
                     "人工驳回：%s（%s）" % (comment or "需修改", now))

    if approved:
        node.meta["gate_status"] = "approved"
        node.status = "done"
        node.attempts = int(node.attempts or 0) + 1
        # 审批意见必须真正影响后续生成，而不只是躺在审计台账里：
        # 追加到下游所有未完成任务的执行判据与上下文，下游 Agent 的 prompt /
        # 审计 input_summary / 产物评审都会读到这条人工要求。
        note = str(comment or "").strip()
        affected = []
        if note:
            tag = "人工审批意见（%s，%s，%s）：%s" % (task_id, by, now, note)
            meta = getattr(graph, "meta", None)
            if isinstance(meta, dict):
                meta.setdefault("approval_notes", []).append({
                    "gate": task_id, "by": by, "comment": note, "at": now})
            try:
                closure = list(graph.downstream_closure(task_id)) if hasattr(graph, "downstream_closure") else []
            except Exception:  # noqa: BLE001
                closure = []
            for tid in closure:
                tn = graph.get_node(tid)
                if tn is None or tn.status not in ("pending", "ready", "review"):
                    continue
                tmeta = getattr(tn, "meta", None)
                if not isinstance(tmeta, dict):
                    tmeta = {}
                    tn.meta = tmeta
                tmeta.setdefault("approval_requirements", []).append(tag)
                dod = str(getattr(tn, "dod", "") or "")
                if tag not in dod:
                    tn.dod = (dod + "；" + tag).strip("；") if dod else tag
                affected.append(tid)
        audit_mod.LEDGER.approval(task_id, "approved", by, comment, affected)
        try:
            if bus:
                bus.publish("gate_approved", task_id=node.id, payload=node.meta["gate_decision"])
        except Exception:
            pass
        return {"ok": True, "task_id": task_id, "decision": "approved",
                "status": node.status, "affected": affected}

    if terminated:
        # 终止：结束本轮调度，保留归档产物；不再放行任何下游任务
        node.meta["gate_status"] = "terminated"
        node.status = "cancelled"
        affected = list(graph.downstream_closure(task_id)) if hasattr(graph, "downstream_closure") else []
        for tid in affected:
            tn = graph.get_node(tid)
            if tn is not None and tn.status in ("pending", "ready", "review"):
                tn.status = "cancelled"
                tn.meta["cancel_reason"] = "人工在 %s 终止本轮" % task_id
        audit_mod.LEDGER.approval(task_id, "terminated", by, comment, affected)
        try:
            if bus:
                bus.publish("gate_terminated", task_id=node.id, payload={
                    **node.meta["gate_decision"], "affected": affected})
        except Exception:
            pass
        return {"ok": True, "task_id": task_id, "decision": "terminated",
                "status": node.status, "affected": affected}

    # 驳回：有 review_target 就回退目标及其下游；没有目标则保持待审批，
    # 等人工修改 SRS/设计后再次通过（不能把门直接丢掉）。
    node.meta["gate_status"] = ""
    node.status = "pending"
    target = (node.meta or {}).get("review_target") or ""
    affected: List[str] = []
    if target:
        if change_manager is not None:
            try:
                change_manager.redo_task(target)
                affected = [target]
            except Exception:
                affected = []
        else:
            tnode = graph.get_node(target)
            if tnode:
                tnode.status = "pending"
                affected = [target]
    else:
        # 没有可回退节点：保持在 review 等人工再次处理
        node.status = "review"
        node.meta["gate_status"] = "pending"
    audit_mod.LEDGER.approval(task_id, "rejected", by, comment, affected)
    try:
        if bus:
            bus.publish("gate_rejected", task_id=node.id, payload={
                "comment": comment, "by": by, "route_to": target,
            })
    except Exception:
        pass
    return {"ok": True, "task_id": task_id, "decision": "rejected",
            "status": node.status, "route_to": target, "affected": affected}


# =====================================================================
# 人工门禁审批包：不再只弹窗点「同意」，审批时展示 7 项真实证据
# =====================================================================
def build_approval_packet(graph: Any, task_id: str, *, store: Any = None,
                          spec: Optional[Dict[str, Any]] = None,
                          bus: Any = None) -> Dict[str, Any]:
    """按《完整功能文档》15.4 组装人工节点审批包（全部取自真实运行数据）。"""
    node = graph.get_node(task_id)
    if node is None:
        return {"ok": False, "error": "任务不存在：%s" % task_id}
    meta = node.meta or {}
    deps = list(getattr(node, "deps", []) or [])
    upstream = [graph.get_node(d) for d in deps]
    upstream = [u for u in upstream if u is not None]
    spec = spec or {}
    bus = bus or getattr(graph, "bus", None)

    # 1) 生成了什么：上游产物 + 本门自身产物 + 关键文件
    generated = []
    for u in upstream:
        rel = getattr(u, "artifact_path", "") or ""
        sha = ""
        if store is not None and rel:
            try:
                p = store.abs_path(rel)
                if os.path.isfile(p):
                    with open(p, "rb") as f:
                        sha = hashlib.sha256(f.read()).hexdigest()[:16]
            except Exception:  # noqa: BLE001
                pass
        generated.append({
            "task_id": u.id, "name": u.name, "status": u.status,
            "artifact": getattr(u, "artifact", "") or "",
            "artifact_path": rel, "sha256": sha,
            "issues": len(getattr(u, "issues", []) or []),
        })
    if not generated:
        # 人工门依赖上游门或图首节点时，回溯同阶段最近有产物的节点
        for n in graph.nodes.values():
            if n.id == task_id:
                continue
            if getattr(n, "artifact", "") or getattr(n, "artifact_path", ""):
                generated.append({
                    "task_id": n.id, "name": n.name, "status": n.status,
                    "artifact": getattr(n, "artifact", "") or "",
                    "artifact_path": getattr(n, "artifact_path", "") or "",
                    "sha256": "", "issues": len(getattr(n, "issues", []) or []),
                })
        generated = generated[:8]

    # 2) 依据哪条需求：DesignSpec 验收标准 + SRS FR 摘要 + 追溯矩阵
    requirement_ref = []
    for fr in (spec.get("acceptance") or [])[:8]:
        if isinstance(fr, dict):
            requirement_ref.append({"id": str(fr.get("id") or fr.get("reqId") or "AC"),
                                    "text": str(fr.get("text") or fr.get("criteria") or "")})
        elif isinstance(fr, str):
            requirement_ref.append({"id": "AC", "text": fr})
    for feat in (spec.get("features") or [])[:6]:
        if isinstance(feat, dict):
            for ac in (feat.get("acceptance") or [])[:2]:
                requirement_ref.append({"id": str(feat.get("key") or feat.get("id") or "FR"),
                                        "text": str(ac)})
    if not requirement_ref and spec.get("title"):
        requirement_ref.append({"id": "PROJECT", "text": str(spec.get("title"))})
    # 兜底：进程重启后 spec 可能为空，此时用「本门完成判据 + 上游任务判据」作为需求依据，
    # 保证「依据哪条需求」这一项永远有内容可核，而不是空白。
    if not requirement_ref:
        if node.dod:
            requirement_ref.append({"id": "%s-DOD" % task_id, "text": str(node.dod)})
        for u in upstream:
            if getattr(u, "dod", ""):
                requirement_ref.append({"id": "%s-DOD" % u.id,
                                        "text": "%s：%s" % (u.name, u.dod)})
        if not requirement_ref:
            requirement_ref.append({"id": task_id, "text": node.name})
    if store is not None:
        try:
            srs = store.read_rel("srs/SRS.md") or ""
            if srs:
                for line in srs.splitlines():
                    if line.strip().startswith("### FR-") or "WHEN" in line:
                        requirement_ref.append({"id": "SRS", "text": line.strip()[:240]})
                    if len(requirement_ref) >= 12:
                        break
        except Exception:  # noqa: BLE001
            pass

    # 3) 自动检查结果：测试结果 / AST / 契约 / 问题台账
    auto_checks = []
    failures = []
    for u in upstream:
        tr = (u.meta or {}).get("test_result")
        if tr:
            auto_checks.append({"source": u.id, "name": "单元测试（子进程真跑）",
                                "ok": bool(tr.get("ok")),
                                "detail": "通过 %s / 共 %s，失败 %s" % (
                                    tr.get("passed", 0), tr.get("total", 0), tr.get("failed", 0))})
        if (u.meta or {}).get("llm_used") is not None:
            auto_checks.append({"source": u.id, "name": "AST / 契约硬校验",
                                "ok": not any(i.get("level") == "blocker"
                                              for i in (getattr(u, "issues", []) or [])),
                                "detail": "LLM 参与=%s，问题 %d 条" % (
                                    bool((u.meta or {}).get("llm_used")),
                                    len(getattr(u, "issues", []) or []))})
        for iss in (getattr(u, "issues", []) or []):
            failures.append({"task_id": u.id, "level": iss.get("level", "warn"),
                             "text": iss.get("text", "")})
    if store is not None:
        try:
            for iss in (store.read_issues() or [])[-10:]:
                failures.append({"task_id": iss.get("task_id", ""),
                                 "level": iss.get("level", ""),
                                 "text": iss.get("text", "")})
        except Exception:  # noqa: BLE001
            pass

    # 4) 模型不确定项：真实模型调用 / 分歧 / 未决项 / 最近错误
    events = bus.all_events() if bus is not None and hasattr(bus, "all_events") else []
    uncertainties = []
    for ev in events[-120:]:
        p = ev.get("payload") or {}
        if ev.get("event") in ("disagreement", "adjudication_pending", "chair_ruling",
                               "llm_error", "consistency_check_failed", "error_routed"):
            msg = p.get("claim") or p.get("reason") or p.get("summary") or p.get("message") or ""
            if msg:
                uncertainties.append({"event": ev.get("event"), "detail": str(msg)[:220]})
    stats = audit_mod.LEDGER.list(200)
    for rec in stats:
        for f in (rec.get("failures") or []):
            uncertainties.append({"event": "node_failure", "task_id": rec.get("task_id"),
                                  "detail": str(f)[:220]})
    try:
        from llm import call_stats as _cs
        st = _cs()
        if st.get("last_error"):
            uncertainties.append({"event": "llm_last_error", "detail": st["last_error"][:220]})
        if st.get("failed"):
            uncertainties.append({"event": "llm_failed_calls",
                                  "detail": "真实模型累计失败 %s / %s 次" % (st["failed"], st["total"])})
    except Exception:  # noqa: BLE001
        pass
    if not uncertainties:
        uncertainties.append({"event": "none_detected",
                              "detail": "未检测到模型报错或未决分歧；仍需人工核对业务合理性"})

    # 5) 风险和影响范围：REDO 下游闭包 + 风险补齐方案 + 回滚预案
    closure = []
    if hasattr(graph, "downstream_closure"):
        try:
            closure = [x for x in graph.downstream_closure(task_id) if x != task_id]
        except Exception:  # noqa: BLE001
            pass
    risks = []
    if store is not None:
        try:
            grounding = store.read_rel("reports/探底报告.json") or ""
            if grounding:
                import json as _json
                g = _json.loads(grounding)
                risks = g.get("riskDetails") or g.get("risks") or []
        except Exception:  # noqa: BLE001
            pass
    risk_scope = {
        "downstream_affected": closure,
        "downstream_count": len(closure),
        "rollback": "按阶段灰度，异常回退上一稳定版本；回退目标 ≤ 30 分钟（design.md 风险与回滚）",
        "risks": risks[:6],
        "risk_note": "如风险未含「怎么补」，可在评审页点「一键补齐缺项」生成缓解方案与验证用例",
    }

    # 6) 可以修改哪些内容
    editable = [
        {"what": "SRS / 详细需求文档（FR 与验收标准）", "how": "评审页 Step 3 直接编辑，或调用 /api/requirement/amend 后重评"},
        {"what": "设计文档 / 被否决备选方案 / 风险补齐方案", "how": "评审页「一键补齐缺项」，或调用 /api/gaps/fill"},
        {"what": "任务名称、描述、判据、依赖与优先级", "how": "右侧任务详情保存，或 PUT /api/task/{id}"},
        {"what": "生成成果与代码改动", "how": "AI 对话提修订意见，或调用 /api/artifact/revise"},
        {"what": "模型接入配置（含 Benchmark API）", "how": "编辑 llm_config.json / benchmark_config.json，热加载无需重启"},
    ]

    # 7) 同意 / 打回 / 终止触发什么
    actions = {
        "approve": "本门 review→done，调度器放行下游 %d 个任务；写审批人与意见到审计台账" % len(closure),
        "reject": "回退到 %s 及其下游闭包重做（redo_task），本门回到 pending 等待重新审批" % (
            meta.get("review_target") or "上游对应节点"),
        "terminate": "停止本轮调度，取消下游 %d 个未完成任务，保留已归档产物与审计记录" % len(closure),
    }

    audit_rec = audit_mod.LEDGER.get(task_id)
    if not audit_rec.get("agent_id"):
        audit_rec.update({
            "task_id": task_id, "task_name": node.name,
            "agent_id": "human-gate:%s" % meta.get("gate_role", "负责人"),
            "agent_type": "human", "model_version": "人工审批（无模型）",
            "llm_mode": "human", "llm_used": False,
            "input_summary": "完成判据：%s；核对项：%s" % (
                node.dod or "—", "、".join(map(str, meta.get("gate_checklist") or [])) or "—"),
            "output_summary": "等待人工审批（不自动通过）",
        })
    # 状态时间线补上该门相关事件，保证时间线完整
    tl = list(audit_rec.get("timeline") or [])
    for ev in events:
        if ev.get("task_id") == task_id and ev.get("event") in (
                "gate_waiting", "gate_approved", "gate_rejected", "gate_terminated",
                "task_created", "task_ready"):
            tl.append({"at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ev.get("ts") or time.time())),
                       "status": ev.get("event"), "note": "事件流记录"})
    if tl:
        audit_rec["timeline"] = tl[-30:]

    return {
        "ok": True,
        "task_id": task_id,
        "name": node.name,
        "role": meta.get("gate_role", "负责人"),
        "dod": node.dod,
        "checklist": meta.get("gate_checklist", []),
        "generated": generated,
        "requirement_ref": requirement_ref[:12],
        "auto_checks": auto_checks,
        "auto_checks_failures": failures[-10:],
        "uncertainties": uncertainties[:12],
        "risk_scope": risk_scope,
        "editable": editable,
        "actions": actions,
        "audit": audit_rec,
    }


# =====================================================================
# 审批与放行契约（说明性常量，不参与运行时判定）
# 与《完整功能文档.md》15.4 / 15.5 对应；实际审批仍走 approve_gate()。
# =====================================================================

#: 人工节点最少要展示的 7 项，以及每项在本项目中的证据来源
APPROVAL_PACKET_FIELDS: Dict[str, str] = {
    "generated": "生成了什么 → 该门上游任务的产物（SRS / 设计文档 / 代码 diff / 测试报告）",
    "requirement_ref": "依据哪条需求 → design_spec.json 的验收标准、第 5 讲追溯矩阵",
    "auto_checks": "自动检查结果 → test_runner.py 的 test_result、AST / 契约硬校验、quality_gate.py 阻断项",
    "uncertainties": "模型不确定项 → 发言的 llm_driven / model / duration_ms、评审会分歧与主席裁决",
    "risk_scope": "风险和影响范围 → risk_register.py、change.py 的 REDO 下游闭包、方案验证回滚预案",
    "editable": "可以修改哪些内容 → requirement/amend 人工修订后重评、任务字段修改、artifact/revise",
    "actions": "同意 / 打回 / 终止分别触发什么 → 见 APPROVAL_ACTIONS",
}

#: 三种审批动作的实际后果（不虚报：终止不是人工门接口的直接参数）
APPROVAL_ACTIONS: Dict[str, str] = {
    "approve": "approve_gate：gate_status=approved、status=done，调度器放行下游",
    "reject": "approve_gate 驳回分支：回退 review_target 及其下游（redo_task），写 gate_decision 意见；无目标则保持 review 等人工处理",
    "terminate": "规范要求的第三动作；本项目对应停止本轮调度并保留归档产物，不由 /api/gate/{id}/approve|reject 直接触发",
}

#: 生成与放行分离：四类角色各司其职，编排器不因模型自述放行
RELEASE_SEPARATION: Dict[str, str] = {
    "generator": "生成 Agent → meeting.py / generic_spec.py / generic_codegen.py / failure_fix.py（可生成需求、设计、代码、测试、修复方案）",
    "deterministic_tools": "确定性工具 → test_runner.py 子进程 unittest、generic_codegen.py 的 AST / 运行时陷阱 / 验收契约硬校验、quality_gate.py",
    "reviewer": "人或评审 Agent → plan_review.py / gate.py / code_review.py，负责业务合理性、架构权衡、安全与发布风险",
    "orchestrator": "编排器 → state.py 转移表 / router.py 分级 / engine.py 调度 / change.py 回退闭包，只按明确规则推进",
    "release_key": "唯一放行依据：确定性工具的真实结论（真跑 unittest 与硬校验）；编码 Agent 自述『测试通过』不生效",
}
