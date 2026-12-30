"""meeting.py — 共识性决策评审会引擎（AutoGen 0.2 GroupChat / GroupChatManager）

设计目标（对应用户新的需求设计）：
  把原来「需求分析师 → 需求评审 → 文档汇编」的**串行流水线**，改造成
  **AutoGen 0.2 的 GroupChat + GroupChatManager 群体讨论/评审会**：
    · 多个角色在同一个会话里轮流发言、互相质询、修订、复评；
    · 由 GroupChatManager 通过自定义 speaker_selection_func 决定下一个发言人，
      而不是写死 for 循环；
    · 以「分歧清零 → 共识性决策」为收敛条件：每条异议登记为分歧，
      提案人修订、提出人复评后闭环；全部闭环则主席宣布共识达成；
      轮次耗尽仍有分歧时由主席裁决，并在纪要里标注未决项；
    · 会议秘书提交纪要，最终产物由程序按统一模板汇编（保证 SRS 可解析）。

离线约束（重要）：
  项目是零第三方依赖的 MockLLM 演示。这里**真用 AutoGen 0.2 的类**
  （GroupChat / GroupChatManager / ConversableAgent），但做到完全不调用真实 LLM：
    · 所有 Agent 与 Manager 均 llm_config=False；
    · 发言内容由 register_reply 挂到 llm.py 的 MockLLM（规则引擎）生成；
    · 发言权用自定义 speaker_selection_func（不用 auto，auto 会调 LLM 选人）；
    · 终止用 Manager 的 is_termination_msg（识别主席的「共识达成」）。
  发言 LLM 由 config 统一决定：默认 Mock；在 llm_config.json 把 llm_mode 改为
  "openai" 并填密钥后，会议发言也走真实模型（失败自动回退 Mock）。

兼容约束：
  AutoGen 缺失时（未 pip install pyautogen）自动回退到内置的等价群聊循环，
  产物结构完全一致，保证 main.py / requirement.py 永远可 import、可演示。
"""
from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

import config
from llm import MockLLM

# =====================================================================
# 参会角色
# =====================================================================
ROLES: List[Dict[str, str]] = [
    {"key": "analyst",   "name": "需求分析师", "llm_type": "architect",
     "duty": "起草需求条目与验收标准，回应异议并修订提案"},
    {"key": "reviewer",  "name": "需求评审",   "llm_type": "review",
     "duty": "复核验收标准可测性，登记分歧"},
    {"key": "user_rep",  "name": "用户代表",   "llm_type": "default",
     "duty": "从业务与验收立场对提案提出异议"},
    {"key": "architect", "name": "设计评审",   "llm_type": "architect",
     "duty": "评审 WBS 结构、依赖完整性、产出物与完成判据"},
    {"key": "qa",        "name": "可行性测试", "llm_type": "test",
     "duty": "评审智能体可认领性、评审覆盖、测试兜底"},
    {"key": "rollback",  "name": "回滚预案",   "llm_type": "review",
     "duty": "评审关键阶段的回滚预案与失败退路"},
    {"key": "secretary", "name": "会议秘书",   "llm_type": "doc",
     "duty": "汇总讨论过程，提交会议纪要"},
    {"key": "chair",     "name": "评审主席",   "llm_type": "default",
     "duty": "判定分歧是否清零，宣布共识或作出主席裁决"},
]
ROLE_BY_KEY = {r["key"]: r for r in ROLES}

STANCE_LABEL = {
    "propose": "提案", "object": "异议", "revise": "修订",
    "recheck": "复评", "minutes": "纪要", "consent": "共识", "ruling": "裁决",
}

# AutoGen 0.2 的 GroupChat 只认这些发言角色；主席不参与普通讨论，只在收敛时发言
DISCUSSION_ROLES = ("analyst", "reviewer", "user_rep", "architect", "qa", "rollback")


