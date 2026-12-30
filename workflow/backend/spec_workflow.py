"""spec_workflow.py — 需求文档 / 技术文档生成流水线（参考 Harnessless Phase 1）

把「输入几句要点 → 直接出文档」改造成一条可追溯、可校验的多 Agent 流水线：

  1) Ground  代码探底：4 路并发只读探针（目录 / 技术栈 / 既有文档 / 测试与 Git），
             产出带 path 证据的 GroundingReport，禁止「不探底就写需求」；
  2) Triage  爆炸半径分流 T0~T3：决定参与评审的角色、轮次上限、必需文档、
             是否需要人工签批 / Mock 原型 / PoC；
  3) Review  HAMA-Loop 多 Agent 多轮评审：
             PM Bot（唯一主笔）起草 → Architect Bot 补契约 → Adversarial Critic
             冷审（看不到起草聊天记录）→ PM 逐条修订 → 复审直到分歧清零；
             结构化意见协议 ``[VETO|BLOCKING|ADVISORY] [doc#REQ] 证据 | 缺陷 | 最小修复``；
             轮次耗尽仍有硬伤或出现 VETO 时交人类裁决；
  4) Write   OpenSpec 变更包落盘：proposal / prd / spec / design / tasks / test / evidence，
             强制 8 字段 YAML Frontmatter，写入门禁拦截空壳与口语化文档；
  5) Gate    一致性门禁：版本血缘、REQ 全链路可追溯、任务 DAG、真实验收守卫；
  6) Freeze  SHA-256 冻结指纹，冻结后才允许下游派发编码任务。

实现约束：
  · 纯 Python 标准库，不引入第三方依赖；
  · 真实模型可用（llm_mode=openai 且密钥合格）时用于起草 / 评审发言，
    否则退化为确定性规则引擎，保证离线演示与自测稳定；
  · 任何异常只降级、不中断主流程（编排器永远拿得到可解析的 SRS）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

try:                                            # 真实模型是可选的
    from llm import get_llm
except Exception:                               # noqa: BLE001
    get_llm = None

TEMPLATE_ID = "SRS-UNIFIED-V1"
SCALE_LIMIT = {"lite": 4, "standard": 7, "rich": 12}

IGNORED_DIRS = {
    ".git", "node_modules", "dist", "build", "out", ".next", ".nuxt", ".turbo",
    ".venv", "venv", "__pycache__", "target", "coverage", "artifacts",
}
SOURCE_ROOTS = ["src", "app", "apps", "packages", "lib", "cmd", "internal",
                "server", "client", "renderer", "workflow", "backend", "frontend"]
CONFIG_FILES = ["package.json", "tsconfig.json", "pyproject.toml", "requirements.txt",
                "Cargo.toml", "go.mod", "Makefile", "Dockerfile", "README.md",
                "AGENTS.md", "vite.config.js", "main.py"]
TEST_DIRS = ["tests", "test", "__tests__", "spec", "e2e"]


# =====================================================================
# 角色定义（真实多 Agent：主笔 / 架构 / 异构冷审 / 验证 / 人类）
# =====================================================================
ROLES: List[Dict[str, str]] = [
    {"key": "pm", "name": "PM Bot", "role": "需求主笔（唯一写者）",
     "duty": "起草需求条目并逐条回应异议；每条前提须标注来源", "vendor": "openai"},
    {"key": "architect", "name": "Architect Bot", "role": "技术架构评审",
     "duty": "补齐接口/数据/并发/迁移契约，至少给出 1 个被否决备选方案",
     "vendor": "anthropic"},
    {"key": "critic", "name": "Adversarial Critic", "role": "异构对抗冷审",
     "duty": "零历史冷读探底报告与草案，做 Pre-Mortem / FMEA / 可测性 / STRIDE 检查",
     "vendor": "deepseek"},
    {"key": "qa", "name": "QA Verifier", "role": "真实验收验证",
     "duty": "确认每条需求都有可执行的黑盒验收与证据留存方案", "vendor": "google"},
    {"key": "human", "name": "人类拍板", "role": "业务取舍最终决策",
     "duty": "对 VETO / 超轮次 / 业务取舍做不可被模型多数覆盖的裁决", "vendor": "human"},
]
ROLE_BY_KEY = {r["key"]: r for r in ROLES}

STANCE_LABEL = {
    "draft": "起草", "review": "评审", "revise": "修订", "approve": "认同",
    "object": "异议", "recheck": "复评", "adjudicate": "裁决", "finalize": "定稿",
}

# 分流档位 -> 参与角色 / 轮次 / 必需文档
TRIAGE_MATRIX: Dict[str, Dict[str, Any]] = {
    "T0": {"reviewers": [], "max_rounds": 0, "requires_human": False,
           "docs": ["prd", "spec", "tasks", "test"]},
    "T1": {"reviewers": ["critic"], "max_rounds": 3, "requires_human": False,
           "docs": ["proposal", "prd", "spec", "tasks", "test"]},
    "T2": {"reviewers": ["architect", "critic"], "max_rounds": 5, "requires_human": True,
           "docs": ["proposal", "prd", "spec", "design", "tasks", "test"]},
    "T3": {"reviewers": ["architect", "critic", "qa"], "max_rounds": 6,
           "requires_human": True,
           "docs": ["proposal", "prd", "spec", "design", "tasks", "test", "evidence"]},
}

#: 功能点关键词 → 文档素材（缺省走通用模板）
POINT_HINTS: List[Dict[str, str]] = [
    {"kw": "登录", "actors": "访客、注册用户", "inputs": "账号、密码、验证码",
     "rule": "密码强度≥8位且含字母数字；连续 5 次失败锁定 10 分钟",
     "flow": "提交凭据 → 服务端校验 → 颁发登录态 → 失败计数与锁定",
     "ac": "正确凭据 3 秒内登录成功；第 5 次连续失败触发锁定提示"},
    {"kw": "注册", "actors": "访客", "inputs": "手机号/邮箱、密码、验证码",
     "rule": "账号唯一；验证码 5 分钟有效",
     "flow": "填写信息 → 校验验证码 → 创建账号 → 发送确认通知",
     "ac": "新用户 1 分钟内完成注册并收到确认；重复注册被拒绝并提示"},
    {"kw": "权限", "actors": "系统管理员、普通用户", "inputs": "角色、资源、操作",
     "rule": "默认最小权限；角色变更次日生效可配置为即时",
     "flow": "定义角色 → 绑定权限 → 用户授权 → 访问鉴权",
     "ac": "未授权访问 100% 被拦截并记录审计日志"},
    {"kw": "看板", "actors": "业务用户、管理层", "inputs": "时间范围、维度筛选",
     "rule": "统计数据延迟 ≤ 5 分钟",
     "flow": "选择指标 → 拉取聚合数据 → 渲染图表 → 下钻明细",
     "ac": "首屏图表 2 秒内渲染完成；筛选条件切换后数据联动正确"},
    {"kw": "通知", "actors": "系统、用户", "inputs": "事件类型、接收人",
     "rule": "同一事件 5 分钟内去重",
     "flow": "事件触发 → 组装消息 → 站内/邮件投递 → 已读回执",
     "ac": "通知在事件发生后 30 秒内送达；已读状态正确同步"},
    {"kw": "订单", "actors": "买家、商家", "inputs": "商品、数量、收货信息",
     "rule": "库存扣减原子性；超时未支付自动取消",
     "flow": "创建订单 → 支付 → 履约发货 → 完成评价",
     "ac": "并发下单不超卖；15 分钟未支付订单自动关闭"},
    {"kw": "文件", "actors": "用户", "inputs": "本地文件",
     "rule": "单文件 ≤ 50MB；类型白名单",
     "flow": "选择文件 → 校验类型与大小 → 上传存储 → 返回访问地址",
     "ac": "50MB 文件上传成功率 ≥ 99%；非法类型被拒绝"},
    {"kw": "搜索", "actors": "用户", "inputs": "关键词、筛选条件",
     "rule": "结果按相关度排序；敏感内容过滤",
     "flow": "输入关键词 → 分词检索 → 排序过滤 → 分页展示",
     "ac": "常见关键词召回率 ≥ 90%；结果页 1 秒内返回"},
    {"kw": "导", "actors": "用户、管理员", "inputs": "数据范围、目标格式",
     "rule": "单次导出 ≤ 10 万行；异步任务化",
     "flow": "选择范围 → 创建导出任务 → 后台生成 → 下载通知",
     "ac": "10 万行导出 3 分钟内完成；导入失败逐行回执"},
    {"kw": "日志", "actors": "管理员、审计", "inputs": "操作事件",
     "rule": "日志保留 ≥ 180 天；不可篡改",
     "flow": "操作发生 → 记录上下文 → 落库 → 查询与导出",
     "ac": "关键操作 100% 留痕；按时间/操作人可检索"},
    {"kw": "统计", "actors": "业务用户", "inputs": "时间范围",
     "rule": "聚合结果缓存 60 秒",
     "flow": "选择区间 → 聚合计算 → 返回指标",
     "ac": "指标与明细合计一致；查询 2 秒内返回"},
    {"kw": "导入", "actors": "管理员", "inputs": "表格文件",
     "rule": "模板列校验；失败行回执",
     "flow": "上传 → 校验 → 批量写入 → 结果回执",
     "ac": "合法文件全量导入成功；非法行给出逐行错误"},
]

_DEFAULT_HINT = {"actors": "终端用户", "inputs": "页面/接口输入参数",
                 "rule": "输入合法性校验通过后才进入处理流程",
                 "flow": "参数校验 → 业务处理 → 结果落库 → 返回与通知",
                 "ac": "正常流程按验收演示通过；非法输入被明确拒绝并给出提示"}


def _hint_of(point: str) -> Dict[str, str]:
    for h in POINT_HINTS:
        if h["kw"] in point:
            return h
    return _DEFAULT_HINT


# =====================================================================
# 1) Ground：代码探底（并发只读探针）
# =====================================================================
def _probe_structure(root: str) -> Dict[str, Any]:
    top_dirs: List[str] = []
    config_files: List[str] = []
    try:
        for entry in os.scandir(root):
            if entry.is_dir() and not entry.name.startswith(".") \
                    and entry.name not in IGNORED_DIRS:
                top_dirs.append(entry.name)
            elif entry.is_file() and entry.name in CONFIG_FILES:
                config_files.append(entry.name)
    except OSError:
        pass
    top_dirs.sort()
    config_files.sort()
    source_roots = [d for d in SOURCE_ROOTS if os.path.isdir(os.path.join(root, d))]
    return {"topDirs": top_dirs[:20], "sourceRoots": source_roots,
            "configFiles": config_files}


def _probe_stack(root: str) -> Dict[str, Any]:
    pkg = os.path.join(root, "package.json")
    if os.path.isfile(pkg):
        try:
            with open(pkg, encoding="utf-8") as f:
                data = json.load(f)
            scripts = data.get("scripts") or {}
            deps = list((data.get("dependencies") or {}).keys()) + \
                   list((data.get("devDependencies") or {}).keys())
            return {"ecosystem": "TypeScript/Node" if "typescript" in deps else "Node.js",
                    "packageName": data.get("name"), "scripts": scripts,
                    "keyDependencies": sorted(deps)[:16]}
        except Exception:                       # noqa: BLE001
            return {"ecosystem": "Node.js（package.json 解析失败）",
                    "packageName": None, "scripts": {}, "keyDependencies": []}
    if os.path.isfile(os.path.join(root, "requirements.txt")) or \
            os.path.isfile(os.path.join(root, "pyproject.toml")):
        return {"ecosystem": "Python", "packageName": os.path.basename(root),
                "scripts": {}, "keyDependencies": []}
    if os.path.isfile(os.path.join(root, "Cargo.toml")):
        return {"ecosystem": "Rust", "packageName": os.path.basename(root),
                "scripts": {}, "keyDependencies": []}
    if os.path.isfile(os.path.join(root, "go.mod")):
        return {"ecosystem": "Go", "packageName": os.path.basename(root),
                "scripts": {}, "keyDependencies": []}
    return {"ecosystem": "通用工作区", "packageName": None, "scripts": {},
            "keyDependencies": []}


def _probe_docs_baseline(root: str) -> Dict[str, Any]:
    def has(name: str) -> bool:
        return os.path.isfile(os.path.join(root, name)) or \
            os.path.isfile(os.path.join(root, "docs", name))

    def list_md(sub: str) -> List[str]:
        d = os.path.join(root, "docs", sub)
        out: List[str] = []
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(".md"):
                    out.append(f"docs/{sub}/{name}")
        return out[:24]

    return {
        "hasConstraints": has("CONSTRAINTS.md"), "hasContext": has("CONTEXT.md"),
        "hasDecisions": has("DECISIONS.md"), "hasReadme": has("README.md"),
        "hasAgentsGuide": has("AGENTS.md"),
        "existingSpecs": list_md("specs"), "existingChanges": list_md("changes"),
    }


def _count_files_bounded(path: str, budget: List[int], depth: int = 0) -> int:
    if budget[0] <= 0 or depth > 4:
        return 0
    total = 0
    try:
        for entry in os.scandir(path):
            if budget[0] <= 0:
                break
            if entry.is_dir():
                if entry.name in IGNORED_DIRS or entry.name.startswith("."):
                    continue
                total += _count_files_bounded(entry.path, budget, depth + 1)
            elif entry.is_file():
                budget[0] -= 1
                total += 1
    except OSError:
        return total
    return total


def _probe_tests_and_vcs(root: str) -> Dict[str, Any]:
    test_dirs = [d for d in TEST_DIRS if os.path.isdir(os.path.join(root, d))]
    budget = [400]
    count = sum(_count_files_bounded(os.path.join(root, d), budget) for d in test_dirs)
    info: Dict[str, Any] = {"testDirs": test_dirs, "testFileCount": count,
                            "isGitRepo": os.path.isdir(os.path.join(root, ".git")),
                            "branch": None, "headSha": None, "dirtyCount": 0}
    if not info["isGitRepo"]:
        return info
    try:
        def git(*args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=root, capture_output=True, text=True,
                timeout=3, check=False,
            ).stdout.strip()
        info["branch"] = git("rev-parse", "--abbrev-ref", "HEAD") or None
        info["headSha"] = git("rev-parse", "--short", "HEAD") or None
        info["dirtyCount"] = len([x for x in git("status", "--porcelain").splitlines() if x.strip()])
    except Exception:                            # noqa: BLE001
        pass
    return info


def run_codebase_grounding(workspace: Optional[str]) -> Dict[str, Any]:
    """并发跑 4 路只读探针，产出带证据与风险的探底报告（0 token）。"""
    root = os.path.abspath(workspace) if workspace else os.getcwd()
    started = time.time()
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_structure = pool.submit(_probe_structure, root)
        f_stack = pool.submit(_probe_stack, root)
        f_docs = pool.submit(_probe_docs_baseline, root)
        f_tests = pool.submit(_probe_tests_and_vcs, root)
        structure, stack, docs, tests = (f_structure.result(), f_stack.result(),
                                         f_docs.result(), f_tests.result())

    evidence: List[Dict[str, str]] = []
    seq = 1

    def ev(category: str, path: str, summary: str) -> None:
        nonlocal seq
        evidence.append({"id": f"EV-{seq:02d}", "category": category,
                         "path": path, "summary": summary})
        seq += 1

    ev("structure", (structure["sourceRoots"] or ["."])[0] + "/",
       f"顶层目录 [{'、'.join(structure['topDirs']) or '空'}]；源码根 "
       f"[{'、'.join(structure['sourceRoots']) or '无'}]")
    ev("stack", "package.json" if os.path.isfile(os.path.join(root, "package.json")) else "./",
       f"{stack['ecosystem']}；脚本 [{', '.join(list(stack['scripts'])[:8]) or '无'}]")
    baseline = [n for n, ok in (("CONSTRAINTS", docs["hasConstraints"]),
                                ("CONTEXT", docs["hasContext"]),
                                ("DECISIONS", docs["hasDecisions"]),
                                ("AGENTS.md", docs["hasAgentsGuide"])) if ok]
    ev("docs", "docs/", f"基线文档 [{'、'.join(baseline) or '无'}]；"
                        f"既有 specs={len(docs['existingSpecs'])}，changes={len(docs['existingChanges'])}")
    ev("tests", (tests["testDirs"] or ["."])[0] + "/",
       f"测试目录 [{'、'.join(tests['testDirs']) or '无'}]（{tests['testFileCount']} 个文件）")
    ev("vcs", ".git" if tests["isGitRepo"] else "./",
       f"Git branch={tests['branch'] or '无'}（{tests['headSha'] or 'unknown'}），"
       f"未提交={tests['dirtyCount']}" if tests["isGitRepo"] else "非 Git 目录（本地只读模式）")

    risks: List[str] = []
    if not docs["hasConstraints"] or not docs["hasContext"]:
        risks.append("缺少基线文档（CONSTRAINTS.md / CONTEXT.md），实现前应补齐")
    if tests["testFileCount"] == 0:
        risks.append("未发现自动化测试目录，test.md 必须给出可执行的真实验收方案")
    if tests["isGitRepo"] and tests["dirtyCount"] > 0:
        risks.append(f"工作区有 {tests['dirtyCount']} 处未提交改动，冻结后建议在干净 worktree 编码")

    return {
        "workspacePath": root,
        "projectName": os.path.basename(root.rstrip(os.sep)) or "Workspace",
        "collectedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "durationMs": int((time.time() - started) * 1000),
        "probes": {"structure": structure, "stackAndScripts": stack,
                   "docsAndBaseline": docs, "testsAndVcs": tests},
        "evidenceItems": evidence, "risks": risks,
    }


# =====================================================================
# 2) Triage：爆炸半径分流
# =====================================================================
_CROSS_KW = ("迁移", "表结构", "并发", "状态机", "跨模块", "重构", "架构", "鉴权",
             "权限", "数据库", "事务")
_NEW_KW = ("新项目", "从零", "跨仓", "契约", "支付", "资金", "安全", "0→1")
_UI_KW = ("页面", "界面", "前端", "交互", "看板", "图表", "移动端", "响应式")


def triage_blast_radius(points: List[str], modules: Optional[List[str]] = None,
                        level_hint: Optional[str] = None) -> Dict[str, Any]:
    """按影响面把需求分到 T0~T3，决定角色 / 轮次 / 必需文档 / 是否人工签批。"""
    levels = ("T0", "T1", "T2", "T3")
    text = " ".join(points)
    modules = [m for m in (modules or []) if m]
    reasons: List[str] = []

    if level_hint and level_hint in levels:
        level = level_hint
        reasons.append(f"显式指定档位 {level}")
    else:
        level = "T1"
        if len(points) <= 1 and not modules and not any(k in text for k in _CROSS_KW + _NEW_KW + _UI_KW):
            level = "T0"
            reasons.append("单点小改，无跨模块/新立项/UI 关键词")
        elif any(k in text for k in _NEW_KW):
            level = "T3"
            reasons.append("命中新立项 / 跨仓契约 / 支付资金安全关键词")
        elif len(modules) > 1 or any(k in text for k in _CROSS_KW) or len(points) > 8:
            level = "T2"
            reasons.append("跨模块 / 状态机 / 迁移 / 并发，或功能点 > 8")
        elif len(points) > 3:
            level = "T2"
            reasons.append(f"功能点 {len(points)} 个，超出单模块小特性范围")
        else:
            reasons.append("单模块、向后兼容的特性扩展")

    cfg = TRIAGE_MATRIX[level]
    return {
        "level": level,
        "reasons": reasons,
        "reviewers": list(cfg["reviewers"]),
        "maxRounds": cfg["max_rounds"],
        "requiresHuman": cfg["requires_human"],
        "requiredDocs": list(cfg["docs"]),
        "requiresMock": level in ("T2", "T3") and any(k in text for k in _UI_KW),
        "requiresPoc": level == "T3",
    }


# =====================================================================
# 3) Review：HAMA-Loop 多 Agent 多轮评审
# =====================================================================
_FINDING_RE = re.compile(
    r"^\s*(?:[-*•]|\d+[.)])?\s*[`*_]{0,2}\[(VETO|BLOCKING|ADVISORY|否决|阻塞|建议)\]"
    r"[`*_]{0,2}\s*(?:[`*_]{0,2}[\[(]([^\])]+)[\])][`*_]{0,2})?\s*[:：\-—]?\s*(.+)$",
    re.IGNORECASE)
_CITATION_RE = re.compile(r"`([^`\s]+(?:\.[a-z0-9]+(?::\d+(?:-\d+)?)?)?)`")


def _parse_findings(text: str, role: Dict[str, str], round_no: int,
                    start: int) -> List[Dict[str, Any]]:
    """解析真实模型回复中的结构化意见行。"""
    out: List[Dict[str, Any]] = []
    idx = start
    for line in (text or "").splitlines():
        m = _FINDING_RE.match(line)
        if not m:
            continue
        tag = m.group(1).upper()
        severity = "blocking" if tag in ("VETO", "BLOCKING", "否决", "阻塞") else "advisory"
        summary = (m.group(3) or "").strip()
        if not summary:
            continue
        cite = _CITATION_RE.search(summary)
        out.append({
            "id": f"CRIT-R{round_no}-{idx:02d}", "round": round_no,
            "severity": severity, "authorBotId": role["key"],
            "authorBotName": role["name"], "modelLabel": _model_label(role),
            "targetDoc": (m.group(2) or "spec.md").strip(), "summary": summary,
            "citation": cite.group(1) if cite else None,
            "status": "open", "resolution": None,
        })
        idx += 1
    return out


def _model_label(role: Dict[str, str]) -> str:
    try:
        import config as _cfg
        model = _cfg.model()
    except Exception:                            # noqa: BLE001
        model = "mock"
    return f"{role['vendor']}/{model}"


def _llm_speech(llm: Any, role: Dict[str, str], stance: str,
                situation: str, fallback: str, *, max_tokens: int = 500) -> str:
    """让评审角色用真实模型生成发言正文；调用失败/无模型时返回兜底话术。

    situation 提供本轮的客观事实（意见列表、修订补丁、复评结论等），
    system 限定角色身份与输出长度，避免模型跑题或输出过长拖慢评审。
    """
    if llm is None:
        return fallback
    stance_cn = STANCE_LABEL.get(stance, stance)
    system = (
        f"你是软件评审会的「{role['name']}」，职责：{role['duty']}。"
        f"现在要以「{stance_cn}」立场发言。用中文，直接给出专业、具体、可核验的评审意见，"
        "不要复述模板套话（如『发现N条问题』『无硬伤APPROVE』『已修复闭环』），"
        "要指出具体需求编号、具体风险、具体判据或具体修订依据。"
        f"控制在 {max_tokens // 3} 字以内，只输出发言正文，不要 Markdown 标题、不要前缀。"
    )
    try:
        text = llm.generate_text(situation, system=system, max_tokens=max_tokens) or ""
        text = text.strip()
        # 至少 12 字才认为是有效发言，否则用兜底
        return text if len(text) >= 12 else fallback
    except Exception:                            # noqa: BLE001
        return fallback


def _quantified(text: str) -> bool:
    return bool(re.search(r"\d", text)) and bool(
        re.search(r"(≤|>=|≥|<|>|毫秒|秒|分钟|%|次|条|并发)", text))


def _architect_findings(round_no: int, reqs: List[Dict[str, Any]],
                        ctx: Dict[str, Any], start: int) -> List[Dict[str, Any]]:
    """Architect 的确定性检查：契约完整性 + 被否决备选方案。"""
    findings: List[Dict[str, Any]] = []
    idx = start
    role = ROLE_BY_KEY["architect"]
    for r in reqs:
        if "SHALL" not in r["detail"] and "MUST" not in r["detail"]:
            findings.append(_mk_finding(
                round_no, idx, "blocking", role, "prd.md", r["reqId"],
                f"{r['reqId']} 缺少 EARS 规范句（WHEN ... SHALL / MUST）",
                f"{r['reqId']} 增加 ``WHEN 条件 SHALL 行为`` 句式"))
            idx += 1
        if not _quantified(r["detail"]):
            findings.append(_mk_finding(
                round_no, idx, "blocking", role, "prd.md", r["reqId"],
                f"{r['reqId']} 验收标准无可量化阈值",
                f"{r['reqId']} 补充毫秒/并发数/成功率等具体阈值"))
            idx += 1
    if ctx["level"] in ("T2", "T3"):
        findings.append(_mk_finding(
            round_no, idx, "advisory", role, "design.md", "DESIGN",
            "design.md 需给出至少 1 个被否决的备选方案及否决理由",
            "design.md 增加「被否决备选方案」小节"))
        idx += 1
    return findings


def _critic_findings(round_no: int, reqs: List[Dict[str, Any]],
                     ctx: Dict[str, Any], start: int) -> List[Dict[str, Any]]:
    """Critic 冷审：Pre-Mortem / 可测性 / STRIDE / 回滚。"""
    findings: List[Dict[str, Any]] = []
    idx = start
    role = ROLE_BY_KEY["critic"]
    joined = " ".join(r["detail"] for r in reqs)
    if not re.search(r"(异常|失败|超时|回滚|降级)", joined):
        findings.append(_mk_finding(
            round_no, idx, "blocking", role, "prd.md", "REQ-ALL",
            "全部需求的异常/失败/超时分支未定义，无法验证失败路径",
            "为每条需求补充异常分支与兜底判据"))
        idx += 1
    if not re.search(r"(审计|日志|权限|鉴权|加密)", joined):
        findings.append(_mk_finding(
            round_no, idx, "advisory", role, "design.md", "SEC",
            "未说明审计 / 鉴权 / 敏感数据保护（STRIDE 视角缺失）",
            "design.md 补充安全与审计约束"))
        idx += 1
    if not re.search(r"(GIVEN[\s\S]*WHEN[\s\S]*THEN)", joined):
        findings.append(_mk_finding(
            round_no, idx, "blocking", role, "prd.md", "REQ-ALL",
            "缺少 GIVEN / WHEN / THEN 验收场景",
            "为每条需求补充 GIVEN/WHEN/THEN 场景"))
        idx += 1
    return findings


def _qa_findings(round_no: int, reqs: List[Dict[str, Any]],
                 ctx: Dict[str, Any], start: int) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    idx = start
    role = ROLE_BY_KEY["qa"]
    if not ctx.get("runtimeEnvSetup"):
        findings.append(_mk_finding(
            round_no, idx, "blocking", role, "test.md", "REQ-ALL",
            "未定义真实运行环境与黑盒验收命令（静态审查不算验收）",
            "test.md 给出运行时环境、启动命令与退出码判据"))
        idx += 1
    findings.append(_mk_finding(
        round_no, idx, "advisory", role, "evidence.md", "EVID",
        "验收证据需留存日志/状态截图的可核验路径",
        "evidence.md 记录证据文件相对路径与校验方式"))
    return findings


def _mk_finding(round_no: int, idx: int, severity: str, role: Dict[str, str],
                doc: str, req: str, summary: str, fix: str) -> Dict[str, Any]:
    return {
        "id": f"CRIT-R{round_no}-{idx:02d}", "round": round_no,
        "severity": severity, "authorBotId": role["key"],
        "authorBotName": role["name"], "modelLabel": _model_label(role),
        "targetDoc": f"{doc}#{req}", "summary": summary,
        "citation": f"{doc}#{req}", "status": "open", "resolution": None,
        "minimalFix": fix,
    }


def run_review_loop(*, requirements: List[Dict[str, Any]], triage: Dict[str, Any],
                    grounding: Dict[str, Any], llm: Any = None,
                    max_rounds: Optional[int] = None,
                    force_adjudication: bool = False) -> Dict[str, Any]:
    """PM 起草 → 评审 → 修订 → 复审，直到共识清零或交人类裁决。"""
    rounds_limit = max_rounds if max_rounds is not None else triage["maxRounds"]
    reviewers = list(triage["reviewers"])
    participant_keys = ["pm"] + reviewers
    participants = [ROLE_BY_KEY[k] for k in participant_keys]

    ctx = {"level": triage["level"],
           "runtimeEnvSetup": "启动真实本地运行时，执行端到端黑盒用例并校验退出码与状态证据"}
    all_findings: List[Dict[str, Any]] = []
    review_rounds: List[Dict[str, Any]] = []
    transcript: List[Dict[str, Any]] = []
    counter = 0
    # 发言归属的轮次桶（0 起算）：让拟稿/复评/定稿都归入真实轮次，
    # 前端按 round+1 显示后与 review_rounds 的轮次数严格一致，便于审计。
    current_round = [0]

    def push(speaker: str, stance: str, item_id: str, content: str,
             section: str = "", extra: Optional[Dict[str, Any]] = None) -> None:
        role = ROLE_BY_KEY[speaker]
        entry = {
            "round": current_round[0], "speaker": speaker,
            "speaker_name": role["name"], "stance": stance,
            "stance_label": STANCE_LABEL.get(stance, stance),
            "item_id": item_id, "content": content, "section": section,
        }
        if extra:
            entry.update(extra)
        transcript.append(entry)

    # ---- PM 起草（真实模型可用则调用，否则确定性草稿）----
    draft_lines = [f"# 需求草案：{len(requirements)} 条功能需求"]
    for r in requirements:
        draft_lines.append(f"- [{r['reqId']}] {r['title']}：{r['detail']}")
    draft = "\n".join(draft_lines)
    if llm is not None and triage["level"] != "T0":
        prompt = ("你是需求主笔。基于以下探底证据与功能点起草需求草案，"
                  "每条需求必须包含 EARS 句式（WHEN ... SHALL）与 GIVEN/WHEN/THEN 验收场景，"
                  "异常分支必须量化。只输出草案正文。\n"
                  f"探底证据：{json.dumps(grounding['evidenceItems'], ensure_ascii=False)}\n"
                  f"功能点：{[r['title'] for r in requirements]}")
        try:
            out = llm.generate_text(prompt, system="你是严谨的需求主笔，只输出草案正文。") or ""
            if len(out.strip()) > 40:
                draft = out.strip()
        except Exception:                        # noqa: BLE001
            pass
    push("pm", "draft", "", draft, section="draft")

    # ---- 多轮评审：评审 → PM 修订 → 提出人复评 ----
    def _target_req(f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        m = re.search(r"REQ-[A-Z0-9_-]+", f.get("targetDoc", ""))
        if m:
            for r in requirements:
                if r["reqId"] == m.group(0):
                    return r
        return None

    def _violated(f: Dict[str, Any]) -> bool:
        """复评判据：这条意见指出的问题是否仍未修复。"""
        s = f.get("summary", "")
        target = _target_req(f)
        text = target["detail"] if target is not None else " ".join(
            r["detail"] for r in requirements)
        if "EARS" in s:
            return not re.search(r"\b(WHEN|SHALL|MUST)\b", text)
        if "量化" in s or "阈值" in s:
            return not _quantified(text)
        if "GIVEN" in s:
            return not re.search(r"GIVEN[\s\S]*WHEN[\s\S]*THEN", text, re.I)
        if "异常" in s:
            return not re.search(r"(异常|失败|超时|回滚|降级)", text)
        if "审计" in s or "鉴权" in s:
            return not re.search(r"(审计|日志|权限|鉴权|加密)", text)
        return False

    def _recheck() -> None:
        """提出人复评：已修订的意见逐条复核，确认修复则闭环。"""
        for f in all_findings:
            if f["status"] != "revised" or _violated(f):
                continue
            f["status"] = "resolved"
            f["resolution"] = (f.get("resolution") or "") + "（复审通过）"
            role = ROLE_BY_KEY.get(f["authorBotId"], ROLE_BY_KEY["critic"])
            fallback_recheck = f"【复评｜{f['authorBotName']}】{f['id']} 已修复，闭环"
            situation = (
                f"你上一条意见：{f.get('summary', '')}（建议修复：{f.get('minimalFix', '')}）\n"
                f"PM 的修订记录：{f.get('resolution', '')}\n"
                "确定性复查确认问题已闭环。请以提出人身份复评：说明修订是否真正解决了你的关切，"
                "还有哪些残留风险或验收时要重点关注的点。"
            )
            recheck_body = _llm_speech(llm, role, "recheck", situation,
                                       fallback_recheck.replace(
                                           f"【复评｜{f['authorBotName']}】", ""))
            push(f["authorBotId"], "recheck", "",
                 f"【复评｜{f['authorBotName']}】{recheck_body}",
                 section="recheck", extra={"findings": [f]})

    def _pm_revise(fs: List[Dict[str, Any]]) -> List[str]:
        """PM 逐条修订：按意见类型把可验证的补丁写回需求。"""
        adopted: List[str] = []
        for f in fs:
            if f["status"] != "open":
                continue
            s = f.get("summary", "")
            if "EARS" in s:
                patch = "WHEN 用户发起请求 SHALL 返回可核验结果。"
            elif "量化" in s or "阈值" in s:
                patch = "验收阈值：核心接口 P95 ≤ 500ms，200 并发错误率 < 0.1%。"
            elif "GIVEN" in s:
                patch = "GIVEN 用户已登录 WHEN 执行操作 THEN 返回可核验结果并记录状态。"
            elif "异常" in s:
                patch = "异常/超时/失败 SHALL 回滚并给出兜底提示。"
            elif "审计" in s or "鉴权" in s:
                patch = "关键操作记录审计日志并做鉴权校验。"
            elif "验收" in s:
                patch = "补充端到端黑盒验收命令与退出码判据。"
            else:
                patch = f.get("minimalFix") or "按评审意见修订。"
            target = _target_req(f)
            for r in ([target] if target is not None else requirements):
                if patch not in r["detail"]:
                    r["detail"] = r["detail"].rstrip("。") + "；" + patch
            f["status"] = "revised"
            f["resolution"] = f"PM 采纳：{patch}"
            adopted.append(f"{f['id']} → {patch}")
        return adopted

    for round_no in range(1, max(1, rounds_limit) + 1):
        current_round[0] = round_no - 1
        if not reviewers:
            break                               # T0：单点小改，PM 直通
        if round_no > 1:
            _recheck()                          # 上一轮修订的复评
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        round_findings: List[Dict[str, Any]] = []
        replies: List[Dict[str, Any]] = []

        for rk in reviewers:
            role = ROLE_BY_KEY[rk]
            if rk == "architect":
                fs = _architect_findings(round_no, requirements, ctx, counter)
            elif rk == "critic":
                fs = _critic_findings(round_no, requirements, ctx, counter)
            else:
                fs = _qa_findings(round_no, requirements, ctx, counter)
            counter += len(fs)

            # 真实模型补充意见（确定性检查永远保留，作为客观底线）
            reply_text = ""
            if llm is not None:
                prompt = (f"你是{role['name']}，职责：{role['duty']}。"
                          "只读探底报告与草案，冷审后按 "
                          "`[BLOCKING|ADVISORY] [doc#REQ] 证据 | 缺陷 | 最小修复` 每行一条输出，"
                          "最多 5 条；无硬伤只输出 APPROVE。\n"
                          f"探底报告：{json.dumps(grounding['evidenceItems'], ensure_ascii=False)}\n"
                          f"草案：{draft[:3000]}")
                try:
                    reply_text = llm.generate_text(prompt, system="你是严格的对抗式评审。") or ""
                    fs = fs + _parse_findings(reply_text, role, round_no, counter)
                    counter += 5
                except Exception:                # noqa: BLE001
                    reply_text = ""

            stance = "object" if any(f["severity"] == "blocking" for f in fs) else "approve"
            summary = ("发现 %d 条问题，其中阻塞 %d 条" %
                       (len(fs), sum(1 for f in fs if f["severity"] == "blocking"))
                       ) if fs else "无硬伤，APPROVE"
            # 有真实模型时，用模型的具体评审正文替代模板套话；规则 finding 仍作客观底线
            findings_text = "\n".join(
                "- [%s] %s#%s：%s | 建议：%s" %
                (f["severity"], f.get("targetDoc", ""), f.get("id", ""),
                 f.get("summary", ""), f.get("minimalFix", ""))
                for f in fs[:6]) or "规则检查未发现阻塞项"
            situation = (
                f"本轮草案：\n{draft[:2500]}\n\n"
                f"确定性检查记录（需你复核并给出专业判断，不要简单复述）：\n{findings_text}\n\n"
                f"模型上轮意见：\n{(reply_text or '')[:1500]}\n\n"
                "请给出你的评审结论：认可哪些、质疑哪些、对哪条需求有何具体风险与判据建议。"
            )
            speech_body = _llm_speech(llm, role, stance, situation, summary)
            push(rk, stance, "", f"【{STANCE_LABEL[stance]}｜{role['name']}】{speech_body}",
                 section="review", extra={"findings": fs})
            replies.append({
                "botId": rk, "botName": role["name"], "modelLabel": _model_label(role),
                "stance": stance, "status": "completed",
                "summary": summary, "excerpt": speech_body[:400],
                "findings": fs,
                "llm_driven": bool(llm is not None and speech_body != summary),
            })
            round_findings.extend(fs)

        all_findings.extend(round_findings)

        # ---- PM 逐条修订（本轮内先修订，下一轮由提出人复评）----
        if round_findings:
            adopted = _pm_revise(round_findings)
            if adopted:
                fallback_revise = "PM 逐条回应并修订：\n- " + "\n- ".join(adopted[:8])
                situation = (
                    f"评审组提出以下意见与最小修复建议：\n" +
                    "\n".join("- %s：%s（建议：%s）" %
                              (f.get("id", ""), f.get("summary", ""),
                               f.get("minimalFix", ""))
                              for f in round_findings[:6]) +
                    "\n\nPM 已做出的具体修订补丁：\n" + "\n".join("- " + a for a in adopted[:8]) +
                    "\n\n请以 PM 身份说明每条修订如何回应评审关切、落在哪条需求、"
                    "是否还有需要人类确认的取舍。"
                )
                revise_body = _llm_speech(llm, ROLE_BY_KEY["pm"], "revise",
                                          situation, fallback_revise, max_tokens=700)
                push("pm", "revise", "", revise_body, section="revise")
                replies.append({
                    "botId": "pm", "botName": ROLE_BY_KEY["pm"]["name"],
                    "modelLabel": _model_label(ROLE_BY_KEY["pm"]), "stance": "revise",
                    "status": "completed", "summary": f"采纳并修订 {len(adopted)} 条意见",
                    "excerpt": revise_body[:400], "findings": [],
                    "llm_driven": bool(llm is not None and revise_body != fallback_revise),
                })

        open_blocking = [f for f in all_findings
                         if f["severity"] == "blocking"
                         and f["status"] in ("open", "revised")]
        outcome = "approved" if not open_blocking else "changes_requested"

        review_rounds.append({
            "round": round_no, "startedAt": started,
            "completedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "participants": [
                {"botId": p["key"], "botName": p["name"], "role": p["role"],
                 "modelLabel": _model_label(p), "vendorFamily": p["vendor"]}
                for p in participants],
            "crossVendor": len({p["vendor"] for p in participants if p["vendor"] != "human"}) >= 2,
            "outcome": outcome,
            "blockingCount": len([f for f in round_findings if f["severity"] == "blocking"]),
            "advisoryCount": len([f for f in round_findings if f["severity"] == "advisory"]),
            "replies": replies,
        })

        # 分歧清零不再提前终止：按分流档位跑满配置的轮次，保证评审充分。
        # 收敛判定在循环结束后统一给出（一致通过 / 轮次耗尽交人类裁决）。
        if force_adjudication:
            break

    # 最后一轮修订的复评（单轮档位也能闭环；强制裁决时保留未决）
    current_round[0] = max(0, len(review_rounds) - 1)
    if not force_adjudication:
        _recheck()

    # 强制裁决演示：若整场没有阻塞意见，注入一条 VETO 让人类裁决路径可见
    if force_adjudication and not any(f["severity"] == "blocking" for f in all_findings):
        role = ROLE_BY_KEY["critic"]
        f = _mk_finding(max(1, len(review_rounds)), counter, "blocking", role,
                        "prd.md", "REQ-ALL",
                        "[VETO] 存在业务取舍分歧，须人类拍板（强制裁决演示）",
                        "人类确认取舍后按最小修复执行")
        all_findings.append(f)
        push("critic", "object", "",
             "【异议｜Adversarial Critic】[VETO] 业务取舍分歧，提交人类裁决",
             section="review", extra={"findings": [f]})
        if not review_rounds:
            review_rounds.append({
                "round": 1,
                "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "completedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "participants": [
                    {"botId": p["key"], "botName": p["name"], "role": p["role"],
                     "modelLabel": _model_label(p), "vendorFamily": p["vendor"]}
                    for p in participants],
                "crossVendor": len({p["vendor"] for p in participants
                                    if p["vendor"] != "human"}) >= 2,
                "outcome": "changes_requested", "blockingCount": 1,
                "advisoryCount": 0, "replies": [],
            })

    # ---- 收敛判定 ----
    open_blocking = [f for f in all_findings
                     if f["severity"] == "blocking"
                     and f["status"] in ("open", "revised")]
    veto = [f for f in all_findings
            if f["severity"] == "blocking" and "VETO" in f["summary"].upper()
            and f["status"] in ("open", "revised")]
    unanimous = not open_blocking and not veto
    awaiting_human = bool(open_blocking or veto)

    if open_blocking or veto:
        method = "chair_ruling"
        for f in open_blocking:
            f["status"] = "adjudicated"
            f["resolution"] = "人类裁决：按最小修复执行，残留争议列为未决项"
        note = f"轮次耗尽仍有 {len(open_blocking)} 条阻塞意见未闭环，交人类拍板"
        statement = "除未决项外其余需求按修订稿通过；未决项转人工跟踪"
    else:
        method = "unanimous"
        note = "全部分歧清零，评审组一致通过"
        statement = "全体评审角色对全部需求无阻塞异议，形成共识"

    fallback_final = f"【定稿｜{ROLE_BY_KEY['pm']['name']}】{note}"
    situation = (
        f"本次评审共 {len(review_rounds)} 轮，登记 {len(all_findings)} 条意见，"
        f"闭环 {sum(1 for f in all_findings if f['status'] == 'resolved')} 条，"
        f"裁决 {sum(1 for f in all_findings if f['status'] == 'adjudicated')} 条。\n"
        f"收敛方式：{method}；{note}\n"
        "请以 PM 身份做定稿说明：总结达成的关键共识、遗留的验收重点、"
        "以及进入开发前各方需要遵守的约束。"
    )
    final_body = _llm_speech(llm, ROLE_BY_KEY["pm"], "finalize", situation, note,
                             max_tokens=600)
    push("pm", "finalize", "", f"【定稿｜{ROLE_BY_KEY['pm']['name']}】{final_body}",
         section="finalize")

    return {
        "participants": [
            {"botId": p["key"], "botName": p["name"], "role": p["role"],
             "modelLabel": _model_label(p), "vendorFamily": p["vendor"]}
            for p in participants],
        "rounds": review_rounds,
        "transcript": transcript,
        "findings": all_findings,
        "consensus": {
            "reached": True, "method": method, "unanimous": unanimous,
            "rounds": len(review_rounds), "agenda_items": len(requirements),
            "disagreements_total": len(all_findings),
            "disagreements_resolved": sum(1 for f in all_findings if f["status"] == "resolved"),
            "disagreements_adjudicated": sum(1 for f in all_findings if f["status"] == "adjudicated"),
            "undecided": [f["id"] for f in open_blocking] if open_blocking else [],
            "ruling": "" if unanimous else note,
            "statement": statement, "note": note,
        },
        "awaitingHuman": awaiting_human,
        "requirements": requirements,
    }


# =====================================================================
# 4) Write：OpenSpec 变更包（8 字段 Frontmatter + 写入门禁）
# =====================================================================
_REQUIRED_FM = ("id", "project", "description", "type", "version", "status",
                "depends_on", "updated_at")
_ALLOWED_TYPES = {"proposal", "prd", "design", "spec", "tasks", "test", "evidence"}
_ALLOWED_STATUS = {"draft", "in_review", "approved", "frozen", "archived"}
_VAGUE = [r"(更快|更好|更优雅|更流畅|显著提升|大幅优化|尽可能快|体验极佳)",
          r"(as fast as possible|very fast|much better|elegant|seamlessly)"]
_OMISSION = [r"/\*\s*\.\.\.\s*(rest|existing|unchanged|omitted)", r"(其余略|同上省略|以下省略)"]


def _frontmatter(fields: Dict[str, Any]) -> str:
    dep = fields.get("depends_on") or []
    dep_block = "\n".join(f"  - {d}" for d in dep) if dep else " []"
    lines = ["---"]
    for key in ("id", "project", "description", "type", "version", "status"):
        lines.append(f"{key}: {fields.get(key, '')}")
    lines.append("depends_on:" + (dep_block if dep else " []"))
    lines.append(f"updated_at: {fields.get('updated_at', '')}")
    lines.append("---")
    return "\n".join(lines)


def extract_frontmatter(md: str) -> Optional[Dict[str, Any]]:
    m = re.match(r"^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$", md or "")
    if not m:
        return None
    fields: Dict[str, Any] = {}
    depends: List[str] = []
    in_dep = False
    for raw in m.group(1).splitlines():
        line = raw.strip()
        if not line:
            continue
        if in_dep and line.startswith("-"):
            depends.append(line.lstrip("-").strip())
            continue
        in_dep = False
        kv = re.match(r"^([a-zA-Z_]+)\s*:\s*(.*)$", line)
        if not kv:
            continue
        key, val = kv.group(1), kv.group(2).strip()
        if key == "depends_on":
            if val.startswith("["):
                depends = [x.strip().strip("'\"") for x in val.strip("[]").split(",") if x.strip()]
            elif not val:
                in_dep = True
            continue
        fields[key] = val
    fields["depends_on"] = depends
    fields["body"] = m.group(2) or ""
    return fields


def validate_doc(md: str, expected_type: Optional[str] = None) -> Dict[str, Any]:
    """写入门禁：Frontmatter / 类型 / semver / 空壳 / EARS / 来源标注。"""
    errors: List[str] = []
    fm = extract_frontmatter(md)
    if fm is None:
        return {"ok": False, "errors": ["缺少顶部 8 字段 YAML Frontmatter"]}
    for key in _REQUIRED_FM:
        if key not in fm or (key != "depends_on" and not str(fm.get(key, "")).strip()):
            errors.append(f"Frontmatter 缺少必填字段：{key}")
    dtype = str(fm.get("type", ""))
    if dtype and dtype not in _ALLOWED_TYPES:
        errors.append(f"Frontmatter type 非法：{dtype}")
    if expected_type and dtype != expected_type:
        errors.append(f"Frontmatter type 应为 {expected_type}，实际 {dtype}")
    if fm.get("status") and fm["status"] not in _ALLOWED_STATUS:
        errors.append(f"Frontmatter status 非法：{fm['status']}")
    if fm.get("version") and not re.match(r"^\d+\.\d+\.\d+$", str(fm["version"])):
        errors.append(f"version 必须为 semver，实际 {fm['version']}")

    body = fm["body"]
    for pat in _OMISSION:
        if re.search(pat, body, re.I):
            errors.append("禁止使用省略占位符（如 ... 其余略）")
    if dtype == "prd":
        for pat in _VAGUE:
            hits = re.findall(pat, body, re.I)
            if hits:
                errors.append(f"PRD 禁止未量化形容词：{hits[0]}")
        if not re.search(r"\b(WHEN|SHALL|MUST)\b", body):
            errors.append("PRD 缺少 EARS 规范句（WHEN ... SHALL / MUST）")
        if not re.search(r"GIVEN[\s\S]*WHEN[\s\S]*THEN", body, re.I):
            errors.append("PRD 缺少 GIVEN / WHEN / THEN 验收场景")
    if dtype == "proposal":
        if not re.search(r"\[(user_fact|code_fact(?::[^\]]+)?|assumption)\]", body):
            errors.append("proposal 须标注 [user_fact] / [code_fact: path] / [assumption]")
    if dtype == "design":
        if not re.search(r"(被否决|rejected alternative)", body, re.I):
            errors.append("design.md 须给出至少 1 个被否决的备选方案")
    return {"ok": not errors, "errors": errors, "type": dtype,
            "version": str(fm.get("version", "1.0.0"))}


def build_change_package(*, change_id: str, title: str, requirements: List[Dict[str, Any]],
                         grounding: Dict[str, Any], triage: Dict[str, Any],
                         consensus: Dict[str, Any], modules: List[str],
                         non_goals: List[str], now: str,
                         constraints: Optional[List[str]] = None) -> Dict[str, str]:
    """生成 proposal / prd / spec / design / tasks / test / evidence 七份文档。"""
    project = grounding["projectName"]
    constraints = [c for c in (constraints or []) if str(c).strip()]
    docs: Dict[str, str] = {}
    ev_refs = "、".join(f"{e['id']}@{e['path']}" for e in grounding["evidenceItems"][:5])

    # ---- proposal.md ----
    docs["proposal.md"] = "\n\n".join([
        _frontmatter({"id": f"{change_id}-proposal", "project": project,
                      "description": f"{title} 变更提案", "type": "proposal",
                      "version": "1.0.0", "status": "approved", "depends_on": [],
                      "updated_at": now}),
        f"# Proposal：{title}", "",
        "| 维度 | 定义 |", "| --- | --- |",
        f"| 目标 | {title} |",
        f"| 非目标 | {' / '.join(non_goals) or '无'} |",
        f"| 影响面 | {triage['level']}（{'；'.join(triage['reasons'])}） |",
        f"| 代码探底 | {ev_refs} |",
        f"| 评审角色 | {'、'.join([ROLE_BY_KEY['pm']['name']] + [ROLE_BY_KEY[k]['name'] for k in triage['reviewers']])} |",
        "", "## 关键前提", "",
        f"- [user_fact] 用户提出 {len(requirements)} 条功能需求：{title}",
        f"- [code_fact: {grounding['workspacePath']}] 由只读探针采集，耗时 {grounding['durationMs']}ms",
        "- [assumption] 现有技术栈可承载本次变更，无需引入新运行时",
        "", "## 风险", "",
        *(f"- {r}" for r in (grounding["risks"] or ["无阻塞级风险"])),
        "",
    ])

    # ---- prd.md ----
    prd_rows = [f"| {r['reqId']} | {r['title']} | ADDED | {r['owner']} |" for r in requirements]
    prd_detail: List[str] = []
    for r in requirements:
        hint = r.get("hint") or _hint_of(r["title"])
        acs = [a for a in str(hint.get("ac", "")).split("；") if a.strip()] or ["按验收演示通过"]
        prd_detail += [
            f"### {r['reqId']} {r['title']}", "",
            f"- 需求描述：{r['detail']}",
            f"- 验收标准：",
            *(f"  - AC：{a}" for a in acs),
            f"- 场景：GIVEN 用户已进入系统 WHEN 执行「{r['title']}」 THEN 系统返回可核验结果并记录状态",
            "",
        ]
    docs["prd.md"] = "\n\n".join([
        _frontmatter({"id": f"{change_id}-prd", "project": project,
                      "description": f"{title} 产品需求", "type": "prd",
                      "version": "1.0.0", "status": "approved",
                      "depends_on": ["proposal@1.0.0"], "updated_at": now}),
        f"# PRD：{title}", "",
        "## 需求清单", "",
        "| REQ | 能力 | 变更类型 | 负责人 |", "| --- | --- | --- | --- |",
        *prd_rows, "",
        "## 需求详情", "",
        *prd_detail,
        "## 非功能约束", "",
        *(f"- {c}" for c in (constraints or ["按项目默认性能 / 安全 / 可用性基线执行"])),
        "",
    ])

    # ---- spec.md / specs/<module>.md ----
    def spec_body(reqs: List[Dict[str, Any]]) -> str:
        lines = ["| 算子 | REQ | 条款 |", "| --- | --- | --- |"]
        for r in reqs:
            lines.append(f"| {r['deltaKind']} | {r['reqId']} | {r['title']}：{r['detail']} |")
        return "\n".join(lines)

    if len(modules) > 1:
        index_rows = [f"| {m} | `specs/{m}.md` |" for m in modules]
        docs["spec.md"] = "\n\n".join([
            _frontmatter({"id": f"{change_id}-spec-index", "project": project,
                          "description": f"{title} 规格索引", "type": "spec",
                          "version": "1.0.0", "status": "approved",
                          "depends_on": ["prd@1.0.0"], "updated_at": now}),
            f"# Spec Index：{title}", "",
            "| 模块 | 子规格 |", "| --- | --- |", *index_rows, "",
        ])
        for m in modules:
            mod_reqs = [r for r in requirements if (r.get("moduleName") or modules[0]) == m] or requirements
            docs[f"specs/{m}.md"] = "\n\n".join([
                _frontmatter({"id": f"{change_id}-spec-{m}", "project": project,
                              "description": f"{title} · {m} 模块规格", "type": "spec",
                              "version": "1.0.0", "status": "approved",
                              "depends_on": ["prd@1.0.0"], "updated_at": now}),
                f"# Delta Spec（{m}）", "", spec_body(mod_reqs), "",
            ])
    else:
        docs["spec.md"] = "\n\n".join([
            _frontmatter({"id": f"{change_id}-spec", "project": project,
                          "description": f"{title} 规格", "type": "spec",
                          "version": "1.0.0", "status": "approved",
                          "depends_on": ["prd@1.0.0"], "updated_at": now}),
            f"# Delta Spec：{title}", "", spec_body(requirements), "",
        ])

    # ---- design.md（技术文档）----
    touched = grounding["probes"]["structure"]["sourceRoots"] or ["."]
    docs["design.md"] = "\n\n".join([
        _frontmatter({"id": f"{change_id}-design", "project": project,
                      "description": f"{title} 技术设计", "type": "design",
                      "version": "1.0.0", "status": "approved",
                      "depends_on": ["prd@1.0.0"], "updated_at": now}),
        f"# 技术设计：{title}", "",
        "## 架构与模块划分", "",
        f"- 技术栈：{grounding['probes']['stackAndScripts']['ecosystem']}",
        f"- 涉及源码根：{'、'.join(touched)}",
        f"- 分层：入口层（参数校验与分发）/ 业务层（领域逻辑）/ 存储层（持久化与事务）",
        "",
        "## 接口契约", "",
        "| 接口 | 方法 | 输入 | 输出 | 失败码 |", "| --- | --- | --- | --- | --- |",
        *(f"| /api/{r['reqId'].lower()} | POST | 业务载荷 | 结果 + 状态 | 400/409/500 |"
          for r in requirements),
        "",
        "## 数据模型", "",
        f"- 主实体：{requirements[0]['title'] if requirements else '业务对象'}",
        "- 关键字段：id、状态、created_at、updated_at",
        "- 事务边界：单需求内原子提交，跨需求通过状态机串联",
        "",
        "## 并发与迁移", "",
        "- 并发：写操作加版本号乐观锁，冲突返回 409 并提示重试",
        "- 迁移：新增字段一律可空并提供回填脚本，禁止破坏性删除",
        "",
        "## 被否决的备选方案", "",
        "- 备选 A：单文件直写全部逻辑 —— 否决，原因：可测性与并发控制不可控",
        "- 备选 B：引入消息队列异步化 —— 否决，原因：本次影响面未达到需要异步化的规模",
        "",
        "## 安全与审计", "",
        "- 鉴权：统一在入口层校验身份与角色，越权访问 100% 拦截",
        "- 审计：关键写操作记录操作人、时间与前后值，日志保留 ≥ 180 天",
        "",
        "## 风险与回滚", "",
        "- 回滚：按阶段灰度，异常时回退到上一稳定版本，回滚目标 ≤ 30 分钟",
        *(f"- 探底风险：{r}" for r in grounding["risks"]),
        "",
    ])

    # ---- tasks.md（一行一任务 + 隐藏元数据，直驱多波次 DAG）----
    task_lines: List[str] = []
    prev = "-"
    for i, r in enumerate(requirements, start=1):
        tid = f"T{i:02d}"
        scope = (r.get("moduleName") or (modules[0] if modules else "src")) + "/"
        task_lines.append(
            f"- [ ] **{tid}** 实现 {r['reqId']} {r['title'][:20]} "
            f"<!-- id:{tid} parent:- deps:{prev} owner:{r['owner']} scope:{scope} req:{r['reqId']} cp:cp-{tid} -->")
        task_lines.append(
            f"  - [ ] **{tid}.1** 运行 {r['reqId']} 真实环境验收 "
            f"<!-- id:{tid}.1 parent:{tid} deps:- owner:qa scope:tests/ req:{r['reqId']} cp:cp-{tid}-1 -->")
        prev = tid
    docs["tasks.md"] = "\n\n".join([
        _frontmatter({"id": f"{change_id}-tasks", "project": project,
                      "description": f"{title} 任务拆解", "type": "tasks",
                      "version": "1.0.0", "status": "approved",
                      "depends_on": ["spec@1.0.0"], "updated_at": now}),
        f"# 任务拆解：{title}", "",
        "<!-- stage: S1 | name: 工程实现与真实验收 | gate: consistency-and-e2e -->",
        *task_lines, "",
    ])

    # ---- test.md（真实验收，拒绝仅代码审查）----
    docs["test.md"] = "\n\n".join([
        _frontmatter({"id": f"{change_id}-test", "project": project,
                      "description": f"{title} 验收计划", "type": "test",
                      "version": "1.0.0", "status": "approved",
                      "depends_on": ["spec@1.0.0"], "updated_at": now}),
        f"# 真实验收计划：{title}", "",
        "## 运行环境", "",
        "- 启动真实本地运行时（沙箱数据库 + 本地 HTTP 服务）",
        "- 命令：`python main.py`，验收脚本以退出码 0 判定通过",
        "",
        "## 端到端黑盒验收矩阵", "",
        "| REQ | 可执行验收检查 | 客观证据 |", "| --- | --- | --- |",
        *(f"| {r['reqId']} | {r['verificationCheck']} | 退出码 0 + 运行日志 + 状态记录 |"
          for r in requirements),
        "",
    ])

    # ---- evidence.md ----
    docs["evidence.md"] = "\n\n".join([
        _frontmatter({"id": f"{change_id}-evidence", "project": project,
                      "description": f"{title} 探底与评审证据", "type": "evidence",
                      "version": "1.0.0", "status": "approved",
                      "depends_on": ["test@1.0.0"], "updated_at": now}),
        f"# 证据留存：{title}", "",
        "## 代码探底证据", "",
        "| 编号 | 类别 | 路径 | 摘要 |", "| --- | --- | --- | --- |",
        *(f"| {e['id']} | {e['category']} | `{e['path']}` | {e['summary']} |"
          for e in grounding["evidenceItems"]),
        "",
        "## 评审收敛", "",
        f"- 收敛方式：{consensus['method']}",
        f"- 分歧总数：{consensus['disagreements_total']}，"
        f"闭环 {consensus['disagreements_resolved']}，裁决 {consensus['disagreements_adjudicated']}",
        f"- 结论：{consensus['statement']}",
        "",
    ])
    return docs


# =====================================================================
# 5) Gate：一致性门禁
# =====================================================================
def _req_ids(text: str) -> List[str]:
    return sorted(set(re.findall(r"REQ-[A-Z0-9_-]+", text or "")))


def parse_task_meta(md: str) -> Dict[str, Any]:
    """解析 tasks.md 中的隐藏 HTML 元数据，校验重名 / 缺依赖 / 环。"""
    tasks: Dict[str, Dict[str, str]] = {}
    errors: List[str] = []
    for m in re.finditer(r"<!--\s*id:([^\s>]+)\s+parent:([^\s>]+)\s+deps:([^\s>]+)"
                         r"\s+owner:([^\s>]+)\s+scope:([^\s>]+)\s+req:([^\s>]+)", md):
        tid, parent, deps, owner, scope, req = m.groups()
        if tid in tasks:
            errors.append(f"任务 ID 重复：{tid}")
            continue
        tasks[tid] = {"parent": parent, "deps": deps, "owner": owner,
                      "scope": scope, "req": req}
    for tid, meta in tasks.items():
        for dep in [d for d in meta["deps"].split(",") if d not in ("-", "")]:
            if dep not in tasks:
                errors.append(f"{tid} 依赖的任务不存在：{dep}")
        if meta["parent"] not in ("-", "") and meta["parent"] not in tasks:
            errors.append(f"{tid} 的父任务不存在：{meta['parent']}")
    # 环检测
    state: Dict[str, int] = {}

    def dfs(node: str) -> bool:
        if state.get(node) == 1:
            return True
        if state.get(node) == 2:
            return False
        state[node] = 1
        for dep in [d for d in tasks.get(node, {}).get("deps", "").split(",") if d not in ("-", "")]:
            if dep in tasks and dfs(dep):
                return True
        state[node] = 2
        return False

    for tid in tasks:
        if dfs(tid):
            errors.append(f"任务依赖存在环：{tid}")
            break
    return {"ok": not errors, "errors": errors, "tasks": tasks}


def run_consistency_gate(docs: Dict[str, str]) -> Dict[str, Any]:
    """版本血缘 / REQ 追溯 / 任务 DAG / 真实验收守卫 / 文档臃肿。

    意见分级（与评审规范一致）：``issues`` 为 blocking，未清零则不放行；
    ``warnings`` 为 advisory（如"建议拆分文档"），只提示不阻断，避免把
    "建议"当"硬伤"导致门禁 FAIL、冻结永远做不了。
    """
    issues: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    parsed = {}
    for name, md in docs.items():
        fm = extract_frontmatter(md) or {}
        parsed[name] = {"fm": fm, "body": fm.get("body", md),
                        "type": fm.get("type") or name.split(".")[0]}

    # 1) 版本血缘
    version_by_key: Dict[str, str] = {}
    for name, p in parsed.items():
        ver = str(p["fm"].get("version") or "")
        if ver:
            version_by_key[name.lower()] = ver
            version_by_key[name.split("/")[-1].replace(".md", "").lower()] = ver
            version_by_key.setdefault(str(p["type"]).lower(), ver)
    for name, p in parsed.items():
        for dep in p["fm"].get("depends_on") or []:
            ref, _, want = str(dep).partition("@")
            got = version_by_key.get(ref.lower())
            if got is None:
                issues.append({"code": "MISSING_DEPENDENCY", "file": name,
                               "message": f"依赖的上游文档不存在：{ref}"})
            elif want and want != got:
                issues.append({"code": "STALE_DEPENDENCY", "file": name,
                               "message": f"{name} 依赖 {ref}@{want}，上游已是 v{got}"})

    # 2) REQ 可追溯
    spec_text = "\n".join(p["body"] for n, p in parsed.items()
                          if p["type"] == "spec" or n.startswith("specs/"))
    task_text = "\n".join(p["body"] for n, p in parsed.items() if p["type"] == "tasks")
    test_text = "\n".join(p["body"] for n, p in parsed.items() if p["type"] == "test")
    reqs = _req_ids(spec_text)
    covered_tasks = [r for r in reqs if r in task_text]
    covered_tests = [r for r in reqs if r in test_text]
    for r in reqs:
        if r not in covered_tasks:
            issues.append({"code": "UNTRACED_REQUIREMENT", "file": "tasks.md",
                           "message": f"{r} 未被任何任务引用"})
        if r not in covered_tests:
            issues.append({"code": "UNTESTED_REQUIREMENT", "file": "test.md",
                           "message": f"{r} 没有真实验收用例"})

    # 3) 任务 DAG
    if "tasks.md" in docs:
        graph = parse_task_meta(docs["tasks.md"])
        for err in graph["errors"]:
            issues.append({"code": "TASK_GRAPH_ERROR", "file": "tasks.md", "message": err})

    # 4) 真实验收守卫
    if "test.md" in docs:
        body = docs["test.md"]
        has_env = bool(re.search(r"(环境|部署|runtime|setup|命令)", body, re.I))
        has_exec = bool(re.search(r"(```|命令|curl|http|exit\s*0|e2e|黑盒|退出码)", body, re.I))
        if not (has_env and has_exec):
            issues.append({"code": "WEAK_TEST_ENV", "file": "test.md",
                           "message": "test.md 缺少真实运行环境或可执行验收命令"})

    # 5) 文档臃肿（单文件超过 160 行）：advisory，不阻断放行
    for name, md in docs.items():
        if len(md.splitlines()) > 160 and name in ("prd.md", "spec.md", "tasks.md"):
            warnings.append({"code": "BLOATED_DOC", "file": name,
                             "message": f"{name} 超过 160 行，建议拆分为模块子文档"})

    ok = not issues
    return {
        "ok": ok, "issues": issues, "warnings": warnings, "docCount": len(docs),
        "summary": (f"一致性门禁 PASS（{len(docs)} 份文档，{len(reqs)} 条 REQ 全链路追溯"
                    f"{'；另有 ' + str(len(warnings)) + ' 条建议项' if warnings else ''}）"
                    if ok else
                    f"一致性门禁未通过（{len(issues)} 个阻断问题）"),
        "traceability": {"reqIds": reqs, "coveredInTasks": covered_tasks,
                         "coveredInTests": covered_tests},
    }


# =====================================================================
# 6) Freeze：SHA-256 冻结指纹
# =====================================================================
def freeze_manifest(docs: Dict[str, str]) -> Dict[str, Any]:
    files = []
    for name in sorted(docs):
        data = docs[name].encode("utf-8")
        files.append({"relPath": name,
                      "sha256": hashlib.sha256(data).hexdigest(),
                      "bytes": len(data)})
    return {"frozenAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "files": files, "digestCount": len(files)}


# =====================================================================
# 对外主入口（分阶段：讨论 / 技术文档 / 增量复审 可各自独立调用）
# =====================================================================
def _resolve_modules(grounding: Dict[str, Any],
                     modules: Optional[List[str]]) -> List[str]:
    """显式模块优先，否则取探底到的首个源码根，最后退化为空。"""
    explicit = [m for m in (modules or []) if m]
    if explicit:
        return explicit
    roots = (grounding.get("probes", {}).get("structure", {}).get("sourceRoots") or [])
    return [roots[0]] if roots else []


def _build_requirements(points: List[str],
                        modules: List[str]) -> List[Dict[str, Any]]:
    """把功能点展开为评审与文档使用的需求条目（REQ-xx）。"""
    requirements: List[Dict[str, Any]] = []
    for i, p in enumerate(points, start=1):
        raw_p = str(p or "").strip()
        # 若用户已给出「模块名：详细需求描述」，以用户原文为主，不让 POINT_HINTS 模板覆盖真实规则
        m = re.match(r"^([^：:]{2,32})[：:]\s*(.{6,})$", raw_p)
        if m:
            title_part, user_desc = m.group(1).strip(), m.group(2).strip()
            h = {
                "actors": "系统用户、管理员",
                "inputs": "按功能需求提交对应业务参数",
                "flow": "参数校验 → 业务规则判定 → 数据落库与联动 → 返回可核验结果",
                "rule": user_desc,
                "ac": user_desc,
            }
            acs = [s.strip() for s in re.split(r"[；;。]", user_desc) if s.strip()][:6]
            detail = (
                f"「{title_part}」：{user_desc}。"
                f"WHEN 用户提交合法请求 SHALL 严格按上述业务规则执行并返回可核验结果；"
                f"GIVEN 输入非法或违反规则 WHEN 提交 THEN 明确拒绝（HTTP 4xx）并给出中文错误提示。"
            )
            req_title = title_part
        else:
            req_title = raw_p
            h = _hint_of(raw_p)
            acs = [a for a in h["ac"].split("；") if a.strip()]
            detail = (
                f"为{h['actors']}提供「{raw_p}」。输入：{h['inputs']}；流程：{h['flow']}；"
                f"规则：{h['rule']}。WHEN 用户提交请求 SHALL 返回可核验结果；"
                f"GIVEN 输入非法 WHEN 提交 THEN 明确拒绝并提示。异常/超时 SHALL 回滚并给出兜底提示。"
            )
        requirements.append({
            "reqId": f"REQ-{i:02d}", "title": req_title, "deltaKind": "ADDED", "detail": detail,
            "owner": "coding",
            "verificationCheck": f"启动真实运行时执行「{req_title}」端到端用例，退出码 0 且留存日志",
            "moduleName": modules[i - 1] if i - 1 < len(modules) else (modules[0] if modules else None),
            "hint": h, "acceptance": acs,
        })
    return requirements


def requirements_from_srs(srs_doc: str,
                          modules: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """从人工确认后的 SRS 反解析出需求条目（FR-xxx → REQ-xx，保持前后一致）。

    这样用户在 Step 3 手改的需求与验收标准，会真实反映到后续技术文档与门禁。
    """
    modules = [m for m in (modules or []) if m]
    parsed: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in (srs_doc or "").replace("\r\n", "\n").splitlines():
        hm = re.match(r"^###\s*(FR-\d+)\s+(.+?)\s*$", line)
        if hm:
            if cur:
                parsed.append(cur)
            cur = {"clauseId": hm.group(1), "title": hm.group(2).strip(),
                   "detail": "", "acceptance": []}
            continue
        if cur is None:
            continue
        if line.startswith("## "):
            parsed.append(cur)
            cur = None
            continue
        md = re.match(r"^-\s*功能描述[:：]\s*(.+)$", line)
        if md:
            cur["detail"] = md.group(1).strip()
            continue
        ma = re.match(r"^\s*-\s*AC-[\d-]+\s+(.+)$", line)
        if ma:
            cur["acceptance"].append(ma.group(1).strip())
            continue
        # 兜底同 parse_srs_clauses：无「功能描述：」前缀时，首个普通 - 行作为描述
        if not cur["detail"] and re.match(r"^-\s+(?!AC-)\S", line):
            text = line[1:].strip()
            if not re.match(r"^(输入|输出|处理流程|业务规则|异常与边界|验收标准)[:：]", text):
                cur["detail"] = text
    if cur:
        parsed.append(cur)

    out: List[Dict[str, Any]] = []
    for i, r in enumerate(parsed, start=1):
        h = _hint_of(r["title"])
        detail = r["detail"] or (
            f"为{h['actors']}提供「{r['title']}」。输入：{h['inputs']}；流程：{h['flow']}；"
            f"规则：{h['rule']}。WHEN 用户提交请求 SHALL 返回可核验结果。"
        )
        acs = r["acceptance"] or [a for a in h["ac"].split("；") if a.strip()]
        clause_id = r.get("clauseId") or f"FR-{i:03d}"
        out.append({
            "clauseId": clause_id,
            "reqId": _req_id_of(clause_id, i),
            "title": r["title"], "deltaKind": "ADDED",
            "detail": detail, "owner": "coding",
            "verificationCheck": f"启动真实运行时执行「{r['title']}」端到端用例，退出码 0 且留存日志",
            "moduleName": modules[i - 1] if i - 1 < len(modules) else (modules[0] if modules else None),
            "hint": h, "acceptance": acs,
        })
    return out


def _req_id_of(clause_id: str, fallback_index: int) -> str:
    """REQ ID 由稳定 clauseId 派生（不按顺序重编号），插入/删除条款不会整体漂移。"""
    m = re.search(r"(\d+)", str(clause_id or ""))
    if m:
        return f"REQ-{int(m.group(1)):03d}"
    return f"REQ-{fallback_index:03d}"


def _resolve_llm(use_llm: Optional[bool] = None) -> Any:
    """按配置解析可用的真实模型实例；无 key / 显式关闭 / 异常时返回 None。"""
    if use_llm is None:
        try:
            import config as _cfg
            use_llm = bool(_cfg.real_enabled())
        except Exception:                        # noqa: BLE001
            use_llm = False
    if use_llm and get_llm is not None:
        try:
            return get_llm()
        except Exception:                        # noqa: BLE001
            return None
    return None


def run_discussion(*, points: List[str], title: str = "新项目",
                   scale: str = "standard", workspace: Optional[str] = None,
                   modules: Optional[List[str]] = None,
                   level_hint: Optional[str] = None,
                   max_rounds: Optional[int] = None,
                   force_adjudication: bool = False,
                   use_llm: Optional[bool] = None) -> Dict[str, Any]:
    """阶段一~三：代码探底 → 影响面分流 → 多 Agent 多轮评审（不生成技术文档）。"""
    points = [str(p).strip() for p in (points or []) if str(p).strip()]
    limit = SCALE_LIMIT.get(scale, 7)
    deferred = points[limit:]
    points = points[:limit]

    # 1) Ground（只读探针 0 token）+ 真实模型把通用风险改写为本次需求的具体风险
    grounding = run_codebase_grounding(workspace)
    llm = _resolve_llm(use_llm)
    grounding = _enrich_grounding_risks(grounding, points, llm)

    # 2) Triage
    modules = _resolve_modules(grounding, modules)
    triage = triage_blast_radius(points, modules, level_hint)

    # 需求条目
    requirements = _build_requirements(points, modules)

    # 3) Review
    review = run_review_loop(requirements=requirements, triage=triage,
                             grounding=grounding, llm=llm,
                             max_rounds=max_rounds,
                             force_adjudication=force_adjudication)

    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:20] or "spec"
    change_id = "chg-" + time.strftime("%Y%m%d-%H%M%S") + "-" + slug
    now = time.strftime("%Y-%m-%dT%H:%M:%S")

    return {
        "changeId": change_id,
        "title": title,
        "points": points,
        "deferred": deferred,
        "grounding": grounding,
        "triage": triage,
        "modules": modules,
        "participants": review["participants"],
        "rounds": review["rounds"],
        "transcript": review["transcript"],
        "findings": review["findings"],
        "consensus": review["consensus"],
        "requirements": review["requirements"],
        "awaitingHuman": review["awaitingHuman"],
        "templateId": TEMPLATE_ID,
        "generatedAt": now,
    }


def _enrich_grounding_risks(grounding: Dict[str, Any], points: List[str],
                            llm: Any) -> Dict[str, Any]:
    """用真实模型把只读探针的通用风险改写为针对本次需求的具体风险。

    探针 risks 是确定性证据（如「缺少基线文档」这类模板话），与本次功能点无关；
    真模型可用时改为基于探底证据与功能点给出可核验的具体风险，并保留
    baselineRisks / riskSource 便于审计追溯。模型不可用或失败时原样返回，不造假。
    """
    if llm is None or not grounding:
        return grounding
    ev_lines = "\n".join(
        "- %s [%s] %s：%s" % (e.get("id", ""), e.get("category", ""),
                              e.get("path", ""), str(e.get("summary", ""))[:140])
        for e in (grounding.get("evidenceItems") or [])[:8])
    req_lines = "\n".join("- " + str(p).strip() for p in (points or [])[:8])
    prompt = (
        "你是资深软件工程师，基于代码只读探底证据与本次功能点，"
        "列出进入实现前需要重点管控的具体风险（中文，2~4 条）。\n"
        f"功能点：\n{req_lines or '（未给出）'}\n\n"
        f"探底证据：\n{ev_lines or '（无证据）'}\n\n"
        "要求：每条风险必须紧扣上述功能点或证据（如接口契约、权限鉴权、"
        "数据一致性、并发、异常分支、验收边界），**必须同时给出**："
        "风险描述、影响范围、怎么补（具体规避/修复动作，要指明算法/锁/校验/接口/配置项）、"
        "可核验的验收动作（可执行测试或检查命令）；"
        "不得虚构不存在的技术栈、接口或依赖，不确定的写「待确认」；"
        "不要输出「缺少基线文档」这类与需求无关的通用模板话，也不要只说风险不给补齐方案。\n"
        "只输出如下 JSON，不要解释文字、不要代码围栏：\n"
        '{"risks":[{"risk":"...","impact":"...","mitigation":"...","verification":"..."}]}'
    )
    try:
        raw = llm.generate_text(
            prompt,
            system="你是严谨的风险评估者，只依据给定证据与需求给风险，只输出 JSON。",
            max_tokens=1100) or ""
        obj = _extract_json_obj(raw)
        raw_risks = (obj or {}).get("risks") or []
        if isinstance(raw_risks, dict):
            raw_risks = list(raw_risks.values())
        details: List[Dict[str, str]] = []
        risks: List[str] = []
        for x in raw_risks[:4]:
            if isinstance(x, str):
                text = str(x).strip()
                if not text:
                    continue
                risks.append(text.lstrip("-*• "))
                details.append({"risk": text.lstrip("-*• "), "impact": "",
                                "mitigation": "", "verification": ""})
            elif isinstance(x, dict):
                risk = str(x.get("risk") or x.get("title") or "").strip()
                if not risk:
                    continue
                impact = str(x.get("impact") or "").strip()
                mitigation = str(x.get("mitigation") or x.get("fix") or "").strip()
                verification = str(x.get("verification") or x.get("verify") or "").strip()
                details.append({"risk": risk, "impact": impact,
                                "mitigation": mitigation, "verification": verification})
                risks.append("- 风险：%s，影响：%s，怎么补：%s，可核验：%s" % (
                    risk, impact or "待确认", mitigation or "待补齐", verification or "待补齐"))
        if not risks:
            return grounding
        out = dict(grounding)
        out["baselineRisks"] = list(grounding.get("risks") or [])
        out["risks"] = risks
        out["riskDetails"] = details
        out["riskSource"] = "llm"
        return out
    except Exception:                            # noqa: BLE001
        return grounding


def _enrich_proposal_doc(md: str, *, llm: Any, title: str,
                         requirements: List[Dict[str, Any]],
                         grounding: Dict[str, Any]) -> str:
    """用真实模型重写 proposal.md 的「关键前提」与「风险」，保留 frontmatter 与门禁结构。

    默认模板里的 [user_fact]/[code_fact]/[assumption] 与「缺少基线文档」是写死的，
    与本次需求无关；真模型可用时改为针对本次需求与代码探底证据生成，避免套模板感。
    """
    if llm is None:
        return md
    m = re.match(r"^(---\r?\n[\s\S]*?\r?\n---\r?\n?)([\s\S]*)$", md or "")
    if not m:
        return md
    head, body = m.group(1), m.group(2)
    req_lines = "\n".join("- %s：%s" % (r.get("reqId", ""), str(r.get("detail", ""))[:160])
                          for r in requirements[:8])
    ev_lines = "\n".join("- %s [%s] %s：%s" % (
        e.get("id", ""), e.get("category", ""), e.get("path", ""),
        str(e.get("summary", ""))[:140]) for e in (grounding or {}).get("evidenceItems", [])[:6])
    prompt = (
        f"为项目「{title}」的变更提案写两节内容：关键前提、风险（中文）。\n"
        f"本次功能需求：\n{req_lines or '（未给出）'}\n\n"
        f"代码只读探底证据：\n{ev_lines or '（无证据）'}\n\n"
        "要求：\n"
        "1) 关键前提以 Markdown 无序列表给出，每条必须带三类前缀之一："
        "[user_fact] 来自用户明确需求、[code_fact: 路径] 来自探底证据、[assumption] 合理假设；"
        "内容与本次需求直接相关，不要说「由只读探针采集，耗时 Nms」这类套话。\n"
        "2) 风险以 Markdown 无序列表给出，必须是针对本次功能落地的具体风险"
        "（如接口契约、数据迁移、权限、并发、验收边界），不要用「缺少基线文档」这类通用话。\n"
        "3) 只输出如下 JSON，不要解释文字、不要代码围栏：\n"
        '{"premises":["- [user_fact] ...","- [code_fact: path] ...","- [assumption] ..."],'
        '"risks":["- ...","- ..."]}'
    )
    try:
        raw = llm.generate_text(
            prompt,
            system="你是资深软件工程师，写变更提案的前提与风险，紧扣给定需求与证据，禁止套模板。只输出 JSON。",
            max_tokens=1100) or ""
        obj = _extract_json_obj(raw)
        if not obj:
            return md
        prem = [str(x).strip() for x in (obj.get("premises") or []) if str(x).strip()]
        risks = [str(x).strip() for x in (obj.get("risks") or []) if str(x).strip()]
        # 门禁要求 proposal 至少含一个合法标注；模型漏标则补一条真实事实
        if prem and not re.search(r"\[(user_fact|code_fact(?::[^\]]+)?|assumption)\]", "\n".join(prem)):
            prem.insert(0, "- [user_fact] 用户提出 %d 条功能需求：%s" % (len(requirements), title))
        if not prem or not risks:
            return md
        new_body = body
        p1 = r"(## 关键前提\s*\n)([\s\S]*?)(?=\n## |\Z)"
        p2 = r"(## 风险\s*\n)([\s\S]*?)(?=\n## |\Z)"
        if re.search(p1, new_body):
            new_body = re.sub(p1, lambda mm: mm.group(1) + "\n" + "\n".join(prem) + "\n\n",
                              new_body, count=1)
        if re.search(p2, new_body):
            new_body = re.sub(p2, lambda mm: mm.group(1) + "\n" + "\n".join(risks) + "\n\n",
                              new_body, count=1)
        return head + new_body
    except Exception:                            # noqa: BLE001
        return md


def _extract_json_obj(text: str) -> Optional[Dict[str, Any]]:
    """从可能带代码围栏的模型输出里抽取第一个 JSON 对象。"""
    if not text:
        return None
    s = re.sub(r"^```(?:json)?\s*", "", str(text).strip())
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        obj = json.loads(s[a:b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _enrich_design_doc(md: str, *, llm: Any, title: str,
                       requirements: List[Dict[str, Any]]) -> str:
    """用真实模型重写 design.md 的「架构与模块划分」正文，保留 frontmatter 与门禁结构。"""
    if llm is None:
        return md
    m = re.match(r"^(---\r?\n[\s\S]*?\r?\n---\r?\n?)([\s\S]*)$", md or "")
    if not m:
        return md
    head, body = m.group(1), m.group(2)
    req_lines = "\n".join("- %s：%s" % (r.get("reqId", ""), r.get("detail", "")[:160])
                          for r in requirements[:8])
    prompt = (
        f"为项目「{title}」撰写技术设计的「架构与模块划分」章节正文（中文）。\n"
        f"功能需求：\n{req_lines}\n\n"
        "要求：给出具体的分层（入口/业务/存储）、每个功能落在哪个模块、模块间依赖与数据流向、"
        "关键接口约定；用 Markdown 无序列表与短段落，4-12 行，只输出章节正文，"
        "不要重复标题、不要 frontmatter、不要代码围栏。"
    )
    try:
        out = llm.generate_text(prompt, system="你是资深软件架构师，输出精炼的架构设计正文。",
                                max_tokens=900) or ""
        out = out.strip()
        if len(out) < 40:
            return md
        # 只替换「## 架构与模块划分」到下一个「## 」之间的正文
        pattern = r"(## 架构与模块划分\s*\n)([\s\S]*?)(?=\n## |\Z)"
        if re.search(pattern, body):
            new_body = re.sub(pattern, lambda mm: mm.group(1) + "\n" + out + "\n\n",
                              body, count=1)
            return head + new_body
    except Exception:                            # noqa: BLE001
        pass
    return md


def generate_tech_docs(*, change_id: str, title: str,
                       requirements: List[Dict[str, Any]],
                       grounding: Dict[str, Any], triage: Dict[str, Any],
                       consensus: Dict[str, Any], modules: Optional[List[str]],
                       non_goals: Optional[List[str]] = None,
                       constraints: Optional[List[str]] = None,
                       awaiting_human: bool = False,
                       llm: Any = None) -> Dict[str, Any]:
    """阶段四~六：生成技术文档 → 写入门禁 → 一致性门禁 → SHA-256 冻结。"""
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    modules = [m for m in (modules or []) if m]
    docs = build_change_package(
        change_id=change_id, title=title, requirements=requirements,
        grounding=grounding, triage=triage, consensus=consensus, modules=modules,
        non_goals=non_goals or
        ["不做超出本次范围的无关重构", "不以静态代码审查代替真实验收"],
        constraints=constraints, now=now)
    # 真实模型可用时，用 LLM 重写技术设计的核心正文（保留 frontmatter/门禁结构）
    if llm is not None and "design.md" in docs:
        docs["design.md"] = _enrich_design_doc(
            docs["design.md"], llm=llm, title=title, requirements=requirements)
    # 真实模型可用时，用 LLM 重写 proposal 的关键前提与风险（原来是硬编码模板）
    if llm is not None and "proposal.md" in docs:
        docs["proposal.md"] = _enrich_proposal_doc(
            docs["proposal.md"], llm=llm, title=title,
            requirements=requirements, grounding=grounding)

    # 只保留该档位要求的文档
    required = set(triage.get("requiredDocs") or [])
    if required:
        docs = {name: md for name, md in docs.items()
                if name.split(".")[0] in required or name.startswith("specs/")}

    # 写入门禁
    write_checks = []
    for name, md in docs.items():
        expected = "spec" if name.startswith("specs/") else name.split(".")[0]
        result = validate_doc(md, expected)
        write_checks.append({"file": name, "ok": result["ok"], "errors": result["errors"]})
    write_ok = all(c["ok"] for c in write_checks)

    # 一致性门禁
    consistency = run_consistency_gate(docs)

    # 冻结（写入、一致性与人工签批都通过才冻结）
    frozen = write_ok and consistency["ok"] and not awaiting_human
    manifest = freeze_manifest(docs) if frozen else None

    return {
        "docs": docs, "writeChecks": write_checks, "writeOk": write_ok,
        "consistency": consistency, "frozen": frozen, "manifest": manifest,
        "generatedAt": now,
    }


# =====================================================================
# 人工修订 → 多 Agent 重新评审（Amendment Loop）
# =====================================================================
GAP_LABELS = {
    "no_ears": "缺 EARS 规范句（WHEN ... SHALL）",
    "no_quantified": "缺可量化验收阈值",
    "no_acceptance": "缺验收标准",
    "no_exception": "缺异常 / 边界分支",
    "too_brief": "描述过短，信息不完整",
    "new_clause": "人工新增条款",
    "deletion": "人工删除条款（需确认）",
    "rewrite": "人工改写条款",
}

_EXCEPTION_RE = re.compile(
    r"(异常|边界|超时|并发|重复提交|失败|非法|为空|回滚|降级|exception|timeout|invalid|rollback)",
    re.I)


def parse_srs_clauses(srs_doc: str) -> List[Dict[str, Any]]:
    """按稳定 clauseId（FR-xxx）解析 SRS 第 2 节，供人工修订做条款级 Diff。"""
    clauses: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in (srs_doc or "").replace("\r\n", "\n").splitlines():
        hm = re.match(r"^###\s*(FR-\d+)\s+(.+?)\s*$", line)
        if hm:
            if cur:
                clauses.append(cur)
            cur = {"clauseId": hm.group(1), "title": hm.group(2).strip(),
                   "detail": "", "acceptance": [], "lines": [line]}
            continue
        if cur is None:
            continue
        if re.match(r"^##\s", line):
            clauses.append(cur)
            cur = None
            continue
        cur["lines"].append(line)
        md = re.match(r"^-\s*功能描述[:：]\s*(.+)$", line)
        if md:
            cur["detail"] = md.group(1).strip()
            continue
        ma = re.match(r"^\s*-\s*AC-[\d-]+\s+(.+)$", line)
        if ma:
            cur["acceptance"].append(ma.group(1).strip())
            continue
        # 兜底：用户删掉「功能描述：」前缀时，首个普通 - 行仍视为功能描述，
        # 避免前端结构化编辑写入的文本被静默丢弃
        if not cur["detail"] and re.match(r"^-\s+(?!AC-)\S", line):
            text = line[1:].strip()
            if not re.match(r"^(输入|输出|处理流程|业务规则|异常与边界|验收标准)[:：]", text):
                cur["detail"] = text
    if cur:
        clauses.append(cur)
    return clauses


def parse_srs_constraints(srs_doc: str) -> List[str]:
    """提取 SRS 第 3 节非功能需求（NFR），透传到技术文档的约束章节。"""
    out: List[str] = []
    in_nfr = False
    for line in (srs_doc or "").replace("\r\n", "\n").splitlines():
        if re.match(r"^##\s*3\.", line):
            in_nfr = True
            continue
        if in_nfr and re.match(r"^##\s", line):
            break
        if not in_nfr:
            continue
        m = re.match(r"^-\s*(NFR-\d+)\s*(.+)$", line)
        if m:
            out.append(f"{m.group(1)} {m.group(2).strip()}")
    return out


def srs_completeness(srs_doc: str) -> Dict[str, Any]:
    """冻结前服务端复核：每条 FR 必须有功能描述与至少 1 条验收标准。

    只拦结构性缺失（描述/验收为空），措辞级缺口（EARS/量化/异常分支）作为
    提示返回，由人工修订重评审环节负责补齐。
    """
    clauses = parse_srs_clauses(srs_doc)
    issues: List[Dict[str, Any]] = []
    advisories: List[Dict[str, Any]] = []
    for c in clauses:
        if not str(c.get("detail") or "").strip():
            issues.append({"clauseId": c["clauseId"], "title": c["title"],
                           "reason": "缺少功能描述"})
        elif not c.get("acceptance"):
            issues.append({"clauseId": c["clauseId"], "title": c["title"],
                           "reason": "缺少验收标准"})
        else:
            gaps = clause_gaps(c.get("detail", ""), c.get("acceptance", []))
            if gaps:
                advisories.append({"clauseId": c["clauseId"], "title": c["title"],
                                   "gaps": gaps, "gapLabels": _gap_labels(gaps)})
    return {"ok": bool(clauses) and not issues, "clauseCount": len(clauses),
            "issues": issues, "advisories": advisories}


def clause_gaps(text: str, acceptance: List[str]) -> List[str]:
    """一条需求还缺什么：EARS / 量化 / 验收 / 异常分支 / 信息量。"""
    detail = str(text or "")
    acs = list(acceptance or [])
    joined = detail + " " + " ".join(acs)
    gaps: List[str] = []
    if not acs:
        gaps.append("no_acceptance")
    if detail and not re.search(r"\b(WHEN|SHALL|MUST)\b", detail):
        gaps.append("no_ears")
    if not _quantified(joined):
        gaps.append("no_quantified")
    if not _EXCEPTION_RE.search(joined):
        gaps.append("no_exception")
    if len(detail.strip()) < 12:
        gaps.append("too_brief")
    return gaps


def _gap_labels(gaps: List[str]) -> List[str]:
    return [GAP_LABELS.get(g, g) for g in gaps]


def _mk_directive(idx: int, dtype: str, clause: Dict[str, Any],
                  gaps: List[str]) -> Dict[str, Any]:
    return {
        "id": f"AD-{idx:03d}", "type": dtype,
        "clauseId": clause.get("clauseId", ""),
        "title": clause.get("title", ""),
        "userText": clause.get("detail", ""),
        "userAcceptance": list(clause.get("acceptance") or []),
        "gaps": gaps, "gapLabels": _gap_labels(gaps),
        "status": "needs_human" if dtype in ("remove", "deletion") else "open",
    }


def build_amendment_directives(base_doc: str, edited_doc: str) -> Dict[str, Any]:
    """人工修订 → 结构化修订指令（AD）：新增 / 改写 / 删除 / 补全缺口。"""
    base = {c["clauseId"]: c for c in parse_srs_clauses(base_doc)}
    edited = parse_srs_clauses(edited_doc)
    directives: List[Dict[str, Any]] = []
    added: List[str] = []
    modified: List[str] = []
    removed: List[str] = []
    seen = set()

    for c in edited:
        cid = c["clauseId"]
        seen.add(cid)
        old = base.get(cid)
        if old is None:
            added.append(cid)
            directives.append(_mk_directive(len(directives) + 1, "add", c, ["new_clause"]))
            continue
        changed = (" ".join(old["lines"]) != " ".join(c["lines"]))
        gaps = clause_gaps(c.get("detail", ""), c.get("acceptance", []))
        if changed:
            modified.append(cid)
            dtype = "clarify" if old.get("title") == c.get("title") else "rewrite"
            directives.append(_mk_directive(
                len(directives) + 1, dtype, c, ["rewrite"] + gaps))
        elif gaps:
            # 未改动但本身不完整（例如上一版就写得含糊）也纳入补全
            modified.append(cid)
            directives.append(_mk_directive(len(directives) + 1, "clarify", c, gaps))

    for cid, old in base.items():
        if cid not in seen:
            removed.append(cid)
            directives.append(_mk_directive(len(directives) + 1, "remove", old, ["deletion"]))

    diff = {"added": added, "modified": modified, "removed": removed,
            "summary": f"新增 {len(added)} 条、修改 {len(modified)} 条、删除 {len(removed)} 条"}
    return {"directives": directives, "diff": diff}


def _expand_clause(clause: Dict[str, Any], directive: Dict[str, Any],
                   llm: Any = None) -> Dict[str, Any]:
    """PM Bot 补全：把人工那句可能不完整的话扩成完整需求条目。"""
    title = clause.get("title", "")
    hint = _hint_of(title)
    detail = str(clause.get("detail") or "").strip()
    acs = [a for a in (clause.get("acceptance") or []) if str(a).strip()]
    gaps = list(directive.get("gaps") or [])

    if not detail:
        detail = hint["flow"]
    if "too_brief" in gaps:
        detail = (detail.rstrip("。") + "。"
                  f"覆盖对象：{hint['actors']}；输入：{hint['inputs']}；"
                  f"处理：{hint['flow']}；规则：{hint['rule']}")

    # 真实模型可用时，让 PM 在不改变用户意图的前提下补全描述
    if llm is not None:
        try:
            prompt = ("你是需求主笔。下面是人工修订后的一条需求，信息可能不完整。"
                      "请保留用户原句表达的事实与业务意图，补全为完整需求描述："
                      "补充输入 / 输出 / 处理流程 / 业务规则 / 异常边界，"
                      "并包含 WHEN ... SHALL ... 规范句；不超过 220 字，只输出正文。\n"
                      f"标题：{title}\n用户原文：{detail}")
            out = llm.generate_text(prompt, system="你是严谨的需求主笔，只输出正文。") or ""
            if len(out.strip()) >= 40 and re.search(r"\b(WHEN|SHALL)\b", out, re.I):
                detail = out.strip()
        except Exception:                        # noqa: BLE001
            pass

    if not re.search(r"\b(WHEN|SHALL|MUST)\b", detail):
        detail = (detail.rstrip("。") + "。"
                  "WHEN 用户提交该功能的请求 SHALL 在可量化时限内返回可核验结果，"
                  "并在失败时给出明确错误码与可恢复指引。")

    if not acs:
        acs = [a for a in str(hint.get("ac", "")).split("；") if a.strip()]
    if not _quantified(detail + " " + " ".join(acs)):
        acs.append("核心接口 P95 响应 ≤ 500ms，错误率 < 0.1%，成功率 ≥ 99%")
    if not _EXCEPTION_RE.search(detail + " " + " ".join(acs)):
        acs.append("并发重复提交被幂等拦截；依赖超时 3 秒内返回明确错误并回滚已写入数据")

    return {"title": title, "detail": detail, "acceptance": acs, "hint": hint}


def run_amendment_loop(*, base_doc: str, edited_doc: str,
                       title: str = "新项目",
                       change_id: Optional[str] = None,
                       grounding: Optional[Dict[str, Any]] = None,
                       triage: Optional[Dict[str, Any]] = None,
                       modules: Optional[List[str]] = None,
                       max_rounds: Optional[int] = None,
                       force_adjudication: bool = False,
                       confirm_removals: bool = False,
                       workspace: Optional[str] = None,
                       use_llm: Optional[bool] = None) -> Dict[str, Any]:
    """人工修订后的完整重评审：条款 Diff → AD 指令 → PM 补全 → 多 Agent 多轮评审。

    与旧「单轮增量复审」的本质区别：这里**会重写需求文档**——人工输入只作为
    指令与事实种子，PM 负责补全，Architect / Critic / QA 重新评审，收敛后整篇
    重新渲染；未收敛（含未确认删除）则标记 awaiting_human，禁止冻结。
    """
    base_doc = base_doc or edited_doc
    title = title or "新项目"
    clauses = parse_srs_clauses(edited_doc)
    if not clauses:
        raise ValueError("修订稿中没有可识别的 FR 条款，无法重新评审")

    amendment = build_amendment_directives(base_doc, edited_doc)
    directives = amendment["directives"]
    directive_map = {d["clauseId"]: d for d in directives}

    # 1) 探底 / 分流
    if grounding is None:
        grounding = run_codebase_grounding(workspace)
    points = [c["title"] for c in clauses]
    modules = _resolve_modules(grounding, modules)
    if triage is None:
        triage = triage_blast_radius(points, modules)

    # 2) PM 补全：人工文本 → 完整需求条目（保留 clauseId，保证 REQ 稳定）
    llm = None
    if use_llm is None:
        try:
            import config as _cfg
            use_llm = bool(_cfg.real_enabled())
        except Exception:                        # noqa: BLE001
            use_llm = False
    if use_llm and get_llm is not None:
        try:
            llm = get_llm()
        except Exception:                        # noqa: BLE001
            llm = None

    requirements: List[Dict[str, Any]] = []
    for i, c in enumerate(clauses, start=1):
        d = directive_map.get(c["clauseId"]) or _mk_directive(i, "clarify", c, [])
        expanded = _expand_clause(c, d, llm=llm)
        requirements.append({
            "clauseId": c["clauseId"],
            "reqId": _req_id_of(c["clauseId"], i),
            "title": expanded["title"], "deltaKind": "ADDED",
            "detail": expanded["detail"], "owner": "coding",
            "verificationCheck": (f"启动真实运行时执行「{expanded['title']}」端到端用例，"
                                  "退出码 0 且留存日志"),
            "moduleName": modules[i - 1] if i - 1 < len(modules)
            else (modules[0] if modules else None),
            "hint": expanded["hint"], "acceptance": expanded["acceptance"],
            "origin": "user_fact+agent_expanded" if d.get("gaps") else "user_fact",
        })

    # 3) 多 Agent 多轮重新评审
    review = run_review_loop(
        requirements=requirements, triage=triage, grounding=grounding, llm=llm,
        max_rounds=max_rounds, force_adjudication=force_adjudication)
    requirements = review["requirements"]

    # 4) 覆盖判定：每条人工指令是否被真正补全 / 删除是否已确认
    coverage: List[Dict[str, Any]] = []
    for d in directives:
        if d["type"] == "remove":
            ok = bool(confirm_removals)
            coverage.append({
                "directive": d["id"], "clauseId": d["clauseId"], "ok": ok,
                "remainingGaps": [] if ok else ["deletion"],
                "reason": "已确认删除" if ok else "删除人工条款需显式确认",
            })
            continue
        req = next((r for r in requirements if r.get("clauseId") == d["clauseId"]), None)
        if req is None:
            coverage.append({"directive": d["id"], "clauseId": d["clauseId"],
                             "ok": False, "remainingGaps": ["missing"],
                             "reason": "重写稿缺少该条款"})
            continue
        gaps = clause_gaps(req.get("detail", ""), req.get("acceptance", []))
        coverage.append({
            "directive": d["id"], "clauseId": d["clauseId"],
            "ok": not gaps, "remainingGaps": gaps,
            "remainingLabels": _gap_labels(gaps),
            "reason": "已补全" if not gaps else "仍有缺口未补齐",
        })
        d["status"] = "resolved" if not gaps else "open"
        d["origin"] = req.get("origin", "")

    coverage_ok = all(c["ok"] for c in coverage) if coverage else True
    unanimous = bool(review["consensus"].get("unanimous"))
    converged = unanimous and coverage_ok

    consensus = dict(review["consensus"])
    consensus["unanimous"] = converged
    consensus["reached"] = True
    consensus["method"] = ("amendment_unanimous" if converged
                           else "amendment_awaiting_human")
    consensus["statement"] = (
        f"人工修订 {len(directives)} 条 → {len(review['rounds'])} 轮重评审 → "
        + ("全部补全并一致通过，已生成新版本" if converged
           else "仍有未补齐缺口或未确认删除，需人工确认后生效"))
    if not converged:
        consensus["undecided"] = [c["clauseId"] for c in coverage if not c["ok"]]
        consensus["ruling"] = "人工修订未收敛：补齐缺口或确认删除后再生成技术文档"

    # 5) 讨论轨迹：把「人工修订指令」作为第 0 轮发言，便于前端展示
    directive_lines = [f"- {d['id']} {d['type']} {d['clauseId']}「{d['title']}」"
                       + (f"（{ '、'.join(d['gapLabels']) }）" if d.get("gapLabels") else "")
                       for d in directives]
    transcript = [{
        "round": 0, "speaker": "human", "speaker_name": "人工修订",
        "stance": "directive", "stance_label": "修订指令", "item_id": "",
        "section": "directives",
        "content": "【人工修订指令】\n" + ("\n".join(directive_lines) or "（无实质改动）"),
    }] + list(review["transcript"])

    if not change_id:
        slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:20] or "spec"
        change_id = "chg-" + time.strftime("%Y%m%d-%H%M%S") + "-" + slug

    return {
        "changeId": change_id, "title": title,
        "points": points, "deferred": [],
        "grounding": grounding, "triage": triage, "modules": modules,
        "participants": review["participants"], "rounds": review["rounds"],
        "transcript": transcript, "findings": review["findings"],
        "consensus": consensus, "requirements": requirements,
        "awaitingHuman": not converged,
        "directives": directives, "coverage": coverage,
        "diff": amendment["diff"],
        "status": "converged" if converged else "awaiting_human",
        "amendRounds": len(review["rounds"]),
        "templateId": TEMPLATE_ID,
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def run_spec_pipeline(*, points: List[str], title: str = "新项目",
                      scale: str = "standard", workspace: Optional[str] = None,
                      modules: Optional[List[str]] = None,
                      level_hint: Optional[str] = None,
                      max_rounds: Optional[int] = None,
                      force_adjudication: bool = False,
                      runtime_env_setup: str = "",
                      non_goals: Optional[List[str]] = None,
                      use_llm: Optional[bool] = None) -> Dict[str, Any]:
    """完整流水线（向后兼容）：讨论 + 技术文档生成，一次跑完。"""
    pkg = run_discussion(
        points=points, title=title, scale=scale, workspace=workspace,
        modules=modules, level_hint=level_hint, max_rounds=max_rounds,
        force_adjudication=force_adjudication, use_llm=use_llm)
    tech = generate_tech_docs(
        change_id=pkg["changeId"], title=title, requirements=pkg["requirements"],
        grounding=pkg["grounding"], triage=pkg["triage"], consensus=pkg["consensus"],
        modules=pkg["modules"], non_goals=non_goals,
        awaiting_human=pkg["awaitingHuman"], llm=_resolve_llm(use_llm))
    pkg.update({
        "docs": tech["docs"], "writeChecks": tech["writeChecks"],
        "writeOk": tech["writeOk"], "consistency": tech["consistency"],
        "frozen": tech["frozen"], "manifest": tech["manifest"],
    })
    return pkg


def persist_package(store: Any, pkg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把变更包与门禁报告写进产物仓库（store 为 artifacts.ArtifactStore）。"""
    saved: List[Dict[str, Any]] = []
    if store is None:
        return saved
    base = f"changes/{pkg['changeId']}"
    for name, md in (pkg.get("docs") or {}).items():
        meta = store.save_rel(f"{base}/{name}", md)
        saved.append({"rel": meta.get("rel", ""), "ok": meta.get("ok", False)})
    saved.append({"rel": f"{base}/gate.json", "ok": True})
    meta = store.save_rel(f"{base}/gate.json", json.dumps({
        "writeChecks": pkg.get("writeChecks"), "writeOk": pkg.get("writeOk"),
        "consistency": pkg.get("consistency"), "frozen": pkg.get("frozen"),
        "manifest": pkg.get("manifest"), "triage": pkg.get("triage"),
    }, ensure_ascii=False, indent=2))
    saved[-1]["ok"] = meta.get("ok", False)
    return saved


if __name__ == "__main__":
    pkg = run_spec_pipeline(
        points=["用户登录与注册模块", "数据看板与图表展示", "消息通知中心", "权限与角色管理"],
        title="运营管理平台", workspace=os.path.dirname(os.path.abspath(__file__)),
        scale="standard")
    print("分流：", pkg["triage"]["level"], pkg["triage"]["reasons"])
    print("参与角色：", [p["botName"] for p in pkg["participants"]])
    print("轮次：", len(pkg["rounds"]), "意见：", len(pkg["findings"]))
    print("收敛：", pkg["consensus"]["method"], pkg["consensus"]["statement"])
    print("文档：", list(pkg["docs"]))
    print("写入门禁：", pkg["writeOk"], "一致性：", pkg["consistency"]["summary"])
    print("冻结：", bool(pkg["manifest"]))
