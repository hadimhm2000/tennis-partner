"""وظایف پس‌زمینه — انقضای درخواست‌های بی‌پاسخ، یادآوری ۲ ساعت قبل از بازی (بخش ۶ سند)
و پایان خودکار بازی‌هایی که زمانشان گذشته و لغو نشده‌اند.

این توابع خالص هستند و از هر جایی صدا زده می‌شوند:
- Celery Beat هر ۵ دقیقه (در تولید)
- به‌صورت تنبل هنگام باز شدن صفحات رزروها/جست‌وجو (در توسعه بدون Redis)
- دستی توسط ادمین
"""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Booking, utcnow
from app.services import booking as booking_service
from app.services import notifications
from app.utils.tz import utcnow as now_fn


def run_maintenance(db: Session) -> dict:
    """انقضای درخواست‌های بی‌پاسخ + ارسال یادآوری‌ها؛ خروجی برای گزارش ادمین."""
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
        )
    )
    for booking in finished:
        booking_service.auto_complete_booking(db, booking)
        completed_count += 1

    return {
        "expired": expired_count,
        "reminders_sent": reminder_count,
        "auto_completed": completed_count,
    }


def run_maintenance_safe(db: Session) -> dict:
    """نسخهٔ مقاوم برای فراخوانی تنبل در مسیر درخواست‌ها — خطای دیتابیس را نمی‌شکند."""
    try:
        return run_maintenance(db)
    except Exception:
        db.rollback()
        return {"expired": 0, "reminders_sent": 0, "auto_completed": 0, "error": True}
