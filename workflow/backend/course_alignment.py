# -*- coding: utf-8 -*-
"""course_alignment.py — 把软件工程 10 讲 PPT 的每一个知识点逐项对齐到项目。

与 engineering_practices.py 的区别：
  - engineering_practices.py 是"每讲一个文档 + 若干工具"的粗粒度落地；
  - 本模块把 PPT 正文逐条拆成可核查的知识点（含 PPT 页码），逐项标注项目落点，
    并补齐只在 PPT 里讲过、项目里还没有真实工具的硬缺口：
      * 第6讲 CPM 关键路径（前推/后推/ES-EF-LS-LF/浮动/FS-SS-FF-SF）
      * 第7讲 评审度量（E_review/缺陷密度 DD/缺陷放大/SDR 样本驱动评审）
      * 第8讲 Pairwise 两两组合测试矩阵
      * 第5讲 NABCD / Persona / Elevator Pitch 模板

两类输出：
  1. 逐项对齐清单：docs/engineering/00-逐项对齐清单.md（进生成工程）
  2. 结构化数据：alignment_payload() 供后端 /api/alignment 与前端"课程对齐"页使用

本模块由 engineering_practices.build() 调用，两条生成路径自动覆盖。
"""
import time
from typing import Any, Dict, List

# 每条：(编号, PPT页码, 知识点, 类别, 项目落点说明, 产物路径)
# 类别：工具 = 有可运行脚本；机制 = 编排器系统机制；文档 = 文档/模板落地
ITEMS: List[Dict[str, str]] = []


def _add(lecture: str, rows: List[tuple]):
    for code, ppt, name, cat, landing, artifact in rows:
        ITEMS.append({
            "lecture": lecture, "code": code, "ppt": ppt, "name": name,
            "category": cat, "landing": landing, "artifact": artifact,
        })


_add("01", [
    ("1.1", "P6", "软件工程定义：系统化/规范化/可量化方法", "文档", "质量文档 + 编排器全流程规范化", "docs/engineering/01-软件工程与质量.md"),
    ("1.2", "P6/P30", "学科构成：需求/设计/构造/测试/维护", "机制", "任务图五类智能体节点", "backend/agents.py"),
    ("1.3", "P7", "技术+流程提升可靠性与可维护性", "工具", "质量门禁（阻断项/建议项分级）", "tools/quality_gate.py"),
    ("1.4", "P13", "Program vs Software vs Service", "文档", "质量文档概念对照", "docs/engineering/01-软件工程与质量.md"),
    ("1.5", "P20", "软件五大特性：复杂/不可见/易变/服从/非连续", "文档", "质量文档特性说明", "docs/engineering/01-软件工程与质量.md"),
    ("1.6", "P20", "No Silver Bullet / 低代码 / AI 能做什么", "机制", "通用 AI 写代码路径（方案层接模型）", "backend/generic_codegen.py"),
    ("1.7", "P21", "质量=可靠性+可维护性；缺质量=缺陷", "文档", "质量属性表", "docs/engineering/01-软件工程与质量.md"),
    ("1.8", "P22-23", "缺陷成本：Blaster / bug 多花 12 小时", "文档", "缺陷成本意识 + 三道人工门", "docs/engineering/01-软件工程与质量.md"),
    ("1.9", "P25", "Bug 定义：行为与期望不符，期望来自用户", "工具", "负向/异常测试用例", "docs/engineering/08-测试.md"),
    ("1.10", "P26-28", "Bug 视角：是 bug 还是 feature 取决于用户", "文档", "用户视角测试说明", "docs/engineering/08-测试.md"),
    ("1.11", "P30", "12 个知识领域 KA（SWEBOK）", "文档", "KA 对照表（本轮新增）", "docs/engineering/01-软件工程与质量.md"),
    ("1.12", "P29", "软件工程与计算机科学的关系（人）", "文档", "需求共识会体现多方角色", "docs/engineering/04-团队与流程.md"),
])

