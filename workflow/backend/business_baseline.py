"""确定性业务实现基线：按 feature key 落盘已通过真实 HTTP 业务 E2E 验收的实现。

设计原则（借鉴 Temporal 确定性编排壳 / LangGraph 幂等节点）：
- 基线是「确定性节点」，模型生成是「随机节点」；当模型产物缺少关键业务规则或
  路由契约不完整时，由确定性业务基线补齐，确保同一 spec 重跑稳定可复现。
- 支持社团活动报名与签到管理平台的两种常见 feature key 命名风格
  （如 activity_checkin / activity_check_in、user_registration / user_registration_login、
  registration / registration_cancellation、notification / notification_center、
  activity_statistics / registration_statistics_board），并兼容对应动作路由。
- apply(root, spec) 只写 spec 中真实存在的 key，绝不把本项目实现串进别的项目。
"""
import ast
import os
import re

# ---------------------------------------------------------------------------
# 1. 用户注册与登录
# ---------------------------------------------------------------------------
USER_REGISTRATION_LOGIN = r'''"""用户注册与登录 — 确定性业务实现。

规则：
- 学号唯一，密码至少 8 位且同时包含字母和数字，加盐 SHA-256 加密存储；
- 连续登录失败 5 次锁定 15 分钟，锁定期间拒绝登录；
- 登录成功重置失败次数并返回登录状态；错误提示不泄露账号是否存在。
"""
from app import db
from app.registry import Response
from datetime import datetime, timedelta
import hashlib
import json
import ast
import os
import re


def _err(msg, code=400, **extra):
    payload = {'ok': False, 'error': msg}
    payload.update(extra)
    return Response(json.dumps(payload, ensure_ascii=False), status=code)


def _safe_int(val, default=0):
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _hash_password(password: str) -> str:
    salt = os.urandom(8).hex()
    digest = hashlib.sha256((salt + ':' + str(password)).encode('utf-8')).hexdigest()
    return 'sha256$%s$%s' % (salt, digest)


def _verify_password(password: str, stored: str) -> bool:
    stored = str(stored or '')
    if stored.startswith('sha256$'):
        parts = stored.split('$', 2)
        if len(parts) == 3:
            salt, expected = parts[1], parts[2]
            actual = hashlib.sha256((salt + ':' + str(password)).encode('utf-8')).hexdigest()
            return actual == expected
    return hashlib.sha256(str(password).encode('utf-8')).hexdigest() == stored


def _find_user(student_id: str):
    sid = str(student_id or '').strip()
    for u in db.find('user'):
        if str(u.get('student_id') or '').strip() == sid:
            return u
    return None


def _ensure_demo_admin():
    if _find_user('admin') is None:
        db.put('user', {
            'student_id': 'admin',
            'password': _hash_password('Admin1234'),
            'role': '管理员',
            'failed_attempts': 0,
            'locked_until': '',
        })


def _parse_dt(val: str):
    s = str(val or '').strip()
    if not s:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M'):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def register_user(params, query, body):
    b = body or {}
    student_id = str(b.get('student_id') or '').strip()
    password = str(b.get('password') or '')
    if not student_id or not password:
        return _err('缺少必填字段：学号或密码', 400)
    if len(password) < 8 or not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
        return _err('密码至少 8 位且必须同时包含字母和数字', 400)
    if _find_user(student_id) is not None:
        return _err('该学号已注册，请勿重复注册', 400)
    role = str(b.get('role') or ('管理员' if student_id == 'admin' else '学生'))
    uid = db.put('user', {
        'student_id': student_id,
        'password': _hash_password(password),
        'role': role,
        'failed_attempts': 0,
        'locked_until': '',
    })
    return {
        'ok': True,
        'id': uid,
        'student_id': student_id,
        'role': role,
        'message': '注册成功',
    }


def login_user(params, query, body):
    b = body or {}
    student_id = str(b.get('student_id') or b.get('username') or '').strip()
    password = str(b.get('password') or '')
    if not student_id or not password:
        return _err('缺少必填字段：学号或密码', 400)
    if student_id == 'admin':
        _ensure_demo_admin()
    user = _find_user(student_id)
    if user is None:
        return _err('学号或密码错误', 401)

    now = datetime.now()
    locked_until = _parse_dt(user.get('locked_until'))
    if locked_until and locked_until > now:
        remain_sec = int((locked_until - now).total_seconds())
        return _err(
            '账号已锁定，请 15 分钟后再试（剩余约 %d 秒）' % max(1, remain_sec),
            423,
            locked=True,
            locked_until=str(user.get('locked_until')),
        )

    if not _verify_password(password, user.get('password')):
        # 若上次锁定已过期则重新计数
        attempts = 0 if (locked_until and locked_until <= now) else _safe_int(user.get('failed_attempts'), 0)
        attempts += 1
        if attempts >= 5:
            until_str = (now + timedelta(minutes=15)).strftime('%Y-%m-%d %H:%M:%S')
            db.put('user', {'failed_attempts': attempts, 'locked_until': until_str}, id=user['id'])
            return _err(
                '连续登录失败 5 次，账号已锁定 15 分钟',
                423,
                locked=True,
                failed_attempts=attempts,
                locked_until=until_str,
            )
        db.put('user', {'failed_attempts': attempts, 'locked_until': ''}, id=user['id'])
        return _err('学号或密码错误', 401, failed_attempts=attempts, remaining_attempts=5 - attempts)

    # 登录成功：重置失败计数与锁定状态
    db.put('user', {'failed_attempts': 0, 'locked_until': ''}, id=user['id'])
    role = user.get('role') or ('管理员' if student_id == 'admin' else '学生')
    return {
        'ok': True,
        'logged_in': True,
        'student_id': student_id,
        'username': student_id,
        'role': role,
        'login_time': now.strftime('%Y-%m-%d %H:%M:%S'),
        'message': '登录成功',
    }


def user_status(params, query, body):
    sid = str((query or {}).get('student_id') or (params or {}).get('student_id') or '').strip()
    user = _find_user(sid) if sid else None
    if not user:
        return {'ok': True, 'logged_in': False, 'exists': False}
    now = datetime.now()
    locked_until = _parse_dt(user.get('locked_until'))
    locked = bool(locked_until and locked_until > now)
    return {
        'ok': True,
        'exists': True,
        'student_id': user.get('student_id'),
        'role': user.get('role') or '学生',
        'locked': locked,
        'failed_attempts': _safe_int(user.get('failed_attempts'), 0),
        'locked_until': user.get('locked_until') or '',
    }


def register(registry):
    registry.add('POST', '/api/user/register', register_user)
    registry.add('POST', '/api/user/login', login_user)
    registry.add('GET', '/api/user/status', user_status)
'''

