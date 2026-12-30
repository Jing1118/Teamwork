"""demo_graph.py — 内置 18 任务 WBS 默认演示项目（角色 A 交付物）

数据来源：《多智能体开发编排器设计方案》3.3 WBS 实例表（5 阶段 18 任务），
字段完全按共享契约 3.1 填写，是 F 的 demo.json 的权威版本。

约定：
  · 依赖只写直接前置，跨阶段的依赖也照实写（如 T-006 依赖 T-004、T-005）；
  · priority 统一用 P0/P1/P2（后端权威值），若前端要 high/medium/low，
    由 view.py 的 priority_label 映射，不要改后端枚举；
  · 内置图只作为默认演示项目，/api/run 支持传入自定义工作项重新分解。
"""
from __future__ import annotations

from typing import Any, Dict, List

from graph import TaskGraph, build_graph

PHASE_1 = "阶段一 需求与设计确认"
PHASE_2 = "阶段二 架构与骨架"
PHASE_3 = "阶段三 核心编码"
PHASE_4 = "阶段四 测试验收"
PHASE_5 = "阶段五 交付归档"

#: 18 任务定义（顺序即展示顺序）
DEMO_TASKS: List[Dict[str, Any]] = [
    # ---------------- 阶段一 ----------------
    {
        "id": "T-001", "name": "解析设计规格文档，抽取工作项清单",
        "type": "architect", "phase": PHASE_1, "deps": [],
        "assignee_type": "architect", "priority": "P0",
        "artifact": "工作项清单 workitems.json",
        "dod": "覆盖设计规格全部条目，无遗漏、无臆造",
        "description": "读取设计规格，产出结构化工作项清单（WorkItem），作为 WBS 分解的唯一输入。",
    },
    {
        "id": "T-002", "name": "复核需求规格与验收标准可测性",
        "type": "review", "phase": PHASE_1, "deps": ["T-001"],
        "assignee_type": "review", "priority": "P0",
        "artifact": "评审确认记录",
        "dod": "每条验收标准可测（有明确判据），结论 pass",
        "description": "逐条复核验收标准是否可测，不可测的条目打回。",
    },
    # ---------------- 阶段二 ----------------
    {
        "id": "T-003", "name": "系统架构与技术选型说明",
        "type": "architect", "phase": PHASE_2, "deps": ["T-001"],
        "assignee_type": "architect", "priority": "P0",
        "artifact": "架构说明文档",
        "dod": "模块划分明确，技术栈与依赖版本确定",
        "description": "确定四层架构落地方式与前后端技术栈。",
    },
    {
        "id": "T-004", "name": "项目骨架与模块目录搭建",
        "type": "coding", "phase": PHASE_2, "deps": ["T-003"],
        "assignee_type": "coding", "priority": "P0",
        "artifact": "可运行的空项目骨架",
        "dod": "backend/frontend 目录就位，服务能启动",
        "description": "建立统一工程目录，确定 main.py 入口与装配方式。",
    },
    {
        "id": "T-005", "name": "数据模型与 trace.json 结构定义",
        "type": "coding", "phase": PHASE_2, "deps": ["T-003"],
        "assignee_type": "coding", "priority": "P0",
        "artifact": "数据模型定义 + 序列化实现",
        "dod": "TaskGraph 可 to_dict/from_dict，trace 可序列化",
        "description": "对齐 TaskNode / TaskGraph / Event 三个数据结构。",
    },
    # ---------------- 阶段三 ----------------
    {
        "id": "T-006", "name": "LLM 抽象层（Mock / OpenAI 双模式）",
        "type": "coding", "phase": PHASE_3, "deps": ["T-004", "T-005"],
        "assignee_type": "coding", "priority": "P0",
        "artifact": "llm.py",
        "dod": "MockLLM 与真实模型可切换，异常自动回退",
        "description": "统一的 generate / generate_structured 接口。",
    },
    {
        "id": "T-007", "name": "Agent 基类与六类职能 Agent 实现",
        "type": "coding", "phase": PHASE_3, "deps": ["T-004"],
        "assignee_type": "coding", "priority": "P0",
        "artifact": "agents.py",
        "dod": "六类 Agent 可实例化、可认领、可执行",
        "description": "architect / coding / review / test / doc / integrate 六类智能体。",
    },
    {
        "id": "T-008", "name": "对抗辩论与仲裁子流程",
        "type": "coding", "phase": PHASE_3, "deps": ["T-007"],
        "assignee_type": "coding", "priority": "P0",
        "artifact": "debate 子流程模块",
        "dod": "收敛判据生效（置信度 0.7 / 最多 3 轮）",
        "description": "多方案对抗辩论 + 仲裁收敛。",
    },
    {
        "id": "T-009", "name": "盲投聚合与三方评价门禁",
        "type": "coding", "phase": PHASE_3, "deps": ["T-007"],
        "assignee_type": "coding", "priority": "P0",
        "artifact": "门禁规则模块",
        "dod": "门禁 fail 能触发回退，pass 才放行",
        "description": "盲投聚合打分 + 三方评价门禁裁决。",
    },
    {
        "id": "T-010", "name": "编排层：阶段流转与回退回路",
        "type": "coding", "phase": PHASE_3, "deps": ["T-006", "T-008", "T-009"],
        "assignee_type": "coding", "priority": "P0",
        "artifact": "engine.py",
        "dod": "六阶段全链路跑通，含失败回退与重试",
        "description": "调度循环：处理变更→重算就绪→派发→收敛判定。",
    },
    {
        "id": "T-011", "name": "核心模块代码评审",
        "type": "review", "phase": PHASE_3, "deps": ["T-010"],
        "assignee_type": "review", "priority": "P1",
        "artifact": "评审意见清单",
        "dod": "意见条目化、可关闭",
        "description": "对编排层与 Agent 层做一次完整评审。",
    },
    {
        "id": "T-012", "name": "按评审意见修复",
        "type": "coding", "phase": PHASE_3, "deps": ["T-011"],
        "assignee_type": "coding", "priority": "P1",
        "artifact": "修复记录",
        "dod": "评审意见全部闭环",
        "description": "逐条修复并回评。",
    },
    # ---------------- 阶段四 ----------------
    {
        "id": "T-013", "name": "单元测试与流水线集成测试",
        "type": "test", "phase": PHASE_4, "deps": ["T-012"],
        "assignee_type": "test", "priority": "P1",
        "artifact": "测试报告",
        "dod": "用例全部通过，覆盖率达标",
        "description": "单测 + 端到端集成测试。",
    },
    {
        "id": "T-014", "name": "缺陷修复回归",
        "type": "coding", "phase": PHASE_4, "deps": ["T-013"],
        "assignee_type": "coding", "priority": "P1",
        "artifact": "缺陷清单（清零）",
        "dod": "遗留缺陷为 0",
        "description": "修复测试暴露的缺陷并回归。",
    },
    {
        "id": "T-015", "name": "评估指标验证：可测率 / 覆盖率 / reward",
        "type": "test", "phase": PHASE_4, "deps": ["T-014"],
        "assignee_type": "test", "priority": "P1",
        "artifact": "指标报告",
        "dod": "可测率与覆盖率均达标",
        "description": "跑指标脚本，输出对比报告。",
    },
    # ---------------- 阶段五 ----------------
    {
        "id": "T-016", "name": "用户手册与部署说明",
        "type": "doc", "phase": PHASE_5, "deps": ["T-014"],
        "assignee_type": "doc", "priority": "P2",
        "artifact": "用户手册 + 部署说明",
        "dod": "按手册可完成部署与演示",
        "description": "交付文档：安装、启动、演示步骤。",
    },
    {
        "id": "T-017", "name": "trace 轨迹数据样例导出",
        "type": "doc", "phase": PHASE_5, "deps": ["T-015"],
        "assignee_type": "doc", "priority": "P2",
        "artifact": "trace 样例文件",
        "dod": "样例可复盘一次完整调度过程",
        "description": "导出 events.jsonl 并整理说明。",
    },
    {
        "id": "T-018", "name": "交付验收评审",
        "type": "review", "phase": PHASE_5, "deps": ["T-016", "T-017"],
        "assignee_type": "review", "priority": "P2",
        "artifact": "验收结论",
        "dod": "结论为通过（或列出打回项）",
        "description": "整体验收：功能、演示、文档三部分。",
    },
]