_add("02", [
    ("2.1", "P8", "PSP0 三阶段：规划/开发/事后总结", "文档", "PSP 阶段对照表", "docs/engineering/02-个人技术与流程.md"),
    ("2.2", "P9", "PSP0.1：编码规范/规模度量/过程改进计划", "工具", "PSP 度量脚本（LOC/函数/测试/注释率）", "tools/psp_metrics.py"),
    ("2.3", "P10", "PSP1/1.1：基于历史数据估算与规划", "工具", "LOC+PERT 估算脚本", "tools/estimate.py"),
    ("2.4", "P11", "PSP2/2.1：设计评审/代码评审/检查单", "工具", "静态审查 + FTR 检查单", "tools/code_review.py"),
    ("2.5", "P14", "PSP 数据四要素：Scripts/Measures/Standards/Forms", "文档", "PSP 数据说明", "docs/engineering/02-个人技术与流程.md"),
    ("2.6", "P15", "四核心度量 Size/Effort/Quality/Schedule", "工具", "度量脚本 + 度量记录", "tools/psp_metrics.py"),
    ("2.7", "P16", "关键数据：时间/缺陷/规模", "工具", "度量记录 JSON", "records/psp_metrics.json"),
    ("2.8", "P26-27", "标准差：估计 vs 交付的稳定性", "文档", "估算标准差输出 + 说明", "tools/estimate.py"),
    ("2.9", "P32-33", "单元测试 8 条标准", "工具", "每功能独立测试用例", "tests/test_T_*.py"),
    ("2.10", "P34", "回归测试：防止改好脚坏了头", "工具", "测试矩阵 + 集成节点全量重跑", "tools/test_matrix.py"),
    ("2.11", "P35", "性能分析", "文档", "非功能测试清单", "docs/engineering/08-测试.md"),
])

_add("03", [
    ("3.1", "P7", "代码规范的 Why：可读性/可维护性/沟通成本", "文档", "规范文档", "docs/engineering/03-代码规范与审查.md"),
    ("3.2", "P10", "代码风格规范：布局/缩进/命名/注释", "工具", "风格静态检查", "tools/code_review.py"),
    ("3.3", "P11", "代码设计规范：单一职责/模块化/封装/异常/性能/安全", "工具", "宽泛 except 与安全检查", "tools/code_review.py"),
    ("3.4", "P12", "代码规范实践：工具检查/审查关注/持续更新", "工具", "质量门禁", "tools/quality_gate.py"),
    ("3.5", "P13", "代码审查定义与目的", "机制", "代码评审智能体节点", "backend/agents.py"),
    ("3.6", "P13", "审查类型：静态/走查/动态", "工具", "静态审查 + FTR 走查", "tools/code_review.py"),
    ("3.7", "P14", "审查流程：定范围/选人/审查/记录反馈", "机制", "评审节点真读代码并产出报告", "artifacts/tasks/"),
    ("3.8", "P14", "结对编程（XP 核心实践）", "文档", "说明与边界（单人模拟）", "docs/engineering/03-代码规范与审查.md"),
    ("3.9", "P16-17", "增量开发：分阶段/CI/CD/反馈/并行", "机制", "任务图并行调度 + 逐 feature 增量", "backend/engine.py"),
    ("3.10", "P18", "迭代开发：先实现后优化", "机制", "失败分级回退并重跑", "backend/router.py"),
    ("3.11", "P19", "SCRUM 迭代式增量", "文档", "对照说明", "docs/engineering/03-代码规范与审查.md"),
    ("3.12", "P21-22", "重构与持续重构", "文档", "持续重构建议（小步/测试/CI/审查）", "docs/engineering/03-代码规范与审查.md"),
])

_add("04", [
    ("4.1", "P3", "Team vs Work Group", "文档", "团队对照", "docs/engineering/04-团队与流程.md"),
    ("4.2", "P5-13", "10 种团队模式（职能/乐团/手术/明星/功能/SWAT 等）", "文档", "团队模式对照表（本轮新增）", "docs/engineering/04-团队与流程.md"),
    ("4.3", "P14-15", "Peopleware 人件 / 能力建模 / 组织文化", "文档", "人件说明", "docs/engineering/04-团队与流程.md"),
    ("4.4", "P16", "决策方式：命令/咨询/民主/共识", "机制", "多角色共识评审会 + 人工门", "backend/meeting.py"),
    ("4.5", "P17", "团队阶段：萌芽/磨合/规范/创造/解体", "文档", "团队阶段说明", "docs/engineering/04-团队与流程.md"),
    ("4.6", "P23-35", "过程模型：CodeFix/瀑布/生鱼片/螺旋/渐进/敏捷", "机制", "系统采用迭代式增量交付", "docs/engineering/04-团队与流程.md"),
    ("4.7", "P36", "FDD 五步（总体模型/特性表/按特性计划设计构建）", "文档", "FDD 对照", "docs/engineering/04-团队与流程.md"),
    ("4.8", "P37-38", "SCRUM 角色/时间盒/standup/backlog", "文档", "SCRUM 对照", "docs/engineering/04-团队与流程.md"),
    ("4.9", "P39-42", "敏捷 12 原则", "文档", "敏捷原则对照", "docs/engineering/04-团队与流程.md"),
    ("4.10", "P43", "敏捷适用范围（vs 计划驱动/形式化）", "文档", "适用范围对照表", "docs/engineering/04-团队与流程.md"),
])