# =====================================================================
# 数据结构
# =====================================================================
@dataclass
class AgendaItem:
    """一项议题。requirement 阶段一项 = 一个 FR/NFR；plan 阶段一项 = 一条方案校验。"""
    id: str
    title: str
    phase: str                                  # "requirement" | "plan"
    proposal: str
    objections: List[Dict[str, str]] = field(default_factory=list)
    presenter: str = "analyst"                  # 提案人角色 key
    final_text: str = ""                        # 共识后的定稿文本
    status: str = "open"                        # open / consented
    revisions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "title": self.title, "phase": self.phase,
            "proposal": self.proposal, "presenter": self.presenter,
            "objections": list(self.objections), "final_text": self.final_text,
            "status": self.status, "revisions": list(self.revisions),
        }


@dataclass
class Disagreement:
    id: str
    item_id: str
    item_title: str
    raised_by: str
    raised_by_name: str
    claim: str
    suggestion: str
    raised_round: int
    status: str = "open"                        # open / revised / resolved / adjudicated
    resolution: str = ""
    resolved_round: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "item_id": self.item_id, "item_title": self.item_title,
            "raised_by": self.raised_by, "raised_by_name": self.raised_by_name,
            "claim": self.claim, "suggestion": self.suggestion,
            "raised_round": self.raised_round, "status": self.status,
            "resolution": self.resolution, "resolved_round": self.resolved_round,
        }


@dataclass
class Speech:
    round: int
    speaker: str
    speaker_name: str
    stance: str
    item_id: str
    content: str
    llm_driven: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "round": self.round, "speaker": self.speaker,
            "speaker_name": self.speaker_name, "stance": self.stance,
            "stance_label": STANCE_LABEL.get(self.stance, self.stance),
            "item_id": self.item_id, "content": self.content,
            "llm_driven": bool(self.llm_driven),
        }


@dataclass
class Turn:
    """发言队列里的一轮：由谁、以什么立场、针对哪个议题发言。"""
    agent: str
    stance: str
    item_id: str = ""
    objection: Optional[Dict[str, str]] = None


@dataclass
class MeetingConfig:
    max_round: int = 0                          # 0 = 自动（议题数推算）；调小可复现主席裁决
    force_adjudication: bool = False            # 显式演示「轮次耗尽 → 主席裁决」
    llm_mode: str = ""   # 留空则跟随 config（环境变量 / llm_config.json / 默认 mock）
    title: str = "需求设计与方案验证联合评审会"
    # 真模型发言预算：串行几十轮真实调用会让方案验证卡数分钟（曾卡在 78%），
    # 前 N 轮用真实模型产出专业意见，其余用确定性规则底稿，保证会议必然收敛。
    llm_budget: int = 3
    llm_timeout: float = 8.0


