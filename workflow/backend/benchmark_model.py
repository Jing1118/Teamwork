"""benchmark_model.py — 测试节点调用 Benchmark 模型

职责：
  · 读取 benchmark_config.json（独立于主模型 llm_config.json，可随时热加载）
  · 未配置时返回明确的「等待创建 Benchmark API」提示（不静默用主模型冒充）
  · 已配置时用 OpenAI 兼容协议调用 Benchmark 模型，返回回复、耗时、token 与错误
  · 提供测试节点到达 Benchmark 环节时的检查点消息（前端据此提示用户创建 API）

用户创建 API 后需要提供 3 个字段：
  1) base_url : 形如 https://xxx/v1 的 OpenAI 兼容地址
  2) api_key  : 该平台的 API Key
  3) model    : Benchmark 模型名称（平台控制台里的模型 ID）
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

import config
import audit as audit_mod

CHECKPOINT_MESSAGE = (
    "已执行到「Benchmark 测试节点」：需要调用 Benchmark 模型进行评测。"
    "若已在 llm_config.json 填好主模型 API Key，Benchmark 会自动复用，无需重复填写；"
    "也可在「📊 测试 → Benchmark 模型」或 benchmark_config.json 单独配置独立裁判 API，保存即热加载生效。"
)


def status() -> Dict[str, Any]:
    st = config.benchmark_status()
    st["checkpoint_message"] = CHECKPOINT_MESSAGE if st.get("awaiting_api") else ""
    return st


def _chat(prompt: str, system: str = "", max_tokens: int = 800,
          timeout: Optional[int] = None) -> Dict[str, Any]:
    cfg = config.benchmark_config()
    st = config.benchmark_status()
    if st.get("awaiting_api"):
        return {"ok": False, "awaiting_api": True, "error": st.get("reason") or "未配置 Benchmark API",
                "message": CHECKPOINT_MESSAGE}
    base = str(cfg.get("base_url") or "").rstrip("/")
    url = base + "/chat/completions"
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    payload = {"model": cfg.get("model"), "messages": messages}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + str(cfg.get("api_key") or ""),
            "Accept-Encoding": "identity",
        }, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=int(timeout or cfg.get("timeout") or 120)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        elapsed = int((time.time() - t0) * 1000)
        choices = data.get("choices") or []
        content = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        cost = audit_mod.estimate_cost(str(cfg.get("model") or ""), prompt_tokens, completion_tokens)
        return {
            "ok": True, "content": content, "elapsed_ms": elapsed,
            "model": cfg.get("model"),
            "tokens": {"prompt": prompt_tokens, "completion": completion_tokens,
                       "total": prompt_tokens + completion_tokens},
            "cost": cost,
        }
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "error": "HTTP %s: %s" % (e.code, detail),
                "elapsed_ms": int((time.time() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e),
                "elapsed_ms": int((time.time() - t0) * 1000)}


def check_connection() -> Dict[str, Any]:
    """保存配置后点「测试连接」时调用。"""
    st = config.benchmark_status()
    if st.get("awaiting_api"):
        return {"ok": False, "awaiting_api": True, "error": st.get("reason"),
                "message": CHECKPOINT_MESSAGE, "status": st}
    res = _chat("只回复 OK 两个字符。", max_tokens=10, timeout=30)
    res["status"] = config.benchmark_status()
    res["message"] = "Benchmark 模型连接成功" if res.get("ok") else "Benchmark 模型连接失败：" + str(res.get("error"))
    return res


def evaluate_cases(cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """对评测集逐条调用 Benchmark 模型，返回可核验的逐条结果。"""
    st = config.benchmark_status()
    if st.get("awaiting_api"):
        return {"ok": False, "awaiting_api": True, "error": st.get("reason"),
                "message": CHECKPOINT_MESSAGE, "results": []}
    results = []
    t_all = time.time()
    for c in cases:
        instruction = str(c.get("instruction") or c.get("title") or "")
        prompt = (
            "你是被测代码修复模型。请针对下面的缺陷给出最小修复方案（中文，控制在 200 字内）。\n"
            "缺陷：%s\n严重级：%s\n目标文件：%s\n"
        ) % (instruction, c.get("severity", ""), c.get("target_file", ""))
        r = _chat(prompt, system="你是严谨的代码修复助手，只给最小可行修复。", max_tokens=300)
        item = {"id": c.get("id"), "title": c.get("title"), "ok": bool(r.get("ok"))}
        if r.get("ok"):
            text = str(r.get("content") or "")
            detectors = c.get("detectors") or []
            passed = True
            for d in detectors:
                kws = d.get("keywords") or []
                if kws and not any(k in text for k in kws):
                    passed = False
                    break
            item.update({"passed": passed, "output": text[:300],
                         "tokens": r.get("tokens"), "cost": r.get("cost"),
                         "elapsed_ms": r.get("elapsed_ms")})
        else:
            item.update({"passed": False, "error": r.get("error")})
        results.append(item)
    total = len(results)
    passed = sum(1 for x in results if x.get("passed"))
    return {
        "ok": True, "total": total, "passed": passed,
        "pass_rate": round(passed * 100.0 / total, 1) if total else 0.0,
        "elapsed_ms": int((time.time() - t_all) * 1000),
        "model": st.get("model"), "results": results,
        "message": "Benchmark 模型评测完成：%d/%d 通过" % (passed, total),
    }


def _parse_json_block(text: str) -> Dict[str, Any]:
    """从模型回复里抠出第一个 JSON 对象（容忍 ```json 围栏与前后废话）。"""
    s = str(text or "").strip()
    if "```" in s:
        parts = s.split("```")
        for seg in parts:
            seg = seg.strip()
            if seg.startswith("json"):
                seg = seg[4:].strip()
            if seg.startswith("{") and "}" in seg:
                s = seg
                break
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        return {}
    try:
        return json.loads(s[i:j + 1])
    except Exception:  # noqa: BLE001
        return {}


