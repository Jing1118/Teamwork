"""selftest.py — 编排器核心模块统一自测（v12 新增）

覆盖编排器核心模块（统一自测入口）：
state / graph / router / gate / engine / design_spec / generic_spec /
artifacts / eventbus / test_runner / run_history。

统一入口：
    python selftest.py            # 跑全部，打印 PASS/FAIL 汇总
退出码 0 = 全通过，1 = 有失败。

设计约束：不调用外部模型、不写全局产物目录（artifacts 用临时目录），
因此可在任意环境离线复现。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from types import SimpleNamespace
from typing import Any, List

import state
from graph import TaskGraph
import router
import gate
from engine import Scheduler, StubAgentPool
import design_spec
import generic_spec
from artifacts import ArtifactStore
from eventbus import EventBus
import test_runner
import run_history


# ---------------------------------------------------------------------------
# 轻量测试运行器
# ---------------------------------------------------------------------------
class Runner:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.failures: List[str] = []

    def check(self, name: str, cond: bool, detail: str = "") -> None:
        if cond:
            self.passed += 1
        else:
            self.failed += 1
            self.failures.append("%s%s" % (name, (" — %s" % detail) if detail else ""))

    def section(self, title: str) -> None:
        print("\n=== %s ===" % title)


R = Runner()


def _tmpdir() -> str:
    return tempfile.mkdtemp(prefix="wf_selftest_")


def _make_graph(nodes_spec):
    """nodes_spec: [(id, name, type, deps, meta), ...]"""
    nodes = []
    for (tid, name, ttype, deps, meta) in nodes_spec:
        nodes.append({"id": tid, "name": name, "type": ttype, "deps": deps,
                      "assignee_type": ttype, "priority": "P1",
                      "artifact": name, "dod": "ok", "meta": meta or {}})
    return TaskGraph.from_dict({"version": "1", "nodes": nodes})


# ---------------------------------------------------------------------------
# state
# ---------------------------------------------------------------------------
def test_state() -> None:
    R.section("state 状态机")
    R.check("8 态齐全", len(state.STATES) == 8)
    R.check("终态 done/cancelled",
            state.is_terminal(state.DONE) and state.is_terminal(state.CANCELLED))
    R.check("非终态 running", not state.is_terminal(state.RUNNING))
    R.check("next_state pending+ready", state.next_state(state.PENDING, "ready") == state.READY)
    R.check("next_state 无此转移", state.next_state(state.PENDING, "claim") is None)
    R.check("合法转移 running->done", state.can_transition(state.RUNNING, state.DONE))
    R.check("非法转移 pending->done", not state.can_transition(state.PENDING, state.DONE))
    node = SimpleNamespace(id="T-1", status=state.PENDING)
    R.check("transition strict 非法抛错", _raises(lambda: state.transition(node, state.DONE, strict=True)))
    R.check("priority_rank P0=0", state.priority_rank("P0") == 0)
    R.check("priority_rank 未知按 P1", state.priority_rank(None) == 1)
    counter = state.status_counter([SimpleNamespace(status=state.DONE)])
    R.check("status_counter 8 态全覆盖", len(counter) == 8 and counter[state.DONE] == 1)


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except Exception:
        return True


# ---------------------------------------------------------------------------
# graph
# ---------------------------------------------------------------------------
def test_graph() -> None:
    R.section("graph 任务图")
    g = _make_graph([("T-1", "A", "coding", [], {}),
                     ("T-2", "B", "coding", ["T-1"], {}),
                     ("T-3", "C", "coding", ["T-2"], {})])
    R.check("初始仅 T-1 就绪",
            g.is_ready("T-1") and not g.is_ready("T-2") and not g.is_ready("T-3"))
    R.check("进度 total=3", g.progress()["total"] == 3)
    g.get_node("T-1").status = state.DONE
    R.check("T-1 done 后 T-2 就绪", g.is_ready("T-2"))
    R.check("下游闭包 T-1 含 T-2/T-3",
            set(g.downstream_closure("T-1")) == {"T-2", "T-3"})
    R.check("上游闭包 T-3 含 T-1/T-2",
            set(g.upstream_closure("T-3")) == {"T-1", "T-2"})
    # 环检测：from_dict 不自动抛错，但 has_cycle / assert_valid 能检出
    gc = _make_graph([("T-1", "A", "coding", ["T-2"], {}),
                      ("T-2", "B", "coding", ["T-1"], {})])
    R.check("环图 has_cycle 检出环", gc.has_cycle())
    R.check("环图 assert_valid 抛错", _raises(lambda: gc.assert_valid()))
    # 序列化往返
    d = g.to_dict()
    g2 = TaskGraph.from_dict(d)
    R.check("to_dict/from_dict 往返节点数一致",
            len(g2.nodes) == len(g.nodes))
    R.check("往返后 T-1 仍是 done", g2.get_node("T-1").status == state.DONE)
    # 就绪集：无依赖节点都就绪（优先级排序由 Scheduler 派发时做）
    gp = _make_graph([("T-1", "A", "coding", [], {}),
                      ("T-2", "B", "coding", [], {})])
    ready = gp.ready_set()
    R.check("就绪集含全部无依赖节点", len(ready) == 2)


# ---------------------------------------------------------------------------
# router
# ---------------------------------------------------------------------------
def _stub_sched(graph):
    return SimpleNamespace(graph=graph, bus=SimpleNamespace(
        publish=lambda *a, **k: None))


def test_router() -> None:
    R.section("router 错误分级回退")
    # design(T-001) -> code(T-002) -> test(T-003)
    g = _make_graph([
        ("T-001", "设计", "design", [], {}),
        ("T-002", "编码", "coding", ["T-001"], {}),
        ("T-003", "测试", "test", ["T-002"], {}),
    ])
    g.get_node("T-001").status = state.DONE
    g.get_node("T-002").status = state.DONE
    test_node = g.get_node("T-003")
    test_node.status = state.RUNNING
    test_node.meta = {"test_result": {
        "ok": False, "hint": "E1", "log_path": "",
        "failures": [{"test": "test_create", "node": "T-002",
                      "trace": "File \"tests/test_T_002.py\" AssertionError"}]}}
    sched = _stub_sched(g)
    ok = router.route_failure(sched, test_node)
    R.check("E1 路由返回 True", ok)
    R.check("目标节点 T-002 被 redo 置 pending",
            g.get_node("T-002").status == state.PENDING)
    R.check("目标 repair_count+1",
            (g.get_node("T-002").meta or {}).get("repair_count") == 1)
    R.check("测试节点标记 routed", test_node.meta.get("routed") is True)

    # 无法定位 → AI 熔断诊断（不等待人工）
    g2 = _make_graph([
        ("T-001", "编码", "coding", [], {}),
        ("T-002", "测试", "test", ["T-001"], {}),
    ])
    g2.get_node("T-001").status = state.DONE
    tn = g2.get_node("T-002")
    tn.status = state.RUNNING
    tn.meta = {"test_result": {"ok": False, "hint": "E4", "log_path": "",
                               "failures": [{"test": "x", "node": "", "trace": ""}]}}
    router.route_failure(_stub_sched(g2), tn)
    R.check("无法定位 AI 熔断诊断", tn.meta.get("gate") == "ai" and tn.status == state.REVIEW)


# ---------------------------------------------------------------------------
# gate
# ---------------------------------------------------------------------------
def test_gate() -> None:
    R.section("gate 人工门禁")
    g = _make_graph([
        ("T-1", "编码", "coding", [], {}),
        ("T-2", "交付验收", "gate", ["T-1"], {"gate": "human", "gate_role": "老师"}),
    ])
    R.check("is_gate 识别", gate.is_gate(g.get_node("T-2")))
    R.check("非门不识别", not gate.is_gate(g.get_node("T-1")))
    g.get_node("T-1").status = state.DONE
    changed = gate.check_gates(g)
    R.check("就绪门置 review", g.get_node("T-2").status == state.REVIEW and len(changed) == 1)
    R.check("pending_gates 含 T-2", any(n.id == "T-2" for n in gate.pending_gates(g)))
    res = gate.decide(g, "T-2", "approve", by="老师")
    R.check("approve 后 done", res.get("status") == state.DONE and g.get_node("T-2").status == state.DONE)
    # 驳回无 target → 保持 review
    g2 = _make_graph([("G", "门", "gate", [], {"gate": "human"})])
    g2.get_node("G").status = state.REVIEW
    res2 = gate.decide(g2, "G", "reject", comment="需修改")
    R.check("reject 无 target 保持 review", res2.get("status") == state.REVIEW)


# ---------------------------------------------------------------------------
# engine 调度收敛
# ---------------------------------------------------------------------------
def test_engine() -> None:
    R.section("engine 调度收敛")
    g = _make_graph([
        ("T-1", "A", "coding", [], {}),
        ("T-2", "B", "coding", ["T-1"], {}),
        ("T-3", "C", "coding", ["T-2"], {}),
    ])
    trace = os.path.join(_tmpdir(), "ev.jsonl")
    bus = EventBus(trace_path=trace)
    sched = Scheduler(graph=g, pool=StubAgentPool(), bus=bus,
                      max_parallel=2, verbose=False)
    sched.run(max_rounds=30)
    R.check("调度收敛", sched.converged())
    R.check("全部节点 done",
            all(n.status == state.DONE for n in g.nodes.values()))
    R.check("事件流有记录", os.path.isfile(trace) and os.path.getsize(trace) > 0)


# ---------------------------------------------------------------------------
# design_spec
# ---------------------------------------------------------------------------
def test_design_spec() -> None:
    R.section("design_spec 规则规格生成")
    points = [{"id": "FR-1", "name": "记笔记", "desc": "记录每天的笔记"},
              {"id": "FR-2", "name": "分类管理", "desc": "给笔记分类"}]
    spec = design_spec.build_spec("个人小助手", points)
    R.check("生成 spec 非空", isinstance(spec, dict) and spec.get("project"))
    fkeys = spec.get("feature_keys") or []
    R.check("识别 notes 功能", "notes" in fkeys)
    tasks = design_spec.workitems_from_spec(spec)
    R.check("生成任务清单 >10 项", len(tasks) > 10)
    R.check("任务清单含人工审核门",
            any((t.get("meta") or {}).get("gate") == "human" for t in tasks))
    deferred = design_spec.deferred_features(
        [{"name": "在线支付", "desc": "付款"}, {"name": "用户注册", "desc": "注册"}])
    keys = [d["key"] for d in deferred]
    R.check("deferred 识别 payment/login", "payment" in keys and "login" in keys)


# ---------------------------------------------------------------------------
# generic_spec 纯函数
# ---------------------------------------------------------------------------
def test_generic_spec() -> None:
    R.section("generic_spec 通用规格（纯函数）")
    text = "```json\n{\"features\":[{\"slug\":\"item\",\"name\":\"项目\",\"fields\":[{\"name\":\"标题\",\"type\":\"text\"}]}]}\n```"
    parsed = generic_spec._extract_json(text)
    R.check("_extract_json 从代码块提取", parsed is not None and "features" in parsed)
    R.check("_snake 驼峰转下划线",
            generic_spec._snake("My Feature", "x") == "my_feature")
    R.check("_snake 空走 fallback", generic_spec._snake("", "fb") == "fb")
    valid = {
        "project": {"name": "测试"},
        "features": [{"slug": "item", "name": "项目",
                      "fields": [{"name": "标题", "type": "text"},
                                 {"name": "数量", "type": "int"}],
                      "actions": ["create", "delete"]}],
    }
    norm = generic_spec._normalize(valid)
    R.check("_normalize 合法输入返回非空", norm is not None and len(norm.get("feature_keys", [])) == 1)
    R.check("_normalize 非法输入返回 None", generic_spec._normalize({}) is None)
    # v13：离线需求→通用规格（无 key 也能按评审功能生成）
    pts = [{"id": "FR-001", "name": "用户登录", "desc": "用户名密码登录"},
           {"id": "FR-002", "name": "数据看板", "desc": "运营指标展示"},
           {"id": "FR-003", "name": "通知中心", "desc": "站内消息"},
           {"id": "FR-004", "name": "权限管理", "desc": "角色授权"}]
    R.check("looks_generic 识别通用领域", generic_spec.looks_generic(pts))
    R.check("looks_generic 不误判个人助手",
            not generic_spec.looks_generic([{"name": "随手记"}, {"name": "按月统计"}]))
    off = generic_spec.build_spec_offline("运营管理平台", pts, "")
    R.check("离线 spec 非空且 source=offline",
            off is not None and off.get("source") == "offline")
    R.check("离线 spec feature_keys 对上评审功能",
            off and set(off.get("feature_keys", [])) ==
            {"user", "dashboard", "notice", "permission"})
    R.check("离线 spec label 保留中文原名",
            off and "用户登录" in [f["label"] for f in off["features"]])
    import generic_codegen as _gc
    R.check("离线 spec 能生成通用任务清单",
            len(_gc.workitems_from_spec(off)) > 5)
    # v13：图书管理平台这类通用业务，必须保留业务规则/AC/动作，不能退回空壳 CRUD
    book_pts = [
        {"name": "用户买书", "desc": "选择图书并下单", "流程": ["选择图书", "生成订单"],
         "业务规则": ["库存不足时拒绝购买"], "验收标准": ["生成待支付订单"]},
        {"name": "用户卖书", "desc": "发布二手书", "业务规则": ["售价必须大于0"],
         "验收标准": ["发布后在售列表可查"]},
        {"name": "图书详情", "desc": "查询书目", "业务规则": ["按 ISBN 精确匹配"],
         "验收标准": ["可按书名查到详情"]},
    ]
    book_spec = generic_spec.build_spec_offline("图书管理平台", book_pts, "")
    R.check("图书场景 key 不再误判为 user",
            book_spec and set(book_spec["feature_keys"]) == {"order", "book_listing", "book"})
    R.check("离线 spec 带入业务规则与验收标准",
            book_spec and all(f.get("business_rules") and f.get("acceptance")
                              for f in book_spec["features"]))
    R.check("离线 spec 带入可执行业务动作",
            book_spec and all(f.get("actions") for f in book_spec["features"]))
    R.check("项目目标与页面跟随真实功能名",
            book_spec and "图书管理平台" in book_spec["project"]["goal"]
            and "用户买书" in [p["name"] for p in book_spec["pages"]])
    book_tasks = _gc.workitems_from_spec(book_spec)
    R.check("骨架任务名绑定项目名",
            any("图书管理平台" in t["name"] for t in book_tasks)
            and not any("通用工程骨架与数据管理界面" in t["name"] for t in book_tasks))
    human_gates = [t for t in book_tasks if (t.get("meta") or {}).get("gate") == "human"]
    ai_gates = [t for t in book_tasks if (t.get("meta") or {}).get("gate") == "ai"]
    R.check("保留 3 个人工审核门（需求/设计/交付）", len(human_gates) == 3)
    R.check("AI 自动评审门仍与人工门并存", len(ai_gates) >= 1)
    bad_contract = _gc._contract_errors(
        "def h(params, query, body):\n    return body.get('title')\n",
        {"actions": [{"method": "GET", "path": "/api/book/search"}]})
    R.check("运行时契约校验抓 GET 误用 body", bool(bad_contract))


# ---------------------------------------------------------------------------
# test_runner 解析增强
# ---------------------------------------------------------------------------
def test_test_runner() -> None:
    R.section("test_runner 测试节点增强")
    out = ("test_create (tests.test_T_006.TestNotes) ... ok\n"
           "test_bad (tests.test_T_006.TestNotes) ... FAIL\n"
           "test_err (tests.test_T_007.TestCat) ... ERROR\n")
    cases = test_runner._parse_cases(out)
    R.check("_parse_cases 解析 3 条", len(cases) == 3)
    by_name = {c["name"]: c for c in cases}
    R.check("用例状态映射",
            by_name["test_create"]["status"] == "passed" and
            by_name["test_bad"]["status"] == "fail" and
            by_name["test_err"]["status"] == "error")
    R.check("用例归属节点 T-006", by_name["test_create"]["node"] == "T-006")
    trace = ('Traceback (most recent call last):\n'
             '  File "C:/proj/tests/test_T_006.py", line 10, in test_x\n'
             '    assert 1 == 2\n')
    R.check("_node_from_trace 从路径定位", test_runner._node_from_trace(trace) == "T-006")
    R.check("collect_cases 无 tests 目录返回 ok:False",
            test_runner.collect_cases(_tmpdir()).get("ok") is False)


# ---------------------------------------------------------------------------
# artifacts
# ---------------------------------------------------------------------------
def test_artifacts() -> None:
    R.section("artifacts 产物落盘")
    store = ArtifactStore(_tmpdir())
    store.save_rel("tasks/T-1.md", "hello")
    R.check("save_rel + read 往返", store.read("tasks/T-1.md") == "hello")
    idx = store.index()
    R.check("index 含刚保存文件", any("T-1.md" in (e.get("rel") or "") for e in idx))
    R.check("防穿越 abs_path(../x) 抛错",
            _raises(lambda: store.abs_path("../escape.txt")))
    R.check("防穿越 read 抛错", _raises(lambda: store.read("../etc/passwd")))
    R.check("abs_path 返回 root 下绝对路径",
            os.path.isabs(store.abs_path("tasks/T-1.md")))
    store.reset()
    R.check("reset 可正常调用（不抛错）", True)


# ---------------------------------------------------------------------------
# eventbus
# ---------------------------------------------------------------------------
def test_eventbus() -> None:
    R.section("eventbus 事件总线")
    trace = os.path.join(_tmpdir(), "eb.jsonl")
    bus = EventBus(trace_path=trace)
    got: List[Any] = []
    bus.subscribe(lambda d: got.append(d))
    ev1 = bus.publish("task_done", task_id="T-1", payload={"ok": True})
    task_done_events = [d for d in got if d.get("event") == "task_done"]
    R.check("订阅回调收到事件",
            len(task_done_events) == 1 and task_done_events[0].get("task_id") == "T-1")
    R.check("seq 递增", ev1.seq == 1)
    ev2 = bus.publish("task_done", task_id="T-2", payload={})
    R.check("seq 再次递增", ev2.seq == 2)
    with open(trace, encoding="utf-8") as f:
        content = f.read()
    R.check("trace 文件写入事件", "task_done" in content and '"seq"' in content)


# ---------------------------------------------------------------------------
# run_history 运行轨迹归档
# ---------------------------------------------------------------------------
def test_run_history() -> None:
    R.section("run_history 运行轨迹归档")
    store = ArtifactStore(_tmpdir())
    g = _make_graph([("T-1", "A", "coding", [], {}),
                     ("T-2", "B", "coding", ["T-1"], {})])
    g.get_node("T-1").status = state.DONE
    g.get_node("T-2").status = state.DONE
    trace_dir = _tmpdir()
    trace_path = os.path.join(trace_dir, "trace.jsonl")
    with open(trace_path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"seq": 1, "event": "run_started"}) + "\n")
        f.write(json.dumps({"seq": 2, "event": "run_finished"}) + "\n")
    bus = SimpleNamespace(trace_path=trace_path)
    summary = run_history.archive_run(
        store, g, bus, {"version": "V1", "feature_keys": ["notes"]},
        "测试项目", "template", "converged")
    R.check("归档返回 run_id", bool(summary.get("run_id")))
    R.check("归档记录事件数", summary.get("event_count") == 2)
    runs = run_history.list_runs(store)
    R.check("list_runs 非空", len(runs) >= 1)
    rid = summary["run_id"]
    detail = run_history.get_run(store, rid)
    R.check("get_run 含节点概览", detail is not None and len(detail.get("graph_nodes", [])) == 2)
    events = run_history.read_run_trace(store, rid)
    R.check("read_run_trace 读回事件", len(events) == 2)
    # 关键：reset 不清空 history
    store.reset()
    R.check("reset 后历史归档仍保留", len(run_history.list_runs(store)) >= 1)
    R.check("reset 后 get_run 仍可读", run_history.get_run(store, rid) is not None)
    # 归档文件物理存在
    R.check("归档目录物理存在",
            os.path.isdir(store.abs_path("history/%s" % rid)))


def test_diagnose() -> None:
    R.section("diagnose 自诊断引擎")
    import diagnose
    store = ArtifactStore(_tmpdir())
    g = _make_graph([("T-1", "设计", "architect", [], {}),
                     ("T-2", "编码", "coding", ["T-1"], {})])
    g.get_node("T-1").status = state.DONE
    g.get_node("T-2").status = state.FAILED
    g.get_node("T-2").issues = [{"level": "blocker", "text": "语法错误"}]
    store.record_issue({"task_id": "T-2", "stage": "coding",
                        "level": "blocker", "text": "语法错误"})
    # 意图识别
    R.check("报问题识别为诊断", diagnose.is_diagnosis("帮我排查一下为什么失败"))
    R.check("流程指令不误判为诊断", not diagnose.is_diagnosis("在 T-011 后插入一个任务"))
    # 失败节点定位
    rep = diagnose.diagnose(g, store, None, text="全面排查",
                            spec={"feature_keys": ["notes"]},
                            final_dir="/nonexistent/diag-proj")
    R.check("报告含诊断结构", rep.get("ok") and "findings" in rep)
    R.check("定位到失败节点", any(
        (f.get("location") or {}).get("task_id") == "T-2" for f in rep["findings"]))
    R.check("定位到缺失产物", any(f["category"] == "artifacts" for f in rep["findings"]))
    R.check("给出可执行修复", len(rep.get("fixes", [])) >= 1)
    R.check("生成可读回复", bool(rep.get("reply")))


# ---------------------------------------------------------------------------
# 评审环节 LLM 驱动（v13：多 Agent 发言/文档不再固定模板）
# ---------------------------------------------------------------------------
def test_review_llm() -> None:
    R.section("评审环节 LLM 驱动")
    import spec_workflow as sw

    class _FakeLLM:
        def generate_text(self, prompt, system="", max_tokens=500):
            return "REQ-01 缺少可量化阈值，建议补充 P95 ≤ 500ms 与 200 并发下的错误率判据。"

    role = {"key": "architect", "name": "设计评审", "duty": "评审架构", "vendor": "fake"}
    # 无模型 → 兜底话术
    R.check("_llm_speech 无模型返回兜底",
            sw._llm_speech(None, role, "object", "situation", "fallback text") == "fallback text")
    # 有模型 → 返回真实内容
    got = sw._llm_speech(_FakeLLM(), role, "object", "situation", "fallback text")
    R.check("_llm_speech 有模型返回 LLM 正文", "P95" in got and "fallback" not in got)
    # 模型返回过短 → 兜底
    class _ShortLLM(_FakeLLM):
        def generate_text(self, prompt, system="", max_tokens=500):
            return "OK"
    R.check("_llm_speech 过短响应回兜底",
            sw._llm_speech(_ShortLLM(), role, "object", "s", "fallback text") == "fallback text")
    # _resolve_llm 显式关闭 → None
    R.check("_resolve_llm 关闭返回 None", sw._resolve_llm(False) is None)
    # 设计文档增强保留 frontmatter
    design_md = ("---\nid: x\nproject: p\ndescription: d\ntype: design\nversion: 1.0.0\n"
                 "status: approved\ndepends_on:\n  - prd@1.0.0\nupdated_at: t\n---\n\n"
                 "# 技术设计\n\n## 架构与模块划分\n\n旧内容\n\n## 接口契约\n\n表\n")
    enriched = sw._enrich_design_doc(design_md, llm=_FakeLLM(), title="P",
                                     requirements=[{"reqId": "REQ-01", "detail": "登录"}])
    R.check("_enrich_design_doc 保留 frontmatter", enriched.startswith("---\n"))
    R.check("_enrich_design_doc 用 LLM 正文替换架构章节",
            "P95" in enriched and "旧内容" not in enriched)
    # 任务级评审：LLM 具体意见要被解析成结构化问题，APPROVE 不制造假问题
    import agents as _agents
    review_text = ("[BLOCKER] app/features/order.py#12 body | 买书 POST 从 params 取业务字段 "
                   "| 改为 body.get('book_title')\n"
                   "APPROVE 已核验订单表字段与接口路径")
    findings = _agents.MockAgentBase._parse_llm_findings(review_text)
    R.check("任务级评审解析 LLM 结构化意见",
            len(findings) == 1 and findings[0]["level"] == "blocker"
            and "body.get" in findings[0]["text"])
    placeholder = ("[BLOCKER|ADVISORY] order.py#12 证据 | 缺陷 | 最小修复\n"
                   "买书接口从 params 读取书名，POST 时拿不到；最小修复改为 body.get('book_title')")
    got_placeholder = _agents.MockAgentBase._parse_llm_findings(placeholder)
    R.check("任务级评审解析占位符后补充说明",
            len(got_placeholder) == 1 and "params" in got_placeholder[0]["text"])


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
ALL = [
    test_state, test_graph, test_router, test_gate, test_engine,
    test_design_spec, test_generic_spec, test_test_runner,
    test_artifacts, test_eventbus, test_run_history, test_diagnose,
    test_review_llm,
]


def main() -> int:
    print("ProCode Workflow · 核心模块统一自测")
    print("工作目录：", os.getcwd())
    t0 = time.time()
    for fn in ALL:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            R.failed += 1
            R.failures.append("[%s 异常] %s: %s" % (fn.__name__, type(exc).__name__, exc))
            print("  ! %s 抛异常：%s" % (fn.__name__, exc))
    dt = time.time() - t0
    print("\n" + "=" * 50)
    print("通过：%d | 失败：%d | 用时：%.2fs" % (R.passed, R.failed, dt))
    if R.failures:
        print("\n失败项：")
        for f in R.failures:
            print("  -", f)
    print("=" * 50)
    return 0 if R.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