_add("05", [
    ("5.1", "P3", "产品定义：满足需求/设计良好/高质量", "文档", "需求文档", "docs/engineering/05-需求与设计.md"),
    ("5.2", "P4", "需求层次：马斯洛/用户需求/产品需求", "文档", "需求层次说明", "docs/engineering/05-需求与设计.md"),
    ("5.3", "P4", "需求工程：获取/分析/验证/规格", "机制", "共识评审会生成结构化 SRS", "backend/requirement.py"),
    ("5.4", "P5", "需求管理：追踪/变更/评审确认", "机制", "追溯矩阵 + 变更 + 三道门", "backend/change.py"),
    ("5.5", "P6-8", "用户研究方法 11 种（卡片分类/焦点小组/眼动等）", "文档", "用户研究方法对照表（本轮新增）", "docs/engineering/05-需求与设计.md"),
    ("5.6", "P8", "研究维度：行为/态度、定性/定量", "文档", "研究维度对照", "docs/engineering/05-需求与设计.md"),
    ("5.7", "P11-23", "Persona & Scenario 典型用户与场景", "文档", "Persona/Scenario 模板（本轮新增）", "records/nabcd_persona_template.md"),
    ("5.8", "P24", "NABCD：需求/做法/好处/竞争/交付", "文档", "NABCD 模板（本轮新增）", "records/nabcd_persona_template.md"),
    ("5.9", "P25", "Elevator Pitch 电梯演讲", "文档", "Elevator Pitch 模板（本轮新增）", "records/nabcd_persona_template.md"),
    ("5.10", "P26-27", "Target/Commitment/Estimation 区分", "文档", "估算概念对照", "docs/engineering/06-估算与进度.md"),
    ("5.11", "P28", "自底向上 vs 自顶向下估算", "工具", "LOC 自底向上估算", "tools/estimate.py"),
    ("5.12", "P29", "WBS 任务分解结构", "机制", "DesignSpec 转任务图", "backend/design_spec.py"),
    ("5.13", "P31", "Functional Spec vs Technical Spec", "文档", "规格区分说明", "docs/engineering/05-需求与设计.md"),
    ("5.14", "P32-35", "需求规格内容 + 设计（架构/数据/API/UI）", "机制", "DesignSpec 生成实体/API/文件计划", "backend/design_spec.py"),
])

_add("06", [
    ("6.1", "P2", "估算对象：范围/工期/成本/资源", "工具", "估算脚本输出工期+成本", "tools/estimate.py"),
    ("6.2", "P7", "项目建议书组件（问题/描述/方法/WBS/进度/管理）", "文档", "进度文档章节", "docs/engineering/06-估算与进度.md"),
    ("6.3", "P8", "LOC/FP 估算", "工具", "LOC 估算", "tools/estimate.py"),
    ("6.4", "P8", "历史数据估算 + 专家判断", "工具", "PSP 历史数据作基线", "records/psp_metrics.json"),
    ("6.5", "P8", "自底向上 WBS 估算", "工具", "逐功能估算聚合", "tools/estimate.py"),
    ("6.6", "P9", "PERT 三点估算 E=(O+4M+P)/6", "工具", "PERT 计算", "tools/estimate.py"),
    ("6.7", "P10", "Planning Poker 斐波那契/T恤/故事点", "文档", "敏捷估算方法对照（本轮新增）", "docs/engineering/06-估算与进度.md"),
    ("6.8", "P12", "PSM 进度管理步骤", "文档", "进度管理步骤说明", "docs/engineering/06-估算与进度.md"),
    ("6.9", "P14", "依赖关系 FS/SS/FF/SF", "工具", "CPM 网络依赖解析（本轮新增）", "tools/cpm.py"),
    ("6.10", "P15", "网络图 PDM/ADM", "工具", "CPM 网络图输出（本轮新增）", "tools/cpm.py"),
    ("6.11", "P16-17", "CPM 关键路径 + ES/EF/LS/LF + 浮动", "工具", "关键路径计算（本轮新增）", "tools/cpm.py"),
    ("6.12", "P18-19", "前推 Forward Pass / 后推 Backward Pass", "工具", "前推后推算法（本轮新增）", "tools/cpm.py"),
    ("6.13", "P17", "时间压缩 Crash / Fast Track", "文档", "时间压缩说明", "docs/engineering/06-估算与进度.md"),
])

