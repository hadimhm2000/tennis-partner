"""سرویس پیامک و اعلان‌ها — ارائه‌دهنده‌ها: console (توسعه)، کاوه‌نگار، ملی‌پیامک.

در حالت console متن پیامک فقط در SmsLog با وضعیت dev ثبت می‌شود تا بدون پنل پیامک
بتوان کل جریان را تست کرد (بخش ۲ سند: کاوه‌نگار یا ملی‌پیامک — قالب OTP باید تأییدشده باشد).
اگر USE_CELERY فعال باشد ارسال به صف Redis می‌رود؛ وگرنه همزمان انجام می‌شود.
"""
import logging

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import after_commit
from app.models import SiteNotification, SmsLog
from app.services.errors import DomainError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- اعلان درون‌سایتی

def push_site_notification(
    db: Session,
    user,
    kind: str,
    title: str,
    body: str = "",
    link: str = "",
    booking=None,
) -> SiteNotification:
    """ساخت اعلان درون‌سایتی — بلافاصله در زنگوله کاربر دیده می‌شود.

    kind: request | accept | decline | cancel | complete | expired | payment | doubles | class | message | info
    """
    if user is None or user.id is None:
        return None
    notif = SiteNotification(
        user_id=user.id,
        kind=kind,
        title=title[:160],
        body=(body or "")[:1000],
        link=link or "",
        booking_id=booking.id if booking is not None else None,
    )
    db.add(notif)
    return notif


def unread_count(db: Session, user_id: int) -> int:
    return int(
        db.scalar(
            select(func.count(SiteNotification.id)).where(
                SiteNotification.user_id == user_id,
                SiteNotification.read_at.is_(None),
            )
        )
        or 0
    )


def recent_notifications(db: Session, user_id: int, limit: int = 50) -> list[SiteNotification]:
    return list(
        db.scalars(
            select(SiteNotification)
            .where(SiteNotification.user_id == user_id)
            .order_by(SiteNotification.id.desc())
            .limit(limit)
        )
    )


def mark_all_read(db: Session, user_id: int) -> None:
    from app.models import utcnow

    for n in db.scalars(
        select(SiteNotification).where(
            SiteNotification.user_id == user_id, SiteNotification.read_at.is_(None)
        )
    ):
        n.read_at = utcnow()


def open_notification(db: Session, user_id: int, notification_id: int) -> str:
    """اعلان را خوانده‌شده می‌کند و مقصد آن را برمی‌گرداند."""
    from app.models import utcnow

    n = db.get(SiteNotification, notification_id)
    if n is None or n.user_id != user_id:
        raise DomainError("این اعلان پیدا نشد", 404)
    if n.read_at is None:
        n.read_at = utcnow()
    return n.link or "/bookings"


def send_sms(
    db: Session, recipient: str, body: str, log_body: str | None = None, sender_id: int | None = None
) -> SmsLog:
    """ثبت پیامک در SmsLog و ارسال (یا صف کردن) آن.

    log_body: متنی که ذخیره می‌شود؛ برای پیامک‌های محرمانه (کد ورود) نسخه پوشیده.
    """
    settings = get_settings()
    sms = SmsLog(recipient=recipient, body=log_body or body, status="queued", sender_id=sender_id)
    db.add(sms)
    db.flush()  # برای گرفتن id پیش از ارسال به صف

    if settings.use_celery:
        from app.workers.tasks import send_sms_task

        # صف فقط بعد از commit: کارگر نباید زودتر از ذخیره شدن رکورد سراغش برود
        sms_id = sms.id
        after_commit(db, lambda: send_sms_task.delay(sms_id, body))
    else:
        _deliver(sms, body)
    return sms


def _deliver(sms: SmsLog, body: str) -> None:
    """ارسال واقعی از طریق ارائه‌دهنده انتخابی — نتیجه در وضعیت رکورد می‌نشیند.

    خطای پنل پیامک یا شبکه هیچ‌وقت جریان اصلی (پذیرش رزرو، تسویه، ...) را متوقف نمی‌کند.
    """
    settings = get_settings()
    provider = settings.sms_provider
    if provider == "console":
        sms.status = "dev"
        return
    try:
        if provider == "kavenegar":
            _send_kavenegar(settings, sms, body)
        elif provider == "melipayamak":
            _send_melipayamak(settings, sms, body)
        else:
            raise DomainError(f"ارائه‌دهنده پیامک ناشناخته: {provider}")
        sms.status = "sent"
    except Exception:
        logger.exception("sms delivery failed (id=%s, provider=%s)", sms.id, provider)
        sms.status = "failed"


