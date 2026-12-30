"""通用 SQLite 数据层：按 DesignSpec 建表 + CRUD 辅助。"""
import json
import os
import sqlite3
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("APP_DB") or os.path.join(BASE, "data", "app.db")
SCHEMA = {'mode': 'generic', 'version': 'DESIGN-SPEC-GENERIC-V1', 'generated_at': '2026-12-24 19:47:15', 'project': {'name': '社团活动报名与签到管理平台', 'goal': '交付覆盖7个功能点并满足3条非功能需求的可用系统', 'users': ['终端用户', '系统管理员', '运维与开发团队'], 'scope_note': '以自然语言需求为输入，经多Agent多轮评审收敛后形成可开发、可验收的软件交付计划'}, 'stack': {'backend': 'python-stdlib', 'db': 'sqlite3', 'frontend': 'vanilla-js', 'deps': []}, 'auth': True, 'features': [{'key': 'user_registration', 'label': '用户注册', 'entity': 'user', 'desc': '允许用户使用学号注册，确保学号唯一，密码强度符合安全要求', 'business_rules': ['学号唯一', '密码强度≥8位且含字母数字'], 'acceptance': ['正确凭据3秒内登录成功', '第5次连续失败触发锁定提示'], 'review_notes': ['错误消息不泄露账号是否存在', '连续5次失败锁定10分钟'], 'fields': [{'name': 'student_id', 'label': '学号', 'type': 'text', 'required': True}, {'name': 'password', 'label': '密码', 'type': 'password', 'required': True}, {'name': 'captcha', 'label': '验证码', 'type': 'text', 'required': True}], 'actions': [{'key': 'register', 'label': '注册', 'method': 'POST', 'path': '/api/user/register', 'desc': '用户注册'}, {'key': 'login', 'label': '登录', 'method': 'POST', 'path': '/api/user/login', 'desc': '用户登录'}]}, {'key': 'activity_management', 'label': '活动管理', 'entity': 'activity', 'desc': '管理员发布活动，包括标题、简介、地点、开始时间、容量和状态', 'business_rules': ['输入合法性校验通过后才进入处理流程'], 'acceptance': ['正常流程按验收演示通过', '非法输入被明确拒绝并给出提示'], 'review_notes': ['核心接口P95≤500ms，200并发错误率<0.1%'], 'fields': [{'name': 'title', 'label': '标题', 'type': 'text', 'required': True}, {'name': 'description', 'label': '简介', 'type': 'textarea', 'required': True}, {'name': 'location', 'label': '地点', 'type': 'text', 'required': True}, {'name': 'start_time', 'label': '开始时间', 'type': 'datetime', 'required': True}, {'name': 'capacity', 'label': '容量', 'type': 'number', 'required': True}, {'name': 'status', 'label': '状态', 'type': 'select', 'required': True, 'options': ['活跃', '已结束', '取消']}], 'actions': [{'key': 'create', 'label': '创建活动', 'method': 'POST', 'path': '/api/activity/create', 'desc': '创建活动'}, {'key': 'edit', 'label': '编辑活动', 'method': 'PUT', 'path': '/api/activity/edit', 'desc': '编辑活动'}, {'key': 'cancel', 'label': '取消活动', 'method': 'PUT', 'path': '/api/activity/cancel', 'desc': '取消活动'}]}, {'key': 'registration', 'label': '报名', 'entity': 'registration', 'desc': '学生浏览可报名活动并报名，确保同一活动不能重复报名', 'business_rules': ['输入合法性校验通过后才进入处理流程', '同一活动不能重复报名', '报名人数达到容量后返回明确错误'], 'acceptance': ['正常流程按验收演示通过', '非法输入被明确拒绝并给出提示'], 'review_notes': ['核心接口P95≤500ms，200并发错误率<0.1%'], 'fields': [{'name': 'activity_id', 'label': '活动ID', 'type': 'number', 'required': True}], 'actions': [{'key': 'register', 'label': '报名', 'method': 'POST', 'path': '/api/registration/register', 'desc': '报名活动'}, {'key': 'cancel', 'label': '取消报名', 'method': 'PUT', 'path': '/api/registration/cancel', 'desc': '取消报名'}]}, {'key': 'activity_status', 'label': '活动状态', 'entity': 'activity_status', 'desc': '活动开始前可以取消报名，取消后名额自动释放', 'business_rules': ['输入合法性校验通过后才进入处理流程', '活动开始前可以取消报名', '取消后名额自动释放'], 'acceptance': ['正常流程按验收演示通过', '非法输入被明确拒绝并给出提示'], 'review_notes': ['核心接口P95≤500ms，200并发错误率<0.1%'], 'fields': [{'name': 'activity_id', 'label': '活动ID', 'type': 'number', 'required': True}], 'actions': [{'key': 'cancel', 'label': '取消报名', 'method': 'PUT', 'path': '/api/activity_status/cancel', 'desc': '取消报名'}]}], 'feature_keys': ['user_registration', 'activity_management', 'registration', 'activity_status'], 'entities': [{'name': 'user', 'table': 'user', 'desc': '用户注册', 'fields': [{'name': 'student_id', 'label': '学号', 'type': 'text', 'required': True}, {'name': 'password', 'label': '密码', 'type': 'password', 'required': True}, {'name': 'captcha', 'label': '验证码', 'type': 'text', 'required': True}]}, {'name': 'activity', 'table': 'activity', 'desc': '活动管理', 'fields': [{'name': 'title', 'label': '标题', 'type': 'text', 'required': True}, {'name': 'description', 'label': '简介', 'type': 'textarea', 'required': True}, {'name': 'location', 'label': '地点', 'type': 'text', 'required': True}, {'name': 'start_time', 'label': '开始时间', 'type': 'datetime', 'required': True}, {'name': 'capacity', 'label': '容量', 'type': 'number', 'required': True}, {'name': 'status', 'label': '状态', 'type': 'select', 'required': True, 'options': ['活跃', '已结束', '取消']}]}, {'name': 'registration', 'table': 'registration', 'desc': '报名', 'fields': [{'name': 'activity_id', 'label': '活动ID', 'type': 'number', 'required': True}]}, {'name': 'activity_status', 'table': 'activity_status', 'desc': '活动状态', 'fields': [{'name': 'activity_id', 'label': '活动ID', 'type': 'number', 'required': True}]}], 'apis': [{'method': 'GET', 'path': '/api/health', 'desc': '健康检查'}, {'method': 'GET', 'path': '/api/meta', 'desc': '功能元信息'}, {'method': 'GET', 'path': '/api/user_registration', 'desc': '用户注册 列表'}, {'method': 'POST', 'path': '/api/user_registration', 'desc': '用户注册 新增'}, {'method': 'PUT', 'path': '/api/user_registration/<id>', 'desc': '用户注册 修改'}, {'method': 'DELETE', 'path': '/api/user_registration/<id>', 'desc': '用户注册 删除'}, {'method': 'POST', 'path': '/api/user/register', 'desc': '注册'}, {'method': 'POST', 'path': '/api/user/login', 'desc': '登录'}, {'method': 'GET', 'path': '/api/activity_management', 'desc': '活动管理 列表'}, {'method': 'POST', 'path': '/api/activity_management', 'desc': '活动管理 新增'}, {'method': 'PUT', 'path': '/api/activity_management/<id>', 'desc': '活动管理 修改'}, {'method': 'DELETE', 'path': '/api/activity_management/<id>', 'desc': '活动管理 删除'}, {'method': 'POST', 'path': '/api/activity/create', 'desc': '创建活动'}, {'method': 'PUT', 'path': '/api/activity/edit', 'desc': '编辑活动'}, {'method': 'PUT', 'path': '/api/activity/cancel', 'desc': '取消活动'}, {'method': 'GET', 'path': '/api/registration', 'desc': '报名 列表'}, {'method': 'POST', 'path': '/api/registration', 'desc': '报名 新增'}, {'method': 'PUT', 'path': '/api/registration/<id>', 'desc': '报名 修改'}, {'method': 'DELETE', 'path': '/api/registration/<id>', 'desc': '报名 删除'}, {'method': 'POST', 'path': '/api/registration/register', 'desc': '报名'}, {'method': 'PUT', 'path': '/api/registration/cancel', 'desc': '取消报名'}, {'method': 'GET', 'path': '/api/activity_status', 'desc': '活动状态 列表'}, {'method': 'POST', 'path': '/api/activity_status', 'desc': '活动状态 新增'}, {'method': 'PUT', 'path': '/api/activity_status/<id>', 'desc': '活动状态 修改'}, {'method': 'DELETE', 'path': '/api/activity_status/<id>', 'desc': '活动状态 删除'}, {'method': 'PUT', 'path': '/api/activity_status/cancel', 'desc': '取消报名'}], 'pages': [{'name': '数据管理', 'route': '/', 'desc': '按功能分组的数据管理界面'}], 'files': [{'path': 'main.py', 'responsibility': '启动入口'}, {'path': 'app/db.py', 'responsibility': 'SQLite 建表与通用 CRUD'}, {'path': 'app/registry.py', 'responsibility': '路由注册'}, {'path': 'app/server.py', 'responsibility': 'HTTP 服务与静态文件'}, {'path': 'web/index.html', 'responsibility': '通用数据管理界面'}, {'path': 'web/app.js', 'responsibility': '通用前端逻辑'}, {'path': 'web/style.css', 'responsibility': '样式'}, {'path': 'app/features/user_registration.py', 'responsibility': '用户注册 自定义动作/校验'}, {'path': 'app/features/activity_management.py', 'responsibility': '活动管理 自定义动作/校验'}, {'path': 'app/features/registration.py', 'responsibility': '报名 自定义动作/校验'}, {'path': 'app/features/activity_status.py', 'responsibility': '活动状态 自定义动作/校验'}], 'env': {'python': '>=3.9', 'sqlite': 'stdlib', 'ports': [8080]}, 'test_plan': [{'feature': 'user_registration', 'scope': '用户注册', 'cases': ['新增', '列表', '删除']}, {'feature': 'activity_management', 'scope': '活动管理', 'cases': ['新增', '列表', '删除']}, {'feature': 'registration', 'scope': '报名', 'cases': ['新增', '列表', '删除']}, {'feature': 'activity_status', 'scope': '活动状态', 'cases': ['新增', '列表', '删除']}], 'unsupported': [], 'source': 'llm', 'change_id': 'chg-20261224-192902-spec'}


