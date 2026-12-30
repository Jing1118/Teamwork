"""plan_review.py — 方案验证多智能体（老师评审意见 问题5）

背景：现在的多智能体相当于实际生活中的开发者。编排器（调度引擎）分解出的
任务图/开发方案，还需要一个「验证环节」来确认**这套方案真的能做出来**：
    · 设计评审 Agent（architect）—— 评审 WBS 结构：有没有孤立任务、
      产出物/完成判据是否缺失（做不出来没法验收）；
    · 可行性测试 Agent（test）—— 测试编排器的设计是否可执行：
      每类任务是否有对应智能体可认领（如 integrate 无注册 Agent → 纠正）；
      每个 coding 任务是否被「代码评审」覆盖（真实开发必须 review）；
      是否有测试任务兜底（没有就补功能测试）；
    · 回滚预案 Agent（review）—— 为每个有交付任务的阶段补「回滚预案」
      任务，出错时按预案 REDO/回退，而不是手忙脚乱。

产出：
  · report.checks     —— 每个验证智能体的检查项与结论（前端展示报告）；
  · report.auto_fixes —— 自动修复清单（补了哪些任务、纠正了哪些类型）；
  · report.ops        —— 可直接交给 ChangeManager 的 INSERT/MODIFY 变更计划
    （与手动编辑/AI 编辑完全同源，串行落图、带环检测）。
  · report.meeting / consensus / transcript / disagreements / minutes
                      —— AutoGen 0.2 GroupChat 群体评审会的完整会议产物。

新需求：方案验证不再只是三路规则校验，而是与需求设计一起并入
**同一场 GroupChat 群体评审会**（meeting_result 复用联合会结论），
由 GroupChatManager 选发言人，分歧登记 → 修订 → 复评 → 清零后收敛到共识；
轮次耗尽则由评审主席裁决。ops 仍由下面的规则计算，保证落图结果准确。

规则检查负责客观判定与落图 ops（准确、幂等），真实模型负责把每条检查写成
具体技术点评、并生成会议发言；模型不可用时才回退规则文案。幂等：带
meta.auto=plan_review 标记的任务重复校验时会被识别，不会重复补任务。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import json

import config
from llm import get_llm
import state as st
from graph import TaskGraph
from meeting import AgendaItem, MeetingConfig, run_meeting

AUTO_TAG = "plan_review"

#: 注册中心里实际存在智能体的类型（与 agents.create_default_pool 一致）
REGISTERED_TYPES = ("architect", "coding", "review", "test", "doc")


def _id_gen(graph: TaskGraph):
    """生成不冲突的递增任务 id（同一批 ops 内也要递增，避免互相撞 id）。"""
    import re
    nums = [int(m.group(1)) for t in graph.nodes
            for m in [re.match(r"^T-(\d+)$", t)] if m]
    cur = max(nums) if nums else 0

    def gen() -> str:
        nonlocal cur
        cur += 1
        return f"T-{cur:03d}"

    return gen


def _phase_of(graph: TaskGraph, node_id: str) -> str:
    n = graph.get_node(node_id)
    return n.phase if n else ""


def _is_auto(node) -> bool:
    return bool((node.meta or {}).get("auto") == AUTO_TAG)


# =====================================================================
# 方案验证议题 → 交给 AutoGen 0.2 GroupChat 群体评审会
# =====================================================================
def _collect_plan_stats(graph: Optional[TaskGraph],
                        pool: Optional[Any] = None) -> Dict[str, Any]:
    """收集方案验证的客观统计（与 review_plan 三路检查同源），供会议议题举证。

    graph 为 None 时（联合评审会尚未建图）返回 SRS 预期结构的默认统计，
    保证「需求设计 + 方案验证」能在同一场会议里讨论。
    """
    if graph is None:
        return {"task_count": 0, "orphans": [], "missing_dod": [],
                "registered": set(REGISTERED_TYPES), "unassignable": [],
                "unreviewed": [], "no_test_phase": [], "phases_without_rollback": [],
                "from_srs": True}
    if pool is not None and hasattr(pool, "agents"):
        registered = {a.agent_type for a in pool.agents.values()}
    else:
        registered = set(REGISTERED_TYPES)
    orphans = [n.id for n in graph.nodes.values()
               if not n.deps and not graph.successors(n.id) and len(graph) > 1]
    missing_dod = [n.id for n in graph.nodes.values()
                   if not n.dod and n.type != "review"]
    unassignable = [n for n in graph.nodes.values()
                    if n.type not in registered and n.assignee_type not in registered]
    unreviewed = []
    for n in graph.nodes.values():
        if n.type != "coding" or _is_auto(n) or n.one_shot:
            continue
        succs = graph.successors(n.id)
        has_review = any((graph.get_node(s) and graph.get_node(s).type == "review")
                         for s in succs)
        if not has_review:
            has_review = any(graph.get_node(d) and graph.get_node(d).type == "review"
                             for d in graph.downstream_closure(n.id))
        if not has_review:
            unreviewed.append(n)
    phases = graph.phase_groups()
    # 精简测试流程：若图中已有唯一的权威测试验收节点（真跑 unittest + Benchmark），
    # 不再按阶段重复补测试任务，避免出现多套重复测试与重复裁判。
    has_authoritative_test = any(
        (n.meta or {}).get("bench_judge") for n in graph.nodes.values()
        if n.type == "test")
    no_test_phase = []
    if not has_authoritative_test:
        for p in phases:
            members = [graph.get_node(t) for t in p["tasks"]]
            if not any((m and m.type == "coding") for m in members):
                continue
            if not any((m and m.type == "test") for m in members):
                no_test_phase.append(p["name"])
    phases_without_rollback = []
    for p in phases:
        members = [graph.get_node(t) for t in p["tasks"]]
        if not members or all(m and _is_auto(m) for m in members):
            continue
        has_rb = any(m and ("回滚" in m.name or "预案" in m.name)
                     for m in members if m)
        if not has_rb and len(p["tasks"]) >= 2:
            phases_without_rollback.append(p["name"])
    return {"task_count": len(graph), "orphans": orphans,
            "missing_dod": missing_dod, "registered": registered,
            "unassignable": [n.id for n in unassignable],
            "unreviewed": [n.id for n in unreviewed],
            "no_test_phase": no_test_phase,
            "phases_without_rollback": phases_without_rollback,
            "from_srs": False}


def build_plan_agenda(graph: Optional[TaskGraph] = None,
                      pool: Optional[Any] = None, *,
                      stats: Optional[Dict[str, Any]] = None) -> List[AgendaItem]:
    """把「方案能不能真的做出来」拆成群聊议题（供联合评审会 / 独立验证会共用）。"""
    s = stats or _collect_plan_stats(graph, pool)
    src = "（依据 SRS 预期工作项）" if s.get("from_srs") else ""
    return [
        AgendaItem(
            id="PV-001", title="WBS 结构：孤立任务与完成判据", phase="plan",
            proposal=(f"任务图共 {s['task_count']} 个任务{src}；孤立任务 "
                      f"{len(s['orphans'])} 个、缺完成判据 {len(s['missing_dod'])} 个，"
                      f"设计评审结论：{'需修正' if s['orphans'] or s['missing_dod'] else '结构完整'}。"),
            presenter="architect",
            objections=[
                {"by": "architect",
                 "claim": f"孤立任务 {', '.join(s['orphans'][:3]) or '暂无'} 未接入依赖网络，执行顺序不可判定",
                 "suggestion": "为孤立任务补充依赖或在描述中显式标注为阶段起点"},
                {"by": "reviewer",
                 "claim": f"{len(s['missing_dod'])} 个任务缺完成判据，验收时无法判定是否做完",
                 "suggestion": "按 SRS 对应 FR 的 AC 逐条补齐可测的完成判据"},
            ]),
        AgendaItem(
            id="PV-002", title="智能体可认领性（方案可执行）", phase="plan",
            proposal=(f"已注册类型：{', '.join(sorted(s['registered']))}；"
                      f"不可认领任务 {len(s['unassignable'])} 个，"
                      f"可行性结论：{'需纠正类型' if s['unassignable'] else '全部可认领'}。"),
            presenter="qa",
            objections=[{"by": "qa",
                         "claim": "缺少注册智能体的任务类型会卡死调度循环",
                         "suggestion": "把无对应智能体的任务统一纠正为 coding 并给出自动修复清单"}]),
        AgendaItem(
            id="PV-003", title="评审覆盖与测试兜底", phase="plan",
            proposal=(f"缺少代码评审覆盖的编码任务 {len(s['unreviewed'])} 个；"
                      f"无测试兜底的交付阶段 {len(s['no_test_phase'])} 个，"
                      f"可行性结论：{'需自动补齐' if s['unreviewed'] or s['no_test_phase'] else '闭环完整'}。"),
            presenter="qa",
            objections=[
                {"by": "qa",
                 "claim": "编码任务若无 review 下游，问题会直接流入测试阶段",
                 "suggestion": "为每个未覆盖的编码任务补评审任务，并限制单批补齐数量防图爆炸"},
                {"by": "user_rep",
                 "claim": "含编码产出的阶段没有测试任务，交付质量无法证明",
                 "suggestion": "补阶段测试任务，依赖指向该阶段的尾节点"},
            ]),
        AgendaItem(
            id="PV-004", title="回滚预案与失败退路", phase="plan",
            proposal=(f"缺少回滚预案的关键阶段 {len(s['phases_without_rollback'])} 个；"
                      f"回滚结论：{'需补预案' if s['phases_without_rollback'] else '关键阶段均可退回'}。"),
            presenter="rollback",
            objections=[{"by": "rollback",
                         "claim": "阶段失败时没有预案会临时手忙脚乱，无法按 REDO 回退",
                         "suggestion": "为关键阶段补回滚预案与演练任务，明确回退到阶段入口快照"}]),
        AgendaItem(
            id="PV-005", title="自动修复清单与共识结论", phase="plan",
            proposal=("汇总前四项的 INSERT / MODIFY 变更计划，"
                      "与手动编辑、AI 编辑同源，串行落图并带环检测。"),
            presenter="analyst",
            objections=[{"by": "architect",
                         "claim": "自动修复必须与变更管理器同源，否则会出现两套落图口径",
                         "suggestion": "在纪要中记录 ops 条数与幂等标记，供 ChangeManager 直接消费"}]),
    ]


def _enrich_checks_with_llm(checks: List[Dict[str, Any]],
                            stats: Dict[str, Any],
                            meeting: Dict[str, Any]) -> bool:
    """用真实模型把每条规则检查写成具体技术点评，替换固定文案。

    规则结论（pass/warn/fixed）与 auto_fixes/ops 保持不变，保证落图准确；
    这里只重写面向人展示的 ``detail`` 文字，让评审真正"调用模型说话"。
    只有 config.real_enabled() 时才发起调用；失败逐条保留原规则文案。
    """
    if not config.real_enabled():
        return False
    try:
        lines = []
        for i, c in enumerate(checks, 1):
            lines.append(
                "%d) [%s] %s｜%s\n   规则事实：%s"
                % (i, c.get("result", ""), c.get("role", ""),
                   c.get("check", ""), c.get("detail", "")))
        stat_brief = json.dumps({
            k: v for k, v in stats.items()
            if k in ("task_count", "orphans", "missing_dod", "unassignable",
                     "unreviewed", "no_test_phase", "phases_without_rollback")
        }, ensure_ascii=False, default=str)
        consensus = (meeting.get("consensus") or {}).get("statement", "")
        system = (
            "你是严谨的软件工程方案评审专家。下面是对一个多智能体任务图/开发方案的"
            "客观规则检查结果。请针对每一项，用具体、可核验的语言改写评审意见："
            "认可什么必须引用规则事实里的数字或任务编号；若有问题，指出风险与"
            "最小修复动作。禁止套话（如『结构完整』『全部通过』『已闭环』），"
            "每条 1—2 句。只输出 JSON，不要解释文字。格式：\n"
            '{"items":["第1条点评","第2条点评",...],"overall":"总体方案评价"}'
        )
        user = (
            "方案客观事实：\n%s\n\n逐项规则检查：\n%s\n\n"
            "评审会共识结论：%s\n\n"
            "请输出 JSON：items 数组长度必须等于 %d，顺序一一对应。"
            % (stat_brief, "\n".join(lines), consensus or "（会议未给出结论）", len(checks))
        )
        raw = ""
        for attempt in range(2):  # 失败重试一次（偶发的空响应/截断）
            raw = get_llm().generate_text(
                user, system=system, timeout=30,
                max_tokens=1600 if attempt == 0 else 2400) or ""
            if raw.strip():
                break
        if not raw.strip():
            print("[plan_review] 真模型点评返回空，保留规则文案")
            return False
        # 抽取第一个 JSON 对象（兼容 ```json ... ``` 包裹）
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            print("[plan_review] 真模型点评未返回 JSON，保留规则文案：%s"
                  % raw[:160].replace("\n", " "))
            return False
        try:
            obj = json.loads(raw[start:end + 1])
        except Exception as je:
            print("[plan_review] 真模型点评 JSON 解析失败，保留规则文案：%s" % je)
            return False
        items = obj.get("items") or []
        # items 也可能是 {"1":"...","2":"..."} 这种对象形式 → 按值顺序取
        if isinstance(items, dict):
            items = list(items.values())
        if not isinstance(items, list) or len(items) < len(checks):
            print("[plan_review] 真模型点评条数不足（%d/%d），保留规则文案"
                  % (len(items) if isinstance(items, list) else 0, len(checks)))
            return False
        def _as_text(v: Any) -> str:
            # 模型偶尔把每项写成 {"第N条点评":"..."} 而非纯字符串 → 取其值
            if isinstance(v, dict):
                for val in v.values():
                    if isinstance(val, str) and val.strip():
                        return val.strip()
                return ""
            return str(v).strip()

        overall = _as_text(obj.get("overall"))
        used = False
        for c, v in zip(checks, items):
            text = _as_text(v)
            if len(text) >= 8:
                c["detail"] = text
                c["llm_driven"] = True
                used = True
        if used and len(overall) >= 8:
            # 缺项用总体评价补齐，保证每条都标注为模型驱动
            for c in checks:
                if not c.get("llm_driven"):
                    c["detail"] = overall
                    c["llm_driven"] = True
        return used
    except Exception as exc:  # noqa: BLE001 - 模型失败不影响方案验证落图
        print("[plan_review] 真模型点评失败，保留规则文案：%s" % exc)
        return False


def review_plan(graph: TaskGraph,
                pool: Optional[Any] = None,
                meeting_result: Optional[Dict[str, Any]] = None,
                *, use_autogen: bool = True,
                meeting_config: Optional[Dict[str, Any]] = None,
                progress: Optional[Any] = None) -> Dict[str, Any]:
    """progress: 可选回调 progress(stage, payload)，在真实评审动作发生时逐条调用。

    stage ∈ {"check", "meeting_start", "meeting_done", "llm_done", "done"}；
    每条事件都对应一次**已真实发生**的评审动作，供前端可视化真实过程（非动画）。
    """
    """对当前任务图做三路验证 + 群聊评审会收敛到共识，返回报告 + 变更计划（不改图）。

    meeting_result 非空时复用「需求设计 + 方案验证联合评审会」的会议结论，
    从而保证两个阶段确实在**同一场 GroupChat** 里讨论并一起收敛。
    """
    checks: List[Dict[str, Any]] = []
    auto_fixes: List[Dict[str, Any]] = []
    ops: List[Dict[str, Any]] = []
    new_id = _id_gen(graph)

    # ---- Agent 类型可用性（用真实智能体池判断，池缺席用内置清单兜底） ----
    if pool is not None and hasattr(pool, "agents"):
        registered = {a.agent_type for a in pool.agents.values()}
    else:
        registered = set(REGISTERED_TYPES)

    # =================================================================
    # ① 设计评审 Agent：WBS 结构与验收信息完整性
    # =================================================================
    orphans = [n.id for n in graph.nodes.values()
               if not n.deps and not graph.successors(n.id) and len(graph) > 1]
    missing_dod = [n.id for n in graph.nodes.values()
                   if not n.dod and n.type != "review"]
    if orphans:
        ops.append({"type": "MODIFY", "task_id": orphans[0],
                    "fields": {"description": "（评审注）孤立任务：请补依赖或说明为起点任务"}})
    checks.append({
        "agent": "architect-01", "role": "设计评审 Agent",
        "check": "WBS 结构：孤立任务检查",
        "result": "warn" if orphans else "pass",
        "detail": (f"发现 {len(orphans)} 个无依赖且无下游的任务：{', '.join(orphans[:5])}。"
                   if orphans else "所有任务都接入依赖网络，无孤立节点。"),
    })
    checks.append({
        "agent": "architect-01", "role": "设计评审 Agent",
        "check": "任务可验收性：产出物/完成判据完整性",
        "result": "warn" if missing_dod else "pass",
        "detail": (f"{len(missing_dod)} 个任务缺完成判据（dod）：{', '.join(missing_dod[:5])}。"
                   if missing_dod else "每个任务都有明确的产出物与完成判据。"),
    })

    # =================================================================
    # ② 可行性测试 Agent：这套方案「真的能做出来」吗
    # =================================================================
    # ②a 每类任务是否有智能体可认领 → 没有就纠正为 coding
    unassignable = []
    for n in graph.nodes.values():
        if n.type not in registered and n.assignee_type not in registered:
            unassignable.append(n)
    for n in unassignable:
        old = n.assignee_type or n.type
        ops.append({"type": "MODIFY", "task_id": n.id,
                    "fields": {"assignee_type": "coding", "type": "coding"},
                    "cascade_redo": False})
        auto_fixes.append({
            "agent": "test-01", "role": "可行性测试 Agent",
            "detail": f"{n.id} 的类型 {old} 无注册智能体可认领 → 已纠正为 coding Agent。",
        })
    checks.append({
        "agent": "test-01", "role": "可行性测试 Agent",
        "check": "智能体可认领性（方案可执行）",
        "result": "fixed" if unassignable else "pass",
        "detail": (f"纠正 {len(unassignable)} 个无法认领的任务" if unassignable
                   else f"全部任务类型均落在已注册智能体（{', '.join(sorted(registered))}）内。"),
    })

    # ②b coding 任务必须有 review 覆盖（真实开发的 review 闭环）
    unreviewed = []
    for n in graph.nodes.values():
        if n.type != "coding" or _is_auto(n) or n.one_shot:
            continue
        succs = graph.successors(n.id)
        has_review = any(
            (graph.get_node(s) and graph.get_node(s).type == "review")
            for s in succs)
        # 下游闭包里也找（比如 实现→修复→评审 的链）
        if not has_review:
            has_review = any(
                graph.get_node(d) and graph.get_node(d).type == "review"
                for d in graph.downstream_closure(n.id))
        if not has_review:
            unreviewed.append(n)
    for n in unreviewed[:4]:                     # 最多自动补 4 个，避免图爆炸
        rid = new_id()
        node = {
            "id": rid, "name": f"「{n.name[:14]}」代码评审（验证补齐）",
            "type": "review", "phase": n.phase, "deps": [n.id],
            "assignee_type": "review", "priority": "P1",
            "artifact": "评审意见清单", "dod": "评审意见全部闭环",
            "description": "方案验证时由可行性测试 Agent 自动补齐：编码任务缺少 review 环节。",
            "meta": {"auto": AUTO_TAG},
        }
        ops.append({"type": "INSERT", "node": node})
        auto_fixes.append({
            "agent": "test-01", "role": "可行性测试 Agent",
            "detail": f"{n.id} 无评审覆盖 → 自动补评审任务 {rid}（{n.phase}）。",
        })
    checks.append({
        "agent": "test-01", "role": "可行性测试 Agent",
        "check": "评审覆盖：每个编码任务都有 review 环节",
        "result": "fixed" if unreviewed else "pass",
        "detail": (f"为 {len(unreviewed)} 个编码任务补齐评审"
                   if unreviewed else "所有编码任务均被评审覆盖。"),
    })

    # ②c 有交付的阶段必须有测试兜底
    phases = graph.phase_groups()
    # 精简测试流程：若图中已有唯一的权威测试验收节点（真跑 unittest + Benchmark），
    # 不再按阶段重复补测试任务，避免出现多套重复测试与重复裁判。
    has_authoritative_test = any(
        (n.meta or {}).get("bench_judge") for n in graph.nodes.values()
        if n.type == "test")
    no_test_phase = []
    if not has_authoritative_test:
        for p in phases:
            members = [graph.get_node(t) for t in p["tasks"]]
            if not any((m and m.type == "coding") for m in members):
                continue
            if not any((m and m.type == "test") for m in members):
                no_test_phase.append(p["name"])
    for phase_name in no_test_phase[:2]:
        tid = new_id()
        members = [graph.get_node(t) for t in
                   next(p for p in phases if p["name"] == phase_name)["tasks"]]
        tails = [m.id for m in members
                 if not (set(graph.successors(m.id)) &
                         {x.id for x in members if x})]
        node = {
            "id": tid, "name": f"「{phase_name}」阶段测试（验证补齐）",
            "type": "test", "phase": phase_name, "deps": tails[:2],
            "assignee_type": "test", "priority": "P1",
            "artifact": "阶段测试报告", "dod": "阶段内编码产出全部通过测试",
            "description": "方案验证时自动补齐：含编码任务的阶段缺少测试兜底。",
            "meta": {"auto": AUTO_TAG},
        }
        ops.append({"type": "INSERT", "node": node})
        auto_fixes.append({
            "agent": "test-01", "role": "可行性测试 Agent",
            "detail": f"阶段「{phase_name}」无测试任务 → 自动补阶段测试 {tid}。",
        })
    checks.append({
        "agent": "test-01", "role": "可行性测试 Agent",
        "check": "测试兜底：含编码的阶段都有测试任务",
        "result": "fixed" if no_test_phase else "pass",
        "detail": (f"为 {len(no_test_phase)} 个阶段补齐测试" if no_test_phase
                   else "含编码任务的阶段均有测试兜底。"),
    })

    # =================================================================
    # ③ 回滚预案 Agent：出错时怎么退回去
    # =================================================================
    phases_without_rollback = []
    for p in phases:
        members = [graph.get_node(t) for t in p["tasks"]]
        if not members or all(m and _is_auto(m) for m in members):
            continue
        has_rollback = any(m and ("回滚" in m.name or "预案" in m.name)
                           for m in members if m)
        if not has_rollback and len(p["tasks"]) >= 2:
            phases_without_rollback.append(p["name"])
    for phase_name in phases_without_rollback[:5]:
        tid = new_id()
        members = [graph.get_node(t) for t in
                   next(p for p in phases if p["name"] == phase_name)["tasks"]]
        tails = [m.id for m in members
                 if m and not (set(graph.successors(m.id)) &
                               {x.id for x in members if x})]
        node = {
            "id": tid, "name": f"「{phase_name}」回滚预案与演练",
            "type": "review", "phase": phase_name, "deps": tails[:2],
            "assignee_type": "review", "priority": "P2",
            "artifact": "回滚预案与演练记录", "dod": "按预案可回退到阶段入口快照",
            "description": "方案验证时由回滚预案 Agent 补齐：阶段失败时按预案执行 REDO/回退。",
            "meta": {"auto": AUTO_TAG},
        }
        ops.append({"type": "INSERT", "node": node})
        auto_fixes.append({
            "agent": "review-01", "role": "回滚预案 Agent",
            "detail": f"阶段「{phase_name}」无回滚预案 → 已补预案任务 {tid}。",
        })
    checks.append({
        "agent": "review-01", "role": "回滚预案 Agent",
        "check": "回滚预案：关键阶段可退回",
        "result": "fixed" if phases_without_rollback else "pass",
        "detail": (f"为 {len(phases_without_rollback)} 个阶段补齐回滚预案"
                   if phases_without_rollback else "所有关键阶段均有回滚预案。"),
    })

    passed = all(c["result"] == "pass" for c in checks)
    base_summary = (f"验证通过，共 {len(checks)} 项检查"
                    if passed else
                    f"{len(checks)} 项检查中发现 {len(auto_fixes)} 处问题并已自动修复")

    # ---- 真实进度：逐条推送已完成的规则检查（每条都对应一次真实检查动作）----
    if progress:
        for idx, c in enumerate(checks, 1):
            progress("check", {
                "index": idx, "total_checks": len(checks),
                "role": c.get("role", ""), "check": c.get("check", ""),
                "result": c.get("result", ""), "detail": c.get("detail", ""),
            })

    # ---- 群聊评审会：方案验证由 AutoGen 0.2 GroupChat 收敛到共识性决策 ----
    meeting = meeting_result
    if meeting is None:
        if progress:
            progress("meeting_start", {"title": "方案验证评审会（设计评审 / 可行性测试 / 回滚预案）"})
        agenda = build_plan_agenda(graph, pool, stats=_collect_plan_stats(graph, pool))
        cfg_kw = dict(meeting_config or {})
        cfg_kw.setdefault("title", "方案验证评审会（设计评审 / 可行性测试 / 回滚预案）")
        meeting = run_meeting(agenda, config=MeetingConfig(**cfg_kw),
                              use_autogen=use_autogen)
        if progress:
            progress("meeting_done", {
                "framework": meeting.get("framework", ""),
                "speeches": len(meeting.get("transcript") or []),
                "summary": meeting.get("summary", ""),
            })
    for c in checks:
        c["discussed_in_meeting"] = True

    # ---- 真模型把规则检查写成具体点评（失败则保留规则文案，不影响落图）----
    stats = _collect_plan_stats(graph, pool)
    llm_reviewed = _enrich_checks_with_llm(checks, stats, meeting)
    detail_source = "真实模型" if llm_reviewed else "规则兜底"
    for c in checks:
        c.setdefault("llm_driven", False)
    if progress:
        progress("llm_done", {
            "llm_driven": bool(llm_reviewed),
            "detail_source": detail_source,
            "summaries": [{"role": c.get("role", ""), "check": c.get("check", ""),
                           "detail": c.get("detail", ""),
                           "llm_driven": bool(c.get("llm_driven"))} for c in checks],
        })

    report = {
        "passed": passed,
        "checks": checks,
        "detail_source": detail_source,
        "auto_fixes": auto_fixes,
        "ops": ops,
        "summary": base_summary + "；" + meeting.get("summary", ""),
        "meeting": meeting,
        "meeting_id": meeting.get("meeting_id"),
        "meeting_scope": "joint" if meeting_result else "plan_only",
        "framework": meeting.get("framework"),
        "consensus": meeting.get("consensus", {}),
        "transcript": meeting.get("transcript", []),
        "disagreements": meeting.get("disagreements", []),
        "minutes": meeting.get("minutes", ""),
    }
    return report


if __name__ == "__main__":
    from demo_graph import build_demo_graph
    g = build_demo_graph()
    r = review_plan(g, None)
    print(r["summary"])
    print("组织框架：", r["framework"])
    print("会议：", r["meeting_id"], "| 收敛：", r["consensus"]["method"],
          "| 发言：", len(r["transcript"]), "轮 | 分歧：",
          len(r["disagreements"]), "项")
    for c in r["checks"]:
        print(f"  [{c['result']}] {c['check']} — {c['detail']}")
    for f in r["auto_fixes"]:
        print(f"  修复: {f['detail']}")
    print("ops:", [(o["type"], o.get("task_id") or o["node"]["id"]) for o in r["ops"]])
    print("\n--- 会议纪要（前 12 行）---")
    print("\n".join(r["minutes"].splitlines()[:12]))