def _send_kavenegar(settings, sms: SmsLog, body: str) -> None:
    if not settings.kavenegar_api_key:
        raise DomainError("کلید API کاوه‌نگار تنظیم نشده است")
    url = f"https://api.kavenegar.com/v1/{settings.kavenegar_api_key}/sms/send.json"
    params = {"receptor": sms.recipient, "message": body}
    if settings.kavenegar_sender:
        params["sender"] = settings.kavenegar_sender
    with httpx.Client(timeout=10) as client:
        resp = client.post(url, data=params)
        resp.raise_for_status()
        data = resp.json().get("return", {})
        if data.get("status") != 200:
            raise DomainError(f"ارسال پیامک ناموفق بود: {data.get('message', '')}")
        entries = resp.json().get("entries") or [{}]
        sms.provider_ref = str(entries[0].get("messageid", "") or "")


def _send_melipayamak(settings, sms: SmsLog, body: str) -> None:
    if not (settings.melipayamak_username and settings.melipayamak_password):
        raise DomainError("نام کاربری/رمز ملی‌پیامک تنظیم نشده است")
    url = "https://rest.payamak-panel.com/api/SendSMS/SendSMS"
    payload = {
        "username": settings.melipayamak_username,
        "password": settings.melipayamak_password,
        "to": sms.recipient,
        "from": settings.melipayamak_sender,
        "text": body,
    }
    with httpx.Client(timeout=10) as client:
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        sms.provider_ref = resp.json().get("Value", "")


# ---------------------------------------------------------------- متون اعلان رویدادها (بخش ۶)

def notify_booking_event(db: Session, event: str, booking) -> None:
    """ارسال اعلان برای هر رویداد: پیامک (بخش ۶) + اعلان درون‌سایتی (زنگوله).

    اعلان درون‌سایتی همان لحظه ساخته می‌شود تا کاربر بدون رفرش متوجه ثبت درخواست/رزرو شود.
    """
    from app.utils.tz import format_shamsi_datetime

    when = format_shamsi_datetime(booking.start_at)
    requester_name = booking.requester.display_name
    partner_name = booking.partner.user.display_name
    texts = {
        "request": (
            f"درخواست بازی جدید از {requester_name} برای {when} ثبت شد. "
            f"برای پاسخ به سایت مراجعه کنید."
        ),
        "accept": (f"{partner_name} درخواست بازی {when} را تأیید کرد."),
        "decline": (
            f"{partner_name} درخواست بازی {when} را رد کرد؛ "
            f"مبلغ رزروشده کامل به کیف پول شما بازگشت."
        ),
        "cancel": (f"بازی {when} لغو شد. جزئیات و وضعیت مبلغ در سایت قابل مشاهده است."),
        "complete": (f"بازی {when} انجام شد. از تجربه خود امتیاز و نظر ثبت کنید."),
        "expired": (
            f"درخواست بازی {when} بی‌پاسخ ماند و منقضی شد؛ مبلغ کامل به کیف پول بازگشت."
        ),
        "reminder": (f"یادآوری: بازی شما {when} است."),
    }
    recipients = {
        "request": [booking.partner.user],
        "accept": [booking.requester],
        "decline": [booking.requester],
        "cancel": [booking.requester, booking.partner.user],
        "complete": [booking.requester],
        "expired": [booking.requester, booking.partner.user],
        "reminder": [booking.requester, booking.partner.user],
    }
    body = texts.get(event)
    if not body:
        return

    # اعلان درون‌سایتی — عنوان کوتاه و برجسته + متن کامل
    notif_titles = {
        "request": f"درخواست بازی از {requester_name}",
        "accept": f"بازی {when} تأیید شد",
        "decline": f"درخواست بازی {when} رد شد",
        "cancel": f"بازی {when} لغو شد",
        "complete": f"بازی {when} انجام شد",
        "expired": f"درخواست بازی {when} منقضی شد",
        "reminder": f"یادآوری بازی {when}",
    }
    if event in notif_titles:
        for u in recipients[event]:
            push_site_notification(
                db, u, event if event != "reminder" else "info",
                notif_titles[event], body, link=f"/bookings/{booking.id}", booking=booking,
            )

    for user in recipients[event]:
        if user and user.mobile:
            send_sms(db, user.mobile, body)