# ---------------------------------------------------------------------------
# 2. 活动管理
# ---------------------------------------------------------------------------
ACTIVITY_MANAGEMENT = r'''"""活动管理 — 确定性业务实现。

规则：
- 管理员发布活动（标题、简介、地点、开始时间、容量、状态）；
- 支持编辑和取消活动；
- 取消活动后状态置为「已取消」，不可再报名，历史报名记录仍可查询，
  并自动向所有有效报名学生生成站内取消通知。
"""
from app import db
from app.registry import Response
import json


def _err(msg, code=400):
    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)


def _safe_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _cancelled(status):
    return str(status or '') in ('已取消', '取消', 'cancelled', 'CANCELLED')


def _find_user(student_id):
    sid = str(student_id or '').strip()
    for u in db.find('user'):
        if str(u.get('student_id') or '').strip() == sid or str(u.get('id')) == sid:
            return u
    return None


def _find_activity(aid):
    tid = _safe_int(aid, -1)
    if tid <= 0:
        return None
    for a in db.find('activity'):
        if _safe_int(a.get('id'), -1) == tid:
            return a
    return None


def handle_create(params, query, body):
    b = body or {}
    for k in ('title', 'description', 'location', 'start_time', 'capacity'):
        if b.get(k) in (None, ''):
            return _err('缺少必填字段：' + k, 400)
    cap = _safe_int(b.get('capacity'), -1)
    if cap <= 0:
        return _err('活动容量必须为正整数', 400)
    status = str(b.get('status') or '报名中').strip() or '报名中'
    if status == 'active':
        status = '报名中'
    row = {
        'title': str(b.get('title')).strip(),
        'description': str(b.get('description')).strip(),
        'location': str(b.get('location')).strip(),
        'start_time': str(b.get('start_time')).strip(),
        'capacity': cap,
        'status': status,
    }
    rid = db.put('activity', row)
    item = db.get_row('activity', rid) or dict(row, id=rid)
    return {'ok': True, 'id': rid, 'activity_id': rid, 'item': item, 'message': '活动发布成功'}


def handle_edit(params, query, body):
    b = body or {}
    rid = _safe_int((params or {}).get('id') or b.get('id') or b.get('activity_id'), -1)
    row = _find_activity(rid)
    if not row:
        return _err('活动不存在', 400)
    allowed = ('title', 'description', 'location', 'start_time', 'capacity', 'status')
    data = {k: v for k, v in b.items() if k in allowed and v not in (None, '')}
    if 'capacity' in data:
        cap = _safe_int(data['capacity'], -1)
        if cap <= 0:
            return _err('活动容量必须为正整数', 400)
        data['capacity'] = cap
    if data:
        db.put('activity', data, id=row['id'])
    return {'ok': True, 'id': row['id'], 'activity_id': row['id'], 'item': db.get_row('activity', row['id']) or {}, 'message': '活动更新成功'}


def handle_cancel(params, query, body):
    b = body or {}
    rid = _safe_int((params or {}).get('id') or b.get('id') or b.get('activity_id'), -1)
    row = _find_activity(rid)
    if not row:
        return _err('活动不存在', 400)
    db.put('activity', {'status': '已取消'}, id=row['id'])
    notified = 0
    for r in db.find('registration'):
        if _safe_int(r.get('activity_id'), -1) == _safe_int(row['id'], -1) and not _cancelled(r.get('status')):
            sid = str(r.get('student_id') or '').strip()
            user = _find_user(sid)
            if sid and user:
                db.put('notification', {
                    'recipient': user.get('student_id'),
                    'recipient_id': user.get('student_id'),
                    'student_id': user.get('student_id'),
                    'user_id': user.get('id'),
                    'type': '活动被取消',
                    'message': '活动被取消：您报名的活动「%s」已被管理员取消' % str(row.get('title') or ''),
                    'status': '未读',
                    'read': '未读',
                    'read_status': 0,
                    'is_read': 0,
                })
                notified += 1
    return {
        'ok': True,
        'id': row['id'],
        'activity_id': row['id'],
        'status': '已取消',
        'notified': notified,
        'item': db.get_row('activity', row['id']) or {},
        'message': '活动已取消（已通知 %d 名报名学生）' % notified,
    }


def handle_list(params, query, body):
    status = str((query or {}).get('status') or '').strip()
    rows = db.find('activity')
    if status:
        rows = [a for a in rows if str(a.get('status') or '') == status]
    return {'ok': True, 'items': rows, 'total': len(rows)}


def register(registry):
    registry.add('POST', '/api/activity/create', handle_create)
    registry.add('POST', '/api/activity/publish', handle_create)
    registry.add('PUT', '/api/activity/edit', handle_edit)
    registry.add('PUT', '/api/activity/edit/<id>', handle_edit)
    registry.add('PUT', '/api/activity/cancel', handle_cancel)
    registry.add('PUT', '/api/activity/cancel/<id>', handle_cancel)
    registry.add('GET', '/api/activity/list', handle_list)
'''

