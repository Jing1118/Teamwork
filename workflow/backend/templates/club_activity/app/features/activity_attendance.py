"""活动签到：仅已报名该活动的学生可签到，同一活动同一学号不重复签到。

提供：
  POST /api/attendance/check_in      {activity_id, student_id} → 签到
  POST /api/attendance/cancel_check_in {activity_id, student_id} → 取消签到
  GET  /api/attendance/list          [?activity_id=] → 签到记录列表
"""
import json
import time

from app import db
from app.registry import Response

META = {'key': 'activity_attendance', 'label': '活动签到', 'entity': 'attendance', 'desc': '已报名学生可在活动开始前完成签到', 'business_rules': ['仅已报名学生可签到', '同一活动不可重复签到'], 'acceptance': ['已报名学生签到成功', '未报名学生签到被明确拒绝'], 'review_notes': ['核心接口P95≤500ms，200并发错误率<0.1%'], 'fields': [{'name': 'activity_id', 'label': '活动ID', 'type': 'number', 'required': True}], 'actions': [{'key': 'check_in', 'label': '签到', 'method': 'POST', 'path': '/api/attendance/check_in', 'desc': '签到活动'}]}


def _err(msg, code=400):
    return Response(json.dumps({"ok": False, "error": msg}, ensure_ascii=False), status=code)


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _check_in(params, query, body):
    activity_id = _int((body or {}).get("activity_id"))
    student_id = str((body or {}).get("student_id") or "").strip()
    if activity_id is None or not student_id:
        return _err("缺少必填字段：activity_id / student_id")
    activity = db.first("activity", id=activity_id)
    if not activity:
        return _err("活动不存在（ID=%s）" % activity_id, 404)
    if str(activity.get("status") or "") in ("取消", "canceled", "已结束"):
        return _err("活动已取消或已结束，不能签到")
    reg = db.find("registration", activity_id=activity_id, student_id=student_id)
    if not reg:
        return _err("请先报名该活动再签到")
    exists = db.find("attendance", activity_id=activity_id, student_id=student_id)
    if exists:
        return _err("该活动已签到，无需重复签到")
    now = _now()
    rid = db.put("attendance", {"activity_id": activity_id, "student_id": student_id,
                                "checked_at": now})
    return {"ok": True, "id": rid, "action": "check_in", "checked_at": now}


def _cancel_check_in(params, query, body):
    activity_id = _int((body or {}).get("activity_id"))
    student_id = str((body or {}).get("student_id") or "").strip()
    if activity_id is None or not student_id:
        return _err("缺少必填字段：activity_id / student_id")
    rows = db.find("attendance", activity_id=activity_id, student_id=student_id)
    if not rows:
        return _err("未找到签到记录", 404)
    for r in rows:
        db.remove("attendance", r["id"])
    return {"ok": True, "action": "cancel_check_in", "removed": len(rows)}


def _list(params, query, body):
    filters = {}
    if query.get("activity_id"):
        aid = _int(query.get("activity_id"))
        if aid is not None:
            filters["activity_id"] = aid
    if query.get("student_id"):
        filters["student_id"] = str(query.get("student_id"))
    return {"ok": True, "items": db.find("attendance", **filters) if filters else db.all_rows("attendance")}


def register(registry):
    registry.add("POST", "/api/attendance/check_in", _check_in)
    registry.add("POST", "/api/attendance/cancel_check_in", _cancel_check_in)
    registry.add("GET", "/api/attendance/list", _list)