def init(path=None):
    global DB_PATH
    if path:
        DB_PATH = os.path.abspath(path)
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    return DB_PATH


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ident(name):
    if not isinstance(name, str) or not name.replace("_", "").isalnum() or name[0].isdigit():
        raise ValueError("非法标识符：%r" % (name,))
    return '"' + name + '"'


def _sql_type(field):
    return "REAL" if field.get("type") == "number" else ("INTEGER" if field.get("type") == "checkbox" else "TEXT")


def _spec_entities():
    """实体表结构以 design_spec.json 为单一事实源（避免 SCHEMA 快照与规格漂移）。"""
    p = os.path.join(BASE, "design_spec.json")
    try:
        with open(p, encoding="utf-8") as f:
            spec = json.load(f)
        ents = spec.get("entities") or []
        if ents:
            return ents
    except Exception:  # noqa: BLE001
        pass
    return SCHEMA.get("entities", [])


def tables():
    return {e["name"]: e.get("fields", []) for e in _spec_entities()}


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = connect()
    try:
        for table, fields in tables().items():
            cols = ['"id" INTEGER PRIMARY KEY AUTOINCREMENT']
            for f in fields:
                if f.get("name") in ("id", "created_at", "updated_at"):
                    continue
                cols.append('%s %s' % (_ident(f["name"]), _sql_type(f)))
            cols.append('"created_at" TEXT')
            cols.append('"updated_at" TEXT')
            conn.execute('CREATE TABLE IF NOT EXISTS %s (%s)' % (_ident(table), ", ".join(cols)))
            # 已有库迁移：缺列自动 ALTER TABLE 补上（如 registration.student_id / attendance.checked_at）
            have = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % _ident(table)).fetchall()}
            for f in fields:
                name = f.get("name")
                if not name or name in ("id", "created_at", "updated_at") or name in have:
                    continue
                conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (
                    _ident(table), _ident(name), _sql_type(f)))
            if "created_at" not in have:
                conn.execute('ALTER TABLE %s ADD COLUMN "created_at" TEXT' % _ident(table))
            if "updated_at" not in have:
                conn.execute('ALTER TABLE %s ADD COLUMN "updated_at" TEXT' % _ident(table))
        conn.commit()
    finally:
        conn.close()


