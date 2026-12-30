"""config.py — 运行配置集中读取（LLM 模式 / 密钥 / 模型 / 超时）。

设计目标：零基础同学也能「改一个文件」就切换 Mock / 真实大模型，且不引入第三方依赖。

取值优先级（从高到低）：
  1. 系统环境变量；
  2. 同目录下的 ``llm_config.json``（随包附带，可直接编辑）；
  3. 内置默认值（默认 Mock，不联网、不花钱）。

对应关系：

  配置文件字段        环境变量              内置默认值
  ----------------    --------------------  ----------------------------
  llm_mode            LLM_MODE              mock（可选 openai）
  openai_api_key      OPENAI_API_KEY        空
  llm_base_url        LLM_BASE_URL          阿里 DashScope 兼容地址
  llm_model           LLM_MODEL             qwen-plus
  timeout             LLM_TIMEOUT           60（秒）

注意：本文件只做读取与兜底，不把密钥写进代码；密钥只出现在
``llm_config.json`` 或你的系统环境变量里。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

#: 可编辑配置文件路径（不存在或解析失败时静默回退到默认值）
CONFIG_PATH = os.path.join(BASE_DIR, "llm_config.json")

DEFAULTS: Dict[str, Any] = {
    "llm_mode": "mock",
    "openai_api_key": "",
    "llm_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "llm_model": "qwen-plus",
    "timeout": 60,
}

#: 配置字段 -> 环境变量名
_ENV_MAP: Dict[str, str] = {
    "llm_mode": "LLM_MODE",
    "openai_api_key": "OPENAI_API_KEY",
    "llm_base_url": "LLM_BASE_URL",
    "llm_model": "LLM_MODEL",
    "timeout": "LLM_TIMEOUT",
}

#: .env 文件候选位置：backend/.env、交付包根目录/.env（密钥不进代码与 llm_config.json）
_DOTENV_PATHS = (
    os.path.join(BASE_DIR, ".env"),
    os.path.join(BASE_DIR, "..", "..", ".env"),
)


def _load_dotenv() -> None:
    """把 .env 里的 KEY=VALUE 载入环境变量（已存在的系统环境变量优先，不覆盖）。"""
    for path in _DOTENV_PATHS:
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().lstrip("\ufeff")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key and value and not os.getenv(key):
                os.environ[key] = value


_load_dotenv()


def _load_file() -> Dict[str, Any]:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 配置缺失/损坏不阻断启动
        return {}


_FILE_CONFIG: Dict[str, Any] = {}
_FILE_MTIME: Optional[int] = None


def _fresh_config() -> Dict[str, Any]:
    """按文件 mtime 热加载 llm_config.json：改完保存即生效，无需重启后端。"""
    global _FILE_CONFIG, _FILE_MTIME
    try:
        mtime = os.stat(CONFIG_PATH).st_mtime_ns
    except OSError:
        _FILE_CONFIG, _FILE_MTIME = {}, None
        return _FILE_CONFIG
    if mtime != _FILE_MTIME:
        _FILE_CONFIG = _load_file()
        _FILE_MTIME = mtime
    return _FILE_CONFIG


def _get(key: str) -> Any:
    env_key = _ENV_MAP[key]
    env_val = os.getenv(env_key)
    if env_val not in (None, ""):
        return env_val
    cfg = _fresh_config()
    if key in cfg and cfg[key] not in (None, ""):
        return cfg[key]
    return DEFAULTS[key]


def llm_mode() -> str:
    """mock | openai；其它写法一律归到 mock。"""
    mode = str(_get("llm_mode")).strip().lower()
    return mode if mode in ("mock", "openai") else "mock"


def api_key() -> str:
    return str(_get("openai_api_key")).strip()


#: 常见的占位示例写法（真实密钥里不会出现）
_PLACEHOLDER_MARKERS = (
    "your_key", "your-key", "yourkey", "placeholder", "changeme",
    "xxxx", "****", "...",
)


def key_problem(key: str) -> str:
    """检查一个密钥字符串是否明显不可用；返回问题描述，空串表示看起来可用。

    用于把「占位符 / 中文 / 过短」这类**必然失败**的配置提前暴露出来，
    而不是等到发请求时才在底层编码处崩掉、静默回退离线兜底。
    """
    k = (key or "").strip()
    if not k:
        return "未填写 openai_api_key（llm_config.json 或环境变量 OPENAI_API_KEY）"
    if not k.isascii():
        return "openai_api_key 含中文或全角字符，请粘贴纯英文数字密钥（当前值像占位示例）"
    low = k.lower()
    for m in _PLACEHOLDER_MARKERS:
        if m in low:
            return "openai_api_key 仍是占位示例值，请替换为真实密钥"
    if len(k) < 12:
        return "openai_api_key 过短，请确认复制的是完整密钥"
    return ""


def key_status() -> Dict[str, Any]:
    """当前密钥可用性：{ok, reason}。ok=False 时 reason 说明问题。"""
    issue = key_problem(api_key())
    return {"ok": not issue, "reason": issue}


def base_url() -> str:
    return str(_get("llm_base_url")).strip()


def model() -> str:
    return str(_get("llm_model")).strip()


def timeout() -> int:
    try:
        return int(_get("timeout"))
    except (TypeError, ValueError):
        return 60


def llm_kwargs() -> Dict[str, Any]:
    """传给 OpenAI_LLM 的全部关键字参数。"""
    return {
        "api_key": api_key(),
        "base_url": base_url(),
        "model": model(),
        "timeout": timeout(),
    }


def real_enabled() -> bool:
    """是否真正启用真实模型：模式为 openai 且密钥通过格式校验。"""
    return llm_mode() == "openai" and key_status()["ok"]


# =====================================================================
# Benchmark 模型独立配置（测试节点调用 Benchmark 模型时使用）
# =====================================================================
BENCH_CONFIG_PATH = os.path.join(BASE_DIR, "benchmark_config.json")

BENCH_DEFAULTS: Dict[str, Any] = {
    "enabled": False,
    "base_url": "",
    "api_key": "",
    "model": "",
    "timeout": 120,
    "name": "Benchmark 模型",
}

_BENCH_CACHE: Dict[str, Any] = {}
_BENCH_MTIME: Optional[int] = None


def _raw_benchmark_config() -> Dict[str, Any]:
    """只读 benchmark_config.json 本身（按 mtime 热加载），不继承主模型字段。"""
    global _BENCH_CACHE, _BENCH_MTIME
    try:
        mtime = os.stat(BENCH_CONFIG_PATH).st_mtime_ns
    except OSError:
        _BENCH_CACHE, _BENCH_MTIME = {}, None
        return dict(BENCH_DEFAULTS)
    if mtime != _BENCH_MTIME:
        try:
            with open(BENCH_CONFIG_PATH, encoding="utf-8") as f:
                data = json.load(f)
            _BENCH_CACHE = data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            _BENCH_CACHE = {}
        _BENCH_MTIME = mtime
    merged = dict(BENCH_DEFAULTS)
    merged.update({k: v for k, v in _BENCH_CACHE.items() if v is not None})
    return merged


def benchmark_config() -> Dict[str, Any]:
    """读取 Benchmark 配置；未单独填写的字段自动继承已配置的主模型（智谱填一次即可）。"""
    merged = _raw_benchmark_config()
    main_ok = bool(config_api_key())
    own_key = str(merged.get("api_key") or "").strip()
    if main_ok and not own_key:
        merged["api_key"] = api_key()
        merged["key_source"] = "main_llm"
    else:
        merged["key_source"] = "benchmark_config"
    if main_ok and not str(merged.get("base_url") or "").strip():
        merged["base_url"] = base_url()
    if main_ok and not str(merged.get("model") or "").strip():
        merged["model"] = model()
    return merged


def save_benchmark_config(payload: Dict[str, Any]) -> Dict[str, Any]:
    """保存 Benchmark 模型 API 配置并触发热加载。"""
    global _BENCH_MTIME
    cur = _raw_benchmark_config()
    for k in ("enabled", "base_url", "api_key", "model", "timeout", "name"):
        if k in payload and payload[k] is not None:
            cur[k] = payload[k]
    if not cur.get("base_url") and config_api_key():
        cur["base_url"] = base_url()
    try:
        cur["enabled"] = bool(cur.get("enabled", True))
        cur["timeout"] = int(cur.get("timeout") or 120)
    except (TypeError, ValueError):
        cur["timeout"] = 120
    with open(BENCH_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=2)
    _BENCH_MTIME = None
    return benchmark_config()


def config_api_key() -> str:
    """当前主模型是否已配置可用 Key（仅布尔语义，避免泄露）。"""
    return api_key() if key_status()["ok"] else ""


def benchmark_status() -> Dict[str, Any]:
    cfg = benchmark_config()
    key = str(cfg.get("api_key") or "").strip()
    issue = key_problem(key) if key else "未填写 benchmark_api_key"
    configured = bool(cfg.get("base_url") and cfg.get("model") and not issue)
    masked = ("*" * max(0, len(key) - 4) + key[-4:]) if len(key) >= 4 else ""
    if not cfg.get("enabled"):
        reason = "Benchmark 模型未启用（benchmark_config.json: enabled=false）"
    elif not cfg.get("base_url"):
        reason = "未填写 Benchmark API 地址（base_url）"
    elif not cfg.get("model"):
        reason = "未填写 Benchmark 模型名称（model）"
    elif issue:
        reason = "Benchmark API Key 不可用：%s" % issue
    else:
        reason = ""
    key_source = cfg.get("key_source") or "benchmark_config"
    note = ("已自动复用主模型 API Key（llm_config.json），无需重复填写；"
            "如需独立裁判密钥可在此单独填写并保存。") if key_source == "main_llm" else ""
    return {
        "enabled": bool(cfg.get("enabled")),
        "configured": configured,
        "ready": bool(configured and cfg.get("enabled")),
        "name": cfg.get("name") or "Benchmark 模型",
        "base_url": cfg.get("base_url") or "",
        "model": cfg.get("model") or "",
        "key_masked": masked,
        "key_source": key_source,
        "note": note,
        "timeout": cfg.get("timeout") or 120,
        "reason": reason,
        "config_path": BENCH_CONFIG_PATH,
        "awaiting_api": not bool(configured and cfg.get("enabled")),
    }
