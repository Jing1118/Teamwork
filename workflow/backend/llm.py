"""
llm.py (完善版) — LLM 抽象层

职责：
  · LLMBase 统一接口（generate / generate_structured / build_artifact）；
  · MockLLM：仅在显式 mock 模式下使用，返回确定性占位内容（供离线自测）；
  · OpenAI_LLM：真实调用大模型（OpenAI 兼容协议）。底层双通道：优先官方
    openai SDK，未安装/初始化失败时用标准库 urllib 直连 /chat/completions，
    保证零第三方依赖也能真实联网（transport 字段标明当前通道）。
    真实模式绝不静默回退 Mock 冒充真实结果：失败时返回空串 / 空结构 /
    明确的「未生成」记录，并写入 last_error，让上层如实标注。

切换方式见 config.py：模式由 LLM_MODE（或 llm_config.json 的 llm_mode）决定。
设为 openai 且填了可用的 openai_api_key 才会发起真实请求。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

import config
import audit as audit_mod

# 全局真实调用统计：各模块用 get_llm() 独立建实例，因此统计放在模块级，
# health 接口据此给出「到底有没有真实联网、调了几次」的可核验证据。
_CALL_STATS: Dict[str, Any] = {
    "total": 0, "failed": 0, "last_error": "", "last_elapsed": 0.0,
    "tokens_prompt": 0, "tokens_completion": 0, "cost_cny": 0.0,
    "calls": [],
}
_SDK_WARNED = False
# 调用台账落盘（append-only）：重启后统计不归零，审计与 /api/health 的数字持续可信
_CALL_STATS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "artifacts", "audit", "llm_calls.jsonl")
_LOCK = threading.RLock()


def _restore_call_stats() -> None:
    """启动时从持久化台账恢复累计统计（只恢复总量与最近 100 次调用明细）。"""
    try:
        if not os.path.isfile(_CALL_STATS_PATH):
            return
        with open(_CALL_STATS_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                _CALL_STATS["total"] += 1
                if not e.get("ok"):
                    _CALL_STATS["failed"] += 1
                    if e.get("error"):
                        _CALL_STATS["last_error"] = str(e.get("error"))[:300]
                _CALL_STATS["last_elapsed"] = round(float(e.get("duration_ms") or 0) / 1000.0, 3)
                tk = e.get("tokens") or {}
                _CALL_STATS["tokens_prompt"] += int(tk.get("prompt") or 0)
                _CALL_STATS["tokens_completion"] += int(tk.get("completion") or 0)
                _CALL_STATS["cost_cny"] = round(
                    _CALL_STATS["cost_cny"] + float((e.get("cost") or {}).get("cny") or 0), 6)
                _CALL_STATS["calls"].append(e)
        if len(_CALL_STATS["calls"]) > 100:
            del _CALL_STATS["calls"][:-100]
    except Exception:  # noqa: BLE001
        pass


_restore_call_stats()


def call_stats() -> Dict[str, Any]:
    """返回全局真实模型调用统计的快照。"""
    return dict(_CALL_STATS)


def reset_call_stats() -> None:
    """新一轮开始时清零调用统计与持久化台账，避免沿用上一轮调用数。"""
    with _LOCK:
        _CALL_STATS.update({
            "total": 0, "failed": 0, "last_error": "", "last_elapsed": 0.0,
            "tokens_prompt": 0, "tokens_completion": 0, "cost_cny": 0.0,
            "calls": [],
        })
    try:
        os.makedirs(os.path.dirname(_CALL_STATS_PATH), exist_ok=True)
        with open(_CALL_STATS_PATH, "w", encoding="utf-8") as f:
            f.write("")
    except Exception:  # noqa: BLE001
        pass


def _usage_dict(usage: Any) -> Dict[str, int]:
    if not usage:
        return {"prompt": 0, "completion": 0}
    if isinstance(usage, dict):
        return {
            "prompt": int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
            "completion": int(usage.get("completion_tokens") or usage.get("output_tokens") or 0),
        }
    return {
        "prompt": int(getattr(usage, "prompt_tokens", 0) or 0),
        "completion": int(getattr(usage, "completion_tokens", 0) or 0),
    }


def _record_call(ok: bool, elapsed: float, err: str = "", *,
                 usage: Any = None, model: str = "",
                 prompt_summary: str = "", output_summary: str = "") -> None:
    _CALL_STATS["total"] += 1
    if not ok:
        _CALL_STATS["failed"] += 1
        _CALL_STATS["last_error"] = err[:300]
    _CALL_STATS["last_elapsed"] = round(elapsed, 3)
    u = _usage_dict(usage)
    if u["prompt"] or u["completion"]:
        _CALL_STATS["tokens_prompt"] += u["prompt"]
        _CALL_STATS["tokens_completion"] += u["completion"]
        cost = audit_mod.estimate_cost(model or config.model(), u["prompt"], u["completion"])
        _CALL_STATS["cost_cny"] = round(_CALL_STATS["cost_cny"] + cost["cny"], 6)
    else:
        cost = {"cny": 0.0, "pricing": "unreported", "note": "接口未返回 usage，未估算"}
    entry = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": model or config.model(),
        "ok": ok,
        "duration_ms": int(elapsed * 1000),
        "tokens": {"prompt": u["prompt"], "completion": u["completion"],
                   "total": u["prompt"] + u["completion"]},
        "cost": cost,
        "prompt_summary": str(prompt_summary or "")[:220],
        "output_summary": str(output_summary or "")[:220],
        "error": err[:300],
    }
    calls = _CALL_STATS.setdefault("calls", [])
    calls.append(entry)
    if len(calls) > 100:
        del calls[:-100]
    try:
        os.makedirs(os.path.dirname(_CALL_STATS_PATH), exist_ok=True)
        with open(_CALL_STATS_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


class LLMBase(ABC):
    @abstractmethod
    def generate(self, prompt: str, **kwargs) -> str: ...

    @abstractmethod
    def generate_structured(self, prompt: str, schema: dict, **kwargs) -> dict: ...

    def generate_text(self, prompt: str, system: Optional[str] = None,
                      max_tokens: Optional[int] = None, **kwargs) -> str:
        """通用文本生成入口（v12：DesignSpec / 代码生成用）。"""
        return self.generate(prompt, **kwargs)


# =====================================================================
# Mock 实现（默认，离线确定性）
# =====================================================================
class MockLLM(LLMBase):
    """开发/测试阶段使用，返回确定性结果。"""
    _RESPONSES = {
        "architect": "【架构设计】已完成系统架构方案，模块划分：用户服务 / 订单服务 / 支付服务。",
        "coding": "【代码实现】已生成代码，共 128 行，覆盖核心逻辑，无语法错误。",
        "review": "【代码审查】发现 2 处建议优化项（循环可简化、缺异常处理）。结论：通过（附建议）。",
        "test": "【测试报告】共 15 个用例，全部通过。覆盖率 89%。",
        "doc": "【文档产出】已生成 API 文档，包含 8 个接口的参数说明和调用示例。",
        "default": "【Mock响应】任务已处理完成。",
    }

    def generate(self, prompt: str, task_type: str = "default", **kwargs) -> str:
        return self._RESPONSES.get(task_type, self._RESPONSES["default"])

    def generate_structured(self, prompt: str, schema: dict, **kwargs) -> dict:
        result = {}
        for key, vtype in schema.items():
            if vtype == str:
                result[key] = "mock_value"
            elif vtype == int:
                result[key] = 0
            elif vtype == float:
                result[key] = 0.0
            elif vtype in (list, tuple, set):
                result[key] = []
            elif vtype == dict:
                result[key] = {}
            else:
                result[key] = None
        return result

    # ---------------- 产物内容生成（落盘用） ----------------
    @staticmethod
    def _func_id(task_id: str) -> str:
        digits = re.sub(r"\D", "", task_id or "") or "0"
        return f"task_{digits}"

    def build_artifact(self, task) -> dict:
        """按任务类型生成可落盘的产物内容（Mock 模板）。

        返回 {ext, content}；review/test 的结论性内容由 Agent 结合真实
        静态校验结果二次组装，这里只给底稿。
        """
        ttype = (getattr(task, "assignee_type", "") or getattr(task, "type", "")
                 or "coding")
        tid = getattr(task, "id", "") or "T-000"
        name = getattr(task, "name", "") or "未命名任务"
        phase = getattr(task, "phase", "") or ""
        dod = getattr(task, "dod", "") or "产出物符合任务描述且验收通过"

        if ttype == "coding":
            digits = re.sub(r"\D", "", tid) or "000"
            cls = f"Task{digits}Module"
            content = f'''"""{name}

