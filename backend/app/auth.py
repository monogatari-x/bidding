"""POC 认证桩。

⚠️ 仅用于 POC：以 X-POC-User 头携带账号名，服务端按账号取用户与租户。
不提供密码、会话或防重放；D2+ 换正式登录/OIDC 后本文件整体替换。
server_scope 永远来自服务端身份，不信任请求体里的 tenant_id/user_id。
"""
from fastapi import Depends, Request

from app.db import get_db
from app.config import settings
from app.errors import err
from app.models import User

# 项目角色层级：数字越大权限越高
ROLE_LEVEL = {"reviewer": 1, "writer": 2, "owner": 3, "admin": 3}


def get_current_user(request: Request, db=Depends(get_db)) -> User:
    if settings.auth_mode == "workbench":
        from app.workbench_auth import get_workbench_user
        return get_workbench_user(request, db)
    if settings.auth_mode != "poc":
        raise err("AUTH_CONFIGURATION", "登录配置不可用", 503)
    account = request.headers.get("x-poc-user", "")
    if not account:
        raise err("UNAUTHENTICATED", "未提供认证信息", 401)
    user = db.query(User).filter(User.account == account, User.enabled.is_(True)).first()
    if user is None:
        raise err("UNAUTHENTICATED", "账号不存在或已停用", 401)
    return user
