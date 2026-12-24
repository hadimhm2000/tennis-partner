"""وابستگی‌های مشترک API — احراز هویت (Bearer یا کوکی)، دسترسی ادمین، دسترسی پارتنر."""
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db import DbSession
from app.models import PartnerProfile, User
from app.security import decode_access_token
from app.services.errors import DomainError


def get_current_user(request: Request, db: Session = DbSession) -> User:
    """کاربر جاری از سرصفه Authorization یا کوکی نشست مرورگر (بخش ۸).

    هر کاربر فقط به رزروها و کیف پول خودش دسترسی دارد — این در سرویس‌ها اعمال می‌شود.
    """
    token = None
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    if not token:
        token = request.cookies.get("token")
    if not token:
        raise DomainError("برای این کار باید وارد شوید", 401)

    payload = decode_access_token(token)
    user = db.get(User, int(payload["sub"]))
    if user is None or not user.is_active:
        raise DomainError("کاربر یافت نشد یا غیرفعال است", 401)
    if payload.get("ver", 0) != user.session_version:
        raise DomainError("رمز حساب عوض شده است؛ دوباره وارد شوید", 401)
    request.state.token = payload
    return user


def client_ip(request: Request) -> str | None:
    """آی‌پی کاربر — پشت Nginx از X-Real-IP که خود Nginx بازنویسی می‌کند."""
    return request.headers.get("x-real-ip") or (request.client.host if request.client else None)


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise DomainError("این بخش فقط برای مدیران سایت است", 403)
    return user


def get_partner_profile(db: Session = DbSession, user: User = Depends(get_current_user)) -> PartnerProfile:
    """پروفایل پارتنر کاربر جاری — برای مسیرهای /me/availability و حسابداری."""
    profile = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    if profile is None:
        raise DomainError("ابتدا پروفایل پارتنر خود را کامل کنید", 404)
    return profile