#: 计划中的阶段顺序（插入的新阶段追加在末尾）
DEMO_PHASES: List[str] = [PHASE_1, PHASE_2, PHASE_3, PHASE_4, PHASE_5]


def build_demo_graph(version: int = 1) -> TaskGraph:
    """构造内置 18 任务演示图（每轮调用返回全新实例，互不污染）。"""
    return build_graph(DEMO_TASKS, version=version)


def build_graph_from_workitems(workitems: List[Dict[str, Any]],
                               *, version: int = 1) -> TaskGraph:
    """由外部工作项清单建图（/api/run 传自定义输入时使用）。

    工作项最少需要 id + name，其余缺省：
      type 默认 coding、priority 默认 P1、phase 默认「阶段一 自定义工作项」。
    """
    normalized: List[Dict[str, Any]] = []
    for i, item in enumerate(workitems, start=1):
        row = dict(item)
        row.setdefault("id", f"T-{i:03d}")
        row.setdefault("name", f"工作项 {i}")
        row.setdefault("type", "coding")
        row.setdefault("priority", "P1")
        row.setdefault("phase", "阶段一 自定义工作项")
        row.setdefault("deps", [])
        normalized.append(row)
    return build_graph(normalized, version=version)


if __name__ == "__main__":
    g = build_demo_graph()
    print(g.table())
    print("\n阶段：")
    for p in g.phase_groups():
        print(f"  {p['phase_id']} {p['name']}: {p['total']} 个任务")
    print("\n初始就绪集：", [n.id for n in g.ready_set()])
    print("校验问题：", g.validate() or "无")
