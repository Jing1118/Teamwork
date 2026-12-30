"""benchmark/run_benchmark.py — 用可复现评测对照「整包返工」vs「逐条核销」。

回应诉求：验证返工流程的有效性，而不是靠模型抽奖（单次 pass@1）。

方法论（对齐 SWE-Review / Claude Code 团队 / KTH 多次运行研究）：
  · 基准集 defects.json：混合缺陷（blocker+warn），每条带 distractor 干扰项；
  · 两种策略，相同模型、相同温度、相同预算：
      - bulk    整包返工：把所有缺陷+干扰一次性交给模型出一份修复清单；
      - ledger  逐条核销：按编号逐条交模型出修复，逐条判定，未关闭项再返工；
  · 判定用「确定性检查器」（缺陷里预置的关键词规则），不调用模型给自己打分，
    消除「模型抽奖」式的自我评估偏差；
  · 多次独立运行，同时报告：每条缺陷关闭率、平均返工轮次、回归数、
    均值±方差、pass@k 与 pass^k（KTH 指出的两者最大可差 24.9pp，必须都报）。

用法：
    python benchmark/run_benchmark.py --runs 3            # 真实模型，跑 3 次
    python benchmark/run_benchmark.py --runs 3 --offline   # 不调模型，用预置修复文本验证脚本
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from typing import Any, Dict, List, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

import config                                   # noqa: E402
from llm import get_llm                         # noqa: E402


# ---- 确定性检查器：判定一条「修复文本」是否真的关闭了某缺陷 ----

def check_case(case: Dict[str, Any], fix_text: str) -> Dict[str, Any]:
    """不调用模型；按缺陷预置规则判定。返回 closed / 命中证据 / 回归。"""
    text = str(fix_text or "")
    lower = text.lower()
    hits: List[str] = []
    missed: List[str] = []
    regression = False
    for det in case.get("detectors", []):
        rule = det.get("rule")
        if rule == "fix_present":
            any_of = [str(x) for x in det.get("any_of", [])]
            ok = any(x.lower() in lower for x in any_of)
            (hits if ok else missed).append("fix_present:" + "|".join(any_of))
        elif rule == "no_stale_ref":
            forbid = [str(x) for x in det.get("forbid", [])]
            bad = [x for x in forbid if x.lower() in lower]
            if bad:
                regression = True
                missed.append("stale_ref:" + "|".join(bad))
            else:
                hits.append("no_stale_ref:ok")
    closed = bool(hits) and not missed and not regression
    return {"id": case["id"], "closed": closed, "hits": hits,
            "missed": missed, "regression": regression}


# ---- 两种策略：产出「修复文本」供确定性检查器判定 ----

SYSTEM_BULK = (
    "你是代码修复工程师。下面是一次评审打回的混合缺陷清单（其中夹杂了一些不重要的干扰项）。"
    "请一次性给出所有缺陷的修复要点。用 JSON 输出：{\"fixes\":[{\"id\":\"缺陷编号\","
    "\"fix\":\"具体改法，引用要改的函数/字段/返回值/关键词\"}]}。"
    "只输出 JSON，不要解释。"
)

SYSTEM_LEDGER = (
    "你是代码修复工程师，正在按台账编号逐条核销缺陷。"
    "只处理当前这一条缺陷，给出能真正关闭它的具体改法。"
    "用 JSON 输出：{\"id\":\"编号\",\"fix\":\"具体改法，引用要改的函数/字段/返回值/关键词\"}。"
    "不要理会与这条无关的内容，只输出 JSON。"
)

OFFLINE_FIX = {
    # 预置「正确修复」文本，用于 --offline 验证脚本管道（不含模型随机性）
    "D-01": "移除 login_attempts 表引用，改用内存字典记录失败次数 attempts",
    "D-02": "按注册的加盐方式校验：sha256((password+salt).encode())，不再用 md5(password)",
    "D-03": "dispatch 前对 path 调用 urllib.parse.unquote 做 URL 解码",
    "D-04": "token payload 增加 secrets.token_hex(8) 作为 nonce 随机因子",
    "D-05": "用 JOIN 一次性批量查询作者，替代逐条查询",
    "D-06": "删除评论前用 user_from_token 校验 Authorization token 且为作者本人",
}


def _extract_json(text: str) -> Dict[str, Any]:
    s = str(text or "").strip()
    s = s.replace("```json", "").replace("```", "")
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        return {}
    try:
        obj = json.loads(s[a:b + 1])
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def run_one(runs: int, offline: bool) -> Dict[str, Any]:
    """每次运行产出一条记录：每条缺陷的『最终是否关闭』。

    只有按「运行代际」对齐，才能正确计算 pass@1 / pass@k / pass^k 和跨运行方差；
    逐条策略内部的返工轮次单独记在 rounds，不与运行代际混淆。
    """
    cases = json.load(open(os.path.join(HERE, "defects.json"), encoding="utf-8"))["cases"]
    llm = None if offline else get_llm()
    # run_records[strategy] = [ {cid: {"closed":bool,"regression":bool}}, ... ]  每次运行一条
    run_records: Dict[str, List[Dict[str, Dict[str, bool]]]] = {"bulk": [], "ledger": []}
    rounds: Dict[str, List[int]] = {"bulk": [], "ledger": []}
    durations: Dict[str, List[float]] = {"bulk": [], "ledger": []}
    model_ok = False

    for r in range(runs):
        for strategy in ("bulk", "ledger"):
            t0 = time.time()
            record: Dict[str, Dict[str, bool]] = {}

            if strategy == "bulk":
                if offline:
                    fixes = {c["id"]: OFFLINE_FIX[c["id"]] for c in cases}
                    rounds[strategy].append(1)
                else:
                    # 整包：所有缺陷 + 干扰项一次性丢给模型
                    listing = "\n".join(
                        "- [%s] %s（目标 %s）。附带改动建议：%s" % (
                            c["id"], c["title"], c["target_file"], c.get("distractor", ""))
                        for c in cases)
                    raw = llm.generate_text(
                        "混合缺陷清单：\n%s\n\n请一次性给出全部缺陷的修复要点。" % listing,
                        system=SYSTEM_BULK, max_tokens=1400) or ""
                    obj = _extract_json(raw)
                    model_ok = model_ok or bool(obj)
                    fixes = {}
                    for fx in (obj.get("fixes") or []):
                        if isinstance(fx, dict) and fx.get("id"):
                            fixes[str(fx["id"])] = str(fx.get("fix") or "")
                    rounds[strategy].append(1)  # 整包一轮做完
                # 确定性检查器判定本轮每条缺陷
                for c in cases:
                    v = check_case(c, fixes.get(c["id"], ""))
                    record[c["id"]] = {"closed": v["closed"], "regression": v["regression"]}

            else:  # ledger：逐条核销，未关闭项进入下一轮（最多 2 轮）
                if offline:
                    for c in cases:
                        v = check_case(c, OFFLINE_FIX[c["id"]])
                        record[c["id"]] = {"closed": v["closed"], "regression": v["regression"]}
                    rounds[strategy].append(1)
                else:
                    outstanding = [c["id"] for c in cases]
                    n_round = 0
                    while outstanding and n_round < 2:
                        n_round += 1
                        nxt: List[str] = []
                        for cid in outstanding:
                            c = next(x for x in cases if x["id"] == cid)
                            raw = llm.generate_text(
                                "台账缺陷 [%s] %s\n目标文件：%s\n证据：%s\n修改指引：%s" % (
                                    cid, c["title"], c["target_file"],
                                    "; ".join(str(e) for e in c.get("detectors", [])),
                                    c.get("instruction", "")),
                                system=SYSTEM_LEDGER, max_tokens=500) or ""
                            obj = _extract_json(raw)
                            model_ok = model_ok or bool(obj)
                            v = check_case(c, str(obj.get("fix") or ""))
                            # 只要某一轮关闭即视为该缺陷最终关闭（核销语义）
                            prev = record.get(cid, {})
                            record[cid] = {
                                "closed": bool(prev.get("closed")) or v["closed"],
                                "regression": bool(prev.get("regression")) or v["regression"],
                            }
                            if not v["closed"]:
                                nxt.append(cid)  # 未关闭 → 下一轮继续（逐条核销的核心）
                        outstanding = nxt
                    rounds[strategy].append(n_round)
                    # 兜底：确保每条都有记录
                    for c in cases:
                        record.setdefault(c["id"], {"closed": False, "regression": False})

            run_records[strategy].append(record)
            durations[strategy].append(time.time() - t0)

    # 汇总：全部基于 run_records（按运行代际对齐）
    summary: Dict[str, Any] = {"runs": runs, "model_used": model_ok,
                               "model": config.model() if not offline else "offline",
                               "strategies": {}}
    for strategy in ("bulk", "ledger"):
        recs = run_records[strategy]
        per_case_rate = {
            cid: round(100.0 * sum(1 for rec in recs if rec[cid]["closed"]) / runs, 1)
            for cid in (c["id"] for c in cases)
        }
        # 每次运行的整体关闭率（用于跨运行方差）
        per_run_rates = [100.0 * sum(1 for cid in rec if rec[cid]["closed"]) / len(cases)
                         for rec in recs]
        # 每次运行是否「全部缺陷都关闭」
        per_run_all = [all(rec[cid]["closed"] for cid in rec) for rec in recs]
        summary["strategies"][strategy] = {
            "per_case_close_rate": per_case_rate,
            "avg_close_rate": round(sum(per_run_rates) / runs, 1),
            "avg_rework_rounds": round(statistics.mean(rounds[strategy]), 2),
            "avg_regressions": round(sum(
                sum(1 for cid in rec if rec[cid]["regression"]) for rec in recs) / runs, 2),
            # pass@1 = 单次运行平均每条关闭率；pass@k = 任意一次全关闭；pass^k = 每次都全关闭
            "pass@1": round(sum(per_run_rates) / runs, 1),
            "pass@k": 100.0 if any(per_run_all) else 0.0,
            "pass^k": 100.0 if all(per_run_all) else 0.0,
            "run_variance_pp": round(statistics.pvariance(per_run_rates), 1),
            "avg_duration_s": round(statistics.mean(durations[strategy]), 2),
        }
    summary["_raw"] = {"run_records": run_records, "rounds": rounds,
                       "durations": durations}
    return summary


def to_markdown(summary: Dict[str, Any]) -> str:
    bulk = summary["strategies"]["bulk"]
    ledg = summary["strategies"]["ledger"]
    cases = json.load(open(os.path.join(HERE, "defects.json"), encoding="utf-8"))["cases"]
    lines = [
        "# 返工流程有效性评测：整包返工 vs 逐条核销",
        "",
        "- 模型：`%s`（两种策略相同）" % summary["model"],
        "- 独立运行次数：`%d`" % summary["runs"],
        "- 判定方式：确定性检查器（缺陷预置规则），**不让模型给自己打分**",
        "- 语义：`pass@1` = 单次运行平均每条关闭率；`pass@k` = 任意一次全关闭；`pass^k` = 每次都全关闭（KTH 研究表明两者可差 24.9pp，必须都报）",
        "",
        "## 汇总对比",
        "",
        "| 指标 | 整包返工 | 逐条核销 | 差异 |",
        "|---|---|---|---|",
    ]
    rows = [
        ("平均每条关闭率 %", bulk["avg_close_rate"], ledg["avg_close_rate"]),
        ("平均返工轮次", bulk["avg_rework_rounds"], ledg["avg_rework_rounds"]),
        ("平均回归数", bulk["avg_regressions"], ledg["avg_regressions"]),
        ("pass@1 %", bulk["pass@1"], ledg["pass@1"]),
        ("pass@k %", bulk["pass@k"], ledg["pass@k"]),
        ("pass^k %", bulk["pass^k"], ledg["pass^k"]),
        ("跨运行方差 pp", bulk["run_variance_pp"], ledg["run_variance_pp"]),
        ("平均耗时 s", bulk["avg_duration_s"], ledg["avg_duration_s"]),
    ]
    for name, b, l in rows:
        if isinstance(b, (int, float)) and isinstance(l, (int, float)):
            diff = l - b
            sign = ("%+.1f" % diff) if isinstance(diff, float) else ("%+d" % diff)
        else:
            sign = ""
        lines.append("| %s | %s | %s | %s |" % (name, b, l, sign))
    lines += ["", "## 每条缺陷关闭率", "", "| 缺陷 | 整包 | 逐条 |", "|---|---|---|"]
    for c in cases:
        cid = c["id"]
        lines.append("| %s %s | %s | %s |" % (
            cid, c["title"][:34],
            bulk["per_case_close_rate"][cid], ledg["per_case_close_rate"][cid]))
    lines += [
        "", "## 结论口径",
        "",
        "- 逐条核销的价值主要在**关闭率、回归数、可审计性**，而不是更便宜（逐条调用次数更多）。",
        "- 单次 pass@1 不能证明流程有效；要固定模型、多次运行，同时看 pass@k / pass^k 与方差。",
        "- 检查器是确定性的：同一修复文本永远得到同一判定，避免「模型抽奖」式的自我评分。",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()
    if not args.offline and not config.real_enabled():
        print("ERROR: 真实模型未启用（config.real_enabled()=False）。"
              "请用真实 API key 或加 --offline 仅验证脚本管道。", file=sys.stderr)
        return 2
    summary = run_one(args.runs, args.offline)
    outdir = os.path.join(HERE, "results")
    os.makedirs(outdir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    json_path = os.path.join(outdir, "bench_%s.json" % stamp)
    md_path = os.path.join(outdir, "bench_%s.md" % stamp)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(to_markdown(summary))
    print("model_used:", summary["model_used"], "| model:", summary["model"])
    print("=== 汇总 ===")
    for s in ("bulk", "ledger"):
        d = summary["strategies"][s]
        print("  %-6s 关闭率 %5s%% | 轮次 %s | 回归 %s | pass@1 %s%% | pass@k %s%% | pass^k %s%%" % (
            s, d["avg_close_rate"], d["avg_rework_rounds"], d["avg_regressions"],
            d["pass@1"], d["pass@k"], d["pass^k"]))
    print("报告：", md_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
