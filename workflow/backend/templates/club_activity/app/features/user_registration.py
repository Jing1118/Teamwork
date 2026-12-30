"""用户注册/登录（对外入口）：统一委托给安全实现（PBKDF2 加盐哈希 + 失败锁定）。

历史兜底版本曾把明文密码直接写入 user 表；现在 `/api/user/register`、
`/api/user/login` 与 `/api/user_account/*` 共用同一套安全实现，不再存在明文落库路径。
"""
import importlib.util
import os

_SECURE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "user_registration_login.py")
_spec = importlib.util.spec_from_file_location("app.features._secure_auth", _SECURE_PATH)
_secure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_secure)


def register(registry):
    registry.add("POST", "/api/user/register", _secure.handle_register)
    registry.add("POST", "/api/user/login", _secure.handle_login)
