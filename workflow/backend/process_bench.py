"""process_bench.py — 流水线基准评测（Process Benchmark）

定位：不是只考"模型会不会答缺陷题"，而是**考整条软件工程生成流水线**：
  固定维度 + 确定性证据（真跑 unittest / 真读产物 / 真查审计台账）+ 加权百分制，
  对本轮跑完的项目交付质量与过程质量打一个可复现、可对比的分。

维度（权重合计 100）：
  C1 流程覆盖      12  需求 / 设计 / 编码 / 评审 / 测试 / 文档 六类节点是否都真实执行过
  C2 交付物完整    12  需求文档、设计规格、源码、测试、README、交付说明 是否齐全
  C3 测试真实通过  20  在 final_project 里子进程真跑 unittest 的通过率
  C4 收敛无中断    12  调度 stop_reason=converged，且无 cancelled / failed 任务、重试次数少
  C5 人工门闭环    10  图中人工门是否都经过审批（审计里有 approval 记录）
  C6 可观测性      14  审计台账：节点覆盖率 + 9 要素字段完整度
  C7 缺项闭环       8  缺项诊断中"待补齐"为 0
  C8 应用可运行     8  集成测试（起服务 + HTTP）通过 / 工程入口齐全
  C9 文档与可复现   4  README / Makefile / requirements / manifest / 交付清单

可选：Benchmark 模型作为第三方裁判，对"工程质量"给 0-100 分与短评（配置了才调，未配置标 awaiting_api，不影响确定性得分）。
"""
from __future__ import annotations

import glob
import json
import os
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH_DIR = os.path.join(HERE, "benchmark")
RESULTS_DIR = os.path.join(BENCH_DIR, "results")

CORE_TYPES = ("architect", "coding", "review", "test", "doc")

CHECKS: List[Dict[str, Any]] = [
    {"id": "C1", "name": "流程覆盖", "weight": 12,
     "desc": "需求 / 设计 / 编码 / 评审 / 测试 / 文档 六类任务是否有完成记录"},
    {"id": "C2", "name": "交付物完整", "weight": 12,
     "desc": "需求文档、设计规格、源码、测试、README、交付说明是否齐全"},
    {"id": "C3", "name": "测试真实通过", "weight": 20,
     "desc": "在生成的工程里子进程真跑 unittest 的通过率（不是模型自述）"},
    {"id": "C4", "name": "收敛无中断", "weight": 12,
     "desc": "调度 stop_reason=converged；无 cancelled / failed 任务；重试次数少"},
    {"id": "C5", "name": "人工门闭环", "weight": 10,
     "desc": "图中人工门全部经过人工审批，且审计台账有审批记录"},
    {"id": "C6", "name": "可观测性", "weight": 14,
     "desc": "审计台账节点覆盖率 + 9 要素字段完整度"},
    {"id": "C7", "name": "缺项闭环", "weight": 8,
     "desc": "缺项诊断里「待补齐」项数量为 0"},
    {"id": "C8", "name": "应用可运行", "weight": 8,
     "desc": "集成测试（真起服务 + HTTP）通过，或工程入口文件齐全"},
    {"id": "C9", "name": "文档与可复现", "weight": 4,
     "desc": "README / Makefile / requirements / manifest / 交付清单"},
]


def spec() -> Dict[str, Any]:
    return {
        "name": "流水线基准评测（Process Benchmark）",
        "target": "整条软件工程生成流水线：需求 → 设计 → 编码 → 评审 → 测试 → 文档 → 交付",
        "dimensions": CHECKS,
        "total_weight": sum(c["weight"] for c in CHECKS),
        "method": "固定 9 个维度 + 确定性证据（子进程真跑测试 / 真读产物 / 真查审计台账）+ 加权百分制；"
                  "可选第三方裁判模型给主观分，与确定性分并排展示、互不替代",
        "grades": {"A": ">=90", "B": ">=80", "C": ">=70", "D": ">=60", "E": "<60"},
    }


