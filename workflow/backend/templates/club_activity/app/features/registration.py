"""报名动作入口：`/api/registration/register` 与 `/api/registration/cancel`
统一委托给 sign_up_cancel 的真实业务规则（查重 + 容量校验 + 取消释放名额），
不再走「直接写一条 registration」的旧兜底逻辑。
"""
import importlib.util
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "app.features._sign_up_cancel", os.path.join(_HERE, "sign_up_cancel.py"))
_biz = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_biz)


def register(registry):
    registry.add("POST", "/api/registration/register", _biz._action_0)
    registry.add("PUT", "/api/registration/cancel", _biz._action_1)
