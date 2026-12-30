"""run_history.py — 运行轨迹归档（v12 新增）

每次编排器 run 收敛后，把本轮的「任务图快照 + 事件流 + 产物摘要」归档到
``artifacts/history/<run_id>/``，并在 ``artifacts/history/index.jsonl`` 追加一行。

归档目录 ``history`` 不在 ``artifacts.CATEGORIES`` 内，因此 ``store.reset()``
不会清空它——多次运行的历史会被保留，不会被下一轮重置覆盖。

接口：
    archive_run(store, graph, bus, spec, project_title, codegen_mode, stop_reason)
    list_runs(store, limit=100)            -> 历史运行列表（最新在前）
    get_run(store, run_id)                 -> 单次归档详情（含节点概览）
    read_run_trace(store, run_id, limit)   -> 单次归档的事件流
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

HISTORY_DIR = "history"
INDEX_FILE = "history/index.jsonl"


def _new_run_id() -> str:
    return time.strftime("RUN-%Y%m%d-%H%M%S")


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return ""


def archive_run(store, graph, bus, spec, project_title, codegen_mode,
                stop_reason: str = "") -> Dict[str, Any]:
    """归档当前运行到 ``artifacts/history/<run_id>/``，返回归档摘要；失败返回 {}。

    归档内容：graph.json（任务图快照）、trace.jsonl（事件流，复制当前 trace 文件）、
    summary.json（运行摘要）、spec.json（若存在）。同时向 index.jsonl 追加一行。
    """
    run_id = _new_run_id()
    base = run_id
    seq = 1
    while os.path.isdir(store.abs_path("%s/%s" % (HISTORY_DIR, run_id))):
        run_id = "%s-%d" % (base, seq)
        seq += 1
    prefix = "%s/%s" % (HISTORY_DIR, run_id)
    try:
        prog = graph.progress()
        summary: Dict[str, Any] = {
            "run_id": run_id,
            "archived_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "ts": round(time.time(), 3),
            "project": project_title,
            "codegen_mode": codegen_mode,
            "stop_reason": stop_reason or "converged",
            "progress": prog,
            "task_count": prog.get("total", 0),
            "done": prog.get("done", 0),
            "cancelled": prog.get("cancelled", 0),
            "node_count": len(getattr(graph, "nodes", {})),
            "spec_version": (spec or {}).get("version", ""),
            "feature_count": len((spec or {}).get("feature_keys", [])),
        }
        # 1) 任务图快照
        graph_text = "{}"
        try:
            graph_text = json.dumps(graph.to_dict(), ensure_ascii=False, indent=1)
        except Exception:
            pass
        store.save_rel("%s/graph.json" % prefix, graph_text)
        # 2) 事件流：复制当前 trace 文件内容（在被下一次清空之前）
        trace_text = ""
        trace_path = getattr(bus, "trace_path", "") if bus else ""
        if trace_path:
            trace_text = _read_text(trace_path)
        store.save_rel("%s/trace.jsonl" % prefix, trace_text)
        summary["event_count"] = trace_text.count("\n") if trace_text.strip() else 0
        # 3) 摘要
        store.save_rel("%s/summary.json" % prefix,
                       json.dumps(summary, ensure_ascii=False, indent=1))
        # 4) spec 快照（可选）
        if spec:
            try:
                store.save_rel("%s/spec.json" % prefix,
                               json.dumps(spec, ensure_ascii=False, indent=1))
            except Exception:
                pass
        # 5) 追加到全局索引（append-only，reset 不清空）
        index_abs = store.abs_path(INDEX_FILE)
        os.makedirs(os.path.dirname(index_abs), exist_ok=True)
        with open(index_abs, "a", encoding="utf-8") as f:
            f.write(json.dumps(summary, ensure_ascii=False) + "\n")
        return summary
    except Exception as _e:
        import traceback as _tb
        try:
            _err = os.path.join(os.path.dirname(store.abs_path(INDEX_FILE)),
                                "_last_error.log")
            with open(_err, "w", encoding="utf-8") as _f:
                _f.write(_tb.format_exc())
        except Exception:
            pass
        return {}


def list_runs(store, *, limit: int = 100) -> List[Dict[str, Any]]:
    """返回历史运行列表（最新在前），读 index.jsonl。"""
    out: List[Dict[str, Any]] = []
    try:
        path = store.abs_path(INDEX_FILE)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except Exception:
                            pass
    except Exception:
        pass
    out.reverse()
    return out[:limit]


def get_run(store, run_id: str) -> Optional[Dict[str, Any]]:
    """读取单次归档详情：summary + 节点概览（精简，避免 payload 过大）。"""
    prefix = "%s/%s" % (HISTORY_DIR, run_id)
    try:
        summary = json.loads(store.read("%s/summary.json" % prefix))
    except Exception:
        return None
    result: Dict[str, Any] = dict(summary)
    try:
        graph = json.loads(store.read("%s/graph.json" % prefix))
        result["graph_nodes"] = [
            {"id": n.get("id"), "name": n.get("name"), "status": n.get("status"),
             "type": n.get("type"), "phase": n.get("phase")}
            for n in graph.get("nodes", [])
        ]
        result["graph_version"] = graph.get("version")
    except Exception:
        result["graph_nodes"] = []
    return result


def read_run_trace(store, run_id: str, *, limit: int = 2000) -> List[Dict[str, Any]]:
    """读取单次归档的事件流（最新 limit 条）。"""
    prefix = "%s/%s" % (HISTORY_DIR, run_id)
    out: List[Dict[str, Any]] = []
    try:
        text = store.read("%s/trace.jsonl" % prefix)
    except Exception:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    if limit and len(out) > limit:
        out = out[-limit:]
    return out