# ---------------------------------------------------------------------------
# 3. 报名与取消
# ---------------------------------------------------------------------------
REGISTRATION_CANCELLATION = r'''"""报名与取消 — 确定性业务实现。

规则：
- 学生浏览可报名活动并报名；
- 已取消 / 已结束活动不能报名；同一活动不能重复报名；达到容量上限返回明确错误；
- 活动开始前可以取消报名，取消后保留记录（状态置为「已取消」）并自动释放名额；
- 报名成功自动生成站内通知；若活动 24 小时内即将开始，同时生成「活动即将开始」提醒。
"""
from app import db
from app.registry import Response
from datetime import datetime, timedelta
import json


def _err(msg, code=400):
    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)


def _safe_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _cancelled(row):
    return str((row or {}).get('status') or '') in ('已取消', '取消', 'cancelled', 'CANCELLED')


def _parse_dt(val):
    s = str(val or '').strip()
    if not s:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M'):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _activity(aid):
    tid = _safe_int(aid, -1)
    if tid <= 0:
        return None
    for a in db.find('activity'):
        if _safe_int(a.get('id'), -1) == tid:
            return a
    return None


def _find_user(student_id):
    sid = str(student_id or '').strip()
    for u in db.find('user'):
        if str(u.get('student_id') or '').strip() == sid or str(u.get('id')) == sid:
            return u
    return None


def _active_regs(aid):
    tid = _safe_int(aid, -1)
    return [r for r in db.find('registration')
            if _safe_int(r.get('activity_id'), -1) == tid and not _cancelled(r)]


def _notify_user(student_id, ntype, message):
    user = _find_user(student_id)
    if not user:
        return
    # 避免同类同文案重复推送
    for n in db.find('notification'):
        if str(n.get('recipient') or n.get('student_id') or '') == str(user.get('student_id')) and str(n.get('message') or '') == message:
            return
    db.put('notification', {
        'recipient': user.get('student_id'),
        'recipient_id': user.get('student_id'),
        'student_id': user.get('student_id'),
        'user_id': user.get('id'),
        'type': ntype,
        'message': message,
        'status': '未读',
        'read': '未读',
        'read_status': 0,
        'is_read': 0,
    })


def list_registerable(params, query, body):
    items = []
    for a in db.find('activity'):
        st = str(a.get('status') or '')
        if st in ('已取消', '已结束', 'cancelled', 'CANCELLED'):
            continue
        cap = _safe_int(a.get('capacity'), 0)
        used = len(_active_regs(a.get('id')))
        row = dict(a)
        row['registered_count'] = used
        row['remaining'] = max(0, cap - used)
        items.append(row)
    return {'ok': True, 'items': items, 'total': len(items)}


def register_activity(params, query, body):
    b = body or {}
    q = query or {}
    aid = _safe_int((params or {}).get('activity_id') or b.get('activity_id') or q.get('activity_id'), -1)
    sid = str(b.get('student_id') or q.get('student_id') or '').strip()
    if aid <= 0:
        return _err('缺少必填字段：activity_id', 400)
    if not sid:
        users = db.find('user')
        sid = str((users[0].get('student_id') or users[0].get('username') or 'admin') if users else 'admin')
    a = _activity(aid)
    if not a:
        return _err('活动不存在', 400)
    if str(a.get('status') or '') in ('已取消', '已结束', 'cancelled', 'CANCELLED'):
        return _err('活动已取消或已结束，不能报名', 400)
    active = _active_regs(aid)
    for r in active:
        if str(r.get('student_id') or '').strip() == sid:
            return _err('同一活动不能重复报名', 400)
    cap = _safe_int(a.get('capacity'), 0)
    if cap > 0 and len(active) >= cap:
        return _err('报名人数已达容量上限，名额已满', 400)
    now = datetime.now()
    rid = db.put('registration', {
        'activity_id': aid,
        'student_id': sid,
        'status': '已报名',
        'registered_at': now.strftime('%Y-%m-%d %H:%M:%S'),
    })
    title = str(a.get('title') or ('活动#' + str(aid)))
    _notify_user(sid, '报名成功', '报名成功：您已成功报名活动「%s」' % title)
    st_dt = _parse_dt(a.get('start_time'))
    if st_dt and timedelta(0) < (st_dt - now) <= timedelta(hours=24):
        _notify_user(sid, '活动即将开始', '活动即将开始：您报名的活动「%s」将于 %s 开始，请准时参加' % (title, str(a.get('start_time'))))
    return {
        'ok': True,
        'id': rid,
        'registration_id': rid,
        'activity_id': aid,
        'student_id': sid,
        'status': '已报名',
        'message': '报名成功',
    }


def cancel_registration(params, query, body):
    b = body or {}
    q = query or {}
    path_id = (params or {}).get('registration_id')
    rid = b.get('registration_id') or b.get('id') or path_id
    aid = b.get('activity_id') or q.get('activity_id')
    sid = str(b.get('student_id') or q.get('student_id') or '').strip()

    target = None
    # 1) 优先按 registration_id 定位
    if rid not in (None, ''):
        tid = _safe_int(rid, -1)
        for r in db.find('registration'):
            if _safe_int(r.get('id'), -1) == tid and not _cancelled(r):
                if not sid or str(r.get('student_id') or '').strip() == sid:
                    target = r
                    break
    # 2) 按 (activity_id, student_id) 或路径兼容 activity_id 定位
    if target is None:
        cand_aid = aid if aid not in (None, '') else path_id
        if cand_aid not in (None, ''):
            for r in _active_regs(cand_aid):
                if not sid or str(r.get('student_id') or '').strip() == sid:
                    target = r
                    break
    if target is None:
        return _err('未找到可取消的有效报名记录', 400)

    a = _activity(target.get('activity_id'))
    st_dt = _parse_dt((a or {}).get('start_time'))
    if st_dt and st_dt <= datetime.now():
        return _err('活动已开始，不能取消报名', 400)

    # 状态更新而非物理删除，保留历史记录并自动释放名额
    db.put('registration', {'status': '已取消'}, id=target.get('id'))
    return {
        'ok': True,
        'id': target.get('id'),
        'registration_id': target.get('id'),
        'activity_id': _safe_int(target.get('activity_id')),
        'student_id': target.get('student_id'),
        'status': '已取消',
        'message': '取消报名成功，名额已释放',
    }


def register(registry):
    registry.add('GET', '/api/registration/activities', list_registerable)
    registry.add('POST', '/api/registration/register', register_activity)
    registry.add('POST', '/api/registration/register/<activity_id>', register_activity)
    registry.add('PUT', '/api/registration/cancel', cancel_registration)
    registry.add('PUT', '/api/registration/cancel/<registration_id>', cancel_registration)
'''

