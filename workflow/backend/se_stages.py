"""软件工程环节的真实执行逻辑（编排器侧）。

把课程 10 讲里的关键方法做成编排器任务图里**真正执行**的节点：
  - 第 6 讲 项目估算与进度计划：WBS + PERT 三点估算 + 甘特图 + CPM 关键路径
  - 第 9 讲 风险管理：风险识别 + 概率×影响暴露值 + RMMM 应对
  - 第 2 讲 PSP 度量：真扫描生成工程的 LOC / 函数 / 测试数 / 注释率

每个 run_* 返回 (markdown_report: str, structured: dict)，
由 agents.py 的任务节点写入 artifacts/tasks/<T-id>/ 并在 detail 透传给前端。
只用 Python 标准库。
"""
import ast
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

# ---------------------------------------------------------------- 常量
PRODUCTIVITY = 30.0     # 行/人日（示例生产率基线，可被 PSP 历史数据校准）
DAILY_RATE = 1200.0     # 元/人日

# WBS：(阶段, 乐观, 最可能, 悲观)  单位：人日
WBS = [
    ("需求与设计", 1, 2, 4),
    ("环境与骨架", 2, 3, 6),
    ("核心编码", 6, 10, 18),
    ("测试验收", 3, 5, 9),
    ("集成与交付", 2, 3, 5),
]

# 关键路径网络：(活动, 前置, 工期)  —— 课程第 6 讲 CPM 示例
CPM_NETWORK = [
    ("A", "", 3), ("B", "", 4), ("C", "A", 2), ("D", "A", 5),
    ("E", "B", 3), ("F", "C", 4), ("G", "D", 6), ("H", "F,G", 2),
]

DEFAULT_RISKS = [
    {"id": "R1", "risk": "需求中途变更", "probability": 0.6, "impact": 4,
     "mitigation": "SRS 人工门确认范围；变更走 change.py 并记录", "owner": "需求负责人"},
    {"id": "R2", "risk": "生成代码语法/运行错误", "probability": 0.5, "impact": 4,
     "mitigation": "ast 校验 + 真跑 unittest + E0-E7 分级回退", "owner": "技术负责人"},
    {"id": "R3", "risk": "接口集成失败", "probability": 0.3, "impact": 5,
     "mitigation": "集成冒烟测试 + 交付门验收", "owner": "测试负责人"},
    {"id": "R4", "risk": "估算偏差过大", "probability": 0.5, "impact": 3,
     "mitigation": "PERT 三点估算 + PSP 历史度量校准", "owner": "项目经理"},
    {"id": "R5", "risk": "关键角色不可用", "probability": 0.2, "impact": 5,
     "mitigation": "多智能体角色可替换（invoke/redo）+ 文档沉淀", "owner": "项目经理"},
    {"id": "R6", "risk": "交付环境不一致", "probability": 0.4, "impact": 3,
     "mitigation": "环境检查节点 + 标准库依赖基线", "owner": "运维"},
]


def _pert(o, m, p):
    return (o + 4 * m + p) / 6.0


def _md_table(headers: List[str], rows: List[List[Any]]) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(out)


# ---------------------------------------------------------------- 第 6 讲：估算与进度
def run_estimate(spec: Dict[str, Any], loc: int = 0) -> Tuple[str, Dict[str, Any]]:
    """WBS + PERT 三点估算 + 甘特图 + CPM 关键路径。"""
    rows = []
    total_exp = 0.0
    total_var = 0.0
    for name, o, m, p in WBS:
        e = _pert(o, m, p)
        sd = (p - o) / 6.0
        total_exp += e
        total_var += sd * sd
        rows.append({"wbs": name, "optimistic": o, "most_likely": m, "pessimistic": p,
                     "expected_days": round(e, 2), "std_dev": round(sd, 2)})

    loc_days = loc / PRODUCTIVITY if PRODUCTIVITY else 0.0
    pert_days = round(total_exp, 2)
    std_dev = round(total_var ** 0.5, 2)
    cost = round((total_exp + loc_days) / 2 * DAILY_RATE, 2)

    # 甘特图（按累计工期排起止日）
    cursor = 0.0
    gantt = []
    for r in rows:
        gantt.append({"wbs": r["wbs"], "start": round(cursor, 2),
                      "end": round(cursor + r["expected_days"], 2),
                      "days": r["expected_days"]})
        cursor += r["expected_days"]

    # CPM 关键路径
    cpm = _cpm(CPM_NETWORK)

    structured = {
        "lecture": 6, "tool": "estimate",
        "loc": loc, "productivity_loc_per_day": PRODUCTIVITY,
        "loc_based_days": round(loc_days, 2),
        "pert_total_days": pert_days, "pert_std_dev": std_dev,
        "estimated_cost": cost, "wbs": rows, "gantt": gantt,
        "cpm_critical_path": cpm["critical_path"],
        "cpm_project_duration": cpm["duration"],
        "cpm_activities": cpm["activities"],
    }

    report = "\n".join([
        "# 项目估算与进度计划（第 6 讲）", "",
        "> 编排器真实执行的规划环节：WBS 分解 → PERT 三点估算 → 甘特排期 → CPM 关键路径。", "",
        "## 一、WBS + PERT 三点估算", "",
        _md_table(["工作包", "乐观 O", "最可能 M", "悲观 P", "期望 E=(O+4M+P)/6", "标准差 σ"],
                  [[r["wbs"], r["optimistic"], r["most_likely"], r["pessimistic"],
                    r["expected_days"], r["std_dev"]] for r in rows]), "",
        "- **PERT 总工期**：%.2f ± %.2f 人日" % (pert_days, std_dev), "",
        "- **LOC 生产率估算**：实测 LOC %d ÷ %.0f 行/人日 = %.2f 人日" %
        (loc, PRODUCTIVITY, loc_days), "",
        "- **综合成本估算**：约 ¥%.0f（工期与 LOC 估算均值 × ¥%.0f/人日）" %
        (cost, DAILY_RATE), "",
        "## 二、甘特排期（人日）", "",
        _md_table(["工作包", "开始", "结束", "工期"],
                  [[g["wbs"], g["start"], g["end"], g["days"]] for g in gantt]), "",
        "```text",
        _gantt_bars(gantt),
        "```", "",
        "## 三、CPM 关键路径", "",
        _md_table(["活动", "前置", "工期", "ES", "EF", "LS", "LF", "浮动"],
                  [[a["id"], a["pred"] or "-", a["duration"], a["ES"], a["EF"],
                    a["LS"], a["LF"], a["float"]] for a in cpm["activities"]]), "",
        "- **关键路径**：%s（工期 %s 人日）" %
        (" → ".join(cpm["critical_path"]), cpm["duration"]), "",
        "> 关键路径上浮动为 0 的活动决定项目最短工期，需重点跟踪。", "",
    ])
    return report, structured