JUDGE_SYSTEM = (
    "你是独立的第三方评测裁判（LLM-as-Judge），不参与生成、不修改代码，只按给定评分标准打分。"
    "只输出一个 JSON 对象，不要 Markdown、不要解释。"
)


def judge_process(payload: Dict[str, Any]) -> Dict[str, Any]:
    """LLM-as-Judge：把流水线证据（维度得分 + 测试结果 + 代码片段）交给 Benchmark 模型按标准打分。

    确定性分（process_bench 的 9 维度百分制）是底账，裁判模型的分只做主观复核，不覆盖底账。
    """
    st = config.benchmark_status()
    if st.get("awaiting_api"):
        return {"ok": False, "awaiting_api": True, "error": st.get("reason") or "未配置 Benchmark API",
                "message": CHECKPOINT_MESSAGE}
    summary = payload.get("summary") or {}
    checks = payload.get("checks") or []
    code = str(payload.get("code_excerpt") or "")[:3500]
    rubric = (
        "评分标准（各 0-20 分，合计 0-100）：\n"
        "1. 需求覆盖：是否覆盖 SRS 的主要功能点\n"
        "2. 设计合理性：模块划分、接口契约、数据层是否清晰\n"
        "3. 代码质量与安全：输入校验、鉴权、并发、错误处理\n"
        "4. 测试充分性：用例是否覆盖主流程与边界、是否真跑通\n"
        "5. 交付可维护性：文档、可运行性、可复现性\n"
    )
    facts = []
    for c in checks[:12]:
        facts.append("- %s %s：得分 %s/%s，%s" % (c.get("id"), c.get("name"), c.get("score"),
                                                 c.get("weight"), c.get("detail", "")))
    ts = summary.get("tests") or {}
    # 格式示例用占位符而不是 0：glm-4-flash 这类小模型会把示例里的 0 原样抄回来。
    fmt = (
        "【输出格式】只输出一个 JSON 对象，不要 Markdown：\n"
        '{"scores":{"需求覆盖":<0-20的整数>,"设计合理性":<0-20的整数>,'
        '"代码质量与安全":<0-20的整数>,"测试充分性":<0-20的整数>,'
        '"交付可维护性":<0-20的整数>},'
        '"total":<五项之和 0-100>,"comment":"<15-60字中文评语，必须写实际内容>",'
        '"blocking":["<最严重的 1-3 个问题，没有就空数组>"]}\n\n'
        "【硬性要求】\n"
        "1. 必须依据上面给出的真实证据打分，每项 0-20 的整数，不能全部给 0，也不能全部给 20；\n"
        "2. < > 里是说明不是 0，不要把示例里的数字照抄回来；\n"
        "3. total 必须等于五项分数之和；\n"
        "4. comment 不能为空，要点明最强项和最弱项。"
    )
    prompt = (
        "请评审下面这条「软件工程生成流水线」的产出，并按评分标准打分。\n\n"
        "【确定性证据（真跑结果，不可质疑，打分要以此为据）】\n"
        "任务 %s 个；cancelled %s / failed %s；测试通过 %s/%s；stop_reason=%s\n"
        "%s\n\n"
        "【生成代码片段】\n%s\n\n"
        "【评分标准】\n%s\n%s"
    ) % (summary.get("tasks", 0), summary.get("cancelled", 0), summary.get("failed", 0),
         ts.get("passed", 0), ts.get("total", 0), summary.get("stop_reason") or "—",
         "\n".join(facts), code or "（未提供代码片段）", rubric, fmt)
    last_err = ""
    for attempt in range(2):
        p = prompt if attempt == 0 else (
            prompt + "\n\n【重答】上一次回复无效：五个维度全是 0 且评语为空，等于照抄了格式模板。"
                     "这一次必须按证据给出真实分数（不要全 0），并写一句有内容的 comment。")
        r = _chat(p, system=JUDGE_SYSTEM, max_tokens=700)
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error"), "elapsed_ms": r.get("elapsed_ms", 0)}
        data = _parse_json_block(r.get("content") or "")
        if not data or "total" not in data:
            last_err = "裁判模型回复无法解析为 JSON"
            continue
        scores = data.get("scores") or {}
        try:
            vals = [float(v or 0) for v in scores.values()]
            total = float(data.get("total") or 0)
        except (TypeError, ValueError):
            last_err = "裁判模型分数不是数字"
            continue
        comment = str(data.get("comment") or "").strip()
        if (not vals or not any(v > 0 for v in vals)) or not comment:
            last_err = "裁判模型返回全 0 模板 / 空评语（未按标准打分）"
            continue
        if total <= 0 and vals:
            total = sum(vals)
        return {
            "ok": True, "total": round(total, 1), "scores": scores,
            "comment": comment, "blocking": data.get("blocking") or [],
            "model": r.get("model"), "tokens": r.get("tokens"), "cost": r.get("cost"),
            "elapsed_ms": r.get("elapsed_ms", 0), "attempts": attempt + 1,
            "raw": str(r.get("content") or "")[:800],
            "note": "裁判分为主观复核，确定性底账见 checks；两者并排展示、互不替代",
        }
    return {"ok": False, "error": last_err or "裁判模型未给出有效评分",
            "raw": str(locals().get("r", {}).get("content") or "")[:400],
            "elapsed_ms": int(locals().get("r", {}).get("elapsed_ms") or 0)}


def judge_submission(*, test_result: Dict[str, Any], code_excerpt: str = "",
                     requirement: str = "") -> Dict[str, Any]:
    """测试节点调用：把「生成的代码 + 真实测试结果」交给 Benchmark 模型按标准打分。"""
    payload = {
        "summary": {"tasks": 1, "tests": {
            "total": int((test_result or {}).get("total") or 0),
            "passed": int((test_result or {}).get("passed") or 0),
            "failed": int((test_result or {}).get("failed") or 0)},
            "stop_reason": "converged"},
        "checks": [{"id": "REQ", "name": "需求", "score": "-", "weight": "-",
                    "detail": (requirement or "见测试报告")[:200]}],
        "code_excerpt": code_excerpt,
    }
    return judge_process(payload)
