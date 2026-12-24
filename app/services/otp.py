"""سرویس OTP — درخواست و تأیید کد پیامکی با محدودیت‌های بخش ۸ سند.

- کد خام هرگز ذخیره نمی‌شود (فقط HMAC-SHA256).
- فاصله حداقلی بین دو درخواست و سقف ساعری برای هر شماره.
- حداکثر تعداد تلاش برای هر کد.
- در حالت توسعه (DEV_MODE=True) کد در پاسخ برمی‌گردد تا بدون پنل پیامک بتوان تست کرد.
"""
import secrets
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import OtpRequest, User
from app.security import constant_time_eq, hash_otp, latin_digits, normalize_mobile
from app.services import notifications, wallet as wallet_service
from app.services.errors import DomainError
from app.utils.tz import utcnow


def request_otp(db: Session, raw_mobile: str, ip: str | None = None) -> dict:
    """ثبت درخواست کد برای یک شماره؛ خروجی برای پاسخ API (کد توسعه فقط در DEV_MODE)."""
    settings = get_settings()
    mobile = normalize_mobile(raw_mobile)
    now = utcnow()

    recent = list(
        db.scalars(
            select(OtpRequest)
            .where(OtpRequest.mobile == mobile, OtpRequest.created_at >= now - timedelta(hours=1))
            .order_by(OtpRequest.created_at.desc())
        )
    )

    # محدودیت تعداد درخواست OTP (بخش ۸)
    if len(recent) >= settings.otp_hourly_limit:
        raise DomainError("تعداد درخواست کد بیش از حد مجاز است؛ یک ساعت دیگر تلاش کنید", 429)

    # یک دستگاه نباید بتواند به شماره‌های مختلف پیامک انبوه بفرستد
    if ip:
        from_ip = db.scalar(
            select(func.count(OtpRequest.id)).where(
                OtpRequest.ip == ip, OtpRequest.created_at >= now - timedelta(hours=1)
            )
        ) or 0
        if from_ip >= settings.otp_ip_hourly_limit:
            raise DomainError("از این شبکه درخواست زیادی ثبت شده؛ یک ساعت دیگر تلاش کنید", 429)

    last = recent[0] if recent else None
    if last and not last.consumed:
        elapsed = (now - last.created_at).total_seconds()
        if elapsed < settings.otp_request_cooldown_seconds:
            wait = int(settings.otp_request_cooldown_seconds - elapsed)
            raise DomainError(f"برای درخواست کد جدید {wait} ثانیه صبر کنید", 429)

    code = "".join(secrets.choice("0123456789") for _ in range(settings.otp_length))
    otp = OtpRequest(
        mobile=mobile,
        ip=ip,
        code_hash=hash_otp(code),
        expires_at=now + timedelta(minutes=settings.otp_ttl_minutes),
    )
    db.add(otp)

    sms = notifications.send_sms(
        db,
        mobile,
        f"کد ورود شما به {settings.app_name}: {code}\nاعتبار کد: {settings.otp_ttl_minutes} دقیقه",
        log_body=f"کد ورود به {settings.app_name}: {'•' * settings.otp_length}",  # کد خام هرگز ذخیره نمی‌شود
    )
    result = {"mobile": mobile, "sms_status": sms.status, "expires_in_minutes": settings.otp_ttl_minutes}
    if settings.dev_mode:
        # فقط برای محیط توسعه — در تولید حتماً DEV_MODE=False
        result["dev_code"] = code
    return result


def verify_otp(db: Session, raw_mobile: str, code: str) -> User:
    """تأیید کد و بازگرداندن کاربر (در صورت نبود، ساخت کاربر تازه)."""
    settings = get_settings()
    mobile = normalize_mobile(raw_mobile)
    now = utcnow()

    otp = db.scalars(
        select(OtpRequest)
        .where(OtpRequest.mobile == mobile, OtpRequest.consumed.is_(False))
        .order_by(OtpRequest.created_at.desc())
        .limit(1)
        .with_for_update()
    ).first()

    if otp is None:
        raise DomainError("کدی برای این شماره ثبت نشده؛ ابتدا درخواست کد بدهید", 404)
    if otp.expires_at < now:
        raise DomainError("کد منقضی شده؛ دوباره درخواست کنید", 401)

    # محدودیت تعداد تلاش ورود (بخش ۸) — شمارنده باید حتی در خطا ذخیره شود
    otp.attempts += 1
    if otp.attempts > settings.otp_max_attempts:
        db.commit()  # داده غیرمالی؛ ذخیره شمارنده الزامی است
        raise DomainError("تعداد تلاش بیش از حد مجاز؛ کد جدید بگیرید", 429)

    if not constant_time_eq(otp.code_hash, hash_otp(latin_digits(code))):
        db.commit()
        raise DomainError("کد واردشده درست نیست", 401)

    otp.consumed = True
    user = db.scalars(select(User).where(User.mobile == mobile)).first()
    if user is None:
        user = User(mobile=mobile, phone_verified=True, full_name="")
        db.add(user)
        db.flush()
        wallet_service.ensure_wallet(db, user)
    else:
        user.phone_verified = True
        if not user.is_active:
            raise DomainError("حساب شما غیرفعال است", 403)
    return user


def commit_pending_mobile(db: Session, user: User, code: str) -> None:
    """POST /me/phone/verify — تأیید شماره جدیدی که در پروفایل ثبت شده است.

    ابتدا باید با /auth/otp/request برای شماره جدید کد گرفته شده باشد.
    """
    settings = get_settings()
    if not user.pending_mobile:
        raise DomainError("شماره جدیدی برای تأیید در پروفایل شما ثبت نشده است")
    mobile = normalize_mobile(user.pending_mobile)
    otp = db.scalars(
        select(OtpRequest)
        .where(OtpRequest.mobile == mobile, OtpRequest.consumed.is_(False))
        .order_by(OtpRequest.created_at.desc())
        .limit(1)
        .with_for_update()
    ).first()
    if otp is None or otp.expires_at < utcnow():
        raise DomainError("کد معتبری برای شماره جدید ثبت نشده؛ دوباره درخواست کنید")
    otp.attempts += 1
    if otp.attempts > settings.otp_max_attempts:
        db.commit()
        raise DomainError("تعداد تلاش بیش از حد مجاز؛ کد جدید بگیرید", 429)
    if not constant_time_eq(otp.code_hash, hash_otp(latin_digits(code))):
        db.commit()
        raise DomainError("کد واردشده درست نیست", 401)
    otp.consumed = True
    exists = db.scalars(select(User).where(User.mobile == mobile, User.id != user.id)).first()
    if exists:
        raise DomainError("این شماره به کاربر دیگری تعلق دارد")
    user.mobile = mobile
    user.pending_mobile = None
    user.phone_verified = True