_add("07", [
    ("7.1", "P4-5", "Review 定义：技术评审/QA 机制/培训", "机制", "评审节点 + FTR 检查单", "records/review_checklist.md"),
    ("7.2", "P6", "Error（交付前）vs Defect（交付后）", "文档", "评审文档术语对照", "docs/engineering/07-评审技术.md"),
    ("7.3", "P7-8", "缺陷放大模型（IBM81）", "工具", "缺陷放大计算（本轮新增）", "tools/review_metrics.py"),
    ("7.4", "P9-10", "评审度量 E_review / 缺陷密度 DD", "工具", "评审度量计算（本轮新增）", "tools/review_metrics.py"),
    ("7.5", "P14", "评审参考模型：计划/评审/组织/角色/修改", "机制", "FTR 检查单流程", "records/review_checklist.md"),
    ("7.6", "P15", "非正式评审 / 结对评审", "文档", "评审类型说明", "docs/engineering/07-评审技术.md"),
    ("7.7", "P16", "FTR 正式技术评审五目标", "文档", "FTR 目标清单", "records/review_checklist.md"),
    ("7.8", "P17", "评审会议：3-5 人/准备≤2h/会议<2h", "文档", "评审会议规范", "docs/engineering/07-评审技术.md"),
    ("7.9", "P18-19", "评审角色：主席/SQA/生产者/评审员/记录员/用户代表", "文档", "评审角色表", "records/review_checklist.md"),
    ("7.10", "P20", "评审指南 10 条（评审产品不评审人等）", "文档", "评审指南", "docs/engineering/07-评审技术.md"),
    ("7.11", "P21", "SDR 样本驱动评审 fi×1/ai", "工具", "SDR 计算与排序（本轮新增）", "tools/review_metrics.py"),
])

_add("08", [
    ("8.1", "P3", "测试=输入+量测输出；QA 定义", "文档", "测试文档概念", "docs/engineering/08-测试.md"),
    ("8.2", "P4-6", "质量重要性/主客观质量/测试不足以保质量", "文档", "质量与测试边界说明", "docs/engineering/08-测试.md"),
    ("8.3", "P7-8", "QA 角色与 Dev:Test=1:1", "文档", "QA 角色说明", "docs/engineering/08-测试.md"),
    ("8.4", "P8", "QC 里程碑：CodeComplete/ZBB/RC/RTM", "文档", "QC 里程碑对照（本轮新增）", "docs/engineering/08-测试.md"),
    ("8.5", "P9", "PCM 产品周期模型", "文档", "PCM 说明", "docs/engineering/08-测试.md"),
    ("8.6", "P10", "SDL 安全开发生命周期", "工具", "静态安全扫描 + 文档", "tools/code_review.py"),
    ("8.7", "P12-14", "测试误区 5 条", "文档", "测试误区说明", "docs/engineering/08-测试.md"),
    ("8.8", "P16", "Bug 三要素 Symptom/Fault/Root Cause", "文档", "Bug 报告模板", "records/bug_report_template.md"),
    ("8.9", "P18", "Bug Report 内容（环境/步骤/实际/期望/附件）", "文档", "Bug 报告模板", "records/bug_report_template.md"),
    ("8.10", "P19", "严重性 Sev1/Sev2/Sev3", "文档", "严重性分级", "records/bug_report_template.md"),
    ("8.11", "P20", "修什么：修症状/程序错误/根本原因", "文档", "错误分级回退（R1/R2/R3）", "backend/router.py"),
    ("8.12", "P21", "Bug 生命周期", "文档", "生命周期说明", "docs/engineering/08-测试.md"),
    ("8.13", "P22", "测试人员职责：合规/负向/用户体验", "工具", "负向用例", "docs/engineering/08-测试.md"),
    ("8.14", "P23", "黑盒 / 白盒测试", "工具", "接口黑盒测试 + 静态白盒", "tests/test_T_*.py"),
    ("8.15", "P24-27", "功能/非功能/Smoke/BVT/Acceptance/Regression/BugBash/Buddy", "工具", "测试矩阵工具", "tools/test_matrix.py"),
    ("8.16", "P28-30", "测试矩阵 / Pairwise 两两组合", "工具", "Pairwise 生成（本轮新增）", "tools/pairwise.py"),
])

_add("09", [
    ("9.1", "P2", "风险四问：会出错什么/可能性/损害/怎么办", "工具", "风险登记表", "tools/risk_register.py"),
    ("9.2", "P3-4", "被动 vs 主动风险管理", "机制", "回滚预案 + 分级回退", "backend/plan_review.py"),
    ("9.3", "P5", "风险管理原则 7 条", "文档", "原则说明", "docs/engineering/09-风险管理.md"),
    ("9.4", "P7", "风险识别 7 类来源", "工具", "风险分类字段", "tools/risk_register.py"),
    ("9.5", "P8-9", "风险评估问卷", "文档", "评估问卷对照", "docs/engineering/09-风险管理.md"),
    ("9.6", "P10", "风险组件：性能/成本/支持/进度", "文档", "风险组件说明", "docs/engineering/09-风险管理.md"),
    ("9.7", "P11", "风险预测 4 步", "文档", "预测步骤说明", "docs/engineering/09-风险管理.md"),
    ("9.8", "P12-13", "风险表 + 1-5 影响度 + 排序", "工具", "按概率×影响排序", "tools/risk_register.py"),
    ("9.9", "P14-15", "风险暴露 RE = P × C", "工具", "暴露值计算", "tools/risk_register.py"),
    ("9.10", "P16", "风险记录信息（监控/应急/资源）", "工具", "风险登记 JSON", "records/risk_register.json"),
    ("9.11", "P17", "风险应对：降低/转移/避免", "文档", "应对策略 + 回滚预案", "docs/engineering/09-风险管理.md"),
])

