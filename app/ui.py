"""راه‌اندازی Jinja2 — فیلترها و توابع عمومی قالب‌ها (فارسی/RTL)."""
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.utils.format import (
    FA_DMATCH_STATUS,
    FA_ENTRY_TYPE,
    FA_LEVEL,
    FA_MATCH_TYPE,
    FA_NOTIF_KIND,
    FA_PAYMENT_STATUS,
    FA_PLAY_TYPE,
    FA_PLAY_TYPE_SHORT,
    FA_SPORT,
    FA_STATUS,
    FA_WITHDRAWAL_STATUS,
    fa_digits,
    mask_sheba,
    signed_toman,
    toman,
)
from app.utils.tz import format_shamsi_date, format_shamsi_datetime

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))

templates.env.globals.update(
    app_name=get_settings().app_name,
    now_year=__import__("jdatetime").date.today().year,
    fa_status=FA_STATUS,
    fa_entry_type=FA_ENTRY_TYPE,
    fa_sport=FA_SPORT,
    fa_level=FA_LEVEL,
    fa_payment_status=FA_PAYMENT_STATUS,
    fa_withdrawal_status=FA_WITHDRAWAL_STATUS,
    fa_play_type=FA_PLAY_TYPE,
    fa_play_type_short=FA_PLAY_TYPE_SHORT,
    fa_match_type=FA_MATCH_TYPE,
    fa_dmatch_status=FA_DMATCH_STATUS,
    fa_notif_kind=FA_NOTIF_KIND,
    mask_sheba=mask_sheba,
)
templates.env.filters.update(
    toman=toman,
    signed_toman=signed_toman,
    fa_digits=fa_digits,
    shamsi_date=format_shamsi_date,
    shamsi_datetime=format_shamsi_datetime,
)


def wants_html(request: Request) -> bool:
    """مرورگرها در ناوبری صفحه Accept: text/html می‌فرستند؛ کلاینت‌های API نه.

    با این ترفند یک مسیر همزمان صفحه HTML و پاسخ JSON می‌دهد (مسیرهای بخش ۵ سند
    بدون تغییر می‌مانند).
    """
    return "text/html" in request.headers.get("accept", "")


def get_optional_user(request: Request, db):
    """کاربر واردشده یا None — برای صفحات؛ خطا نمی‌دهد."""
    from app.api.deps import get_current_user

    try:
        return get_current_user(request, db)
    except Exception:
        return None


def render(request: Request, template_name: str, db=None, **context):
    """رندر با زمینه مشترک: کاربر جاری، اعلان‌های خوانده‌نشده و پیام‌های err/ok."""
    user = get_optional_user(request, db) if db else None
    context.setdefault("user", user)

    # شمار اعلان‌های خوانده‌نشده برای زنگوله ناوبری
    unread = 0
    if user is not None and db is not None:
        try:
            from app.services import notifications as notifications_service

            unread = notifications_service.unread_count(db, user.id)
        except Exception:
            unread = 0
    context.setdefault("notif_unread", unread)

    context.setdefault("err", request.query_params.get("err", ""))
    context.setdefault("ok", request.query_params.get("ok", ""))
    context.setdefault("ok_amount", request.query_params.get("amount", ""))
    return templates.TemplateResponse(request, template_name, context)
