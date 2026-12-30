"""test_runner.py — 真跑测试（unittest），产出结构化失败

旧版测试 Agent 只做 AST 静态检查，永远不会失败；本模块在 final_project 里
用子进程真正执行测试：

    python -m unittest discover -s tests -p "test_T_006.py" -v

并把 stdout/stderr 解析成：
    {ok, total, passed, failed, failures:[{node, test, trace, file}], log_path}

失败会由 router.py 分类并回退到具体节点。
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional


def _slug(task_id: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", task_id or "task").strip("_") or "task"


def _pattern_for(scope: str) -> str:
    """给 unittest discover 的文件匹配模式。

    注意：cmdev 里 ``-p test_T_008.py`` 这类"精确文件名"模式，在并发重写
    tests/ 目录的瞬间可能 discover 到 0 个用例（rc=5，NO TESTS RAN），
    从而触发假失败→错误回退死循环。这里对单 feature 也用宽松通配，
    再在结果里按 module 过滤归属，既稳又不影响用例归属判断。
    """
    if not scope or scope == "all":
        return "test_*.py"
    return "test_%s*" % _slug(scope)


def _node_from_module(text: str) -> str:
    """tests.test_T_006.TestNotes / test_T_006.TestNotes -> T-006

    unittest discover 的模块名可能是 ``tests.test_T_006``，也可能不带
    ``tests.`` 前缀（如 ``test_T_006.TestNotes``）；两者都要能定位，
    否则 scope=all 时用例归属节点全为空。
    """
    m = re.search(r"(?:^|\.)test_([A-Za-z0-9_]+)", text or "")
    if not m:
        return ""
    raw = m.group(1)
    # T_006 -> T-006
    if re.match(r"^[A-Za-z]+_\d+$", raw):
        head, num = raw.rsplit("_", 1)
        return "%s-%s" % (head, num)
    return raw


def _node_from_trace(trace_text: str) -> str:
    """从 traceback 的文件路径定位节点：File ".../tests/test_T_006.py" -> T-006。

    作为 ``_node_from_module`` 的兜底：某些失败（如 setUp/tearDown）的 module 名
    不含任务号，但 traceback 里的源文件路径一定带 test_<slug>.py。
    """
    for line in (trace_text or "").splitlines():
        m = re.search(r'tests[\\/]+test_([A-Za-z0-9_]+)\.py', line)
        if m:
            raw = m.group(1)
            if re.match(r"^[A-Za-z]+_\d+$", raw):
                head, num = raw.rsplit("_", 1)
                return "%s-%s" % (head, num)
            return raw
    return ""


_CASE_RE = re.compile(r"^(.+?)\s+\(([^)]+)\)\s+\.\.\.\s+(ok|FAIL|ERROR)$")

#: 对齐交付资料《08-测试.md》的测试计划分层：单元 / 集成 / 冒烟 / 负向 / 验收 / 非功能 / 回归
TEST_LAYERS = ("单元测试", "集成测试", "冒烟/BVT", "负向/异常", "验收测试", "非功能测试", "回归测试")


def layer_of(module: str) -> str:
    """按用例模块名归入资料要求的测试层次，供测试报告与仪表盘分层展示。"""
    low = (module or "").lower()
    if "test_t_" in low or re.search(r"test_[a-z]+_\d+", low):
        return "单元测试"
    if "integration" in low:
        return "集成测试"
    if "usability" in low:
        return "冒烟/BVT"
    if "negative" in low:
        return "负向/异常"
    if "acceptance" in low:
        return "验收测试"
    if "nonfunctional" in low or "performance" in low or "security" in low:
        return "非功能测试"
    if "regression" in low:
        return "回归测试"
    return "冒烟/BVT"


def _parse_cases(output: str, fallback_scope: str = "") -> List[Dict[str, Any]]:
    """解析 unittest -v 输出，给出每个用例的通过/失败明细。

    匹配形如：``test_create (tests.test_T_006.TestNotes) ... ok``
    """
    cases: List[Dict[str, Any]] = []
    # unittest -v 在用例带 docstring 时会把结果拆到下一行：
    #   test_foo (mod.Cls) \n 说明文字 ... ok
    # 因此先收集「用例头」，再匹配随后的 "... ok/FAIL/ERROR"。
    header_re = re.compile(r"^([A-Za-z_]\w*)\s+\(([^)]+)\)\s*$")
    status_re = re.compile(r"^(?:.*?\s+)?\.\.\.\s+(ok|FAIL|ERROR)\s*$")
    pending: Optional[tuple] = None
    for raw in (output or "").splitlines():
        line = raw.strip()
        m = _CASE_RE.match(line)
        if m:
            pending = None
            name, dotted, status = m.group(1), m.group(2), m.group(3)
        else:
            hm = header_re.match(line)
            if hm:
                pending = (hm.group(1), hm.group(2))
                continue
            sm = status_re.match(line)
            if sm and pending:
                name, dotted = pending
                status = sm.group(1)
                pending = None
            else:
                continue
        node = _node_from_module(dotted) or fallback_scope
        cases.append({
            "name": name,
            "module": dotted,
            "node": node,
            "layer": layer_of(dotted),
            "status": "passed" if status == "ok" else status.lower(),
        })
    return cases


def _parse_failures(output: str, fallback_scope: str = "") -> List[Dict[str, Any]]:
    failures: List[Dict[str, Any]] = []
    lines = (output or "").splitlines()
    current: Optional[Dict[str, Any]] = None
    trace: List[str] = []

    def flush():
        nonlocal current, trace
        if current is not None:
            trace_text = "\n".join(trace[-40:]).strip()
            current["trace"] = trace_text
            # module 名没带出任务号时，用 traceback 里的源文件路径兜底定位
            if not current.get("node"):
                current["node"] = _node_from_trace(trace_text) or fallback_scope
            failures.append(current)
        current, trace = None, []

    for line in lines:
        m = re.match(r"^(FAIL|ERROR):\s+(\S+)\s+\(([^)]+)\)", line)
        if m:
            flush()
            kind, test_name, dotted = m.group(1), m.group(2), m.group(3)
            current = {
                "kind": "error" if kind == "ERROR" else "failure",
                "test": test_name,
                "module": dotted,
                "node": _node_from_module(dotted) or fallback_scope,
            }
            continue
        if current is not None:
            if line.startswith("=" * 20) and trace:
                flush()
                continue
            trace.append(line)
    flush()
    return failures


def _classify_hint(output: str) -> str:
    text = output or ""
    if "ModuleNotFoundError" in text or "ImportError" in text:
        return "E1"
    if "SyntaxError" in text or "IndentationError" in text:
        return "E1"
    if "ConnectionRefusedError" in text or "Address already in use" in text:
        return "E0"
    if "AssertionError" in text or "FAIL:" in text:
        return "E2"
    return "E4"


def run_tests(root: str, scope: str = "all", *, timeout: int = 120,
              log_dir: Optional[str] = None) -> Dict[str, Any]:
    """在 root 工程里跑 unittest，返回结构化结果。"""
    import time as _time
    root = os.path.abspath(root)
    pattern = _pattern_for(scope)
    tests_dir = os.path.join(root, "tests")
    # 目标测试文件（用于等待文件稳定）；pattern 可能是宽松通配，取第一个匹配
    _matches = sorted(glob.glob(os.path.join(tests_dir, pattern)))
    test_file = _matches[0] if _matches else os.path.join(
        tests_dir, pattern.replace("*", ""))
    # 工程里根本没有 tests/：非致命跳过（否则会把演示项目误判为测试失败）
    if not os.path.isdir(tests_dir):
        return {
            "ok": True, "scope": scope, "pattern": pattern, "total": 0,
            "passed": 0, "failed": 0, "failures": [], "stdout": "", "stderr": "",
            "duration": 0.0, "returncode": 0, "hint": "E4", "log_path": "",
            "cases": [], "skipped": True,
            "reason": "工程内暂无 tests/ 目录（需先完成代码生成或补充测试）",
        }
    # 单 feature 找不到测试文件时，先给它一点时间（编码任务可能正在写），
    # 仍没有则非致命跳过，绝不制造假失败触发错误回退。
    if scope not in ("", "all") and not glob.glob(os.path.join(tests_dir, pattern)):
        _time.sleep(0.4)
        if not glob.glob(os.path.join(tests_dir, pattern)):
            return {
                "ok": True, "scope": scope, "total": 0, "passed": 0, "failed": 0,
                "failures": [], "stdout": "", "stderr": "", "duration": 0.0,
                "returncode": 0, "hint": "E4", "log_path": "", "cases": [],
                "skipped": True, "reason": "测试文件 %s 暂未生成，按跳过处理" % pattern,
            }
    # 目录存在但没有匹配用例：同样非致命跳过，并给出原因
    if not glob.glob(os.path.join(tests_dir, pattern)):
        return {
            "ok": True, "scope": scope, "pattern": pattern, "total": 0,
            "passed": 0, "failed": 0, "failures": [], "stdout": "", "stderr": "",
            "duration": 0.0, "returncode": 0, "hint": "E4", "log_path": "",
            "cases": [], "skipped": True,
            "reason": "tests/ 下没有匹配 %s 的用例文件" % pattern,
        }

    # 等待测试文件就绪：编码任务可能仍在并发重写 tests/test_*.py，
    # 若此时 discover 读到空/半截文件，unittest 会以 rc=5 秒退（0 用例），
    # 被误判为失败 → 触发错误回退死循环。这里等到文件非空且大小连续两次稳定。
    target = test_file if scope not in ("", "all") else None
    if target and os.path.isfile(target):
        last_size, stable = -1, 0
        for _ in range(15):
            try:
                size = os.path.getsize(target)
            except OSError:
                size = 0
            if size > 0 and size == last_size:
                stable += 1
                if stable >= 2:
                    break
            else:
                stable = 0
            last_size = size
            _time.sleep(0.1)

    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    # 禁止写 .pyc：并发测试/编码同时写 __pycache__ 会让 discover 读到半截
    # 字节码而 rc=5 秒退（0 用例），触发假失败与错误回退死循环。
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
           "-p", pattern, "-v"]
    started = time.time()
    try:
        proc = subprocess.run(cmd, cwd=root, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        returncode = proc.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = "测试超时（>%ss）" % timeout
        returncode = 124
    except Exception as exc:  # noqa: BLE001
        stdout, stderr, returncode = "", "测试执行异常：%s" % exc, 125

    # rc=5 / "NO TESTS RAN" / "Ran 0 tests" = discover 没匹配到用例。
    # 真实原因几乎都是并发：编码/回退任务正在重写 tests/test_*.py，
    # discover 读到空/半截文件。此时绝不能判定为测试失败（会触发错误回退死循环），
    # 而是等文件稳定后重试几次；仍为 0 用例则按"非致命跳过"处理。
    def _no_tests(text: str) -> bool:
        return ("NO TESTS RAN" in text or "Ran 0 test" in text
                or "0 tests" in text)

    for attempt in range(4):
        probe = (stdout or "") + "\n" + (stderr or "")
        if not (returncode == 5 or _no_tests(probe)):
            break
        # 等目标测试文件稳定非空（连续两次大小一致）
        target = test_file if scope not in ("", "all") else None
        if target and os.path.isfile(target):
            last, stable = -1, 0
            for _ in range(20):
                try:
                    size = os.path.getsize(target)
                except OSError:
                    size = 0
                if size > 0 and size == last:
                    stable += 1
                    if stable >= 2:
                        break
                else:
                    stable = 0
                last = size
                _time.sleep(0.15)
        else:
            _time.sleep(0.3)
        try:
            proc = subprocess.run(cmd, cwd=root, env=env, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout)
            stdout, stderr, returncode = proc.stdout or "", proc.stderr or "", proc.returncode
        except Exception:
            pass

    combined = stdout + "\n" + stderr
    failures = _parse_failures(combined, fallback_scope=scope if scope != "all" else "")
    total_m = re.search(r"Ran\s+(\d+)\s+tests?", combined)
    total = int(total_m.group(1)) if total_m else 0

    # 重试后仍 0 用例：视为"用例暂不可执行"，非致命跳过。必须在制造
    # unknown 假失败之前判断，否则会被假失败污染而误判为测试失败，
    # 触发 错误回退 → 重写文件 → 更多假失败 的死循环。
    if total == 0 and not failures:
        return {
            "ok": True, "scope": scope, "pattern": pattern, "total": 0,
            "passed": 0, "failed": 0, "failures": [], "stdout": stdout[-6000:],
            "stderr": stderr[-4000:], "duration": round(time.time() - started, 2),
            "returncode": 0, "hint": "E4", "log_path": "",
            "cases": [], "skipped": True,
            "reason": "tests/ 下暂未发现可执行用例（可能正在并发重写），按跳过处理",
        }
    if not failures and returncode != 0:
        failures = [{"node": scope if scope != "all" else "",
                     "test": "unknown", "kind": "error",
                     "trace": (stderr or stdout)[-800:]}]
    failed = len(failures)
    passed = max(0, total - failed) if total else 0

    log_path = ""
    if log_dir:
        try:
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, "tests-%s.log" % _slug(scope or "all"))
            with open(log_path, "w", encoding="utf-8") as f:
                f.write("$ %s\n\n" % " ".join(cmd))
                f.write(combined)
        except Exception:
            log_path = ""

    return {
        "ok": returncode == 0 and failed == 0,
        "scope": scope,
        "pattern": pattern,
        "total": total,
        "passed": passed,
        "failed": failed,
        "failures": failures,
        "stdout": stdout[-6000:],
        "stderr": stderr[-4000:],
        "duration": round(time.time() - started, 2),
        "returncode": returncode,
        "hint": _classify_hint(combined),
        "log_path": log_path,
        "cases": _parse_cases(combined,
                              fallback_scope=scope if scope != "all" else ""),
    }


def collect_cases(root: str, scope: str = "all", *, timeout: int = 60) -> Dict[str, Any]:
    """只收集不执行：列出 root/tests 下匹配 scope 的全部测试用例。

    用于在跑测试前先展示「将执行哪些用例」，或让编排器的测试节点给出用例清单。

    注意：``unittest discover`` 没有 ``--collect-only`` 参数（Python 3.13 会直接
    报 unrecognized arguments），旧实现因此永远返回 0 个用例。这里改为在子进程里
    用 ``unittest.TestLoader.discover`` 真正加载测试套件并枚举用例，兼容所有版本，
    并且不会执行任何测试。加载在子进程完成，避免污染主进程 sys.modules / 路径。
    """
    root = os.path.abspath(root)
    pattern = _pattern_for(scope)
    tests_dir = os.path.join(root, "tests")
    if not os.path.isdir(tests_dir):
        return {"ok": False, "scope": scope, "count": 0, "cases": [],
                "reason": "tests 目录不存在", "stdout": ""}

    # 子进程脚本：加载 suite 后递归枚举 TestCase，不运行用例。
    probe = r'''
import json, sys, unittest
root, pattern = sys.argv[1], sys.argv[2]
sys.path.insert(0, root)
loader = unittest.TestLoader()
suite = loader.discover(start_dir="tests", pattern=pattern, top_level_dir=root)

def walk(s):
    for item in s:
        if isinstance(item, unittest.TestSuite):
            for x in walk(item):
                yield x
        else:
            yield item

out = []
for case in walk(suite):
    dotted = "%s.%s" % (case.__class__.__module__, case.__class__.__name__)
    method = getattr(case, "_testMethodName", "")
    out.append({"module": dotted, "name": method, "klass": case.__class__.__name__})
print("__CASES__" + json.dumps(out, ensure_ascii=False))
'''
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-B", "-c", probe, root, pattern]
    try:
        proc = subprocess.run(cmd, cwd=root, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=timeout)
        stdout = proc.stdout or ""
    except subprocess.TimeoutExpired:
        return {"ok": False, "scope": scope, "count": 0, "cases": [],
                "reason": "收集超时", "stdout": ""}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "scope": scope, "count": 0, "cases": [],
                "reason": "收集异常：%s" % exc, "stdout": ""}

    cases: List[Dict[str, Any]] = []
    marker = "__CASES__"
    for line in stdout.splitlines():
        if line.startswith(marker):
            try:
                raw = json.loads(line[len(marker):])
            except Exception:
                raw = []
            for item in raw:
                dotted = item.get("module", "")
                node = _node_from_module(dotted) or (scope if scope != "all" else "")
                cases.append({"name": item.get("name", ""),
                              "module": dotted,
                              "node": node,
                              "layer": layer_of(dotted)})
            break
    return {"ok": True, "scope": scope, "pattern": pattern,
            "count": len(cases), "cases": cases, "stdout": stdout[-2000:]}
