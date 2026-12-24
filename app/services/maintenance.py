"""وظایف پس‌زمینه — انقضای درخواست‌های بی‌پاسخ، یادآوری ۲ ساعت قبل از بازی (بخش ۶ سند)
و پایان خودکار بازی‌هایی که زمانشان گذشته و لغو نشده‌اند.

این توابع خالص هستند و از هر جایی صدا زده می‌شوند:
- Celery Beat هر ۵ دقیقه (در تولید)
- به‌صورت تنبل هنگام باز شدن صفحات رزروها/جست‌وجو (در توسعه بدون Redis)
- دستی توسط ادمین
"""
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Booking
from app.services import booking as booking_service
from app.services import coaching, notifications, passwords, payments
from app.utils.tz import utcnow as now_fn

logger = logging.getLogger(__name__)


def run_maintenance(db: Session, reconcile: bool = True) -> dict:
    """انقضای درخواست‌های بی‌پاسخ + ارسال یادآوری‌ها؛ خروجی برای گزارش ادمین.

    reconcile=False: بدون تماس با درگاه، تا باز شدن صفحه منتظر شبکه نماند.
    """
    settings = get_settings()
    now = now_fn()
    expired_count = 0
    reminder_count = 0
    completed_count = 0

    # ۱) منقضی کردن درخواست‌های بی‌پاسخ و برگرداندن پول (بخش ۶)
    stale = list(
        db.scalars(
            select(Booking).where(
                Booking.status == "pending",
                (Booking.start_at <= now)
                | (Booking.created_at <= now - timedelta(hours=settings.booking_expiry_hours)),
            )
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    )
    for booking in stale:
        booking_service.expire_booking(db, booking)
        expired_count += 1

    # ۲) یادآوری ۲ ساعت قبل از بازی
    window_start = now
    window_end = now + timedelta(hours=settings.reminder_hours_before)
    due = list(
        db.scalars(
            select(Booking).where(
                Booking.status == "accepted",
                Booking.reminder_sent.is_(False),
                Booking.start_at > window_start,
                Booking.start_at <= window_end,
            )
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    )
    for booking in due:
        booking.reminder_sent = True
        notifications.notify_booking_event(db, "reminder", booking)
        reminder_count += 1

    # ۳) پایان خودکار بازی‌های تأییدشده: تاریخ و ساعت بازی که گذشت و رزرو لغو نشده بود،
    #    بدون انتظار برای ثبت دستی، بازی پایان‌یافته حساب می‌شود و سهم پارتنر واریز می‌شود.
    finished_before = now - timedelta(minutes=settings.auto_complete_after_minutes)
    finished = list(
        db.scalars(
            select(Booking).where(
                Booking.status == "accepted",
                Booking.start_at <= finished_before,
            )
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    )
    for booking in finished:
        booking_service.auto_complete_booking(db, booking)
        completed_count += 1

    # ۴) یادآوری کلاس‌ها، خبر پایان اشتراک مربیان و پاک کردن شمارنده‌های کهنه ورود
    reminder_count += coaching.send_reminders(db)
    coaching.notify_expiring(db)
    passwords.purge_attempts(db)

    # ۵) پرداخت‌هایی که کاربر انجام داده ولی تأییدشان نیمه‌کاره مانده است
    reconciled = payments.reconcile_pending(db) if reconcile else 0

    return {
        "expired": expired_count,
        "reminders_sent": reminder_count,
        "auto_completed": completed_count,
        "payments_reconciled": reconciled,
    }


def run_maintenance_safe(db: Session) -> dict:
    """نسخهٔ مقاوم برای فراخوانی تنبل در مسیر درخواست‌ها — خطای دیتابیس را نمی‌شکند.

    وقتی Celery فعال است همین کار هر ۵ دقیقه جداگانه انجام می‌شود و صفحه‌ها بیهوده سنگین نمی‌شوند.
    """
    if get_settings().use_celery:
        return {"expired": 0, "reminders_sent": 0, "auto_completed": 0}
    try:
        return run_maintenance(db, reconcile=False)
    except Exception:
        logger.exception("run_maintenance failed")
        db.rollback()
        return {"expired": 0, "reminders_sent": 0, "auto_completed": 0, "error": True}
