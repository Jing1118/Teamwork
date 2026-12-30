# -*- coding: utf-8 -*-
"""启动「生成的应用」真实实例，并把实际地址写给编排后端。

背景：本机安全策略会拒绝编排后端进程派生预览子进程，且默认端口 8081
常被其它服务占用，导致「应用预览」面板空白或误连别的服务。因此由用户
手动双击 启动应用预览.bat 拉起本脚本：

  1) 扫描 8080~8099，若发现 /api/meta 的项目名与 design_spec.json 一致，
     说明同工程实例已在跑，直接打开它，不重复启动、不抢端口；
  2) 否则挑一个真正空闲的端口启动 artifacts/final_project/main.py；
  3) 把真实 URL 写入 artifacts/preview_endpoint.json，供后端精确探测；
  4) 轮询 /api/meta 确认服务真的可用（不是「启动即算成功」），再开浏览器；
  5) 保持前台运行，关闭窗口即停止应用。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

BACKEND = os.path.dirname(os.path.abspath(__file__))
ARTIFACTS = os.path.join(BACKEND, "artifacts")
PROJ = os.path.join(ARTIFACTS, "final_project")
MAIN = os.path.join(PROJ, "main.py")
ENDPOINT = os.path.join(ARTIFACTS, "preview_endpoint.json")
PORTS = range(8080, 8100)


def project_name() -> str:
    try:
        with open(os.path.join(PROJ, "design_spec.json"), encoding="utf-8") as f:
            return str(((json.load(f) or {}).get("project") or {}).get("name") or "").strip()
    except Exception:
        return ""


def meta(port: int):
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/api/meta" % port, timeout=0.6) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")
    except Exception:
        return None


def free_port() -> int:
    for p in PORTS:
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            return p
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError("8080~8099 没有空闲端口，请先关闭占用端口的程序")


def write_endpoint(url: str) -> None:
    try:
        with open(ENDPOINT, "w", encoding="utf-8") as f:
            json.dump({"url": url, "ts": time.time()}, f, ensure_ascii=False)
    except Exception as e:
        print("[预览] endpoint 写入失败（后端仍会全端口扫描）：%s" % e, flush=True)


def main() -> int:
    if not os.path.isfile(MAIN):
        print("[预览] 尚未生成应用：%s 不存在，请先跑一次编排" % MAIN)
        return 1
    expected = project_name()
    print("=" * 56)
    print("  生成应用预览：%s" % (expected or "通用项目"))
    print("=" * 56)

    # 1) 已有同工程实例 → 直接复用，绝不误连别的服务
    for p in PORTS:
        m = meta(p)
        if m and m.get("ok"):
            pname = str((m.get("project") or {}).get("name") or "").strip()
            if pname == expected:
                url = "http://127.0.0.1:%d/" % p
                print("[预览] 检测到同工程实例：%s" % url)
                write_endpoint(url)
                webbrowser.open(url)
                print("[预览] 直接复用，关闭本窗口不影响已运行的实例。")
                return 0

    # 2) 挑真正空闲的端口启动
    port = free_port()
    url = "http://127.0.0.1:%d/" % port
    env = dict(os.environ)
    env["APP_NO_BROWSER"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    print("[预览] 启动 %s/main.py，端口 %d" % (PROJ, port), flush=True)
    proc = subprocess.Popen([sys.executable, "-u", MAIN, str(port)],
                            cwd=PROJ, env=env)

    # 3+4) 轮询确认服务真的可用，再写 endpoint 与打开浏览器
    ok = False
    for _ in range(30):
        if proc.poll() is not None:
            print("[预览] 应用进程提前退出，返回码 %s" % proc.returncode)
            return 1
        m = meta(port)
        if m and m.get("ok") and str(
                (m.get("project") or {}).get("name") or "").strip() == expected:
            ok = True
            break
        time.sleep(0.3)
    if not ok:
        print("[预览] 服务已启动但 /api/meta 校验未通过，未打开浏览器")
        return 1

    write_endpoint(url)
    print("[预览] 已确认可访问：%s （/api/meta 项目身份校验通过）" % url)
    webbrowser.open(url)
    print("[预览] 请保持本窗口开启；关闭窗口即停止应用。")
    try:
        proc.wait()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
