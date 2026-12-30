# -*- coding: utf-8 -*-
"""engineering_practices.py — 把软件工程 10 讲的方法落到"生成的应用"里。

设计目标（对应课程 10 讲）：
  1 软件工程本质/质量/缺陷成本 → 质量目标 + tools/quality_gate.py 质量门禁
  2 个人技术与流程(PSP/度量)    → tools/psp_metrics.py（真统计 LOC/函数/测试/注释率）
  3 代码规范与审查+增量迭代     → 规范文档 + tools/code_review.py（真静态检查）
  4 软件团队与开发流程          → 角色 RACI + 过程模型选择说明
  5 需求和设计                  → FR/AC/设计/测试 追溯矩阵（从 DesignSpec 真实生成）
  6 项目估算和进度计划          → tools/estimate.py（COCOMO 简化 + PERT 三点估算）+ 甘特图
  7 评审技术                    → FTR 评审检查单 + 缺陷放大记录
  8 测试                        → 测试矩阵（从 test_plan 真实生成）+ Bug 生命周期
  9 风险管理                    → tools/risk_register.py（风险暴露 prob×impact + RMMM）
  10 软件集成与交付             → Makefile + .github/workflows/ci.yml（真 CI 配置）

所有 tools/*.py 只用 Python 标准库，能在生成工程里独立运行；文档中的实体/API/
测试用例均来自真实 DesignSpec，不写空话。本模块由 doc 任务节点调用，两条路径共用。
"""
import json
import os
import time
from typing import Any, Dict, List

LECTURES = [
    ("01", "软件工程本质与质量", "质量目标 + 缺陷成本 + 质量门禁"),
    ("02", "个人技术与流程", "PSP 度量脚本 + 度量记录"),
    ("03", "代码规范与审查 · 增量迭代", "编码规范 + 静态审查工具"),
    ("04", "软件团队与开发流程", "角色分工 RACI + 过程模型"),
    ("05", "需求和设计", "FR/AC → 设计 → 测试 追溯矩阵"),
    ("06", "项目估算和进度计划", "WBS + LOC 估算 + PERT + 甘特图"),
    ("07", "评审技术", "FTR 检查单 + 缺陷放大记录"),
    ("08", "测试", "测试矩阵 + Bug 生命周期"),
    ("09", "风险管理", "风险登记表 + 风险暴露计算"),
    ("10", "软件集成与交付", "Makefile + CI 流水线"),
]


def _write(root: str, rel: str, content: str) -> str:
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return rel.replace("\\", "/")


