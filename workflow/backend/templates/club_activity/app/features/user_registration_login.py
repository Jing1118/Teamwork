"""用户注册与登录：PBKDF2 加盐哈希 + 连续 5 次失败锁定 10 分钟。"""
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timedelta

from app import db
from app.registry import Response

LOCK_THRESHOLD = 5
LOCK_MINUTES = 10
TIME_FMT = "%Y-%m-%d %H:%M:%S"


def _err(msg, code=400):
    return Response(json.dumps({"ok": False, "error": msg}, ensure_ascii=False), status=code)


def hash_password(password, salt=None):
    """PBKDF2-HMAC-SHA256 加盐哈希（200000 轮），存 pbkdf2$<salt>$<digest>。"""
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, 200000)
    return "pbkdf2$%s$%s" % (salt.hex(), digest.hex())


def verify_password(password, stored):
    try:
        algo, salt_hex, digest_hex = str(stored or "").split("$", 2)
        if algo != "pbkdf2":
            return False
        expect = hashlib.pbkdf2_hmac(
            "sha256", str(password).encode("utf-8"), bytes.fromhex(salt_hex), 200000)
        return hmac.compare_digest(expect.hex(), digest_hex)
    except Exception:
        return False


def is_password_strong(password):
    s = str(password or "")
    return len(s) >= 8 and bool(re.search("[a-zA-Z]", s)) and bool(re.search("[0-9]", s))


def is_locked(user):
    if not user or int(user.get("login_attempts") or 0) < LOCK_THRESHOLD:
        return False
    raw = user.get("lock_time")
    if not raw:
        return False
    try:
        locked_at = datetime.strptime(str(raw)[:19], TIME_FMT)
    except ValueError:
        return False
    return datetime.now() - locked_at < timedelta(minutes=LOCK_MINUTES)


def register(registry):
    registry.add("POST", "/api/user_account/register", handle_register)
    registry.add("POST", "/api/user_account/login", handle_login)


def handle_register(params, query, body):
    student_id = str(body.get("student_id") or "").strip()
    password = body.get("password") or ""
    captcha = str(body.get("captcha") or "").strip()
    if not student_id or not password or not captcha:
        return _err("缺少必填字段：student_id / password / captcha")
    if not is_password_strong(password):
        return _err("密码需至少 8 位且同时包含字母和数字")
    existing = db.first("user_account", student_id=student_id)
    if existing:
        return _err("学号已存在，请直接登录")
    rid = db.put("user_account", {
        "student_id": student_id,
        "password": hash_password(password),
        "captcha": captcha,
        "login_attempts": 0,
        "lock_time": "",
    })
    return {"ok": True, "id": rid, "student_id": student_id}


def handle_login(params, query, body):
    student_id = str(body.get("student_id") or "").strip()
    password = body.get("password") or ""
    if not student_id or not password:
        return _err("缺少必填字段：student_id / password")
    user = db.first("user_account", student_id=student_id)
    if user and is_locked(user):
        return _err("连续失败 5 次，账号已锁定 10 分钟，请稍后再试", 403)
    if not user or not verify_password(password, user.get("password")):
        if user:
            attempts = int(user.get("login_attempts") or 0) + 1
            db.put("user_account", {
                "login_attempts": attempts,
                "lock_time": time.strftime(TIME_FMT) if attempts >= LOCK_THRESHOLD else "",
            }, id=user["id"])
        return _err("学号或密码错误", 401)
    db.put("user_account", {"login_attempts": 0, "lock_time": ""}, id=user["id"])
    return {"ok": True, "role": "user", "student_id": student_id}