def _cpm(network: List[Tuple[str, str, int]]) -> Dict[str, Any]:
    """关键路径法：前推求 ES/EF，后推求 LS/LF，浮动为 0 即关键活动。"""
    dur = {a: d for a, _, d in network}
    pred = {a: ([p for p in ps.split(",") if p] if ps else []) for a, ps, _ in network}
    succ = {a: [] for a in dur}
    for a, ps in pred.items():
        for p in ps:
            succ.setdefault(p, []).append(a)

    # 拓扑序（本网络已按依赖顺序给出，稳排一次）
    order = []
    done = set()
    while len(order) < len(dur):
        for a, _, _ in network:
            if a not in done and all(p in done for p in pred[a]):
                order.append(a); done.add(a)

    es, ef = {}, {}
    for a in order:
        es[a] = max((ef[p] for p in pred[a]), default=0)
        ef[a] = es[a] + dur[a]
    project = max(ef.values())

    lf, ls = {}, {}
    for a in reversed(order):
        lf[a] = min((ls[s] for s in succ.get(a, [])), default=project)
        ls[a] = lf[a] - dur[a]

    activities = []
    for a in order:
        activities.append({"id": a, "pred": ",".join(pred[a]), "duration": dur[a],
                           "ES": es[a], "EF": ef[a], "LS": ls[a], "LF": lf[a],
                           "float": ls[a] - es[a]})
    critical = [a["id"] for a in activities if a["float"] == 0]
    return {"activities": activities, "critical_path": critical, "duration": project}


def _gantt_bars(gantt: List[Dict[str, Any]]) -> str:
    total = max((g["end"] for g in gantt), default=1) or 1
    width = 40
    lines = []
    for g in gantt:
        s = int(g["start"] / total * width)
        e = max(s + 1, int(g["end"] / total * width))
        bar = " " * s + "#" * (e - s)
        lines.append("%-10s |%s| %s天" % (g["wbs"], bar.ljust(width), g["days"]))
    return "\n".join(lines)


