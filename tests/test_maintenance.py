"""تست وظایف پس‌زمینه — انقضای درخواست‌های بی‌پاسخ و یادآوری ۲ ساعت قبل (بخش ۶)."""
from datetime import timedelta

from sqlalchemy import select

from app.models import Booking, SmsLog
from app.services import booking as booking_service
from app.services import maintenance
from app.utils.tz import utcnow

from .conftest import (
    assert_money_consistent,
    give,
    make_partner,
    make_user,
    user_balance,
    utc_slot,
    wide_window,
)


def _pending_booking(db, hours_ahead=48):
    player = make_user(db, name="بازیکن")
    partner = make_partner(db)
    wide_window(db, partner)
    give(db, player, 1_000_000)
    b = booking_service.create_booking(db, player, partner, utc_slot(hours_ahead))
    db.commit()
    return player, partner, b


def test_expiry_of_stale_pending_refunds(db):
    """درخواست بی‌پاسخ بعد از مدت تعیین‌شده منقضی و پول برگردانده می‌شود."""
    player, partner, b = _pending_booking(db)
    # شبیه‌سازی کهن‌شدن درخواست: ثبت درخواست ۱۳ ساعت پیش (پیش‌فرض انقضا ۱۲ ساعت)
    b.created_at = utcnow() - timedelta(hours=13)
    result = maintenance.run_maintenance(db)
    assert result["expired"] == 1
    assert b.status == "expired"
    assert user_balance(db, player) == 1_000_000
    assert_money_consistent(db)


def test_expiry_when_start_time_passed(db):
    player, partner, b = _pending_booking(db)
    b.start_at = utcnow() - timedelta(hours=2)
    result = maintenance.run_maintenance(db)
    assert result["expired"] == 1
    assert b.status == "expired"
    assert user_balance(db, player) == 1_000_000


def test_fresh_pending_not_expired(db):
    player, partner, b = _pending_booking(db)
    result = maintenance.run_maintenance(db)
    assert result["expired"] == 0
    assert b.status == "pending"


def test_reminder_sent_within_window_once(db):
    """یادآوری ۲ ساعت قبل از بازی — فقط یک بار."""
    player, partner, b = _pending_booking(db, hours_ahead=48)
    # زمان شروع را به «ساعتِ بعد» می‌بریم تا داخل پنجره یادآوری بیفتد
    from .conftest import next_hour_slot

    b.start_at = next_hour_slot()
    db.flush()
    booking_service.accept_booking(db, partner.user, b.id)

    result = maintenance.run_maintenance(db)
    assert result["reminders_sent"] == 1
    assert b.reminder_sent is True
    # دو پیامک: یکی برای بازیکن و یکی برای پارتنر
    bodies = [s.body for s in db.scalars(select(SmsLog))]
    assert any("یادآوری" in x for x in bodies)
    assert len(bodies) >= 2

    # اجرای دوباره → بدون یادآوری تکراری
    result2 = maintenance.run_maintenance(db)
    assert result2["reminders_sent"] == 0


def test_no_reminder_for_far_bookings(db):
    player, partner, b = _pending_booking(db, hours_ahead=30)
    booking_service.accept_booking(db, partner.user, b.id)
    result = maintenance.run_maintenance(db)
    assert result["reminders_sent"] == 0
    assert b.reminder_sent is False


def test_no_reminder_for_pending(db):
    player, partner, b = _pending_booking(db, hours_ahead=48)
    from .conftest import next_hour_slot

    b.start_at = next_hour_slot()
    db.flush()
    result = maintenance.run_maintenance(db)
    assert result["reminders_sent"] == 0