# =====================================================================
# 会议导演：状态机 + 分歧登记 + 共识判定
# =====================================================================
class MeetingDirector:
    """持有会议全部状态，供 AutoGen 的 speaker_selection_func / reply_func 驱动。"""

    def __init__(self, items: List[AgendaItem], config: MeetingConfig) -> None:
        self.items = items
        self.item_by_id = {it.id: it for it in items}
        self.config = config
        # 评审发言是否走真实模型：默认跟随 config.real_enabled()（有 key 即用真模型）。
        # meeting_config.llm_mode="mock" 可显式强制离线；真模型调用失败时逐条回退 Mock。
        self.llm = MockLLM()
        self.real_llm = None
        mode = (config.llm_mode or "").strip().lower()
        if mode == "mock":
            self.use_real = False
        else:
            try:
                import config as _cfg
                enabled = True if mode == "llm" else bool(_cfg.real_enabled())
            except Exception:                      # noqa: BLE001
                enabled = False
            if enabled:
                try:
                    from llm import get_llm as _get_llm
                    candidate = _get_llm()
                    # 只有真正可用的 OpenAI 兼容实例才算真模型
                    if candidate is not None and hasattr(candidate, "generate_text"):
                        self.real_llm = candidate
                except Exception:                  # noqa: BLE001
                    self.real_llm = None
            self.use_real = self.real_llm is not None
        self.queue: Deque[Turn] = deque()
        self.speeches: List[Speech] = []
        self.disagreements: List[Disagreement] = []
        self.round_no = 0
        self._d_no = 0
        self.consensus: Dict[str, Any] = {}
        self.ruling_note = ""
        self._llm_calls = 0
        self._llm_budget = max(0, int(getattr(config, "llm_budget", 3)))
        self._llm_timeout = float(getattr(config, "llm_timeout", 8.0) or 8.0)
        self._build_queue()

    # ---------------- 发言队列 ----------------
    def _ensure_objection(self, item: AgendaItem) -> None:
        """没有预设异议时补一条通用异议，保证每项议题都经历真实的讨论拉锯。"""
        if item.objections:
            return
        item.objections = [{
            "by": "reviewer",
            "claim": f"「{item.title}」的验收判据缺少量化描述，无法判定是否通过",
            "suggestion": "补充可测量的阈值/时限/成功率，并明确异常分支的兜底判据",
        }]

    def _build_queue(self) -> None:
        for it in self.items:
            self._ensure_objection(it)
            self.queue.append(Turn(it.presenter, "propose", it.id))
            for ob in it.objections:
                self.queue.append(Turn(ob.get("by", "reviewer"), "object", it.id, ob))
            self.queue.append(Turn(it.presenter, "revise", it.id))
            for ob in it.objections:
                self.queue.append(Turn(ob.get("by", "reviewer"), "recheck", it.id, ob))
        self.queue.append(Turn("secretary", "minutes"))

        # 轮次预算：留出 host 首条消息与 chair 收敛轮
        full = list(self.queue)
        budget = self.config.max_round or (len(full) + 3)
        truncated = False
        if self.config.force_adjudication:
            # 会议中途被强制中断：砍掉后半段讨论
            keep = max(2, len(full) // 2)
            self.queue = deque(full[:keep])
            truncated = True
        else:
            limit = max(3, budget - 3)
            if len(full) > limit:
                self.queue = deque(full[:limit])
                truncated = True

        if truncated:
            # 关键：轮次耗尽时去掉「修订/复评」轮，让已登记的异议真实地保持
            # 未闭环状态，这样主席才会走裁决分支，而不是误判为一致通过。
            cut = [t for t in self.queue
                   if t.stance not in ("revise", "recheck")]
            if not any(t.stance == "object" for t in cut):
                # 截断点连一条异议都没覆盖到 → 补到第一条异议之后
                first = next((i for i, t in enumerate(full)
                              if t.stance == "object"), None)
                if first is not None:
                    cut = [t for t in full[:first + 1]
                           if t.stance not in ("revise", "recheck")]
            self.queue = deque(cut)
        self.queue.append(Turn("chair", "consent"))
        self.max_round = len(self.queue) + 3

    # ---------------- 供 AutoGen 调用 ----------------
    def peek_agent(self) -> str:
        if not self.queue:
            return "chair"
        return self.queue[0].agent

    def force_close(self) -> None:
        """轮次即将耗尽：截断队列，直接进入主席收敛/裁决。"""
        if self.queue and self.queue[-1].stance != "consent":
            self.queue = deque([Turn("chair", "consent")])
        elif not self.queue:
            self.queue = deque([Turn("chair", "consent")])

    def speak(self, agent_key: str, messages: List[Dict[str, Any]]) -> str:
        """生成一条发言：推进状态机、登记/闭环分歧、写入会议记录。"""
        turn = self.queue.popleft() if self.queue else Turn("chair", "consent")
        # 轮次兜底时可能被强制改派主席
        if turn.agent != agent_key:
            turn = Turn("chair", "consent")
        self.round_no += 1
        role = ROLE_BY_KEY.get(agent_key, ROLES[0])
        base = self._llm_draft(agent_key, turn)
        llm_driven = bool(getattr(self, "_last_llm_driven", False))
        content = self._compose(turn, agent_key, role, base)
        self.speeches.append(Speech(
            round=self.round_no, speaker=agent_key,
            speaker_name=role["name"], stance=turn.stance,
            item_id=turn.item_id, content=content,
            llm_driven=llm_driven,
        ))
        return content

    def _llm_draft(self, agent_key: str, turn: Turn) -> str:
        """发言底稿：有真实模型则按议题生成专业意见，失败/离线回退 MockLLM。"""
        role = ROLE_BY_KEY.get(agent_key, ROLES[0])
        item = self.item_by_id.get(turn.item_id)
        stance_cn = STANCE_LABEL.get(turn.stance, turn.stance)
        item_desc = ""
        if item is not None:
            proposal = getattr(item, "proposal", "") or ""
            evidence = getattr(item, "evidence", "") or ""
            item_desc = f"\n议题：{item.title}\n提案：{proposal}\n证据：{evidence}"
        prompt = (
            f"你是「{role['name']}」，职责：{role['duty']}。"
            f"当前立场：{stance_cn}。{item_desc}\n\n"
            "请针对该议题给出具体、可核验的专业意见：认可什么、质疑什么、"
            "风险与量化判据是什么、最小修复建议是什么。"
            "必须引用议题里的具体内容，禁止套话（如『无硬伤通过』『已闭环』）。"
            "只输出发言正文，控制在 3—6 句。"
        )
        if self.use_real and self.real_llm is not None and self._llm_calls < self._llm_budget:
            self._llm_calls += 1
            try:
                out = (self.real_llm.generate_text(
                    prompt, system="你是严谨的软件工程评审专家，只输出具体专业意见。",
                    max_tokens=400, timeout=self._llm_timeout) or "").strip()
                if len(out) >= 12:
                    self._last_llm_driven = True
                    return out
            except Exception:                      # noqa: BLE001 - 失败逐条回退 Mock
                pass
        self._last_llm_driven = False
        fallback_prompt = f"{role['duty']}；议题：{item.title if item else '会议收敛'}"
        try:
            return self.llm.generate(fallback_prompt, task_type=role["llm_type"])
        except Exception:                        # noqa: BLE001 - 底稿失败不影响会议
            return f"【{role['name']}】已按职责完成本轮发言。"

    # ---------------- 发言内容 ----------------
    def _compose(self, turn: Turn, agent_key: str,
                 role: Dict[str, str], base: str) -> str:
        item = self.item_by_id.get(turn.item_id)
        label = STANCE_LABEL.get(turn.stance, turn.stance)
        head = f"【{label}｜{role['name']}·{agent_key}】"
        scope = f"议题 {turn.item_id}「{item.title}」" if item else "全体议题"

        if turn.stance == "propose":
            assert item is not None
            return (f"{head} {scope}\n"
                    f"底稿：{base}\n"
                    f"提案：{item.proposal}\n"
                    f"请各位评审提出异议，本议题以分歧清零为通过条件。")

        if turn.stance == "object":
            assert item is not None
            ob = turn.objection or {}
            self._d_no += 1
            did = f"D-{self._d_no:03d}"
            d = Disagreement(
                id=did, item_id=item.id, item_title=item.title,
                raised_by=ob.get("by", agent_key),
                raised_by_name=role["name"],
                claim=ob.get("claim", "该条目判据不足"),
                suggestion=ob.get("suggestion", "请补充量化判据"),
                raised_round=self.round_no,
            )
            self.disagreements.append(d)
            return (f"{head} {scope} → 登记分歧 {did}\n"
                    f"底稿：{base}\n"
                    f"异议：{d.claim}\n"
                    f"建议：{d.suggestion}\n"
                    f"状态：OPEN，待提案人修订后由本席复评。")

        if turn.stance == "revise":
            assert item is not None
            opened = [d for d in self.disagreements
                      if d.item_id == item.id and d.status == "open"]
            lines = []
            for d in opened:
                d.status = "revised"
                d.resolution = f"采纳建议并修订：{d.suggestion}"
                item.revisions.append(f"{d.id} → {d.suggestion}")
                lines.append(f"  · {d.id} 已修订：{d.suggestion}")
            item.final_text = (item.proposal + "｜修订：" +
                               "；".join(d.suggestion for d in opened)) if opened else item.proposal
            return (f"{head} {scope} → 逐条回应 {len(opened)} 项分歧\n"
                    f"底稿：{base}\n" + "\n".join(lines) +
                    f"\n修订稿：{item.final_text}\n请原提出人复评。")

        if turn.stance == "recheck":
            assert item is not None
            ob = turn.objection or {}
            d = next((x for x in self.disagreements
                      if x.item_id == item.id
                      and x.raised_by == ob.get("by", agent_key)
                      and x.status in ("open", "revised")), None)
            if d:
                d.status = "resolved"
                d.resolved_round = self.round_no
                d.resolution = d.resolution or "提案人已采纳，异议闭环"
                tail = f"{d.id} 复评通过，异议闭环（CLOSED）。"
            else:
                tail = "本议题无未决异议。"
            return (f"{head} {scope} → 复评\n"
                    f"底稿：{base}\n"
                    f"复核结论：修订稿已覆盖本席提出的判据要求，{tail}")

        if turn.stance == "minutes":
            total = len(self.items)
            closed = sum(1 for d in self.disagreements
                         if d.status in ("resolved", "adjudicated"))
            return (f"{head} 会议记录汇总\n"
                    f"底稿：{base}\n"
                    f"本场共 {total} 项议题、{len(self.speeches)} 轮发言、"
                    f"登记 {len(self.disagreements)} 项分歧，已闭环 {closed} 项；"
                    f"现提交主席做收敛判定。")

        # ---- 主席：收敛 or 裁决 ----
        open_ds = [d for d in self.disagreements
                   if d.status in ("open", "revised")]
        unanimous = not open_ds
        if unanimous:
            method, note = "unanimous", "全部分歧已清零，形成共识性决策。"
            statement = "全体参会角色对全部议题无异议，会议一致通过。"
        else:
            method = "chair_ruling"
            note = f"轮次耗尽仍有 {len(open_ds)} 项分歧未闭环，由评审主席裁决后收敛。"
            for d in open_ds:
                d.status = "adjudicated"
                d.resolution = d.resolution or "主席裁决：按修订稿执行，残留争议列为未决项"
                d.resolved_round = self.round_no
            statement = ("除纪要所列未决项外，其余议题按修订稿通过；"
                         "未决项由主席裁决并转入后续迭代跟踪。")
        for it in self.items:
            it.status = "consented"
            if not it.final_text:
                it.final_text = it.proposal
        self.ruling_note = note
        self.consensus = {
            "reached": True,
            "method": method,
            "unanimous": unanimous,
            "rounds": self.round_no,
            "agenda_items": len(self.items),
            "disagreements_total": len(self.disagreements),
            "disagreements_resolved": sum(
                1 for d in self.disagreements if d.status == "resolved"),
            "disagreements_adjudicated": sum(
                1 for d in self.disagreements if d.status == "adjudicated"),
            "undecided": [d.id for d in open_ds] if not unanimous else [],
            "ruling": "" if unanimous else note,
            "statement": statement,
            "note": note,
        }
        tag = "共识达成" if unanimous else "共识达成（含主席裁决）"
        undecided = ("；未决项：" + ", ".join(d.id for d in open_ds)) if open_ds else ""
        return (f"【共识｜评审主席·chair】 [{tag}]\n"
                f"收敛方式：{'分歧清零 · 一致通过' if unanimous else '分歧未清零 · 主席裁决'}\n"
                f"{note}{undecided}\n"
                f"共识结论：{statement}\n"
                f"会议到此结束，由会议秘书归档纪要并交付统一模板 SRS。")

    # ---------------- 产物 ----------------
    def minutes(self, framework: str, chat_messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        lines: List[str] = [
            f"# {self.config.title} · 会议纪要",
            "",
            f"- 会议编号：{self._meeting_id()}",
            f"- 组织框架：{framework}",
            f"- 收敛规则：分歧登记 → 提案修订 → 提出人复评 → 清零一致通过；轮次耗尽由主席裁决",
            f"- 参会角色：{', '.join(r['name'] for r in ROLES)}",
            f"- 议题数：{len(self.items)}（需求 {sum(1 for i in self.items if i.phase == 'requirement')} / "
            f"方案验证 {sum(1 for i in self.items if i.phase == 'plan')}）",
            f"- 发言轮次：{len(self.speeches)}；分歧：{len(self.disagreements)} 项",
            "",
            "## 一、议程与结论",
            "",
            "| 议题 | 阶段 | 定稿状态 | 修订轮次 |",
            "| --- | --- | --- | --- |",
        ]
        for it in self.items:
            lines.append(f"| {it.id} {it.title} | {'需求规格' if it.phase == 'requirement' else '方案验证'} "
                         f"| {'一致通过' if it.status == 'consented' else '讨论中'} "
                         f"| {len(it.revisions)} |")
        lines += ["", "## 二、分歧登记与闭环", "",
                  "| 编号 | 议题 | 提出人 | 异议 | 处理 | 状态 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for d in self.disagreements:
            st = {"open": "未决", "revised": "已修订待复评",
                  "resolved": "已闭环", "adjudicated": "主席裁决"}.get(d.status, d.status)
            lines.append(f"| {d.id} | {d.item_id} | {d.raised_by_name} | "
                         f"{_cell(d.claim)} | {_cell(d.resolution or '待修订')} | {st} |")
        c = self.consensus
        lines += ["", "## 三、共识性决策", "",
                  f"- 收敛方式：**{'分歧清零 · 一致通过' if c.get('unanimous') else '主席裁决后收敛'}**",
                  f"- 是否达成共识：{'是' if c.get('reached') else '否'}",
                  f"- 一致通过轮次：{c.get('rounds', 0)}",
                  f"- 已闭环分歧：{c.get('disagreements_resolved', 0)}；"
                  f"裁决分歧：{c.get('disagreements_adjudicated', 0)}",
                  f"- 未决项：{', '.join(c.get('undecided') or []) or '无'}",
                  f"- 结论：{c.get('statement', '')}",
                  ""]
        if c.get("ruling"):
            lines += [f"> 主席裁决：{c['ruling']}", ""]
        lines += ["## 四、发言记录（AutoGen GroupChat 消息轨迹）", ""]
        for s in self.speeches:
            first = s.content.splitlines()[0]
            lines.append(f"- **R{s.round:02d} {s.speaker_name}（{s.stance}）** {first}")
        return {
            "text": "\n".join(lines),
            "meeting_id": self._meeting_id(),
        }

    def _meeting_id(self) -> str:
        if not hasattr(self, "_mid"):
            self._mid = "MTG-" + time.strftime("%Y%m%d-%H%M%S")
        return self._mid

    def result(self, framework: str, chat_messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        mm = self.minutes(framework, chat_messages)
        return {
            "meeting_id": mm["meeting_id"],
            "framework": framework,
            "title": self.config.title,
            "roles": [dict(r) for r in ROLES],
            "agenda": [it.to_dict() for it in self.items],
            "transcript": [s.to_dict() for s in self.speeches],
            "disagreements": [d.to_dict() for d in self.disagreements],
            "consensus": dict(self.consensus),
            "minutes": mm["text"],
            "chat_messages": chat_messages,
            "llm": {
                "enabled": bool(self.use_real),
                "transport": getattr(self.real_llm, "transport", ""),
                "driven_speeches": sum(1 for s in self.speeches if s.llm_driven),
                "fallback_speeches": sum(1 for s in self.speeches if not s.llm_driven),
                "total_speeches": len(self.speeches),
                "calls": getattr(self.real_llm, "call_count", 0),
                "last_error": getattr(self.real_llm, "last_error", ""),
            },
            "summary": (f"{len(self.items)} 项议题 / {len(self.speeches)} 轮发言 / "
                        f"{len(self.disagreements)} 项分歧；"
                        f"收敛方式：{'一致通过' if self.consensus.get('unanimous') else '主席裁决'}"),
        }


def _cell(text: str) -> str:
    """表格单元格：去掉会破坏 Markdown 表格的竖线与换行。"""
    return re.sub(r"[\|\r\n]+", " ", str(text)).strip()[:90]


# =====================================================================
# 对外入口：ConsensusMeeting.run()
# =====================================================================
class ConsensusMeeting:
    """一次评审会。优先走 AutoGen 0.2 真框架，缺失时回退内置群聊循环。"""

    def __init__(self, items: List[AgendaItem],
                 config: Optional[MeetingConfig] = None) -> None:
        self.config = config or MeetingConfig()
        self.director = MeetingDirector(items, self.config)

    def run(self, *, use_autogen: bool = True) -> Dict[str, Any]:
        if use_autogen:
            try:
                return self._run_autogen()
            except Exception as e:                # noqa: BLE001 - 框架异常不阻断演示
                return self._run_fallback(reason=f"AutoGen 运行异常：{e}")
        return self._run_fallback(reason="显式禁用 AutoGen")

    # ---------------- 真框架 ----------------
    def _run_autogen(self) -> Dict[str, Any]:
        import autogen
        from autogen import (ConversableAgent, GroupChat,
                            GroupChatManager, UserProxyAgent)

        d = self.director
        agents: Dict[str, Any] = {}
        for r in ROLES:
            a = ConversableAgent(
                r["key"], llm_config=False, human_input_mode="NEVER",
                code_execution_config=False, default_auto_reply="",
                system_message=f"你是{r['name']}。职责：{r['duty']}。"
                               f"发言须简短、围绕当前议题、明确立场。",
            )
            a.register_reply(
                [autogen.ConversableAgent, None],
                self._make_reply(r["key"]), config=None, position=0,
            )
            agents[r["key"]] = a

        def select_speaker(last_speaker, groupchat):
            # 轮次预算兜底：快要跑满 max_round 就交给主席收敛/裁决
            if len(groupchat.messages) >= d.max_round - 3:
                d.force_close()
            return agents[d.peek_agent()]

        def is_termination(msg) -> bool:
            return "[共识达成" in str(msg.get("content", "") or "")

        gc = GroupChat(
            agents=[agents[r["key"]] for r in ROLES],
            messages=[], max_round=d.max_round,
            speaker_selection_method=select_speaker,
            allow_repeat_speaker=True,
        )
        mgr = GroupChatManager(
            groupchat=gc, name="chat_manager", llm_config=False,
            human_input_mode="NEVER", code_execution_config=False,
            is_termination_msg=is_termination, silent=True,
        )
        host = UserProxyAgent(
            "host", llm_config=False, human_input_mode="NEVER",
            code_execution_config=False, default_auto_reply="",
        )
        kickoff = (f"{self.config.title}现在开始。共 {len(d.items)} 项议题，"
                   f"请按主持流程提案、质询、修订、复评，最终收敛到共识性决策。")
        host.initiate_chat(mgr, message=kickoff, silent=True)

        # 若未走到主席收敛（例如轮次预算异常），兜底补一次收敛发言
        if not d.consensus:
            d.speak("chair", gc.messages)
        msgs = [{"name": m.get("name"), "role": m.get("role"),
                 "content": m.get("content")} for m in gc.messages]
        speech_src = ("真实模型发言" if getattr(d, "use_real", False) else "规则兜底发言")
        framework = (f"AutoGen {getattr(autogen, '__version__', '0.2.x')} · "
                     "GroupChat + GroupChatManager（speaker_selection_func=自定义，"
                     "llm_config=False，%s）" % speech_src)
        return d.result(framework, msgs)

    def _make_reply(self, agent_key: str):
        def _reply(recipient, messages, sender, config):
            content = self.director.speak(agent_key, messages)
            return True, content
        return _reply

    # ---------------- 回退：语义等价的内置群聊循环 ----------------
    def _run_fallback(self, reason: str = "") -> Dict[str, Any]:
        d = self.director
        msgs: List[Dict[str, Any]] = [{
            "name": "host", "role": "user",
            "content": f"{self.config.title}现在开始（内置群聊循环）。",
        }]
        while d.queue:
            key = d.peek_agent()
            content = d.speak(key, msgs)
            msgs.append({"name": key, "role": "user", "content": content})
            if "[共识达成" in content:
                break
        if not d.consensus:
            d.speak("chair", msgs)
        framework = ("内置群聊循环（AutoGen 0.2 缺席时的等价回退："
                     f"{reason or 'pyautogen 未安装'}）")
        return d.result(framework, msgs)


def autogen_available() -> bool:
    """探测 AutoGen 0.2 真框架是否可用（延迟导入，不拖慢主程序启动）。"""
    try:
        import autogen                                   # noqa: F401
        from autogen import GroupChat, GroupChatManager  # noqa: F401
        return True
    except Exception:                                    # noqa: BLE001
        return False


def autogen_version() -> str:
    try:
        import autogen
        return str(getattr(autogen, "__version__", "0.2.x"))
    except Exception:                                    # noqa: BLE001
        return ""


def run_meeting(items: List[AgendaItem], *,
                config: Optional[MeetingConfig] = None,
                use_autogen: bool = True) -> Dict[str, Any]:
    """便捷入口：构造并跑完一场共识评审会。"""
    return ConsensusMeeting(items, config).run(use_autogen=use_autogen)


def _demo_items() -> List[AgendaItem]:
    return [
        AgendaItem(
            "FR-001", "用户登录与注册模块", "requirement",
            "为访客提供登录注册能力；AC：正确凭据 3 秒内登录成功，第 5 次失败锁定 10 分钟",
            [{"by": "reviewer", "claim": "锁定后的解冻时限未量化",
              "suggestion": "补充「锁定 10 分钟后自动解冻」判据"},
             {"by": "user_rep", "claim": "验证码失败与过期场景未覆盖",
              "suggestion": "补充验证码错误、过期、重发的验收分支"}]),
        AgendaItem(
            "PV-001", "WBS 结构完整性", "plan",
            "检查孤立任务与完成判据缺失",
            [{"by": "architect", "claim": "阶段一存在无下游任务，执行顺序不可判定",
              "suggestion": "补依赖或显式标注为阶段起点"}],
            presenter="architect"),
    ]


if __name__ == "__main__":
    print("=" * 66)
    print("meeting.py 自测 · AutoGen 0.2 GroupChat 共识性决策评审会")
    print("=" * 66)
    print("AutoGen 真框架可用：", autogen_available(), autogen_version())
    cases = [
        ("分歧清零 → 一致通过", MeetingConfig(title="一致通过演示"), True),
        ("轮次耗尽 → 主席裁决", MeetingConfig(title="裁决演示",
                                          force_adjudication=True), True),
        ("pyautogen 缺席 → 内置回退", MeetingConfig(title="回退演示"), False),
    ]
    for label, cfg, use in cases:
        r = run_meeting(_demo_items(), config=cfg, use_autogen=use)
        c = r["consensus"]
        print(f"\n[{label}]")
        print("  框架：", r["framework"])
        print("  结果：", r["summary"])
        print("  收敛：", c["method"], "| 未决：", c["undecided"],
              "| 闭环：", c["disagreements_resolved"],
              "| 裁决：", c["disagreements_adjudicated"])
        assert c["reached"] is True, "必须收敛到共识"
        assert r["transcript"] and r["minutes"], "必须有发言轨迹与纪要"
    print("\n自测完成：三条路径均收敛到共识性决策。")
