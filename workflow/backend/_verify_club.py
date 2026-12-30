"""社团活动平台验收：生成工程 unittest + 真实 HTTP 业务 E2E（干净库）。"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts", "final_project")
PY = sys.executable


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def req(method, path, body=None, base=None, timeout=8):
    url = (base or "http://127.0.0.1:%d" % PORT) + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    r = urllib.request.Request(url, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return -1, {"error": str(e)}


def unittest_run():
    p = subprocess.run([PY, "-m", "unittest", "discover", "-s", "tests",
                        "-p", "test_*.py", "-v"], cwd=ROOT,
                       capture_output=True, text=True, timeout=300)
    tail = (p.stdout + p.stderr).strip().splitlines()
    ok = p.returncode == 0
    summary = [x for x in tail if "OK" in x or "FAILED" in x or "Ran " in x]
    return ok, " | ".join(summary[-4:]), (p.stdout + p.stderr)[-2500:]


def main():
    global PORT
    print("=== 1. 生成工程 unittest ===", flush=True)
    ok, summary, detail = unittest_run()
    print("unittest:", "PASS" if ok else "FAIL", summary, flush=True)
    if not ok:
        print(detail[-1500:], flush=True)

    PORT = free_port()
    # 验收使用独立临时库，不删除/复用交付工程的 data/app.db：
    # 否则会把 8080 预览的演示账号与业务数据冲掉，验收脚本之间互相干扰。
    import tempfile
    env = dict(os.environ)
    env["APP_NO_BROWSER"] = "1"
    env["APP_DB"] = os.path.join(tempfile.mkdtemp(prefix="wb_verify_"), "app.db")
    proc = subprocess.Popen([PY, "main.py", str(PORT)], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % PORT
    for _ in range(40):
        try:
            c, d = req("GET", "/api/meta", base=base, timeout=2)
            if c == 200:
                break
        except Exception:
            pass
        time.sleep(0.4)
    else:
        print("应用启动失败", flush=True)
        proc.terminate()
        return False

    checks = []
    bad5xx = []

    def check(name, cond, extra=""):
        checks.append((name, bool(cond), extra))
        print("  %-42s %s %s" % (name, "OK" if cond else "FAIL", extra), flush=True)

    def call(method, path, body=None):
        c, d = req(method, path, body, base=base)
        if c >= 500 or c == -1:
            bad5xx.append((method, path, c, str(d)[:120]))
        return c, d

    print("=== 2. 真实 HTTP 业务 E2E ===", flush=True)
    c, d = call("GET", "/api/health")
    check("应用健康检查", c == 200)
    c, d = call("GET", "/api/meta")
    check("功能元信息含 6 大功能域", c == 200 and len(d.get("features") or []) == 6,
          "features=%d" % len(d.get("features") or []))

    # 用户注册与登录
    c, d = call("POST", "/api/user/register",
                {"student_id": "20260001", "password": "abc12345", "captcha": "8888"})
    check("学号注册成功", c in (200, 201), "status=%s" % c)
    c, d = call("POST", "/api/user/register",
                {"student_id": "20260001", "password": "abc12345", "captcha": "8888"})
    check("学号重复被拒绝", c >= 400, "status=%s" % c)
    c, d = call("POST", "/api/user/register",
                {"student_id": "20260002", "password": "12345678", "captcha": "8888"})
    check("弱密码(纯数字)被拒绝", c >= 400, "status=%s" % c)
    # 用规格声明的实体名查 CRUD 别名，不写死旧 feature key（避免验收与规格不同源）
    c, d = call("GET", "/api/data/user")
    rows = d.get("items") or []
    secrets = [str(r.get("password", "")) for r in rows]
    check("密码非明文存储", bool(rows) and not any("abc12345" in s for s in secrets),
          "rows=%d" % len(rows))
    c, d = call("POST", "/api/user/login",
                {"student_id": "20260001", "password": "abc12345", "captcha": "8888"})
    check("登录成功返回登录状态", c == 200 and (d.get("ok") is True or d.get("logged_in") is True
                                        or "已登录" in json.dumps(d, ensure_ascii=False)),
          "status=%s body=%s" % (c, str(d)[:150]))

    # 活动管理
    c, d = call("POST", "/api/activity/create",
                {"title": "社团招新", "description": "年度招新", "location": "学生活动中心",
                 "start_time": "2026-12-30 14:00:00", "capacity": 2, "status": "报名中"})
    check("发布活动(整数容量)", c in (200, 201), "status=%s" % c)
    aid = (d.get("item") or {}).get("id") or d.get("id") or 1
    c, d = call("PUT", "/api/activity/edit/%s" % aid, {"title": "社团招新(更新)"})
    check("编辑活动", c < 500, "status=%s" % c)

    # 报名与取消
    c, d = call("POST", "/api/registration/register/%s" % aid,
                {"student_id": "20260001", "captcha": "8888"})
    check("报名活动", c in (200, 201), "status=%s body=%s" % (c, str(d)[:120]))
    c, d = call("POST", "/api/registration/register/%s" % aid,
                {"student_id": "20260001", "captcha": "8888"})
    check("重复报名被拒绝", c >= 400, "status=%s" % c)
    c, d = call("POST", "/api/registration/register/%s" % aid,
                {"student_id": "20260002", "captcha": "8888"})
    check("第二名报名(满员前)", c in (200, 201, 400), "status=%s" % c)
    c, d = call("POST", "/api/registration/register/%s" % aid,
                {"student_id": "20260003", "captcha": "8888"})
    check("满员后返回明确错误", c >= 400 and bool(d.get("error")), "status=%s" % c)
    c, d = call("PUT", "/api/registration/cancel/%s" % aid, {"student_id": "20260001"})
    check("取消报名", c < 500, "status=%s" % c)
    c, d = call("POST", "/api/registration/register/%s" % aid,
                {"student_id": "20260003", "captcha": "8888"})
    check("取消后名额释放可再报名", c in (200, 201), "status=%s" % c)

    # 活动签到
    c, d = call("POST", "/api/checkin/checkin/%s" % aid, {"student_id": "20260001"})
    check("已取消报名者不能签到", c >= 400, "status=%s" % c)
    c, d = call("POST", "/api/checkin/checkin/%s" % aid, {"student_id": "20260003"})
    check("已报名学生签到(或开始前拒绝)", c in (200, 201, 400), "status=%s" % c)
    c2, d2 = call("POST", "/api/checkin/checkin/%s" % aid, {"student_id": "20260003"})
    check("重复签到被拒绝", c2 >= 400 or c >= 400, "status=%s" % c2)
    c, d = call("GET", "/api/checkin/status/%s?student_id=20260003" % aid)
    check("查询签到状态/时间", c == 200, "status=%s" % c)

    # 消息通知中心
    c, d = call("POST", "/api/notifications/send",
                {"recipient": "20260001", "message": "活动即将开始"})
    check("给已存在用户发通知", c in (200, 201), "status=%s" % c)
    c, d = call("POST", "/api/notifications/send",
                {"recipient": "不存在学号999", "message": "不该发出"})
    check("不存在的接收人被拒绝", c >= 400, "status=%s" % c)
    c, d = call("GET", "/api/data/notification")
    check("通知列表/未读数量可查", c == 200 and isinstance(d.get("items"), list),
          "items=%d" % len(d.get("items") or []))
    nids = [r.get("id") for r in (d.get("items") or []) if r.get("id") is not None]
    if nids:
        c, d = call("PUT", "/api/notifications/read/%s" % nids[0], {})
        check("标记已读", c == 200, "status=%s" % c)

    # 报名统计看板
    c, d = call("GET", "/api/activity_statistics/dashboard")
    check("统计看板返回数据", c == 200, "status=%s body=%s" % (c, str(d)[:150]))
    c, d = call("GET", "/api/activity_statistics/dashboard?status=%E6%8A%A5%E5%90%8D%E4%B8%AD")
    check("按活动状态筛选", c == 200, "status=%s" % c)

    # 取消活动后不可再报名，但记录可查
    c, d = call("PUT", "/api/activity/cancel/%s" % aid, {})
    check("取消活动", c < 500, "status=%s" % c)
    c, d = call("POST", "/api/registration/register/%s" % aid,
                {"student_id": "20260002", "captcha": "8888"})
    check("已取消活动不能再报名", c >= 400, "status=%s" % c)
    c, d = call("GET", "/api/data/registration")
    check("取消活动后报名记录仍可查询", c == 200 and isinstance(d.get("items"), list),
          "items=%d" % len(d.get("items") or []))

    proc.terminate()
    passed = sum(1 for _, o, _ in checks if o)
    print("=== 汇总 ===", flush=True)
    print("unittest: %s | E2E: %d/%d | 5xx/异常: %d" %
          ("PASS" if ok else "FAIL", passed, len(checks), len(bad5xx)), flush=True)
    for x in bad5xx:
        print("  5xx:", x, flush=True)
    print("FAILED_CHECKS:", [n for n, o, _ in checks if not o], flush=True)
    return ok and passed == len(checks) and not bad5xx


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
