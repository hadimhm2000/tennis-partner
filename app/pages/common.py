"""ابزار مشترک صفحه‌ها — مسیرهای HTML، کاربر جاری، خواندن فرم با ارقام فارسی."""
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.routing import APIRoute
from starlette.routing import Match

from app.api.deps import get_current_user
from app import money
from app.config import get_settings
from app.db import DbSession, Session
from app.models import PartnerProfile, Payment, User
from app.security import create_access_token, latin_digits
from app.services.errors import DomainError
from app.ui import redirect


class HtmlRoute(APIRoute):
    """مسیری که فقط به ناوبری مرورگر پاسخ می‌دهد.

    همان آدرس برای کلاینت API (بدون Accept: text/html) به روتر JSON می‌رسد؛
    پس صفحه و API هرکدام اعتبارسنجی خودشان را دارند.
    """

    def matches(self, scope):
        if scope["type"] == "http":
            accept = next((v for k, v in scope["headers"] if k == b"accept"), b"")
            if b"text/html" not in accept:
                return Match.NONE, {}
        return super().matches(scope)


def html_router() -> APIRouter:
    return APIRouter(include_in_schema=False, route_class=HtmlRoute)


def page_router() -> APIRouter:
    return APIRouter(include_in_schema=False)


def optional_user(request: Request, db: Session = DbSession) -> User | None:
    """کاربر واردشده یا None — برای صفحه‌هایی که مهمان هم می‌بیند."""
    try:
        return get_current_user(request, db)
    except DomainError:
        return None


CurrentUser = Depends(get_current_user)
OptionalUser = Depends(optional_user)


def admin_user(user: User = CurrentUser) -> User:
    if user.role != "admin":
        raise DomainError("این بخش فقط برای مدیران سایت است", 403)
    return user


AdminUser = Depends(admin_user)


async def _read_form(request: Request):
    return await request.form()


FormData = Depends(_read_form)  # برای فرم‌هایی که نام فیلدهایشان ثابت نیست (قیمت هر رشته، حضور هر شاگرد)


def onboarding(user: User, target: str = "/") -> str:
    """قدم ناتمام پس از ورود: اول رمز عبور، بعد قوانین؛ اگر چیزی نمانده باشد همان مقصد."""
    if not user.password_hash:
        return f"/password?next={quote(target)}"
    if not user.accepted_rules_at:
        return f"/rules?next={quote(target)}"
    return target


def start_session(response, user: User, via: str):
    """کوکی ورود. Lax و نه Strict: با Strict، کاربری که از درگاه بانک برمی‌گردد خارج‌شده دیده می‌شود."""
    response.set_cookie(
        "token", create_access_token(user.id, user.role, user.session_version, via), httponly=True, samesite="lax",
        max_age=get_settings().jwt_expire_days * 24 * 3600, secure=get_settings().is_production,
    )
    return response


def my_partner(db: Session, user: User) -> PartnerProfile | None:
    return db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()


# ---------------------------------------------------------------- خواندن فرم

class FormError(DomainError):
    """خطای یک فیلد مشخص — زیر همان فیلد نشان داده می‌شود."""

    def __init__(self, field: str, message: str):
        super().__init__(message, 422)
        self.field = field


def read_int(raw: str, field: str, label: str, lo: int | None = None, hi: int | None = None) -> int:
    """عدد از فرم: ارقام فارسی، جداکننده هزارگان و کلمه «تومان» پذیرفته می‌شوند."""
    text = str(raw or "").replace("تومان", "")
    digits = latin_digits(text)
    if not digits:
        raise FormError(field, f"{label} را وارد کنید")
    if not digits.isascii() or not digits.isdigit() or "-" in text or "−" in text:
        raise FormError(field, f"{label} باید عدد باشد")
    value = int(digits[:15])
    if lo is not None and value < lo:
        raise FormError(field, f"{label} نباید کمتر از {lo:,} باشد")
    if hi is not None and value > hi:
        raise FormError(field, f"{label} نباید بیشتر از {hi:,} باشد")
    return value


def read_price(raw: str, field: str, label: str = "قیمت") -> int:
    """قیمت آزاد است؛ فقط عددهایی که معلوم است ناقص نوشته شده‌اند (مثل ۴۰۰) برگردانده می‌شوند."""
    value = read_int(raw, field, label)
    if value < money.PRICE_MIN:
        raise FormError(field, f"{label} را کامل و به تومان بنویسید؛ مثلاً ۴۰۰٬۰۰۰")
    if value > money.PRICE_MAX:
        raise FormError(field, f"{label} بیشتر از حد مجاز است؛ یک بار دیگر عدد را بررسی کنید")
    return value


def read_choice(raw: str, field: str, choices, message: str) -> str:
    if raw not in choices:
        raise FormError(field, message)
    return raw


def read_text(raw: str, field: str, label: str, max_len: int, required: bool = False) -> str:
    text = " ".join((raw or "").split()) if max_len <= 120 else (raw or "").strip()
    if required and not text:
        raise FormError(field, f"{label} را وارد کنید")
    if len(text) > max_len:
        raise FormError(field, f"{label} نباید بیشتر از {max_len:,} نویسه باشد")
    return text


def field_errors(exc: DomainError, default_field: str) -> dict[str, str]:
    return {getattr(exc, "field", default_field): exc.message}


# ---------------------------------------------------------------- نتیجه پرداخت

def payment_result_redirect(payment: Payment):
    """مقصد بازگشت از درگاه — پیام و رنگ آن دقیقاً همان چیزی است که رخ داده."""
    if payment.status == "pending":
        return redirect(
            "/me/wallet",
            warn="درگاه هنوز پرداخت را تأیید نکرده است. اگر مبلغ از حسابتان کم شده، تا چند دقیقه دیگر خودکار ثبت می‌شود.",
        )
    if payment.status != "paid":
        return redirect("/me/wallet", err="پرداخت انجام نشد و مبلغی از شما کم نشده است.")
    if payment.purpose == "topup":
        from app.utils.format import toman

        return redirect("/me/wallet", ok=f"کیف پول {toman(payment.amount)} شارژ شد.")
    path = {"booking": "/bookings", "subscription": "/coach/subscription"}.get(payment.purpose, "/me/packages")
    if payment.result_ok is False:
        return redirect(path, warn=payment.result_note)
    return redirect(path, ok=payment.result_note)