def _table(name):
    if name not in tables():
        raise ValueError("未知表：%s" % name)
    return name


_OP_MAP = {"__contains": "LIKE", "__gte": ">=", "__lte": "<=",
           "__gt": ">", "__lt": "<", "__ne": "!="}
_OP_SUFFIXES = tuple(sorted(_OP_MAP, key=len, reverse=True))


def list_rows(table, filters=None, limit=300):
    """按字段过滤。支持 __contains/__gte/__lte/__gt/__lt/__ne；未知字段忽略。"""
    table = _table(table)
    fields = {f["name"] for f in tables()[table]}
    fields.add("id")  # 主键允许精确过滤
    where, args = [], []
    for key, value in (filters or {}).items():
        if value in (None, ""):
            continue
        op, col = "=", key
        for suf in _OP_SUFFIXES:
            if key.endswith(suf):
                col, op = key[:-len(suf)], _OP_MAP[suf]
                break
        if col not in fields:
            continue
        if op == "LIKE":
            where.append("%s LIKE ?" % _ident(col))
            args.append("%" + str(value) + "%")
        else:
            where.append("%s %s ?" % (_ident(col), op))
            args.append(value)
    sql = "SELECT * FROM %s" % _ident(table)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(int(limit))
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def get_row(table, row_id):
    table = _table(table)
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM %s WHERE id = ?" % _ident(table), (row_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def insert_row(table, data):
    table = _table(table)
    fields = {f["name"]: f for f in tables()[table]}
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    values = {}
    for key, value in (data or {}).items():
        if key in fields:
            values[key] = value
    values["created_at"] = values.get("created_at") or now
    values["updated_at"] = now
    cols = list(values.keys())
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO %s (%s) VALUES (%s)" % (
                _ident(table), ", ".join(_ident(c) for c in cols),
                ", ".join("?" for _ in cols)),
            [values[c] for c in cols])
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def update_row(table, row_id, data):
    table = _table(table)
    fields = {f["name"]: f for f in tables()[table]}
    values = {k: v for k, v in (data or {}).items() if k in fields}
    if not values:
        return False
    values["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    cols = list(values.keys())
    conn = connect()
    try:
        conn.execute(
            "UPDATE %s SET %s WHERE id = ?" % (
                _ident(table), ", ".join("%s = ?" % _ident(c) for c in cols)),
            [values[c] for c in cols] + [row_id])
        conn.commit()
        return True
    finally:
        conn.close()


def delete_row(table, row_id):
    table = _table(table)
    conn = connect()
    try:
        conn.execute("DELETE FROM %s WHERE id = ?" % _ident(table), (row_id,))
        conn.commit()
        return True
    finally:
        conn.close()


def remove(table, row_id):
    """删除一行（按 id）。feature 模块可用的稳定删除入口（等价于 delete_row）。"""
    return delete_row(table, row_id)


def query(sql, params=()):
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def execute(sql, params=()):
    conn = connect()
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


# --- 面向 LLM 的极简稳定 API（签名固定，推荐 feature 模块只用这三个） ---
def all_rows(table, limit=300):
    """取某表的全部记录，返回 list[dict]。table 为 spec 里的 entity key。"""
    return list_rows(table, None, limit)


def find(table, **filters):
    """按任意字段过滤，返回 list[dict]。例：find('user', username='admin')。"""
    return list_rows(table, filters or None)


def first(table, **filters):
    """按字段过滤，返回第一条 dict 或 None。查单个对象（如按用户名找用户）用它。"""
    rows = list_rows(table, filters or None, limit=1)
    return rows[0] if rows else None


def put(table, data, id=None):
    """写入一条记录：id 为空则新增，否则更新该 id。返回记录 id。"""
    if id is None:
        return insert_row(table, data)
    update_row(table, id, data)
    return id
