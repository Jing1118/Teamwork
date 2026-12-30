"""diagnose.py — 编排助手「自诊断」引擎（不依赖真实大模型，纯本地证据推理）

设计目标（对应用户诉求）：
    用户说「XX 出问题了 / 为什么失败 / 帮我排查一下」，助手不是空泛聊天，
    而是**主动去翻现场证据**——任务图失败节点、问题台账 issues.jsonl、
    事件轨迹、测试结果、final_project 产物完整性——定位到具体的出问题的点，
    给出「现象 → 证据 → 定位 → 修复建议」的可执行结论，并能一键修复。

为什么不用 LLM：
    默认交付包里 llm_config.json 的 key 是占位符，真实模型连不上。自诊断必须
    在离线状态下也能给出**基于真实数据**的结论，因此全部用规则 + 静态分析实现；
    LLM 只作为可选的「措辞润色」，不参与证据判定（有则更好，无也照样工作）。

数据来源（全部只读，绝不改动任务图）：
    1) TaskGraph   —— 失败/卡住/重试过多/带 issues 的节点、test_result、se_data；
    2) store       —— issues.jsonl 问题台账、artifacts 索引、final_project 文件；
    3) bus         —— trace 事件里的 error_routed / task_failed / gate_rejected 等；
    4) spec        —— 期望的功能点（feature_keys），与生成的应用实际文件比对。

公开 API：
    is_diagnosis(text)            -> bool   是否是在「报问题 / 请求排查」
    diagnose(graph, store, bus, *, text, spec=None, final_dir=None,
              preview=None, events=None) -> dict 结构化诊断报告
    suggest_reply(report)         -> str    给前端 ChatPanel 的 markdown 文本

纯标准库，所有读取都做兜底，任何异常只降级为「无证据」，绝不抛回主流程。
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import state as st

# ---------------------------------------------------------------- 意图识别

#: 明确在「报问题 / 求诊断」的说法
_DIAGNOSIS_HINTS = (
    "出问题", "哪里错", "哪里出问题", "怎么回事", "为什么失败", "为什么没",
    "为什么没过", "为什么卡", "排查", "诊断", "检查一下", "帮我看看",
    "不行", "不好使", "不好用", "报错", "失败了", "没生成", "没通过",
    "打不开", "起不来", "启动不了", "不对劲", "有问题", "什么情况",
    "怎么没", "为何", "故障", "异常", "为什么是", "怎么还",
)
#: 指向具体关注面的关键词（用于聚焦扫描）
_FOCUS_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "tests": ("测试", "用例", "断言", "test", "失败", "不过", "通过率", "unittest"),
    "deploy": ("部署", "启动", "打不开", "端口", "访问", "预览", "起不来", "上线"),
    "artifacts": ("产物", "文件", "生成", "没生成", "缺失", "少了", "应用", "工程"),
    "gates": ("评审", "门禁", "卡住", "待评审", "review", "gate", "没过"),
    "progress": ("进度", "收敛", "不动", "一直", "卡", "循环", "跑不完", "100"),
    "build": ("编译", "语法", "构建", "build", "空壳", "报错"),
    "feature": ("功能", "随手记", "分类", "统计", "提醒", "导出", "接口"),
}


def is_diagnosis(text: str) -> bool:
    """判断用户输入是否是在「报问题 / 请求排查」。"""
    t = (text or "").strip()
    if not t:
        return False
    if any(h in t for h in _DIAGNOSIS_HINTS):
        return True
    # 「XX 怎么 / XX 为什么」的疑问句也算，但排除纯流程变更指令
    if ("怎么" in t or "为什么" in t or "为何" in t) and not any(
        k in t for k in ("插入", "新增", "重做", "取消", "加一个", "阶段")
    ):
        return True
    return False


def _detect_focus(text: str) -> List[str]:
    t = (text or "").lower()
    hits: List[Tuple[int, str]] = []
    for focus, kws in _FOCUS_KEYWORDS.items():
        score = sum(1 for k in kws if k.lower() in t)
        if score:
            hits.append((score, focus))
    hits.sort(key=lambda x: (-x[0], x[1]))
    return [f for _, f in hits] or ["all"]


def _detect_target(text: str) -> Optional[str]:
    """从话里抽取任务编号（T-006 / R-T-003）或功能关键词。"""
    import re
    m = re.search(r"\b((?:R-)?T-\d{2,3})\b", text or "", re.I)
    return m.group(1).upper() if m else None


# ---------------------------------------------------------------- 证据采集

def _severity_rank(level: str) -> int:
    return {"blocker": 0, "error": 0, "warn": 1, "warning": 1, "info": 2}.get(
        str(level).lower(), 2)


def _collect_nodes(graph) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "failed": [], "stuck": [], "retried": [], "with_issues": [],
        "test_failures": [], "total": 0,
    }
    if graph is None:
        return out
    try:
        nodes = list(graph.nodes.values())
    except Exception:
        try:
            nodes = list(graph.node_list())
        except Exception:
            nodes = []
    out["total"] = len(nodes)
    for n in nodes:
        try:
            nid = getattr(n, "id", "?")
            nm = getattr(n, "name", "")
            status = getattr(n, "status", "")
            attempts = int(getattr(n, "attempts", 0) or 0)
            meta = getattr(n, "meta", None) or {}
            issues = list(getattr(n, "issues", None) or [])
            base = {"id": nid, "name": nm, "status": status,
                    "type": getattr(n, "type", ""), "phase": getattr(n, "phase", ""),
                    "attempts": attempts}
            if status == st.FAILED:
                out["failed"].append({**base, "issues": issues[:6],
                                      "error_policy": getattr(n, "error_policy", None) or {}})
            if status == st.REVIEW or str(status) == "gate":
                out["stuck"].append(base)
            if attempts >= 2 and status != st.DONE:
                out["retried"].append(base)
            if issues:
                out["with_issues"].append({**base,
                                           "issues": [str(i.get("text", i)) if isinstance(i, dict) else str(i)
                                                      for i in issues[:6]]})
            tr = meta.get("test_result")
            if isinstance(tr, dict) and (tr.get("failed", 0) or tr.get("errors", 0)):
                out["test_failures"].append({
                    **base,
                    "passed": tr.get("passed", 0), "total": tr.get("total", 0),
                    "failed": tr.get("failed", 0), "errors": tr.get("errors", 0),
                    "log_path": tr.get("log_path", ""),
                    "failures": (tr.get("failures") or [])[:6],
                })
        except Exception:
            continue
    return out


def _collect_issues(store) -> List[Dict[str, Any]]:
    try:
        rows = list(store.read_issues() or [])
    except Exception:
        return []
    rows.sort(key=lambda r: _severity_rank(r.get("level", "info")))
    return rows[:40]


def _collect_events(bus, events) -> Dict[str, Any]:
    raw: List[Dict[str, Any]] = []
    if events is None and bus is not None:
        for fn in ("all_events", "recent_events"):
            try:
                f = getattr(bus, fn, None)
                if callable(f):
                    raw = list(f() or [])
                    break
            except Exception:
                continue
    elif isinstance(events, list):
        raw = events
    negative_kinds = ("error_routed", "task_failed", "gate_rejected", "change_failed",
                      "fault_injected", "retry_exhausted", "plan_failed", "test_failed",
                      "review_failed")
    bad = [e for e in raw if str(e.get("event", "")) in negative_kinds]
    return {"total": len(raw), "negative": bad[-30:]}


def _collect_spec_features(spec) -> List[str]:
    if not isinstance(spec, dict):
        return []
    keys = list(spec.get("feature_keys") or [])
    if keys:
        return [str(k) for k in keys]
    feats = (spec.get("features") or [])
    out: List[str] = []
    for f in feats:
        if isinstance(f, dict):
            k = f.get("key") or f.get("id")
            if k:
                out.append(str(k))
        elif f:
            out.append(str(f))
    return out


def _collect_final_project(final_dir: str, spec) -> Dict[str, Any]:
    out: Dict[str, Any] = {"exists": False, "dir": final_dir or "", "missing": [],
                           "syntax_errors": [], "feature_files": [], "feature_missing": [],
                           "test_files": 0}
    if not final_dir or not os.path.isdir(final_dir):
        out["missing"].append("final_project（整套生成工程不存在）")
        return out
    out["exists"] = True
    # 关键骨架文件
    required = ["main.py", "requirements.txt", "README.md"]
    for rel in required:
        if not os.path.isfile(os.path.join(final_dir, rel)):
            out["missing"].append(rel)
    for d in ("app", "web", "tests"):
        if not os.path.isdir(os.path.join(final_dir, d)):
            out["missing"].append(d + "/")
    # 期望功能 → 实际文件
    for key in _collect_spec_features(spec):
        rel = os.path.join("app", "features", key + ".py")
        fp = os.path.join(final_dir, rel)
        if os.path.isfile(fp):
            out["feature_files"].append(key)
        else:
            out["feature_missing"].append(key)
    # 语法体检（只查 .py，跳过 pycache）
    for dp, dns, fns in os.walk(final_dir):
        dns[:] = [d for d in dns if d not in ("__pycache__", ".git", "data")]
        for fn in fns:
            if not fn.endswith(".py"):
                continue
            if fn.startswith("test_"):
                out["test_files"] += 1
            fp = os.path.join(dp, fn)
            try:
                with open(fp, encoding="utf-8") as fh:
                    src = fh.read()
                compile(src, fp, "exec")
            except SyntaxError as e:
                out["syntax_errors"].append(
                    "%s:%s %s" % (os.path.relpath(fp, final_dir), e.lineno, e.msg))
            except Exception:
                pass
    return out


# ---------------------------------------------------------------- 分析与结论

def _mkfinding(fid: str, severity: str, category: str, title: str,
               detail: str, evidence: List[str],
               location: Optional[Dict[str, Any]] = None,
               fix: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "id": fid, "severity": severity, "category": category,
        "title": title, "detail": detail,
        "evidence": [str(e) for e in evidence if e],
        "location": location or {}, "fix": fix or {},
    }


def _analyze(nodes: Dict[str, Any], issues: List[Dict[str, Any]],
             events: Dict[str, Any], fp: Dict[str, Any],
             focuses: List[str], target: Optional[str], text: str) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    n = 0

    def nid() -> str:
        nonlocal n
        n += 1
        return "F%d" % n

    want = lambda cat: ("all" in focuses or cat in focuses)

    # 1) 失败任务（最高优先级，直接给出定位 + 重做建议）
    if want("build") or want("all") or want("tests") or want("progress"):
        for node in nodes.get("failed", []):
            if target and node["id"] != target:
                continue
            ev = ["状态=failed，已尝试 %d 次" % node["attempts"]]
            ev += ["问题台账：" + (x.get("text", str(x)) if isinstance(x, dict) else str(x))
                   for x in node.get("issues", [])[:3]]
            findings.append(_mkfinding(
                nid(), "blocker", "node", "任务 %s 失败：%s" % (node["id"], node["name"]),
                "该任务在任务图中处于 failed 状态，是流程不收敛的直接原因。", ev,
                location={"task_id": node["id"], "phase": node.get("phase", "")},
                fix={"label": "重做 %s 及其下游" % node["id"],
                     "ops": [{"type": "REDO", "task_id": node["id"]}]}))

    # 2) 测试失败（带具体用例与日志）
    if want("tests"):
        for node in nodes.get("test_failures", []):
            ev = ["%s/%s 通过，失败 %s，错误 %s" % (
                node.get("passed", 0), node.get("total", 0),
                node.get("failed", 0), node.get("errors", 0))]
            if node.get("log_path"):
                ev.append("日志：" + node["log_path"])
            ev += ["失败用例：" + str(f) for f in node.get("failures", [])[:4]]
            findings.append(_mkfinding(
                nid(), "blocker", "tests", "%s 测试未通过：%s" % (node["id"], node["name"]),
                "测试节点记录了失败用例，说明生成代码存在功能缺陷。", ev,
                location={"task_id": node["id"]},
                fix={"label": "重跑测试 %s" % node["id"],
                     "ops": [{"type": "REDO", "task_id": node["id"]}]}))

    # 3) 重试过多但没完成（疑似并发/时序问题）
    if want("progress") or want("all"):
        hot = [x for x in nodes.get("retried", []) if x["status"] != st.DONE]
        if hot:
            ev = ["%s(%s) 已尝试 %d 次仍为 %s" % (
                x["id"], x["name"], x["attempts"], x["status"]) for x in hot[:6]]
            findings.append(_mkfinding(
                nid(), "warn", "progress", "%d 个任务反复重试未收敛" % len(hot),
                "多次重试通常意味着依赖产物缺失或并发写冲突，会拖住整体进度。", ev,
                location={"task_ids": [x["id"] for x in hot[:6]]},
                fix={"label": "重做最靠前的卡点 %s" % hot[0]["id"],
                     "ops": [{"type": "REDO", "task_id": hot[0]["id"]}]}))

    # 4) 卡在评审/门禁
    if want("gates") or want("all"):
        stuck = nodes.get("stuck", [])
        if stuck:
            ev = ["%s(%s) 状态=%s" % (x["id"], x["name"], x["status"]) for x in stuck[:6]]
            findings.append(_mkfinding(
                nid(), "info", "gates", "%d 个任务停在评审/门禁" % len(stuck),
                "这些节点在等待人工确认（gate approve），不是故障；确认后流程会继续。", ev,
                location={"task_ids": [x["id"] for x in stuck[:6]]},
                fix={"label": "批准门禁 %s" % stuck[0]["id"],
                     "ops": [{"type": "GATE_APPROVE", "task_id": stuck[0]["id"]}]}))

    # 5) 问题台账里的阻塞/告警（聚合，去重）
    # 阻塞项属于「无论如何都该上报」的硬问题：即使用户只问了某一焦点，也主动报出来，
    # 这才符合「你说出问题，助手自己去找那个出问题的点」——不被提问措辞局限。
    blocker_issues = [i for i in issues if _severity_rank(i.get("level")) <= 0]
    if blocker_issues:
        ev = ["[%s] %s %s：%s" % (
            i.get("level", ""), i.get("task_id", ""), i.get("stage", ""),
            i.get("text", "")) for i in blocker_issues[:6]]
        findings.append(_mkfinding(
            nid(), "blocker", "issues", "问题台账有 %d 条阻塞项" % len(blocker_issues),
            "评审/静态校验记录的阻塞级问题，需处理后才能交付。", ev,
            location={"task_ids": sorted(set(str(i.get("task_id", "")) for i in blocker_issues))[:6]},
            fix={"label": "补一次性修复任务",
                 "ops": [{"type": "INVOKE", "agent_type": "coding",
                          "name": "修复阻塞问题（诊断生成）"}]}))

    # 6) 负面事件轨迹
    neg = events.get("negative", [])
    if want("all") or want("progress") or want("tests"):
        if neg:
            ev = ["事件 %s @%s：%s" % (
                e.get("event"), e.get("task_id") or "-",
                str(e.get("payload", ""))[:120]) for e in neg[-6:]]
            findings.append(_mkfinding(
                nid(), "warn", "events", "轨迹中出现 %d 条异常事件" % len(neg),
                "事件流里有失败/回退/门禁拒绝记录，可据此回溯当时的出错环节。", ev,
                location={"task_ids": sorted(set(str(e.get("task_id", "")) for e in neg
                                                   if e.get("task_id")))[:6]},
                fix={}))

    # 7) 生成工程完整性（产物 / 部署 / 生成功能）
    if want("artifacts") or want("deploy") or want("feature") or want("all"):
        if not fp.get("exists"):
            findings.append(_mkfinding(
                nid(), "blocker", "artifacts", "生成工程不存在",
                "还没有可部署的产物，需要先跑一轮编排生成 final_project。",
                fp.get("missing", ["final_project 目录缺失"]),
                location={"dir": fp.get("dir", "")},
                fix={"label": "补一次集成交付任务",
                     "ops": [{"type": "INVOKE", "agent_type": "integrate",
                              "name": "生成最终工程（诊断补建）"}]}))
        else:
            if fp.get("missing"):
                findings.append(_mkfinding(
                    nid(), "blocker", "artifacts", "生成工程缺少关键文件/目录",
                    "缺这些骨架文件会直接导致部署或启动失败。", fp["missing"],
                    location={"dir": fp["dir"]},
                    fix={"label": "补一次集成交付任务",
                         "ops": [{"type": "INVOKE", "agent_type": "integrate",
                                  "name": "补齐生成工程缺失文件（诊断补建）"}]}))
            if fp.get("syntax_errors"):
                findings.append(_mkfinding(
                    nid(), "blocker", "build", "生成代码有 %d 处语法错误" % len(fp["syntax_errors"]),
                    "语法错误会让 import 直接失败，是「打不开 / 起不来」的常见根因。",
                    fp["syntax_errors"][:8], location={"dir": fp["dir"]},
                    fix={"label": "重做编码任务",
                         "ops": [{"type": "INVOKE", "agent_type": "coding",
                                  "name": "修复生成代码语法错误（诊断生成）"}]}))
            if fp.get("feature_missing"):
                findings.append(_mkfinding(
                    nid(), "blocker", "feature", "期望功能未生成：%s" % "、".join(fp["feature_missing"]),
                    "规格里声明了这些功能，但生成工程里没有对应实现文件。",
                    ["缺功能文件 app/features/<key>.py：" + k for k in fp["feature_missing"]],
                    location={"dir": fp["dir"]},
                    fix={"label": "补功能实现任务",
                         "ops": [{"type": "INVOKE", "agent_type": "coding",
                                  "name": "补齐缺失功能：" + "、".join(fp["feature_missing"])}]}))
            if want("tests") and fp.get("test_files", 0) == 0:
                findings.append(_mkfinding(
                    nid(), "warn", "tests", "生成工程没有任何测试用例",
                    "tests/ 下没有 test_*.py，测试节点会因 0 用例而跳过。",
                    ["tests/ 未发现 test_*.py"], location={"dir": fp["dir"]},
                    fix={"label": "补测试任务",
                         "ops": [{"type": "INVOKE", "agent_type": "test",
                                  "name": "为生成工程补测试用例（诊断生成）"}]}))

    # 8) 指定了任务编号但没找到任何相关证据
    if target and not findings:
        hit = any(target in (f.get("location") or {}).get("task_ids", []) or
                  (f.get("location") or {}).get("task_id") == target for f in findings)
        if not hit:
            findings.append(_mkfinding(
                nid(), "info", "node", "未发现与 %s 相关的异常" % target,
                "按当前证据（任务状态 / 台账 / 事件 / 产物），该任务没有失败记录。",
                ["任务图中未命中失败/重试/问题记录"], location={"task_id": target},
                fix={}))

    order = {"blocker": 0, "warn": 1, "info": 2}
    findings.sort(key=lambda f: order.get(f["severity"], 3))
    return findings


def _reply(report: Dict[str, Any]) -> str:
    if not report["findings"]:
        return ("我把任务图、问题台账、事件轨迹和生成工程都排查了一遍，"
                "没有发现异常。当前进度 %s。" % report.get("progress_text", "正常"))
    lines = ["我把任务图、问题台账、事件轨迹和生成工程都翻了一遍，定位到 %d 处问题："
             % len(report["findings"]), ""]
    icon = {"blocker": "🔴", "warn": "🟠", "info": "🔵"}
    for f in report["findings"]:
        lines.append("%s **%s**" % (icon.get(f["severity"], "·"), f["title"]))
        lines.append("   - 定位：%s" % (f.get("location") or "见证据"))
        if f["evidence"]:
            lines.append("   - 证据：" + "；".join(f["evidence"][:3]))
        lines.append("   - 说明：" + f["detail"])
        if f.get("fix", {}).get("label"):
            lines.append("   - 建议修复：%s（点下方按钮可一键执行）" % f["fix"]["label"])
        lines.append("")
    return "\n".join(lines).rstrip()


# ---------------------------------------------------------------- 主入口

def diagnose(graph, store, bus, *, text: str = "", spec=None,
             final_dir: Optional[str] = None, preview=None,
             events=None) -> Dict[str, Any]:
    """对当前编排现场做一次完整自诊断，返回结构化报告（不改任务图）。"""
    focuses = _detect_focus(text)
    target = _detect_target(text)
    nodes = _collect_nodes(graph)
    issues = _collect_issues(store)
    ev = _collect_events(bus, events)
    fp = _collect_final_project(final_dir or "", spec)
    findings = _analyze(nodes, issues, ev, fp, focuses, target, text or "")

    try:
        prog = graph.progress() if graph else {}
        progress_text = "%d/%d 完成（%s%%）" % (
            prog.get("done", 0), prog.get("total", 0), round(prog.get("percent", 0)))
    except Exception:
        progress_text = "正常"

    blockers = sum(1 for f in findings if f["severity"] == "blocker")
    summary = ("发现 %d 处阻塞、%d 处警告" % (
        blockers, sum(1 for f in findings if f["severity"] == "warn"))) \
        if findings else "未发现异常"

    # 一键修复：只取带 ops 的前 3 条，去重
    fixes: List[Dict[str, Any]] = []
    seen = set()
    for f in findings:
        fx = f.get("fix") or {}
        if not fx.get("ops"):
            continue
        key = tuple((o.get("type"), o.get("task_id"), o.get("name")) for o in fx["ops"])
        if key in seen:
            continue
        seen.add(key)
        fixes.append({"finding_id": f["id"], "label": fx["label"], "ops": fx["ops"]})
        if len(fixes) >= 3:
            break

    report: Dict[str, Any] = {
        "ok": True,
        "action": "DIAGNOSE",
        "query": text or "",
        "focus": focuses,
        "target": target,
        "healthy": not findings,
        "summary": summary,
        "progress_text": progress_text,
        "findings": findings,
        "fixes": fixes,
        "evidence_counts": {
            "nodes": nodes.get("total", 0), "issues": len(issues),
            "events": ev.get("total", 0), "negative_events": len(ev.get("negative", [])),
            "final_project_exists": fp.get("exists", False),
        },
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    report["reply"] = _reply(report)
    return report


if __name__ == "__main__":  # 手动自测入口
    import json
    from demo_graph import build_demo_graph
    from artifacts import get_store
    g = build_demo_graph()
    print(json.dumps(diagnose(g, get_store(), None, text="检查一下，哪里出问题了"),
                     ensure_ascii=False, indent=1))