def _load_latest_archive(store: Any) -> Dict[str, Any]:
    """进程重启后内存任务图状态会丢；此时从 artifacts/history 最近一次归档读任务图与 stop_reason。"""
    from types import SimpleNamespace
    try:
        idx = store.abs_path("history/index.jsonl")
        lines = [x for x in open(idx, encoding="utf-8").read().splitlines() if x.strip()]
        if not lines:
            return {}
        meta = json.loads(lines[-1])
        run_id = meta.get("run_id")
        gp = store.abs_path("history/%s/graph.json" % run_id)
        if not os.path.exists(gp):
            return {}
        with open(gp, encoding="utf-8") as f:
            gj = json.load(f)
        raw = gj.get("nodes") if isinstance(gj, dict) else gj
        items = raw.values() if isinstance(raw, dict) else raw
        nodes = [SimpleNamespace(
            id=n.get("id"), name=n.get("name"), type=n.get("type"), status=n.get("status"),
            meta=n.get("meta") or {}, attempts=n.get("attempts") or 0,
            artifact=n.get("artifact") or "", artifact_path=n.get("artifact_path") or "",
            dod=n.get("dod") or "", issues=n.get("issues") or []) for n in items]
        summary = {}
        sp = store.abs_path("history/%s/summary.json" % run_id)
        if os.path.exists(sp):
            with open(sp, encoding="utf-8") as f:
                summary = json.load(f) or {}
        return {"run_id": run_id, "nodes": nodes,
                "stop_reason": summary.get("stop_reason") or meta.get("stop_reason") or "",
                "project": summary.get("project") or "", "meta": meta}
    except Exception:  # noqa: BLE001
        return {}


def _grade(total: float) -> str:
    for line, g in ((90, "A"), (80, "B"), (70, "C"), (60, "D")):
        if total >= line:
            return g
    return "E"


def _exists(root: str, *patterns: str) -> List[str]:
    hits: List[str] = []
    for pat in patterns:
        for p in glob.glob(os.path.join(root, *pat.split("/"))):
            rel = os.path.relpath(p, root).replace("\\", "/")
            if rel not in hits:
                hits.append(rel)
    return hits


def _item(cid: str, ratio: float, detail: str, evidence: Optional[List[str]] = None,
          passed: bool = False) -> Dict[str, Any]:
    meta = next(c for c in CHECKS if c["id"] == cid)
    ratio = max(0.0, min(1.0, float(ratio)))
    return {
        "id": cid, "name": meta["name"], "weight": meta["weight"],
        "ratio": round(ratio, 3), "score": round(meta["weight"] * ratio, 1),
        "passed": bool(passed), "detail": detail, "evidence": evidence or [],
    }


def _audit_elements(rec: Dict[str, Any]) -> float:
    """单条审计记录 9 要素字段完整度（0..1）。"""
    got = 0
    total = 9
    if rec.get("agent_id") and rec.get("agent_type"):
        got += 1
    if rec.get("model_version"):
        got += 1
    if rec.get("input_summary") or rec.get("output_summary"):
        got += 1
    tk = rec.get("tokens") or {}
    if tk.get("total") or rec.get("duration_ms"):
        got += 1
    if rec.get("tool_calls"):
        got += 1
    if rec.get("artifact_version") or rec.get("approval"):
        got += 1
    if rec.get("timeline"):
        got += 1
    if rec.get("failures") is not None or rec.get("llm_mode"):
        got += 1
    if rec.get("status") or rec.get("updated_at"):
        got += 1
    return got / float(total)


