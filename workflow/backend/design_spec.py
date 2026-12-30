"""design_spec.py — 详细设计规格（DesignSpec）生成与任务规划

老师评审的核心意见：后续编排/编码的输入不能是聊天记录或一份泛泛的 SRS，
必须是一份**非常详细的设计规格**。本模块把 SRS 的功能点转成：

    DesignSpec = 项目目标 + 技术栈 + 实体 + API + 页面 + 文件计划 + 环境 + 测试计划

再由 ``workitems_from_spec()`` 生成可执行任务图。编码 Agent 不再只拿到任务名，
而是拿到「我要写哪个文件、暴露什么接口、依赖哪个实体、怎么验收」。

当前实现是规则版（不依赖大模型），面向「个人小助手」这一类应用：
随手记 / 分类 / 按月统计 / 提醒 / 导出 / 搜索。它保证课堂演示**可复现、可运行**；
接入真实模型后，可以只替换本模块的 build_spec，不影响后续执行链路。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# 功能识别
# ---------------------------------------------------------------------------
FEATURE_DEFS: List[Dict[str, Any]] = [
    {
        "key": "notes", "label": "随手记", "always": True,
        "keywords": ["记", "笔记", "备忘", "记录", "内容", "写"],
        "desc": "新增、编辑、删除、查看记录；记录包含正文、分类、时间",
    },
    {
        "key": "categories", "label": "分类", "always": False,
        "keywords": ["分类", "归类", "标签", "类别"],
        "desc": "给记录设置分类，按分类筛选，统计各分类数量",
    },
    {
        "key": "stats", "label": "按月统计", "always": False,
        "keywords": ["统计", "按月", "月度", "图表", "汇总", "分析", "看板"],
        "desc": "按月份统计总数、每日趋势、分类分布",
    },
    {
        "key": "reminders", "label": "到点提醒", "always": False,
        "keywords": ["提醒", "到点", "闹钟", "待办", "定时"],
        "desc": "设置提醒时间，查看待提醒/已完成列表，标记完成",
    },
    {
        "key": "export", "label": "导出备份", "always": False,
        "keywords": ["导出", "备份", "csv", "excel", "下载"],
        "desc": "把记录导出为 CSV 文件，便于备份和二次处理",
    },
    {
        "key": "search", "label": "搜索", "always": False,
        "keywords": ["搜索", "查找", "检索", "查询"],
        "desc": "按关键词搜索记录正文",
    },
]

FEATURE_BY_KEY = {f["key"]: f for f in FEATURE_DEFS}

#: 不支持的领域关键词：写进 spec 的 deferred，避免“假装实现了”
UNSUPPORTED_HINTS = [
    ("login", ["登录", "注册", "账号", "密码", "权限", "角色"]),
    ("payment", ["支付", "订单", "购买", "结算"]),
    ("realtime", ["实时", "聊天", "IM", "推送"]),
    ("ai", ["智能推荐", "大模型", "AI 生成", "语音识别"]),
]


def _text_of(point: Any) -> str:
    if isinstance(point, dict):
        return " ".join(str(point.get(k, "")) for k in ("name", "desc", "title"))
    return str(point or "")


def detect_features(points: List[Any]) -> List[Dict[str, Any]]:
    """从功能点里识别出要生成的功能；notes 永远保留。"""
    joined = " ".join(_text_of(p) for p in points)
    low = joined.lower()
    picked: List[Dict[str, Any]] = []
    used = set()
    for f in FEATURE_DEFS:
        if f.get("always") or any(str(k).lower() in low for k in f["keywords"]):
            if f["key"] not in used:
                picked.append(dict(f))
                used.add(f["key"])
    # 至少有一个可运行功能
    if "notes" not in used:
        picked.insert(0, dict(FEATURE_BY_KEY["notes"]))
    return picked


def deferred_features(points: List[Any]) -> List[Dict[str, str]]:
    joined = " ".join(_text_of(p) for p in points)
    out = []
    for key, kws in UNSUPPORTED_HINTS:
        if any(k in joined for k in kws):
            out.append({"key": key, "reason": f"当前 P0 版本未实现「{key}」相关能力，列入后续迭代"})
    return out


# ---------------------------------------------------------------------------
# DesignSpec 构造
# ---------------------------------------------------------------------------
def build_spec(title: str, points: List[Any],
               workitems: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """由 SRS 功能点生成一份结构化的设计规格。

    :param title: 项目名
    :param points: [{"id": "FR-001", "name": "...", "desc": "..."}] 或字符串列表
    :param workitems: 可选，原始工作项（用于保留 FR 映射）
    """
    norm_points: List[Dict[str, str]] = []
    for i, p in enumerate(points or [], start=1):
        if isinstance(p, dict):
            norm_points.append({
                "id": str(p.get("id") or f"FR-{i:03d}"),
                "name": str(p.get("name") or p.get("title") or f"功能点 {i}"),
                "desc": str(p.get("desc") or p.get("description") or ""),
            })
        else:
            norm_points.append({"id": f"FR-{i:03d}", "name": str(p), "desc": ""})
    features = detect_features(norm_points)
    keys = [f["key"] for f in features]

    entities: List[Dict[str, Any]] = [{
        "name": "Note", "table": "notes", "desc": "一条随手记",
        "fields": [
            {"name": "id", "type": "int", "pk": True},
            {"name": "content", "type": "str", "required": True},
            {"name": "category", "type": "str", "default": "未分类"},
            {"name": "created_at", "type": "datetime"},
            {"name": "updated_at", "type": "datetime"},
        ],
    }]
    if "reminders" in keys:
        entities.append({
            "name": "Reminder", "table": "reminders", "desc": "一条到点提醒",
            "fields": [
                {"name": "id", "type": "int", "pk": True},
                {"name": "content", "type": "str", "required": True},
                {"name": "remind_at", "type": "datetime"},
                {"name": "done", "type": "int", "default": 0},
                {"name": "created_at", "type": "datetime"},
            ],
        })

    apis: List[Dict[str, Any]] = [
        {"method": "GET", "path": "/api/meta", "desc": "项目元信息与已启用功能", "feature": "notes"},
        {"method": "GET", "path": "/api/health", "desc": "健康检查", "feature": "notes"},
        {"method": "GET", "path": "/api/notes", "desc": "记录列表（支持 month/category/q）", "feature": "notes"},
        {"method": "POST", "path": "/api/notes", "desc": "新增记录", "feature": "notes"},
        {"method": "PUT", "path": "/api/notes/<id>", "desc": "修改记录", "feature": "notes"},
        {"method": "DELETE", "path": "/api/notes/<id>", "desc": "删除记录", "feature": "notes"},
    ]
    if "categories" in keys:
        apis.append({"method": "GET", "path": "/api/categories",
                     "desc": "分类列表与数量", "feature": "categories"})
    if "stats" in keys:
        apis.append({"method": "GET", "path": "/api/stats",
                     "desc": "按月份统计", "feature": "stats"})
    if "reminders" in keys:
        apis += [
            {"method": "GET", "path": "/api/reminders", "desc": "提醒列表", "feature": "reminders"},
            {"method": "POST", "path": "/api/reminders", "desc": "新增提醒", "feature": "reminders"},
            {"method": "PUT", "path": "/api/reminders/<id>", "desc": "标记提醒完成", "feature": "reminders"},
        ]
    if "export" in keys:
        apis.append({"method": "GET", "path": "/api/export.csv",
                     "desc": "导出 CSV", "feature": "export"})
    if "search" in keys:
        apis.append({"method": "GET", "path": "/api/search",
                     "desc": "关键词搜索", "feature": "search"})

    pages = [
        {"name": "首页", "route": "/", "desc": "记录列表、新增表单、筛选"},
        {"name": "统计", "route": "/#stats", "desc": "按月统计与分类分布",
         "enabled": "stats" in keys},
        {"name": "提醒", "route": "/#reminders", "desc": "提醒列表与新增",
         "enabled": "reminders" in keys},
    ]

    files = [
        {"path": "main.py", "responsibility": "启动入口", "interfaces": ["main"]},
        {"path": "app/db.py", "responsibility": "SQLite 连接与建表", "interfaces": ["init", "init_db", "query", "execute"]},
        {"path": "app/registry.py", "responsibility": "路由注册与分发", "interfaces": ["Registry", "Response"]},
        {"path": "app/server.py", "responsibility": "HTTP 服务与静态文件", "interfaces": ["create_server", "build_registry"]},
        {"path": "app/features/notes.py", "responsibility": "记录 CRUD", "interfaces": ["register"]},
    ]
    for k in keys:
        if k == "notes":
            continue
        files.append({
            "path": f"app/features/{k}.py",
            "responsibility": FEATURE_BY_KEY[k]["desc"],
            "interfaces": ["register"],
        })
    files += [
        {"path": "web/index.html", "responsibility": "单页界面"},
        {"path": "web/app.js", "responsibility": "前端逻辑"},
        {"path": "web/style.css", "responsibility": "样式"},
    ]

    test_plan = []
    for k in keys:
        test_plan.append({
            "feature": k,
            "scope": FEATURE_BY_KEY[k]["label"],
            "cases": _cases_for(k),
        })
    test_plan.append({
        "feature": "integration", "scope": "集成",
        "cases": ["服务启动", "meta 可读", "新增记录后列表可见", "统计/导出接口可用"],
    })

    unsupported = deferred_features(norm_points)
    return {
        "version": "DESIGN-SPEC-V1",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "project": {
            "name": title or "小助手",
            "goal": "把自然语言需求落成一个可本地运行的个人小助手：记录、分类、统计、提醒、导出。",
            "users": ["单个本地用户"],
            "scope_note": "P0 为单用户本地应用，不含登录/多租户/支付等能力。",
        },
        "stack": {
            "backend": "python-stdlib",
            "db": "sqlite3",
            "frontend": "vanilla-js",
            "deps": [],
        },
        "features": features,
        "feature_keys": keys,
        "points": norm_points,
        "entities": entities,
        "apis": apis,
        "pages": pages,
        "files": files,
        "env": {
            "python": ">=3.9",
            "sqlite": "stdlib",
            "node": "optional（仅前端开发/构建需要）",
            "ports": [8080],
        },
        "test_plan": test_plan,
        "unsupported": unsupported,
        "workitem_count": len(workitems or []),
    }


def _cases_for(key: str) -> List[str]:
    return {
        "notes": ["新增记录成功", "空内容被拒绝", "列表可见", "修改记录", "删除记录"],
        "categories": ["默认分类为未分类", "按分类过滤", "分类计数正确"],
        "stats": ["按月总数正确", "按日趋势非空", "按分类分布正确"],
        "reminders": ["新增提醒", "列出提醒", "标记完成"],
        "export": ["导出 CSV 含表头", "导出内容包含已建记录"],
        "search": ["关键词命中", "无结果返回空列表"],
    }.get(key, ["功能可用"])


# ---------------------------------------------------------------------------
# DesignSpec → 可执行任务图
# ---------------------------------------------------------------------------
PHASE_REQ = "阶段一 需求与设计"
PHASE_ENV = "阶段二 环境与骨架"
PHASE_CODE = "阶段三 核心编码"
PHASE_TEST = "阶段四 测试验收"
PHASE_DELIVERY = "阶段五 交付归档"


def workitems_from_spec(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """按 DesignSpec 生成任务清单（含 gate / codegen / test_scope 元数据）。"""
    tasks: List[Dict[str, Any]] = []
    n = 0

    def nid() -> str:
        nonlocal n
        n += 1
        return f"T-{n:03d}"

    def push(name: str, ttype: str, phase: str, deps: List[str], *,
             priority: str = "P1", artifact: str = "", dod: str = "",
             desc: str = "", meta: Optional[Dict[str, Any]] = None,
             assignee: str = "") -> str:
        tid = nid()
        tasks.append({
            "id": tid, "name": name, "type": ttype, "phase": phase,
            "deps": deps, "assignee_type": assignee or ttype,
            "priority": priority, "artifact": artifact or f"{name} 产出物",
            "dod": dod or "产出物符合 DesignSpec 且验收通过",
            "description": desc or f"来源：{spec['project']['name']} / DESIGN-SPEC-V1",
            "meta": meta or {},
        })
        return tid

    # ① 需求评审（人工审核门：展示 7 项证据审批包）
    srs_gate = push(
        "人工审核①：确认 SRS 与验收标准", "review", PHASE_REQ, [],
        priority="P0", artifact="SRS 人工审批记录",
        dod="每条 FR 有可测 AC，负责人确认需求范围与不做边界",
        desc="人工评审①：核对生成物、需求依据、自动检查、风险与影响范围后 approve / reject / terminate。",
        meta={
            "gate": "human", "gate_role": "项目评审人",
            "gate_checklist": ["FR 覆盖完整", "AC 可测", "边界/不做的范围已确认"],
            "gate_status": "pending",
            "review_target": "",
        }, assignee="review")

    # ② 设计规格（架构任务 + AI 自动门）
    design = push(
        "把 SRS 落成详细设计规格（实体/API/文件计划）", "architect", PHASE_REQ,
        [srs_gate], priority="P0", artifact="design_spec.json + 架构说明",
        dod="实体、API、页面、文件计划、环境基线齐全",
        desc="读取 SRS，产出 DESIGN-SPEC-V1；后续建图/编码/测试都以它为准。",
        meta={"design_spec": True})
    design_gate = push(
        "人工审核②：确认设计规格与文件计划", "review", PHASE_REQ, [design],
        priority="P0", artifact="设计人工审批记录",
        dod="实体/接口/文件计划合理，负责人确认后进入编码",
        desc="人工评审②：确认数据模型、API、页面和文件计划，审批意见写入审计。",
        meta={
            "gate": "human", "gate_role": "项目评审人",
            "gate_checklist": ["实体字段合理", "API 覆盖 FR", "文件计划可落地"],
            "gate_status": "pending",
            "review_target": design,
        }, assignee="review")

    # ③-1 项目估算与进度计划（课程第 6 讲）：设计确认后先估算规划
    estimate = push(
        "项目估算与进度计划（WBS/PERT/甘特/CPM）", "estimate", PHASE_REQ,
        [design_gate], priority="P0", artifact="估算与进度计划报告",
        dod="WBS、PERT 三点估算、甘特排期与关键路径齐全",
        desc="按 DesignSpec 规模做 WBS 分解与 PERT 三点估算，排甘特图并求关键路径。",
        meta={"se_stage": "estimate"}, assignee="estimate")

    # ③-2 风险管理（课程第 9 讲）：与估算并行，规划阶段先识别风险
    risk = push(
        "风险识别与应对计划（概率×影响/RMMM）", "risk", PHASE_REQ,
        [design_gate], priority="P0", artifact="风险登记与应对报告",
        dod="识别风险、计算暴露值并给出 RMMM 应对",
        desc="识别项目风险，用概率×影响计算暴露值分级，给出缓解/监控/应急措施。",
        meta={"se_stage": "risk"}, assignee="risk")

    # ③ 环境与基线检查
    env = push(
        "环境与基线检查（Python/SQLite/端口/目录）", "test", PHASE_ENV,
        [estimate, risk], priority="P0", artifact="环境检查报告",
        dod="Python>=3.9、sqlite3 可用、8080 端口可绑定",
        desc="落盘前先确认运行环境；失败则阻止编码并转人工。",
        meta={"check": "env"})

    # ④ 骨架（真实写文件）
    scaffold = push(
        "生成可运行工程骨架与基础页面", "coding", PHASE_ENV, [env],
        priority="P0", artifact="main.py + app/ + web/",
        dod="python main.py 能启动，/api/health 返回 ok",
        desc="写真实工程文件：HTTP 服务、SQLite、路由注册、静态页面。",
        meta={"codegen": "scaffold",
              "files": ["main.py", "app/db.py", "app/registry.py", "app/server.py",
                        "web/index.html", "web/app.js", "web/style.css"]})

    # ⑤ 每个功能一个编码任务（真实写模块 + 测试）
    feature_ids: List[str] = []
    for f in spec.get("features", []):
        key = f["key"]
        if key == "notes":
            name = "实现记录 CRUD（新增/列表/修改/删除）"
        else:
            name = f"实现{FEATURE_BY_KEY[key]['label']}：{FEATURE_BY_KEY[key]['desc']}"
        fid = push(
            name, "coding", PHASE_CODE, [scaffold],
            priority="P0" if key == "notes" else "P1",
            artifact=f"app/features/{key}.py + tests/test_<id>.py",
            dod=f"{FEATURE_BY_KEY[key]['label']}的验收用例全部通过",
            desc=f"按 DesignSpec 写 app/features/{key}.py，并生成该功能的测试。",
            meta={"codegen": "feature", "feature": key,
                  "files": [f"app/features/{key}.py"]})
        feature_ids.append(fid)

    # ⑥ 代码评审（读文件、编译、查测试）
    review = push(
        "代码评审：编译、接口、测试覆盖检查", "review", PHASE_CODE,
        feature_ids, priority="P0", artifact="代码评审报告",
        dod="所有模块可编译，关键接口有测试",
        desc="读工作区真实代码，跑 compileall，检查 TODO 与测试覆盖。",
        meta={"code_review": True})

    # ⑦ 每个功能一个测试任务（真跑 unittest）
    test_ids: List[str] = []
    for f, fid in zip(spec.get("features", []), feature_ids):
        test_file = "test_" + fid.replace("-", "_") + ".py"
        tid = push(
            f"运行{FEATURE_BY_KEY[f['key']]['label']}测试", "test", PHASE_TEST,
            [review], priority="P1", artifact="测试报告",
            dod=f"{FEATURE_BY_KEY[f['key']]['label']}测试全部通过",
            desc=f"在 final_project 里执行 tests/{test_file}，失败定位到 {fid}。",
            meta={"test_scope": fid, "repair_target": fid})
        test_ids.append(tid)

    # ⑧ 集成测试
    integration = push(
        "集成测试：启动服务 + HTTP 冒烟", "test", PHASE_TEST,
        test_ids, priority="P0", artifact="集成测试报告",
        dod="服务可启动，核心接口 200/201，页面可访问",
        desc="启动真实 HTTP 服务，走一遍新增/列表/统计/导出。",
        meta={"test_scope": "all", "repair_target": feature_ids[0] if feature_ids else scaffold})

    # ⑧-2 PSP 度量（课程第 2 讲）：代码与测试都产出后，真扫描源码统计
    metrics = push(
        "PSP 度量：真扫描源码统计 LOC/函数/测试数", "metrics", PHASE_TEST,
        [integration], priority="P1", artifact="PSP 度量报告",
        dod="统计 LOC/函数/类/测试用例数/注释率并写入历史基线",
        desc="扫描 final_project 的 app/ 与 tests/，统计规模与质量数据，回填度量基线。",
        meta={"se_stage": "metrics"}, assignee="metrics")

    # ⑨ 文档
    doc = push(
        "生成 README、用户手册与部署说明", "doc", PHASE_DELIVERY,
        [metrics], priority="P2", artifact="README + 用户手册",
        dod="按文档可启动应用并完成一次完整操作",
        desc="从 DesignSpec 生成交付文档。",
        meta={"codegen": "docs"})

    # ⑩ 交付验收（人工审核门）
    push(
        "人工审核③：交付验收并确认产物", "review", PHASE_DELIVERY,
        [doc], priority="P0", artifact="交付人工审批记录",
        dod="应用可运行、测试通过，负责人确认交付包齐全",
        desc="人工评审③：核对 7 项证据后确认应用可运行、测试报告与产物齐全。",
        meta={
            "gate": "human", "gate_role": "项目评审人",
            "gate_checklist": ["应用能启动", "主流程可用", "测试通过", "zip 可下载"],
            "gate_status": "pending",
            "review_target": integration,
        }, assignee="review")

    return tasks


def save_spec(store: Any, spec: Dict[str, Any]) -> Dict[str, Any]:
    """把 DesignSpec 落盘到 artifacts/spec/design_spec.json。"""
    text = json.dumps(spec, ensure_ascii=False, indent=1)
    return store.save("spec", "design_spec.json", text)


def load_spec(store: Any) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(store.read("spec/design_spec.json"))
    except Exception:
        return None
