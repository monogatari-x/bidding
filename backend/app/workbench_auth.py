"""Verify OpenWebUI sessions online. Never trust caller-supplied account/user IDs."""
import json
from urllib.request import Request as URLRequest, urlopen
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid5
from sqlalchemy.exc import IntegrityError
from app.config import settings
from app.errors import err
from app.models import User, Tenant


def verified_identity(request):
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer ") or not auth[7:].strip() or len(auth) > 8192:
        raise err("UNAUTHENTICATED", "请先登录工作台", 401)
    # Configured server endpoint only; never accept a URL from the client.
    req = URLRequest(settings.workbench_identity_url, headers={"Authorization": auth})
    try:
        with urlopen(req, timeout=5) as response:
            identity = json.loads(response.read(65537))
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise err("UNAUTHENTICATED", "工作台登录已失效，请重新登录", 401)
        raise err("IDENTITY_UNAVAILABLE", "工作台登录服务暂不可用", 503)
    except (URLError, TimeoutError, ValueError, OSError):
        raise err("IDENTITY_UNAVAILABLE", "工作台登录服务暂不可用", 503)
    if not isinstance(identity, dict) or identity.get("role") not in ("user", "admin"):
        raise err("UNAUTHENTICATED", "工作台账号尚未开通或已停用", 401)
    try:
        identity["id"] = str(UUID(identity["id"]))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise err("IDENTITY_UNAVAILABLE", "工作台身份响应无效", 503)
    return identity


def get_workbench_user(request, db):
    identity = verified_identity(request)
    try:
        tenant_id = UUID(settings.workbench_tenant_id)
    except (ValueError, TypeError):
        raise err("AUTH_CONFIGURATION", "技术标机构配置缺失", 503)
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if tenant and tenant.status != "active":
        raise err("UNAUTHENTICATED", "当前机构已停用", 403)
    account = "owui:" + identity["id"]
    user = db.query(User).filter(User.tenant_id == tenant_id, User.account == account).first()
    if user and not user.enabled:
        raise err("UNAUTHENTICATED", "技术标账号已停用", 403)
    if user is None:
        try:
            with db.begin_nested():
                if tenant is None:
                    db.add(Tenant(id=tenant_id, name=settings.workbench_tenant_name, status="active"))
                    db.flush()
                user = User(id=uuid5(tenant_id, account), tenant_id=tenant_id, account=account,
                            display_name=str(identity.get("name") or identity.get("email") or "工作台用户")[:100])
                db.add(user)
                db.flush()
            db.commit()
        except IntegrityError:
            db.rollback()
            user = db.query(User).filter(User.tenant_id == tenant_id, User.account == account).first()
            if user is None or not user.enabled:
                raise err("UNAUTHENTICATED", "账号开通失败，请重试", 403)
    return user
