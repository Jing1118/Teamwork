"""报名与取消：状态校验、查重、容量校验（并发安全）、取消后释放名额。"""
import json
import threading

from app import db
from app.registry import Response

META = {'key': 'sign_up_cancel', 'label': '报名与取消', 'entity': 'registration',
        'desc': '学生报名参加活动，支持取消报名',
        'business_rules': ['同一活动不能重复报名', '报名人数达到容量后返回明确错误',
                           '活动开始前可以取消报名，取消后名额自动释放'],
        'acceptance': ['正常流程按验收演示通过', '非法输入被明确拒绝并给出提示'],
        'fields': [{'name': 'activity_id', 'label': '活动ID', 'type': 'number', 'required': True}],
        'actions': [{'key': 'sign_up', 'label': '报名', 'method': 'POST', 'path': '/api/registration/sign_up', 'desc': '学生报名参加活动'},
                    {'key': 'cancel_sign_up', 'label': '取消报名', 'method': 'POST', 'path': '/api/registration/cancel_sign_up', 'desc': '学生取消已报名的活动'}]}

_LOCK = threading.RLock()


def _err(msg, code=400):
    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)


def _required_error(source):
    for name in ['activity_id']:
        if not source.get(name):
            return '缺少必填字段：%s' % name
    return None


def _action_0(params, query, body):
    """POST /api/registration/sign_up — 报名（状态 + 查重 + 容量校验）"""
    body = body or {}
    err = _required_error(body)
    if err:
        return _err(err)
    student_id = str(body.get('student_id') or '').strip()
    if not student_id:
        return _err('缺少必填字段：student_id')
    try:
        aid = int(float(body.get('activity_id')))
    except (TypeError, ValueError):
        return _err('activity_id 必须为数字')
    try:
        with _LOCK:
            activity = db.first('activity', id=aid)
            if not activity:
                return _err('活动不存在：%s' % aid, 404)
            status = str(activity.get('status') or '').strip()
            if status in ('取消', 'canceled'):
                return _err('活动已取消，不能再报名')
            if status != '活跃':
                return _err('活动当前状态为「%s」，仅「活跃」状态可报名' % (status or '未知'))
            dup = db.find('registration', activity_id=aid, student_id=student_id)
            if dup:
                return _err('同一活动不能重复报名')
            capacity = activity.get('capacity')
            count = len(db.find('registration', activity_id=aid))
            if capacity is not None and str(capacity) != '' and count >= int(float(capacity)):
                return _err('报名人数已达容量上限（%s），无法报名' % int(float(capacity)))
            rid = db.put('registration', {'activity_id': aid, 'student_id': student_id})
            remaining = None if capacity in (None, '') else max(0, int(float(capacity)) - count - 1)
        return {'ok': True, 'id': rid, 'action': 'sign_up', 'remaining': remaining}
    except Exception as exc:  # noqa: BLE001
        return _err('报名失败：%s' % exc, 500)


def _action_1(params, query, body):
    """POST /api/registration/cancel_sign_up — 取消报名并释放名额"""
    body = body or {}
    err = _required_error(body)
    if err:
        return _err(err)
    student_id = str(body.get('student_id') or '').strip()
    if not student_id:
        return _err('缺少必填字段：student_id')
    try:
        aid = int(float(body.get('activity_id')))
    except (TypeError, ValueError):
        return _err('activity_id 必须为数字')
    try:
        with _LOCK:
            rows = db.find('registration', activity_id=aid, student_id=student_id)
            if not rows:
                return _err('未找到对应报名记录', 404)
            for row in rows:
                db.remove('registration', row['id'])
        return {'ok': True, 'action': 'cancel_sign_up', 'released': len(rows)}
    except Exception as exc:  # noqa: BLE001
        return _err('取消报名失败：%s' % exc, 500)


def register(registry):
    registry.add('POST', '/api/registration/sign_up', _action_0)
    registry.add('POST', '/api/registration/cancel_sign_up', _action_1)