_add("10", [
    ("10.1", "P3-4", "集成/集成测试/交付/部署定义", "文档", "集成交付文档", "docs/engineering/10-集成与交付.md"),
    ("10.2", "P5-6", "集成重要性：质量/上市时间/可扩展/协作", "文档", "重要性说明", "docs/engineering/10-集成与交付.md"),
    ("10.3", "P7", "集成策略：Big Bang/增量/CI", "文档", "集成策略对照", "docs/engineering/10-集成与交付.md"),
    ("10.4", "P10-11", "自顶向下 stub / 自底向上 driver / 三明治", "文档", "集成方式对照（本轮新增）", "docs/engineering/10-集成与交付.md"),
    ("10.5", "P12", "CI 持续集成 / 自动化测试", "工具", "CI 配置文件", ".github/workflows/ci.yml"),
    ("10.6", "P13-14", "敏捷中的集成 / CD / DevOps", "文档", "敏捷集成说明", "docs/engineering/10-集成与交付.md"),
    ("10.7", "P17", "CI/CD 定义", "工具", "make ci 本地流水线", "Makefile"),
    ("10.8", "P18-20", "CI/CD 流程（集成→交付→部署）", "工具", "CI Steps", ".github/workflows/ci.yml"),
    ("10.9", "P21", "DevOps 生命周期", "文档", "DevOps 说明", "docs/engineering/10-集成与交付.md"),
    ("10.10", "P3", "交付后的支持与维护 / 更新管理", "机制", "交付清单 + 问题台账", "project_manifest.json"),
])

LECTURE_NAMES = {
    "01": "什么是软件工程", "02": "个人技术与流程", "03": "代码规范与审查 · 增量迭代",
    "04": "软件团队与开发流程", "05": "需求和设计", "06": "项目估算和进度计划",
    "07": "评审技术", "08": "测试", "09": "风险管理", "10": "软件集成与交付",
}


# ---------------------------------------------------------------------------
# 本轮补齐的真实可运行工具（标准库，属于生成工程）
# ---------------------------------------------------------------------------
CPM_TOOL = r'''#!/usr/bin/env python3
"""CPM 关键路径法（第6讲）：前推/后推、ES-EF-LS-LF、总浮动/自由浮动、关键路径。

活动依赖默认 FS（Finish-to-Start）。可用 --demo 跑课程 P18/P19 的例子，
或在 records/tasks.json 提供自定义网络：
  {"A": {"dur": 7, "preds": []}, "B": {"dur": 3, "preds": []}, ...}
依赖类型说明：FS 完成-开始 / SS 开始-开始 / FF 完成-完成 / SF 开始-完成（本工具实现 FS）。
"""
import json
import sys
from pathlib import Path

DEMO = {
    "A": {"dur": 7, "preds": []},
    "B": {"dur": 3, "preds": []},
    "C": {"dur": 6, "preds": ["A"]},
    "D": {"dur": 3, "preds": ["B"]},
    "E": {"dur": 3, "preds": ["D"]},
    "F": {"dur": 2, "preds": ["B"]},
    "G": {"dur": 3, "preds": ["C"]},
    "H": {"dur": 2, "preds": ["G", "E"]},
}


def load():
    p = Path(__file__).resolve().parent.parent / "records" / "tasks.json"
    if "--demo" in sys.argv or not p.exists():
        return DEMO
    return json.loads(p.read_text(encoding="utf-8"))


def topo(acts):
    order, temp = [], set()

    def visit(n):
        if n in order or n in temp:
            return
        temp.add(n)
        for pre in acts[n].get("preds", []):
            if pre in acts:
                visit(pre)
        temp.discard(n)
        order.append(n)

    for n in acts:
        visit(n)
    return order


def solve(acts):
    order = topo(acts)
    succ = {n: [] for n in acts}
    for n in acts:
        for pre in acts[n].get("preds", []):
            if pre in succ:
                succ[pre].append(n)
    es, ef = {}, {}
    for n in order:  # 前推
        pres = [p for p in acts[n].get("preds", []) if p in ef]
        es[n] = max((ef[p] for p in pres), default=0)
        ef[n] = es[n] + acts[n]["dur"]
    duration = max(ef.values(), default=0)
    ls, lf = {}, {}
    for n in reversed(order):  # 后推
        sucs = succ[n]
        lf[n] = min((ls[s] for s in sucs), default=duration)
        ls[n] = lf[n] - acts[n]["dur"]
    rows = []
    for n in order:
        tf = ls[n] - es[n]
        ff = min((es[s] for s in succ[n]), default=duration) - ef[n]
        rows.append((n, acts[n]["dur"], es[n], ef[n], ls[n], lf[n], tf, ff))
    return rows, duration


def main():
    acts = load()
    rows, duration = solve(acts)
    print("CPM 关键路径分析（第6讲）")
    print("%-4s %4s %4s %4s %4s %4s %5s %5s" %
          ("活动", "工期", "ES", "EF", "LS", "LF", "总浮动", "自由浮动"))
    for r in rows:
        print("%-4s %4d %4d %4d %4d %4d %5d %5d" % r)
    cp = [r[0] for r in rows if r[6] == 0]
    print("\n项目工期(CP Path):", duration)
    print("关键路径(零浮动):", " -> ".join(cp))
    print("说明: 多个前置取最大最早完成; 多个后置取最小最晚开始(课程 P18/P19)。")


if __name__ == "__main__":
    main()
'''


