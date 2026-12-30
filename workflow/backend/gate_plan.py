"""gate_plan.py — 由 AI 按项目风险决定「哪些节点需要 AI 自动评审」。

全阶段 AI 驱动：不再把 SRS / 设计 / 交付三个固定人工门写死在任务规划里，
也不要求人点击放行：
  · 真实模型读取 DesignSpec（项目目标、功能、业务规则、验收标准、非功能约束），
    自行判断哪些关键决策点需要复核、设什么评审角色、核对哪些证据、为什么需要；
  · 输出收敛为 1—4 个 AI 自动评审节点，锚定在 srs / design / code / test / delivery；
  · 未配置模型时给出按规格推导的基线方案，并明确标记 generated_by="baseline"，
    绝不冒充 AI 生成。

每个评审节点最终落到任务图时带：
  meta = {"gate": "ai", "gate_role": ..., "gate_checklist": [...],
          "gate_reason": ..., "gate_anchor": ..., "gate_generated_by": "llm|baseline"}
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

ANCHORS = ("srs", "design", "code", "test", "delivery")
MAX_GATES = 4


def _brief(spec: Dict[str, Any]) -> Dict[str, Any]:
    project = spec.get("project") if isinstance(spec.get("project"), dict) else {}
    features = []
    for f in (spec.get("features") or []):
        if not isinstance(f, dict):
            continue
        features.append({
            "key": f.get("key"),
            "label": f.get("label"),
            "desc": f.get("desc", ""),
            "business_rules": (f.get("business_rules") or [])[:6],
            "acceptance": (f.get("acceptance") or [])[:6],
            "review_notes": (f.get("review_notes") or [])[:4],
        })
    return {
        "project": {"name": project.get("name", ""), "goal": project.get("goal", "")},
        "features": features,
        "entities": [e.get("name") for e in (spec.get("entities") or [])
                     if isinstance(e, dict) and e.get("name")],
        "unsupported": (spec.get("unsupported") or [])[:6],
        "test_plan": len(spec.get("test_plan") or []),
    }


def _sanitize(raw: Any, spec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    items = raw.get("gates")
    if not isinstance(items, list) or not items:
        return None
    clean: List[Dict[str, Any]] = []
    seen = set()
    for g in items[:MAX_GATES + 2]:
        if not isinstance(g, dict):
            continue
        anchor = str(g.get("anchor") or "").strip().lower()
        if anchor not in ANCHORS or anchor in seen:
            continue
        name = str(g.get("name") or "").strip()[:40]
        role = str(g.get("role") or "").strip()[:20]
        dod = str(g.get("dod") or "").strip()[:140]
        reason = str(g.get("reason") or "").strip()[:140]
        checklist = [str(x).strip()[:40] for x in (g.get("checklist") or [])
                     if str(x).strip()][:5]
        if not name or not role:
            continue
        seen.add(anchor)
        clean.append({
            "anchor": anchor,
            "name": name,
            "role": role,
            "dod": dod or ("%s 核对通过，AI 自动放行" % name),
            "checklist": checklist or ["需求覆盖完整", "验收标准可核验", "风险已确认"],
            "reason": reason or "按项目关键决策点设置 AI 自动评审",
        })
    if not clean:
        return None
    # 交付门必须有且放在最后：确保任何项目都有最终 AI 验收关口
    if "delivery" not in seen:
        clean.append({
            "anchor": "delivery", "name": "AI 自动交付验收", "role": "AI 验收评审",
            "dod": "应用可运行、测试通过、交付包完整",
            "checklist": ["应用可启动", "主流程可用", "测试通过", "zip 可下载"],
            "reason": "最终交付前由 AI 自动核验可用性与完整性",
        })
    clean.sort(key=lambda x: ANCHORS.index(x["anchor"]))
    clean = clean[:MAX_GATES]
    # 截断后仍必须保留最终交付门
    if "delivery" not in {g["anchor"] for g in clean}:
        delivery = {
            "anchor": "delivery", "name": "AI 自动交付验收", "role": "AI 验收评审",
            "dod": "应用可运行、测试通过、交付包完整",
            "checklist": ["应用可启动", "主流程可用", "测试通过", "zip 可下载"],
            "reason": "最终交付前由 AI 自动核验可用性与完整性",
        }
        if clean:
            clean[-1] = delivery
        else:
            clean.append(delivery)
    return {"generated_by": "llm", "gates": clean}


def baseline(spec: Dict[str, Any]) -> Dict[str, Any]:
    """离线/模型不可用时按规格推导 AI 自动评审节点（不冒充 AI）。"""
    brief = _brief(spec)
    text = json.dumps(brief, ensure_ascii=False)
    labels = "、".join(str(f.get("label") or "") for f in brief["features"]) or "需求功能"
    gates: List[Dict[str, Any]] = [
        {
            "anchor": "design",
            "name": "AI 确认设计规格与业务规则",
            "role": "AI 技术评审",
            "dod": "实体、字段、动作与验收标准一致，覆盖：%s" % labels[:60],
            "checklist": ["实体字段合理", "动作覆盖全部需求", "边界与异常处理明确"],
            "reason": "编码前由 AI 核对规格与业务规则，避免返工",
        }
    ]
    sensitive = any(k in text for k in ("登录", "权限", "角色", "密码", "认证", "支付", "订单"))
    if sensitive:
        gates.append({
            "anchor": "test",
            "name": "AI 复核安全与核心业务流程",
            "role": "AI 安全评审",
            "dod": "认证/权限/关键业务动作通过真实测试与自动核验",
            "checklist": ["登录与权限校验有效", "失败提示不泄露敏感信息", "核心主流程可操作"],
            "reason": "项目涉及认证/权限等高风险规则，测试后由 AI 自动复核",
        })
    gates.append({
        "anchor": "delivery",
        "name": "AI 自动交付验收",
        "role": "AI 验收评审",
        "dod": "应用可运行、测试通过、交付包完整",
        "checklist": ["应用可启动", "主流程可用", "测试通过", "zip 可下载"],
        "reason": "最终交付前由 AI 自动核验可用性与完整性",
    })
    return {"generated_by": "baseline", "gates": gates}


def plan_gates(spec: Dict[str, Any], llm: Any = None, timeout: int = 60) -> Dict[str, Any]:
    """每个项目都通过 LLM 决定需要哪些 AI 自动评审节点；失败则如实标注基线方案。"""
    if llm is None:
        return baseline(spec)
    system = "你是资深软件工程流程架构师，只输出任务要求的 JSON 对象，不要复述输入，不要解释。"
    example = (
        '{"gates":[{"anchor":"design","name":"AI 确认设计规格",'
        '"role":"AI 技术评审","checklist":["核对项1","核对项2"],'
        '"dod":"完成判据","reason":"该项目的具体理由"}]}'
    )
    task = (
        "任务：根据下面的项目 DesignSpec，判断这条全 AI 研发流水线中哪些关键点需要 AI 自动评审复核，"
        "按需设 1—4 个评审节点，不要机械地每个阶段都加门，也不要照抄固定模板。\n"
        "输出格式（必须是合法 JSON，且顶层必须含 gates 字段）：\n" + example + "\n"
        "规则：\n"
        "1. anchor 只能取 srs / design / code / test / delivery，不可重复，最后一个必须是 delivery。\n"
        "2. 涉及登录、权限、资金、数据一致性或复杂业务规则的项目可增加 1—2 道门；"
        "简单项目只设 1—2 道，避免无意义评审。\n"
        "3. name / role / checklist / dod / reason 必须引用本项目的具体功能、实体或业务规则，"
        "禁止出现「人工」「等待人确认」等字眼，禁止套话。\n"
        "4. 只输出 JSON，不要 Markdown 代码块，不要重复项目规格。\n\n"
        "项目 DesignSpec：\n" + json.dumps(_brief(spec), ensure_ascii=False)
    )
    raw = ""
    for attempt in range(3):
        prompt = task if attempt == 0 else (
            task + "\n\n上一次输出不符合要求（未给出合法 gates JSON），请直接输出 {\"gates\":[...]}。"
        )
        try:
            if hasattr(llm, "generate_text"):
                raw = llm.generate_text(prompt, system=system, max_tokens=1800,
                                        timeout=timeout) or ""
            else:
                raw = llm.generate(prompt + "\n\n" + system) or ""
            m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw)
            candidates = [m.group(1)] if m else re.findall(r"\{[\s\S]*?\}", raw)
            for cand in candidates:
                try:
                    parsed = json.loads(cand)
                except Exception:  # noqa: BLE001
                    continue
                result = _sanitize(parsed, spec)
                if result:
                    return result
        except Exception:  # noqa: BLE001
            continue
    return baseline(spec)


def inject_gate_reason(plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """供审计/前端读取的审核节点生成摘要。"""
    p = plan or {}
    return {
        "generated_by": p.get("generated_by", "baseline"),
        "count": len(p.get("gates") or []),
        "anchors": [g.get("anchor") for g in (p.get("gates") or [])],
        "gates": p.get("gates") or [],
    }
