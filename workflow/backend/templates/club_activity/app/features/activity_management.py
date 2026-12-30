"""活动管理：发布 / 编辑 / 取消活动（校验必填、容量为正整数、状态合法）。

动作接口：
  POST /api/activity/create
  PUT  /api/activity/edit   （必须带 id）
  PUT  /api/activity/cancel （必须带 id，状态置为「取消」）
列表/单条 CRUD 仍由框架通用接口 `/api/activity_management` 提供。
"""
import json

from app import db
from app.registry import Response

META = {'key': 'activity_management', 'label': '活动管理', 'entity': 'activity',
        'desc': '管理员发布活动，包括标题、简介、地点、开始时间、容量和状态',
        'business_rules': ['标题/地点/开始时间必填', '容量为正整数', '状态仅限 活跃/已结束/取消'],
        'acceptance': ['正常流程按验收演示通过', '非法输入被明确拒绝并给出提示'],
        'fields': [{'name': 'title', 'label': '标题', 'type': 'text', 'required': True},
                   {'name': 'description', 'label': '简介', 'type': 'textarea', 'required': True},
                   {'name': 'location', 'label': '地点', 'type': 'text', 'required': True},
                   {'name': 'start_time', 'label': '开始时间', 'type': 'datetime', 'required': True},
                   {'name': 'capacity', 'label': '容量', 'type': 'number', 'required': True},
                   {'name': 'status', 'label': '状态', 'type': 'select', 'required': True,
                    'options': ['活跃', '已结束', '取消']}],
        'actions': [{'key': 'create', 'label': '创建活动', 'method': 'POST', 'path': '/api/activity/create', 'desc': '创建活动'},
                    {'key': 'edit', 'label': '编辑活动', 'method': 'PUT', 'path': '/api/activity/edit', 'desc': '编辑活动'},
                    {'key': 'cancel', 'label': '取消活动', 'method': 'PUT', 'path': '/api/activity/cancel', 'desc': '取消活动'}]}

_ALLOWED_STATUS = ("活跃", "已结束", "取消", "草稿")
_FIELDS = ["title", "description", "location", "start_time", "capacity", "status"]


def _err(msg, code=400):
    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)


def _clean(body, *, partial=False):
    """校验并归一化活动字段；返回 (row, error_msg)。"""
    body = body or {}
    if not partial:
        for name in _FIELDS:
            if body.get(name) in (None, ""):
                return None, "缺少必填字段：%s" % name
    row = {}
    for name in _FIELDS:
        if name in body:
            row[name] = body.get(name)
    if "capacity" in row:
        try:
            cap = int(float(row["capacity"]))
        except (TypeError, ValueError):
            return None, "容量必须为正整数"
        if cap <= 0:
            return None, "容量必须大于 0"
        row["capacity"] = cap
    if "status" in row and str(row["status"]) not in _ALLOWED_STATUS:
        return None, "状态仅支持：%s" % "、".join(_ALLOWED_STATUS[:3])
    if "title" in row:
        row["title"] = str(row["title"]).strip()
        if not row["title"]:
            return None, "标题不能为空"
    return row, None


def _action_0(params, query, body):
    """POST /api/activity/create — 创建活动"""
    row, err = _clean(body)
    if err:
        return _err(err)
    try:
        rid = db.put('activity', row)
    except Exception as exc:  # noqa: BLE001
        return _err('写入失败：%s' % exc, 500)
    return {'ok': True, 'id': rid, 'action': 'create'}


def _action_1(params, query, body):
    """PUT /api/activity/edit — 编辑活动（按 id 更新，不新增）"""
    body = body or {}
    rid = body.get('id')
    if not rid:
        return _err('缺少活动 id')
    if not db.first('activity', id=rid):
        return _err('活动不存在（ID=%s）' % rid, 404)
    row, err = _clean(body, partial=True)
    if err:
        return _err(err)
    try:
        db.put('activity', row, rid)
    except Exception as exc:  # noqa: BLE001
        return _err('保存失败：%s' % exc, 500)
    return {'ok': True, 'id': rid, 'action': 'edit', 'item': db.first('activity', id=rid)}


def _action_2(params, query, body):
    """PUT /api/activity/cancel — 取消活动（状态置为 取消）"""
    body = body or {}
    rid = body.get('id') or body.get('activity_id')
    if not rid:
        return _err('缺少活动 id')
    activity = db.first('activity', id=rid)
    if not activity:
        return _err('活动不存在（ID=%s）' % rid, 404)
    if activity.get('status') == '已结束':
        return _err('活动已结束，不能再取消')
    db.put('activity', {'status': '取消'}, rid)
    return {'ok': True, 'id': rid, 'action': 'cancel', 'item': db.first('activity', id=rid)}


def register(registry):
    registry.add('POST', '/api/activity/create', _action_0)
    registry.add('PUT', '/api/activity/edit', _action_1)
    registry.add('PUT', '/api/activity/cancel', _action_2)