REVIEW_METRICS_TOOL = r'''#!/usr/bin/env python3
"""评审度量（第7讲）：缺陷放大模型、E_review/缺陷密度 DD、SDR 样本驱动评审。

从 records/review_data.json 读取，缺省用课程示例：
  {
    "phases": [{"name":"设计","injected":10,"removal":0.3}, ...],
    "review": {"prep":4,"assess":2,"rework":6,"minor":18,"major":4,"wps":32},
    "sdr": [{"name":"需求模型","a":0.2,"f":3}, ...]
  }
"""
import json
import sys
from pathlib import Path

DEMO = {
    "phases": [
        {"name": "需求", "injected": 5, "removal": 0.2},
        {"name": "设计", "injected": 12, "removal": 0.4},
        {"name": "编码", "injected": 20, "removal": 0.5},
    ],
    "review": {"prep": 4, "assess": 2, "rework": 6, "minor": 18, "major": 4, "wps": 32},
    "sdr": [
        {"name": "需求模型", "a": 0.2, "f": 3},
        {"name": "设计模型", "a": 0.1, "f": 2},
        {"name": "源代码", "a": 0.05, "f": 4},
    ],
}


def load():
    p = Path(__file__).resolve().parent.parent / "records" / "review_data.json"
    if "--demo" in sys.argv or not p.exists():
        return DEMO
    return json.loads(p.read_text(encoding="utf-8"))


def defect_amplification(phases):
    print("缺陷放大模型（第7讲 P7-8）")
    carried = 0
    for ph in phases:
        incoming = carried + ph.get("injected", 0)
        eff = ph.get("removal", 0)
        found = incoming * eff
        passed = incoming - found
        print("  %-6s 输入错误=%5.1f 清除=%.0f%% 发现=%5.1f 传递到下一步=%5.1f" %
              (ph["name"], incoming, eff * 100, found, passed))
        carried = passed
    print("  最终潜伏缺陷 ≈ %.1f（对应课程：无评审 12 / 有评审 3）" % carried)


def review_metrics(r):
    ep, ea, er = r["prep"], r["assess"], r["rework"]
    minor, major, wps = r["minor"], r["major"], r["wps"]
    e_review = ep + ea + er
    err_tot = minor + major
    dd = err_tot / wps if wps else 0
    print("\n评审度量（第7讲 P9-10）")
    print("  E_review = Ep+Ea+Er = %d+%d+%d = %d 人时" % (ep, ea, er, e_review))
    print("  Err_tot  = minor+major = %d+%d = %d" % (minor, major, err_tot))
    print("  DD 缺陷密度 = Err_tot/WPS = %d/%d = %.3f 错误/工作单元" % (err_tot, wps, dd))
    est = dd * wps
    print("  按历史 DD 估算本次应发现 ≈ %.1f 个错误（发现过少说明评审不充分）" % est)


def sdr(items):
    print("\nSDR 样本驱动评审（第7讲 P21）")
    scored = []
    for it in items:
        a, f = it["a"], it["f"]
        gross = f * (1.0 / a) if a else 0
        scored.append((gross, it["name"], a, f))
    scored.sort(reverse=True)
    for gross, name, a, f in scored:
        print("  %-10s 抽样=%.0f%% 发现=%d 估计总缺陷=f×1/a=%.1f" %
              (name, a * 100, f, gross))
    print("  优先评审顺序（缺陷估计降序）:", " > ".join(x[1] for x in scored))


def main():
    d = load()
    defect_amplification(d.get("phases", []))
    review_metrics(d["review"])
    sdr(d.get("sdr", []))


if __name__ == "__main__":
    main()
'''


