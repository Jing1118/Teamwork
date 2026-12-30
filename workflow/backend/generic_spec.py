"""generic_spec.py — 通用 AI 需求分析 → 功能规格（任意领域）

与 v11 的 `design_spec.py` 的区别：
  · v11：规则识别，只支持“个人小助手”的固定功能（记录/分类/统计/提醒/导出）；
  · v12：调用真实大模型，把任意 SRS 转成“通用 CRUD 应用”的功能规格：
        features[]（key/label/entity/fields/actions）
        entities[]（建表）
    再由 generic_codegen 生成可运行工程。

没有真实模型时不要走这里：main.py 会回退到 v11 的模板路径。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

VALID_TYPES = {"text", "textarea", "number", "select", "date", "datetime", "checkbox", "password"}
VALID_ARCHETYPES = {"card_feed", "kanban_ticket", "calendar_booking", "saas_admin"}
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _infer_design_profile(title: str, features: List[Dict[str, Any]],
                          raw_profile: Optional[dict] = None) -> Dict[str, Any]:
    """根据项目名称与功能结构推理贴近市面成熟产品的界面形态（不靠换颜色区分，而是按产品原型选型）。"""
    rp = raw_profile if isinstance(raw_profile, dict) else {}
    joined = " ".join(
        [str(title or "")]
        + [str(f.get("key") or "") + " " + str(f.get("label") or "") + " " + str(f.get("desc") or "")
           for f in (features or [])]
    ).lower()

    archetype = str(rp.get("archetype") or "").strip().lower()
    if archetype not in VALID_ARCHETYPES:
        if any(k in joined for k in ("报修", "工单", "巡检", "维修", "任务", "缺陷", "bug", "kanban", "ticket", "issue", "招聘", "项目协作", "repair")):
            archetype = "kanban_ticket"
        elif any(k in joined for k in ("会议室", "预约", "排班", "日程", "挂号", "预订", "场地", "booking", "schedule", "calendar")):
            archetype = "calendar_booking"
        elif any(k in joined for k in ("社团", "活动", "报名", "图书", "借阅", "馆藏", "书店", "商城", "商品", "电商", "点餐", "外卖", "课程", "社区", "论坛", "博客", "电影", "演出", "二手", "book", "activity", "shop", "course")):
            archetype = "card_feed"
        else:
            archetype = "saas_admin"

    defaults = {
        "card_feed": {
            "benchmark": "对标豆瓣 / Eventbrite / 小红书等成熟内容与活动门户",
            "layout_mode": "top_bar",
            "primary_view": "cards",
            "view_label": "精选卡片视图",
            "hero_tagline": "顶部导航 + 分类筛选 + 富信息业务卡片流与快捷操作",
        },
        "kanban_ticket": {
            "benchmark": "对标 Jira / Linear / 飞书项目工单看板",
            "layout_mode": "pro_sidebar",
            "primary_view": "kanban",
            "view_label": "状态看板视图",
            "hero_tagline": "按处理状态分列泳道看板 + 优先级徽标与一键流转",
        },
        "calendar_booking": {
            "benchmark": "对标飞书会议室 / 钉钉日程预约平台",
            "layout_mode": "pro_sidebar",
            "primary_view": "schedule",
            "view_label": "资源排期视图",
            "hero_tagline": "空间资源可用状态卡片 + 预约日程流与一键审批",
        },
        "saas_admin": {
            "benchmark": "对标 Ant Design Pro / 飞书企业管理后台",
            "layout_mode": "pro_sidebar",
            "primary_view": "table",
            "view_label": "专业台账视图",
            "hero_tagline": "指标概览 + 多维筛选工具栏 + 现代数据台账与交互图表",
        },
    }[archetype]

    layout_mode = str(rp.get("layout_mode") or "").strip().lower()
    if layout_mode not in ("top_bar", "pro_sidebar"):
        layout_mode = defaults["layout_mode"]
    primary_view = str(rp.get("primary_view") or "").strip().lower()
    if primary_view not in ("cards", "kanban", "schedule", "table"):
        primary_view = defaults["primary_view"]

    return {
        "archetype": archetype,
        "benchmark": str(rp.get("benchmark") or defaults["benchmark"])[:80],
        "layout_mode": layout_mode,
        "primary_view": primary_view,
        "view_label": str(rp.get("view_label") or defaults["view_label"])[:24],
        "hero_tagline": str(rp.get("hero_tagline") or defaults["hero_tagline"])[:100],
    }


def _infer_action_inputs(act: Dict[str, Any], fields: List[Dict[str, Any]]) -> List[str]:
    """为每个业务动作明确最小化入参字段列表，前后端共用，避免把全表字段硬塞进简单按钮。"""
    raw_in = act.get("inputs")
    fnames = [str(f.get("name")) for f in (fields or []) if f.get("name")]
    if isinstance(raw_in, list):
        valid = [str(x).strip() for x in raw_in if str(x).strip() in fnames]
        if valid or len(raw_in) == 0:
            return valid
    path = str(act.get("path") or "")
    low_path = path.lower()
    method = str(act.get("method") or "GET").upper()
    label = str(act.get("label") or "")
    placeholders = set(re.findall(r"<([^>]+)>", path))
    non_ph = [n for n in fnames if n not in placeholders]
    is_query = (
        method == "GET"
        or any(k in low_path for k in ("/search", "/detail", "/mine", "/summary", "/available", "/query", "/list"))
        or any(k in label for k in ("查询", "搜索", "检索", "查找", "汇总", "统计", "详情", "我的", "查看可用"))
    )
    if is_query:
        # 查询动作只需 1~3 个核心筛选字段（名称/编号/状态/买家/作者/楼层/行业），避免堆砌全表字段
        picks = [n for n in non_ph if any(k in n for k in (
            "status", "category", "title", "name", "keyword", "lab", "room",
            "student", "buyer", "author", "floor", "industry", "code", "device", "customer", "metric"
        ))]
        return (picks or non_ph)[:3]
    if method == "DELETE" or any(k in label for k in ("取消", "删除", "归还", "已读", "通过", "验收", "完成", "关闭", "确认", "已售出", "售出", "签约", "整改")):
        # 状态流转/单记录动作优先只需备注/意见/结论或无额外输入（仅靠路径 <id> 即可执行）
        if placeholders:
            extra = [n for n in non_ph if any(k in n for k in ("comment", "note", "reason", "result", "conclusion", "student_id"))]
            return extra[:2]
    if any(k in label for k in ("登录", "注册")):
        auth_f = [n for n in non_ph if not re.match(r"^(role|status|department)$", n, re.I)]
        return auth_f[:3] or non_ph[:2]
    return non_ph[:6]


def _domain_select_options(key: str, label: str, field_label: str) -> List[str]:
    """按具体业务领域与字段名返回贴合真实产品的下拉枚举选项（避免图书/会议室出现“待处理”）。"""
    ctx = (str(key or "") + " " + str(label or "") + " " + str(field_label or "")).lower()
    if any(k in field_label for k in ("紧急", "优先级")):
        return ["高", "中", "低"]
    if any(k in ctx for k in ("会议室", "场地", "空间", "meeting_room")):
        return ["可预约", "使用中", "维护中"]
    if any(k in ctx for k in ("审批", "预约", "booking", "approval")):
        return ["待审批", "已通过", "已取消"]
    if any(k in ctx for k in ("借阅", "借书", "borrow")):
        return ["借阅中", "已归还", "已逾期"]
    if any(k in ctx for k in ("商机",)):
        return ["待跟进", "报价中", "已签约", "已流失"]
    if key == "order" or any(k in ctx for k in ("订单", "交易")):
        return ["待支付", "已支付", "已完成", "已取消"]
    if key == "book_listing" or any(k in ctx for k in ("卖书", "书摊", "出售图书")):
        return ["在售", "已售出", "已下架"]
    if any(k in ctx for k in ("图书", "馆藏", "书目", "二手书")) or key == "book":
        return ["可借阅", "已借出", "已下架"]
    if any(k in ctx for k in ("缺陷", "bug", "issue")):
        return ["待修复", "修复中", "待验收", "已关闭"]
    if any(k in ctx for k in ("任务", "迭代", "sprint", "task")):
        return ["待开发", "进行中", "测试中", "已完成"]
    if any(k in ctx for k in ("报修", "工单", "维修", "repair")):
        return ["待受理", "维修中", "已完成", "已取消"]
    if any(k in ctx for k in ("设备", "仪器", "资产", "equipment")):
        return ["正常运行", "待维修", "已报废"]
    if any(k in ctx for k in ("巡检", "inspection")):
        return ["正常", "发现隐患", "已整改"]
    if any(k in ctx for k in ("报名", "registration")):
        return ["已报名", "已取消"]
    if any(k in ctx for k in ("社团", "活动", "activity")):
        return ["报名中", "进行中", "已结束", "已取消"]
    if any(k in ctx for k in ("签到", "checkin")):
        return ["已签到", "未签到"]
    if any(k in ctx for k in ("通知", "消息", "notice", "notification")):
        return ["未读", "已读"]
    if any(k in ctx for k in ("客户", "crm", "customer")):
        return ["潜在客户", "跟进中", "已签约", "已流失"]
    if key == "dashboard" or any(k in ctx for k in ("看板", "业绩", "仪表盘", "统计", "dashboard")):
        return ["进行中", "已达标", "需关注"]
    return ["待处理", "进行中", "已完成", "已取消"]


def _realistic_text_sample(tbl: str, field_name: str, field_label: str, title: str, idx: int) -> str:
    """按字段语义优先（再结合实体）生成贴合真实产品的中文样例值。"""
    fctx = (field_name + " " + field_label).lower()
    if any(k in fctx for k in ("楼层", "floor", "地点", "location")):
        return ["8F 中区", "10F 西区", "实验楼 A205"][idx % 3]
    if any(k in fctx for k in ("人", "买家", "buyer", "owner", "applicant", "reporter", "borrower", "contact", "approver", "engineer", "inspector", "recipient")):
        return ["张明远", "林思琪", "王建华"][idx % 3]
    if any(k in fctx for k in ("部门", "department")):
        return ["产品研发部", "实验教学中心", "企业运营部"][idx % 3]
    if any(k in fctx for k in ("编号", "code", "asset")):
        return ["LAB-2026-001", "LAB-2026-002", "LAB-2026-003"][idx % 3]
    if any(k in fctx for k in ("isbn",)):
        return ["978-7-111-54493-7", "978-7-536-69293-0", "978-7-111-40701-0"][idx % 3]
    if any(k in fctx for k in ("作者", "author")):
        return ["Randal E. Bryant", "刘慈欣", "Thomas H. Cormen"][idx % 3]
    if any(k in fctx for k in ("书名", "book_title")):
        return ["深入理解计算机系统", "三体全集", "算法导论"][idx % 3]
    if any(k in fctx for k in ("实验室", "lab")):
        return ["电子信息工程实验室 205", "生物化工实验室 108", "智能控制实验室 302"][idx % 3]
    if any(k in fctx for k in ("设备", "仪器", "equipment", "device")):
        return ["高精度数字示波器", "高速冷冻离心机", "傅里叶红外光谱仪"][idx % 3]
    if any(k in fctx for k in ("故障", "fault")):
        return ["开机后屏幕无信号输出，需排查电源模块", "高转速运行存在异常震动，需校准轴承", "传感器读数漂移，需重新标定"][idx % 3]
    if any(k in fctx for k in ("会议室", "room")):
        return ["启航大会议室", "极客讨论室 A", "星辰多功能厅"][idx % 3]
    if any(k in fctx for k in ("客户", "customer", "公司")):
        return ["星云智能科技有限公司", "华创数字能源集团", "蓝鲸数据服务有限公司"][idx % 3]
    if any(k in fctx for k in ("行业", "industry", "category", "分类")):
        if any(k in (tbl + title) for k in ("book", "图书")):
            return ["计算机科学", "科幻文学", "人工智能"][idx % 3]
        return ["人工智能", "智能制造", "企业服务"][idx % 3]
    if any(k in fctx for k in ("指标", "metric")):
        return ["本月新增活跃客户数", "季度商机签约转化率(%)", "客户续约满意度评分"][idx % 3]
    if any(k in fctx for k in ("缺陷", "bug")):
        return ["高并发下单偶发重复扣库存", "导出报表时中文文件名乱码", "弱网环境下登录态未及时刷新"][idx % 3]
    if any(k in fctx for k in ("订单", "商机")):
        return ["年度智慧园区升级采购项目", "企业数据中台订阅服务", "AI 客服坐席扩容订单"][idx % 3]
    if any(k in fctx for k in ("通知", "notice")) or tbl == "notice":
        if any(k in fctx for k in ("内容", "content", "desc")):
            return ["您报名的活动将于明日 09:00 准时开始，请提前签到入场。", "活动地点已调整至实验楼 A205，请注意查收。", "您提交的申请已审核通过，欢迎按时参加。"][idx % 3]
        return ["活动即将开始提醒", "活动地点变更通知", "报名审核通过通知"][idx % 3]
    if any(k in fctx for k in ("备注", "remark", "描述", "description", "内容", "content")):
        return ["按标准业务流程核验通过，各项指标符合要求。", "已与相关负责人确认排期细节，按计划推进。", "需重点关注交付时间节点与质量复核。"][idx % 3]
    if any(k in fctx for k in ("任务", "活动", "标题", "title", "主题", "topic")):
        if any(k in (title + tbl) for k in ("会议", "booking", "approval", "预约", "审批")):
            return ["Q4 产品架构评审会", "研发迭代启动同步会", "客户成功复盘例会"][idx % 3]
        if any(k in (title + tbl) for k in ("活动", "社团", "activity", "registration")):
            return ["AI 创新实验室招新宣讲", "Python 工程实战工作坊", "开源硬件创客沙龙"][idx % 3]
        if any(k in (title + tbl) for k in ("订单", "order", "商机")):
            return ["年度智慧园区升级采购项目", "企业数据中台订阅服务", "AI 客服坐席扩容订单"][idx % 3]
        return ["实现订单幂等校验与防重提交", "上线看板状态流转功能", "完善自动化回归测试覆盖"][idx % 3]
    return "%s样例 %d" % (field_label[:8], idx + 1)


def _infer_seed_data(title: str, entities: List[Dict[str, Any]],
                     raw_seeds: Optional[dict] = None) -> Dict[str, List[Dict[str, Any]]]:
    """生成贴合业务领域的初始样例数据（供首次启动落库），让成品一打开即像真实在线产品。"""
    valid_tables = {str(e.get("table") or e.get("name")): list(e.get("fields") or [])
                    for e in (entities or []) if isinstance(e, dict)}
    out: Dict[str, List[Dict[str, Any]]] = {}
    if isinstance(raw_seeds, dict):
        for tbl, rows in raw_seeds.items():
            if tbl not in valid_tables or not isinstance(rows, list):
                continue
            fset = {f.get("name") for f in valid_tables[tbl] if f.get("name")}
            cleaned = []
            for r in rows[:5]:
                if isinstance(r, dict):
                    item = {k: v for k, v in r.items() if k in fset and v is not None}
                    if item:
                        cleaned.append(item)
            if cleaned:
                out[tbl] = cleaned
    for tbl, fields in valid_tables.items():
        if tbl in out:
            continue
        fnames = [str(f.get("name")) for f in fields if f.get("name")]
        if "password" in fnames:
            continue  # 账号表已有默认管理员 admin，不塞假明文密码
        rows = []
        for idx in range(3):
            row: Dict[str, Any] = {}
            for fld in fields:
                nm = str(fld.get("name") or "")
                lbl = str(fld.get("label") or nm)
                tp = str(fld.get("type") or "text").lower()
                opts = fld.get("options") if isinstance(fld.get("options"), list) else []
                if tp == "select" and opts:
                    row[nm] = str(opts[idx % len(opts)])
                elif tp == "number":
                    row[nm] = [12, 28, 45][idx % 3]
                elif tp == "date":
                    row[nm] = "2026-12-%02d" % (20 + idx)
                elif tp == "datetime":
                    row[nm] = "2026-12-%02d %02d:00:00" % (20 + idx, 9 + idx * 3)
                elif tp == "checkbox":
                    row[nm] = 1 if idx == 0 else 0
                elif tp == "textarea":
                    row[nm] = _realistic_text_sample(tbl, nm, lbl, title, idx)
                else:
                    row[nm] = _realistic_text_sample(tbl, nm, lbl, title, idx)
            if row:
                rows.append(row)
        if rows:
            out[tbl] = rows
    return out


def _extract_json(text: str) -> Optional[dict]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    if start < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _snake(value: str, fallback: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_]+", "_", str(value or "")).strip("_").lower()
    if not s or not IDENT_RE.match(s):
        s = fallback
    return s[:40]


def _normalize(spec: dict) -> Optional[dict]:
    if not isinstance(spec, dict):
        return None
    raw_features = spec.get("features")
    if not isinstance(raw_features, list) or not raw_features:
        return None

    features: List[Dict[str, Any]] = []
    used_keys, used_entities = set(), set()
    for i, f in enumerate(raw_features[:8], start=1):
        if not isinstance(f, dict):
            continue
        key = _snake(f.get("key") or f.get("label"), "feature_%d" % i)
        entity = _snake(f.get("entity") or key, "table_%d" % i)
        if key in used_keys:
            key = "%s_%d" % (key, i)
        # 同名实体复用同一张表（不再拆成 books_4 / borrow_orders_3 碎片）。
        # 跨功能业务（检索+库存、借书+还书）必须共享表才能互相核验库存/订单。
        # 字段在下方 entities 构建时按名称取并集。
        fields_raw = f.get("fields") if isinstance(f.get("fields"), list) else []
        fields: List[Dict[str, Any]] = []
        used_fields = set()
        for j, fld in enumerate(fields_raw[:10], start=1):
            if not isinstance(fld, dict):
                continue
            name = _snake(fld.get("name") or fld.get("label"), "field_%d" % j)
            if name in ("id",) or name in used_fields:
                continue
            ftype = str(fld.get("type") or "text").lower()
            if ftype not in VALID_TYPES:
                ftype = "text"
            item = {
                "name": name,
                "label": str(fld.get("label") or name),
                "type": ftype,
                "required": bool(fld.get("required", False)),
            }
            if ftype == "select" and isinstance(fld.get("options"), list):
                item["options"] = [str(x) for x in fld["options"][:8]]
            fields.append(item)
            used_fields.add(name)
        if not fields:
            fields = [
                {"name": "title", "label": "标题", "type": "text", "required": True},
                {"name": "content", "label": "内容", "type": "textarea", "required": False},
            ]
        actions: List[Dict[str, Any]] = []
        for act in (f.get("actions") or [])[:6]:
            if not isinstance(act, dict):
                continue
            method = str(act.get("method") or "GET").upper()
            if method not in ("GET", "POST", "PUT", "DELETE"):
                method = "GET"
            path = str(act.get("path") or "").strip()
            if not path.startswith("/api/"):
                continue
            actions.append({
                "key": _snake(act.get("key") or act.get("label"), "action"),
                "label": str(act.get("label") or act.get("key") or "操作"),
                "method": method,
                "path": path[:160],
                "desc": str(act.get("desc") or ""),
                "inputs": _infer_action_inputs(act, fields),
            })
        def _str_list(value: Any, limit: int = 8) -> List[str]:
            if isinstance(value, list):
                return [str(x).strip() for x in value if str(x).strip()][:limit]
            if isinstance(value, str) and value.strip():
                return [x.strip(" -·\t") for x in re.split(r"[\n；;。]", value) if x.strip()][:limit]
            return []

        features.append({
            "key": key, "label": str(f.get("label") or key),
            "entity": entity, "desc": str(f.get("desc") or ""),
            "business_rules": _str_list(f.get("business_rules")),
            "acceptance": _str_list(f.get("acceptance")),
            "review_notes": _str_list(f.get("review_notes")),
            "fields": fields, "actions": actions,
        })
        used_keys.add(key)
        used_entities.add(entity)

    if not features:
        return None

    project = spec.get("project") if isinstance(spec.get("project"), dict) else {}
    title = str(project.get("name") or spec.get("title") or "通用项目")
    # 按实体名合并：同名实体只建一张表，字段取并集（按 name 去重），
    # desc 汇总各功能标签。避免碎片表导致跨功能业务无法互相核验。
    _entity_map: Dict[str, Dict[str, Any]] = {}
    for f in features:
        name = f["entity"]
        if name not in _entity_map:
            _entity_map[name] = {"name": name, "table": name,
                                 "desc": f["label"], "fields": [], "_fnames": set()}
        ent = _entity_map[name]
        if f["label"] not in ent["desc"]:
            ent["desc"] = ent["desc"] + " / " + f["label"]
        for fld in f["fields"]:
            if fld["name"] not in ent["_fnames"]:
                ent["_fnames"].add(fld["name"])
                ent["fields"].append(fld)
    entities = []
    for ent in _entity_map.values():
        ent.pop("_fnames", None)
        entities.append(ent)
    design_profile = _infer_design_profile(title, features, spec.get("design_profile"))
    seed_data = _infer_seed_data(title, entities, spec.get("seed_data"))
    ssot = {
        "mode": "generic",
        "version": "DESIGN-SPEC-GENERIC-V1",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "project": {
            "name": title,
            "goal": str(project.get("goal") or "根据需求生成的通用数据管理应用"),
            "users": project.get("users") if isinstance(project.get("users"), list) else ["本地用户"],
            "scope_note": str(project.get("scope_note") or
                              "通用 CRUD + 自定义动作；单机 Python 标准库应用。"),
        },
        "design_profile": design_profile,
        "seed_data": seed_data,
        "stack": {"backend": "python-stdlib", "db": "sqlite3",
                  "frontend": "vanilla-js", "deps": []},
        "auth": bool(spec.get("auth", False)),
        "features": features,
        "feature_keys": [f["key"] for f in features],
        "entities": entities,
        "apis": _apis(features),
        "pages": [{"name": "数据管理", "route": "/", "desc": "按功能分组的数据管理界面"}],
        "files": _files(features),
        "env": {"python": ">=3.9", "sqlite": "stdlib", "ports": [8080]},
        "test_plan": [{"feature": f["key"], "scope": f["label"],
                       "cases": ["新增", "列表", "删除"]} for f in features],
        "unsupported": [],
        "source": "llm",
    }
    return ssot


def _apis(features: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    apis = [{"method": "GET", "path": "/api/health", "desc": "健康检查"},
            {"method": "GET", "path": "/api/meta", "desc": "功能元信息"}]
    for f in features:
        apis += [
            {"method": "GET", "path": "/api/%s" % f["key"], "desc": f["label"] + " 列表"},
            {"method": "POST", "path": "/api/%s" % f["key"], "desc": f["label"] + " 新增"},
            {"method": "PUT", "path": "/api/%s/<id>" % f["key"], "desc": f["label"] + " 修改"},
            {"method": "DELETE", "path": "/api/%s/<id>" % f["key"], "desc": f["label"] + " 删除"},
        ]
        for a in f["actions"]:
            apis.append({"method": a["method"], "path": a["path"], "desc": a["label"]})
    return apis


def _files(features: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    files = [
        {"path": "main.py", "responsibility": "启动入口"},
        {"path": "app/db.py", "responsibility": "SQLite 建表与通用 CRUD"},
        {"path": "app/registry.py", "responsibility": "路由注册"},
        {"path": "app/server.py", "responsibility": "HTTP 服务与静态文件"},
        {"path": "web/index.html", "responsibility": "通用数据管理界面"},
        {"path": "web/app.js", "responsibility": "通用前端逻辑"},
        {"path": "web/style.css", "responsibility": "样式"},
    ]
    for f in features:
        files.append({"path": "app/features/%s.py" % f["key"],
                      "responsibility": f["label"] + " 自定义动作/校验"})
    return files


def build_spec_llm(title: str, points: List[Any], srs_doc: str, llm: Any,
                   *, save_log=None) -> Optional[Dict[str, Any]]:
    """调用真实模型，把 SRS 转成通用功能规格；失败返回 None。"""
    if llm is None:
        return None
    def _point_desc(p: Any) -> str:
        if isinstance(p, str):
            return p
        if isinstance(p, dict):
            parts = ["%s %s" % (p.get("id", ""), p.get("name", ""))]
            if p.get("desc"):
                parts.append("功能描述：" + str(p["desc"]))
            for key in ("流程", "业务规则", "验收标准"):
                val = p.get(key)
                if val:
                    joined = "；".join(str(x) for x in val) if isinstance(val, list) else str(val)
                    parts.append("%s：%s" % (key, joined))
            return " / ".join(parts)
        return str(p)

    points_text = "\n".join("- " + _point_desc(p) for p in (points or []))
    system = (
        "你是资深全栈产品架构师（对标 Lovable / v0 / MetaGPT 的产品级规格设计能力）。"
        "把 SRS 需求转成**对标市面上真实成熟网页、前后端完全统一、开箱即可完整运行**的 Web 应用规格。"
        "重点：不仅要提炼真实业务规则，还要为当前业务选择最贴合市面成熟产品的界面形态（不要把所有项目都做成千篇一律的通用后台表），"
        "明确每个动作的最小化输入字段（供前后端共同遵守），并提供 2—3 条贴合真实场景的中文初始化种子数据。"
        "只输出一个 JSON 对象，不要 Markdown，不要解释。格式：\n"
        '{"project":{"name":"...","goal":"...","users":["..."],"scope_note":"..."},'
        '"design_profile":{"archetype":"card_feed|kanban_ticket|calendar_booking|saas_admin",'
        '"benchmark":"内部设计参考（仅用于指导布局与组件选型，严禁渲染到最终网页可见界面）",'
        '"layout_mode":"top_bar|pro_sidebar","primary_view":"cards|kanban|schedule|table",'
        '"hero_tagline":"一句产品级定位标语"},'
        '"features":[{"key":"snake_case","label":"中文名","entity":"snake_case表名","desc":"该业务功能的真实用途",'
        '"business_rules":["从SRS提炼的可执行规则，如：同一用户不可重复报名同一活动"],'
        '"acceptance":["从SRS提炼的可验证判据，如：连续登录失败5次锁定15分钟"],'
        '"review_notes":["从多Agent评审意见提炼的质量要求"],'
        '"fields":[{"name":"snake_case","label":"中文","type":"text|textarea|number|select|date|datetime|checkbox|password",'
        '"required":true,"options":["..."]}],'
        '"actions":[{"key":"snake_case","label":"中文按钮","method":"GET|POST|PUT|DELETE","path":"/api/<key>/<action>",'
        '"desc":"动作的业务含义","inputs":["该动作实际需要的最小字段名数组，如取消/审批仅需备注或空数组"]}]}],'
        '"seed_data":{"<entity表名>":[{"字段名":"贴近真实业务的中文样例值"}]},'
        '"auth":false}\n'
        "产品形态选型准则（让不同项目拥有与市面真实网页一致的交互形态）：\n"
        "- 商城/商品/点餐/社团活动/图书馆藏/课程/内容社区 → archetype=card_feed, layout_mode=top_bar, primary_view=cards；\n"
        "- 报修/工单/任务协作/缺陷跟踪/巡检运维/招聘流程 → archetype=kanban_ticket, layout_mode=pro_sidebar, primary_view=kanban；\n"
        "- 会议室预约/场地预订/课程排期/诊所挂号/日程审批 → archetype=calendar_booking, layout_mode=pro_sidebar, primary_view=schedule；\n"
        "- 企业运营后台/CRM/财务资产/数据台账 → archetype=saas_admin, layout_mode=pro_sidebar, primary_view=table。\n"
        "硬约束：严格按 SRS 中的功能模块数量输出 3—7 个功能（不要漏掉任何一个功能模块）；字段 2—8 个；每功能 1—5 个核心业务动作；"
        "仅当 SRS 明确要求登录/注册/账号认证时设 auth=true，否则设 auth=false（不要擅自强加登录）；"
        "business_rules/acceptance/review_notes 必须来自 SRS 与评审意见原文提炼，每条具体可执行；"
        "严格保留 SRS 指定的字段名、状态枚举选项与业务动作（不要擅自加 SRS 未提及的 captcha 字段）；"
        "跨功能共享的实体要声明完整所需字段；seed_data 中不要为含 password 的账号表写明文密码（系统会自动初始化管理员）；"
        "key/entity/field 只用小写字母数字下划线；只用标准库；只输出 JSON。"
    )
    user = "项目名：%s\n\n需求：\n%s\n\nSRS（含功能描述/处理流程/业务规则/验收标准/评审意见，务必逐条提炼进 business_rules、acceptance、review_notes）：\n%s" % (
        title, points_text or "（无）", (srs_doc or "")[:16000])
    try:
        text = ""
        if hasattr(llm, "generate_text"):
            text = llm.generate_text(user, system=system, max_tokens=4000)
        elif hasattr(llm, "generate"):
            text = llm.generate(user + "\n\n" + system)
        if save_log:
            try:
                save_log(text)
            except Exception:
                pass
        data = _extract_json(text)
        if not data:
            print("[generic_spec] 模型未返回可解析 JSON，回退模板路径")
            return None
        spec = _normalize(data)
        if spec:
            spec["project"]["name"] = title or spec["project"]["name"]
        return spec
    except Exception as exc:  # noqa: BLE001
        print("[generic_spec] 调用失败：%s" % exc)
        return None


# ---------------------------------------------------------------------------
# 离线需求 → 通用规格（无真实模型时，仍按评审出的功能点生成应用）
# ---------------------------------------------------------------------------
#: 中文功能名 → 稳定英文 key（用于建表 / API 路径 / 文件名；label 保留中文原文）
_OFFLINE_KEY_MAP = [
    # 先匹配长尾精确业务词，再匹配泛词，避免“日程审批”撞到 booking 或“迭代任务看板”撞到 dashboard。
    (("借阅", "借书", "归还", "还书"), "borrow"),
    (("买书", "购买图书", "下单", "购书", "商机", "订单", "结算", "交易"), "order"),
    (("卖书", "出售图书", "售出", "发布图书", "二手书", "书摊"), "book_listing"),
    (("图书详情", "书籍详情", "书目", "编目", "图书", "书籍", "书本", "馆藏"), "book"),
    (("巡检", "点检", "维保", "保养"), "inspection"),
    (("缺陷", "bug", "漏洞"), "bug"),
    (("派单", "验收", "报修", "维修", "故障", "工单"), "repair_order"),
    (("设备", "仪器", "器材", "资产", "台账"), "equipment"),
    (("会议室", "场地", "教室", "空间"), "meeting_room"),
    (("审批", "审核"), "approval"),
    (("预约", "预订", "排期", "日程", "日历"), "booking"),
    (("报名",), "registration"),
    (("签到",), "checkin"),
    (("社团活动", "活动管理", "活动"), "activity"),
    (("任务", "待办", "迭代"), "task"),
    (("登录", "注册", "账号", "认证", "用户管理", "用户", "会员"), "user"),
    (("权限", "角色", "菜单", "授权", "部门"), "permission"),
    (("看板", "仪表盘", "大屏", "统计", "报表", "图表", "数据分析", "数据看板"), "dashboard"),
    (("通知", "消息", "提醒", "公告", "站内信"), "notice"),
    (("商品", "产品", "库存", "SKU"), "product"),
    (("客户", "供应商", "联系人", "客户管理"), "customer"),
    (("文件", "附件", "文档管理", "资料"), "file"),
    (("设置", "配置", "参数", "系统设置"), "setting"),
    (("日志", "审计", "操作记录"), "audit_log"),
    (("评价", "评论", "反馈", "投诉"), "feedback"),
    (("文章", "新闻", "公告管理", "内容"), "article"),
    (("活动", "促销", "优惠券"), "campaign"),
]

#: 按功能语义推断默认字段，让生成的应用字段贴合评审需求
_OFFLINE_FIELDS = {
    "user": [
        {"name": "username", "label": "用户名", "type": "text", "required": True},
        {"name": "password", "label": "密码", "type": "password", "required": True},
        {"name": "role", "label": "角色", "type": "select", "required": False,
         "options": ["管理员", "普通用户"]},
        {"name": "status", "label": "状态", "type": "select", "required": False,
         "options": ["启用", "停用"]},
    ],
    "permission": [
        {"name": "name", "label": "权限名称", "type": "text", "required": True},
        {"name": "role", "label": "角色", "type": "select", "required": False,
         "options": ["管理员", "普通用户", "访客"]},
        {"name": "description", "label": "说明", "type": "textarea", "required": False},
    ],
    "dashboard": [
        {"name": "name", "label": "指标名称", "type": "text", "required": True},
        {"name": "value", "label": "数值", "type": "number", "required": False},
        {"name": "period", "label": "统计周期", "type": "select", "required": False,
         "options": ["今日", "本周", "本月"]},
        {"name": "note", "label": "备注", "type": "textarea", "required": False},
    ],
    "notice": [
        {"name": "title", "label": "标题", "type": "text", "required": True},
        {"name": "content", "label": "内容", "type": "textarea", "required": False},
        {"name": "level", "label": "级别", "type": "select", "required": False,
         "options": ["普通", "重要", "紧急"]},
        {"name": "status", "label": "状态", "type": "select", "required": False,
         "options": ["未读", "已读"]},
        {"name": "publish_at", "label": "发布时间", "type": "date", "required": False},
    ],
    "order": [
        {"name": "title", "label": "订单标题", "type": "text", "required": True},
        {"name": "amount", "label": "金额", "type": "number", "required": False},
        {"name": "status", "label": "状态", "type": "select", "required": False,
         "options": ["待处理", "处理中", "已完成"]},
    ],
    "product": [
        {"name": "name", "label": "名称", "type": "text", "required": True},
        {"name": "price", "label": "价格", "type": "number", "required": False},
        {"name": "stock", "label": "库存", "type": "number", "required": False},
        {"name": "status", "label": "状态", "type": "select", "required": False,
         "options": ["上架", "下架"]},
    ],
}
_DEFAULT_FIELDS = [
    {"name": "title", "label": "标题", "type": "text", "required": True},
    {"name": "content", "label": "内容", "type": "textarea", "required": False},
    {"name": "status", "label": "状态", "type": "select", "required": False,
     "options": ["正常", "停用"]},
]
# 图书 / 买卖场景的专属字段，避免所有功能都退化成 title/content/status。
_OFFLINE_FIELDS.update({
    "order": [
        {"name": "book_title", "label": "书名", "type": "text", "required": True},
        {"name": "author", "label": "作者", "type": "text", "required": False},
        {"name": "price", "label": "单价", "type": "number", "required": True},
        {"name": "quantity", "label": "数量", "type": "number", "required": True},
        {"name": "buyer", "label": "买家", "type": "text", "required": False},
        {"name": "status", "label": "订单状态", "type": "select", "required": False,
         "options": ["待支付", "已支付", "已完成", "已取消"]},
    ],
    "book_listing": [
        {"name": "book_title", "label": "书名", "type": "text", "required": True},
        {"name": "author", "label": "作者", "type": "text", "required": False},
        {"name": "price", "label": "售价", "type": "number", "required": True},
        {"name": "condition", "label": "成色", "type": "select", "required": False,
         "options": ["全新", "九成新", "二手"]},
        {"name": "seller", "label": "卖家", "type": "text", "required": False},
        {"name": "status", "label": "上架状态", "type": "select", "required": False,
         "options": ["在售", "已售出", "已下架"]},
    ],
    "book": [
        {"name": "book_title", "label": "书名", "type": "text", "required": True},
        {"name": "author", "label": "作者", "type": "text", "required": False},
        {"name": "isbn", "label": "ISBN", "type": "text", "required": False},
        {"name": "category", "label": "分类", "type": "text", "required": False},
        {"name": "price", "label": "定价", "type": "number", "required": False},
        {"name": "quantity", "label": "库存", "type": "number", "required": False},
        {"name": "status", "label": "状态", "type": "select", "required": False,
         "options": ["可借阅", "已借出"]},
    ],
    "borrow": [
        {"name": "book_title", "label": "书名", "type": "text", "required": True},
        {"name": "borrower", "label": "借阅人", "type": "text", "required": True},
        {"name": "due_date", "label": "应还日期", "type": "date", "required": False},
        {"name": "status", "label": "借阅状态", "type": "select", "required": False,
         "options": ["已借出", "已归还", "已逾期"]},
    ],
})

#: 离线规格也要给出具体业务动作，代码生成阶段才不会只剩基础 CRUD。
_OFFLINE_ACTIONS = {
    "order": [
        {"label": "提交订单", "method": "POST", "path": "/api/order/purchase",
         "desc": "校验订单信息，生成订单记录并置为初始状态。"},
        {"label": "查询我的订单", "method": "GET", "path": "/api/order/mine",
         "desc": "按买家/客户或状态筛选并返回匹配的订单列表。"},
    ],
    "book_listing": [
        {"label": "发布卖书信息", "method": "POST", "path": "/api/book_listing/publish",
         "desc": "校验书名与售价，写入一条在售图书记录；只操作 book_listing 表。"},
        {"label": "标记已售出", "method": "PUT", "path": "/api/book_listing/mark_sold/<id>",
         "inputs": [],
         "desc": "按记录 id 把在售状态改为已售出，重复标记应可核验。"},
    ],
    "book": [
        {"label": "查询图书详情", "method": "GET", "path": "/api/book/detail",
         "desc": "按书名或 ID 查询单条图书详情，查询不到要明确返回。"},
        {"label": "搜索图书", "method": "GET", "path": "/api/book/search",
         "desc": "按关键词在书名/作者/分类中模糊检索，返回匹配列表。"},
    ],
    "borrow": [
        {"label": "借阅图书", "method": "POST", "path": "/api/borrow/borrow",
         "desc": "记录借阅人与应还日期，状态默认置为借阅中。"},
        {"label": "归还图书", "method": "PUT", "path": "/api/borrow/return/<id>",
         "inputs": [],
         "desc": "按借阅记录 id 将状态更新为已归还，支持一键归还。"},
    ],
    "user": [
        {"label": "登录校验", "method": "POST", "path": "/api/user/login",
         "desc": "按账号查单条用户并校验密码，错误密码返回 401。"},
        {"label": "注册用户", "method": "POST", "path": "/api/user/register",
         "desc": "校验账号唯一性与密码规则后写入用户记录。"},
    ],
    "dashboard": [
        {"label": "统计汇总", "method": "GET", "path": "/api/dashboard/summary",
         "desc": "按状态分组汇总数量并统计数值指标，返回可核验的统计结果。"},
    ],
    "notice": [
        {"label": "标记已读", "method": "PUT", "path": "/api/notice/read/<id>",
         "inputs": [],
         "desc": "按通知 id 将状态更新为已读。"},
    ],
    "permission": [
        {"label": "授权判定", "method": "POST", "path": "/api/permission/authorize",
         "desc": "按角色判定是否允许操作，返回明确结论。"},
    ],
    "repair_order": [
        {"label": "提交报修", "method": "POST", "path": "/api/repair_order/submit",
         "desc": "提交故障报修工单并自动进入待受理队列。"},
        {"label": "完工验收", "method": "PUT", "path": "/api/repair_order/finish/<id>",
         "inputs": [],
         "desc": "确认维修完工并将工单状态流转为已完成。"},
    ],
    "equipment": [
        {"label": "查询设备", "method": "GET", "path": "/api/equipment/search",
         "desc": "按设备名称、编号或所属实验室快速模糊查询台账。"},
    ],
    "inspection": [
        {"label": "提交巡检", "method": "POST", "path": "/api/inspection/record",
         "desc": "提交实验室安全巡检记录并保存巡检结论。"},
        {"label": "标记已整改", "method": "PUT", "path": "/api/inspection/rectify/<id>",
         "inputs": [],
         "desc": "将存在隐患的巡检记录状态更新为已整改。"},
    ],
    "meeting_room": [
        {"label": "查看可用", "method": "GET", "path": "/api/meeting_room/available",
         "desc": "默认查询状态为可预约的空闲会议室，支持按名称或楼层筛选。"},
    ],
    "booking": [
        {"label": "发起预约", "method": "POST", "path": "/api/booking/reserve",
         "desc": "提交会议室预约申请并写入日程排期（默认待审批）。"},
        {"label": "取消预约", "method": "PUT", "path": "/api/booking/cancel/<id>",
         "inputs": [],
         "desc": "取消已有预约并释放对应空间时段。"},
    ],
    "approval": [
        {"label": "审批通过", "method": "PUT", "path": "/api/approval/approve/<id>",
         "inputs": [],
         "desc": "审批通过当前申请并将状态更新为已通过。"},
    ],
    "customer": [
        {"label": "检索客户", "method": "GET", "path": "/api/customer/search",
         "desc": "按客户名称、行业或状态模糊检索客户档案。"},
    ],
    "task": [
        {"label": "标记完成", "method": "PUT", "path": "/api/task/complete/<id>",
         "inputs": [],
         "desc": "将指定任务状态流转为已完成。"},
    ],
    "bug": [
        {"label": "提交缺陷", "method": "POST", "path": "/api/bug/report",
         "desc": "提交新缺陷工单并进入待修复队列。"},
        {"label": "关闭验收", "method": "PUT", "path": "/api/bug/close/<id>",
         "inputs": [],
         "desc": "验收修复结果并将缺陷状态流转为已关闭。"},
    ],
    "activity": [
        {"label": "发布活动", "method": "POST", "path": "/api/activity/create",
         "desc": "发布新的社团活动并默认置为报名中。"},
        {"label": "取消活动", "method": "PUT", "path": "/api/activity/cancel/<id>",
         "inputs": [],
         "desc": "将指定活动状态置为已取消。"},
    ],
    "registration": [
        {"label": "提交报名", "method": "POST", "path": "/api/registration/submit",
         "desc": "登记活动报名并写入有效报名记录。"},
        {"label": "取消报名", "method": "PUT", "path": "/api/registration/cancel/<id>",
         "inputs": [],
         "desc": "取消报名并将记录状态流转为已取消。"},
    ],
}

#: 功能语义缺失时的验收提示，写进 acceptance 让代码生成有判据。
_OFFLINE_AC_HINTS = {
    "order": ["提交买书订单后能查到状态为待支付的订单记录", "买家与书目为空时明确拒绝并给出提示"],
    "book_listing": ["发布卖书信息后可在列表中查到在售记录", "售价为空或非数字时明确拒绝"],
    "book": ["按书名或 ISBN 可查到图书详情", "关键词搜索能返回匹配书目，无匹配时返回空列表"],
    "borrow": ["借阅后状态为已借出", "归还后状态为已归还且可重复核验"],
    "user": ["正确密码登录成功并返回角色", "错误密码连续失败要被拒绝"],
}


def _offline_str_list(value: Any, limit: int = 8) -> List[str]:
    """把 SRS 里的数组/字符串统一成短列表，去掉空项与列表符号。"""
    if isinstance(value, (list, tuple, set)):
        items = [str(x).strip() for x in value]
    elif isinstance(value, str) and value.strip():
        items = re.split(r"[\n；;。]", value)
    else:
        return []
    out: List[str] = []
    for raw in items:
        s = str(raw).strip(" -·\t")
        if s and s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def _point_values(point: Dict[str, Any], *keys: str) -> List[str]:
    for key in keys:
        vals = _offline_str_list(point.get(key))
        if vals:
            return vals
    return []


def _offline_actions(key: str, name: str, desc: str,
                     explicit: Any = None) -> List[Dict[str, Any]]:
    """优先使用 SRS 显式动作，否则按语义给出 1—2 个真业务动作。"""
    acts = _offline_str_list(explicit) if explicit else []
    if acts:
        out = []
        for text in acts:
            m = re.match(r"(GET|POST|PUT|DELETE)\s+(\S+)\s*[:：]?\s*(.*)", text, re.I)
            if m:
                out.append({"label": m.group(3) or "业务动作",
                            "method": m.group(1).upper(), "path": m.group(2),
                            "desc": m.group(3) or ""})
            else:
                out.append({"label": text[:24], "method": "POST",
                            "path": "/api/%s/check" % key, "desc": text})
        return out[:4]
    text = "%s %s %s" % (name, key, desc)
    if key == "order":
        if any(k in text for k in ("买书", "二手书", "图书", "购书", "书籍")):
            return [
                {"label": "提交买书订单", "method": "POST", "path": "/api/order/purchase",
                 "desc": "校验买家与订单信息，生成订单记录并置为待支付。"},
                {"label": "查询我的订单", "method": "GET", "path": "/api/order/mine",
                 "desc": "按买家或状态筛选并返回匹配的订单列表。"},
            ]
        if any(k in text for k in ("商机", "销售", "客户", "回款", "crm")):
            return [
                {"label": "新建商机订单", "method": "POST", "path": "/api/order/create",
                 "desc": "录入销售商机订单并默认置为待跟进。"},
                {"label": "确认签约成交", "method": "PUT", "path": "/api/order/win/<id>",
                 "inputs": [],
                 "desc": "将指定商机订单状态流转为已签约。"},
                {"label": "查询商机订单", "method": "GET", "path": "/api/order/mine",
                 "desc": "按订单标题、客户名称或状态检索商机订单。"},
            ]
        return [dict(a) for a in _OFFLINE_ACTIONS["order"]]
    if key in _OFFLINE_ACTIONS:
        return [dict(a) for a in _OFFLINE_ACTIONS[key]]
    if any(k in text for k in ("搜索", "检索", "查询")):
        return [{"label": "关键词检索", "method": "GET", "path": "/api/%s/search" % key,
                 "desc": "按关键词检索记录，无匹配返回空列表"}]
    return [{"label": "业务校验与处理", "method": "POST", "path": "/api/%s/check" % key,
             "desc": "校验输入并执行 %s 的核心业务处理，返回可核验结果" % name}]


def _offline_rules_and_ac(key: str, point: Dict[str, Any]) -> tuple[List[str], List[str]]:
    """从统一 SRS 的 FR 小节提取业务规则与验收标准。"""
    rules = _point_values(point, "业务规则", "business_rules", "rules")
    acs = _point_values(point, "验收标准", "acceptance", "acceptance_criteria", "ac")
    if not rules or not acs:
        desc = str(point.get("desc") or "")
        for seg in re.split(r"[；;。\n]", desc):
            s = seg.strip(" -·\t")
            if not s:
                continue
            if not rules and re.search(r"(规则|校验|WHEN|SHALL|MUST|失败|超时|回滚|鉴权)", s):
                rules.append(s)
            if not acs and re.search(r"(GIVEN|THEN|SHALL|返回|状态|结果)", s):
                acs.append(s)
    if not rules:
        rules = ["输入合法性校验通过后才执行「%s」业务处理" % point.get("name", key)]
    if not acs:
        acs = list(_OFFLINE_AC_HINTS.get(key, [
            "提交合法输入后能查询到处理结果", "非法输入被明确拒绝并给出提示"]))
    return rules[:8], acs[:8]


#: 出现这些词说明是通用业务领域（而非个人助手模板领域），应走通用路径
_GENERIC_HINTS = [
    "登录", "注册", "账号", "密码", "权限", "角色", "授权", "菜单", "部门",
    "看板", "仪表盘", "大屏", "报表", "数据分析", "通知", "公告", "站内信", "消息",
    "订单", "支付", "结算", "交易", "商品", "产品", "库存", "客户", "供应商",
    "任务", "工单", "日程", "日历", "预约", "审计", "日志", "审批", "流程",
    "客户管理", "员工", "考勤", "财务", "报表", "CRM", "ERP", "OA",
]


def _point_text(point: Any) -> str:
    if isinstance(point, dict):
        return " ".join(str(point.get(k, "")) for k in ("name", "desc", "title", "description"))
    return str(point or "")


def looks_generic(points: List[Any]) -> bool:
    """判断输入是否属于通用业务领域（应使用离线通用路径而非个人助手模板）。"""
    joined = " ".join(_point_text(p) for p in (points or []))
    return any(h.lower() in joined.lower() for h in _GENERIC_HINTS)


def _offline_key(name: str, index: int, used: set) -> str:
    low = str(name or "").lower()
    base = None
    for kws, key in _OFFLINE_KEY_MAP:
        if any(k.lower() in low for k in kws):
            base = key
            break
    if base is None:
        snake = _snake(name, "")
        if snake and snake not in ("feature", "fr", "point", "name"):
            base = snake[:40]
    if not base:
        base = "feature_%d" % index
    if base in used:
        base = "%s_%d" % (base, index)
    return base


_CN_FIELD_MAP = {
    "标题": "title", "名称": "name", "姓名": "name", "用户名": "username", "账号": "username",
    "学号": "student_id", "工号": "employee_id", "密码": "password", "邮箱": "email",
    "手机": "phone", "电话": "phone", "简介": "description", "描述": "description",
    "说明": "description", "内容": "content", "正文": "content", "备注": "remark",
    "地点": "location", "位置": "location", "房间": "room", "会议室": "room_name",
    "设备": "device_name", "设备名称": "device_name", "设备编号": "device_code",
    "书名": "book_title", "作者": "author", "分类": "category", "类别": "category",
    "类型": "type", "状态": "status", "优先级": "priority", "容量": "capacity",
    "人数": "attendees", "数量": "quantity", "库存": "stock", "金额": "amount",
    "价格": "price", "费用": "fee", "罚款": "fine", "得分": "score", "成绩": "score",
    "开始时间": "start_time", "结束时间": "end_time", "时间": "event_time", "日期": "event_date",
    "预约人": "applicant", "申请人": "applicant", "报修人": "reporter", "维修员": "technician",
    "审批人": "approver", "负责人": "owner", "部门": "department", "角色": "role",
    "故障": "fault_desc", "故障现象": "fault_desc", "结果": "result", "结论": "conclusion",
    "借阅人": "borrower", "买家": "buyer", "接收人": "recipient", "紧急程度": "urgency",
    "紧急": "urgency", "优先级": "priority", "编号": "asset_code", "实验室": "lab_name",
    "巡检人": "inspector", "所在楼层": "floor", "楼层": "floor", "容纳人数": "capacity",
    "人数": "capacity", "容量": "capacity", "会议主题": "topic", "主题": "topic",
    "会议室": "room_name", "联系人": "contact", "行业": "industry", "指标": "metric_name",
    "数值": "metric_value", "学号": "student_id", "员工号": "employee_id", "备注": "remark",
    "描述": "description", "应还日期": "due_date", "报名日期": "register_date", "巡检日期": "inspect_date",
    "地点": "location", "设备": "device_name", "故障设备": "device_name", "客户": "customer_name",
    "缺陷": "bug_title",
}


def _fields_from_desc(desc: str, key: str = "", feat_label: str = "") -> List[Dict[str, Any]]:
    """从「字段：A、B、C」/「包含 A,B,C」描述里抽取字段，完整保留中文字段语义与领域枚举。"""
    m = re.search(r"(?:字段|属性|包含|包括|信息)[:：]?\s*([^\n。；;]{2,160})", desc or "")
    if not m:
        return []
    chunk = m.group(1)
    names = [x.strip() for x in re.split(r"[、,，/｜|]+", chunk) if x.strip()]
    fields = []
    seen = set()
    for idx, nm in enumerate(names[:10], start=1):
        nm = re.sub(r"^(字段|属性|包含|包括)\s*", "", nm).strip()
        label = nm[:20]
        if not label:
            continue
        name = _CN_FIELD_MAP.get(label) or _snake(label, "")
        if not name:
            for ck, en in _CN_FIELD_MAP.items():
                if ck in label:
                    name = en
                    break
        if not name:
            name = "field_%d" % idx
        if name == "id":
            name = "code_%d" % idx
        if name in seen:
            name = "%s_%d" % (name, idx)
        ftype = "text"
        if any(k in label for k in ("密码",)):
            ftype = "password"
        elif any(k in label for k in ("内容", "描述", "备注", "说明", "正文", "现象", "简介")):
            ftype = "textarea"
        elif any(k in label for k in ("数量", "金额", "价格", "年龄", "数值", "库存", "容量", "人数", "费用", "罚款")):
            ftype = "number"
        elif any(k in label for k in ("状态", "优先级", "紧急", "结论")):
            ftype = "select"
        elif any(k in label for k in ("时间",)):
            ftype = "datetime"
        elif any(k in label for k in ("日期",)):
            ftype = "date"
        item: Dict[str, Any] = {"name": name, "label": label, "type": ftype, "required": idx <= 2}
        if ftype == "select":
            item["options"] = _domain_select_options(key, feat_label, label)
        fields.append(item)
        seen.add(name)
    return fields


def build_spec_offline(title: str, points: List[Any], srs_doc: str = "") -> Optional[Dict[str, Any]]:
    """无真实模型时的离线通用规格生成：按评审出的功能点建实体/字段/CRUD。

    与 build_spec_llm 产出同构（mode=generic），因此可直接交给 generic_codegen
    生成可运行应用；区别是 features 由规则从 SRS 提取，label 保留原始中文功能名。
    """
    raw_features: List[Dict[str, Any]] = []
    used_keys = set()
    for i, p in enumerate(points or [], start=1):
        point = p if isinstance(p, dict) else {}
        name = str(point.get("name") or point.get("title") or
                   (p if not isinstance(p, dict) else "") or ("功能点 %d" % i))
        desc = str(point.get("desc") or point.get("description") or "")
        key = _offline_key(name, i, used_keys)
        used_keys.add(key)
        fields = _fields_from_desc(desc, key, name) or _OFFLINE_FIELDS.get(key) or list(_DEFAULT_FIELDS)
        rules, acs = _offline_rules_and_ac(key, point)
        notes = _point_values(point, "评审意见", "review_notes", "review_notes_from_srs")
        if not notes:
            # 从 SRS 评审章节提炼约束，让评审结论真正进入规格。
            for line in (srs_doc or "").splitlines():
                if re.search(r"(风险|修订|约束|否决|拒绝|不做|必须|不泄露)", line):
                    s = line.strip(" -·\t#>")
                    if 8 <= len(s) <= 120 and s not in notes:
                        notes.append(s)
                if len(notes) >= 6:
                    break
        flow = _point_values(point, "流程", "process", "flow")
        rich_desc = desc or ("为「%s」提供可核验的业务处理。" % name)
        if flow:
            rich_desc += " 处理流程：" + " → ".join(flow)
        raw_features.append({
            "key": key,
            "label": name,           # 中文原名，应用界面 tab / /api/meta 显示它
            "entity": key,
            "desc": rich_desc,
            "business_rules": rules,
            "acceptance": acs,
            "review_notes": notes[:6],
            "fields": fields,
            "actions": _offline_actions(key, name, "%s %s" % (name, desc),
                                        point.get("actions") or point.get("动作")),
        })
    if not raw_features:
        raw_features.append({
            "key": "item", "label": "数据管理", "entity": "item",
            "desc": "按需求生成的数据管理应用", "fields": list(_DEFAULT_FIELDS),
            "business_rules": ["输入合法后才写入数据"],
            "acceptance": ["新增后可查询，非法输入被拒绝"], "review_notes": [],
            "actions": [{"label": "业务校验与处理", "method": "POST",
                         "path": "/api/item/check", "desc": "校验输入并处理业务"}],
        })
    joined = " ".join(_point_text(p) for p in (points or []))
    project_name = title or "通用应用"
    labels = "、".join(f["label"] for f in raw_features[:6])
    joined_no_neg = re.sub(r"(免登录|无需登录|不需要登录|不要求登录|无登录|免认证)", "", joined)
    raw = {
        "project": {
            "name": project_name,
            "goal": "按《%s》评审出的功能点生成业务应用，覆盖：%s" % (project_name, labels),
            "users": ["本地用户"],
            "scope_note": "离线规则引擎按 SRS 的 FR 描述/流程/业务规则/验收标准生成实体、业务动作与页面；不是通用 CRUD 模板。",
        },
        "features": raw_features,
        "auth": any(k in joined_no_neg for k in ("登录", "注册", "账号", "权限", "认证")),
    }
    spec = _normalize(raw)
    if spec is None:
        return None
    spec["source"] = "offline"
    spec["project"]["name"] = project_name
    # 页面也跟随真实功能名，避免界面仍是“数据管理”一个标签。
    spec["pages"] = [
        {"name": f["label"], "route": "/#" + f["key"], "desc": f["desc"][:120]}
        for f in spec["features"]
    ] or [{"name": "首页", "route": "/", "desc": "应用首页"}]
    return spec
