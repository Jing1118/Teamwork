"""requirement.py — 需求文档生成阶段入口（多 Agent 多轮评审 → 统一模板 SRS）

生成逻辑已升级为 ``spec_workflow`` 的完整流水线（参考 Harnessless Phase 1）：
  代码探底 Ground → 爆炸半径分流 Triage → HAMA-Loop 多 Agent 多轮评审 →
  OpenSpec 变更包写入 → 一致性门禁 → SHA-256 冻结。

本模块只负责三件事：
  1) ``generate_requirement_doc()``：调用新流水线，产出
       · 可被编排器解析的统一模板 SRS（SRS-UNIFIED-V1）；
       · 多 Agent 讨论轨迹 / 参与角色 / 每轮评审明细；
       · proposal / prd / spec / design / tasks / test / evidence 技术文档包；
       · 写入门禁与一致性门禁结果、冻结指纹；
  2) ``render_srs_doc()``：把共识后的需求条目汇编成统一模板 SRS；
  3) ``parse_requirement_doc()``：编排器读取需求文档的唯一入口，
     即使文档被手改也会退化为「逐行要点」兜底解析，保证永远读得懂。

与旧版串行流水线的区别：旧版是「分析师→评审→汇编」三段固定文案；现在每个
角色 Agent 在每一轮都会提出结构化异议（[VETO|BLOCKING|ADVISORY]），PM 逐条
修订后再由原提出人复评，分歧清零才算收敛；轮次耗尽或出现 VETO 则交人类裁决。
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

import spec_workflow

TEMPLATE_ID = spec_workflow.TEMPLATE_ID
TEMPLATE_VERSION = "1.0"

_ROLE_LINE = "干系人与角色：终端用户、系统管理员、运维与开发团队"


# =====================================================================
# 1) 统一模板 SRS 汇编
# =====================================================================
def render_srs_doc(pkg: Dict[str, Any], title: str,
                   deferred: Optional[List[str]] = None) -> str:
    """按 SRS-UNIFIED-V1 模板汇编共识后的需求文档（编排器解析入口）。"""
    requirements = pkg.get("requirements") or []
    consensus = pkg.get("consensus") or {}
    grounding = pkg.get("grounding") or {}
    triage = pkg.get("triage") or {}
    findings = pkg.get("findings") or []
    deferred = deferred if deferred is not None else (pkg.get("deferred") or [])
    roles = [p["botName"] for p in (pkg.get("participants") or [])]

    converge = ("分歧清零 · 一致通过" if consensus.get("unanimous")
                else "人类裁决后收敛")
    lines: List[str] = [
        f"# {title} · 软件需求规格说明书（SRS）",
        f"> 模板编号：{TEMPLATE_ID}    模板版本：v{TEMPLATE_VERSION}",
        "> 生成方式：多 Agent 多轮评审（Ground → Triage → HAMA-Loop → Gate → Freeze）",
        f"> 变更包：{pkg.get('changeId', '')}    编号：{pkg.get('changeId', '')}",
        f"> 收敛方式：{converge}",
        f"> 共识结论：{consensus.get('statement', '')}",
        f"> 分歧闭环：{consensus.get('disagreements_resolved', 0)} 项；"
        f"裁决：{consensus.get('disagreements_adjudicated', 0)} 项；"
        f"未决项：{', '.join(consensus.get('undecided') or []) or '无'}",
        "",
        "## 1. 项目概述",
        f"- 项目名称：{title}",
        "- 项目背景：以自然语言需求为输入，经多 Agent 多轮评审收敛后形成可开发、可验收的软件交付计划。",
        f"- 项目目标：交付覆盖 {len(requirements)} 个功能点并满足 3 条非功能需求的可用系统。",
        f"- 交付范围：{len(requirements)} 个功能需求（FR）+ 3 条非功能需求（NFR）"
        + (f"；另 {len(deferred)} 个要点列入后续迭代。" if deferred else "。"),
        f"- 影响面分级：{triage.get('level', 'T1')}（{'；'.join(triage.get('reasons') or [])}）",
        f"- 代码探底：{len(grounding.get('evidenceItems') or [])} 条证据，"
        f"{grounding.get('durationMs', 0)}ms",
        f"- {_ROLE_LINE}",
        "",
        "## 2. 功能需求",
    ]

    for i, r in enumerate(requirements, start=1):
        # 保留稳定条款号：人工修订/删除后不会整体重编号，REQ 追溯不断裂
        frid = r.get("clauseId") or f"FR-{i:03d}"
        hint = r.get("hint") or {}
        acs = r.get("acceptance") or [a for a in str(hint.get("ac", "")).split("；") if a.strip()]
        lines += [
            f"### {frid} {r['title']}",
            f"- 功能描述：{r['detail']}",
            f"- 输入：{hint.get('inputs', '页面/接口输入参数')}。",
            "- 输出：操作结果反馈与对应数据记录，状态可通过列表/详情查询。",
            f"- 处理流程：{hint.get('flow', '参数校验 → 业务处理 → 结果落库 → 返回与通知')}。",
            f"- 业务规则：{hint.get('rule', '输入合法性校验通过后才进入处理流程')}。",
            "- 异常与边界：输入为空或非法、并发重复提交、服务超时的兜底提示与回滚。",
            "- 验收标准：",
        ]
        for j, ac in enumerate(acs or ["正常流程按验收演示通过"], start=1):
            lines.append(f"  - AC-{i}-{j} {ac}")
        lines.append("")

    lines += [
        "## 3. 非功能需求",
        "- NFR-001 性能：核心接口 P95 响应 ≤ 500ms，支持 200 并发，错误率 < 0.1%",
        "- NFR-002 安全：传输 TLS1.2+，敏感字段加密存储，关键操作留审计日志",
        "- NFR-003 兼容：Chrome / Edge / Safari 最近两个大版本；375~1920 宽度响应式",
        "",
        "## 4. 接口与数据需求",
        "- 接口风格：REST / JSON，统一错误码与统一鉴权头。",
        "- 关键数据实体：用户与角色、业务主数据、操作日志、通知消息。",
        "- 并发与迁移：写操作使用版本号乐观锁；新增字段可空并提供回填脚本。",
        "",
        "## 5. 里程碑与验收方式",
        "- M1 需求评审通过 → M2 架构与骨架就绪 → M3 功能编码与评审完成"
        " → M4 测试与回归通过 → M5 交付归档。",
        "- 验收方式：启动真实本地运行时，按各 FR 验收标准逐条执行黑盒用例（退出码 0）"
        " + 集成测试报告 + 交付验收评审结论。",
        "",
        "## 6. 共识会议结论与分歧闭环",
        f"- 参会角色：{', '.join(roles) or 'PM Bot'}",
        f"- 讨论轮次：{len(pkg.get('rounds') or [])}；"
        f"登记意见：{len(findings)} 项（阻塞 "
        f"{sum(1 for f in findings if f.get('severity') == 'blocking')} / 建议 "
        f"{sum(1 for f in findings if f.get('severity') == 'advisory')}）",
        f"- 收敛方式：{converge}",
        f"- 共识声明：{consensus.get('statement', '')}",
    ]
    if consensus.get("ruling"):
        lines.append(f"- 人类裁决：{consensus['ruling']}")

    st_map = {"open": "未决", "resolved": "已闭环", "adjudicated": "人类裁决"}
    lines += ["", "| 意见 | 文档#需求 | 提出人 | 问题 | 处理 | 状态 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for f in findings:
        lines.append(
            f"| {f['id']} | {f.get('targetDoc', '')} | {f.get('authorBotName', '')} | "
            f"{_md_cell(f.get('summary', ''))} | {_md_cell(f.get('resolution') or '待修订')} | "
            f"{st_map.get(f.get('status'), f.get('status'))} |")
    return "\n".join(lines)


def _md_cell(text: Any) -> str:
    """Markdown 表格单元格：去掉会破坏表格的竖线与换行。"""
    return re.sub(r"[\|\r\n]+", " ", str(text)).strip()[:90]


# =====================================================================
# 2) 会议兼容视图（前端 / 方案验证复用旧字段）
# =====================================================================
def _build_meeting_view(pkg: Dict[str, Any], title: str) -> Dict[str, Any]:
    """把新流水线的多轮评审数据映射成原会议结构，前端无需大改。"""
    consensus = pkg.get("consensus") or {}
    transcript: List[Dict[str, Any]] = []
    for t in pkg.get("transcript") or []:
        transcript.append({
            "round": t.get("round", 0), "speaker": t.get("speaker", ""),
            "speaker_name": t.get("speaker_name", ""), "stance": t.get("stance", ""),
            "stance_label": t.get("stance_label", ""), "item_id": t.get("item_id", ""),
            "content": t.get("content", ""), "section": t.get("section", ""),
            "findings": t.get("findings") or [],
        })

    disagreements: List[Dict[str, Any]] = []
    for f in pkg.get("findings") or []:
        resolved = f.get("status") in ("resolved", "adjudicated")
        disagreements.append({
            "id": f["id"], "item_id": f.get("targetDoc", ""),
            "item_title": f.get("targetDoc", ""), "raised_by": f.get("authorBotId", ""),
            "raised_by_name": f.get("authorBotName", ""), "claim": f.get("summary", ""),
            "suggestion": f.get("minimalFix") or "",
            "raised_round": f.get("round", 0),
            "status": f.get("status", "open"),
            "resolution": f.get("resolution") or "",
            "resolved_round": f.get("round") if resolved else None,
        })

    agenda: List[Dict[str, Any]] = []
    for r in pkg.get("requirements") or []:
        agenda.append({
            "id": r["reqId"], "title": r["title"], "phase": "requirement",
            "proposal": r["detail"], "presenter": "pm",
            "objections": [], "final_text": r["detail"],
            "status": "consented", "revisions": [],
        })

    roles = [{"key": p["botId"], "name": p["botName"], "duty": p["role"]}
             for p in pkg.get("participants") or []]
    meeting_id = "MTG-" + time.strftime("%Y%m%d-%H%M%S")
    minutes = _render_minutes(pkg, title, meeting_id, roles)

    return {
        "meeting_id": meeting_id,
        "framework": ("SpecWorkflow · Ground → Triage → HAMA-Loop"
                      f"（{pkg.get('triage', {}).get('level', 'T1')}）"),
        "title": f"{title} · 需求多 Agent 多轮评审会",
        "roles": roles,
        "agenda": agenda,
        "transcript": transcript,
        "disagreements": disagreements,
        "consensus": consensus,
        "minutes": minutes,
        "chat_messages": [],
        "summary": (f"{len(agenda)} 条需求 / {len(pkg.get('rounds') or [])} 轮评审 / "
                    f"{len(disagreements)} 条意见；收敛："
                    f"{'一致通过' if consensus.get('unanimous') else '人类裁决'}"),
    }


def _render_minutes(pkg: Dict[str, Any], title: str, meeting_id: str,
                    roles: List[Dict[str, str]]) -> str:
    consensus = pkg.get("consensus") or {}
    lines = [
        f"# {title} · 需求评审会议纪要",
        "",
        f"- 会议编号：{meeting_id}",
        f"- 组织框架：{pkg.get('triage', {}).get('level', 'T1')} 档多 Agent 评审",
        "- 收敛规则：结构化意见 → PM 逐条修订 → 复审清零一致通过；轮次耗尽交人类裁决",
        f"- 参会角色：{', '.join(r['name'] for r in roles)}",
        f"- 讨论轮次：{len(pkg.get('rounds') or [])}；"
        f"意见：{len(pkg.get('findings') or [])} 条",
        "",
        "## 一、每轮评审",
        "",
        "| 轮次 | 参与角色 | 阻塞 | 建议 | 结论 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for rd in pkg.get("rounds") or []:
        lines.append(
            f"| R{rd['round']} | {'、'.join(p['botName'] for p in rd['participants'])} "
            f"| {rd.get('blockingCount', 0)} | {rd.get('advisoryCount', 0)} "
            f"| {'通过' if rd.get('outcome') == 'approved' else '待修订'} |")
    lines += ["", "## 二、意见闭环", "",
              "| 编号 | 提出人 | 问题 | 处理 | 状态 |",
              "| --- | --- | --- | --- | --- |"]
    st_map = {"open": "未决", "resolved": "已闭环", "adjudicated": "人类裁决"}
    for f in pkg.get("findings") or []:
        lines.append(f"| {f['id']} | {f.get('authorBotName', '')} | "
                     f"{_md_cell(f.get('summary', ''))} | "
                     f"{_md_cell(f.get('resolution') or '待修订')} | "
                     f"{st_map.get(f.get('status'), f.get('status'))} |")
    lines += ["", "## 三、共识结论", "",
              f"- 收敛方式：**{'一致通过' if consensus.get('unanimous') else '人类裁决'}**",
              f"- 已闭环：{consensus.get('disagreements_resolved', 0)}；"
              f"裁决：{consensus.get('disagreements_adjudicated', 0)}",
              f"- 未决项：{', '.join(consensus.get('undecided') or []) or '无'}",
              f"- 结论：{consensus.get('statement', '')}", ""]
    if consensus.get("ruling"):
        lines += [f"> {consensus['ruling']}", ""]
    return "\n".join(lines)


# =====================================================================
# 3) 对外主入口
# =====================================================================
def _normalize_points_input(points: List[Any]) -> List[str]:
    """统一归一化 points：同时支持纯字符串列表与 {"name", "desc"} 对象列表。"""
    out: List[str] = []
    for p in (points or []):
        if isinstance(p, dict):
            nm = str(p.get("name") or p.get("title") or p.get("label") or "").strip()
            ds = str(p.get("desc") or p.get("description") or "").strip()
            text = (f"{nm}：{ds}" if (nm and ds) else (nm or ds)).strip()
            if text:
                out.append(text)
        else:
            s = str(p or "").strip()
            if s:
                out.append(s)
    return out


def generate_requirement_doc(points: List[Any], *, scale: str = "standard",
                             title: str = "新项目",
                             include_plan_review: bool = False,
                             plan_graph: Any = None,
                             meeting_config: Dict[str, Any] | None = None,
                             use_autogen: bool = True,
                             store: Any = None,
                             workspace: Optional[str] = None,
                             modules: Optional[List[str]] = None) -> Dict[str, Any]:
    """跑完整需求文档流水线，返回 SRS + 技术文档包 + 评审明细。

    ``include_plan_review`` / ``plan_graph`` / ``use_autogen`` 保留以兼容旧调用；
    方案验证由 main.py 在建图后单独执行（复用本函数的 consensus）。
    """
    points = _normalize_points_input(points)
    cfg = dict(meeting_config or {})
    pkg = spec_workflow.run_spec_pipeline(
        points=points, title=title, scale=scale, workspace=workspace,
        modules=modules,
        level_hint=cfg.get("level") or cfg.get("triage_level"),
        max_rounds=cfg.get("max_rounds") or cfg.get("max_round"),
        force_adjudication=bool(cfg.get("force_adjudication")),
        runtime_env_setup=str(cfg.get("runtime_env_setup") or ""),
        non_goals=cfg.get("non_goals"),
        use_llm=cfg.get("use_llm"),
    )

    doc = render_srs_doc(pkg, title)
    parsed = parse_requirement_doc(doc)
    meeting = _build_meeting_view(pkg, title)
    saved = spec_workflow.persist_package(store, pkg)

    # 旧的逐条轨迹视图（前端兼容）
    trace: List[Dict[str, Any]] = []
    for t in pkg.get("transcript") or []:
        trace.append({
            "agent": t.get("speaker", ""),
            "role": f"{t.get('speaker_name', '')}（{t.get('stance_label', '')}）",
            "action": f"[{t.get('stance_label', '')}] {t.get('section', '')}",
            "summary": (t.get("content") or "").splitlines()[0] if t.get("content") else "",
            "round": t.get("round", 0), "speaker": t.get("speaker", ""),
            "stance": t.get("stance", ""), "stance_label": t.get("stance_label", ""),
            "item_id": t.get("item_id", ""), "content": t.get("content", ""),
        })

    return {
        "template_id": TEMPLATE_ID,
        "doc": doc,
        "trace": trace,
        "points": pkg.get("points") or [],
        "deferred": pkg.get("deferred") or [],
        "workitems_preview": parsed["workitems"],
        "summary": (f"{len(pkg.get('requirements') or [])} 个功能点；"
                    f"{pkg['triage']['level']} 档 {len(pkg.get('rounds') or [])} 轮评审；"
                    f"技术文档 {len(pkg.get('docs') or {})} 份；"
                    f"一致性门禁 {'通过' if pkg['consistency']['ok'] else '未通过'}；"
                    f"编排器解析出 {len(parsed['workitems'])} 个工作项"),
        # ---- 新流水线明细（前端可视化用）----
        "change_id": pkg["changeId"],
        "triage": pkg["triage"],
        "grounding": pkg["grounding"],
        "participants": pkg["participants"],
        "rounds": pkg["rounds"],
        "findings": pkg["findings"],
        "docs": pkg["docs"],
        "write_checks": pkg["writeChecks"],
        "write_ok": pkg["writeOk"],
        "consistency": pkg["consistency"],
        "frozen": pkg["frozen"],
        "manifest": pkg["manifest"],
        "awaiting_human": pkg["awaitingHuman"],
        "package_artifacts": saved,
        # ---- 会议兼容字段（方案验证 / 前端会议视图复用）----
        "meeting": meeting,
        "meeting_id": meeting["meeting_id"],
        "framework": meeting["framework"],
        "consensus": meeting["consensus"],
        "transcript": meeting["transcript"],
        "disagreements": meeting["disagreements"],
        "minutes": meeting["minutes"],
        "agenda": meeting["agenda"],
        "joint_meeting": bool(include_plan_review),
    }


# =====================================================================
# 分阶段入口：① 讨论（探底+分流+多轮评审）② 技术文档 ③ 增量复审
# =====================================================================
def discuss_requirement(points: List[Any], *, scale: str = "standard",
                        title: str = "新项目",
                        meeting_config: Dict[str, Any] | None = None,
                        workspace: Optional[str] = None,
                        modules: Optional[List[str]] = None) -> Dict[str, Any]:
    """阶段一~三：只做「代码探底 → 影响面分流 → 多 Agent 多轮评审」，产出 SRS。

    技术文档与门禁冻结留到人工确认 SRS 之后（见 ``generate_tech_docs_for_srs``）。
    """
    points = _normalize_points_input(points)
    cfg = dict(meeting_config or {})
    pkg = spec_workflow.run_discussion(
        points=points, title=title, scale=scale, workspace=workspace,
        modules=modules,
        level_hint=cfg.get("level") or cfg.get("triage_level"),
        max_rounds=cfg.get("max_rounds") or cfg.get("max_round"),
        force_adjudication=bool(cfg.get("force_adjudication")),
        use_llm=cfg.get("use_llm"),
    )

    doc = render_srs_doc(pkg, title)
    meeting = _build_meeting_view(pkg, title)

    trace: List[Dict[str, Any]] = []
    for t in pkg.get("transcript") or []:
        trace.append({
            "role": f"{t.get('speaker_name', '')}（{t.get('stance_label', '')}）",
            "action": f"[{t.get('stance_label', '')}] {t.get('section', '')}",
            "summary": (t.get("content") or "").splitlines()[0] if t.get("content") else "",
        })

    return {
        "template_id": TEMPLATE_ID,
        "doc": doc,
        "trace": trace,
        "points": pkg.get("points") or [],
        "deferred": pkg.get("deferred") or [],
        "change_id": pkg["changeId"],
        "triage": pkg["triage"],
        "grounding": pkg["grounding"],
        "modules": pkg["modules"],
        "participants": pkg["participants"],
        "rounds": pkg["rounds"],
        "findings": pkg["findings"],
        "consensus": pkg["consensus"],
        "awaiting_human": pkg["awaitingHuman"],
        # 会议兼容字段（旧视图 / 方案验证复用）
        "meeting": meeting,
        "meeting_id": meeting["meeting_id"],
        "framework": meeting["framework"],
        "transcript": meeting["transcript"],
        "disagreements": meeting["disagreements"],
        "minutes": meeting["minutes"],
        "agenda": meeting["agenda"],
        "summary": (f"{len(pkg.get('requirements') or [])} 个功能点；"
                    f"{pkg['triage']['level']} 档 {len(pkg.get('rounds') or [])} 轮评审；"
                    f"{len(pkg.get('findings') or [])} 条意见"),
    }


def generate_tech_docs_for_srs(srs_doc: str, *, title: str = "新项目",
                               change_id: str = "",
                               grounding: Dict[str, Any] | None = None,
                               triage: Dict[str, Any] | None = None,
                               modules: Optional[List[str]] = None,
                               non_goals: Optional[List[str]] = None,
                               store: Any = None,
                               workspace: Optional[str] = None,
                               human_confirmed: bool = False) -> Dict[str, Any]:
    """阶段四：基于「人工确认后的 SRS」派生技术文档包并跑门禁 / 冻结。

    用户在 Step 3 手改的需求与验收标准，会经 ``requirements_from_srs`` 真实
    反映到 spec / tasks / test 与一致性门禁中。``human_confirmed=True`` 表示
    人工已确认（且已通过多 Agent 重评审收敛），才允许冻结；默认 False 时
    技术文档只生成、不冻结，避免残缺 SRS 被直接放行。
    """
    if grounding is None:
        grounding = spec_workflow.run_codebase_grounding(workspace)
    triage = triage or {"level": "T1", "reasons": ["默认档位"],
                        "reviewers": ["critic"],
                        "requiredDocs": ["proposal", "prd", "spec", "tasks", "test"]}
    modules = spec_workflow._resolve_modules(grounding, modules)
    requirements = spec_workflow.requirements_from_srs(srs_doc, modules)
    constraints = spec_workflow.parse_srs_constraints(srs_doc)
    srs_check = spec_workflow.srs_completeness(srs_doc)

    if not change_id:
        slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:20] or "spec"
        change_id = "chg-" + time.strftime("%Y%m%d-%H%M%S") + "-" + slug

    consensus = {
        "method": "human_confirmed" if human_confirmed else "pending",
        "unanimous": True, "disagreements_total": 0,
        "disagreements_resolved": 0, "disagreements_adjudicated": 0,
        "statement": "人工确认需求文档后派生技术文档",
    }

    tech = spec_workflow.generate_tech_docs(
        change_id=change_id, title=title, requirements=requirements,
        grounding=grounding, triage=triage, consensus=consensus,
        modules=modules, non_goals=non_goals, constraints=constraints,
        awaiting_human=not human_confirmed,
        llm=spec_workflow._resolve_llm())

    pkg_for_store = {
        "changeId": change_id, "docs": tech["docs"],
        "writeChecks": tech["writeChecks"], "writeOk": tech["writeOk"],
        "consistency": tech["consistency"], "frozen": tech["frozen"],
        "manifest": tech["manifest"], "triage": triage,
    }
    saved = spec_workflow.persist_package(store, pkg_for_store)

    return {
        "doc": srs_doc,
        "template_id": TEMPLATE_ID,
        "change_id": change_id,
        "requirements": requirements,
        "docs": tech["docs"],
        "write_checks": tech["writeChecks"],
        "write_ok": tech["writeOk"],
        "consistency": tech["consistency"],
        "frozen": tech["frozen"],
        "manifest": tech["manifest"],
        "srs_check": srs_check,
        "package_artifacts": saved,
        "summary": (f"基于 SRS 派生技术文档 {len(tech['docs'])} 份；"
                    f"写入门禁 {'PASS' if tech['writeOk'] else 'FAIL'}；"
                    f"一致性门禁 {'PASS' if tech['consistency']['ok'] else 'FAIL'}；"
                    f"{'已冻结' if tech['frozen'] else '未冻结'}"),
    }


def recheck_requirement(original_doc: str, edited_doc: str, *,
                        triage: Dict[str, Any] | None = None,
                        change_id: str = "") -> Dict[str, Any]:
    """（已废弃）旧的单轮增量复审入口，保留仅为兼容旧调用方。

    新流程请使用 ``amend_requirement``：它会重新召开多 Agent 评审并重写文档，
    而不是只给风险建议。
    """
    result = spec_workflow.run_amendment_loop(
        base_doc=original_doc, edited_doc=edited_doc, triage=triage)
    result["change_id"] = change_id
    return result


def amend_requirement(edited_doc: str, *, base_doc: str = "",
                      title: str = "新项目",
                      change_id: str = "",
                      grounding: Optional[Dict[str, Any]] = None,
                      triage: Optional[Dict[str, Any]] = None,
                      modules: Optional[List[str]] = None,
                      meeting_config: Dict[str, Any] | None = None,
                      confirm_removals: bool = False,
                      store: Any = None,
                      workspace: Optional[str] = None) -> Dict[str, Any]:
    """人工修订 → 多 Agent 重新评审 → 重写统一模板 SRS。

    人工修改只作为「修订指令 + 事实种子」：PM Bot 补全缺口，Architect / Critic /
    QA 重新评审，收敛后整篇重渲染；未收敛（含未确认删除）返回 awaiting_human，
    前端禁用技术文档生成。
    """
    cfg = dict(meeting_config or {})
    pkg = spec_workflow.run_amendment_loop(
        base_doc=base_doc, edited_doc=edited_doc, title=title,
        change_id=change_id or None,
        grounding=grounding, triage=triage, modules=modules,
        max_rounds=cfg.get("max_rounds") or cfg.get("max_round"),
        force_adjudication=bool(cfg.get("force_adjudication")),
        confirm_removals=bool(confirm_removals),
        workspace=workspace, use_llm=cfg.get("use_llm"))

    doc = render_srs_doc(pkg, title)
    meeting = _build_meeting_view(pkg, title)
    parsed = parse_requirement_doc(doc)

    trace: List[Dict[str, Any]] = []
    for t in pkg.get("transcript") or []:
        trace.append({
            "role": f"{t.get('speaker_name', '')}（{t.get('stance_label', '')}）",
            "action": f"[{t.get('stance_label', '')}] {t.get('section', '')}",
            "summary": (t.get("content") or "").splitlines()[0] if t.get("content") else "",
        })

    saved = {}
    if store is not None:
        try:
            saved = store.save("srs", f"{pkg['changeId']}-SRS-amend.md", doc)
        except Exception:                        # noqa: BLE001
            saved = {}

    return {
        "doc": doc,
        "template_id": TEMPLATE_ID,
        "change_id": pkg["changeId"],
        "status": pkg["status"],
        "directives": pkg["directives"],
        "coverage": pkg["coverage"],
        "diff": pkg["diff"],
        "rounds": pkg["rounds"],
        "transcript": pkg["transcript"],
        "findings": pkg["findings"],
        "participants": pkg["participants"],
        "consensus": pkg["consensus"],
        "awaiting_human": pkg["awaitingHuman"],
        "requirements": pkg["requirements"],
        "workitems_preview": parsed["workitems"],
        "trace": trace,
        # 会议兼容字段（前端会议视图 / 方案验证复用）
        "meeting": meeting,
        "meeting_id": meeting["meeting_id"],
        "framework": meeting["framework"],
        "minutes": meeting["minutes"],
        "disagreements": meeting["disagreements"],
        "agenda": meeting["agenda"],
        "summary": (f"人工修订 {len(pkg['directives'])} 条 → "
                    f"{len(pkg['rounds'])} 轮重评审 → "
                    + ("已生成新版 SRS" if pkg["status"] == "converged"
                       else "待人工确认（未收敛）")),
        "artifact": saved,
    }


# =====================================================================
# 统一模板解析器：编排器读取需求文档的唯一入口
# =====================================================================
def parse_requirement_doc(doc: str) -> Dict[str, Any]:
    """按统一模板解析需求文档 → 结构化工作项。

    · 严格模板路径：识别 `### FR-xxx 标题` 与 `- NFR-xxx ...`；
    · 兜底路径：文档不含 FR 小节（如用户手改成自由文本）时，按
      「每行 / 分号一个要点」解析，保证编排器永远读得懂。
    """
    doc = (doc or "").replace("\r\n", "\n")
    title = "需求文档项目"
    m = re.search(r"^#\s*(.+?)\s*·\s*软件需求规格说明书", doc, re.M)
    if m:
        title = m.group(1).strip()
    else:
        m = re.search(r"^#\s*(.+)$", doc, re.M)
        if m:
            title = m.group(1).strip(" ·")

    frs: List[Dict[str, Any]] = []
    cur: Dict[str, Any] | None = None
    in_business_rules = False
    in_acceptance = False
    for line in doc.splitlines():
        hm = re.match(r"^###\s*(FR-\d+)\s+(.+?)\s*$", line)
        if hm:
            cur = {"id": hm.group(1), "name": hm.group(2),
                   "desc": "", "流程": [], "业务规则": [], "验收标准": []}
            frs.append(cur)
            in_business_rules = in_acceptance = False
            continue
        if line.startswith("## ") and cur is not None:
            cur = None                          # 离开功能需求小节
            in_business_rules = in_acceptance = False
            continue
        if cur is None:
            continue
        stripped = line.strip()
        # 识别小节标签行，如 "- 业务规则：" / "- 验收标准："
        label = re.match(r"^-\s*(功能描述|处理流程|业务规则|验收标准)\s*[:：]\s*(.*)$", line)
        if label:
            tag, rest = label.group(1), label.group(2).strip()
            in_business_rules = tag == "业务规则"
            in_acceptance = tag == "验收标准"
            if tag == "功能描述" and rest:
                cur["desc"] = rest
            elif "流程" in tag and rest:
                cur["流程"] = cur.get("流程") or []
                cur["流程"].append(rest)
            elif rest:
                cur.setdefault(tag, []).append(rest)
            continue
        # 缩进行 AC-x-x / 编号项，归属到当前小节
        acm = re.match(r"^-?\s*AC-[\d-]+\s+(.+)$", stripped)
        if acm or re.match(r"^-?\s*\d+[.、)]\s+", stripped):
            item = (acm.group(1) if acm else re.sub(r"^-?\s*\d+[.、)]\s*", "", stripped)).strip(" -·\t")
            if item:
                if in_acceptance:
                    cur.setdefault("验收标准", []).append(item)
                elif in_business_rules:
                    cur.setdefault("业务规则", []).append(item)
            continue
        if line.startswith("- ") and not label:
            desc = re.sub(r"^功能描述[:：]\s*", "", line[2:].strip())
            cur.setdefault("desc", desc)
    nfrs = re.findall(r"^-\s*(NFR-\d+)\s*(.+?)\s*$", doc, re.M)

    if frs:
        template_ok = True
        points = []
        for f in frs:
            pt = {"id": f["id"], "name": f["name"], "desc": f.get("desc", "")}
            for key in ("流程", "业务规则", "验收标准"):
                if f.get(key):
                    pt[key] = f[key]
            points.append(pt)
    else:
        template_ok = False
        rows = [re.sub(r"^[#>\-\s]+", "", ln).strip()
                for ln in doc.splitlines() if ln.strip() and not ln.startswith((">", "##"))]
        rows = [r for r in rows if r and not r.startswith(("软件需求", "模板编号"))]
        points = [{"id": f"FR-{i:03d}", "name": r[:30], "desc": r}
                  for i, r in enumerate(rows[:12], start=1)]
        nfrs = []

    workitems = _to_workitems(title, points, nfrs)
    return {
        "template_ok": template_ok,
        "template_id": TEMPLATE_ID,
        "title": title,
        "points": points,
        "nfr": [{"id": n, "text": t} for n, t in nfrs],
        "workitems": workitems,
    }


def _to_workitems(title: str, points: List[Dict[str, str]],
                  nfrs: List[Any]) -> List[Dict[str, Any]]:
    """把解析出的功能点展开为带阶段/依赖/优先级的任务清单（编排器建图输入）。"""
    tasks: List[Dict[str, Any]] = []
    n = 0

    def nid() -> str:
        nonlocal n
        n += 1
        return f"T-{n:03d}"

    def push(_id: str, name: str, ttype: str, phase: str, deps: List[str],
             priority: str = "P1", artifact: str = "", dod: str = "",
             desc: str = "") -> None:
        tasks.append({
            "id": _id, "name": name, "type": ttype, "phase": phase, "deps": deps,
            "assignee_type": ttype, "priority": priority,
            "artifact": artifact or f"{name} 产出物",
            "dod": dod or "产出物符合 SRS 对应条目且验收通过",
            "description": desc or f"来源：需求文档「{title}」模板 {TEMPLATE_ID}。",
        })

    P1, P2, P3, P4, P5 = ("阶段一 需求与设计确认", "阶段二 架构与骨架",
                          "阶段三 核心编码", "阶段四 测试验收", "阶段五 交付归档")

    # ---- 阶段一：SRS 评审（模板文档本身即需求分析产物） ----
    srs_review = nid()
    push(srs_review, "SRS 需求评审：验收标准可测性逐条确认", "review", P1, [],
         "P0", "需求评审记录", "每条 AC 均有量化判据，结论 pass")
    prototype = nid()
    push(prototype, "页面原型与交互流程设计", "architect", P1, [srs_review],
         "P0", "原型与流程说明", "覆盖全部 FR 的主流程与异常分支")

    # ---- 阶段二：架构 + 骨架 ----
    arch = nid()
    push(arch, "系统架构与技术选型说明", "architect", P2, [srs_review],
         "P0", "架构说明文档", "模块划分明确，技术栈确定")
    skeleton = nid()
    push(skeleton, "项目骨架与模块目录搭建", "coding", P2, [arch],
         "P0", "可运行的空项目骨架", "服务能启动，目录与 SRS 实体对齐")

    # ---- 阶段三：每功能点 实现 + 评审 ----
    finals: List[str] = []
    for p in points:
        impl = nid()
        push(impl, f"「{p['name']}」核心功能实现", "coding", P3,
             [skeleton, prototype], "P1", f"{p['name']} 功能代码",
             f"满足 {p['id']} 全部验收标准")
        review = nid()
        push(review, f"「{p['name']}」代码评审", "review", P3, [impl],
             "P1", "评审意见清单", "意见条目化且全部闭环")
        finals.append(review)

    # ---- 阶段四：每功能点测试 + 集成回归 + NFR 验证 + 回滚演练 ----
    test_ids: List[str] = []
    for p, final in zip(points, finals):
        tid = nid()
        push(tid, f"「{p['name']}」功能测试", "test", P4, [final],
             "P1", f"{p['name']} 测试报告", f"{p['id']} 的 AC 全部通过")
        test_ids.append(tid)
    integration = nid()
    push(integration, "系统集成测试与回归验证", "test", P4, test_ids,
         "P0", "集成测试报告", "跨模块流程贯通，遗留缺陷为 0")
    for i, (nfr_id, nfr_text) in enumerate((nfrs or [])[:3], start=1):
        push(nid(), f"NFR 验证：{nfr_text.split('：')[0] if '：' in nfr_text else nfr_id}",
             "test", P4, [integration], "P1",
             f"{nfr_id} 验证报告", f"{nfr_id} 指标达标")
    rollback = nid()
    push(rollback, "交付回滚预案制定与演练", "test", P4, [integration],
         "P1", "回滚预案与演练记录", "按预案可在 30 分钟内回滚到上一稳定版本")

    # ---- 阶段五：文档 + 验收 ----
    doc_t = nid()
    push(doc_t, "用户文档与部署说明", "doc", P5, [integration],
         "P2", "用户手册 + 部署说明", "按手册可完成部署与演示")
    push(nid(), "交付验收评审", "review", P5, [doc_t, rollback],
         "P0", "验收结论", "对照 SRS 逐条验收，结论 pass")

    return tasks


if __name__ == "__main__":
    r = generate_requirement_doc(
        ["用户登录与注册模块", "数据看板与图表展示", "消息通知中心", "权限与角色管理"],
        title="运营管理平台")
    print(r["summary"])
    print("档位：", r["triage"]["level"], "| 角色：",
          [p["botName"] for p in r["participants"]])
    print("轮次：", len(r["rounds"]), "| 收敛：", r["consensus"]["method"])
    print("技术文档：", list(r["docs"]))
    print("写入门禁：", r["write_ok"], "| 一致性：", r["consistency"]["summary"],
          "| 冻结：", r["frozen"])
    print("\n--- 讨论轨迹（前 6 条）---")
    for t in r["trace"][:6]:
        print(f"  R{t['round']:02d} [{t['role']}] {t['summary']}")
    print("\n--- SRS 片段 ---")
    print("\n".join(r["doc"].splitlines()[:16]))
    p2 = parse_requirement_doc(r["doc"])
    assert len(p2["workitems"]) == len(r["workitems_preview"]), "解析不稳定"
    print("\n解析幂等性 OK；template_ok =", p2["template_ok"],
          "| 工作项 =", len(p2["workitems"]))