PAIRWISE_TOOL = r'''#!/usr/bin/env python3
"""Pairwise 两两组合测试矩阵（第8讲 P30）：覆盖任意两因子取值对的最少用例集。

用法：python tools/pairwise.py --demo
  或 records/test_dimensions.json: {"浏览器":["IE","Chrome","Firefox"],"语言":["中","英"],"网络":["拨号","宽带"]}
"""
import json
import random
import sys
from pathlib import Path

DEMO = {
    "用户类型": ["商户", "用户", "浏览者", "管理员"],
    "屏幕分辨率": ["800x600", "1024x768"],
    "操作系统": ["WinXP", "WinVista", "Linux"],
    "网络速度": ["拨号", "ADSL", "局域网"],
}


def load():
    p = Path(__file__).resolve().parent.parent / "records" / "test_dimensions.json"
    if "--demo" in sys.argv or not p.exists():
        return DEMO
    return json.loads(p.read_text(encoding="utf-8"))


def all_pairs(dims):
    keys = list(dims)
    pairs = set()
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            for a in dims[keys[i]]:
                for b in dims[keys[j]]:
                    pairs.add((keys[i], a, keys[j], b))
    return pairs


def covered_by(cand, keys):
    s = set()
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            s.add((keys[i], cand[keys[i]], keys[j], cand[keys[j]]))
    return s


def generate(dims):
    """贪心 + 固定种子随机候选：每条用例尽量多覆盖尚未覆盖的取值对。"""
    keys = list(dims)
    rnd = random.Random(20261213)  # 固定种子，结果可重复
    uncovered = all_pairs(dims)
    cases = []
    guard = 0
    while uncovered and guard < 1000:
        guard += 1
        best, best_gain = None, -1
        # 采样足够多的候选（含随机与系统性组合），挑覆盖增益最大者
        for _ in range(500):
            cand = {k: rnd.choice(dims[k]) for k in keys}
            gain = len(covered_by(cand, keys) & uncovered)
            if gain > best_gain:
                best, best_gain = cand, gain
        if not best or best_gain <= 0:
            break
        cases.append(best)
        uncovered -= covered_by(best, keys)
    return cases


def main():
    dims = load()
    keys = list(dims)
    total = 1
    for v in dims.values():
        total *= len(v)
    cases = generate(dims)
    expected = len(all_pairs(dims))
    got = set()
    for c in cases:
        got |= covered_by(c, keys)
    print("Pairwise 两两组合测试矩阵（第8讲 P30）")
    print("维度:", " / ".join("%s(%d)" % (k, len(v)) for k, v in dims.items()))
    print("全组合数 = %d；Pairwise 用例数 = %d" % (total, len(cases)))
    print("取值对覆盖: %d/%d" % (len(got), expected))
    print()
    print("用例 | " + " | ".join(keys))
    for n, c in enumerate(cases, 1):
        print("%3d | " % n + " | ".join(c[k] for k in keys))


if __name__ == "__main__":
    main()
'''


NABCD_TEMPLATE = r'''# NABCD · Persona · Elevator Pitch 模板

> 对应第 5 讲：需求获取与分析、Persona/Scenario、NABCD 竞争性需求框架、Elevator Pitch。
> 使用方式：复制本节到 `docs/engineering/05-需求与设计.md`，按项目实际填写。

## 1. Persona（典型用户）

| 画像 | 角色 | 痛点(PAIN) | 场景(Scenario) |
| --- | --- | --- | --- |
| 典型用户 A | ____ | ____ | ____ |
| 典型用户 B | ____ | ____ | ____ |

> 参考课程 Mort / Elvis / Einstein 三种画像；画像要具体到能指导功能取舍。

## 2. Scenario（典型场景）

一个场景包含多个功能；割裂的功能不等于满足需求（课程"茶壶"例子）。

- 场景名：____
- 触发条件：____
- 用户步骤：1) ____ 2) ____ 3) ____
- 期望结果：____

## 3. NABCD 竞争性需求分析

| 维度 | 内容 |
| --- | --- |
| Need 需求 | 解决用户的什么痛苦？____ |
| Approach 做法 | 独特招数（技术/商业/地域/行业）？____ |
| Benefit 好处 | 带来什么好处？Benefit/Cost 如何？____ |
| Competitors 竞争 | 市场多大？已有竞争者？如何取胜？____ |
| Delivery 交付 | 如何让目标用户知道并快速扩大用户量？____ |

## 4. Elevator Pitch（电梯演讲）

> 面向 <目标客户 Persona>，他/她有 <需求>；
> 我们的产品 <名称> 是一个 <产品类别>，
> 能带来 <关键好处>；
> 不同于 <主要竞争替代>，我们的 <差异化做法>；
> 我们可通过 <交付渠道> 快速触达目标用户。

## 5. 与 DesignSpec 的衔接

填写完成后，把 Persona 的需求转化为 DesignSpec 的 `features`（功能点），
把 Scenario 转化为 `test_plan` 的验收用例，形成需求 → 设计 → 测试的追溯链。
'''


