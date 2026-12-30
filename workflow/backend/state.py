"""state.py — 任务状态机（角色 A 交付物之三）

8 态状态机，唯一权威定义。graph.py / engine.py / 前端状态映射全部以本文件为准。

状态流转（与《设计方案》3.2 一致）：

    pending --ready--> ready --claim--> claimed --start--> running
    running --pass--> review --pass--> done
    running --fail--> failed --retry--> ready        （attempts < 上限）
    failed  --give_up--> cancelled                   （attempts >= 上限）
    running/claimed/review/done --cancel--> cancelled
    done/review/failed/claimed/running --redo--> pending   （REDO 回退闭包）

终态：done / cancelled
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

# ---------- 状态常量 ----------
PENDING = "pending"
READY = "ready"
CLAIMED = "claimed"
RUNNING = "running"
REVIEW = "review"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"

STATES: Tuple[str, ...] = (
    PENDING, READY, CLAIMED, RUNNING, REVIEW, DONE, FAILED, CANCELLED,
)

#: 终态：不会再自动流转
TERMINAL_STATES = frozenset({DONE, CANCELLED})

#: 活跃态：占用调度周期、需等待
ACTIVE_STATES = frozenset({CLAIMED, RUNNING, REVIEW})

#: 合法转移表（目标状态集合）
TRANSITIONS: Dict[str, frozenset] = {
    PENDING:   frozenset({READY, CANCELLED}),
    READY:     frozenset({CLAIMED, PENDING, CANCELLED}),
    CLAIMED:   frozenset({RUNNING, READY, PENDING, CANCELLED}),
    RUNNING:   frozenset({REVIEW, DONE, FAILED, PENDING, CANCELLED}),
    REVIEW:    frozenset({DONE, FAILED, PENDING, CANCELLED}),
    DONE:      frozenset({PENDING, CANCELLED}),          # REDO 回退
    FAILED:    frozenset({READY, PENDING, CANCELLED}),
    CANCELLED: frozenset({PENDING}),                     # REDO 复活
}

#: 事件驱动的状态机： (当前状态, 事件) -> 下一状态
EVENT_TABLE: Dict[Tuple[str, str], str] = {
    (PENDING, "ready"):   READY,
    (READY, "claim"):     CLAIMED,
    (CLAIMED, "start"):   RUNNING,
    (RUNNING, "submit"):  REVIEW,
    (RUNNING, "pass"):    DONE,
    (RUNNING, "fail"):    FAILED,
    (REVIEW, "pass"):     DONE,
    (REVIEW, "fail"):     FAILED,
    (FAILED, "retry"):    READY,
    (PENDING, "cancel"):  CANCELLED,
    (READY, "cancel"):    CANCELLED,
    (CLAIMED, "cancel"):  CANCELLED,
    (RUNNING, "cancel"):  CANCELLED,
    (REVIEW, "cancel"):   CANCELLED,
}

#: 中文标签（文档 / 前端 / 日志共用）
STATE_LABELS: Dict[str, str] = {
    PENDING:   "待执行",
    READY:     "就绪",
    CLAIMED:   "已认领",
    RUNNING:   "进行中",
    REVIEW:    "待评审",
    DONE:      "已完成",
    FAILED:    "失败",
    CANCELLED: "已取消",
}

#: 前端视觉映射建议（D 的画布 / E 的状态图标直接查这张表）
STATE_VIEW: Dict[str, Dict[str, str]] = {
    DONE:      {"color": "green",  "icon": "check",  "css": "status-done"},
    RUNNING:   {"color": "yellow", "icon": "dot",    "css": "status-running"},
    CLAIMED:   {"color": "yellow", "icon": "dot",    "css": "status-running"},
    REVIEW:    {"color": "yellow", "icon": "dot",    "css": "status-review"},
    READY:     {"color": "gray",   "icon": "circle", "css": "status-ready"},
    PENDING:   {"color": "gray",   "icon": "circle", "css": "status-pending"},
    FAILED:    {"color": "red",    "icon": "cross",  "css": "status-failed"},
    CANCELLED: {"color": "gray",   "icon": "minus",  "css": "status-cancelled"},
}

#: 优先级排序权重（0 最高）
PRIORITY_ORDER: Dict[str, int] = {"P0": 0, "P1": 1, "P2": 2}


class StateError(ValueError):
    """非法状态转移。"""


def is_valid_state(state: str) -> bool:
    return state in TRANSITIONS


def is_terminal(state: str) -> bool:
    return state in TERMINAL_STATES


def is_active(state: str) -> bool:
    return state in ACTIVE_STATES


def can_transition(src: str, dst: str) -> bool:
    """src -> dst 是否合法（被自环视为合法空操作）。"""
    if src == dst:
        return True
    return dst in TRANSITIONS.get(src, frozenset())


def next_state(current: str, event: str) -> Optional[str]:
    """给定当前状态与事件，返回下一状态；无此转移返回 None。"""
    return EVENT_TABLE.get((current, event))


def transition(node, dst: str, *, strict: bool = False) -> bool:
    """把 node.status 从当前值改为 dst。

    strict=True 时非法转移抛 StateError；默认宽松（记录即可），
    因为 C 的 REDO 回退会做 cancelled->pending 的中间态写入。
    返回是否发生了实际变更。
    """
    src = getattr(node, "status", PENDING)
    if src == dst:
        return False
    if strict and not can_transition(src, dst):
        raise StateError(f"illegal transition {src} -> {dst} on {getattr(node, 'id', '?')}")
    node.status = dst
    return True


def priority_rank(priority: str) -> int:
    """P0=0 / P1=1 / P2=2，未知值按 P1 处理。"""
    return PRIORITY_ORDER.get(priority or "P1", 1)


def describe(state: str) -> str:
    return STATE_LABELS.get(state, state)


def status_counter(nodes: List[object]) -> Dict[str, int]:
    """统计各状态任务数，8 态全部给出（缺失补 0），供前端进度条直接用。"""
    counter = {s: 0 for s in STATES}
    for n in nodes:
        s = getattr(n, "status", PENDING)
        counter[s] = counter.get(s, 0) + 1
    return counter


# =====================================================================
# 编排器设计契约（说明性常量，不参与运行时判定）
#
# 把「节点四要素 / 共享 State / 失败策略 / 审计字段」结构化，与
# 《完整功能文档.md》第十五节逐项对应，供核对与展示使用。
# 实际状态流转仍以 TRANSITIONS / EVENT_TABLE 为准；放行、回退、补偿
# 由 engine.py / change.py / router.py / gate.py 按明确规则执行，
# 这些常量不替代任何运行时判断，也不引入新依赖。
# =====================================================================

#: 13 个节点 × 四要素：输入 / 带版本产物 / 成功条件 / 失败后去哪 / 真实落点
NODE_CONTRACTS: Tuple[Dict[str, str], ...] = (
    {"node": "需求澄清 Agent", "inputs": "自然语言需求、points[]、历史疑问",
     "outputs": "疑问清单、用户故事（SRS 第 3 节）", "success": "分歧清零收敛；轮次耗尽由主席裁决",
     "on_failure": "退回需求输入；疑问挂起转人工拍板", "impl": "requirement.py / meeting.py"},
    {"node": "需求规格生成 Agent", "inputs": "澄清结论、多轮评审发言",
     "outputs": "SRS-UNIFIED-V1（sha256 冻结基线）", "success": "6 份文档 PASS 且算出 SHA-256 冻结",
     "on_failure": "重新评审；requirement/amend 人工修订后重评", "impl": "requirement.py / spec_workflow.py"},
    {"node": "需求人工审批", "inputs": "SRS 基线、验收标准、疑问清单",
     "outputs": "审批结论 + gateComments 意见", "success": "人工 approve 签字",
     "on_failure": "reject 退回规格生成；terminate 终止本次运行", "impl": "gate.py"},
    {"node": "架构与设计 Agent", "inputs": "冻结 SRS、验收标准",
     "outputs": "design_spec.json / proposal / design / 测试文档", "success": "规格含实体 / API / 文件计划，6 份文档 PASS",
     "on_failure": "退回需求人工审批重新确认", "impl": "generic_spec.py / design_spec.py"},
    {"node": "设计评审 / 人工审批", "inputs": "设计文档、方案验证报告、回滚预案",
     "outputs": "plan_revision、评审签字", "success": "设计评审通过、可行性与回滚预案齐备",
     "on_failure": "退回设计节点；gate reject 回退对应节点", "impl": "plan_review.py / gate.py"},
    {"node": "任务拆解与估算", "inputs": "DesignSpec、WBS 阶段划分",
     "outputs": "任务图、PERT / CPM 报告", "success": "无环、依赖闭合、关键路径可计算",
     "on_failure": "退回设计评审；由 change.py 增删改任务", "impl": "graph.py / se_stages.py"},
    {"node": "编码 Agent", "inputs": "任务描述、DesignSpec、验收标准",
     "outputs": "代码 diff 与 final_project 工程", "success": "业务动作落盘且通过生成前 AST / 契约硬校验",
     "on_failure": "模型不可用回退兜底模板；契约不符落盘前确定性矫正", "impl": "generic_codegen.py"},
    {"node": "自动检查（格式/编译/单测/静态扫描）", "inputs": "生成代码、测试骨架",
     "outputs": "test_result、静态检查结论、project_manifest.json", "success": "test_runner 子进程真跑 unittest 通过",
     "on_failure": "router.py 按 E0–E7 分级，R1 / R2 / R3 回退", "impl": "test_runner.py / router.py"},
    {"node": "代码评审 Agent + 人工评审", "inputs": "代码 diff、自动检查报告、历史缺陷",
     "outputs": "评审意见、code_review / quality_gate 结论", "success": "阻断级问题清零、人工门签字",
     "on_failure": "驳回退回编码节点；超阈值升级转人工", "impl": "engineering_practices.py / gate.py"},
    {"node": "测试生成与回归测试", "inputs": "验收标准、接口契约、历史用例",
     "outputs": "tests/test_*.py、逐用例结果、测试矩阵", "success": "验收用例全通过、回归无新增失败",
     "on_failure": "失败用例进入缺陷分诊，不直接放行", "impl": "test_runner.py / standard_testing.py"},
    {"node": "缺陷分诊与修复循环", "inputs": "失败用例、traceback、缺陷台账",
     "outputs": "稳定编号缺陷、修复方案、重做记录", "success": "test/fix-and-verify 返回 all_green=true",
     "on_failure": "逐条核销返工未关闭项；最多 5 轮，仍失败转人工", "impl": "finding_ledger.py / failure_fix.py"},
    {"node": "集成、发布、灰度", "inputs": "全绿产物、CI 配置、工程实践文档",
     "outputs": "finalize 最终工程、/api/final manifest、zip 包", "success": "工程可直接启动且验收测试通过",
     "on_failure": "保护现有真实产物；重置时按时间戳归档（灰度投放未实现）", "impl": "finalizer.py / artifacts.py"},
    {"node": "发布审批 / 上线", "inputs": "最终工程、风险登记册、回滚预案",
     "outputs": "审批结论、归档版本", "success": "人工门 approve + 回滚预案就绪",
     "on_failure": "驳回回退集成节点（线上流量切换未实现）", "impl": "gate.py / finalizer.py"},
)

#: 共享 State：产物 / 追溯 / 度量 / 风险 的程序化表达（字段分组，非集中式对象）
STATE_SCHEMA: Dict[str, Tuple[str, ...]] = {
    "project_id": ("project_id", "thread_id"),
    "requirement": ("raw_text", "user_stories", "acceptance_criteria", "status", "trace_ids"),
    "design": ("architecture", "data_model", "api_contract", "review_status"),
    "tasks": ("wbs", "estimate", "dependencies", "critical_path"),
    "code": ("branch", "diff", "commit", "review_comments"),
    "tests": ("cases", "coverage", "failures", "regression_status"),
    "bugs": ("severity", "root_cause", "status", "fix_commit"),
    "risk": ("probability", "impact", "exposure", "mitigation"),
    "release": ("artifact", "environment", "approval", "rollback_plan"),
}

#: 失败、回退与补偿：重试 / 回退 / 补偿 / 人工接管 的区分
FAILURE_POLICY: Dict[str, Dict[str, str]] = {
    "retry": {"when": "网络抖动、模型超时、临时服务不可用",
              "impl": "llm.py 超时与 last_error；失败不静默降级 Mock"},
    "rollback": {"when": "代码不合规、测试失败、评审打回",
                 "impl": "TRANSITIONS 回退态、change.py REDO 闭包、router.py R1/R2/R3、gate.py 驳回"},
    "compensate": {"when": "已创建的分支 / 已部署版本 / 已发送通知需反向操作",
                   "impl": "重置按时间戳归档、保护现有产物、回滚预案文档；自动反向补偿未实现"},
    "human_takeover": {"when": "连续失败、根因不明、涉及资金 / 安全 / 合规",
                       "impl": "router.py 超阈值转人工、人工门 review 暂停等待审批"},
}

#: 可观测性与审计：每个节点应记录的字段（与 eventbus / run_history / llm 标记对应）
AUDIT_FIELDS: Tuple[str, ...] = (
    "agent", "model_version", "inputs_summary", "outputs_summary",
    "tokens", "duration_ms", "cost", "tool_calls", "failure_reason",
    "approver", "approval_comment", "artifact_version", "commit", "timeline",
)


if __name__ == "__main__":
    # 自检：8 态转移表完整性
    print("状态数：", len(STATES), "| 合法转移对数：",
          sum(len(v) for v in TRANSITIONS.values()))
    for st in STATES:
        print(f"  {st:<10} -> {sorted(TRANSITIONS[st])}")
    demo = type("N", (), {"id": "T-999", "status": PENDING})()
    print("pending + ready =", next_state(demo.status, "ready"))
    transition(demo, READY, strict=True)
    print("transition 后：", demo.status)
    try:
        transition(demo, DONE, strict=True)
    except StateError as e:
        print("非法转移被拦截：", e)