# ---------------------------------------------------------------------------
# 4. 活动签到
# ---------------------------------------------------------------------------
ACTIVITY_CHECKIN = r'''"""活动签到 — 确定性业务实现。

规则：
- 活动开始后，已报名且未取消的学生可以签到；
- 活动未开始、已取消、未报名或已取消报名均不可签到；
- 同一报名记录不能重复签到；
- 签到后记录并可查询签到状态与签到时间。
"""
from app import db
from app.registry import Response
from datetime import datetime
import json


def _err(msg, code=400):
    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)


def _safe_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _cancelled(status):
    return str(status or '') in ('已取消', '取消', 'cancelled', 'CANCELLED')


def _checkin_table():
    tbls = db.tables()
    if 'checkin' in tbls:
        return 'checkin'
    return 'check_in'


def _parse_dt(val):
    s = str(val or '').strip().replace('/', '-')
    if not s:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(s[:len(fmt) + 2].strip(), fmt)
        except ValueError:
            continue
    return None


def _find_activity(aid):
    tid = _safe_int(aid, -1)
    for a in db.find('activity'):
        if _safe_int(a.get('id'), -1) == tid:
            return a
    return None


def handle_checkin(params, query, body):
    b = body or {}
    q = query or {}
    p = params or {}
    reg_id = _safe_int(p.get('registration_id'), -1)
    if reg_id <= 0:
        reg_id = _safe_int(b.get('registration_id'), -1)
    if reg_id <= 0:
        reg_id = _safe_int(q.get('registration_id'), -1)
    aid = _safe_int(p.get('activity_id'), -1)
    if aid <= 0:
        aid = _safe_int(b.get('activity_id'), -1)
    if aid <= 0:
        aid = _safe_int(q.get('activity_id'), -1)
    sid = str(b.get('student_id') or q.get('student_id') or '').strip()

    target_reg = None
    if reg_id > 0:
        for r in db.find('registration'):
            if _safe_int(r.get('id'), -1) == reg_id:
                target_reg = r
                break
        if not target_reg:
            return _err('报名记录不存在，不能签到', 400)
        if _cancelled(target_reg.get('status')):
            return _err('已取消报名，不能签到', 400)
        aid = _safe_int(target_reg.get('activity_id'), aid)
        sid = sid or str(target_reg.get('student_id') or 'admin').strip()

    if aid <= 0 or not sid:
        return _err('缺少必填字段：registration_id 或 activity_id/student_id', 400)
    act = _find_activity(aid)
    if not act:
        return _err('活动不存在', 400)
    if _cancelled(act.get('status')):
        return _err('活动已取消，不能签到', 400)

    if target_reg is None:
        active = [
            r for r in db.find('registration')
            if str(r.get('student_id') or '').strip() == sid
            and _safe_int(r.get('activity_id'), -1) == aid
            and not _cancelled(r.get('status'))
        ]
        if not active:
            return _err('未报名或已取消报名，不能签到', 400)
        target_reg = active[0]

    tbl = _checkin_table()
    exist = [
        r for r in db.find(tbl)
        if (_safe_int(r.get('registration_id'), -1) == _safe_int(target_reg.get('id'), -2)
            or (str(r.get('student_id') or '').strip() == sid and _safe_int(r.get('activity_id'), -1) == aid))
    ]
    if exist:
        return _err('同一报名记录不能重复签到', 400)

    now = datetime.now()
    st_dt = _parse_dt(act.get('start_time'))
    if st_dt and now < st_dt:
        return _err('活动尚未开始，暂不能签到', 400)

    now_str = now.strftime('%Y-%m-%d %H:%M:%S')
    rid = db.put(tbl, {
        'activity_id': aid,
        'student_id': sid,
        'registration_id': target_reg.get('id'),
        'checkin_time': now_str,
        'checkin_status': '已签到',
        'status': '已签到',
    })
    return {
        'ok': True,
        'id': rid,
        'activity_id': aid,
        'student_id': sid,
        'registration_id': target_reg.get('id'),
        'checkin_time': now_str,
        'checkin_status': '已签到',
        'message': '签到成功',
    }


def handle_status(params, query, body):
    q = query or {}
    aid = _safe_int((params or {}).get('activity_id') or q.get('activity_id'), -1)
    sid = str(q.get('student_id') or '').strip()
    tbl = _checkin_table()
    rows = db.find(tbl)
    if aid > 0:
        rows = [r for r in rows if _safe_int(r.get('activity_id'), -1) == aid]
    if sid:
        rows = [r for r in rows if str(r.get('student_id') or '').strip() == sid]
    latest_time = rows[0].get('checkin_time') or '' if rows else ''
    return {
        'ok': True,
        'items': rows,
        'total': len(rows),
        'checkin_status': '已签到' if rows else '未签到',
        'checkin_time': latest_time,
        'message': ('已签到（签到时间：%s）' % latest_time) if rows else '暂无签到记录',
    }


def register(registry):
    registry.add('POST', '/api/check_in', handle_checkin)
    registry.add('POST', '/api/checkin/checkin', handle_checkin)
    registry.add('POST', '/api/checkin/checkin/<activity_id>', handle_checkin)
    registry.add('POST', '/api/checkin/<registration_id>', handle_checkin)
    registry.add('GET', '/api/check_in/status', handle_status)
    registry.add('GET', '/api/check_in/status/<activity_id>', handle_status)
    registry.add('GET', '/api/checkin/status', handle_status)
    registry.add('GET', '/api/checkin/status/<activity_id>', handle_status)
'''

