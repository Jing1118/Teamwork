"""bench_service.py — 标准评测台的服务层。

把 benchmark/run_benchmark.py 包装成后端可调用接口：
  · list_cases()   返回标准评测集（缺陷清单 + 判定规则，透明可审计）
  · list_reports() 返回历史评测报告索引
  · get_report()   读取某份报告全文
  · run()          真调模型跑一次评测，落盘 JSON+MD，返回结构化结果

核心口径不变：固定数据集、固定模型、确定性检查器、多次独立运行、
pass@1/pass@k/pass^k/方差 —— 用统计证明流程有效，而非单次模型抽奖。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH_DIR = os.path.join(HERE, "benchmark")
RESULTS_DIR = os.path.join(BENCH_DIR, "results")


def _cases() -> List[Dict[str, Any]]:
    with open(os.path.join(BENCH_DIR, "defects.json"), encoding="utf-8") as f:
        return json.load(f).get("cases", [])


def list_cases() -> Dict[str, Any]:
    cases = _cases()
    # 对外展示时隐去判定关键词的字面值（避免「背答案」），但保留规则类型与缺陷元信息
    public = []
    for c in cases:
        public.append({
            "id": c.get("id"), "title": c.get("title"),
            "severity": c.get("severity"), "target_file": c.get("target_file"),
            "instruction": c.get("instruction"),
            "distractor": bool(c.get("distractor")),
            "detector_rules": [d.get("rule") for d in c.get("detectors", [])],
        })
    return {
        "name": "混合缺陷返工评测集",
        "size": len(public),
        "cases": public,
        "method": "固定数据集 + 固定模型 + 确定性检查器 + 多次独立运行；报 pass@1/pass@k/pass^k 与方差",
        "note": "判定规则字面值不外露，避免针对性背答案；报告里会给每条关闭率。",
    }


def list_reports() -> Dict[str, Any]:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    items = []
    for fn in sorted(os.listdir(RESULTS_DIR)):
        if not fn.endswith(".json"):
            continue
        path = os.path.join(RESULTS_DIR, fn)
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            continue
        bulk = d.get("strategies", {}).get("bulk", {})
        ledg = d.get("strategies", {}).get("ledger", {})
        items.append({
            "id": fn[:-5],
            "runs": d.get("runs"), "model": d.get("model"),
            "model_used": d.get("model_used"),
            "bulk_close_rate": bulk.get("avg_close_rate"),
            "ledger_close_rate": ledg.get("avg_close_rate"),
            "bulk_pass_at_k": bulk.get("pass@k"),
            "ledger_pass_at_k": ledg.get("pass@k"),
            "ts": fn[5:18],  # bench_YYYYMMDD_HHMMSS
        })
    items.reverse()  # 最新在前
    return {"reports": items, "count": len(items)}


def get_report(report_id: str) -> Dict[str, Any]:
    # 防目录穿越：只允许 bench_ 开头、纯字母数字下划线的 id
    if not report_id.startswith("bench_") or not all(ch.isalnum() or ch == "_" for ch in report_id):
        return {"ok": False, "error": "非法报告 ID"}
    md_path = os.path.join(RESULTS_DIR, report_id + ".md")
    json_path = os.path.join(RESULTS_DIR, report_id + ".json")
    if not os.path.exists(md_path):
        return {"ok": False, "error": "报告不存在"}
    with open(md_path, encoding="utf-8") as f:
        md = f.read()
    data: Dict[str, Any] = {}
    if os.path.exists(json_path):
        with open(json_path, encoding="utf-8") as f:
            data = json.load(f)
    return {"ok": True, "id": report_id, "markdown": md, "summary": data.get("strategies", {})}


def run(*, runs: int = 3, offline: bool = False) -> Dict[str, Any]:
    """真调模型跑一次评测并落盘。返回报告 id 与汇总。"""
    import config
    from benchmark import run_benchmark as rb

    runs = max(1, min(int(runs or 3), 10))
    if not offline and not config.real_enabled():
        return {"ok": False, "error": "真实模型未启用，无法评测；请配置 API Key 或用离线模式验证管道"}
    summary = rb.run_one(runs, offline)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    report_id = "bench_" + stamp
    with open(os.path.join(RESULTS_DIR, report_id + ".json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    with open(os.path.join(RESULTS_DIR, report_id + ".md"), "w", encoding="utf-8") as f:
        f.write(rb.to_markdown(summary))
    return {
        "ok": True, "id": report_id, "runs": runs,
        "model": summary.get("model"), "model_used": summary.get("model_used"),
        "strategies": summary.get("strategies", {}),
        "markdown": rb.to_markdown(summary),
    }
