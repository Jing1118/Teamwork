"""活动管理 验收测试（由 SRS actions / 验收标准生成）。

打真实业务路由，验证动作已实现且必填校验生效，而非框架通用 CRUD。
"""
import json
import os

from tests._helpers import AppTest, call

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(_BASE, "design_spec.json"), encoding="utf-8") as _f:
    _SPEC = json.load(_f)
_KEY = "activity_management"
_FEATURE = next((f for f in _SPEC.get("features", []) if f.get("key") == _KEY), {})


class TestAcceptance(AppTest):
    """每个 SRS action 必须真实实现（不得返回 501 动作未实现 / 404）。"""

    def _sample_body(self):
        out = {}
        for fld in _FEATURE.get("fields", []):
            name = fld.get("name")
            if not name:
                continue
            t = str(fld.get("type") or "text")
            out[name] = 1 if t == "number" else (True if t == "checkbox" else "test")
        return out

    def test_business_actions_implemented(self):
        actions = _FEATURE.get("actions") or []
        self.assertTrue(actions, "SRS 未声明任何业务动作")
        for act in actions:
            method = str(act.get("method") or "GET").upper()
            path = act.get("path") or ""
            self.assertTrue(path.startswith("/api/"), "非法动作路径: %s" % path)
            if method == "GET":
                query = {}
                for fld in _FEATURE.get("fields", []):
                    nm = fld.get("name")
                    if nm:
                        query[nm] = "1" if fld.get("type") == "number" else "test"
                status, data = call(method, path, query=query)
            else:
                status, data = call(method, path, self._sample_body())
            self.assertNotIn(status, (404, 501),
                             "%s %s 未实现或状态异常(status=%s): %s" % (method, path, status, data))

    def test_required_fields_rejected_when_missing(self):
        required = [f.get("name") for f in _FEATURE.get("fields", []) if f.get("required")]
        if not required:
            self.skipTest("本功能无必填字段")
        for act in _FEATURE.get("actions") or []:
            method = str(act.get("method") or "GET").upper()
            path = act.get("path") or ""
            if method == "GET":
                status, data = call(method, path, query={})
            else:
                status, data = call(method, path, {})
            self.assertGreaterEqual(
                status, 400,
                "%s %s 缺少必填字段不应成功(status=%s): %s" % (method, path, status, data))