任务编号：{tid}
归属阶段：{phase}
完成判据：{dod}
"""
from __future__ import annotations


class {cls}:
    """{name} 模块骨架。"""

    def __init__(self, config: dict | None = None) -> None:
        self.config = config or {{}}
        self._items: list = []

    def handle(self, payload: dict | None = None) -> dict:
        """核心处理入口：按 SRS 验收标准补齐具体业务逻辑。"""
        payload = payload or {{}}
        result = {{"task": "{tid}", "name": "{name}", "status": "implemented"}}
        try:
            self._items = list(payload.get("items", []))
            result["items"] = self._items
        except (KeyError, TypeError) as exc:
            result["error"] = f"输入异常：{{exc}}"
        return result


def run(payload: dict | None = None) -> dict:
    """模块入口，供最终工程 main.py 反射调用。"""
    return {cls}().handle(payload)


if __name__ == "__main__":
    print(run())
'''
            return {"ext": "py", "content": content}

        if ttype == "architect":
            content = f"""# 架构与设计说明 · {tid} {name}

## 任务信息
- 编号：{tid}
- 所属阶段：{phase}
- 完成判据：{dod}

## 设计要点
1. 围绕「{name}」明确目标边界、输入输出与上下游接口。
2. 划分职责模块，确定各模块之间的依赖方向与数据契约。
3. 标注关键技术选型、外部依赖与版本约束。