def _md_table(headers: List[str], rows: List[List[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 可运行工具脚本（标准库，属于生成工程的一部分）
# ---------------------------------------------------------------------------
PSP_METRICS = r'''#!/usr/bin/env python3
"""PSP 度量：统计本工程规模/结构/测试/注释率（标准库，独立可运行）。"""
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def scan():
    data = {"tool": "psp_metrics", "modules": [], "totals": {}}
    for base in ("app", "tests"):
        for p in sorted((ROOT / base).rglob("*.py")):
            text = p.read_text(encoding="utf-8")
            lines = text.splitlines()
            code = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
            comment = [ln for ln in lines if ln.strip().startswith("#")]
            try:
                tree = ast.parse(text)
                funcs = [n.name for n in ast.walk(tree)
                         if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                classes = [n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
                docs = sum(1 for n in ast.walk(tree)
                           if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef))
                           and ast.get_docstring(n))
            except SyntaxError:
                funcs, classes, docs = [], [], 0
            data["modules"].append({
                "path": str(p.relative_to(ROOT)).replace("\\", "/"),
                "loc": len(lines), "code_lines": len(code), "comment_lines": len(comment),
                "functions": len(funcs), "classes": len(classes), "docstrings": docs,
            })
    mods = data["modules"]
    test_cases = 0
    for p in (ROOT / "tests").glob("test_*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
            test_cases += sum(1 for n in ast.walk(tree)
                              if isinstance(n, ast.FunctionDef) and n.name.startswith("test_"))
        except SyntaxError:
            pass
    code_lines = sum(m["code_lines"] for m in mods)
    comment_lines = sum(m["comment_lines"] + m["docstrings"] for m in mods)
    data["totals"] = {
        "files": len(mods), "loc": sum(m["loc"] for m in mods),
        "code_lines": code_lines, "comment_lines": comment_lines,
        "comment_ratio": round(comment_lines / max(code_lines + comment_lines, 1), 3),
        "functions": sum(m["functions"] for m in mods),
        "classes": sum(m["classes"] for m in mods),
        "test_files": len([m for m in mods if m["path"].startswith("tests/")]),
        "test_cases": test_cases,
    }
    return data


if __name__ == "__main__":
    result = scan()
    out = ROOT / "records" / "psp_metrics.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PSP 度量已写入", out.relative_to(ROOT))
    print(json.dumps(result["totals"], ensure_ascii=False, indent=2))
'''

QUALITY_GATE = r'''#!/usr/bin/env python3
"""质量门禁：注释率、命名、测试数量、行长度（标准库，独立可运行）。

分两类结果：
  - blocking（阻断项）：语法错误、测试用例不足 —— 失败退出码 1；
  - advisory（建议项）：注释率、命名、超长行 —— 仅报告，不阻断。
体现"缺陷分级"思想：不是所有问题都同等严重。
可用 `make quality` 调用。
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from psp_metrics import scan  # noqa: E402

MIN_COMMENT_RATIO = 0.05
MAX_LINE_LEN = 140
MIN_TEST_CASES = 3


def check():
    metrics = scan()["totals"]
    checks = []

    def add(name, ok, detail, blocking=False):
        checks.append({"name": name, "ok": bool(ok), "detail": detail,
                       "blocking": blocking})

    syntax_errors = []
    naming = []
    long_lines = []
    for p in (ROOT / "app").rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError as e:
            syntax_errors.append("%s:%s" % (p.name, e.lineno))
            continue
        for node in ast.walk(tree):
            # do_GET 等是 HTTP 框架约定的方法名，属合法例外
            if isinstance(node, ast.FunctionDef) and node.name != "__init__":
                if not re.fullmatch(r"_?[a-z][a-z0-9_]*|do_[A-Z]+", node.name):
                    naming.append("%s: %s" % (p.name, node.name))
            if isinstance(node, ast.ClassDef):
                if not re.fullmatch(r"[A-Z][A-Za-z0-9]*", node.name):
                    naming.append("%s: %s" % (p.name, node.name))
        for i, line in enumerate(text.splitlines(), 1):
            if len(line) > MAX_LINE_LEN:
                long_lines.append("%s:%d(%d字符)" % (p.name, i, len(line)))

    add("语法可编译", not syntax_errors,
        "；".join(syntax_errors[:5]) if syntax_errors else "全部通过", blocking=True)
    add("测试用例 >= %d" % MIN_TEST_CASES, metrics["test_cases"] >= MIN_TEST_CASES,
        "实测 %d 个" % metrics["test_cases"], blocking=True)
    add("注释率 >= %d%%" % (MIN_COMMENT_RATIO * 100),
        metrics["comment_ratio"] >= MIN_COMMENT_RATIO,
        "实测 %.1f%%" % (metrics["comment_ratio"] * 100))
    add("命名规范", not naming,
        "；".join(naming[:5]) if naming else "全部符合")
    add("行长度 <= %d" % MAX_LINE_LEN, not long_lines,
        "；".join(long_lines[:3]) if long_lines else "全部符合")

    passed = all(c["ok"] for c in checks if c["blocking"])
    return {"passed": passed, "checks": checks, "metrics": metrics}


if __name__ == "__main__":
    result = check()
    print("质量门禁：", "PASS" if result["passed"] else "FAIL", "（阻断项）")
    for c in result["checks"]:
        tag = "阻断" if c["blocking"] else "建议"
        print("  [%s][%s] %s：%s" % ("OK" if c["ok"] else "NG", tag,
                                     c["name"], c["detail"]))
    sys.exit(0 if result["passed"] else 1)
'''

CODE_REVIEW = r'''#!/usr/bin/env python3
"""代码审查辅助：语法、docstring、宽泛 except、调试残留（标准库，独立可运行）。"""
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def review():
    issues = []
    files = []
    for base in ("app", "tests"):
        for p in sorted((ROOT / base).rglob("*.py")):
            files.append(str(p.relative_to(ROOT)).replace("\\", "/"))
            text = p.read_text(encoding="utf-8")
            try:
                tree = ast.parse(text)
            except SyntaxError as e:
                issues.append({"file": p.name, "line": e.lineno or 0,
                               "type": "syntax", "msg": str(e)})
                continue
            if not ast.get_docstring(tree):
                issues.append({"file": p.name, "line": 1,
                               "type": "docstring", "msg": "模块缺少 docstring"})
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    issues.append({"file": p.name, "line": node.lineno,
                                   "type": "bare-except", "msg": "宽泛 except，建议指明异常类型"})
            for i, line in enumerate(text.splitlines(), 1):
                if "breakpoint()" in line or "pdb.set_trace" in line:
                    issues.append({"file": p.name, "line": i,
                                   "type": "debug", "msg": "存在调试残留"})
    return {"files_reviewed": len(files), "issue_count": len(issues), "issues": issues}


if __name__ == "__main__":
    result = review()
    out = ROOT / "records" / "code_review.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("审查 %d 个文件，发现 %d 条问题 -> %s" %
          (result["files_reviewed"], result["issue_count"], out.relative_to(ROOT)))
    for it in result["issues"][:20]:
        print("  %s:%s [%s] %s" % (it["file"], it["line"], it["type"], it["msg"]))
'''

ESTIMATE = r'''#!/usr/bin/env python3
"""项目估算：LOC 生产率估算 + PERT 三点估算 + WBS（标准库，独立可运行）。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRODUCTIVITY = 30.0          # 行/人日（示例基线，可按团队历史数据调整）
DAILY_RATE = 1200.0          # 元/人日（示例基线）

WBS = [
    ("需求与设计", 1, 2, 4),
    ("环境与骨架", 2, 3, 6),
    ("核心编码", 6, 10, 18),
    ("测试验收", 3, 5, 9),
    ("集成与交付", 2, 3, 5),
]


def pert(o, m, p):
    return (o + 4 * m + p) / 6.0


def estimate():
    metrics_path = ROOT / "records" / "psp_metrics.json"
    if metrics_path.exists():
        loc = json.loads(metrics_path.read_text(encoding="utf-8"))["totals"]["loc"]
        loc_source = "psp_metrics.json"
    else:
        loc = 0
        loc_source = "未找到度量文件，请先运行 tools/psp_metrics.py"
    loc_days = loc / PRODUCTIVITY if PRODUCTIVITY else 0
    rows = []
    total_exp = 0.0
    total_var = 0.0
    for name, o, m, p in WBS:
        e = pert(o, m, p)
        sd = (p - o) / 6.0
        total_exp += e
        total_var += sd * sd
        rows.append({"wbs": name, "optimistic": o, "most_likely": m,
                     "pessimistic": p, "expected_days": round(e, 2),
                     "std_dev": round(sd, 2)})
    return {
        "tool": "estimate", "loc": loc, "loc_source": loc_source,
        "productivity_loc_per_day": PRODUCTIVITY,
        "loc_based_days": round(loc_days, 2),
        "pert_total_days": round(total_exp, 2),
        "pert_std_dev": round(total_var ** 0.5, 2),
        "estimated_cost": round((total_exp + loc_days) / 2 * DAILY_RATE, 2),
        "wbs": rows,
    }


if __name__ == "__main__":
    result = estimate()
    out = ROOT / "records" / "estimate.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("WBS / PERT 估算已写入", out.relative_to(ROOT))
    print("LOC=%d  代码估算=%.1f人日  PERT=%.1f±%.1f人日  成本≈¥%.0f" %
          (result["loc"], result["loc_based_days"], result["pert_total_days"],
           result["pert_std_dev"], result["estimated_cost"]))
    for r in result["wbs"]:
        print("  %-10s 期望 %.2f 天 (±%.2f)" % (r["wbs"], r["expected_days"], r["std_dev"]))
'''

TEST_MATRIX_TOOL = r'''#!/usr/bin/env python3
"""测试矩阵生成器：从 DesignSpec + tests/ 汇总当前测试覆盖（标准库，独立可运行）。

对应第 8 讲：黑盒/白盒、功能/非功能、负向用例、测试矩阵、Bug 严重性。
"""
import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_spec():
    p = ROOT / "design_spec.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _cases_from_tests():
    rows = []
    for p in sorted((ROOT / "tests").glob("test_*.py")):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                continue
            name = node.name.lower()
            if any(k in name for k in ("reject", "invalid", "empty", "error")):
                kind = "负向 / 异常"
            elif any(k in name for k in ("http", "integration", "smoke")):
                kind = "集成 / 冒烟"
            else:
                kind = "黑盒 / 功能"
            rows.append([p.name, node.name, kind, "自动"])
    return rows


def main():
    spec = _load_spec()
    rows = _cases_from_tests()
    for plan in spec.get("test_plan", []) or []:
        scope = plan.get("scope", "")
        for case in plan.get("cases", []) or []:
            rows.append(["DesignSpec:" + scope, case, "黑盒 / 功能（计划）", "待核对"])
    print("测试矩阵 · 第8讲 Testing")
    print("-" * 68)
    print("| 来源 | 用例 | 类型 | 状态 |")
    print("| --- | --- | --- | --- |")
    for r in rows:
        print("| %s | %s | %s | %s |" % tuple(r))
    print()
    print("非功能测试（课程 P25，需手工/专项执行）：")
    for name in ("Stress/Load", "Performance", "Security", "Usability",
                 "Compatibility", "Configuration", "Accessibility", "Localization"):
        print("  - " + name)
    print()
    print("Bug 严重性：Sev1 崩溃/数据丢失/阻塞主功能；Sev2 阻塞部分功能；Sev3 轻微。")
    print("Bug 三要素：症状(Symptom) / 程序错误(Fault) / 根本原因(Root Cause)。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


RISK_REGISTER = r'''#!/usr/bin/env python3
"""风险登记表：概率×影响=风险暴露，按暴露排序并给出 RMMM 缓解措施。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RISKS = [
    {"id": "R1", "risk": "需求中途变更", "probability": 0.6, "impact": 4,
     "mitigation": "SRS 人工门确认范围；变更走 change.py 并记录", "owner": "需求负责人"},
    {"id": "R2", "risk": "生成代码语法/运行错误", "probability": 0.5, "impact": 4,
     "mitigation": "ast.parse 校验 + 真跑 unittest + E0-E7 分级回退", "owner": "技术负责人"},
    {"id": "R3", "risk": "接口集成失败", "probability": 0.3, "impact": 5,
     "mitigation": "集成冒烟测试 + finalizer 交付门", "owner": "测试负责人"},
    {"id": "R4", "risk": "估算偏差过大", "probability": 0.5, "impact": 3,
     "mitigation": "PERT 三点估算 + PSP 历史度量校准生产率", "owner": "项目经理"},
    {"id": "R5", "risk": "关键人员不可用", "probability": 0.2, "impact": 5,
     "mitigation": "多智能体角色可替换（invoke/redo）+ 文档沉淀", "owner": "项目经理"},
    {"id": "R6", "risk": "交付环境不一致", "probability": 0.4, "impact": 3,
     "mitigation": "T-004 环境检查 + 标准库依赖基线", "owner": "运维"},
]


def load_risks():
    p = ROOT / "records" / "risk_register.json"
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        return data.get("risks", DEFAULT_RISKS)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"risks": DEFAULT_RISKS}, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return DEFAULT_RISKS


def analyze():
    risks = load_risks()
    for r in risks:
        r["exposure"] = round(float(r["probability"]) * int(r["impact"]), 2)
        r["level"] = "高" if r["exposure"] >= 2.0 else ("中" if r["exposure"] >= 1.0 else "低")
    risks.sort(key=lambda x: x["exposure"], reverse=True)
    return {"tool": "risk_register", "count": len(risks), "risks": risks}


if __name__ == "__main__":
    result = analyze()
    print("风险登记表（按暴露值排序）  共 %d 条" % result["count"])
    for r in result["risks"]:
        print("  [%s] %-4s 暴露 %.2f  P=%.2f I=%d  %s" %
              (r["level"], r["id"], r["exposure"], r["probability"], r["impact"], r["risk"]))
'''

MAKEFILE = r'''# 生成工程的常用命令（对应软件工程 10 讲实践）
.PHONY: run test quality review metrics estimate cpm risk review-metrics test-matrix pairwise align package ci

run:
	python main.py

test:
	python -m unittest discover -s tests -v

metrics:  # 第2讲 PSP 度量
	python tools/psp_metrics.py

quality:  # 第1讲 质量门禁
	python tools/quality_gate.py

review:  # 第3讲 代码审查
	python tools/code_review.py

estimate:  # 第6讲 估算
	python tools/estimate.py

cpm:  # 第6讲 关键路径（前推/后推/浮动）
	python tools/cpm.py --demo

risk:  # 第9讲 风险管理
	python tools/risk_register.py

review-metrics:  # 第7讲 评审度量/缺陷放大/SDR
	python tools/review_metrics.py --demo

test-matrix:  # 第8讲 测试矩阵
	python tools/test_matrix.py

pairwise:  # 第8讲 Pairwise 两两组合
	python tools/pairwise.py --demo

align:  # 逐项对齐清单自检（打印命令见 00-逐项对齐清单.md）
	@echo "见 docs/engineering/00-逐项对齐清单.md"

package:  # 第10讲 交付打包
	python -c "import shutil; shutil.make_archive('dist/app', 'zip', '.')"

ci: test quality review  # 第10讲 本地 CI 流水线
'''

CI_YML = r'''name: engineering-practice-ci

on:
  push:
    branches: [main, master]
  pull_request:

jobs:
  build-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: 单元测试（第8讲）
        run: python -m unittest discover -s tests -v
      - name: 测试矩阵（第8讲）
        run: python tools/test_matrix.py
      - name: PSP 度量（第2讲）
        run: python tools/psp_metrics.py
      - name: 质量门禁（第1讲）
        run: python tools/quality_gate.py
      - name: 代码审查（第3讲）
        run: python tools/code_review.py
      - name: 估算与关键路径（第6讲）
        run: |
          python tools/estimate.py
          python tools/cpm.py --demo
      - name: 评审度量（第7讲）
        run: python tools/review_metrics.py --demo
      - name: 风险登记（第9讲）
        run: python tools/risk_register.py
      - name: Pairwise 测试矩阵（第8讲）
        run: python tools/pairwise.py --demo
'''

REVIEW_CHECKLIST = r'''# 正式技术评审（FTR）检查单

> 对应第 7 讲评审技术。每次评审填写一份，随工程归档。

| 项目 | 检查点 | 结论 | 备注 |
| --- | --- | --- | --- |
| 需求 | 每条 FR 是否有可测 AC | ☐ 通过 ☐ 不通过 |  |
| 设计 | 实体/API 是否覆盖 FR | ☐ 通过 ☐ 不通过 |  |
| 代码 | 是否通过 `python tools/code_review.py` | ☐ 通过 ☐ 不通过 |  |
| 质量 | 是否通过 `python tools/quality_gate.py` | ☐ 通过 ☐ 不通过 |  |
| 测试 | 核心用例是否全部通过 | ☐ 通过 ☐ 不通过 |  |
| 风险 | 高风险项是否有 RMMM 缓解措施 | ☐ 通过 ☐ 不通过 |  |

## 缺陷放大记录

| 阶段 | 注入缺陷数 | 发现缺陷数 | 放大系数 |
| --- | --- | --- | --- |
| 需求 |  |  |  |
| 设计 |  |  |  |
| 编码 |  |  |  |
| 测试 |  |  |  |

> 缺陷放大：越晚发现的缺陷修复成本越高。本表用于统计各阶段发现/注入比。
'''

BUG_TEMPLATE = r'''# Bug 报告模板

> 对应第 8 讲测试：Bug 三要素（症状 / 程序错误 / 根本原因）+ 严重性 + 生命周期。

- 编号：BUG-____
- 标题：（简明说明问题）____
- 严重性：☐ Sev1 致命 ☐ Sev2 严重 ☐ Sev3 一般 ☐ Sev4 轻微
- 优先级：☐ P0 ☐ P1 ☐ P2
- 功能区域 / 关联需求：____

## 环境与准备
- 版本 / 提交：____
- 环境（OS / 浏览器 / 配置）：____
- 准备数据：____

## 复现步骤
1. 
2. 
3. 

## 实际结果（Symptom 症状）
____

## 期望结果（根据 Spec 与用户期望）
____

## 程序错误（Fault）与根本原因（Root Cause）
- Fault（代码层面）：____
- Root Cause（源头，如 Spec 漏考虑 / 设计未支持）：____

## 附件
- 日志 / 调用堆栈 / 截图 / 输出文件：____

## 生命周期
新建 → 定级分流 → 修复根因 → 代码审查 → 回归验证 → 关闭
- 当前状态：____
- 关联测试 / 回归用例：____
'''


# ---------------------------------------------------------------------------
# 从 DesignSpec 真实生成的文档
# ---------------------------------------------------------------------------
def _index_doc(spec: Dict[str, Any]) -> str:
    title = spec.get("project", {}).get("name", "应用")
    rows = [[no, name, outcome] for no, name, outcome in LECTURES]
    return "\n".join([
        "# %s · 软件工程实践落地索引" % title, "",
        "> 由 ProCode Workflow 自动生成。课程 10 讲的方法已落到本工程的可运行文件与文档中。",
        "", "## 讲次 → 落地物", "",
        _md_table(["讲次", "课程主题", "本工程落地物"], rows), "",
        "## 怎么用", "",
        "```bash",
        "python tools/psp_metrics.py      # 第2讲 度量",
        "python tools/quality_gate.py     # 第1讲 质量门禁",
        "python tools/code_review.py      # 第3讲 代码审查",
        "python tools/estimate.py         # 第6讲 估算",
        "python tools/cpm.py --demo       # 第6讲 关键路径",
        "python tools/review_metrics.py --demo  # 第7讲 评审度量/缺陷放大/SDR",
        "python -m unittest discover -s tests -v  # 第8讲 真跑测试",
        "python tools/test_matrix.py      # 第8讲 测试矩阵",
        "python tools/pairwise.py --demo  # 第8讲 Pairwise",
        "python tools/risk_register.py    # 第9讲 风险",
        "make ci                          # 第10讲 本地 CI",
        "```", "",
        "所有工具仅用 Python 标准库，可在生成工程目录内直接运行。", "",
        "## 逐项对齐", "",
        "> 想把 PPT 每一页的知识点逐一核对？见 `docs/engineering/00-逐项对齐清单.md`，",
        "> 它把 10 讲逐条拆成带 PPT 页码的知识点，每项都标注了本工程的真实落点。", "",
    ])


def _quality_doc(spec: Dict[str, Any]) -> str:
    title = spec.get("project", {}).get("name", "应用")
    unsupported = spec.get("unsupported", [])
    rows = [
        ["功能正确性", "核心 CRUD 与业务动作测试通过", "tests/ 真跑 unittest"],
        ["可维护性", "注释率 ≥ 5%，命名规范", "tools/quality_gate.py"],
        ["可测试性", "每个功能有独立测试用例", "tools/psp_metrics.py 统计"],
        ["可追溯性", "FR → 设计 → 测试 可追溯", "docs/engineering/05-需求与设计.md"],
        ["缺陷成本", "越早发现越省成本", "人工门 + FTR 评审检查单"],
    ]
    ka = [
        ["软件需求/设计/构造/测试/维护", "DesignSpec → 编码 → 测试 → 交付", "任务图五类节点"],
        ["配置管理/工程管理/过程/模型方法", "任务图/调度/门禁/回退", "后端引擎"],
        ["质量/职业实践/经济学", "质量门禁/评审/估算", "tools/ + docs/engineering/"],
    ]
    features = [
        ["复杂性", "系统由多模块组成，靠分治与任务图管理", "逐 feature 拆分"],
        ["不可见性", "代码行为不可直观看到，靠测试量测输出", "黑盒测试"],
        ["易变性", "需求变更频繁，靠变更机制响应", "change.py 动态变更"],
        ["服从性", "软件需服从规格与约定", "DesignSpec + 规范检查"],
        ["非连续性", "小改动可能引发大退化", "回归测试 + 分级回退"],
    ]
    out = [
        "# %s · 质量目标与缺陷成本" % title, "",
        "> 对应第 1 讲：软件工程 = 系统化、规范化、可量化的方法（系统化=流程规范化=规范 可量化=度量）。",
        "", "## 软件工程定义与本工程", "",
        "- 系统化：需求 → 设计 → 编码 → 测试 → 交付的完整流程，由任务图编排。",
        "- 规范化：规范、审查、三道人工门，降低沟通成本。",
        "- 可量化：PSP 度量、质量门禁、估算、风险暴露，全部有数字。",
        "", "## 质量属性与落地", "",
        _md_table(["质量属性", "目标", "验证手段"], rows), "",
        "## Program / Software / Service（P13）", "",
        "- Program = 数据结构 + 算法；Software = Program + 软件工程 + 业务；Service = 持续运营的软件。",
        "- 本工程生成的是 Software（代码 + 工程文档 + 测试），并通过 CI 具备服务化交付能力。",
        "", "## 软件五大特性（P20）", "",
        _md_table(["特性", "含义", "本工程应对"], features), "",
        "> No Silver Bullet（P20）：没有银弹能数量级提升效率；本工程用通用 AI 辅助方案层与编码，",
        "> 但框架、测试、回退、门禁仍是确定性工程手段，不把 AI 当银弹。",
        "", "## 12 个知识领域 KA（P30）", "",
        _md_table(["SWEBOK 知识领域", "本工程对应", "落点"], ka), "",
        "## 缺陷成本意识", "",
        "- Blaster 漏洞：3 行代码造成约 10 亿美元损失；微软研究：一个 bug 平均多花 12 小时 / 约 900 美元。",
        "- 需求阶段缺陷若拖到交付后修复，成本呈数量级上升（第 7 讲缺陷放大模型）。",
        "- 三道人工门（SRS / 设计 / 交付）+ 多道自动门禁，尽早拦截缺陷。",
        "- 质量门禁命令：`python tools/quality_gate.py`。分阻断项（语法/测试数，决定退出码）与建议项（注释率/命名/行长，仅报告），体现缺陷分级思想。",
        "", "## Bug 的定义与视角（P25-28）", "",
        "- Bug = 软件行为与期望不符；期望来自用户（崩溃/数据丢失/功能达不到/难用）。",
        "- 同一现象是 bug 还是 feature 取决于视角，因此测试要从用户视角看问题（见 08-测试.md）。",
    ]
    if unsupported:
        out += ["", "## 本版边界（不虚报）", ""]
        for u in unsupported:
            out.append("- %s：%s" % (u.get("key"), u.get("reason")))
    return "\n".join(out) + "\n"


def _psp_doc(spec: Dict[str, Any]) -> str:
    return "\n".join([
        "# 个人过程与度量（PSP）", "",
        "> 对应第 2 讲：PSP0 规划→开发→事后总结；PSP0.1 加编码规范与规模度量；PSP1 加估算规划。",
        "", "## 度量脚本", "",
        "`tools/psp_metrics.py` 扫描 app/ 与 tests/，输出：", "",
        "- LOC / 代码行 / 注释行 / 注释率",
        "- 函数数、类数、docstring 数",
        "- 测试文件数、测试用例数", "",
        "```bash", "python tools/psp_metrics.py", "```", "",
        "结果写入 `records/psp_metrics.json`，可作为 PSP1 估算的历史基线。",
        "你无法改进你无法度量的东西（P16）——度量是过程改进的前提。", "",
        "## PSP 演化对照（P8-13）", "",
        _md_table(["PSP 阶段", "新增内容", "本工程对应活动 / 产物"], [
            ["PSP0", "规划 / 开发 / 事后总结", "design_spec.json → 编码 → 运行归档"],
            ["PSP0.1", "编码规范 + 规模度量 + 过程改进计划", "code_review.py + psp_metrics.py"],
            ["PSP1/1.1", "历史数据估算 + 记录时间 + 测试报告", "estimate.py（含标准差）+ 度量记录"],
            ["PSP2/2.1", "设计评审 + 代码评审 + 检查单 + 设计规格", "plan_review.py + review_checklist.md"],
        ]), "",
        "## PSP 数据四要素（P14）与四核心度量（P15）", "",
        _md_table(["要素/度量", "含义", "本工程落点"], [
            ["Scripts 范本", "过程步骤的专家级指引", "任务图节点定义"],
            ["Measures 衡量", "规模/时间/缺陷/进度", "psp_metrics.py"],
            [" Standards 标准", "编码与审查标准", "code_review.py / 规范文档"],
            ["Forms 表单", "数据记录表", "records/*.json / *.md"],
            ["Size(LOC)", "产品规模", "psp_metrics.py"],
            ["Effort(时间)", "完成任务的时间", "度量记录"],
            ["Quality(缺陷数)", "产品质量", "质量门禁 / 测试"],
            ["Schedule(进度)", "按计划完成情况", "任务图状态"],
        ]), "",
        "## 标准差与稳定交付（P26-27）", "",
        "- 估算/承诺 ≠ 交付；标准差小 = 交付稳定 = 可信。",
        "- `tools/estimate.py` 的 PERT 三点估算同时输出期望值与标准差，量化估算的不确定性。", "",
        "## 好的单元测试 8 条标准（P33）与回归测试（P34）", "",
        "- 最小功能验证、作者编写、快且无副作用、可重复、互相独立、覆盖代码路径、集成到自动框架、与产品代码同存。",
        "- 回归测试：新版本重跑历史用例防退化，见 08-测试.md 与集成测试节点。", "",
        "## PSP 阶段活动（本工程映射）", "",
        _md_table(["PSP 阶段", "本工程对应活动", "产物"], [
            ["规划", "读取需求、定文件计划", "design_spec.json"],
            ["开发（设计/编码/测试）", "逐 feature 编码 + 用例", "app/features/, tests/"],
            ["事后总结", "运行归档 + 度量", "records/psp_metrics.json"],
            ["度量与改进", "质量门禁 + 代码审查", "records/quality_gate.json"],
        ]), "",
    ])


def _code_doc(spec: Dict[str, Any]) -> str:
    return "\n".join([
        "# 编码规范与代码审查", "",
        "> 对应第 3 讲：代码规范的 Why/How、代码审查、增量开发与迭代开发、重构。",
        "", "## 规范（Why / How）", "",
        "- Why（P7）：统一风格提高可读性/可维护性，减少 Bug 与沟通成本。",
        "- 代码风格规范（P10）：布局/缩进/留白/断行、命名、注释。",
        "- 代码设计规范（P11）：单一职责、依赖与模块化、数据封装、异常处理、性能、安全性。",
        "- Python：函数/变量 snake_case，类 PascalCase，模块与函数写 docstring。",
        "- 行长度 ≤ 140；异常捕获需指明类型，避免裸 `except:`。",
        "- 每个 feature 独立成 `app/features/<key>.py`，配一个测试文件。",
        "", "## 审查工具与流程", "",
        "```bash", "python tools/code_review.py", "python tools/quality_gate.py", "```", "",
        "- 审查类型（P13）：静态审查（code_review.py）、代码走查（FTR 检查单）、动态审查（真跑测试）。",
        "- 审查流程（P14）：确定范围 → 选择审查人员 → 进行审查 → 记录结果与反馈（评审节点报告）。",
        "- 结对编程（P14）：XP 核心实践、不间断审查；本工程为单人自动生成，以静态审查模拟，非真实双人结对。",
        "", "## 增量开发 vs 迭代开发 vs SCRUM（P16-19）", "",
        _md_table(["方法", "要点", "本工程体现"], [
            ["增量开发", "先部分后整体、分阶段、持续集成/交付/反馈、并行", "逐 feature 增量落地，各自可独立运行"],
            ["迭代开发", "先实现后优化、有计划的修改策略", "测试失败回退对应节点，修复后重跑"],
            ["SCRUM", "固定时长冲刺、增量+迭代、Sprint/Backlog", "任务图分轮调度，变更走 backlog"],
        ]), "",
        "## 重构与持续重构（P21-22）", "",
        "- 重构：不改变外部行为，改善可读性/可维护性/可扩展性；技术债靠重构管理。",
        "- 持续重构：小步快跑、版本控制、稳固测试套件、CI 跑测试、代码审查、文档更新。",
        "- 本工程以「测试套件 + CI + 审查工具」支撑安全重构；生成代码结构清晰，未做自动重构。", "",
    ])


def _team_doc(spec: Dict[str, Any]) -> str:
    return "\n".join([
        "# 团队角色与开发流程", "",
        "> 对应第 4 讲：团队 vs 工作组、Peopleware、10 种团队模式、过程模型、敏捷。",
        "", "## Team vs Work Group（P3）", "",
        "- Work Group：随机聚集、各干各的（M 人各搬 N 块砖）；Team：共同使命、相互依赖（人链协作）。",
        "- 本工程用 5 类智能体协作模拟团队：共同目标是把 SRS 变成可运行应用，彼此依赖产出。",
        "", "## 角色分工（RACI）", "",
        _md_table(["活动", "负责(R)", "批准(A)", "知会(I)"], [
            ["需求确认", "需求负责人", "用户/老师", "全体"],
            ["设计规格", "架构智能体", "技术负责人", "编码智能体"],
            ["编码实现", "编码智能体", "技术负责人", "测试智能体"],
            ["代码审查", "评审智能体", "技术负责人", "编码智能体"],
            ["测试验收", "测试智能体", "验收负责人", "全体"],
            ["交付归档", "文档智能体", "验收负责人", "全体"],
        ]), "",
        "## 10 种团队模式（P5-13）", "",
        _md_table(["模式", "特点", "适用"], [
            ["职能团队", "Dev/Test/PM 各负一块", "常规项目"],
            ["业余剧团", "强指导、协商角色", "培训/志愿项目"],
            ["交响乐团", "人多、跨职能、有指挥、重执行", "稳定成长的大型产品"],
            ["爵士乐团", "人少、无现场指挥、即兴互动", "近似敏捷"],
            ["手术团队", "主程序员主导，其他人支撑", "Linux/Swift 社区"],
            ["明星团队", "天才专家 + 管理支持", "关键突破项目"],
            ["秘密团队", "低可见度、强归属感", "秘密项目"],
            ["功能团队", "扁平、自组织、对结果负责", "多数软件公司"],
            ["SWAT", "高手用高级工具解决紧急问题", "Y2K/安全/技术转移"],
            ["业务团队", "层级结构、Lead + 平等成员", "常规业务"],
        ]), "",
        "> Peopleware 人件（P14-15）：重个人与团队生产力、能力建模、组织文化与从错误中学习。",
        "", "## 决策方式（P16）与团队阶段（P17）", "",
        "- 决策：命令 / 咨询 / 民主 / 共识。本工程共识评审会采用「共识」方式，人工门为最终裁决。",
        "- 团队阶段：萌芽 → 磨合 → 规范 → 创造 →（或解体）。多角色评审体现从分歧到共识的过程。",
        "", "## 过程模型（P23-35）与 FDD（P36）", "",
        _md_table(["模型", "特点", "适用"], [
            ["Code-and-Fix", "无前期计划、无进展/质量评估", "小演示/一次性原型"],
            ["瀑布", "阶段分明、文档驱动、逐步可验证", "需求稳定的复杂项目"],
            ["生鱼片(改良瀑布)", "阶段重叠降成本", "需压缩周期"],
            ["螺旋", "风险驱动、逐轮降风险", "高不确定性项目"],
            ["渐进式交付", "增量+原型+分阶段交付", "时间/资金受限"],
            ["敏捷", "迭代增量、响应变化", "需求多变的小团队"],
        ]), "",
        "- FDD 五步：开发总体模型 → 建立特性列表 → 按特性计划 → 按特性设计 → 按特性构建。",
        "- SCRUM（P37-38）：ScrumMaster/Product Owner/Team 三角色，时间盒、15 分钟站会、固定 Sprint、Sprint 中不变更。",
        "", "## 敏捷 12 原则（P39-42）与适用范围（P43）", "",
        "- 尽早持续交付、欢迎变化、频繁交付可用软件、业务与开发天天合作、面对面沟通、",
        "  可用软件是进展主指标、可持续开发、关注技术卓越、简明、自组织团队、定期反思调整。",
        _md_table(["客观因素", "敏捷", "计划驱动", "形式化方法"], [
            ["产品可靠性要求", "不高", "较高", "极高"],
            ["需求变化", "经常变化", "不常变化", "固定可建模"],
            ["团队规模/经验", "小、资深带队", "较多、中层为主", "小、资深专家"],
            ["例子", "消费级 App", "下版办公软件", "核心/科学计算组件"],
        ]), "",
        "## 本工程的过程选择", "",
        "- 采用**迭代式增量交付**：每个功能增量可独立验收，失败回退后重跑。",
        "- 三道人工门对应瀑布的阶段评审；动态变更对应敏捷的响应变化。",
        "- 边界：单用户本地应用，多人协作通过角色分工模拟，非真实多人团队。", "",
    ])


def _req_doc(spec: Dict[str, Any]) -> str:
    title = spec.get("project", {}).get("name", "应用")
    features = spec.get("features", [])
    entities = spec.get("entities", [])
    apis = spec.get("apis", [])
    test_plan = spec.get("test_plan", [])
    rows = []
    for f in features:
        key = f.get("key", "")
        fr = "FR-%s" % key.upper()[:6]
        ent = "、".join(e.get("name", "") for e in entities[:2]) or "-"
        api = "、".join("%s %s" % (a.get("method", ""), a.get("path", ""))
                       for a in apis[:2]) or "-"
        cases = "-"
        for t in test_plan:
            if t.get("feature") == key or t.get("scope") == f.get("label"):
                cases = "；".join(t.get("cases", []))
                break
        rows.append([fr, f.get("label", key), ent, api, cases])
    return "\n".join([
        "# %s · 需求与设计追溯矩阵" % title, "",
        "> 对应第 5 讲：需求、用户研究、Persona/Scenario、WBS、需求规格、设计。",
        "> 本表从 DesignSpec 真实生成，FR → 设计 → API → 测试 可双向追溯。",
        "", _md_table(["FR", "功能", "实体(设计)", "API(设计)", "验收用例(测试)"], rows), "",
        "## 需求工程四步（P4）", "",
        "- 获取（Elicitation）：用户研究 / 共识评审会收集诉求。",
        "- 分析（Analysis）：确定可行性、优先级、影响。",
        "- 验证（Validation）：确认需求完整、准确、满足干系人。",
        "- 规格（Specification）：写成 PRD / DesignSpec。",
        "- 需求管理（P5）：追踪（本表）、变更（change.py）、评审确认（人工门）。", "",
        "## 用户研究方法（P6-8）", "",
        _md_table(["方法", "类别", "本工程对应"], [
            ["卡片分类/问卷/日志研究/深入面谈/焦点小组", "态度·定性·听其言", "需求输入 + 共识评审会（模拟）"],
            ["眼动跟踪/可用性实验/人类学调查/纸上原型", "行为·定性·观其行", "用户视角测试（08-测试.md）"],
            ["A/B 测试 / 可用性基准", "行为·定量·观其行", "对比不同方案（方案验证阶段）"],
        ]), "",
        "> 研究维度：行为/态度（观其行 vs 听其言）、定性/定量（感觉 vs 数量化）。", "",
        "## Persona / Scenario / NABCD / Elevator Pitch（P11-25）", "",
        "- 模板见 `records/nabcd_persona_template.md`：典型用户画像、场景步骤、NABCD 五维、电梯演讲。",
        "- 填写后把 Persona 需求转为 DesignSpec 的 features，Scenario 转为 test_plan 的验收用例。", "",
        "## Spec 区分（P31）与需求规格内容（P32）", "",
        "- Functional Spec（外部，PRD）：讲功能、屏幕、菜单，不关心实现。",
        "- Technical Spec（内部，设计文档）：讲数据结构、数据库模型、语言工具、算法。",
        "- 需求规格内容：Persona/Scenario/UML/功能需求列表/优先级/影响/非功能需求/开放问题。", "",
        "## 设计（P35）与大图（P36）", "",
        "- 设计四要素：架构 Architecture / 数据模型 Data Models / API 规格 / UI 设计。",
        "- 大图：需求 ↔ 验收测试，设计 ↔ 集成/功能测试，代码 ↔ 单元/白盒测试（V 模型对应关系）。", "",
        "## 设计输入", "",
        "- 实体：%d 个；API：%d 个；文件计划：%d 项。" %
        (len(entities), len(apis), len(spec.get("files", []))),
        "- DesignSpec 是建图、编码、测试的唯一输入。", "",
        "## 边界说明", "",
        "- Persona/Scenario/NABCD 属于需求方法，本工程提供模板，由功能点列表进入 DesignSpec。",
        "- WBS 见 `docs/engineering/06-估算与进度.md`。", "",
    ])


def _estimate_doc(spec: Dict[str, Any]) -> str:
    rows = []
    phase_days = [("需求与设计", 3, 1), ("环境与骨架", 4, 2), ("核心编码", 9, 5),
                  ("测试验收", 5, 3), ("集成与交付", 3, 1)]
    start = 0
    for name, days, _ in phase_days:
        rows.append([name, "D+%d" % start, "D+%d" % (start + days), str(days)])
        start += days
    return "\n".join([
        "# 项目估算与进度计划", "",
        "> 对应第 6 讲：估算方法（LOC/FP/历史数据/自底向上 WBS/三点 PERT）、进度管理。",
        "", "## WBS 与甘特图（示例基线）", "",
        _md_table(["工作包", "开始", "结束", "工期(天)"], rows), "",
        "```text",
        "需求与设计  ███                              D+0  -> D+3",
        "环境与骨架     ████                           D+3  -> D+7",
        "核心编码          █████████                   D+7  -> D+16",
        "测试验收                  █████               D+16 -> D+21",
        "集成与交付                       ███           D+21 -> D+24",
        "```", "",
        "## 估算脚本", "",
        "```bash", "python tools/estimate.py", "```", "",
        "- LOC 估算：基于 `records/psp_metrics.json` 的真实 LOC ÷ 生产率（默认 30 行/人日）。",
        "- PERT 三点估算：期望工期 = (乐观 O + 4×最可能 M + 悲观 P) / 6，并给出标准差。",
        "- 历史数据估算：以 PSP 度量基线预测；自底向上：逐功能估算聚合。",
        "- 结果写入 `records/estimate.json`，含成本估算（默认 ¥1200/人日）。", "",
        "## 估算对象（P2）与概念区分（P26-28）", "",
        "- 估算对象：范围 Scope / 工期 Duration / 成本 Cost / 资源 Resource。",
        "- Target（目标，业务期望）≠ Commitment（承诺，按时按质交付）≠ Estimation（估计，资源约束下的预测）。",
        "- 自底向上（逐功能估算再聚合）vs 自顶向下（先定交付日再倒推）。", "",
        "## 估算方法（P8-10）", "",
        _md_table(["方法", "要点", "本工程"], [
            ["LOC/FP", "代码行/功能点，适合小项目", "LOC 估算"],
            ["历史数据 + 专家判断", "用过去项目数据预测", "psp_metrics 基线"],
            ["自底向上 WBS", "任务分解→逐项估算→聚合", "estimate.py / 任务图"],
            ["PERT 三点", "E=(O+4M+P)/6 + 标准差", "estimate.py"],
            ["Wideband Delphi / Planning Poker", "斐波那契估时卡、讨论迭代到达共识", "方法对照（团队演练）"],
            ["T-shirt / Story Points", "敏捷相对估算", "方法对照"],
        ]), "",
        "## 项目建议书组件（P7）", "",
        "问题陈述 / 项目描述 / 方法 / WBS / 进度（甘特图） / 项目管理计划。见本文件 WBS 与甘特图章节。", "",
        "## 进度管理 PSM 步骤（P12）", "",
        "定义范围 → 识别活动（WBS）→ 排序活动（依赖）→ 估算工期 → 估算资源 → 编制进度（甘特图）→ 监控 → 风险管理。", "",
        "## CPM 网络分析（P14-19，本轮新增工具）", "",
        "```bash", "python tools/cpm.py --demo", "```", "",
        "- 依赖关系：FS 完成-开始 / SS 开始-开始 / FF 完成-完成 / SF 开始-完成（工具实现 FS）。",
        "- 网络图：PDM/ADM；前推求 ES/EF，后推求 LS/LF，计算总浮动/自由浮动，识别关键路径（零浮动）。",
        "- 时间压缩（P17）：Crash（加资源）/ Fast Track（并行）。", "",
        "## 说明", "",
        "生产率与费率是示例基线，可用团队历史 PSP 数据替换，使估算逐步校准。", "",
    ])


def _review_doc(spec: Dict[str, Any]) -> str:
    return "\n".join([
        "# 评审技术", "",
        "> 对应第 7 讲：Review、Error/Defect、缺陷放大、评审度量、FTR、评审会议与角色、SDR。",
        "", "## 本工程评审机制", "",
        "- 正式评审（FTR）：SRS 人工门、设计人工门、交付人工门。",
        "- 自动评审：`tools/code_review.py` + `tools/quality_gate.py`。",
        "- 方案验证：设计评审 + 可行性测试 + 回滚预案。",
        "- Review 定位（P4-5）：技术人员对技术产品的技术评审，是 QA 机制与培训场所；不是进度汇报、不是政治工具。",
        "- Error（交付前发现）vs Defect（交付后发现）：区分影响经济与心理。",
        "", "## 评审度量工具（本轮新增）", "",
        "```bash", "python tools/review_metrics.py --demo", "```", "",
        "- 缺陷放大模型（P7-8）：逐阶段计算注入/发现/传递错误数，对比课程「无评审 12 / 有评审 3」潜伏缺陷。",
        "- 评审度量（P9-10）：E_review = Ep + Ea + Er；Err_tot = minor + major；DD = Err_tot / WPS。",
        "- SDR 样本驱动评审（P21）：抽样比例 ai，发现 fi，估计总缺陷 fi×(1/ai)，按估计降序聚焦评审资源。",
        "- 数据可从 `records/review_data.json` 提供。",
        "", "## 评审检查单", "",
        "见 `records/review_checklist.md`，含需求/设计/代码/质量/测试/风险六类检查点与缺陷放大记录表。",
        "", "## FTR 正式技术评审（P16-20）", "",
        "- 五目标：发现功能/逻辑/实现错误、验证满足需求、确保符合标准、统一开发方式、使项目更可控。",
        "- 会议：3-5 人、会前准备 ≤2h、会议 <2h、聚焦单一工作产品。",
        "- 角色：评审主席 / 标准倡导者(SQA) / 生产者 / 评审员 / 记录员 / 用户代表 / 维护 oracle。",
        "- 指南：评审产品不评审人、设议程、限辩论、记书面笔记、每人会前准备、为每个产品设计检查单。",
        "- 缺陷放大：缺陷越晚发现成本越高；检查单记录各阶段注入/发现缺陷数，量化放大系数。", "",
    ])


def _test_doc(spec: Dict[str, Any]) -> str:
    """第 8 讲对齐：测试计划分层 + 黑盒/白盒 + 功能/非功能 + 负向 + 矩阵 + Bug。"""
    test_plan = spec.get("test_plan", [])
    rows = []
    for t in test_plan:
        rows.append([t.get("scope", ""), "黑盒 / 功能", "；".join(t.get("cases", [])),
                     "tests/ 真跑 unittest"])
    rows.append(["集成冒烟", "黑盒 / 集成", "服务启动 + 核心接口 200", "集成测试节点"])
    rows.append(["全量回归", "回归测试", "重跑全部 test_*.py 检查退化", "集成测试节点"])
    rows.append(["缺失必填字段", "负向 / 异常", "POST 空 payload → 400 且提示缺失字段",
                 "通用 AI 路径自动生成；模板路径手工补充"])
    rows.append(["越权与非法输入", "负向 / 异常", "非管理员操作、非法 id、损坏数据 → 明确拒绝且有日志",
                 "手工 / 探索性测试"])

    levels = [
        ["单元测试", "每个 feature 一个 tests/test_T_*.py", "自动", "编码节点后执行"],
        ["集成测试", "HTTP 服务启动 + 核心链路", "自动", "集成节点执行"],
        ["冒烟 / BVT", "每次构建跑全部 unittest", "自动", "CI 与 make test"],
        ["验收测试", "对照 DesignSpec 的验收标准逐条核对", "半自动", "交付门禁"],
        ["回归测试", "新版本重跑历史用例", "自动", "scope=all 集成节点"],
        ["探索性测试", "Bug Bash / Buddy Test / Adhoc", "手工", "发版前专项"],
    ]
    nonfunc = [
        ["Stress / Load", "并发与负载下的稳定性", "手工 / 压测脚本"],
        ["Performance", "接口 P95 响应时间", "手工 / 监控"],
        ["Security", "越权、注入、敏感信息", "手工 + code_review.py 静态扫描"],
        ["Usability", "用户操作路径是否顺畅", "手工"],
        ["Compatibility / Configuration", "不同环境配置启动", "手工 / CI 多环境"],
        ["Accessibility / Localization", "辅助功能与多语言", "手工（按需）"],
    ]
    matrix_dims = [
        ["用户类型", "终端用户 / 管理员 / 未登录"],
        ["输入", "合法 / 空 / 超长 / 特殊字符"],
        ["数据状态", "空库 / 单条 / 大量数据"],
        ["运行环境", "本地 / CI / 不同浏览器"],
    ]
    return "\n".join([
        "# 测试矩阵与 Bug 生命周期", "",
        "> 对应第 8 讲：测试种类、黑盒/白盒、功能/非功能、负向用例、测试矩阵、Bug 报告与生命周期。",
        "",         "## 测试计划分层", "",
        _md_table(["层级", "范围", "执行方式", "触发时机"], levels), "",
        "## 测试与 QA（P3-6）", "",
        "- Testing = 给输入 + 量测输出；QA = 一切提升质量信心的活动，测试只是 QA 的一部分。",
        "- 质量有客观面（稳定/符合规格）与主观面（用户价值/体验）；Bug-free ≠ 高质量。",
        "- 测试不足以保质量：经典技术只测客观质量、设计问题难测、用例生成是艺术、测试时间常被牺牲。",
        "- QA 角色（P7-8）：SDET 等，Dev:Test ≈ 1:1。", "",
        "## QC 里程碑（P8）与 PCM / SDL（P9-10）", "",
        _md_table(["概念", "内容", "本工程对应"], [
            ["QC 里程碑", "Code Complete → Visual Freeze → Code Freeze → ZBB → RC → RTM", "三道人工门 + 交付门"],
            ["PCM 产品周期", "特性规划→规格→实现→稳定期，各阶段嵌入质量活动", "任务图各阶段"],
            ["SDL 安全开发", "威胁建模/静态扫描/合规审查", "code_review.py 静态扫描"],
        ]), "",
        "## 测试误区（P12-14）", "",
        "- 测试不能只放最后：问题根源常在早期决定（缺陷放大）；总测试计划要在计划阶段定。",
        "- 照规格测不够：功能 100% 符合 Spec 用户也可能不喜欢，要从用户角度测。",
        "- 测试代码质量要更高：它是最后一道防线；Debug 版利于早发现，Release 版用于效能/压力测试。", "",
        "## 测试矩阵（功能 / 异常）", "",
        _md_table(["范围", "类型", "用例", "执行方式"], rows), "",
        "> 黑盒：通过 HTTP 接口给输入、量测输出（tests/ 的 unittest）。",
        "> 白盒：查看内部结构的静态检查（tools/code_review.py、tools/quality_gate.py）。",
        "", "## 负向用例（第 8 讲：测试人员要看错误路径）", "",
        "- 空 payload / 缺必填字段：应返回 400，而不是崩溃。",
        "- 不存在的 id：应返回明确错误，且日志可查。",
        "- 非管理员执行受限操作：应拒绝并给出可读提示。",
        "- 数据损坏 / 接口超时：应记录、恢复或兜底，不静默吞掉。",
        "", "## 非功能测试清单", "",
        _md_table(["类型", "关注点", "本工程执行方式"], nonfunc), "",
        "## 简化测试矩阵（组合维度）", "",
        _md_table(["维度", "取值"], matrix_dims), "",
        "> 完整矩阵组合数会爆炸，实际按风险选代表性组合；示例见课程 P28/P29。",
        "", "## Pairwise 两两组合（P30，本轮新增工具）", "",
        "```bash", "python tools/pairwise.py --demo", "```", "",
        "> 只需保证任意两个因子的每个取值组合出现一次，用例数远小于全组合；",
        "> 可从 `records/test_dimensions.json` 提供自定义维度。",
        "", "## 运行测试", "",
        "```bash", "python -m unittest discover -s tests -v",
        "python tools/test_matrix.py   # 从 DesignSpec + tests/ 生成当前测试矩阵", "```", "",
        "## Bug 三要素与报告", "",
        "- 症状（Symptom）：用户看到的问题；程序错误（Fault）：代码层面的错误；根本原因（Root Cause）：导致错误的源头。",
        "- 报告需含：环境、准备、步骤、实际结果、期望结果、严重性、附件（日志/堆栈/截图）。",
        "- 模板见 `records/bug_report_template.md`。", "",
        "## Bug 生命周期", "",
        "报告症状 → 定级/分流 → 修复根因 → 代码审查 → 回归验证 → 关闭。",
        "严重性 Sev1（数据丢失/崩溃/阻塞主功能）> Sev2（阻塞部分功能）> Sev3（轻微问题）。", "",
        "## 错误分级（运行时缺陷路由）", "",
        "- E0 环境 / E1 语法 / E2 断言 / E3 集成 / E4 运行时 / E5 设计 / E6 需求 / E7 交付。",
        "- 失败自动定位到节点并回退重跑，全过程有事件记录。", "",
    ])


def _risk_doc(spec: Dict[str, Any]) -> str:
    return "\n".join([
        "# 风险管理", "",
        "> 对应第 9 讲：风险识别、评估、风险暴露（概率×影响）、RMMM 应对计划。",
        "", "## 风险四问与主动管理（P2-5）", "",
        "- 四问：什么会出错？可能性多大？损害多大？能做什么？",
        "- 被动（救火）vs 主动（正式分析 + 纠正根因 + 应急预案）。",
        "- 原则：全局视角、前瞻、开放沟通、融入过程、持续、共享愿景、团队合作。",
        "", "## 风险登记表", "",
        "`records/risk_register.json` 预置 6 条真实项目风险，可用 `tools/risk_register.py` 计算暴露值：",
        "", "```bash", "python tools/risk_register.py", "```", "",
        "- 风险暴露 RE = P × C：概率 × 影响（1–5）；暴露 ≥2 为高，≥1 为中，其余为低。",
        "- 按概率与影响排序（P12-13）；每条含缓解/监控/管理及责任人（RMMM）。",
        "", "## 风险识别 7 类来源（P7）与风险组件（P10）", "",
        _md_table(["识别来源", "本工程对应"], [
            ["产品规模 / 技术复杂度", "LOC 估算 / 任务图规模"],
            ["业务影响 / 客户特征", "需求门 / 共识评审"],
            ["过程定义 / 开发环境", "确定性流程 / 标准库依赖"],
            ["人员经验", "边界说明中如实标注"],
        ]), "",
        "- 风险组件：性能风险 / 成本风险 / 支持风险 / 进度风险。",
        "- 风险预测 4 步（P11）：定可能性标度 → 描述后果 → 估计影响 → 注明准确性。",
        "", "## 风险应对策略（P17）", "",
        "- 降低 Reduce：提前准备资源；转移 Transfer：外包/保险；避免 Avoid：改变计划消除风险源。",
        "- 常见真实风险（P18-21）：进度缺陷、需求膨胀、人员流动（结对/代码共有降低 bus factor）、规格腐败。",
        "", "## 本工程的主动风险应对", "",
        "- 回滚预案：方案验证阶段提前准备（对应主动风险管理）。",
        "- 分级回退：E0–E7 识别不同故障类型，R1/R2/R3 分级应对。",
        "- 危机兜底：无法定位的错误转人工处理。", "",
    ])


def _delivery_doc(spec: Dict[str, Any]) -> str:
    title = spec.get("project", {}).get("name", "应用")
    return "\n".join([
        "# 软件集成与交付", "",
        "> 对应第 10 讲：集成/交付/部署定义、集成策略、CI/CD、DevOps。",
        "", "## 定义（P3-4）", "",
        "- 软件集成：把各组件组合成连贯系统；集成测试验证组件协同工作。",
        "- 软件交付：让产品可被用户使用；部署：让系统在生产环境可用（含 staging 预发布、更新管理）。",
        "- 重要性（P5-6）：提升质量、加快上市、可扩展灵活、促进团队协作。", "",
        "## 集成策略（P7-11）", "",
        _md_table(["策略", "要点", "本工程"], [
            ["Big Bang", "一次性集成整体测试，简单但难定位错误", "不采用"],
            ["自顶向下（stub）", "从高层模块开始，用桩模拟下层", "对照说明"],
            ["自底向上（driver）", "从底层模块开始，用驱动模拟上层", "对照说明"],
            ["三明治（混合）", "中间层先用 stub+driver，再向上下集成", "对照说明"],
            ["持续集成 CI", "自动化、迭代测试，代码即交付即集成", "ci.yml + 集成测试节点"],
        ]), "",
        "- 采用增量集成：每个 feature 独立模块，逐块接入 HTTP 服务与数据库。",
        "- 集成测试节点：启动服务并跑 HTTP 冒烟，验证新增/列表/统计/导出全链路。",
        "", "## 持续集成（CI）", "",
        "- `.github/workflows/ci.yml`：push/PR 时依次跑单元测试、PSP 度量、质量门禁、代码审查、估算与风险。",
        "- 本地等价命令：`make ci`（run/test/quality/review/estimate/risk/package）。",
        "", "## CI/CD 流程（P17-20）与 DevOps（P21）", "",
        "- CI：开发者一天多次把代码集成到共享仓库，靠自动化验证。",
        "- CD（持续交付）：自动发布到测试/生产环境；持续部署进一步自动上线。",
        "- 流程：代码提交 → 自动构建 → 自动测试 → 质量门禁 → 部署预览 → 交付。",
        "- DevOps：开发与运维协作，自动化整条交付流水线；本工程用 CI + Makefile 体现。",
        "", "## 交付物", "",
        "- `%s` 可 `python main.py` 运行。" % title,
        "- `project_manifest.json` 记录模块、测试、任务与问题台账（交付后支持与维护）。",
        "- `docs/` 保留需求追溯、估算、评审、测试、风险等工程文档。", "",
        "## 边界", "",
        "- CI 配置文件已就位，但需在具备 Runner 的平台激活；本工程离线可跑 `make ci`。", "",
    ])


DOC_BUILDERS = [
    ("docs/engineering/README.md", _index_doc),
    ("docs/engineering/01-软件工程与质量.md", _quality_doc),
    ("docs/engineering/02-个人技术与流程.md", _psp_doc),
    ("docs/engineering/03-代码规范与审查.md", _code_doc),
    ("docs/engineering/04-团队与流程.md", _team_doc),
    ("docs/engineering/05-需求与设计.md", _req_doc),
    ("docs/engineering/06-估算与进度.md", _estimate_doc),
    ("docs/engineering/07-评审技术.md", _review_doc),
    ("docs/engineering/08-测试.md", _test_doc),
    ("docs/engineering/09-风险管理.md", _risk_doc),
    ("docs/engineering/10-集成与交付.md", _delivery_doc),
    ("records/review_checklist.md", lambda s: REVIEW_CHECKLIST),
    ("records/bug_report_template.md", lambda s: BUG_TEMPLATE),
]

TOOL_BUILDERS = [
    ("tools/psp_metrics.py", PSP_METRICS),
    ("tools/quality_gate.py", QUALITY_GATE),
    ("tools/code_review.py", CODE_REVIEW),
    ("tools/estimate.py", ESTIMATE),
    ("tools/risk_register.py", RISK_REGISTER),
    ("tools/test_matrix.py", TEST_MATRIX_TOOL),
    ("Makefile", MAKEFILE),
    (".github/workflows/ci.yml", CI_YML),
]


def build(root: str, spec: Dict[str, Any]) -> Dict[str, Any]:
    """把 10 讲工程实践写入生成工程，返回文件清单与覆盖摘要。

    同时调用 course_alignment：写入逐项对齐清单（含 PPT 页码）与新增工具
    （cpm.py / review_metrics.py / pairwise.py / NABCD 模板）。
    """
    files: List[str] = []
    for rel, builder in DOC_BUILDERS:
        files.append(_write(root, rel, builder(spec)))
    for rel, content in TOOL_BUILDERS:
        files.append(_write(root, rel, content))
    # 逐项对齐：PPT 每一项 → 项目落点（数据驱动）
    try:
        import course_alignment
        files.extend(course_alignment.build(root, spec))
        alignment = course_alignment.alignment_payload()
    except Exception as e:  # 不让对齐层影响主交付
        alignment = {"total": 0, "error": str(e)}
    coverage = [
        {"lecture": no, "topic": name, "landing": outcome,
         "files": [f for f in files if ("engineering" in f or "tools" in f or "records" in f
                                        or f in ("Makefile", ".github/workflows/ci.yml"))]}
        for no, name, outcome in LECTURES
    ]
    return {
        "ok": True,
        "files": files,
        "count": len(files),
        "lectures": len(LECTURES),
        "coverage": coverage,
        "alignment": alignment,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