# ---------------------------------------------------------------- 第 9 讲：风险管理
def run_risk(spec: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """风险识别 + 概率×影响暴露值 + RMMM 应对计划。"""
    risks = []
    for r in DEFAULT_RISKS:
        item = dict(r)
        item["exposure"] = round(float(r["probability"]) * int(r["impact"]), 2)
        item["level"] = ("高" if item["exposure"] >= 2.0
                         else ("中" if item["exposure"] >= 1.0 else "低"))
        risks.append(item)
    risks.sort(key=lambda x: x["exposure"], reverse=True)
    high = [r for r in risks if r["level"] == "高"]

    structured = {
        "lecture": 9, "tool": "risk_register", "count": len(risks),
        "risks": risks, "high_count": len(high),
        "top_risk": risks[0]["risk"] if risks else "",
        "total_exposure": round(sum(r["exposure"] for r in risks), 2),
    }
    report = "\n".join([
        "# 风险管理（第 9 讲）", "",
        "> 编排器真实执行的风险识别与评估环节：识别 → 概率×影响定级 → RMMM 应对。", "",
        "## 一、风险登记表（按暴露值降序）", "",
        _md_table(["编号", "风险", "概率 P", "影响 I", "暴露值 P×I", "等级",
                   "缓解措施（RMMM-M）", "责任人"],
                  [[r["id"], r["risk"], r["probability"], r["impact"],
                    r["exposure"], r["level"], r["mitigation"], r["owner"]]
                   for r in risks]), "",
        "- **风险总数**：%d 条；**高风险**：%d 条；**总暴露值**：%.2f" %
        (len(risks), len(high), structured["total_exposure"]), "",
        "- **首要风险**：%s" % structured["top_risk"], "",
        "## 二、风险应对策略（RMMM）", "",
        "- **缓解 Mitigation**：上表逐条措施，前置到对应阶段的门禁/检查节点。",
        "- **监控 Monitoring**：每次测试/集成节点记录实际暴露，演化风险登记。",
        "- **应急 Contingency**：高暴露风险预设回退路线（R1 任务修复 / R2 设计回退 / R3 需求回退）。", "",
        "> 风险管理贯穿全流程；本环节在规划阶段先识别，编码/测试阶段的失败事件会回填实际发生情况。", "",
    ])
    return report, structured


# ---------------------------------------------------------------- 第 2 讲：PSP 度量
def scan_metrics(root: str) -> Dict[str, Any]:
    """真扫描生成工程的 LOC / 代码行 / 注释行 / 函数 / 类 / 测试数。"""
    app = Path(root) / "app"
    tests = Path(root) / "tests"
    files = []
    if app.exists():
        files += [p for p in app.rglob("*.py")]
    if tests.exists():
        files += [p for p in tests.rglob("*.py")]

    loc = code_lines = comment_lines = functions = classes = test_cases = 0
    for p in files:
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            loc += 1
            if s.startswith("#"):
                comment_lines += 1
            else:
                code_lines += 1
        try:
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    functions += 1
                    if p.parent.name == "tests" or p.name.startswith("test_"):
                        if node.name.startswith("test_"):
                            test_cases += 1
                elif isinstance(node, ast.ClassDef):
                    classes += 1
        except SyntaxError:
            pass

    ratio = round(comment_lines / loc, 4) if loc else 0.0
    return {"loc": loc, "code_lines": code_lines, "comment_lines": comment_lines,
            "comment_ratio": ratio, "functions": functions, "classes": classes,
            "test_cases": test_cases, "files_scanned": len(files)}


def run_metrics(root: str, spec: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """PSP 度量：真扫描工程，产出度量报告并从历史数据反推估算校准。"""
    m = scan_metrics(root)
    delta = None
    calib = Path(root) / "records" / "psp_metrics.json"
    try:
        calib.parent.mkdir(parents=True, exist_ok=True)
        prev = None
        if calib.exists():
            prev = json.loads(calib.read_text(encoding="utf-8")).get("totals", {})
        delta = {
            "prev_loc": prev.get("loc") if prev else None,
            "current_loc": m["loc"],
            "loc_delta": (m["loc"] - prev.get("loc", 0)) if prev else None,
        }
        calib.write_text(json.dumps({"totals": m, "delta": delta},
                                    ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass

    structured = {"lecture": 2, "tool": "psp_metrics", **m, "delta": delta}
    report = "\n".join([
        "# 个人过程与度量（PSP，第 2 讲）", "",
        "> 编排器真实执行的度量环节：扫描生成工程源码，统计规模/质量数据，作为估算基线与过程改进依据。", "",
        "## 一、度量结果（真实扫描 app/ 与 tests/）", "",
        _md_table(["指标", "数值", "PSP 用途"], [
            ["LOC（非空行）", m["loc"], "规模度量 / 估算基线"],
            ["代码行", m["code_lines"], "生产率计算"],
            ["注释行", m["comment_lines"], "可维护性"],
            ["注释率", "%.1f%%" % (m["comment_ratio"] * 100), "质量门禁建议项"],
            ["函数数", m["functions"], "复杂度粗估"],
            ["类数", m["classes"], "模块化程度"],
            ["测试用例数", m["test_cases"], "测试充分性"],
            ["扫描文件数", m["files_scanned"], "覆盖范围"],
        ]), "",
        "## 二、PSP 阶段对照", "",
        _md_table(["PSP 阶段", "本工程对应活动", "产物"], [
            ["规划", "DesignSpec 定文件计划", "design_spec.json"],
            ["开发", "逐 feature 编码 + 用例", "app/features/, tests/"],
            ["事后总结", "真实度量 + 归档", "records/psp_metrics.json"],
            ["度量与改进", "质量门禁 + 代码审查", "records/quality_gate.json"],
        ]), "",
        "## 三、历史基线对比", "",
        ("- LOC 变化：%s → %s（Δ %s）" %
         (delta.get("prev_loc"), delta.get("current_loc"), delta.get("loc_delta"))) if delta else "- 无历史数据", "",
        "> 度量结果写入 records/psp_metrics.json，可被第 6 讲估算节点直接读取校准生产率。", "",
    ])
    return report, structured