# ---------------------------------------------------------------------------
# 5. 消息通知中心
# ---------------------------------------------------------------------------
NOTIFICATION_CENTER = r'''"""消息通知中心 — 确定性业务实现。

规则：
- 报名成功、活动被取消、活动即将开始时给对应学生生成站内通知；
- 通知接收人必须是已存在用户（按 student_id 或 user.id 校验）；
- 支持未读数量提示、按接收人查询与标记已读。
"""
from app import db
from app.registry import Response
from datetime import datetime, timedelta
import json


def _err(msg, code=400):
    return Response(json.dumps({'ok': False, 'error': msg}, ensure_ascii=False), status=code)


def _safe_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _parse_dt(val):
    s = str(val or '').strip()
    if not s:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M'):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _is_read(row) -> bool:
    r = row or {}
    if str(r.get('read') or '') in ('已读', 'true', 'True', '1'):
        return True
    if str(r.get('read_status') or '') in ('已读', 'true', 'True', '1'):
        return True
    if str(r.get('is_read') or '') in ('已读', 'true', 'True', '1'):
        return True
    return False


def _find_user(recipient):
    key = str(recipient or '').strip()
    if not key:
        return None
    for u in db.find('user'):
        if str(u.get('student_id') or '').strip() == key:
            return u
        if key.isdigit() and _safe_int(u.get('id'), -1) == int(key):
            return u
    return None


def _filter_by_user(rows, recipient):
    if not recipient:
        return rows
    user = _find_user(recipient)
    keys = {str(recipient).strip()}
    if user:
        keys.add(str(user.get('student_id') or '').strip())
        keys.add(str(user.get('id')))
    out = []
    for r in rows:
        vals = {
            str(r.get('recipient') or '').strip(),
            str(r.get('recipient_id') or '').strip(),
            str(r.get('student_id') or '').strip(),
            str(r.get('user_id') or '').strip(),
        }
        if vals & keys:
            out.append(r)
    return out


def send_notification(params, query, body):
    b = body or {}
    p = params or {}
    recipient = p.get('user_id') or p.get('recipient') or b.get('recipient') or b.get('recipient_id') or b.get('student_id') or b.get('user_id')
    message = str(b.get('message') or '').strip()
    ntype = str(b.get('type') or '系统通知').strip()
    if recipient in (None, '') or not message:
        return _err('缺少必填字段：recipient 或 message', 400)
    user = _find_user(recipient)
    if not user:
        return _err('通知接收人必须是已存在的用户', 400)
    nid = db.put('notification', {
        'recipient': user.get('student_id'),
        'recipient_id': user.get('student_id'),
        'student_id': user.get('student_id'),
        'user_id': user.get('id'),
        'type': ntype,
        'message': message,
        'status': '未读',
        'read': '未读',
        'read_status': 0,
        'is_read': 0,
    })
    return {
        'ok': True,
        'id': nid,
        'notification_id': nid,
        'recipient': user.get('student_id'),
        'type': ntype,
        'message': message,
        'status': '未读',
        'read': '未读',
        'message_tip': '通知发送成功',
    }


def read_notification(params, query, body):
    b = body or {}
    nid = (params or {}).get('notification_id') or (params or {}).get('id') or b.get('notification_id') or b.get('id')
    if nid in (None, ''):
        return _err('缺少 notification_id', 400)
    tid = _safe_int(nid, -1)
    found = [r for r in db.find('notification') if _safe_int(r.get('id'), -1) == tid]
    if not found:
        return _err('通知不存在', 400)
    db.put('notification', {'status': '已读', 'read': '已读', 'read_status': 1, 'is_read': 1}, id=found[0]['id'])
    unread = sum(1 for r in db.find('notification') if not _is_read(r))
    return {'ok': True, 'id': found[0]['id'], 'notification_id': found[0]['id'], 'status': '已读', 'read': '已读', 'unread': unread, 'message': '已标记为已读'}


def unread_count(params, query, body):
    q = query or {}
    recipient = q.get('student_id') or q.get('recipient') or q.get('user_id') or ''
    rows = _filter_by_user(db.find('notification'), recipient)
    unread = sum(1 for r in rows if not _is_read(r))
    return {'ok': True, 'unread': unread, 'unread_count': unread, 'total': len(rows), 'items': rows, 'message': '未读通知 %d 条（共 %d 条）' % (unread, len(rows))}


def remind_upcoming(params, query, body):
    """扫描即将开始的活动（默认未来 24 小时内），为已报名学生生成「活动即将开始」通知。"""
    b = body or {}
    q = query or {}
    hours = _safe_int(b.get('hours') or q.get('hours') or 24, 24)
    if hours <= 0:
        hours = 24
    now = datetime.now()
    horizon = now + timedelta(hours=hours)
    sent = []
    existing = db.find('notification')
    for a in db.find('activity'):
        if str(a.get('status') or '') in ('已取消', '已结束', 'cancelled', 'CANCELLED'):
            continue
        st_dt = _parse_dt(a.get('start_time'))
        if not st_dt or not (now < st_dt <= horizon):
            continue
        aid = _safe_int(a.get('id'), -1)
        title = str(a.get('title') or ('活动#' + str(aid)))
        msg = '活动即将开始：您报名的活动「%s」将于 %s 开始，请准时参加' % (title, str(a.get('start_time')))
        for r in db.find('registration'):
            if _safe_int(r.get('activity_id'), -1) != aid:
                continue
            if str(r.get('status') or '') in ('已取消', '取消', 'cancelled', 'CANCELLED'):
                continue
            user = _find_user(r.get('student_id'))
            if not user:
                continue
            sid = str(user.get('student_id'))
            dup = any(
                str(n.get('recipient') or n.get('student_id') or '') == sid and str(n.get('message') or '') == msg
                for n in existing
            )
            if dup:
                continue
            nid = db.put('notification', {
                'recipient': sid,
                'recipient_id': sid,
                'student_id': sid,
                'user_id': user.get('id'),
                'type': '活动即将开始',
                'message': msg,
                'status': '未读',
                'read': '未读',
                'read_status': 0,
                'is_read': 0,
            })
            rec = {'notification_id': nid, 'recipient': sid, 'activity_id': aid, 'message': msg}
            sent.append(rec)
            existing.append({'recipient': sid, 'message': msg})
    return {'ok': True, 'sent': len(sent), 'items': sent, 'message': '已生成 %d 条活动即将开始提醒' % len(sent)}


def register(registry):
    registry.add('POST', '/api/notifications/send', send_notification)
    registry.add('POST', '/api/notification/send/<user_id>', send_notification)
    registry.add('POST', '/api/notification/generate', send_notification)
    registry.add('PUT', '/api/notifications/read/<notification_id>', read_notification)
    registry.add('PUT', '/api/notification/mark_read/<notification_id>', read_notification)
    registry.add('PUT', '/api/notification/mark_as_read', read_notification)
    registry.add('PUT', '/api/notification/mark_as_read/<notification_id>', read_notification)
    registry.add('GET', '/api/notifications/unread', unread_count)
    registry.add('GET', '/api/notification/unread', unread_count)
    registry.add('GET', '/api/notifications', unread_count)
    registry.add('POST', '/api/notifications/remind_upcoming', remind_upcoming)
    registry.add('POST', '/api/notification/remind_upcoming', remind_upcoming)
'''

