"""visual_web.py — 由 DesignSpec 驱动的通用可视化前端生成器。

任何走 generic_codegen（LLM 生成规格 / 离线规则规格）的项目，都会生成同一套
现代化、带图表与完整交互的单页应用，而不是朴素的「通用数据管理」表格页：

  · 概览页：项目 Hero、KPI 指标卡、数据分布环形图、最近动态时间线、快捷入口；
  · 功能页：按 DesignSpec 自动生成侧栏导航、搜索、分类筛选、卡片/表格切换、
            新增/编辑/删除表单、自定义业务动作按钮；
  · 可视化页：各功能数据量柱状图、分类字段分布环图、按日趋势面积图、
              数值字段排行条（纯 SVG，无外部 CDN，离线可运行）。

前端只依赖 /api/meta 与 /api/<feature.key> 的通用 CRUD 接口，因此与具体业务无关。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple


def build_spec_payload(spec: Dict[str, Any]) -> Dict[str, Any]:
    """裁剪并标准化注入前端的 DesignSpec 字段。"""
    project = spec.get("project") if isinstance(spec.get("project"), dict) else {}
    features: List[Dict[str, Any]] = []
    for raw in (spec.get("features") or []):
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key") or "").strip()
        if not key:
            continue
        fields = []
        for f in (raw.get("fields") or []):
            if not isinstance(f, dict) or not f.get("name"):
                continue
            fields.append({
                "name": str(f.get("name")),
                "label": str(f.get("label") or f.get("name")),
                "type": str(f.get("type") or "text"),
                "required": bool(f.get("required")),
                "options": [str(o) for o in (f.get("options") or [])],
            })
        actions = []
        for a in (raw.get("actions") or []):
            if not isinstance(a, dict) or not a.get("path"):
                continue
            actions.append({
                "key": str(a.get("key") or a.get("path")),
                "label": str(a.get("label") or a.get("key") or "执行"),
                "method": str(a.get("method") or "GET").upper(),
                "path": str(a.get("path")),
                "desc": str(a.get("desc") or ""),
                "inputs": [str(x) for x in (a.get("inputs") or [])] if isinstance(a.get("inputs"), list) else None,
            })
        features.append({
            "key": key,
            "label": str(raw.get("label") or key),
            "entity": str(raw.get("entity") or key),
            "desc": str(raw.get("desc") or ""),
            "fields": fields,
            "actions": actions,
        })
    return {
        "project": {
            "name": str(project.get("name") or "智能应用工作台"),
            "goal": str(project.get("goal") or ""),
            "users": project.get("users") or [],
        },
        "design_profile": spec.get("design_profile") if isinstance(spec.get("design_profile"), dict) else {},
        "auth": bool(spec.get("auth", False)),
        "features": features,
        "version": str(spec.get("version") or "DESIGN-SPEC-V1"),
    }


ALLOWED_ICONS = ("home", "chart", "plus", "refresh", "search", "edit", "trash", "grid", "table", "bolt", "layers")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _sanitize_design(raw: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    """把 LLM 输出收敛成安全、可控的设计契约（防止注入与非法 CSS）。"""
    raw = raw if isinstance(raw, dict) else {}
    theme = raw.get("theme") if isinstance(raw.get("theme"), dict) else {}
    def col(key, default):
        v = str(theme.get(key) or "").strip()
        return v if HEX_RE.match(v) else default
    names = [f.get("key") for f in build_spec_payload(spec)["features"]]
    kpi_labels = {k: str(v)[:24] for k, v in (raw.get("kpi_labels") or {}).items()
                  if k in names and isinstance(v, (str, int, float))}
    feature_icons = {k: str(v) for k, v in (raw.get("feature_icons") or {}).items()
                     if k in names and v in ALLOWED_ICONS}
    chart_titles = {k: str(v)[:40] for k, v in (raw.get("chart_titles") or {}).items()
                    if k in ("distribution", "trend", "ranking", "modules")}
    feature_tips = {k: str(v)[:120] for k, v in (raw.get("feature_tips") or {}).items()
                    if k in names and isinstance(v, str)}
    css = str(raw.get("custom_css") or "")[:3000]
    css = re.sub(r"@import|url\s*\(|expression\s*\(|</style|<script", "", css, flags=re.I)
    pname = str((spec.get("project") or {}).get("name") or "")
    goal = str((spec.get("project") or {}).get("goal") or "")
    club = ("社团" in pname or "活动" in pname)
    default_css = (
        "/* 简洁专业后台：蓝白商务风、表格为主、清爽紧凑 */\n"
        ".sidebar { background:#fff; border-right:1px solid #e2e8f0; color:#334155; padding:18px 12px; }\n"
        ".brand-mark { background:#eff6ff; color:#1d4ed8; }\n"
        ".brand-name { color:#0f172a; } .brand-sub { color:#64748b; } .nav-label { color:#94a3b8; }\n"
        ".nav-item { color:#475569; } .nav-item:hover { background:#f1f5f9; color:#0f172a; }\n"
        ".nav-item.active { background:#eff6ff; color:#1d4ed8; font-weight:600; box-shadow:inset 3px 0 0 #1d4ed8; }\n"
        ".nav-item .nav-badge { background:#e2e8f0; color:#475569; }\n"
        ".side-foot { color:#94a3b8; border-top:1px solid #e2e8f0; }\n"
        ".hero { background:#fff; border:1px solid #dbeafe; border-left:4px solid #1d4ed8; border-radius:10px; padding:20px 24px; color:#0f172a; box-shadow:0 1px 2px rgba(15,23,42,.03); }\n"
        ".hero::after { display:none; } .hero h1 { font-size:20px; color:#0f172a; }\n"
        ".hero p, .hero-stat span { color:#64748b; } .hero-stat b { color:#1d4ed8; }\n"
        ".btn.primary { background:#1d4ed8; box-shadow:none; } .btn.primary:hover { background:#1e40af; }\n"
        ".btn:hover { border-color:#bfdbfe; background:#f8fafc; }\n"
        ".btn.action-btn { color:#1d4ed8; border-color:#bfdbfe; background:#eff6ff; }\n"
        ".btn.action-btn:hover { background:#dbeafe; border-color:#93c5fd; }\n"
        ".card, .panel { box-shadow:0 1px 2px rgba(15,23,42,.04); }\n"
        ".pill { background:#eff6ff; color:#1d4ed8; }\n"
        ".kpi-ico, .empty-ico { background:#eff6ff; color:#1d4ed8; }\n"
        ".kpi-bar { background:#e2e8f0; } .kpi-bar i { background:#1d4ed8; }\n"
        "th { background:#f8fafc; } tr:hover td { background:#f8fbff; }\n"
        ".seg { background:#f1f5f9; } .seg button.active { color:#1d4ed8; }\n"
    )
    default_kpi = {
        "user_registration": "注册学生", "user_login": "登录记录",
        "activity_management": "发布活动", "activity_registration": "报名记录",
        "activity_cancellation": "取消报名",
    }
    default_tips = {
        "user_registration": "学生使用学号注册平台账号，密码仅用于身份校验",
        "user_login": "使用学号与密码登录，查看可报名活动与报名状态",
        "activity_management": "管理员发布与维护活动标题、地点、时间与容量",
        "activity_registration": "按活动 ID 与学号提交报名，名额已满将无法报名",
        "activity_cancellation": "按活动 ID 与学号取消已提交的报名记录",
    }
    return {
        "ai_generated": True,
        "design_note": str(raw.get("design_note") or "简洁专业后台，蓝白商务风，表格为主")[:200],
        "brand_tagline": str(raw.get("brand_tagline") or ("社团活动管理平台" if club else "业务管理平台"))[:40],
        "hero_title": str(raw.get("hero_title") or (pname if club else (pname + " · 工作台")))[:60],
        "hero_subtitle": str(raw.get("hero_subtitle") or (
            "集中管理活动发布、学生报名与取消报名，实时掌握参与情况与名额使用。" if club
            else (goal or "基于设计规格自动生成的可运行业务应用，覆盖全部功能模块与数据可视化。")))[:240],
        "kpi_labels": kpi_labels or ({k: v for k, v in default_kpi.items() if k in names} if club else {}),
        "feature_icons": feature_icons,
        "chart_titles": chart_titles or ({"distribution": "报名与记录分布", "trend": "近 14 天新增趋势"} if club else {}),
        "feature_tips": feature_tips or ({k: v for k, v in default_tips.items() if k in names} if club else {}),
        "custom_css": css or default_css,
        "theme": {
            "primary": col("primary", "#1d4ed8"),
            "secondary": col("secondary", "#3b82f6"),
            "accent": col("accent", "#0284c7"),
            "surface": col("surface", "#f5f7fa"),
            "hero_from": col("hero_from", "#eff6ff"),
            "hero_to": col("hero_to", "#ffffff"),
        },
    }


def ai_design(spec: Dict[str, Any], llm: Any = None, timeout: int = 60) -> Dict[str, Any]:
    """每个项目都要真正调一次 LLM，让 AI 按项目语义定制高级可视化界面。

    返回 {"design": 设计契约, "llm_used": 是否真实调用成功, "raw": 原始响应摘要}。
    未配置模型或调用失败时返回确定性的高级基线设计，保证离线也能生成完整应用，
    绝不伪造「AI 已生成」的标记。
    """
    payload = build_spec_payload(spec)
    fallback = _sanitize_design({}, spec)
    fallback["ai_generated"] = False
    if llm is None:
        return {"design": fallback, "llm_used": False, "raw": ""}
    brief = {
        "项目名称": payload["project"]["name"],
        "项目目标": payload["project"]["goal"],
        "功能模块": [{"key": f["key"], "label": f["label"], "desc": f["desc"],
                      "字段": [x["label"] for x in f["fields"]],
                      "动作": [a["label"] for a in f["actions"]]} for f in payload["features"]],
    }
    system = (
        "你是资深产品与前端视觉设计师。根据给定的软件规格，为每个项目定制一套现代、克制、"
        "高级的可视化界面设计契约。只输出一个合法 JSON 对象，不要 Markdown 代码块，不要解释。"
        "配色必须贴合项目领域且有辨识度：不要照抄示例中的靛紫色值，请按业务气质重新选色"
        "（例如阅读/自然适合青绿或琥珀，医疗适合蓝绿，金融适合深蓝配金，校园活动适合紫蓝），"
        "深色 hero 渐变需与 primary 协调，背景 surface 柔和浅色，避免刺眼撞色。"
        "custom_css 只在确有补充样式时填写，通常留空字符串；禁止 @import/url()/script。"
    )
    user = (
        "项目规格：\n" + json.dumps(brief, ensure_ascii=False) + "\n\n"
        "请输出 JSON，字段如下（不要省略字段）：\n"
        "{\n"
        '  "theme": {"primary":"#4f46e5","secondary":"#7c3aed","accent":"#06b6d4",'
        '"surface":"#f4f6fb","hero_from":"#3730a3","hero_to":"#7c3aed"},\n'
        '  "brand_tagline": "简短副标题（≤20字）",\n'
        '  "hero_title": "贴合业务的首页主标题",\n'
        '  "hero_subtitle": "一句话说明该系统的价值（≤100字）",\n'
        '  "kpi_labels": {"<feature.key>": "该模块指标卡自定义名称"},\n'
        '  "feature_icons": {"<feature.key>": "home|chart|layers|bolt|grid|table|search"},\n'
        '  "chart_titles": {"distribution":"分类分布标题","trend":"趋势图标题"},\n'
        '  "feature_tips": {"<feature.key>": "该模块一句操作提示（≤60字）"},\n'
        '  "custom_css": "",\n'
        '  "design_note": "一句话说明视觉主题与设计理由"\n'
        "}\n"
        "所有 key 必须来自项目规格中的 feature.key。"
    )
    raw = ""
    for attempt in range(2):
        try:
            if hasattr(llm, "generate_text"):
                raw = llm.generate_text(user, system=system, max_tokens=1600,
                                        timeout=timeout) or ""
            else:
                raw = llm.generate(user + "\n\n" + system) or ""
            m = re.search(r"\{[\s\S]*\}", raw)
            if not m:
                continue
            parsed = json.loads(m.group(0))
            if not isinstance(parsed, dict) or not parsed:
                continue
            design = _sanitize_design(parsed, spec)
            return {"design": design, "llm_used": True, "raw": raw[-3000:]}
        except Exception:  # noqa: BLE001
            continue
    return {"design": fallback, "llm_used": False, "raw": raw[-3000:]}


def render(spec: Dict[str, Any], design: Optional[Dict[str, Any]] = None) -> Tuple[str, str, str]:
    """返回 (index.html, style.css, app.js) 三份完整文件内容。"""
    payload = build_spec_payload(spec)
    payload["design"] = design or _sanitize_design({}, spec)
    spec_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title = payload["project"]["name"]
    html = (HTML_TEMPLATE
            .replace("__TITLE__", title.replace("<", "&lt;").replace(">", "&gt;"))
            .replace("__SPEC_JSON__", spec_json))
    d = payload["design"]
    t = d.get("theme", {})
    primary = t.get("primary", "#4f46e5")
    secondary = t.get("secondary", "#7c3aed")
    accent = t.get("accent", "#06b6d4")
    surface = t.get("surface", "#f4f6fb")
    hero_from = t.get("hero_from", "#3730a3")
    hero_to = t.get("hero_to", "#7c3aed")
    css = STYLE_CSS + (
        "\n/* ---- AI 按本项目定制的视觉契约 ---- */\n"
        ":root {\n"
        "  --brand: %s; --brand2: %s; --v1: %s; --v2: %s; --bg: %s;\n"
        "  --side-from: %s; --side-mid: %s; --side-to: %s;\n"
        "}\n"
        ".hero { background: linear-gradient(125deg, %s 0%%, %s 55%%, %s 100%%); }\n"
        "%s\n" % (primary, secondary, primary, accent, surface,
                  hero_from, primary, secondary,
                  hero_from, primary, hero_to,
                  d.get("custom_css", ""))
    )
    return html, css, APP_JS


HTML_TEMPLATE = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#4f46e5">
<title>__TITLE__</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%234f46e5'/%3E%3Cpath d='M9 21l5-10 4 7 2-4 3 7' stroke='white' stroke-width='2.2' fill='none' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<link rel="stylesheet" href="/style.css">
</head>
<body>
<div id="app">
  <div class="boot">
    <div class="boot-logo"></div>
    <div class="boot-text">正在加载 __TITLE__…</div>
  </div>
</div>
<div id="toasts" class="toasts" aria-live="polite"></div>
<div id="modal-root"></div>
<script id="app-spec" type="application/json">__SPEC_JSON__</script>
<script src="/app.js"></script>
</body>
</html>
'''


STYLE_CSS = r'''* { box-sizing: border-box; }
:root {
  --ink:#172033; --muted:#64748b; --line:#e6eaf2; --bg:#f4f6fb; --card:#fff;
  --brand:#4f46e5; --brand2:#7c3aed; --brand-soft:#eef2ff;
  --ok:#059669; --warn:#d97706; --bad:#dc2626;
  --v1:#4f46e5; --v2:#06b6d4; --v3:#f59e0b; --v4:#ec4899; --v5:#10b981; --v6:#8b5cf6;
  --side-from:#312e81; --side-mid:#4338ca; --side-to:#6d28d9;
  --shadow:0 1px 3px rgba(15,23,42,.04),0 8px 24px rgba(15,23,42,.05);
  --radius:14px;
}
html,body { margin:0; min-height:100%; }
body { background:var(--bg); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; font-size:14px; line-height:1.55; }
button,input,select,textarea { font:inherit; }
button { cursor:pointer; }
.boot { min-height:100vh; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:16px; color:var(--muted); }
.boot-logo { width:46px; height:46px; border-radius:14px; background:linear-gradient(135deg,var(--brand),var(--brand2)); box-shadow:0 10px 28px rgba(79,70,229,.3); animation:pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { transform:scale(1.08); opacity:.85; } }

/* ---------- 布局 ---------- */
.shell { display:flex; min-height:100vh; }
.sidebar { width:248px; flex:0 0 248px; background:linear-gradient(170deg,var(--side-from) 0%,var(--side-mid) 45%,var(--side-to) 100%); color:#e0e7ff; display:flex; flex-direction:column; padding:22px 14px; position:sticky; top:0; height:100vh; overflow-y:auto; }
.brand { display:flex; align-items:center; gap:11px; padding:4px 8px 20px; }
.brand-mark { width:38px; height:38px; flex:0 0 38px; border-radius:11px; background:rgba(255,255,255,.16); display:flex; align-items:center; justify-content:center; }
.brand-name { font-size:15px; font-weight:700; color:#fff; line-height:1.3; overflow-wrap:anywhere; }
.brand-sub { font-size:11px; color:#c7d2fe; }
.nav-label { font-size:11px; letter-spacing:.08em; color:#a5b4fc; padding:14px 10px 6px; text-transform:uppercase; }
.nav { display:flex; flex-direction:column; gap:4px; }
.nav-item { display:flex; align-items:center; gap:10px; width:100%; border:0; background:transparent; color:#dbeafe; padding:10px 12px; border-radius:10px; text-align:left; transition:background .15s,color .15s; font-size:13px; }
.nav-item:hover { background:rgba(255,255,255,.1); color:#fff; }
.nav-item.active { background:rgba(255,255,255,.17); color:#fff; font-weight:600; box-shadow:inset 3px 0 0 #a5b4fc; }
.nav-item .nav-badge { margin-left:auto; font-size:11px; background:rgba(255,255,255,.14); padding:1px 7px; border-radius:99px; }
.side-foot { margin-top:auto; padding:14px 10px 2px; font-size:11px; color:#a5b4fc; border-top:1px solid rgba(255,255,255,.12); }
.main { flex:1; min-width:0; }
.topbar { height:64px; background:rgba(255,255,255,.88); backdrop-filter:blur(8px); border-bottom:1px solid var(--line); display:flex; align-items:center; justify-content:space-between; gap:12px; padding:0 28px; position:sticky; top:0; z-index:20; }
.crumb { display:flex; align-items:center; gap:8px; color:var(--muted); font-size:13px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.crumb b { color:var(--ink); font-weight:600; }
.top-actions { display:flex; align-items:center; gap:8px; }
.live-dot { display:inline-flex; align-items:center; gap:6px; font-size:12px; color:var(--ok); background:#ecfdf5; padding:5px 10px; border-radius:99px; }
.live-dot::before { content:''; width:7px; height:7px; border-radius:50%; background:var(--ok); }
.live-dot.off { color:var(--bad); background:#fef2f2; }
.live-dot.off::before { background:var(--bad); }
.content { padding:26px 28px 60px; max-width:1440px; }

/* ---------- 通用组件 ---------- */
.btn { display:inline-flex; align-items:center; justify-content:center; gap:6px; border:1px solid var(--line); background:#fff; color:var(--ink); padding:8px 14px; border-radius:9px; font-size:13px; font-weight:500; transition:all .15s; white-space:nowrap; }
.btn:hover { border-color:#c7d2fe; background:#f8fafc; }
.btn.primary { background:linear-gradient(135deg,var(--brand),var(--brand2)); color:#fff; border-color:transparent; box-shadow:0 4px 12px rgba(79,70,229,.22); }
.btn.primary:hover { filter:brightness(1.06); }
.btn.danger { color:var(--bad); border-color:#fecaca; background:#fff5f5; }
.btn.danger:hover { background:#fee2e2; }
.btn.sm { padding:5px 10px; font-size:12px; border-radius:7px; }
.btn.action-btn { color:var(--brand); border-color:#c7d2fe; background:#f5f3ff; }
.btn.action-btn:hover { background:#ede9fe; border-color:var(--brand); }
.icon-btn { width:34px; height:34px; padding:0; border-radius:9px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:var(--radius); box-shadow:var(--shadow); }
.pill { display:inline-flex; align-items:center; gap:5px; padding:2px 9px; border-radius:99px; font-size:11px; font-weight:600; background:var(--brand-soft); color:var(--brand); }
.pill.ok { background:#ecfdf5; color:#047857; } .pill.warn { background:#fffbeb; color:#b45309; }
.pill.bad { background:#fef2f2; color:#b91c1c; } .pill.muted { background:#f1f5f9; color:#475569; }
.muted { color:var(--muted); font-size:12px; }
.sec-head { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:16px; flex-wrap:wrap; }
.sec-head h2 { margin:0; font-size:20px; letter-spacing:-.01em; }
.sec-head p { margin:3px 0 0; color:var(--muted); font-size:13px; }
.icon { width:16px; height:16px; flex:0 0 16px; vertical-align:-3px; }

/* ---------- 概览 ---------- */
.hero { border-radius:18px; padding:26px 28px; color:#fff; background:linear-gradient(125deg,#3730a3 0%,#4f46e5 50%,#7c3aed 100%); display:flex; justify-content:space-between; align-items:center; gap:20px; flex-wrap:wrap; position:relative; overflow:hidden; margin-bottom:20px; }
.hero::after { content:''; position:absolute; width:280px; height:280px; right:-60px; top:-110px; border-radius:50%; background:rgba(255,255,255,.09); }
.hero h1 { margin:0 0 6px; font-size:24px; letter-spacing:-.02em; }
.hero p { margin:0; max-width:680px; color:#e0e7ff; font-size:13px; }
.hero-stats { display:flex; gap:18px; position:relative; z-index:1; }
.hero-stat b { display:block; font-size:24px; line-height:1.2; }
.hero-stat span { font-size:11px; color:#c7d2fe; }
.kpi-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(195px,1fr)); gap:14px; margin-bottom:20px; }
.kpi { padding:18px 18px 16px; position:relative; overflow:hidden; }
.kpi-top { display:flex; align-items:center; justify-content:space-between; }
.kpi-ico { width:36px; height:36px; border-radius:10px; display:flex; align-items:center; justify-content:center; background:var(--brand-soft); color:var(--brand); }
.kpi-label { color:var(--muted); font-size:12px; margin:12px 0 2px; }
.kpi-val { font-size:28px; font-weight:700; letter-spacing:-.02em; }
.kpi-bar { height:4px; border-radius:99px; background:#eef2ff; margin-top:12px; overflow:hidden; }
.kpi-bar i { display:block; height:100%; border-radius:99px; background:linear-gradient(90deg,var(--brand),var(--v2)); }
.grid-2 { display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-bottom:20px; }
.panel { padding:18px 20px; }
.panel-title { font-size:15px; font-weight:600; margin:0 0 14px; display:flex; align-items:center; justify-content:space-between; }
.quick-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(230px,1fr)); gap:14px; }
.quick { padding:17px; cursor:pointer; transition:transform .15s,box-shadow .15s; }
.quick:hover { transform:translateY(-2px); box-shadow:0 10px 28px rgba(79,70,229,.12); }
.quick h3 { margin:10px 0 4px; font-size:15px; }
.quick p { margin:0; color:var(--muted); font-size:12px; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.timeline { display:flex; flex-direction:column; gap:12px; }
.tl-item { display:flex; gap:10px; align-items:flex-start; }
.tl-dot { width:8px; height:8px; border-radius:50%; background:var(--brand); margin-top:6px; flex:0 0 8px; box-shadow:0 0 0 3px var(--brand-soft); }
.tl-main { min-width:0; flex:1; }
.tl-main b { display:block; font-size:13px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tl-main span { color:var(--muted); font-size:11px; }

/* ---------- 功能页 ---------- */
.toolbar { display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:16px; }
.search { position:relative; flex:1; min-width:190px; max-width:340px; }
.search .icon { position:absolute; left:11px; top:10px; color:var(--muted); }
.search input { width:100%; padding:9px 12px 9px 34px; border:1px solid var(--line); border-radius:9px; background:#fff; outline:none; }
.search input:focus { border-color:var(--brand); box-shadow:0 0 0 3px rgba(79,70,229,.12); }
.toolbar select { padding:9px 12px; border:1px solid var(--line); border-radius:9px; background:#fff; }
.seg { display:inline-flex; background:#eef2f7; padding:3px; border-radius:9px; }
.seg button { border:0; background:transparent; padding:6px 11px; border-radius:7px; font-size:12px; color:var(--muted); }
.seg button.active { background:#fff; color:var(--brand); box-shadow:0 1px 3px rgba(15,23,42,.08); font-weight:600; }
.cards { display:grid; grid-template-columns:repeat(auto-fill,minmax(280px,1fr)); gap:14px; }
.item-card { padding:17px; display:flex; flex-direction:column; gap:9px; }
.item-card h3 { margin:0; font-size:15px; font-weight:600; overflow-wrap:anywhere; }
.item-card .item-desc { color:var(--muted); font-size:12px; margin:0; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.item-meta { display:flex; gap:6px; flex-wrap:wrap; }
.chip { font-size:11px; background:#f8fafc; border:1px solid var(--line); color:#475569; padding:2px 8px; border-radius:7px; overflow-wrap:anywhere; }
.item-foot { display:flex; justify-content:flex-end; gap:6px; margin-top:auto; padding-top:8px; border-top:1px dashed var(--line); }
.table-wrap { overflow:auto; border-radius:var(--radius); }
table { width:100%; border-collapse:collapse; font-size:13px; }
th,td { padding:11px 13px; text-align:left; border-bottom:1px solid var(--line); white-space:nowrap; max-width:260px; overflow:hidden; text-overflow:ellipsis; }
th { background:#f8fafc; color:#475569; font-size:12px; font-weight:600; }
tr:hover td { background:#fafbff; }
.empty { text-align:center; padding:56px 20px; color:var(--muted); }
.empty-ico { width:54px; height:54px; margin:0 auto 12px; border-radius:16px; background:var(--brand-soft); color:var(--brand); display:flex; align-items:center; justify-content:center; }
.empty b { display:block; color:var(--ink); font-size:15px; margin-bottom:4px; }

/* ---------- 图表 ---------- */
.chart-grid { display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-bottom:16px; }
.chart-wrap { width:100%; overflow-x:auto; }
.chart-wrap svg { display:block; max-width:100%; height:auto; }
.legend { display:flex; flex-wrap:wrap; gap:8px 14px; margin-top:10px; font-size:12px; color:var(--muted); }
.legend i { display:inline-block; width:9px; height:9px; border-radius:3px; margin-right:5px; }
.bar-row { display:flex; align-items:center; gap:10px; margin:10px 0; font-size:12px; }
.bar-row .bar-name { width:110px; flex:0 0 110px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.bar-row .bar-track { flex:1; height:10px; background:#eef2f7; border-radius:99px; overflow:hidden; }
.bar-row .bar-fill { display:block; height:100%; border-radius:99px; background:linear-gradient(90deg,var(--brand),var(--v2)); }
.bar-row .bar-val { width:36px; text-align:right; font-weight:600; }

/* ---------- 弹窗 / Toast ---------- */
.mask { position:fixed; inset:0; background:rgba(15,23,42,.48); backdrop-filter:blur(2px); display:flex; align-items:center; justify-content:center; z-index:60; padding:16px; }
.modal { background:#fff; border-radius:16px; width:min(560px,96vw); max-height:88vh; display:flex; flex-direction:column; box-shadow:0 24px 60px rgba(15,23,42,.25); }
.modal-head { padding:18px 22px; border-bottom:1px solid var(--line); display:flex; align-items:center; justify-content:space-between; }
.modal-head h3 { margin:0; font-size:16px; }
.modal-body { padding:18px 22px; overflow-y:auto; display:grid; gap:12px; }
.modal-foot { padding:14px 22px; border-top:1px solid var(--line); display:flex; justify-content:flex-end; gap:8px; }
.field { display:grid; gap:6px; font-size:13px; }
.field span { font-weight:500; color:#334155; }
.field .req { color:var(--bad); }
.field input,.field textarea,.field select { width:100%; border:1px solid var(--line); border-radius:9px; padding:9px 11px; outline:none; background:#fff; }
.field input:focus,.field textarea:focus,.field select:focus { border-color:var(--brand); box-shadow:0 0 0 3px rgba(79,70,229,.1); }
.field textarea { min-height:78px; resize:vertical; }
.result { background:#0f172a; color:#cbd5e1; padding:12px; border-radius:9px; font:12px/1.5 ui-monospace,Consolas,monospace; max-height:220px; overflow:auto; white-space:pre-wrap; }
.toasts { position:fixed; right:20px; top:20px; z-index:90; display:flex; flex-direction:column; gap:8px; }
.toast { background:#fff; border:1px solid var(--line); border-left:3px solid var(--ok); border-radius:10px; padding:10px 15px; box-shadow:0 10px 30px rgba(15,23,42,.12); font-size:13px; max-width:360px; animation:slidein .2s ease-out; }
.toast.err { border-left-color:var(--bad); }
@keyframes slidein { from { opacity:0; transform:translateX(18px); } }

@media (max-width:920px) {
  .sidebar { width:74px; flex-basis:74px; padding:18px 8px; align-items:center; }
  .brand-name,.brand-sub,.nav-label,.nav-item span,.nav-badge,.side-foot { display:none; }
  .nav-item { justify-content:center; padding:10px; }
  .grid-2,.chart-grid { grid-template-columns:1fr; }
  .content { padding:20px 16px 50px; }
  .topbar { padding:0 16px; }
}
@media (max-width:560px) {
  .hero-stats { gap:12px; }
  .cards { grid-template-columns:1fr; }
  .crumb b { display:none; }
}
'''


APP_JS = r'''(function () {
  'use strict';
  const SPEC = JSON.parse(document.getElementById('app-spec').textContent);
  const DESIGN = SPEC.design || {};
  const FEATURES = SPEC.features || [];
  const featIcon = (key, fallback) => (DESIGN.feature_icons && DESIGN.feature_icons[key]) || fallback || 'layers';
  const THEME = DESIGN.theme || {};
  const PALETTE = [THEME.primary || '#4f46e5', THEME.accent || '#06b6d4',
                   THEME.secondary || '#8b5cf6', '#f59e0b', '#ec4899', '#10b981'];
  const ICONS = {
    home: 'M3 10.5 12 3l9 7.5M5 9.5V20h14V9.5M9.5 20v-6h5v6',
    chart: 'M4 19V5m0 14h16M8 15l4-5 3 3 5-7',
    plus: 'M12 5v14M5 12h14',
    refresh: 'M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7',
    search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Zm5.5-1.5L21 21',
    edit: 'M4 20h4l10-10-4-4L4 16v4Zm12.5-12.5 2-2',
    trash: 'M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13',
    grid: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
    table: 'M3 5h18v14H3zM3 10h18M9 10v9',
    bolt: 'M13 2 4 14h7l-1 8 9-12h-7l1-8Z',
    layers: 'M12 3 2 8l10 5 10-5-10-5ZM2 13l10 5 10-5'
  };
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const icon = (name, size) => `<svg class="icon" width="${size || 16}" height="${size || 16}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="${ICONS[name] || ICONS.layers}"/></svg>`;
  const color = (i) => PALETTE[i % PALETTE.length];

  const state = {
    view: 'dashboard', feature: FEATURES[0] && FEATURES[0].key,
    rows: {}, query: '', filter: '', cardView: false,
    online: false, lastSync: null, modal: null, confirm: null, result: null
  };

  async function api(path, opts) {
    const o = opts || {};
    const r = await fetch(path, {
      method: o.method || 'GET',
      headers: o.body ? {'Content-Type': 'application/json'} : undefined,
      body: o.body ? JSON.stringify(o.body) : undefined
    });
    const text = await r.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { raw: text }; }
    if (!r.ok) throw new Error(data.error || ('HTTP ' + r.status));
    return data;
  }

  function toast(msg, isErr) {
    const el = document.createElement('div');
    el.className = 'toast' + (isErr ? ' err' : '');
    el.textContent = msg;
    document.getElementById('toasts').appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; setTimeout(() => el.remove(), 250); }, 3200);
  }

  function activeFeature() {
    return FEATURES.find((f) => f.key === state.feature) || FEATURES[0] || null;
  }
  function rowsOf(key) { return state.rows[key] || []; }
  function allRows() {
    return FEATURES.flatMap((f) => rowsOf(f.key).map((r) => Object.assign({ __feature: f.key, __label: f.label }, r)));
  }
  function totalCount() { return FEATURES.reduce((n, f) => n + rowsOf(f.key).length, 0); }
  function categoryField(f) {
    return (f.fields || []).find((x) => x.type === 'select' && (x.options || []).length) || null;
  }
  function titleField(f) {
    const fs = f.fields || [];
    return fs.find((x) => x.type === 'text') || fs.find((x) => x.type === 'textarea') || fs.find((x) => x.type === 'select') || null;
  }
  function descField(f) {
    const fs = f.fields || [];
    const tf = titleField(f);
    return fs.find((x) => x !== tf && (x.type === 'textarea' || x.type === 'text')) || null;
  }

  async function refresh(silent) {
    try {
      const lists = await Promise.all(FEATURES.map(async (f) => {
        let d;
        try { d = await api('/api/data/' + encodeURIComponent(f.key)); }
        catch (e) { d = await api('/api/' + encodeURIComponent(f.key)); }
        return [f.key, d.items || []];
      }));
      state.rows = Object.fromEntries(lists);
      state.online = true;
      state.lastSync = new Date().toLocaleTimeString('zh-CN', {hour12: false});
      if (!silent) render();
      else if (state.view === 'dashboard' || state.view === 'charts') renderBody();
    } catch (e) {
      state.online = false;
      if (!silent) { render(); toast('后端连接失败：' + e.message, true); }
    }
  }

  /* ---------- 纯 SVG 图表 ---------- */
  function donutSVG(parts, size) {
    const s = size || 190, r = 68, c = 2 * Math.PI * r, cx = s / 2, cy = s / 2;
    const total = parts.reduce((n, p) => n + p.value, 0) || 1;
    let offset = 0;
    const segs = parts.map((p, i) => {
      const len = (p.value / total) * c;
      const el = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${color(i)}" stroke-width="24" stroke-dasharray="${len.toFixed(1)} ${(c - len).toFixed(1)}" stroke-dashoffset="${(-offset).toFixed(1)}" transform="rotate(-90 ${cx} ${cy})"><title>${esc(p.label)}：${p.value}</title></circle>`;
      offset += len;
      return el;
    }).join('');
    return `<svg viewBox="0 0 ${s} ${s}" width="${s}" height="${s}" role="img" aria-label="占比环形图">
      <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="#eef2f7" stroke-width="24"/>
      ${segs}
      <text x="${cx}" y="${cy - 4}" text-anchor="middle" font-size="26" font-weight="700" fill="#172033">${total}</text>
      <text x="${cx}" y="${cy + 17}" text-anchor="middle" font-size="11" fill="#64748b">总记录</text>
    </svg>`;
  }

  function barSVG(items) {
    const w = 460, rowH = 36, h = Math.max(120, items.length * rowH + 20);
    const max = Math.max(1, ...items.map((x) => x.value));
    const body = items.map((p, i) => {
      const y = 12 + i * rowH, bw = Math.max(2, (p.value / max) * 280);
      return `<text x="4" y="${y + 15}" font-size="12" fill="#475569">${esc(p.label.slice(0, 10))}</text>
        <rect x="128" y="${y + 3}" width="280" height="16" rx="8" fill="#eef2f7"/>
        <rect x="128" y="${y + 3}" width="${bw.toFixed(1)}" height="16" rx="8" fill="${color(i)}"><title>${esc(p.label)}：${p.value}</title></rect>
        <text x="418" y="${y + 15}" font-size="12" font-weight="600" fill="#172033">${p.value}</text>`;
    }).join('');
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" role="img" aria-label="数量柱状图">${body}</svg>`;
  }

  function lineSVG(days) {
    const w = 460, h = 180, pad = 28, max = Math.max(1, ...days.map((d) => d.value));
    const step = (w - pad * 2) / Math.max(1, days.length - 1);
    const pts = days.map((d, i) => [pad + i * step, h - 32 - (d.value / max) * (h - 62)]);
    const line = pts.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join(' ');
    const area = line + ` L ${pts[pts.length - 1][0].toFixed(1)} ${h - 32} L ${pad} ${h - 32} Z`;
    const lineColor = THEME.primary || '#1d4ed8';
    const dots = pts.map((p, i) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3.5" fill="${lineColor}" stroke="#fff" stroke-width="1.5"><title>${days[i].label}：${days[i].value}</title></circle>`).join('');
    const labels = days.filter((_, i) => i % Math.ceil(days.length / 5) === 0).map((d, i) => {
      const idx = days.indexOf(d);
      return `<text x="${pts[idx][0].toFixed(1)}" y="${h - 10}" text-anchor="middle" font-size="10" fill="#94a3b8">${esc(d.label.slice(5))}</text>`;
    }).join('');
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" role="img" aria-label="按日趋势图">
      <defs><linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="${lineColor}" stop-opacity=".26"/><stop offset="100%" stop-color="${lineColor}" stop-opacity="0"/></linearGradient></defs>
      <line x1="${pad}" y1="${h - 32}" x2="${w - pad}" y2="${h - 32}" stroke="#e6eaf2"/>
      <path d="${area}" fill="url(#areaGrad)"/><path d="${line}" fill="none" stroke="${lineColor}" stroke-width="2.4" stroke-linejoin="round"/>
      ${dots}${labels}
    </svg>`;
  }

  function distribution() {
    const map = new Map();
    FEATURES.forEach((f) => {
      const cf = categoryField(f);
      rowsOf(f.key).forEach((r) => {
        const k = cf && r[cf.name] ? String(r[cf.name]) : f.label;
        map.set(k, (map.get(k) || 0) + 1);
      });
    });
    const parts = Array.from(map, ([label, value]) => ({label, value})).sort((a, b) => b.value - a.value);
    const top = parts.slice(0, 6);
    if (parts.length > 6) top.push({label: '其他', value: parts.slice(6).reduce((n, p) => n + p.value, 0)});
    return top;
  }

  function dailyTrend() {
    const days = [];
    const now = new Date();
    for (let i = 13; i >= 0; i--) {
      const d = new Date(now.getTime() - i * 86400000);
      days.push({label: d.toISOString().slice(0, 10), value: 0});
    }
    const idx = new Map(days.map((d) => [d.label, d]));
    allRows().forEach((r) => {
      const raw = r.created_at || r.updated_at || r.date || r.start_time;
      const key = raw ? String(raw).slice(0, 10) : days[days.length - 1].label;
      const hit = idx.get(key);
      if (hit) hit.value += 1;
    });
    return days;
  }

  /* ---------- 页面渲染 ---------- */
  function shellHTML() {
    const f = activeFeature();
    const crumb = state.view === 'dashboard' ? '概览' : (state.view === 'charts' ? '数据可视化' : (f ? f.label : '功能'));
    const nav = FEATURES.map((x) => `<button class="nav-item ${state.view === 'feature' && x.key === state.feature ? 'active' : ''}" data-act="nav-feature" data-key="${esc(x.key)}">${icon(featIcon(x.key, 'layers'))}<span>${esc(x.label)}</span><span class="nav-badge">${rowsOf(x.key).length}</span></button>`).join('');
    return `<div class="shell">
      <aside class="sidebar">
        <div class="brand"><div class="brand-mark">${icon('bolt', 20)}</div><div><div class="brand-name">${esc(SPEC.project.name)}</div><div class="brand-sub">${esc(DESIGN.brand_tagline || 'AI 设计 · 可视化工作台')}</div></div></div>
        <div class="nav-label">工作区</div>
        <nav class="nav">
          <button class="nav-item ${state.view === 'dashboard' ? 'active' : ''}" data-act="nav" data-view="dashboard">${icon('home')}<span>概览</span></button>
          <button class="nav-item ${state.view === 'charts' ? 'active' : ''}" data-act="nav" data-view="charts">${icon('chart')}<span>数据可视化</span></button>
        </nav>
        <div class="nav-label">功能模块</div>
        <nav class="nav">${nav}</nav>
        <div class="side-foot">本地运行 · SQLite 持久化<br>由 DesignSpec 自动生成 · ${esc(SPEC.version)}</div>
      </aside>
      <div class="main">
        <header class="topbar">
          <div class="crumb">${esc(SPEC.project.name)} <span>/</span> <b>${esc(crumb)}</b></div>
          <div class="top-actions">
            <span class="live-dot ${state.online ? '' : 'off'}">${state.online ? '数据已同步' : '未连接'}${state.lastSync ? ' · ' + state.lastSync : ''}</span>
            <button class="btn icon-btn" data-act="refresh" title="刷新">${icon('refresh')}</button>
            ${state.view === 'feature' && f ? `<button class="btn primary" data-act="add">${icon('plus')} 新增</button>` : ''}
          </div>
        </header>
        <main class="content" id="feature-body">${bodyHTML()}</main>
      </div>
    </div>`;
  }

  function bodyHTML() {
    if (state.view === 'charts') return chartsHTML();
    if (state.view === 'feature' && activeFeature()) return featureHTML(activeFeature());
    return dashboardHTML();
  }

  function dashboardHTML() {
    const total = totalCount();
    const kpis = FEATURES.map((f, i) => {
      const n = rowsOf(f.key).length;
      const pct = total ? Math.round((n / total) * 100) : 0;
      return `<div class="card kpi"><div class="kpi-top"><div class="kpi-ico" style="color:${color(i)};background:${color(i)}18">${icon('layers')}</div><span class="pill muted">${pct}%</span></div>
        <div class="kpi-label">${esc((DESIGN.kpi_labels && DESIGN.kpi_labels[f.key]) || f.label)}</div><div class="kpi-val">${n}</div><div class="kpi-bar"><i style="width:${pct}%;background:${color(i)}"></i></div></div>`;
    }).join('');
    const parts = distribution();
    const recent = allRows().sort((a, b) => String(b.created_at || b.updated_at || '') .localeCompare(String(a.created_at || a.updated_at || ''))).slice(0, 7);
    const tl = recent.length ? recent.map((r) => {
      const f = FEATURES.find((x) => x.key === r.__feature);
      const tf = f && titleField(f);
      const name = tf && r[tf.name] ? r[tf.name] : ('#' + r.id);
      return `<div class="tl-item"><span class="tl-dot"></span><div class="tl-main"><b>${esc(name)}</b><span>${esc(r.__label)} · ${esc(r.created_at || r.updated_at || ('ID ' + r.id))}</span></div></div>`;
    }).join('') : '<div class="muted">暂无记录，点击右上角「新增」或进入功能模块创建第一条数据。</div>';
    const quick = FEATURES.map((f, i) => `<div class="card quick" data-act="nav-feature" data-key="${esc(f.key)}">
      <div class="kpi-ico" style="color:${color(i)};background:${color(i)}18">${icon(featIcon(f.key, 'bolt'))}</div>
      <h3>${esc(f.label)}</h3><p>${esc(f.desc || '管理该模块的数据与业务动作')}</p>
      <div style="margin-top:10px"><span class="pill">${rowsOf(f.key).length} 条记录 · 进入 →</span></div></div>`).join('');
    return `<section class="hero">
        <div><h1>${esc(DESIGN.hero_title || SPEC.project.name)}</h1><p>${esc(DESIGN.hero_subtitle || SPEC.project.goal || '由 DesignSpec 自动生成的可运行应用，覆盖全部功能模块与数据可视化。')}</p></div>
        <div class="hero-stats"><div class="hero-stat"><b>${FEATURES.length}</b><span>功能模块</span></div>
          <div class="hero-stat"><b>${total}</b><span>数据记录</span></div>
          <div class="hero-stat"><b>${FEATURES.reduce((n, f) => n + (f.actions || []).length, 0)}</b><span>业务动作</span></div></div>
      </section>
      <div class="kpi-grid">${kpis}</div>
      <div class="grid-2">
        <div class="card panel"><h3 class="panel-title">数据分布 ${icon('chart')}</h3><div style="display:flex;gap:18px;align-items:center;flex-wrap:wrap">
          <div>${donutSVG(parts)}</div><div class="legend">${parts.map((p, i) => `<div><i style="background:${color(i)}"></i>${esc(p.label)} <b>${p.value}</b></div>`).join('') || '<span class="muted">暂无数据</span>'}</div></div></div>
        <div class="card panel"><h3 class="panel-title">最近动态 ${icon('bolt')}</h3><div class="timeline">${tl}</div></div>
      </div>
      <div class="sec-head"><div><h2>功能模块</h2><p>点击任一模块进入数据管理与业务操作</p></div></div>
      <div class="quick-grid">${quick}</div>`;
  }

  function featureHTML(f) {
    const cf = categoryField(f);
    const tf = titleField(f);
    const df = descField(f);
    const q = state.query.trim().toLowerCase();
    let rows = rowsOf(f.key).filter((r) => {
      if (state.filter && cf && String(r[cf.name] || '') !== state.filter) return false;
      if (!q) return true;
      return Object.values(r).some((v) => String(v == null ? '' : v).toLowerCase().includes(q));
    });
    const filterOpts = cf ? Array.from(new Set(rowsOf(f.key).map((r) => r[cf.name]).filter(Boolean))).map((v) => `<option value="${esc(v)}" ${state.filter === String(v) ? 'selected' : ''}>${esc(v)}</option>`).join('') : '';
    const actions = (f.actions || []).map((a) => `<button class="btn action-btn" data-act="action" data-key="${esc(a.key)}" title="${esc(a.desc || (a.method + ' ' + a.path))}">${icon('bolt')} ${esc(a.label)}</button>`).join('');
    const toolbar = `<div class="toolbar">
      <div class="search">${icon('search')}<input id="q" type="search" placeholder="搜索 ${esc(f.label)}…" value="${esc(state.query)}"></div>
      ${cf ? `<select id="filter"><option value="">全部${esc(cf.label)}</option>${filterOpts}</select>` : ''}
      <div class="seg"><button class="${state.cardView ? 'active' : ''}" data-act="view-cards">${icon('grid')} 卡片</button><button class="${!state.cardView ? 'active' : ''}" data-act="view-table">${icon('table')} 表格</button></div>
      <span class="muted" style="margin-left:auto">共 ${rows.length} 条</span>${actions}
    </div>`;
    const rowActions = (r) => (f.actions || []).filter((a) => a.method === 'PUT' || a.method === 'DELETE')
      .map((a) => `<button class="btn sm action-btn" data-act="row-action" data-key="${esc(a.key)}" data-id="${esc(r.id)}" title="${esc(a.method + ' ' + a.path)}">${icon('bolt')} ${esc(a.label)}</button>`).join('');
    const rowBtns = (r) => `<button class="btn sm" data-act="edit" data-id="${esc(r.id)}">${icon('edit')} 编辑</button><button class="btn sm" data-act="del" data-id="${esc(r.id)}">${icon('trash')} 删除</button>${rowActions(r)}`;
    let body;
    if (!rows.length) {
      body = `<div class="card empty"><div class="empty-ico">${icon('layers', 24)}</div><b>${q || state.filter ? '没有匹配的数据' : '还没有数据'}</b><div>${q || state.filter ? '试试清空搜索或筛选条件' : '点击右上角「新增」创建第一条记录'}</div></div>`;
    } else if (state.cardView) {
      body = `<div class="cards">${rows.map((r) => {
        const chips = (f.fields || []).filter((x) => x !== tf && x !== df && x.type !== 'password' && r[x.name] != null && r[x.name] !== '').slice(0, 4)
          .map((x) => `<span class="chip">${esc(x.label)}：${esc(r[x.name])}</span>`).join('');
        const badge = cf && r[cf.name] ? `<span class="pill">${esc(r[cf.name])}</span>` : '';
        return `<div class="card item-card"><div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start">
          <h3>${esc(tf && r[tf.name] ? r[tf.name] : ('#' + r.id))}</h3>${badge}</div>
          ${df && r[df.name] ? `<p class="item-desc">${esc(r[df.name])}</p>` : ''}
          <div class="item-meta">${chips}</div><div class="item-foot">${rowBtns(r)}</div></div>`;
      }).join('')}</div>`;
    } else {
      const cols = [{name: 'id', label: 'ID'}].concat(f.fields || []);
      body = `<div class="card table-wrap"><table><thead><tr>${cols.map((c) => `<th>${esc(c.label)}</th>`).join('')}<th>操作</th></tr></thead><tbody>
        ${rows.map((r) => `<tr>${cols.map((c) => `<td>${c.type === 'password' ? '******' : esc(r[c.name])}</td>`).join('')}<td>${rowBtns(r)}</td></tr>`).join('')}
        </tbody></table></div>`;
    }
    const tip = (DESIGN.feature_tips && DESIGN.feature_tips[f.key]) || '';
    return `<div class="sec-head"><div><h2>${esc(f.label)}</h2><p>${esc(tip || f.desc || '查看、搜索与维护该模块的数据')}</p></div><span class="pill">${esc(f.entity)}</span></div>${toolbar}${body}`;
  }

  function chartsHTML() {
    const feats = FEATURES.map((f, i) => ({label: f.label, value: rowsOf(f.key).length, i})).sort((a, b) => b.value - a.value);
    const parts = distribution();
    const days = dailyTrend();
    let numField = null, numOwner = null;
    FEATURES.forEach((f) => { if (!numField) { const n = (f.fields || []).find((x) => x.type === 'number'); if (n) { numField = n; numOwner = f; } } });
    const leaders = numOwner ? rowsOf(numOwner.key).filter((r) => typeof r[numField.name] === 'number')
      .sort((a, b) => b[numField.name] - a[numField.name]).slice(0, 6)
      .map((r) => ({label: String(titleField(numOwner) && r[titleField(numOwner).name] || ('#' + r.id)), value: r[numField.name]})) : [];
    const maxLead = Math.max(1, ...leaders.map((x) => x.value));
    return `<div class="sec-head"><div><h2>数据可视化</h2><p>基于真实数据实时生成 · 共 ${totalCount()} 条记录，覆盖 ${FEATURES.length} 个模块</p></div>
      <button class="btn" data-act="refresh">${icon('refresh')} 刷新数据</button></div>
      <div class="chart-grid">
        <div class="card panel"><h3 class="panel-title">各模块记录数</h3><div class="chart-wrap">${barSVG(feats)}</div></div>
        <div class="card panel"><h3 class="panel-title">${esc((DESIGN.chart_titles && DESIGN.chart_titles.distribution) || '分类分布')}</h3><div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap">
          ${donutSVG(parts)}<div class="legend">${parts.map((p, i) => `<div><i style="background:${color(i)}"></i>${esc(p.label)} <b>${p.value}</b></div>`).join('') || '<span class="muted">暂无数据</span>'}</div></div></div>
      </div>
      <div class="chart-grid">
        <div class="card panel"><h3 class="panel-title">${esc((DESIGN.chart_titles && DESIGN.chart_titles.trend) || '近 14 天新增趋势')}</h3><div class="chart-wrap">${lineSVG(days)}</div></div>
        <div class="card panel"><h3 class="panel-title">${numField ? esc(numOwner.label + ' · ' + numField.label + '排行') : '数据概览'}</h3>
          ${leaders.length ? leaders.map((x) => `<div class="bar-row"><span class="bar-name" title="${esc(x.label)}">${esc(x.label)}</span>
            <span class="bar-track"><span class="bar-fill" style="width:${(x.value / maxLead * 100).toFixed(1)}%"></span></span><span class="bar-val">${esc(x.value)}</span></div>`).join('')
            : '<div class="muted">当前规格中没有数值型字段，可查看上方分布与趋势图。</div>'}</div>
      </div>`;
  }

  function fieldInput(f, v) {
    const val = v == null ? '' : v;
    if (f.type === 'textarea') return `<textarea name="${esc(f.name)}">${esc(val)}</textarea>`;
    if (f.type === 'select') {
      const opts = (f.options || []).map((o) => `<option value="${esc(o)}" ${String(o) === String(val) ? 'selected' : ''}>${esc(o)}</option>`).join('');
      return `<select name="${esc(f.name)}">${opts}</select>`;
    }
    if (f.type === 'checkbox') return `<input type="checkbox" name="${esc(f.name)}" ${val ? 'checked' : ''}>`;
    const type = f.type === 'number' ? 'number' : (f.type === 'date' ? 'date' : (f.type === 'datetime' ? 'datetime-local' : (f.type === 'password' ? 'password' : 'text')));
    return `<input type="${type}" name="${esc(f.name)}" value="${esc(val)}">`;
  }

  function modalHTML() {
    const m = state.modal;
    if (!m) return '';
    const f = m.feature;
    const a = m.action;
    const rows = rowsOf(f.key);
    const targetSelect = a && (a.method === 'PUT' || a.method === 'DELETE')
      ? `<label class="field"><span>目标记录 <b class="req">*</b></span><select name="id">
           <option value="">请选择要${a.method === 'DELETE' ? '删除/取消' : '修改'}的记录</option>
           ${rows.map((r) => `<option value="${esc(r.id)}" ${String(m.targetId || '') === String(r.id) ? 'selected' : ''}>#${esc(r.id)} ${esc((f.fields || []).filter((x) => x.type === 'text' || x.type === 'textarea').map((x) => r[x.name]).filter(Boolean).join(' · ') || '')}</option>`).join('')}
         </select></label>`
      : '';
    const body = a
      ? `<div class="muted">业务动作：<b>${esc(a.label)}</b>（${esc(a.method)} ${esc(a.path)}）</div>
         ${targetSelect}
         ${(f.fields || []).length ? '<div class="sec-head" style="margin:4px 0"><div><b>' + (a.method === 'DELETE' ? '可选匹配条件' : '参数') + '</b></div></div>' + (f.fields || []).map((x) => `<label class="field"><span>${esc(x.label)}</span>${fieldInput(x, m.row ? m.row[x.name] : '')}</label>`).join('') : ''}
         ${m.result ? `<pre class="result">${esc(m.result)}</pre>` : ''}`
      : (f.fields || []).map((x) => `<label class="field"><span>${esc(x.label)}${x.required ? ' <b class="req">*</b>' : ''}</span>${fieldInput(x, m.row ? m.row[x.name] : '')}</label>`).join('');
    return `<div class="mask" data-act="mask-close"><div class="modal" data-stop="1">
      <div class="modal-head"><h3>${esc(m.title)}</h3><button class="btn icon-btn" data-act="close-modal">✕</button></div>
      <form id="modal-form" class="modal-body">${body}</form>
      <div class="modal-foot"><button class="btn" data-act="close-modal">${a ? '关闭' : '取消'}</button>
        ${a ? (m.result ? '' : `<button class="btn primary" data-act="run-action">${icon('bolt')} 执行${esc(a.label)}</button>`) : '<button class="btn primary" data-act="save">保存</button>'}</div>
    </div></div>`;
  }

  function confirmHTML() {
    if (!state.confirm) return '';
    return `<div class="mask" data-act="mask-close"><div class="modal" data-stop="1" style="width:min(420px,96vw)">
      <div class="modal-head"><h3>确认操作</h3></div>
      <div class="modal-body"><div>${esc(state.confirm.text)}</div></div>
      <div class="modal-foot"><button class="btn" data-act="close-confirm">取消</button><button class="btn danger" data-act="confirm-yes">确认删除</button></div>
    </div></div>`;
  }

  function render() {
    document.getElementById('app').innerHTML = shellHTML();
    document.getElementById('modal-root').innerHTML = modalHTML() + confirmHTML();
  }
  function renderBody() {
    const el = document.getElementById('feature-body');
    if (el) el.innerHTML = bodyHTML();
    const top = document.querySelector('.topbar');
    if (top) top.innerHTML = shellHTML().match(/<header class="topbar">([\s\S]*?)<\/header>/)[1];
  }

  function formBody(form, f) {
    const body = {};
    (f.fields || []).forEach((x) => {
      const el = form.querySelector('[name="' + x.name + '"]');
      if (!el) return;
      if (x.type === 'checkbox') body[x.name] = el.checked ? 1 : 0;
      else if (x.type === 'number') body[x.name] = el.value === '' ? null : Number(el.value);
      else body[x.name] = el.value;
    });
    return body;
  }

  async function save() {
    const m = state.modal;
    if (!m || m.action) return;
    const form = document.getElementById('modal-form');
    const body = formBody(form, m.feature);
    for (const f of (m.feature.fields || [])) {
      if (f.required && (body[f.name] == null || body[f.name] === '')) { toast('请填写必填项：' + f.label, true); return; }
    }
    try {
      if (m.row) {
        await api('/api/' + encodeURIComponent(m.feature.key) + '/' + encodeURIComponent(m.row.id), {method: 'PUT', body});
        toast('已保存修改');
      } else {
        await api('/api/' + encodeURIComponent(m.feature.key), {method: 'POST', body});
        toast('已新增记录');
      }
      state.modal = null;
      render();
      await refresh(true);
      render();
    } catch (e) { toast('保存失败：' + e.message, true); }
  }

  async function runAction(key, targetId) {
    const f = activeFeature();
    const a = (f.actions || []).find((x) => x.key === key);
    if (!a) return;
    if (a.method === 'GET') {
      try {
        const data = await api(a.path);
        state.modal = {feature: f, action: a, title: a.label, result: JSON.stringify(data, null, 2)};
        toast('动作已执行：' + a.label);
        render();
      } catch (e) { toast('执行失败：' + e.message, true); }
    } else {
      state.modal = {feature: f, action: a, title: a.label, row: null, targetId: targetId || '', result: null};
      render();
    }
  }

  async function submitAction() {
    const m = state.modal;
    if (!m || !m.action) return;
    const a = m.action;
    const form = document.getElementById('modal-form');
    const body = formBody(form, m.feature);
    const idEl = form.querySelector('[name="id"]');
    const id = idEl ? idEl.value : '';
    if (a.method === 'PUT' || a.method === 'DELETE') {
      if (!id) { toast('请先选择目标记录', true); return; }
      body.id = id;
    } else {
      for (const f of (m.feature.fields || [])) {
        if (f.required && (body[f.name] == null || body[f.name] === '')) { toast('请填写必填项：' + f.label, true); return; }
      }
    }
    try {
      const data = await api(a.path, {method: a.method, body});
      if (data && data.ok === false) throw new Error(data.error || '执行失败');
      toast(a.label + '成功');
      state.modal = null;
      render();
      await refresh(true);
      render();
    } catch (e) { toast(a.label + '失败：' + e.message, true); }
  }

  document.addEventListener('click', async (e) => {
    const t = e.target.closest('[data-act]');
    if (!t) return;
    const act = t.dataset.act;
    if (act === 'mask-close' && e.target !== t) return;
    if (act === 'nav') { state.view = t.dataset.view; state.query = ''; state.filter = ''; render(); }
    else if (act === 'nav-feature') { state.view = 'feature'; state.feature = t.dataset.key; state.query = ''; state.filter = ''; render(); }
    else if (act === 'refresh') { await refresh(true); render(); toast('数据已刷新'); }
    else if (act === 'view-cards') { state.cardView = true; renderBody(); }
    else if (act === 'view-table') { state.cardView = false; renderBody(); }
    else if (act === 'add') { state.modal = {feature: activeFeature(), row: null, title: '新增 ' + activeFeature().label}; render(); }
    else if (act === 'edit') {
      const f = activeFeature(); const row = rowsOf(f.key).find((r) => String(r.id) === String(t.dataset.id));
      if (row) { state.modal = {feature: f, row, title: '编辑 ' + f.label}; render(); }
    }
    else if (act === 'del') {
      const f = activeFeature();
      state.confirm = {key: f.key, id: t.dataset.id, text: '确定删除「' + f.label + '」中 ID 为 ' + t.dataset.id + ' 的记录吗？此操作不可撤销。'};
      render();
    }
    else if (act === 'confirm-yes') {
      try {
        await api('/api/' + encodeURIComponent(state.confirm.key) + '/' + encodeURIComponent(state.confirm.id), {method: 'DELETE'});
        toast('已删除'); state.confirm = null; render(); await refresh(true); render();
      } catch (err) { toast('删除失败：' + err.message, true); }
    }
    else if (act === 'close-confirm') { state.confirm = null; render(); }
    else if (act === 'close-modal') { state.modal = null; render(); }
    else if (act === 'mask-close') { state.modal = null; state.confirm = null; render(); }
    else if (act === 'save') { await save(); }
    else if (act === 'action') { await runAction(t.dataset.key); }
    else if (act === 'row-action') {
      const f = activeFeature();
      const a = (f.actions || []).find((x) => x.key === t.dataset.key);
      if (a) await runAction(a.key, t.dataset.id);
    }
    else if (act === 'run-action') { await submitAction(); }
  });

  document.addEventListener('input', (e) => {
    if (e.target.id === 'q') {
      state.query = e.target.value;
      const el = document.getElementById('feature-body');
      if (el) el.innerHTML = featureHTML(activeFeature());
      const next = document.getElementById('q');
      if (next) { next.focus(); next.setSelectionRange(next.value.length, next.value.length); }
    }
  });
  document.addEventListener('change', (e) => {
    if (e.target.id === 'filter') { state.filter = e.target.value; renderBody(); }
  });
  document.addEventListener('submit', (e) => {
    if (e.target.id === 'modal-form') { e.preventDefault(); if (state.modal && state.modal.action) submitAction(); else save(); }
  });

  render();
  refresh(false);
  setInterval(() => refresh(true), 15000);
})();
'''
