# -*- coding: utf-8 -*-
"""评审判据分离与问题分级（编排器质量门禁）。

借鉴的成熟编排器做法：
- MetaGPT「可执行反馈」：裁判是解释器/测试，而不是另一个 LLM 的自我反思；
- Anthropic 生成者/评估者分离：独立 evaluator 打分，并保留三态结论
  （pass / fail / unverifiable，无法核查时不折叠成失败）；
- ADK Maker-Checker：critic 按 checklist 判定，不合格才进入下一轮；
- CrewAI guardrail / OpenAI output guardrail：契约校验失败限次重试，
  且区分可重试与不可重试错误。

本模块的三条硬约定：
1. 确定性判据（编译、unittest、静态检查、schema）是硬门禁，
   LLM 判据不能推翻它；
2. LLM/评审判据只在确定性判据通过后运行，输出三态且必须带证据；
3. issue 分 runtime / spec / advisory 三类，只有 runtime 类 blocker
   才应该阻塞收敛；规格描述类与证据不足类如实入台账但不卡任务图。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

# 运行时真缺陷：解释器/测试/静态检查能给出可执行证据
RUNTIME_MARKERS = (
    "测试失败", "编译", "SyntaxError", "Traceback", "NameError",
    "AttributeError", "ImportError", "TypeError", "IndentationError",
    "未定义函数", "未定义的函数", "加载失败", "模块加载", "运行时",
    "异常", "500", "5xx", "接口", "契约", "静态检查", "unittest",
    "assert", "回归", "空指针", "字段丢失", "落库失败",
)
# 规格/文档描述类：评审意见说「没写清楚」，不是代码跑不起来
SPEC_MARKERS = (
    "未定义", "未提供", "未说明", "未描述", "未细化", "未明确",
    "文件中未", "设计规格", "详细设计", "文档中", "文档缺失",
    "缺少规格", "密码加密的具体算法", "锁定时间", "密钥管理方案",
    "需求描述", "验收标准未", "未列出", "未标注",
)
# 评审 Agent 的模板化意见：把主观臆断包装成「静态检查」，与解释器真实输出区分开。
# 这类意见没有 file/行号/堆栈，属于 Anthropic 三态里的 unverifiable。
REVIEW_TEMPLATE_MARKERS = (
    "建议：", "按证据修复", "缺陷 | 建议", "最小修复", "需求文档中",
    "但静态检查未提及", "静态检查报告显示", "静态检查表明",
    "静态检查显示", "静态检查发现", "这表明可能存在", "需要立即",
)
# 明确的可重试错误（临时性）与不可重试错误（业务硬错）
RETRYABLE_MARKERS = ("timeout", "timed out", "超时", "429", "502", "503",
                     "网络不可达", "temporarily unavailable", "余额不足")
NON_RETRYABLE_MARKERS = ("SyntaxError", "IndentationError", "契约",
                         "schema", "不可重试", "业务规则", "权限")


def _text(issue: Dict[str, Any]) -> str:
    return str(issue.get("text") or issue.get("title") or issue.get("trace")
               or issue.get("evidence") or "")


def classify_issue(issue: Dict[str, Any]) -> str:
    """把一条 issue 归为 runtime / spec / advisory。

    advisory 对应 Anthropic 的 unverifiable：证据不足、无法核查，
    既不驳回也不放行，如实留在台账里供人看。
    """
    t = _text(issue)
    level = str(issue.get("level") or issue.get("severity") or "").lower()
    # 评审模板意见优先：带「建议：/按证据修复/最小修复」的必是评审 Agent 输出，
    # 即使它带了 file 字段或写了「静态检查」字样，也不能冒充解释器证据。
    if any(k in t for k in REVIEW_TEMPLATE_MARKERS):
        return "spec" if any(k in t for k in SPEC_MARKERS) else "advisory"
    # 带 trace/test 的是解释器真实失败输出
    has_evidence = bool(issue.get("trace") or issue.get("test"))
    if has_evidence and any(k in t for k in RUNTIME_MARKERS):
        return "runtime"
    if any(k in t for k in RUNTIME_MARKERS):
        return "runtime"
    if any(k in t for k in SPEC_MARKERS):
        return "spec"
    if level in ("blocker", "error", "critical"):
        # 未命中任何特征的高等级问题：证据不足，归入 unverifiable
        return "advisory"
    return "advisory"


def runtime_blockers(issues: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """真正应该阻塞收敛的问题：高等级且被判为运行时缺陷。"""
    out = []
    for i in issues or []:
        lvl = str(i.get("level") or i.get("severity") or "").lower()
        if lvl in ("blocker", "error", "critical") and classify_issue(i) == "runtime":
            out.append(i)
    return out


def breakdown(issues: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """分级汇总，供 manifest /api/state 展示。"""
    items = list(issues or [])
    by_class: Dict[str, int] = {}
    by_level: Dict[str, int] = {}
    for i in items:
        c = classify_issue(i)
        by_class[c] = by_class.get(c, 0) + 1
        lv = str(i.get("level") or "").lower()
        by_level[lv] = by_level.get(lv, 0) + 1
    rb = runtime_blockers(items)
    return {
        "total": len(items),
        "by_class": by_class,
        "by_level": by_level,
        "runtime_blockers": len(rb),
        "blocking": bool(rb),
        "policy": ("只有 runtime 类 blocker 阻塞收敛；spec 类属规格描述缺失，"
                   "advisory 类属证据不足未核查，均如实入台账但不卡任务图"),
    }


def retry_policy(error_text: str) -> str:
    """区分可重试 / 不可重试错误（Temporal RetryPolicy / Dify 错误分支）。"""
    t = str(error_text or "")
    if any(k in t for k in NON_RETRYABLE_MARKERS):
        return "non_retryable"
    if any(k.lower() in t.lower() for k in RETRYABLE_MARKERS):
        return "retryable"
    return "unknown"


def deterministic_verdict(root: str, scope: str = "all") -> Dict[str, Any]:
    """确定性判据：编译/静态检查 + unittest，裁判是解释器而非 LLM。"""
    evidence: List[str] = []
    try:
        import codegen
        review = codegen.review_code(root) or {}
        for i in (review.get("issues") or []):
            if str(i.get("level") or "").lower() == "blocker":
                evidence.append("静态检查: " + str(i.get("text") or "")[:200])
    except Exception as e:  # noqa: BLE001
        return {"state": "unverifiable", "evidence": ["静态检查不可用: %s" % e]}
    try:
        import test_runner
        tr = test_runner.run_tests(root, scope) or {}
        if tr.get("failed"):
            for f in (tr.get("failures") or [])[:10]:
                evidence.append("测试失败: %s %s" % (
                    f.get("test", ""), str(f.get("trace") or "")[:200]))
    except Exception as e:  # noqa: BLE001
        return {"state": "unverifiable", "evidence": evidence + ["测试不可用: %s" % e]}
    return {"state": "fail" if evidence else "pass",
            "evidence": evidence,
            "total": len(evidence)}


def llm_verdict(issues: Iterable[Dict[str, Any]],
                spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """LLM/评审判据：三态结论，且不能推翻确定性失败。"""
    items = list(issues or [])
    d = breakdown(items)
    if d["runtime_blockers"]:
        state = "fail"
    elif any(classify_issue(i) == "spec" or classify_issue(i) == "advisory"
             for i in items):
        state = "unverifiable"
    else:
        state = "pass"
    return {"state": state, "breakdown": d,
            "evidence": [str(i.get("text") or "")[:160] for i in items[:5]]}


def combined_verdict(root: str, issues: Iterable[Dict[str, Any]],
                     spec: Optional[Dict[str, Any]] = None,
                     scope: str = "all") -> Dict[str, Any]:
    """组合判据：确定性失败优先，LLM 判据不能覆盖它。"""
    det = deterministic_verdict(root, scope)
    llm = llm_verdict(issues, spec)
    state = "fail" if det["state"] == "fail" else (
        "unverifiable" if det["state"] == "unverifiable" else llm["state"])
    return {"state": state, "deterministic": det, "llm": llm,
            "blocking": bool(llm["breakdown"]["runtime_blockers"]),
            "breakdown": llm["breakdown"]}


if __name__ == "__main__":
    import json
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else "artifacts/final_project/project_manifest.json"
    doc = json.load(open(p, encoding="utf-8"))
    print(json.dumps(breakdown(doc.get("issues") or []), ensure_ascii=False, indent=1))