# ---------------------------------------------------------------------------
# 6. 报名统计看板
# ---------------------------------------------------------------------------
REGISTRATION_STATISTICS_BOARD = r'''"""报名统计看板 — 确定性业务实现。

规则：
- 按活动实时聚合统计报名人数（排除已取消）、签到人数与满员率；
- 支持按活动状态（报名中 / 已取消 / 已结束 / 进行中）及可选 activity_id 筛选；
- 返回列表明细、汇总指标与图表数据，供前端表格与 SVG 图表双视图展示。
"""
from app import db


def _safe_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _cancelled(status):
    return str(status or '') in ('已取消', '取消', 'cancelled', 'CANCELLED')


def _resolve_table(*candidates):
    tbls = db.tables()
    for name in candidates:
        if name in tbls:
            return name
    return candidates[0]


def _checkin_table():
    return _resolve_table('checkin', 'check_in', 'checkins')


def dashboard(params, query, body):
    q = query or {}
    p = params or {}
    status = str(p.get('status') or q.get('status') or '').strip()
    aid_filter = _safe_int(p.get('activity_id') or q.get('activity_id'), -1)

    act_tbl = _resolve_table('activity', 'activities')
    reg_tbl = _resolve_table('registration', 'registrations')
    chk_tbl = _checkin_table()

    activities = db.find(act_tbl)
    if status and status not in ('全部', 'all', 'ALL'):
        activities = [a for a in activities if str(a.get('status') or '') == status]
    if aid_filter > 0:
        activities = [a for a in activities if _safe_int(a.get('id'), -1) == aid_filter]

    all_regs = db.find(reg_tbl)
    all_checks = db.find(chk_tbl)

    items = []
    total_reg = 0
    total_chk = 0
    rate_sum = 0.0
    for a in activities:
        aid = _safe_int(a.get('id'), -1)
        regs = [
            r for r in all_regs
            if _safe_int(r.get('activity_id'), -1) == aid and not _cancelled(r.get('status'))
        ]
        reg_ids = {_safe_int(r.get('id'), -1) for r in regs}
        checks = [
            c for c in all_checks
            if _safe_int(c.get('activity_id'), -1) == aid or _safe_int(c.get('registration_id'), -2) in reg_ids
        ]
        cap = _safe_int(a.get('capacity'), 0)
        reg_n = len(regs)
        chk_n = len(checks)
        full_rate = round((reg_n / cap) * 100.0, 1) if cap > 0 else 0.0
        checkin_rate = round((chk_n / reg_n) * 100.0, 1) if reg_n > 0 else 0.0
        total_reg += reg_n
        total_chk += chk_n
        rate_sum += full_rate
        items.append({
            'id': aid,
            'activity_id': aid,
            'title': a.get('title') or ('活动#' + str(aid)),
            'location': a.get('location') or '',
            'start_time': a.get('start_time') or '',
            'status': a.get('status') or '',
            'capacity': cap,
            'registration_count': reg_n,
            'checkin_count': chk_n,
            'full_rate': full_rate,
            'checkin_rate': checkin_rate,
        })

    avg_full = round(rate_sum / len(items), 1) if items else 0.0
    return {
        'ok': True,
        'status_filter': status or '全部',
        'total': len(items),
        'items': items,
        'summary': {
            'total_activities': len(items),
            'total_registrations': total_reg,
            'total_checkins': total_chk,
            'avg_full_rate': avg_full,
        },
        'chart': {
            'labels': [x['title'] for x in items],
            'registrations': [x['registration_count'] for x in items],
            'checkins': [x['checkin_count'] for x in items],
            'full_rates': [x['full_rate'] for x in items],
        },
        'message': '共统计 %d 个活动｜总报名 %d 人｜总签到 %d 人｜平均满员率 %s%%' % (len(items), total_reg, total_chk, avg_full),
    }


def register(registry):
    registry.add('GET', '/api/activity_statistics/dashboard', dashboard)
    registry.add('GET', '/api/data/activity_statistics', dashboard)
    registry.add('GET', '/api/data/registration_statistics', dashboard)
    registry.add('GET', '/api/data/registration_statistics_board', dashboard)
    registry.add('GET', '/api/statistics/dashboard', dashboard)
    registry.add('GET', '/api/statistics/get', dashboard)
    registry.add('GET', '/api/statistics/get/<activity_id>', dashboard)
    registry.add('GET', '/api/statistics/filtered/<activity_id>/<status>', dashboard)
    registry.add('GET', '/api/registration_statistics/get', dashboard)
    registry.add('GET', '/api/registration_statistics/get/<activity_id>', dashboard)
    registry.add('GET', '/api/registration_statistics/get/<activity_id>/<status>', dashboard)
'''

