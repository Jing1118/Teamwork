"""ai_edit.py — 自然语言指令 → 变更计划（角色 A 交付，AI 辅助编辑模式的后端兜底实现）

分工说明：
  · F 负责 ChatPanel 交互与意图解析链路；本文件是 A 侧的**规则版兜底**，
    保证「AI 对话改流程」这条演示链路在 F 未到位时也能跑通；
  · F 接入真实 LLM 后，只需让它输出同样结构的 changes 列表，调用
    POST /api/ai-edit 的 payload 形状不变，引擎侧无需改动；
  · 解析结果只产出「变更计划」，真正落图仍走 C 的 ChangeManager，
    串行入队、下一调度周期生效，与手动编辑完全同源。

覆盖《设计方案》5.3 的六种典型意图，并按老师评审意见增强（v2）：
    "在评审之前加一个代码格式化步骤"      -> INSERT（任务前插入，依赖自动重联）
    "在阶段二里面添加一个数据库设计任务"  -> INSERT（阶段级定位，落点=该阶段尾部）
    "第二个阶段任务太多，拆成两个阶段"    -> SPLIT（多次 MODIFY 组合）
    "在测试阶段后面加一个数据迁移阶段"    -> INSERT（新阶段，可指定位置）
    "这个任务交给测试 Agent 而不是编码 Agent" -> MODIFY(assignee_type)
    "评审没过就回退到开发阶段"            -> REDO
    "加一个性能测试门禁"                  -> INSERT(test)
    "补一份接口说明文档"                  -> INVOKE(doc)

v2 修复的问题（问题1/问题4）：
  · 阶段识别同时支持「第X个阶段」「阶段X里面」「需求阶段」等说法，
    不再回落到「最后一个已完成任务」导致插错位置；
  · 插入支持三种锚点：某任务之后（deps=该任务）、某任务之前（deps=该任务
    的依赖并把该任务改依赖到新任务，走 C 的 relink）、某阶段末尾（deps=阶段尾部任务）；
  · 支持插入「阶段」这一粒度（新增阶段 + 启动任务，可指定插在某个阶段之后）；
  · 任务名提取支持「任务内容为X」「任务名为X」「叫X」等说法。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import state as st
from graph import TaskGraph, TaskNode
from llm import get_llm
import config

#: 中文/英文关键词 → 智能体类型
AGENT_KEYWORDS: Dict[str, str] = {
    "编码": "coding", "开发": "coding", "写代码": "coding", "coding": "coding",
    "评审": "review", "审查": "review", "复核": "review", "review": "review",
    "测试": "test", "验证": "test", "门禁": "test", "test": "test",
    "文档": "doc", "说明": "doc", "手册": "doc", "doc": "doc",
    "架构": "architect", "设计": "architect", "architect": "architect",
    "集成": "integrate", "integrate": "integrate",
}

TASK_ID_RE = re.compile(r"\b(T-\d{2,3}|R-T-\d{2,3}|INVOKE-[A-Z0-9]{4,})\b", re.I)
#: 「第2个阶段 / 第二阶段 / 阶段二 / phase 2」全都能匹配（v2 修复：原来只支持「第X阶段」）
PHASE_INDEX_RE = re.compile(
    r"第\s*([一二三四五六七八九1-9])\s*个?\s*阶段"
    r"|阶段\s*([一二三四五六七八九1-9])"
    r"|phase\s*([1-9])", re.I)
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

#: 位置副词：之后 / 之前（覆盖「T-011 后插入」这类省略式写法）
AFTER_RE = re.compile(r"(之后|后面|以后|后边|后\s*(?:插入|添加|新增|加|放))")
BEFORE_RE = re.compile(r"(之前|前面|以前|前边|前\s*(?:插入|添加|加|放))")

#: 新阶段指令（「加一个阶段」「新增一个数据迁移阶段」等）
NEW_PHASE_RE = re.compile(
    r"(加|添加|插入|新增|增加|创建)\s*(一?个)?\s*(新)?阶段"
    r"|(加|添加|插入|新增|增加|创建)\s*(一?个)?\s*([^，。,；;]*阶段)")


def _agent_of(text: str, default: str = "coding") -> str:
    for kw, atype in AGENT_KEYWORDS.items():
        if kw in text:
            return atype
    return default


def _quoted_name(text: str) -> Optional[str]:
    for pattern in (r"「([^」]+)」", r"『([^』]+)』", r'"([^"]+)"', r"“([^”]+)”"):
        m = re.search(pattern, text)
        if m:
            return m.group(1).strip()
    return None


def _strip_noise(text: str) -> str:
    for noise in ("请帮我", "帮我", "麻烦", "我想", "能不能", "可以", "然后", "一下"):
        text = text.replace(noise, "")
    return text.strip("，。 、,.")


def _phase_index(text: str) -> Optional[int]:
    m = PHASE_INDEX_RE.search(text)
    if not m:
        return None
    for raw in m.groups():
        if raw is None:
            continue
        return CN_NUM.get(raw) or (int(raw) if raw.isdigit() else None)
    return None


def _phase_name_by_keyword(graph: TaskGraph, text: str) -> Optional[str]:
    """按阶段名关键词匹配，如「需求阶段」「测试阶段」「编码阶段」。

    除了完整描述词（如「测试验收」）之外，也支持其内部关键词
    （「测试」「验收」），但按最长优先匹配，降低误命中概率。
    """
    for group in graph.phase_groups():
        name = group["name"]
        candidates = set()
        if " " in name:
            desc = name.split(" ", 1)[1]
            # 描述词的所有 ≥2 字连续子串（含与/和/及拆分），最长优先
            for piece in re.split(r"[与和及]", desc):
                for size in range(len(piece), 1, -1):
                    for start in range(0, len(piece) - size + 1):
                        candidates.add(piece[start:start + size])
        for kw in sorted(candidates, key=len, reverse=True):
            if kw in text:
                return name
    return None


def _detect_phase(graph: TaskGraph, text: str) -> Optional[str]:
    """综合定位指令提到的阶段：显式序号 > 阶段名关键词。"""
    idx = _phase_index(text)
    if idx:
        phases = graph.phase_groups()
        if 1 <= idx <= len(phases):
            return phases[idx - 1]["name"]
    return _phase_name_by_keyword(graph, text)


def _phase_tails(graph: TaskGraph, phase_name: str) -> List[str]:
    """阶段的尾部任务 = 阶段内没有指向同阶段其他任务的出边的任务。

    「往阶段末尾追加」时新任务依赖这些尾部任务，保证排在阶段内已有任务之后。
    """
    members = [n for n in graph.nodes.values() if n.phase == phase_name]
    if not members:
        return []
    member_ids = {n.id for n in members}
    tails = [n.id for n in members
             if not (set(graph.successors(n.id)) & member_ids)]
    if not tails:                       # 兜底：拓扑序最大的一个
        order = graph.topo_order()
        tails = [max((n.id for n in members), key=order.index)]
    return tails


def _target_task(graph: TaskGraph, text: str) -> Optional[TaskNode]:
    """定位指令指向的任务：显式 id > 阶段内最后一个。找不到就返回 None。

    v2 修复：不再「瞎猜」最后一个已完成任务 —— 指令里只提到阶段时返回 None，
    由 INSERT 分支按「阶段末尾」语义落点，避免插错阶段。
    """
    m = TASK_ID_RE.search(text)
    if m:
        cand = m.group(1).upper()
        if graph.has_node(cand):
            return graph.get_node(cand)
        if graph.has_node(m.group(1)):
            return graph.get_node(m.group(1))
    phase = _detect_phase(graph, text)
    if phase:
        members = [n for n in graph.nodes.values() if n.phase == phase]
        if members:
            order = graph.topo_order()
            return max(members, key=lambda n: order.index(n.id))
    return None


def _extract_task_name(text: str, fallback_prefix: str = "新任务") -> str:
    """从指令里提取任务名：引号 > 「任务内容为X」 > 「加/添加...X」。"""
    quoted = _quoted_name(text)
    if quoted:
        return quoted
    m = re.search(r"任务(?:内容|名|名称)(?:为|是|叫|：|:)\s*([^，。,；;]+)", text)
    if m:
        return m.group(1).strip()
    m = re.search(
        r"(?:添加|插入|新增|增加|加一个|加个|加一步|补一个|加|插入一个)(?:一个|一步|个)?"
        r"(?:任务|节点|步骤|门禁|评审)?(?:，|,)?(?:内容(?:为|是)?|名(?:为|叫)?)?\s*"
        r"([^，。,；;]+)", text)
    if m:
        name = m.group(1).strip()
        name = re.sub(r"^(一个|一步|个)", "", name)
        if name and name not in ("任务", "节点", "步骤"):
            return name
    return fallback_prefix + "：" + _strip_noise(text)[:20]


def _next_id(graph: TaskGraph, prefix: str = "T") -> str:
    nums = [int(m.group(1)) for t in graph.nodes
            for m in [re.match(rf"^{prefix}-(\d+)$", t)] if m]
    return f"{prefix}-{(max(nums) + 1) if nums else 1:03d}"


# =====================================================================
# 主入口
# =====================================================================
def plan(graph: TaskGraph, text: str) -> Dict[str, Any]:
    """把一句自然语言解析成结构化变更计划（不改图，只出计划）。"""
    text = (text or "").strip()
    if not text:
        return {"action": "UNKNOWN", "changes": [], "reply": "没有识别到指令内容。", "confidence": 0.0}

    target = _target_task(graph, text)
    tid = target.id if target else None
    agent = _agent_of(text)

    # ---------- 1) 取消 / 裁剪 ----------
    if any(k in text for k in ("取消", "删掉", "删除", "去掉", "裁掉", "跳过", "不做")):
        if not tid:
            return {"action": "CANCEL", "changes": [],
                    "reply": "没找到要取消的任务，请指明任务编号（如 T-013）。", "confidence": 0.4}
        return {
            "action": "CANCEL",
            "changes": [{"type": "CANCEL", "task_id": tid}],
            "reply": f"已取消 {tid}（{target.name}），其独占下游会一并取消，已完成的下游成果保留。",
            "confidence": 0.9,
        }

    # ---------- 2) 重做 / 回退 ----------
    if any(k in text for k in ("重做", "重跑", "重新执行", "回退", "打回", "redo")):
        if not tid:
            return {"action": "REDO", "changes": [],
                    "reply": "没找到要重做的任务，请指明任务编号。", "confidence": 0.4}
        closure = graph.downstream_closure(tid)
        return {
            "action": "REDO",
            "changes": [{"type": "REDO", "task_id": tid}],
            "reply": (f"已重做 {tid}（{target.name}），下游 {len(closure)} 个任务"
                      f"（{', '.join(closure) if closure else '无'}）随回退闭包重新排队。"),
            "confidence": 0.92,
        }

    # ---------- 3) 拆阶段 ----------
    if ("拆" in text and "阶段" in text) or ("阶段" in text and "分成" in text):
        idx = _phase_index(text) or 2
        phases = graph.phase_groups()
        if idx > len(phases):
            return {"action": "SPLIT", "changes": [],
                    "reply": f"当前只有 {len(phases)} 个阶段，第 {idx} 个不存在。", "confidence": 0.3}
        phase = phases[idx - 1]
        members = [graph.get_node(t) for t in phase["tasks"]]
        movers = members[len(members) // 2:]
        new_phase = f"阶段{idx}B {phase['name'].split(' ', 1)[-1]}（拆分）"
        changes = [{"type": "MODIFY", "task_id": m.id, "fields": {"phase": new_phase}}
                   for m in movers]
        return {
            "action": "SPLIT",
            "changes": changes,
            "reply": (f"已把「{phase['name']}」拆成两段：后半段 {len(movers)} 个任务"
                      f"（{', '.join(m.id for m in movers)}）迁到「{new_phase}」。"
                      f"注意：拆分只改分组不改依赖，图结构不变。"),
            "confidence": 0.75,
        }

    # ---------- 3.5) 新增阶段（问题4：插入粒度支持「阶段」） ----------
    if NEW_PHASE_RE.search(text):
        title = _quoted_name(text) or _extract_task_name(text, "新阶段")
        title = re.sub(r"^(一个|一步|个)", "", title).strip("，。 、,.")
        if title and "阶段" not in title:
            title = f"新增阶段 {title}"
        if not title:
            title = "新增阶段"
        # 锚点阶段：把新阶段标题从指令里去掉后再识别（「在测试阶段后面加一个数据迁移阶段」）
        anchor_phase = None
        probe = text.replace(title, "") if title else text
        if probe != text:
            anchor_phase = _detect_phase(graph, probe)
        else:
            anchor_phase = None
        kickoff_id = _next_id(graph)
        kickoff = TaskNode(
            id=kickoff_id, name=f"{title} · 启动与任务分解",
            type="architect", phase=title, deps=[], assignee_type="architect",
            status=st.PENDING, priority="P0",
            artifact=f"{title} 阶段计划",
            dod="阶段任务分解完成，进出口准则明确",
            description=f"AI 指令新增的阶段（锚点：{anchor_phase or '追加到最后'}），"
                        "先落一个启动任务，后续可在列表里继续往该阶段添加任务。",
        ).to_dict()
        changes: List[Dict[str, Any]] = [{"type": "INSERT", "node": kickoff}]
        if anchor_phase:
            tails = _phase_tails(graph, anchor_phase)
            if tails:
                kickoff["deps"] = tails
            # phase_after 由 main.py 在落图后调整阶段列顺序
            changes[0]["phase_after"] = anchor_phase
        return {
            "action": "INSERT",
            "changes": changes,
            "reply": (f"已新增阶段「{title}」"
                      f"（{'插在 ' + anchor_phase + ' 之后' if anchor_phase else '追加到最后'}），"
                      f"并在该阶段放入启动任务 {kickoff_id}；可继续在该阶段下添加具体任务。"),
            "confidence": 0.85,
        }

    # ---------- 4) 换智能体（assignee 调整） ----------
    if any(k in text for k in ("交给", "换成", "改为由", "指派")) and tid:
        return {
            "action": "MODIFY",
            "changes": [{"type": "MODIFY", "task_id": tid,
                         "fields": {"assignee_type": agent}}],
            "reply": f"已把 {tid}（{target.name}）的认领方改为 {agent} Agent，下一轮调度重新派发。",
            "confidence": 0.9,
        }

    # ---------- 5) 临时调用智能体（补文档类） ----------
    if any(k in text for k in ("补一份", "临时", "调用", "加急", "插一份")):
        name = _quoted_name(text) or "临时任务：" + _strip_noise(text)[:18]
        deps = [tid] if tid else []
        return {
            "action": "INVOKE",
            "changes": [{"type": "INVOKE", "agent_type": agent, "name": name,
                         "deps": deps, "artifact": "一次性交付物"}],
            "reply": (f"已生成一次性 {agent} 任务（P0 最高优先级，依赖 "
                      f"{deps or '无'}），下一轮优先派发。"),
            "confidence": 0.88,
        }

    # ---------- 6) 插入任务 / 加门禁（v2：定位增强） ----------
    if any(k in text for k in ("插入", "新增", "加一个", "加个", "添加", "补一个",
                               "加一步", "增加", "加一个新任务")):
        is_gate = any(k in text for k in ("门禁", "校验", "检查", "lint", "性能")) \
            or ("测试" in text and "加" in text)
        task_type = "test" if is_gate else ("review" if "评审" in text else agent)
        name = _quoted_name(text) or _extract_task_name(text, "门禁" if is_gate else "新任务")
        new_id = _next_id(graph)

        # 6.1 定位锚点：某任务之前 > 某任务之后 > 某阶段末尾 > 无锚点
        anchor_task = None
        if TASK_ID_RE.search(text):
            anchor_task = target
        before = bool(BEFORE_RE.search(text)) and anchor_task is not None
        after = bool(AFTER_RE.search(text)) and anchor_task is not None

        phase_name = _detect_phase(graph, text)
        if anchor_task and not phase_name:
            phase_name = anchor_task.phase

        if before and anchor_task:
            deps = list(anchor_task.deps)
            phase_name = anchor_task.phase
            changes = [{"type": "INSERT", "node": None},
                       {"type": "MODIFY", "task_id": anchor_task.id,
                        "fields": {"deps": [new_id]}, "relink": True}]
        elif anchor_task and (after or not phase_name):
            deps = [anchor_task.id]
            phase_name = anchor_task.phase
            changes = [{"type": "INSERT", "node": None}]
        elif phase_name:
            deps = _phase_tails(graph, phase_name)
            changes = [{"type": "INSERT", "node": None}]
        elif is_gate:
            # 门禁类没有指明位置时，默认落进「测试」阶段，依赖上一阶段的尾部任务
            phases = graph.phase_groups()
            phase_name = next((p["name"] for p in phases if "测试" in p["name"]),
                              phases[-1]["name"] if phases else "阶段一 自定义工作项")
            names = [p["name"] for p in phases]
            idx = names.index(phase_name) if phase_name in names else len(names) - 1
            deps = _phase_tails(graph, names[idx - 1]) if idx > 0 else []
            changes = [{"type": "INSERT", "node": None}]
        else:
            deps = []
            phase_name = (graph.phase_groups()[0]["name"]
                          if graph.phase_groups() else "阶段一 自定义工作项")
            changes = [{"type": "INSERT", "node": None}]

        node = TaskNode(
            id=new_id, name=name, type=task_type, phase=phase_name, deps=deps,
            assignee_type=task_type, status=st.PENDING,
            priority="P0" if is_gate else "P1",
            artifact="门禁报告" if is_gate else "新增产出物",
            dod="门禁放行（Lint/Test 通过）" if is_gate else "任务产出物符合描述",
            description=f"AI 指令插入：{text}",
        ).to_dict()
        changes[0]["node"] = node

        if before and anchor_task:
            reply = (f"已把 {new_id}「{name}」插到 {anchor_task.id}（{anchor_task.name}）之前，"
                     f"并让 {anchor_task.id} 改为依赖 {new_id}（依赖重联已做环检测）。")
        elif anchor_task and after:
            reply = (f"已在 {anchor_task.id}（{anchor_task.name}）之后插入 {new_id}「{name}」"
                     f"（{task_type}，位于「{phase_name}」）。")
        elif phase_name:
            reply = (f"已在阶段「{phase_name}」末尾插入 {new_id}「{name}」"
                     f"（{task_type}，依赖 {', '.join(deps) if deps else '无'}）。")
        else:
            reply = f"已插入 {new_id}「{name}」（{task_type}，依赖 {deps or '无'}）。"
        return {
            "action": "INSERT",
            "changes": changes,
            "reply": reply + " 入图后做环检测，通过才生效。",
            "confidence": 0.85,
        }

    # ---------- 7) 修改方案 ----------
    if any(k in text for k in ("改成", "修改", "调整", "改为", "变更方案")) and tid:
        return {
            "action": "MODIFY",
            "changes": [{"type": "MODIFY", "task_id": tid,
                         "fields": {"description": _strip_noise(text)}}],
            "reply": f"已更新 {tid}（{target.name}）的方案描述；如需下游一起重做，请再说「重做 {tid}」。",
            "confidence": 0.7,
        }

    return {
        "action": "UNKNOWN",
        "changes": [],
        "reply": ("没听懂这条指令。可以这样说：「在阶段二里面添加一个数据库设计任务」"
                  "「在 T-011 后插入一个配置校验任务」「在测试阶段后面加一个数据迁移阶段」"
                  "「重做 T-007」「取消 T-016」「补一份接口说明文档」「把 T-009 交给测试 Agent」。"),
        "confidence": 0.2,
    }


def chat(graph, text: str, context: str = "") -> dict:
    """v12 增强：开放式对话。当用户输入不是流程变更指令时，
    调 LLM 基于当前编排上下文自由回答（完全开放式，编排状态仅作附加参考）。

    返回结构与 plan() 对齐：{action, reply, confidence, changes}，
    前端 ChatPanel 可直接渲染 reply 文本。
    """
    llm = get_llm()
    system = (
        "你是「ProCode Workflow 多智能体开发编排器」的 AI 助手。"
        "用户可能问编排器相关问题（进度、测试、节点、历史记录），也可能自由聊天。"
        "请用中文简洁、友好地回答。涉及编排状态时参考下方上下文，不要编造数据；"
        "上下文里没有的就直说不知道。\n\n"
        "【当前编排上下文】\n" + (context.strip() or "（暂无上下文，可自由回答）")
    )
    reply = ""
    try:
        reply = (llm.generate_text(text, system=system, max_tokens=700) or "").strip()
    except Exception:  # noqa: BLE001
        reply = ""
    if not reply:
        # 调不通时给出**精准原因**，而不是笼统说「离线模式」，方便用户一次改对
        detail = getattr(llm, "last_error", "") or ""
        ks = config.key_status()
        if config.llm_mode() != "openai":
            tip = ("当前 llm_mode=mock（离线占位，不会联网）。"
                   "把 backend/llm_config.json 的 llm_mode 改成 openai、"
                   "并填入真实 openai_api_key，重启后端即可自由对话。")
        elif not ks["ok"]:
            tip = "大模型未真正接入：" + ks["reason"] + "。填好后重启后端即可自由对话。"
        elif detail:
            tip = "大模型调用失败：" + detail + "（检查密钥是否有效、网络是否可达、模型名是否正确）"
        else:
            tip = "大模型返回为空，请稍后重试。"
        reply = "⚠️ " + tip + "\n\n" \
                "在此之前你仍可用流程变更指令：" \
                "「在 T-011 后插入一个任务」「重做 T-007」「加一个测试门禁」。"
        if context.strip():
            reply += "\n\n当前编排状态：\n" + context.strip()
    return {"action": "CHAT", "reply": reply, "confidence": 0.9, "changes": []}


if __name__ == "__main__":
    from demo_graph import build_demo_graph
    g = build_demo_graph()
    for cmd in ("在阶段二里面添加一个任务，任务内容为数据库升级的设计",
                "在 T-011 后插入一个配置校验任务",
                "在 T-011 前面加一个代码格式化步骤",
                "在测试阶段后面加一个数据迁移阶段",
                "加一个性能测试门禁"):
        r = plan(g, cmd)
        print(f"\n> {cmd}\n  [{r['action']}] {r['reply']}")
        for c in r["changes"]:
            node = c.get("node")
            print(f"   - {c['type']} "
                  f"{node['id'] if node else c.get('task_id')} "
                  f"phase={node['phase'] if node else '-'} deps={node['deps'] if node else c.get('fields')}")