def evaluate(*, store: Any, graph: Any, stop_reason: str = "", rounds: Optional[int] = None,
             gaps: Optional[Dict[str, Any]] = None, run_tests: bool = True,
             with_judge: bool = False) -> Dict[str, Any]:
    """对当前/最近一次流水线运行做基准评测。"""
    import audit as audit_mod
    import gate as gate_mod

    t0 = time.time()
    root = store.root
    final = store.abs_path("final_project")
    tasks = list(getattr(graph, "nodes", {}).values()) if graph is not None else []
    source = "live"
    if not any(getattr(t, "status", "") == "done" for t in tasks):
        arch = _load_latest_archive(store)
        if arch.get("nodes"):
            tasks = arch["nodes"]
            stop_reason = stop_reason or arch.get("stop_reason") or ""
            source = "archive:%s" % arch.get("run_id")
    summary: Dict[str, Any] = {"tasks": len(tasks), "project": "", "graph_source": source}
    checks: List[Dict[str, Any]] = []

    # ---------- C1 流程覆盖 ----------
    done_types = {getattr(t, "type", "") for t in tasks if getattr(t, "status", "") == "done"}
    covered = [x for x in CORE_TYPES if x in done_types]
    missing_types = [x for x in CORE_TYPES if x not in done_types]
    checks.append(_item("C1", len(covered) / float(len(CORE_TYPES)),
                        "已执行类型：%s；缺：%s" % ("、".join(covered) or "无",
                                                "、".join(missing_types) or "无"),
                        covered, not missing_types))

    # ---------- C2 交付物完整 ----------
    arts = {
        "需求文档": _exists(root, "srs/SRS.md", "changes/*/proposal.md", "srs/*.md"),
        "设计规格": _exists(root, "final_project/design_spec.json", "changes/*/design.md",
                            "spec/*.json"),
        "源码": _exists(root, "final_project/app/*.py", "final_project/app/**/*.py"),
        "测试": _exists(root, "final_project/tests/test_*.py"),
        "README": _exists(root, "final_project/README.md"),
        "交付说明": _exists(root, "delivery/交付说明.md"),
    }
    have = [k for k, v in arts.items() if v]
    lack = [k for k, v in arts.items() if not v]
    checks.append(_item("C2", len(have) / float(len(arts)),
                        "齐全 %d/%d；缺：%s" % (len(have), len(arts), "、".join(lack) or "无"),
                        ["%s：%s" % (k, (v[0] if v else "—")) for k, v in arts.items()],
                        not lack))

    # ---------- C3 测试真实通过 ----------
    tr: Dict[str, Any] = {}
    if run_tests and os.path.isdir(os.path.join(final, "tests")):
        try:
            import test_runner
            tr = test_runner.run_tests(final, "all", timeout=180,
                                       log_dir=store.abs_path("reports/processbench"))
        except Exception as e:  # noqa: BLE001
            tr = {"ok": False, "total": 0, "passed": 0, "failed": 0, "error": "%s: %s" % (type(e).__name__, e)}
    tot_t, pass_t = int(tr.get("total") or 0), int(tr.get("passed") or 0)
    ratio3 = (pass_t / float(tot_t)) if tot_t else 0.0
    checks.append(_item("C3", ratio3,
                        ("真跑 unittest：通过 %d / 共 %d，失败 %d" % (pass_t, tot_t, tr.get("failed") or 0))
                        if tot_t else ("未找到可执行测试：%s" % (tr.get("reason") or tr.get("error") or "—")),
                        [tr.get("log_path") or ""],
                        bool(tot_t and not (tr.get("failed") or 0))))
    summary["tests"] = {"total": tot_t, "passed": pass_t, "failed": int(tr.get("failed") or 0),
                        "ok": bool(tr.get("ok"))}

    # ---------- C4 收敛无中断 ----------
    cancelled = [t for t in tasks if getattr(t, "status", "") == "cancelled"]
    failed = [t for t in tasks if getattr(t, "status", "") == "failed"]
    retries = sum(max(0, int(getattr(t, "attempts", 0) or 0) - 1) for t in tasks)
    r4 = 1.0
    if str(stop_reason or "").lower() not in ("converged", "done", "completed"):
        r4 -= 0.5
    if cancelled or failed:
        r4 -= 0.3 * min(1.0, (len(cancelled) + len(failed)) / max(1.0, len(tasks) * 0.2))
    if retries > max(2, len(tasks) * 0.3):
        r4 -= 0.2
    r4 = max(0.0, r4)
    checks.append(_item("C4", r4,
                        "stop_reason=%s；cancelled %d / failed %d；重试 %d 次" % (
                            stop_reason or "—", len(cancelled), len(failed), retries),
                        [], r4 >= 1.0))

    # ---------- C5 人工门闭环 ----------
    gates = [t for t in tasks if gate_mod.is_gate(t)]
    appr = [g for g in gates if (getattr(g, "meta", {}) or {}).get("gate_status") == "approved"]
    if gates:
        r5 = len(appr) / float(len(gates))
        d5 = "人工门 %d 个，已审批 %d 个" % (len(gates), len(appr))
    else:
        r5 = 0.0
        d5 = "本轮任务图未包含人工门节点（无法验证人工审批闭环）"
    checks.append(_item("C5", r5, d5, [getattr(g, "id", "") for g in gates],
                        bool(gates and len(appr) == len(gates))))

    # ---------- C6 可观测性 ----------
    recs = [r for r in audit_mod.LEDGER.list(limit=1000)
            if not tasks or r.get("task_id") in {getattr(t, "id", "") for t in tasks}]
    coverage = min(1.0, len({r.get("task_id") for r in recs}) / float(max(1, len(tasks))))
    completeness = (sum(_audit_elements(r) for r in recs) / float(len(recs))) if recs else 0.0
    r6 = 0.5 * coverage + 0.5 * completeness
    checks.append(_item("C6", r6,
                        "审计记录 %d 条，覆盖节点 %.0f%%；9 要素字段完整度 %.0f%%" % (
                            len(recs), coverage * 100, completeness * 100),
                        [r.get("task_id") for r in recs[:12]],
                        coverage >= 0.9 and completeness >= 0.85))

    # ---------- C7 缺项闭环 ----------
    g_total = int((gaps or {}).get("total") or 0)
    g_miss = int((gaps or {}).get("missing") or 0)
    r7 = 1.0 if g_total == 0 else max(0.0, 1.0 - g_miss / float(max(1, g_total)))
    checks.append(_item("C7", r7,
                        "缺项 %d 条，其中待补齐 %d 条" % (g_total, g_miss),
                        [], g_miss == 0))

    # ---------- C8 应用可运行 ----------
    cases = tr.get("cases") or []
    integ = [c for c in cases if "integration" in str(c.get("module", "")).lower()
             or "integration" in str(c.get("name", "")).lower()]
    entry_ok = all(os.path.isfile(os.path.join(final, f)) for f in ("main.py", "app/server.py"))
    if integ and all(c.get("status") == "passed" for c in integ):
        r8, d8 = 1.0, "集成测试通过（真起服务 + HTTP 冒烟），入口文件齐全" if entry_ok else "集成测试通过"
    elif entry_ok:
        r8, d8 = 0.6, "工程入口文件齐全（main.py / app/server.py），但未观测到集成测试通过"
    else:
        r8, d8 = 0.0, "缺少工程入口文件（main.py / app/server.py）"
    checks.append(_item("C8", r8, d8, [c.get("name", "") for c in integ][:5], r8 >= 1.0))

    # ---------- C9 文档与可复现 ----------
    docs = {
        "README": _exists(final, "README.md"),
        "Makefile": _exists(final, "Makefile"),
        "requirements": _exists(final, "requirements.txt"),
        "manifest": _exists(final, "project_manifest.json"),
        "交付清单": _exists(root, "delivery/manifest.json"),
    }
    have_d = [k for k, v in docs.items() if v]
    checks.append(_item("C9", len(have_d) / float(len(docs)),
                        "具备 %d/%d：%s" % (len(have_d), len(docs), "、".join(have_d) or "无"),
                        [], len(have_d) == len(docs)))

    # ---------- 汇总 ----------
    total = round(sum(c["score"] for c in checks), 1)
    all_tokens = sum(int(((r.get("tokens") or {}).get("total") or 0)) for r in recs)
    all_cost = round(sum(float(((r.get("cost") or {}).get("cny") or 0)) for r in recs), 6)
    all_ms = sum(int(r.get("duration_ms") or 0) for r in recs)
    summary.update({
        "total_score": total, "grade": _grade(total),
        "tokens_total": all_tokens, "cost_cny": all_cost,
        "agent_duration_ms": all_ms,
        "gates": {"total": len(gates), "approved": len(appr)},
        "cancelled": len(cancelled), "failed": len(failed), "retries": retries,
        "stop_reason": stop_reason or "",
    })

    judge: Dict[str, Any] = {}
    if with_judge:
        try:
            import benchmark_model
            judge = benchmark_model.judge_process({
                "summary": summary, "checks": checks,
                "code_excerpt": _code_excerpt(final)})
        except Exception as e:  # noqa: BLE001
            judge = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        if judge.get("ok"):
            summary["judge_total"] = judge.get("total")

    result = {
        "ok": True,
        "id": "proc_" + time.strftime("%Y%m%d_%H%M%S"),
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_ms": int((time.time() - t0) * 1000),
        "project": _project_name(store),
        "rounds": rounds,
        "total_score": total, "max_score": 100, "grade": _grade(total),
        "checks": checks, "summary": summary, "judge": judge,
    }
    result["markdown"] = to_markdown(result)
    _save(result)
    return result


