"""finding_ledger.py — 缺陷台账 + 逐条核销（per-finding resolution）。

对标 AutoWonder / Devin Review / SWE-Review 的成熟做法，替代"整包返工"：

  · 每个缺陷是带稳定编号的条目（F-0001…），带证据、严重度、修改指引、目标节点；
  · 状态机 open → fixed → closed / unresolved / regressed；
       - fixed      声称已修，待复审确认
       - closed     复审按原编号确认关闭（唯一"完成"态）
       - unresolved 复审发现没修到，保持 open 语义、重新返工
       - regressed  修复直接引入的新回归（单独标记，便于统计）
       - deferred   有理由地不修（误报/历史旧账），需写理由
  · 复审基于"从基线到当前 commit 的全量变更 + 当前源码证据"，按原编号逐条判定，
    而不是只看返工那几个增量 commit（AutoWonder 明确指出的坑）；
  · 返工只把未关闭（open / unresolved / regressed）的条目排入重做，
    已 closed / deferred 的条目不再进入下一轮——这是"逐条核销"相对整包返工的核心收益。

设计约束：
  · 真模型可用时用模型做逐条复审判定；不可用时明确标记 model_used=False，
    只做"用户/调用方显式传来的状态变更"，绝不伪造"已修复"。
  · 纯标准库，持久化走 ArtifactStore.save_rel/abs_path，落盘异常只记录不抛出。
  · 稳定编号：fingerprint = 规范化的 (title|target_file|requirement)，
    同一缺陷多轮复审仍是同一个 id，编号闭环、可审计。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import config
from llm import get_llm

LEDGER_REL = "findings/ledger.json"

# 状态机
OPEN = "open"
FIXED = "fixed"
CLOSED = "closed"
UNRESOLVED = "unresolved"
REGRESSED = "regressed"
DEFERRED = "deferred"

VALID_STATUS = {OPEN, FIXED, CLOSED, UNRESOLVED, REGRESSED, DEFERRED}
# 需要进入下一轮返工的状态
REWORK_STATES = {OPEN, UNRESOLVED, REGRESSED}
# 视为"已核销"、不再返工的状态
SETTLED_STATES = {CLOSED, DEFERRED}

STATUS_LABEL = {
    OPEN: "待修", FIXED: "已修待复审", CLOSED: "已关闭",
    UNRESOLVED: "复审未通过", REGRESSED: "回归", DEFERRED: "暂缓(有理由)",
}


# ------------------------------------------------------------------ 工具

def _norm(s: Any) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip().lower()
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", s)


def fingerprint(title: Any, target_file: Any = "", requirement: Any = "") -> str:
    """缺陷指纹：同一缺陷跨轮次稳定，用于去重与编号闭环。"""
    raw = "%s|%s|%s" % (_norm(title), _norm(target_file), _norm(requirement)[:120])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    s = re.sub(r"^```(?:json)?\s*", "", text.strip())
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        obj = json.loads(s[a:b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


# ------------------------------------------------------------------ 台账类

class FindingLedger:
    """缺陷台账：所有操作都读-改-写整份 JSON，简单可靠、线程外部由调用方加锁。"""

    def __init__(self, store: Any) -> None:
        self.store = store

    # ---- 持久化 ----
    def load(self) -> Dict[str, Any]:
        try:
            path = self.store.abs_path(LEDGER_REL)
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("findings"), list):
                    return data
        except Exception:
            pass
        return {"version": 1, "counter": 0, "findings": [], "created_at": self._now()}

    def save(self, data: Dict[str, Any]) -> None:
        try:
            self.store.save_rel(LEDGER_REL, json.dumps(data, ensure_ascii=False, indent=2))
        except Exception:
            pass

    @staticmethod
    def _now() -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S")

    # ---- 清空（新一轮建图时调用，避免上一轮缺陷残留）----
    def clear(self) -> None:
        self.save({"version": 1, "counter": 0, "findings": [], "created_at": self._now()})

    # ---- 写入 ----
    def upsert_many(self, items: Iterable[Dict[str, Any]], source: str,
                    source_id: str = "") -> Dict[str, Any]:
        """把一批缺陷（验收 gaps / 测试诊断）并入台账。

        去重：指纹相同且未关闭的条目只更新证据与轮次，保持原编号（编号闭环）；
        指纹相同但已 closed 的条目视为"旧问题重现"，以 regressed 重新开一条。
        返回 {"added":[...], "updated":[...], "reopened":[...], "findings":[...]}。
        """
        data = self.load()
        findings = data["findings"]
        by_fp = {f.get("fingerprint"): f for f in findings if f.get("fingerprint")}
        added, updated, reopened = [], [], []
        now = self._now()

        for it in items:
            if not isinstance(it, dict):
                continue
            title = str(it.get("title") or it.get("root_cause") or it.get("test")
                        or "待确认问题")[:300]
            target = str(it.get("target_file") or "")[:200]
            req = str(it.get("requirement") or "")[:300]
            fp = fingerprint(title, target, req)
            evidence = it.get("evidence") or []
            if isinstance(evidence, str):
                evidence = [evidence]
            evidence = [str(e)[:300] for e in evidence][:6]

            existing = by_fp.get(fp)
            if existing is not None:
                if existing.get("status") in SETTLED_STATES:
                    # 旧问题重现 → 重新开条目并标记回归
                    data["counter"] = int(data.get("counter", 0)) + 1
                    fid = "F-%04d" % data["counter"]
                    rec = self._make(fid, fp, title, it, source, source_id, now,
                                     status=REGRESSED)
                    findings.append(rec)
                    by_fp[fp] = rec
                    reopened.append(fid)
                    continue
                # 未关闭：更新证据/指引/轮次，编号不变
                existing["evidence"] = _dedup(existing.get("evidence", []) + evidence)
                existing["instruction"] = str(it.get("instruction") or it.get("fix")
                                              or existing.get("instruction") or "")[:1000]
                existing["severity"] = str(it.get("severity") or existing.get("severity") or "warn")
                existing["rounds"].append({"at": now, "status": existing.get("status", OPEN),
                                           "note": "同一缺陷再次出现（编号沿用）", "source": source})
                existing["updated_at"] = now
                updated.append(existing["id"])
                continue

            data["counter"] = int(data.get("counter", 0)) + 1
            fid = "F-%04d" % data["counter"]
            rec = self._make(fid, fp, title, it, source, source_id, now, status=OPEN)
            findings.append(rec)
            by_fp[fp] = rec
            added.append(fid)

        self.save(data)
        return {"added": added, "updated": updated, "reopened": reopened,
                "findings": findings}

    @staticmethod
    def _make(fid: str, fp: str, title: str, it: Dict[str, Any], source: str,
              source_id: str, now: str, status: str = OPEN) -> Dict[str, Any]:
        evidence = it.get("evidence") or []
        if isinstance(evidence, str):
            evidence = [evidence]
        return {
            "id": fid,
            "fingerprint": fp,
            "title": title,
            "severity": str(it.get("severity") or "warn"),
            "requirement": str(it.get("requirement") or "")[:300],
            "evidence": [str(e)[:300] for e in evidence][:6],
            "target_file": str(it.get("target_file") or "")[:200],
            "target_node": str(it.get("target_node") or it.get("node") or "")[:40],
            "instruction": str(it.get("instruction") or it.get("fix") or "")[:1000],
            "source": source,
            "source_id": source_id,
            "status": status,
            "status_note": "",
            "rounds": [{"at": now, "status": status, "note": "缺陷入账", "source": source}],
            "created_at": now,
            "updated_at": now,
        }

    # ---- 查询 ----
    def items(self, *, only_rework: bool = False, include_settled: bool = True
              ) -> List[Dict[str, Any]]:
        findings = self.load().get("findings", [])
        out = []
        for f in findings:
            st = f.get("status", OPEN)
            if only_rework and st not in REWORK_STATES:
                continue
            if not include_settled and st in SETTLED_STATES:
                continue
            out.append(f)
        return out

    def get(self, fid: str) -> Optional[Dict[str, Any]]:
        for f in self.load().get("findings", []):
            if f.get("id") == fid:
                return f
        return None

    def stats(self) -> Dict[str, Any]:
        findings = self.load().get("findings", [])
        by: Dict[str, int] = {}
        for f in findings:
            st = f.get("status", OPEN)
            by[st] = by.get(st, 0) + 1
        total = len(findings)
        closed = by.get(CLOSED, 0)
        return {
            "total": total, "by_status": by,
            "open_count": sum(by.get(s, 0) for s in REWORK_STATES),
            "closed_count": closed,
            "close_rate": round(100.0 * closed / total, 1) if total else 0.0,
            "regressed_count": by.get(REGRESSED, 0),
        }

    # ---- 逐条状态变更（用户/调用方显式驱动）----
    def set_status(self, fid: str, status: str, note: str = "") -> Dict[str, Any]:
        data = self.load()
        target = None
        for f in data["findings"]:
            if f.get("id") == fid:
                target = f
                break
        if target is None:
            return {"ok": False, "error": "编号不存在：%s" % fid}
        if status not in VALID_STATUS:
            return {"ok": False, "error": "非法状态：%s" % status}
        if status == DEFERRED and not note.strip():
            return {"ok": False, "error": "暂缓必须写明理由（避免把误报当已解决）"}
        now = self._now()
        target["status"] = status
        target["status_note"] = note.strip()[:400]
        target["updated_at"] = now
        target["rounds"].append({"at": now, "status": status, "note": note.strip()[:400],
                                 "source": "manual"})
        self.save(data)
        return {"ok": True, "finding": target}

    # ---- 逐条复审（真模型）----
    def reverify(self, final_dir: str, spec: Optional[Dict[str, Any]],
                 target_ids: Optional[List[str]] = None,
                 extra: str = "") -> Dict[str, Any]:
        """按原编号逐条复审当前产物，判定 fixed / unresolved / regressed。

        复审看的是"当前源码 + 基线以来的完整问题台账"，而不是只看本轮增量的几行 diff。
        真模型不可用时返回 model_used=False 且不改动任何状态（绝不伪造"已修复"）。
        """
        data = self.load()
        findings = data["findings"]
        pending = [f for f in findings if f.get("status") in (OPEN, FIXED, UNRESOLVED, REGRESSED)]
        if target_ids:
            wanted = set(str(x) for x in target_ids)
            pending = [f for f in pending if f.get("id") in wanted]
        if not pending:
            return {"ok": True, "model_used": False, "checked": [],
                    "reply": "台账里没有待复审的缺陷。", "stats": self.stats()}

        sources = _source_brief(final_dir)
        src = json.dumps(sources, ensure_ascii=False)[:9000]
        spec_brief = _spec_brief(spec)
        pending_brief = json.dumps([{
            "id": f["id"], "title": f.get("title"), "severity": f.get("severity"),
            "requirement": f.get("requirement"), "evidence": f.get("evidence"),
            "target_file": f.get("target_file"), "instruction": f.get("instruction"),
            "current_status": f.get("status"),
        } for f in pending], ensure_ascii=False)[:8000]

        t0 = time.time()
        decisions: List[Dict[str, Any]] = []
        model_used = False
        if config.real_enabled():
            system = (
                "你是代码评审的复审员，正在按原编号逐条核销缺陷。\n"
                "对台账里每一条缺陷，检查当前源码是否已经真的修复：\n"
                "  - 已修复且没有引入新问题 → status=closed，给出代码证据；\n"
                "  - 没修到 / 只改了表面 → status=unresolved，说明还差什么；\n"
                "  - 本次修复直接引入了新的错误行为 → status=regressed，说明回归点。\n"
                "严禁因为『看起来改过』就判 closed；必须引用当前源码里的具体证据。\n"
                "只输出 JSON，不要解释文字，格式：\n"
                '{"reviews":[{"id":"F-0001","status":"closed|unresolved|regressed",'
                '"evidence":"当前源码证据","note":"一句话判定理由"}],'
                '"new_findings":[{"title":"新缺陷","severity":"blocker|warn|info",'
                '"target_file":"文件","instruction":"改法"}]}\n'
                "reviews 必须覆盖输入里的每一条编号，不得遗漏。"
            )
            user = (
                "项目需求：\n%s\n\n当前源码（全量快照，非增量 diff）：\n%s\n\n"
                "待复审缺陷台账（按原编号）：\n%s\n\n补充关注：%s"
                % (spec_brief, src, pending_brief, extra or "无")
            )
            try:
                raw = get_llm().generate_text(user, system=system, max_tokens=2400) or ""
                obj = _extract_json(raw)
                if obj and isinstance(obj.get("reviews"), list):
                    valid_ids = {f["id"] for f in pending}
                    for r in obj["reviews"][:40]:
                        if not isinstance(r, dict):
                            continue
                        fid = str(r.get("id") or "")
                        st = str(r.get("status") or "")
                        if fid in valid_ids and st in (CLOSED, UNRESOLVED, REGRESSED):
                            decisions.append({
                                "id": fid, "status": st,
                                "evidence": str(r.get("evidence") or "")[:400],
                                "note": str(r.get("note") or "")[:400],
                            })
                    model_used = bool(decisions)
                    # 复审新发现的回归缺陷也入账
                    nf = [x for x in (obj.get("new_findings") or []) if isinstance(x, dict)]
                    if nf:
                        self.upsert_many(nf, source="reverify", source_id="")
            except Exception:
                pass

        duration_ms = int((time.time() - t0) * 1000)
        if not model_used:
            return {"ok": False, "model_used": False, "checked": [],
                    "reply": "真实模型不可用或未返回有效复审结论，台账状态未改动（不会伪造已修复）。",
                    "stats": self.stats(), "duration_ms": duration_ms}

        # 落判定：编号闭环
        now = self._now()
        changed = []
        for d in decisions:
            for f in data["findings"]:
                if f.get("id") == d["id"]:
                    f["status"] = d["status"]
                    f["status_note"] = d["note"]
                    f["evidence"] = _dedup(f.get("evidence", []) + ([d["evidence"]] if d["evidence"] else []))
                    f["updated_at"] = now
                    f["rounds"].append({"at": now, "status": d["status"],
                                        "note": d["note"], "source": "reverify"})
                    changed.append({"id": d["id"], "status": d["status"], "note": d["note"]})
                    break
        self.save(data)
        stats = self.stats()
        lines = ["按原编号复审完成（真实模型）："]
        for c in changed:
            lines.append("  [%s] %s：%s" % (c["id"], STATUS_LABEL.get(c["status"], c["status"]), c["note"]))
        lines.append("当前核销率 %s%%（%d/%d 关闭），%d 条待返工，%d 条回归。" % (
            stats["close_rate"], stats["closed_count"], stats["total"],
            stats["open_count"], stats["regressed_count"]))
        return {"ok": True, "model_used": True, "checked": changed,
                "reply": "\n".join(lines), "stats": stats, "duration_ms": duration_ms}

    # ---- 返工计划：只取未关闭条目 ----
    def rework_items(self) -> List[Dict[str, Any]]:
        return [f for f in self.items(only_rework=True)]

    def rework_brief(self) -> str:
        items = self.rework_items()
        if not items:
            return "台账中没有未关闭缺陷，无需返工。"
        lines = []
        for f in items:
            lines.append("- [%s / %s] %s" % (f["id"], f.get("severity", "warn"), f.get("title", "")))
            lines.append("  目标文件：%s｜目标节点：%s" % (
                f.get("target_file") or "未指明", f.get("target_node") or "待定位"))
            lines.append("  改法：%s" % (f.get("instruction") or f.get("title") or ""))
        return "仅对以下未关闭缺陷返工（已关闭/暂缓项不再重做）：\n" + "\n".join(lines)


# ------------------------------------------------------------------ 辅助

def _dedup(seq: Iterable[Any]) -> List[str]:
    seen, out = set(), []
    for x in seq:
        s = str(x)[:300]
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _source_brief(final_dir: str, limit: int = 9000) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not final_dir or not os.path.isdir(final_dir):
        return out
    targets: List[str] = []
    feat = os.path.join(final_dir, "app", "features")
    if os.path.isdir(feat):
        for fn in sorted(os.listdir(feat)):
            if fn.endswith(".py") and not fn.startswith("__"):
                targets.append(os.path.join(feat, fn))
    tests = os.path.join(final_dir, "tests")
    if os.path.isdir(tests):
        for fn in sorted(os.listdir(tests)):
            if fn.startswith("test_") and fn.endswith(".py"):
                targets.append(os.path.join(tests, fn))
    for p in targets[:24]:
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                out[os.path.relpath(p, final_dir).replace("\\", "/")] = fh.read()[:2500]
        except Exception:
            continue
    return out


def _spec_brief(spec: Optional[Dict[str, Any]]) -> str:
    if not isinstance(spec, dict):
        return ""
    feats = []
    for f in (spec.get("features") or []):
        if isinstance(f, dict):
            feats.append({"key": f.get("key"), "label": f.get("label"),
                          "business_rules": list(f.get("business_rules") or [])[:5],
                          "acceptance": list(f.get("acceptance") or [])[:5]})
    return json.dumps(feats, ensure_ascii=False)[:5000]


# ------------------------------------------------------------------ 单例

_ledgers: Dict[int, FindingLedger] = {}


def ledger_for(store: Any) -> FindingLedger:
    key = id(store)
    if key not in _ledgers:
        _ledgers[key] = FindingLedger(store)
    return _ledgers[key]
