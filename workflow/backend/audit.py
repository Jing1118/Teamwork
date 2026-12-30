"""audit.py — 每节点可观测性与审计台账（9 要素）

对应《完整功能文档》15.7「可观测性和审计」：
  1) 哪个 Agent、哪个模型版本执行
  2) 输入和输出摘要
  3) 消耗的 token、耗时、成本
  4) 工具调用和失败原因
  5) 谁审批、审批意见
  6) 产物版本和提交记录
  7) 状态变化时间线

所有记录 append-only 写入 artifacts/audit/nodes.jsonl，同时保留内存索引供
/api/audit 与人工门禁审批包实时读取。token/成本按参考单价估算，明确标注
「估算」与「实际以账单为准」，不伪造精确计费。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIT_DIR = os.path.join(HERE, "artifacts", "audit")
NODES_JSONL = os.path.join(AUDIT_DIR, "nodes.jsonl")

# 参考单价（元 / 百万 token）：input, output。仅用于估算，不等于实际账单。
PRICING_CNY_PER_M: Dict[str, tuple] = {
    "glm-4-flash": (0.0, 0.0),
    "glm-4-air": (0.5, 0.5),
    "glm-4-plus": (50.0, 50.0),
    "qwen-plus": (0.8, 2.0),
    "qwen-turbo": (0.3, 0.6),
    "deepseek-chat": (1.0, 2.0),
    "gpt-4o-mini": (1.1, 4.4),
    "gpt-4o": (18.0, 72.0),
    "claude-3-5-sonnet": (21.0, 105.0),
}


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> Dict[str, Any]:
    key = (model or "").lower()
    price = PRICING_CNY_PER_M.get(key)
    if price is None:
        for k, v in PRICING_CNY_PER_M.items():
            if k in key:
                price = v
                break
    if price is None:
        return {"cny": 0.0, "pricing": "unknown", "note": "未知模型单价，成本未估算"}
    cny = round((prompt_tokens * price[0] + completion_tokens * price[1]) / 1_000_000.0, 6)
    return {"cny": cny, "pricing": "reference", "note": "按参考单价估算，实际以账单为准"}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _sha256_file(path: str) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:
        return ""


class AuditLedger:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.isfile(NODES_JSONL):
            return
        try:
            with open(NODES_JSONL, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    d = json.loads(line)
                    tid = d.get("task_id")
                    if tid:
                        self._records[tid] = d
        except Exception:  # noqa: BLE001
            pass

    def _append(self, rec: Dict[str, Any]) -> None:
        os.makedirs(AUDIT_DIR, exist_ok=True)
        with open(NODES_JSONL, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _empty(self, task_id: str) -> Dict[str, Any]:
        return {
            "task_id": task_id,
            "task_name": "",
            "agent_id": "",
            "agent_type": "",
            "model_version": "",
            "llm_mode": "",
            "llm_used": False,
            "input_summary": "",
            "output_summary": "",
            "tokens": {"prompt": 0, "completion": 0, "total": 0},
            "duration_ms": 0,
            "cost": {"cny": 0.0, "pricing": "reference", "note": "按参考单价估算，实际以账单为准"},
            "tool_calls": [],
            "failures": [],
            "approval": None,
            "artifact_version": {"rel": "", "sha256": "", "version": "", "commit": ""},
            "timeline": [],
            "updated_at": _now(),
        }

    def record(self, task_id: str, **fields: Any) -> Dict[str, Any]:
        """合并写入某节点的审计字段（不存在则创建）。"""
        if not task_id:
            return {}
        with self._lock:
            rec = self._records.get(task_id) or self._empty(task_id)
            for k, v in fields.items():
                if v is None:
                    continue
                if k in ("tokens", "cost", "artifact_version", "approval") and isinstance(v, dict):
                    rec[k] = {**(rec.get(k) or {}), **v}
                else:
                    rec[k] = v
            rec["updated_at"] = _now()
            self._records[task_id] = rec
            self._append(rec)
            return rec

    def status(self, task_id: str, status: str, note: str = "") -> None:
        if not task_id:
            return
        with self._lock:
            rec = self._records.get(task_id) or self._empty(task_id)
            rec.setdefault("timeline", []).append({
                "at": _now(), "status": status, "note": note or "",
            })
            rec["updated_at"] = _now()
            self._records[task_id] = rec
            self._append(rec)

    def approval(self, task_id: str, decision: str, by: str, comment: str,
                 affected: Optional[List[str]] = None) -> None:
        entry = {
            "decision": decision, "by": by or "人工", "comment": comment or "",
            "at": _now(), "affected": affected or [],
        }
        self.record(task_id, approval=entry)
        self.status(task_id, "gate_" + decision, "%s：%s" % (by or "人工", comment or "无意见"))

    def artifact(self, task_id: str, rel: str, version: str = "", root: str = "") -> Dict[str, Any]:
        digest = ""
        if rel:
            full = os.path.join(root or os.path.join(HERE, "artifacts"), rel.replace("\\", "/"))
            digest = _sha256_file(full) or _sha256_file(os.path.join(HERE, "artifacts", rel))
        info = {"rel": rel, "sha256": digest, "version": version,
                "commit": "local-snapshot:" + (digest or _now().replace(" ", ""))}
        self.record(task_id, artifact_version=info)
        return info

    def get(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            return dict(self._records.get(task_id) or self._empty(task_id))

    def list(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            out = list(self._records.values())
        return out[-max(1, int(limit)):][::-1]

    def clear(self) -> None:
        """清空内存与磁盘审计台账（新一轮开始时使用，不残留上一轮进度）。"""
        with self._lock:
            self._records.clear()
            os.makedirs(AUDIT_DIR, exist_ok=True)
            with open(NODES_JSONL, "w", encoding="utf-8") as f:
                f.write("")


LEDGER = AuditLedger()