def _code_excerpt(final: str, max_files: int = 3, max_chars: int = 1100) -> str:
    """从生成工程里取几段 feature 代码，供裁判模型看真实代码而不是只看分数。"""
    files = sorted(glob.glob(os.path.join(final, "app", "features", "*.py")))[:max_files]
    if not files:
        files = sorted(glob.glob(os.path.join(final, "app", "*.py")))[:1]
    out: List[str] = []
    for p in files:
        try:
            with open(p, encoding="utf-8") as f:
                text = f.read()
        except Exception:  # noqa: BLE001
            continue
        out.append("### %s\n%s" % (os.path.relpath(p, final).replace("\\", "/"), text[:max_chars]))
    return "\n\n".join(out)


def _project_name(store: Any) -> str:
    for rel in ("final_project/project_manifest.json", "delivery/manifest.json"):
        try:
            p = store.abs_path(rel)
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            name = (d.get("project") or {}).get("name") if isinstance(d.get("project"), dict) else d.get("project")
            name = name or d.get("name") or ""
            if name:
                return str(name)
        except Exception:  # noqa: BLE001
            continue
    return ""


def to_markdown(r: Dict[str, Any]) -> str:
    s = r.get("summary") or {}
    lines = [
        "# 流水线基准评测报告 · %s" % (r.get("project") or "未命名项目"),
        "",
        "- 报告 ID：`%s`" % r.get("id", ""),
        "- 时间：%s　耗时：%sms" % (r.get("ts", ""), r.get("elapsed_ms", 0)),
        "- 总分：**%s / 100**（等级 %s）" % (r.get("total_score"), r.get("grade")),
        "- 任务图来源：%s" % ((s.get("graph_source") or "live")),
        "- 口径：9 个固定维度 + 确定性证据（子进程真跑测试 / 真读产物 / 真查审计台账）加权",
        "",
        "## 维度得分",
        "",
        "| 维度 | 权重 | 得分 | 结论 | 证据 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for c in r.get("checks") or []:
        lines.append("| %s %s | %s | %s | %s | %s |" % (
            c["id"], c["name"], c["weight"], c["score"],
            "通过" if c.get("passed") else "未满分", c.get("detail", "").replace("|", "/")))
    lines += [
        "",
        "## 过程指标",
        "",
        "- 任务：%s 个；cancelled %s / failed %s；重试 %s 次；stop_reason=%s" % (
            s.get("tasks"), s.get("cancelled"), s.get("failed"), s.get("retries"), s.get("stop_reason") or "—"),
        "- 测试：通过 %s / 共 %s，失败 %s" % (
            (s.get("tests") or {}).get("passed"), (s.get("tests") or {}).get("total"),
            (s.get("tests") or {}).get("failed")),
        "- 人工门：%s 个，已审批 %s 个" % ((s.get("gates") or {}).get("total"), (s.get("gates") or {}).get("approved")),
        "- 模型消耗：token %s，估算成本 ¥%s，节点耗时合计 %sms" % (
            s.get("tokens_total"), s.get("cost_cny"), s.get("agent_duration_ms")),
    ]
    j = r.get("judge") or {}
    if j:
        lines += ["", "## 第三方裁判模型评分（可选）", ""]
        if j.get("ok"):
            lines.append("- 总分：**%s / 100**，评语：%s" % (j.get("total"), j.get("comment") or "—"))
            for k, v in (j.get("scores") or {}).items():
                lines.append("  - %s：%s" % (k, v))
        else:
            lines.append("- 未评分：%s" % (j.get("error") or j.get("message") or "—"))
    return "\n".join(lines)


def _save(result: Dict[str, Any]) -> None:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(os.path.join(RESULTS_DIR, result["id"] + ".json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    with open(os.path.join(RESULTS_DIR, result["id"] + ".md"), "w", encoding="utf-8") as f:
        f.write(result.get("markdown") or "")


def list_reports() -> Dict[str, Any]:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    items: List[Dict[str, Any]] = []
    for fn in sorted(os.listdir(RESULTS_DIR)):
        if not fn.startswith("proc_") or not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(RESULTS_DIR, fn), encoding="utf-8") as f:
                d = json.load(f)
        except Exception:  # noqa: BLE001
            continue
        items.append({"id": d.get("id"), "project": d.get("project"),
                      "total_score": d.get("total_score"), "grade": d.get("grade"),
                      "ts": d.get("ts"), "rounds": d.get("rounds")})
    items.reverse()
    return {"reports": items, "count": len(items)}


def get_report(report_id: str) -> Dict[str, Any]:
    if not report_id.startswith("proc_") or not all(ch.isalnum() or ch == "_" for ch in report_id):
        return {"ok": False, "error": "非法报告 ID"}
    p = os.path.join(RESULTS_DIR, report_id + ".json")
    if not os.path.exists(p):
        return {"ok": False, "error": "报告不存在"}
    with open(p, encoding="utf-8") as f:
        d = json.load(f)
    d["ok"] = True
    return d
