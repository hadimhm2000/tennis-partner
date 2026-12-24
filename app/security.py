"""امنیت — توکن JWT، هش کد OTP و نرمال‌سازی شماره موبایل (بخش ۲ و ۸ سند)."""
import hashlib
import hmac
import re
from datetime import datetime, timedelta, timezone

import jwt

from app.config import get_settings
from app.services.errors import DomainError

PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"


def latin_digits(raw) -> str:
    """ارقام فارسی و عربی → لاتین، بدون فاصله و جداکننده هزارگان."""
    table = str.maketrans(PERSIAN_DIGITS + ARABIC_DIGITS, "0123456789" * 2, " \u200c\u200e\u200f,٬،_-")
    return str("" if raw is None else raw).strip().translate(table)


def normalize_mobile(raw: str) -> str:
    """تبدیل ارقام فارسی/عربی، +98 و 0098 به قالب استاندارد 09xxxxxxxxx."""
    s = latin_digits(raw)
    if s.startswith("+98"):
        s = "0" + s[3:]
    elif s.startswith("0098"):
        s = "0" + s[4:]
    elif s.startswith("98") and len(s) == 12:
        s = "0" + s[2:]
    if not re.fullmatch(r"09\d{9}", s):
        raise DomainError("شماره موبایل معتبر نیست (مثال: 09123456789)")
    return s


def hash_otp(code: str) -> str:
    """هش کد OTP با کلید مخفی — کد خام هرگز ذخیره نمی‌شود."""
    settings = get_settings()
    return hmac.new(
        settings.jwt_secret.encode(), f"otp:{code}".encode(), hashlib.sha256
    ).hexdigest()


def constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def create_access_token(user_id: int, role: str, version: int = 0, via: str = "otp") -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(days=settings.jwt_expire_days),
        "type": "access",
        "ver": version,  # با User.session_version مقایسه می‌شود؛ تغییر رمز نشست‌های قبلی را می‌بندد
        "via": via,      # otp | password؛ ورود تازه با کد اجازه تعیین رمز نو بدون رمز قبلی می‌دهد
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    """رمزگشایی توکن؛ در صورت نامعتبر بودن خطای دامنه با کد 401."""
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError:
        raise DomainError("نشست شما منقضی شده؛ دوباره وارد شوید", 401)
    except jwt.InvalidTokenError:
        raise DomainError("توکن نامعتبر است", 401)
    if payload.get("type") != "access":
        raise DomainError("توکن نامعتبر است", 401)
    return payload