## 模块划分
- 入口层：接收任务输入，做参数校验与分发。
- 业务层：承载「{name}」的核心处理逻辑。
- 输出层：形成可验收的产物记录并回写任务状态。

## 风险与约束
- 上游未就绪时本任务保持待执行，不提前产出。
- 关键异常需有兜底分支与回退路径，避免阻塞整条流程。
"""
            return {"ext": "md", "content": content}

        if ttype == "doc":
            content = f"""# 交付文档 · {tid} {name}

## 概述
本文档对应任务「{name}」（{tid}，{phase}）。

## 使用说明
1. 按完成判据「{dod}」核对交付内容。
2. 相关产物与评审记录见同任务目录下的其他文件。

## 验收对照
- 功能描述：{name}
- 交付形式：文档记录，可供后续开发与演示查阅。
"""
            return {"ext": "md", "content": content}

        # review / test 底稿，真实结论由 Agent 结合静态校验填充
        content = f"""# {ttype} 记录 · {tid} {name}

> 本文件由 {ttype} 智能体生成，结论基于对上游产物的真实检查。

## 任务信息
- 编号：{tid}
- 所属阶段：{phase}
- 完成判据：{dod}
"""
        return {"ext": "md", "content": content}


# =====================================================================
# 真实大模型实现（OpenAI 兼容协议）
# =====================================================================
def _strip_fence(text: str) -> str:
    """去掉模型回复外层的 markdown 代码围栏（```python ... ```）。"""
    if not text:
        return ""
    t = text.strip()
    fence = re.match(r"^```[A-Za-z0-9]*\n(.*?)\n```$", t, re.S)
    if fence:
        return fence.group(1).strip()
    return t


class _StdlibClient:
    """零第三方依赖的 OpenAI 兼容 HTTP 客户端（标准库 urllib）。

    与官方 ``openai`` SDK 暴露同构的 ``chat.completions.create(**kwargs)``，
    因此上层的 ``_real`` / ``generate_structured`` 无需区分底层实现。
    用于 SDK 未安装或初始化失败的场景：**保证真实联网，绝不回退 Mock**。
    """

    class _Message:
        def __init__(self, content: str):
            self.content = content

    class _Choice:
        def __init__(self, content: str):
            self.message = _StdlibClient._Message(content)

    class _Completion:
        def __init__(self, content: str, raw: dict):
            self.choices = [_StdlibClient._Choice(content)]
            self.raw = raw

    class _Completions:
        def __init__(self, owner: "_StdlibClient"):
            self._owner = owner

        def create(self, **kwargs):
            return self._owner._create(**kwargs)

    class _Chat:
        def __init__(self, owner: "_StdlibClient"):
            self.completions = _StdlibClient._Completions(owner)

    def __init__(self, api_key: str, base_url: str, model: str, timeout: int):
        self.api_key = api_key
        self.base_url = (base_url or "").rstrip("/")
        self.model = model
        self.timeout = timeout
        self.chat = _StdlibClient._Chat(self)

    def _create(self, model: str = "", messages: Optional[list] = None,
                timeout: Optional[int] = None, max_tokens: Optional[int] = None,
                response_format: Optional[dict] = None, **kwargs) -> "_StdlibClient._Completion":
        payload: Dict[str, Any] = {"model": model or self.model,
                                   "messages": messages or []}
        if max_tokens:
            payload["max_tokens"] = int(max_tokens)
        if response_format:
            payload["response_format"] = response_format
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key,
                # 不收压缩响应，避免 Python 3.13 下解压器不兼容的问题
                "Accept-Encoding": "identity",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"HTTP {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"网络不可达: {e.reason}") from e
        choices = data.get("choices") or []
        content = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
        return _StdlibClient._Completion(content, data)


class OpenAI_LLM(LLMBase):
    """真实调用大模型。失败不回退 Mock，如实返回空/错误标记，绝不冒充真实结果。"""

    def __init__(self, api_key: str = "", base_url: str = "",
                 model: str = "", timeout: int = 30):
        self.api_key = api_key or config.api_key()
        self.model = model or config.model()
        self.base_url = base_url or config.base_url()
        self.timeout = timeout or config.timeout()
        self._client = None
        self.transport = ""             # openai-sdk | stdlib-http | ""
        self.last_error = ""            # 最近一次真实调用的失败原因（供上层提示）
        self.call_count = 0             # 真实请求次数（可观测性）
        problem = config.key_problem(self.api_key)
        if problem:
            # 占位符 / 中文 / 过短：不创建 client，避免请求头编码崩溃且状态误导
            self.last_error = problem
            return
        if self.api_key:
            try:
                from openai import OpenAI
                self._client = OpenAI(
                    api_key=self.api_key,
                    base_url=self.base_url,
                    timeout=self.timeout,
                    # 关闭 SDK 内置重试：429/余额不足时默认的 2 次指数退避重试
                    # 会在单次 timeout=180 上再叠几分钟静默等待，把调度任务拖死。
                    # 失败立即返回空串并置 last_error，由上层按真实状态决策。
                    max_retries=0,
                    # 关键：本机 vendored httpx2 的解压器在 Python 3.13 下会崩
                    # （TypeError: process() takes no keyword arguments），
                    # 声明不收压缩响应即可绕开解压步骤，直连真实 API。
                    default_headers={"Accept-Encoding": "identity"},
                )
                self.transport = "openai-sdk"
            except Exception as e:  # noqa: BLE001
                # 官方 SDK 未安装 / 初始化失败 → 标准库直连，绝不回退 Mock
                try:
                    self._client = _StdlibClient(self.api_key, self.base_url,
                                                 self.model, self.timeout)
                    self.transport = "stdlib-http"
                    global _SDK_WARNED
                    if not _SDK_WARNED:
                        _SDK_WARNED = True
                        print(f"[OpenAI_LLM] openai SDK 不可用（{e}）；"
                              f"已启用标准库 HTTP 直连 {self.model} @ {self.base_url}")
                except Exception as e2:  # noqa: BLE001
                    self.last_error = f"初始化失败：{e2}"
                    print(f"[OpenAI_LLM] 初始化失败：{e2}")

    # ---------------- 底层调用 ----------------
    def _real(self, prompt: str, system: Optional[str] = None,
              max_tokens: Optional[int] = None,
              timeout: Optional[float] = None) -> str:
        if self._client is None:
            raise RuntimeError(self.last_error or "真实模型客户端未就绪")
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        kwargs = {"model": self.model, "timeout": timeout or self.timeout, "messages": messages}
        if max_tokens:
            kwargs["max_tokens"] = int(max_tokens)
        t0 = time.time()
        prompt_summary = (messages[-1].get("content") or "") if messages else ""
        try:
            r = self._client.chat.completions.create(**kwargs)
        except Exception as e:  # noqa: BLE001
            _record_call(False, time.time() - t0, f"{type(e).__name__}: {e}",
                         model=self.model, prompt_summary=prompt_summary)
            raise
        content = (r.choices[0].message.content or "") if getattr(r, "choices", None) else ""
        _record_call(True, time.time() - t0, usage=getattr(r, "usage", None),
                     model=self.model, prompt_summary=prompt_summary,
                     output_summary=content)
        self.call_count += 1
        return content

    def generate_text(self, prompt: str, system: Optional[str] = None,
                      max_tokens: Optional[int] = None, **kwargs) -> str:
        if not self._client:
            # 没有可用 client（未配置 / 占位密钥 / 初始化失败）：返回空串，
            # 由上层判定为「未真正接入」并给出提示，不伪造 Mock 文本。
            return ""
        timeout = kwargs.pop("timeout", None)
        try:
            out = self._real(prompt, system=system, max_tokens=max_tokens, timeout=timeout)
            self.last_error = ""
            return out
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"
            print(f"[OpenAI_LLM] generate_text 异常：{e}")
            return ""

    def generate(self, prompt: str, task_type: str = "default", **kwargs) -> str:
        """真实模式绝不返回 Mock 占位内容冒充真实；失败返回空串并置 last_error。"""
        if not self._client:
            self.last_error = self.last_error or "未配置可用真实模型"
            return ""
        try:
            out = self._real(prompt)
            self.last_error = ""
            return out
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"
            print(f"[OpenAI_LLM] 调用失败（不回退 Mock）: {e}")
            return ""

    def generate_structured(self, prompt: str, schema: dict, **kwargs) -> dict:
        """真实模式绝不返回 Mock 占位结构冒充真实；失败返回空 dict 并置 last_error。"""
        if not self._client:
            self.last_error = self.last_error or "未配置可用真实模型"
            return {}
        t0 = time.time()
        try:
            r = self._client.chat.completions.create(
                model=self.model, response_format={"type": "json_object"},
                timeout=self.timeout,
                messages=[{"role": "user",
                           "content": f"输出符合此 schema 的 JSON：{schema}"}])
            content = r.choices[0].message.content or "{}"
            _record_call(True, time.time() - t0, usage=getattr(r, "usage", None),
                         model=self.model, prompt_summary="structured JSON",
                         output_summary=content)
            self.call_count += 1
            self.last_error = ""
            return json.loads(content)
        except Exception as e:  # noqa: BLE001
            _record_call(False, time.time() - t0, f"{type(e).__name__}: {e}",
                         model=self.model, prompt_summary="structured JSON")
            self.last_error = f"{type(e).__name__}: {e}"
            print(f"[OpenAI_LLM] structured 失败（不回退 Mock）: {e}")
            return {}

    # ---------------- 产物真实生成 ----------------
    @staticmethod
    def _prompt_for(ttype: str, tid: str, name: str,
                    phase: str, dod: str) -> tuple[str, str]:
        """返回 (system, user) 提示词；按任务类型约束输出形态。"""
        if ttype == "coding":
            digits = re.sub(r"\D", "", tid) or "000"
            system = (
                "你是资深 Python 工程师。只输出一个完整、可运行的 Python 模块，"
                "不要解释思路、不要 markdown 围栏。模块必须包含："
                f"一个类 Task{digits}Module，以及一个模块级函数 def run(payload=None)，"
                "run 内实例化该类并返回处理结果；仅使用 Python 标准库；"
                "关键分支加 try/except；补充必要的中文注释。"
            )
            user = (
                f"任务编号：{tid}\n任务名称：{name}\n归属阶段：{phase}\n"
                f"完成判据：{dod}\n\n请围绕上述任务实现该模块，"
                "数据通过 payload 字典传入，结果以字典返回。"
            )
            return system, user

        if ttype == "architect":
            system = "你是系统架构师，只输出 Markdown 架构设计说明，结构清晰、可落地。"
            user = (f"任务编号：{tid}\n任务名称：{name}\n归属阶段：{phase}\n"
                    f"完成判据：{dod}\n\n请给出目标边界、模块划分、依赖方向与风险约束。")
            return system, user

        if ttype == "doc":
            system = "你是技术文档工程师，只输出 Markdown 交付文档。"
            user = (f"任务编号：{tid}\n任务名称：{name}\n归属阶段：{phase}\n"
                    f"完成判据：{dod}\n\n请编写可供后续开发与演示查阅的说明文档。")
            return system, user

        system = "你是质量保障/评审专家，基于任务信息给出客观、有条理的结论性记录（Markdown）。"
        user = (f"任务编号：{tid}\n任务名称：{name}\n归属阶段：{phase}\n"
                f"完成判据：{dod}\n\n请围绕验收标准给出检查要点与结论。")
        return system, user

    def build_artifact(self, task) -> dict:
        """真实模式只产出真实模型内容；失败时不回退 Mock 模板冒充真实产物。

        未配置或调用失败时返回一份明确标注「模型未产出」的记录（ext=md），
        让上层与用户看到真实状态，而不是把 Mock 占位骨架当成模型产物。
        MockLLM.build_artifact 仅在显式 mock 模式下由 MockLLM 自己提供。
        """
        ttype = (getattr(task, "assignee_type", "") or getattr(task, "type", "")
                 or "coding")
        tid = getattr(task, "id", "") or "T-000"
        name = getattr(task, "name", "") or "未命名任务"
        phase = getattr(task, "phase", "") or ""

        def failure_record(reason: str) -> dict:
            self.last_error = reason
            content = (
                f"# 产物未生成 · {tid} {name}\n\n"
                f"> 该任务配置为真实模型生成，但模型本次未产出有效内容，"
                f"因此不提供任何占位/模板产物冒充真实结果。\n\n"
                f"- 任务编号：{tid}\n- 阶段：{phase}\n- 原因：{reason}\n\n"
                f"请检查 llm_config.json 的模型地址 / 密钥 / 网络后重试该任务。"
            )
            return {"ext": "md", "content": content}

        if not self._client:
            return failure_record(self.last_error or "未配置可用真实模型")

        dod = getattr(task, "dod", "") or "产出物符合任务描述且验收通过"
        try:
            system, user = self._prompt_for(ttype, tid, name, phase, dod)
            text = _strip_fence(self._real(user, system=system))
            if not text.strip():
                return failure_record("真实模型返回空内容")
            if ttype == "coding":
                # 工程入口靠反射调用 run；缺入口视为本次生成不合格，不拿模板顶替
                if "def run(" not in text:
                    return failure_record("真实模型代码产物缺少 run() 入口")
                self.last_error = ""
                return {"ext": "py", "content": text}
            self.last_error = ""
            return {"ext": "md", "content": text}
        except Exception as e:  # noqa: BLE001
            return failure_record(f"{type(e).__name__}: {e}")


def get_llm(mode: Optional[str] = None, **kwargs) -> LLMBase:
    """按模式构造 LLM 实例。

    mode 为空时读取 config（环境变量 / llm_config.json / 默认 mock）；
    kwargs 未显式传入的参数由 config 补齐。
    """
    mode = (mode or config.llm_mode()).strip().lower()
    if mode == "mock":
        return MockLLM()
    if mode == "openai":
        merged = config.llm_kwargs()
        merged.update({k: v for k, v in kwargs.items() if v not in (None, "")})
        return OpenAI_LLM(**merged)
    raise ValueError(f"未知 LLM 模式: {mode}")