# 支持常见 spec key 命名风格，确保无论 LLM 生成哪个键名都能正确命中
MODULES = {
    "user_registration.py": USER_REGISTRATION_LOGIN,
    "user_registration_login.py": USER_REGISTRATION_LOGIN,
    "activity_management.py": ACTIVITY_MANAGEMENT,
    "registration.py": REGISTRATION_CANCELLATION,
    "registration_cancel.py": REGISTRATION_CANCELLATION,
    "registration_cancellation.py": REGISTRATION_CANCELLATION,
    "activity_checkin.py": ACTIVITY_CHECKIN,
    "activity_check_in.py": ACTIVITY_CHECKIN,
    "notification.py": NOTIFICATION_CENTER,
    "notification_center.py": NOTIFICATION_CENTER,
    "activity_statistics.py": REGISTRATION_STATISTICS_BOARD,
    "registration_statistics.py": REGISTRATION_STATISTICS_BOARD,
    "registration_statistics_board.py": REGISTRATION_STATISTICS_BOARD,
}

# 各功能域必须满足的关键业务特征（缺少时触发确定性基线补齐）
_REQUIRED_MARKERS = {
    "user_registration.py": ("locked_until", "failed_attempts"),
    "user_registration_login.py": ("locked_until", "failed_attempts"),
    "activity_management.py": ("已取消", "notification"),
    "registration.py": ("已取消", "notification"),
    "registration_cancel.py": ("已取消", "notification"),
    "registration_cancellation.py": ("已取消", "notification"),
    "activity_checkin.py": ("checkin_time", "checkin_status", "start_time"),
    "activity_check_in.py": ("checkin_time", "checkin_status", "start_time"),
    "notification.py": ("/unread", "read_status"),
    "notification_center.py": ("/unread", "read_status"),
    "activity_statistics.py": ("full_rate", "registration_count", "checkin_count", "/api/data/activity_statistics"),
    "registration_statistics.py": ("full_rate", "registration_count", "checkin_count", "/api/data/registration_statistics"),
    "registration_statistics_board.py": ("full_rate", "registration_count", "checkin_count", "/api/data/registration_statistics_board"),
}