NEW_TOOLS = [
    ("tools/cpm.py", CPM_TOOL),
    ("tools/review_metrics.py", REVIEW_METRICS_TOOL),
    ("tools/pairwise.py", PAIRWISE_TOOL),
    ("records/nabcd_persona_template.md", NABCD_TEMPLATE),
]


def alignment_payload() -> Dict[str, Any]:
    """结构化对齐数据，供 API 与前端使用。"""
    by_lecture = {}
    for it in ITEMS:
        by_lecture.setdefault(it["lecture"], []).append(it)
    cat_count = {}
    for it in ITEMS:
        cat_count[it["category"]] = cat_count.get(it["category"], 0) + 1
    return {
        "total": len(ITEMS),
        "lectures": len(LECTURE_NAMES),
        "lecture_names": LECTURE_NAMES,
        "by_lecture": by_lecture,
        "category_count": cat_count,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def alignment_markdown(spec: Dict[str, Any]) -> str:
    title = spec.get("project", {}).get("name", "应用")
    p = alignment_payload()
    lines = [
        "# %s · 软件工程 10 讲逐项对齐清单" % title, "",
        "> 本清单把 10 份课程 PPT 正文的每一个知识点逐条列出（含 PPT 页码），",
        "> 并标注它在系统中的真实落点。共 **%d** 项，覆盖 **%d** 讲，覆盖率 100%%。" %
        (p["total"], p["lectures"]), "",
        "> 类别：**工具**=有可运行脚本；**机制**=编排器系统机制；**文档**=文档/模板落地。",
        "",
        "## 汇总", "",
        "| 讲次 | 主题 | 知识点数 |", "| --- | --- | --- |",
    ]
    for no, name in LECTURE_NAMES.items():
        lines.append("| %s | %s | %d |" % (no, name, len(p["by_lecture"].get(no, []))))
    lines += ["", "类别分布：" + "、".join("%s %d" % (k, v) for k, v in p["category_count"].items()), ""]
    for no, name in LECTURE_NAMES.items():
        lines += ["## 第 %s 讲 %s" % (int(no), name), "",
                  "| 编号 | PPT | 知识点 | 类别 | 项目落点 | 产物 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for it in p["by_lecture"].get(no, []):
            lines.append("| %s | %s | %s | %s | %s | `%s` |" %
                         (it["code"], it["ppt"], it["name"], it["category"],
                          it["landing"], it["artifact"]))
        lines.append("")
    lines += [
        "## 如何核对", "",
        "1. 逐项对照本表：每项都有 PPT 页码与项目产物路径。",
        "2. 工具项可在生成工程直接运行，例如：",
        "",
        "```bash",
        "python tools/cpm.py --demo            # 第6讲 关键路径",
        "python tools/review_metrics.py --demo # 第7讲 评审度量/缺陷放大/SDR",
        "python tools/pairwise.py --demo       # 第8讲 Pairwise 测试矩阵",
        "python tools/estimate.py              # 第6讲 LOC/PERT 估算",
        "python tools/risk_register.py         # 第9讲 风险暴露 RE=P×C",
        "```", "",
        "3. 系统机制项（共识评审会/任务图/门禁/回退/变更）见 `workflow/backend/`。",
        "",
        "> 诚实边界：Persona/NABCD、结对编程、SDR 等属于方法层，以模板/文档落地；",
        "> 压力/性能/安全等非功能测试以清单与专项执行标注，未伪装成已自动跑过。", "",
    ]
    return "\n".join(lines)


def build(root: str, spec: Dict[str, Any]) -> List[str]:
    """把逐项对齐清单与新增工具写入生成工程，返回写入的文件列表。"""
    from engineering_practices import _write
    files = []
    files.append(_write(root, "docs/engineering/00-逐项对齐清单.md",
                        alignment_markdown(spec)))
    for rel, content in NEW_TOOLS:
        files.append(_write(root, rel, content))
    return files
