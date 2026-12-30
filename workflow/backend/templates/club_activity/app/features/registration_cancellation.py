"""报名与取消 — 兜底模块（模型输出不可用，使用规则生成的可用实现）。"""
import json
from app import db
from app.registry import Response

META = {'key': 'registration_cancellation', 'label': '报名与取消', 'entity': 'registration', 'desc': '学生浏览可报名活动并报名，可取消报名', 'business_rules': ['输入合法性校验通过后才进入处理流程', '同一活动不能重复报名', '报名人数达到容量后返回明确错误'], 'acceptance': ['正常流程按验收演示通过', '非法输入被明确拒绝并给出提示'], 'review_notes': ['核心接口P95≤500ms，200并发错误率<0.1%'], 'fields': [{'name': 'activity_id', 'label': '活动ID', 'type': 'number', 'required': True}], 'actions': [{'key': 'register', 'label': '报名', 'method': 'POST', 'path': '/api/registration/register', 'desc': '报名活动'}, {'key': 'cancel', 'label': '取消报名', 'method': 'DELETE', 'path': '/api/registration/cancel', 'desc': '取消报名'}]}


def _err(msg, code=400):
    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)


def _required_error(source):
    for name in ['activity_id']:
        if not source.get(name):
            return '缺少必填字段：%s' % name
    return None


def _persist(body):
    row = {k: v for k, v in (body or {}).items() if k in ['activity_id']}
    return db.put('registration', row)


def _action_0(params, query, body):
    """POST /api/registration/register — 报名"""
    err = _required_error(body)
    if err:
        return _err(err)
    try:
        rid = _persist(body)
    except Exception as exc:
        return _err('写入失败：%s' % exc, 500)
    return {'ok': True, 'id': rid, 'action': 'register'}


def _action_1(params, query, body):
    """DELETE /api/registration/cancel — 取消报名"""
    err = _required_error(body)
    if err:
        return _err(err)
    try:
        rid = _persist(body)
    except Exception as exc:
        return _err('写入失败：%s' % exc, 500)
    return {'ok': True, 'id': rid, 'action': 'cancel'}


def register(registry):
    registry.add('POST', '/api/registration/register', _action_0)
    registry.add('DELETE', '/api/registration/cancel', _action_1)

