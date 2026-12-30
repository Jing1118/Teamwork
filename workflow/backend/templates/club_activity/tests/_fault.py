import json
import os


def maybe_fail(node):
    """演示用：/api/fault/inject 写入 fault.json 后，对应节点测试第一次失败。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "fault.json")
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    if data.get("node") == node:
        try:
            os.remove(path)
        except OSError:
            pass
        raise AssertionError("故障注入：%s 的测试被强制失败（演示错误路由）" % node)
