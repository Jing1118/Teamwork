"""feature_verify.py — 逐功能逐动作真跑生成应用，验证每个功能都可用。

在独立子进程里以随机端口启动生成工程的 app.server.create_server，
按 design_spec.json 的 features/actions 顺序发起真实 HTTP 请求，
记录每个动作的状态码与返回摘要；5xx、404、501 一律判失败。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

SAMPLES = {
    "student_id": "20260001",
    "username": "admin",
    "password": "Admin1234",
    "captcha": "8888",
    "title": "秋季社团招新",
    "description": "面向全校学生的社团活动",
    "location": "教学楼 A201",
    "start_time": "2026-12-30 14:00:00",
    "capacity": 30,
    "status": "active",
    "activity_id": 1,
    "name": "示例名称",
    "phone": "13800138000",
    "email": "demo@example.com",
}


def _spec_action(spec: Dict[str, Any], key_fragment: str, path_fragment: str) -> Optional[Dict[str, Any]]:
    """按设计规格查动作，避免验收脚本硬编码上一版路径（规格是唯一事实来源）。"""
    for f in (spec.get("features") or []):
        if key_fragment not in str(f.get("key") or ""):
            continue
        for a in (f.get("actions") or []):
            if path_fragment in str(a.get("path") or ""):
                return a
    return None


def _body_for(feature: Dict[str, Any], action: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    body: Dict[str, Any] = {}
    names = [f.get("name") for f in (feature.get("fields") or []) if f.get("name")]
    for ent in (feature.get("entity"),):
        pass
    for name in names:
        if name in ctx and name not in ("password", "student_id"):
            body[name] = ctx[name]
        else:
            body[name] = SAMPLES.get(name, "示例%s" % name)
    if "student_id" in body and ctx.get("registered_student_id") and "registration" not in str(feature.get("key", "")):
        body["student_id"] = ctx["registered_student_id"]
    if "registration" in str(feature.get("key", "")) and ctx.get("registered_student_id"):
        body.setdefault("student_id", ctx["registered_student_id"])
    # 通知类动作的 recipient_id 按业务实现匹配 user.student_id，
    # 必须用前面真实注册成功的学号，否则「Recipient not found」是样例错误而非产物缺陷。
    if "recipient_id" in body and ctx.get("registered_student_id"):
        body["recipient_id"] = ctx["registered_student_id"]
    # 前端 runAction 对表格行发送 JSON.stringify(item)，item 带 id；
    # 编辑/取消类动作需要目标记录 ID，补上 activity_id 与 id 使其与真实点击一致。
    if ctx.get("activity_id") and not str(feature.get("key", "")).startswith("user_"):
        body.setdefault("activity_id", ctx["activity_id"])
        body.setdefault("id", ctx["activity_id"])
    body.update({k: v for k, v in (action.get("body") or {}).items()})
    return body


def _request(base: str, method: str, path: str, body: Optional[Dict[str, Any]] = None):
    url = base + path
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method.upper(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, raw[:600]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:600]
    except Exception as e:  # noqa: BLE001
        return 0, "%s: %s" % (type(e).__name__, e)


def verify(root: str, spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    root = os.path.abspath(root)
    if spec is None:
        with open(os.path.join(root, "design_spec.json"), "r", encoding="utf-8") as f:
            spec = json.load(f)
    script = (
        "import os,sys,threading\n"
        "os.makedirs('data',exist_ok=True)\n"
        "from app.server import create_server\n"
        "srv=create_server(0)\n"
        "threading.Thread(target=srv.serve_forever,daemon=True).start()\n"
        "print('PORT',srv.server_address[1],flush=True)\n"
        "threading.Event().wait(30)\n"
    )
    env = dict(os.environ)
    env["APP_NO_BROWSER"] = "1"
    env["APP_DB"] = os.path.join(root, "data", "verify.db")
    if os.path.isfile(env["APP_DB"]):
        try:
            os.remove(env["APP_DB"])
        except OSError:
            pass
    proc = subprocess.Popen([sys.executable, "-u", "-c", script], cwd=root, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        port = None
        deadline = time.time() + 25
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            if line.startswith("PORT "):
                port = int(line.strip().split()[1])
                break
        if port is None:
            err = proc.stderr.read()[-1000:] if proc.stderr else "无法启动生成应用"
            return {"ok": False, "error": "生成应用启动失败：%s" % err, "features": []}
        base = "http://127.0.0.1:%d" % port
        results: List[Dict[str, Any]] = []
        ctx: Dict[str, Any] = {}
        create_act = _spec_action(spec, "activity_management", "create")
        register_act = _spec_action(spec, "user_registration_login", "register")
        register_path = str((register_act or {}).get("path") or "")
        for f in (spec.get("features") or []):
            key = f.get("key")
            entity = f.get("entity") or key
            checks = []
            # 报名/签到/取消动作依赖一个未取消的活跃活动，先按规格里的创建动作真实建一条。
            # 路径与样例均从规格派生，不再硬编码上一版 /api/activities/create。
            if "registration" in str(key) and ctx.get("activity_id") and create_act:
                fresh = {"title": "验证活动", "description": "自动化验收用", "location": "A101",
                         "start_time": SAMPLES["start_time"], "capacity": 30, "status": "active"}
                st, raw = _request(base, str(create_act.get("method") or "POST").upper(),
                                   str(create_act.get("path") or ""), fresh)
                if 200 <= st < 400:
                    try:
                        j = json.loads(raw)
                        ctx["activity_id"] = (j.get("activity_id") or j.get("new_id")
                                              or j.get("id") or ctx["activity_id"])
                    except Exception:
                        pass
            # 1) 基础 CRUD 数据入口
            st, raw = _request(base, "GET", "/api/data/%s" % key)
            checks.append({"name": "GET /api/data/%s" % key, "status": st, "ok": 200 <= st < 400})
            # 2) 按规格声明的每个业务动作
            for a in (f.get("actions") or []):
                method = str(a.get("method") or "GET").upper()
                # 占位符按名字从上下文取值（<notification_id> 用真实通知 id，
                # <activity_id> 用真实活动 id），不再一律替换成 activity_id。
                path = re.sub(r"<([A-Za-z_][\w]*)>",
                              lambda m: str(ctx.get(m.group(1), ctx.get("activity_id", 1))),
                              str(a.get("path") or ""))
                body = _body_for(f, a, ctx) if method in ("POST", "PUT", "PATCH", "DELETE") else None
                # 前端 runAction 对所有非 GET 动作都同时带 body；有些 handler 还从 query 取身份字段
                query_extra = body if method in ("POST", "PUT", "PATCH", "DELETE") else None
                qs = ""
                if query_extra:
                    from urllib.parse import urlencode
                    qs = "?" + urlencode({k: v for k, v in query_extra.items() if isinstance(v, (str, int, float))})
                st, raw = _request(base, method, path + qs, body)
                ok = 200 <= st < 400 and st not in (404, 501)
                checks.append({"name": "%s %s" % (method, path), "status": st, "ok": ok,
                               "response": raw[:240]})
                if ok and method == "POST" and path == register_path and body:
                    ctx["registered_student_id"] = body.get("student_id")
                if ok and method == "POST" and "create" in path:
                    try:
                        j = json.loads(raw)
                        ctx["activity_id"] = (j.get("activity_id") or j.get("id")
                                              or j.get("item", {}).get("id") or 1)
                    except Exception:
                        pass
                # 保存本轮真实产生的业务 id，供后续 <xxx_id> 占位符使用
                if ok:
                    try:
                        j = json.loads(raw)
                        if isinstance(j, dict):
                            for k, v in j.items():
                                if k.endswith("_id") and isinstance(v, (str, int)):
                                    ctx[k] = v
                    except Exception:
                        pass
            results.append({"key": key, "label": f.get("label"), "entity": entity,
                            "ok": all(c["ok"] for c in checks), "checks": checks})
        # 3) 静态页面与登录接口（如规格声明了登录）
        st, _ = _request(base, "GET", "/")
        pages_ok = st == 200
        for path in ("/app.js", "/style.css"):
            s, _ = _request(base, "GET", path)
            pages_ok = pages_ok and s == 200
        return {
            "ok": pages_ok and all(x["ok"] for x in results),
            "pages_ok": pages_ok,
            "features": results,
            "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    r = verify(sys.argv[1] if len(sys.argv) > 1 else "artifacts/final_project")
    print(json.dumps(r, ensure_ascii=False, indent=1))
    sys.exit(0 if r.get("ok") else 1)