def _module_contract_ok(path: str, fn: str, spec: dict = None) -> bool:
    """判断已落盘的模块是否满足可运行契约与关键业务规则。

    若模块为兜底桩代码、存在语法/路由缺失、或缺少核心业务规则特征（如登录锁定、
    取消联动通知、签到时间状态、未读统计、真实跨表聚合），则判为不完整并由基线补齐，
    且在 ai_code_manifest.json 中如实标注为 orchestrator / deterministic-patch。
    """
    try:
        with open(path, encoding="utf-8") as f:
            code = f.read()
    except OSError:
        return False
    if len(code) < 200 or re.search(r"\bTODO\b|not implemented|Dummy implementation|待实现|兜底模块", code, re.I):
        return False
    try:
        tree = ast.parse(code, filename=path)
        compile(code, path, "exec")
    except SyntaxError:
        return False
    top_defs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    if "register" not in top_defs or not re.search(r"^def\s+register\s*\(\s*registry\s*\)", code, re.M):
        return False
    adds = re.findall(r"registry\.add\(\s*['\"](GET|POST|PUT|DELETE)['\"]\s*,\s*['\"]([^'\"]+)", code)
    if not adds:
        return False
    for marker in _REQUIRED_MARKERS.get(fn, ()):
        if marker not in code:
            return False
    key = fn[:-3]
    feat = next((f for f in ((spec or {}).get("features") or [])
                 if str(f.get("key")) == key), None)
    acts = (feat or {}).get("actions") or []
    if acts:
        declared = {str(a.get("method") or "").upper() for a in acts}
        declared.discard("")
        if declared and not declared.issubset({m for m, _ in adds}):
            return False
    return True


def apply(root: str, spec: dict = None, only_broken: bool = False) -> int:
    """按当前规格把已验收的确定性业务实现写入 app/features/。

    只处理 spec 中真实存在的 feature key，不把本项目实现串进新工程。
    """
    d = os.path.join(root, "app", "features")
    if not os.path.isdir(d):
        return 0
    allowed = None
    if isinstance(spec, dict):
        allowed = {str(f.get("key")) + ".py" for f in (spec.get("features") or []) if f.get("key")}
    n = 0
    for fn, code in MODULES.items():
        if allowed is not None and fn not in allowed:
            continue
        p = os.path.join(d, fn)
        compile(code, p, "exec")
        # 若当前项目该功能声明的动作路由与本确定性基线的路由不兼容，跳过覆写，
        # 避免把特定业务基线（如旧版 /api/registration/register）错套到新项目自定义路由上。
        if isinstance(spec, dict) and os.path.isfile(p):
            key = fn[:-3]
            feat = next((f for f in (spec.get("features") or []) if str(f.get("key")) == key), None)
            acts = (feat or {}).get("actions") or []
            if acts:
                base_routes = {
                    re.sub(r"<[^>]+>", "<id>", path)
                    for _, path in re.findall(r"registry\.add\(\s*['\"](GET|POST|PUT|DELETE)['\"]\s*,\s*['\"]([^'\"]+)", code)
                }
                declared_routes = [
                    re.sub(r"<[^>]+>", "<id>", str(a.get("path") or ""))
                    for a in acts if a.get("path")
                ]
                if declared_routes and any(r not in base_routes for r in declared_routes):
                    continue
        if only_broken and os.path.isfile(p) and _module_contract_ok(p, fn, spec):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                if f.read() == code:
                    continue
        except OSError:
            pass
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(code)
        n += 1
    return n
