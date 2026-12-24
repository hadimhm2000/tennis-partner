"""راه‌اندازی Jinja2، پیام‌های یک‌بارمصرف (flash) و رندر مشترک صفحه‌ها."""
import hashlib
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeSerializer

from app.config import get_settings
from app.utils import format as fmt
from app.utils.tz import (
    fa_hour,
    format_shamsi_date,
    format_shamsi_datetime,
    format_shamsi_time,
    naive_utc_to_tehran,
    shamsi_parts,
    to_jalali,
    tehran_now,
)

ROOT = Path(__file__).resolve().parent.parent
settings = get_settings()
templates = Jinja2Templates(directory=str(ROOT / "templates"))


def _asset_version() -> str:
    """نسخه فایل‌های استاتیک از محتوایشان — کش مرورگر فقط با تغییر واقعی می‌شکند."""
    digest = hashlib.sha256()
    for name in ("app.css", "app.js"):
        digest.update((ROOT / "static" / name).read_bytes())
    return digest.hexdigest()[:10]


ASSET_VERSION = _asset_version()


def static(path: str) -> str:
    return f"/static/{path}?v={ASSET_VERSION}"


templates.env.globals.update(
    app_name=settings.app_name,
    static=static,
    base_url=settings.base_url.rstrip("/"),
    is_dev=not settings.is_production,
    now_year=lambda: fmt.fa_digits(to_jalali(tehran_now()).year),
    fa_status=fmt.FA_STATUS,
    fa_entry_type=fmt.FA_ENTRY_TYPE,
    fa_sport=fmt.FA_SPORT,
    fa_level=fmt.FA_LEVEL,
    fa_payment_status=fmt.FA_PAYMENT_STATUS,
    fa_withdrawal_status=fmt.FA_WITHDRAWAL_STATUS,
    fa_play_type=fmt.FA_PLAY_TYPE,
    fa_match_type=fmt.FA_MATCH_TYPE,
    fa_notif_kind=fmt.FA_NOTIF_KIND,
    fa_credential=fmt.FA_CREDENTIAL,
    fa_class_format=fmt.FA_CLASS_FORMAT,
    fa_plan=fmt.FA_PLAN,
    mask_sheba=fmt.mask_sheba,
)
templates.env.filters.update(
    toman=fmt.toman,
    signed_toman=fmt.signed_toman,
    fa=fmt.fa_text,
    hour=fa_hour,
    shamsi_time=format_shamsi_time,
    duration=fmt.duration,
    shamsi_date=format_shamsi_date,
    shamsi_datetime=format_shamsi_datetime,
    shamsi_parts=shamsi_parts,
    tehran=naive_utc_to_tehran,
)

# ---------------------------------------------------------------- پیام یک‌بارمصرف
# پیام در کوکی امضاشده می‌رود نه در آدرس؛ پس کسی نمی‌تواند با لینک، پیام جعلی از زبان سایت نشان دهد.

FLASH_COOKIE = "flash"
_signer = URLSafeSerializer(settings.jwt_secret, salt="flash")


def redirect(path: str, ok: str = "", err: str = "", warn: str = "") -> RedirectResponse:
    response = RedirectResponse(path, status_code=303)
    kind, text = ("ok", ok) if ok else ("err", err) if err else ("warn", warn)
    if text:
        response.set_cookie(
            FLASH_COOKIE, _signer.dumps([kind, text[:400]]), max_age=60, httponly=True,
            samesite="lax", secure=settings.is_production,
        )
    return response


def _read_flash(request: Request) -> dict | None:
    raw = request.cookies.get(FLASH_COOKIE)
    if not raw:
        return None
    try:
        kind, text = _signer.loads(raw)
    except (BadSignature, ValueError):
        return None
    return {"kind": kind, "text": text}


def safe_path(target: str | None, fallback: str = "/") -> str:
    """فقط مسیر داخلی همین سایت؛ «//evil.com» و «/\\evil.com» رد می‌شوند."""
    if not target or not target.startswith("/") or target[1:2] in ("/", "\\") or "\n" in target or "\r" in target:
        return fallback
    return target


def back_path(request: Request, fallback: str = "/") -> str:
    """صفحه‌ای که کاربر فرم را از آن فرستاده است — فقط اگر از همین سایت باشد."""
    ref = urlsplit(request.headers.get("referer", ""))
    if ref.netloc and ref.netloc == request.headers.get("host"):
        return safe_path(ref.path + (f"?{ref.query}" if ref.query else ""), fallback)
    return fallback


def wants_html(request: Request) -> bool:
    """مرورگرها در ناوبری صفحه Accept: text/html می‌فرستند؛ کلاینت‌های API نه."""
    return "text/html" in request.headers.get("accept", "")


def render(request: Request, template_name: str, db=None, user=None, status_code: int = 200, **context):
    """رندر با زمینه مشترک: کاربر جاری، شمار اعلان‌های خوانده‌نشده و پیام یک‌بارمصرف."""
    unread = messages = 0
    if user is not None and db is not None:
        from app.services.notifications import unread_count

        from app.services import chat

        unread = unread_count(db, user.id)
        messages = chat.unread_count(db, user)
    context.update(user=user, notif_unread=unread, msg_unread=messages)
    context.setdefault("flash", _read_flash(request))
    context.setdefault("form", {})
    context.setdefault("errors", {})
    response = templates.TemplateResponse(request, template_name, context, status_code=status_code)
    if FLASH_COOKIE in request.cookies:
        response.delete_cookie(FLASH_COOKIE)
    return response
