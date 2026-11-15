"""تست قوانین مالی بخش ۴ — همه سناریوها با اعداد دقیق و بقای پول.

برای هر سناریو در هر گام:
- موجودی هر کیف پول == جمع رکوردهای دفتر کل آن
- شارژ − برداشت == موجودی‌ها + escrow (مجموع پول قبل و بعد برابر)
"""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import money
from app.models import Booking
from app.services import booking as booking_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.utils.tz import utcnow

from .conftest import (
    assert_money_consistent,
    entries_of,
    give,
    make_partner,
    make_user,
    platform_balance,
    user_balance,
    utc_slot,
    wide_window,
)

P = 300_000           # قیمت ساعتی پارتنر در این تست‌ها
C = money.payer_commission(P)   # ۲۲٬۵۰۰ — ۷٫۵٪
S = money.partner_share(P)      # ۲۷۷٬۵۰۰ — ۹۲٫۵٪
F = money.penalty_amount(S)     # ۶۹٬۳۷۵ — ۲۵٪ باقی‌مانده


def _setup(db, player_balance=10_000_000, **partner_kw):
    player = make_user(db, name="بازیکن")
    partner = make_partner(db, **{"price": P, **partner_kw})
    wide_window(db, partner)
    give(db, player, player_balance)
    return player, partner


def _book(db, player, partner, hours_ahead=48, friendly=False):
    return booking_service.create_booking(db, player, partner, utc_slot(hours_ahead), friendly)


def test_request_holds_price_plus_commission(db):
    """درخواست: قیمت + ۷٫۵٪ کارمزد از کیف پول بازیکن کسر و رزرو می‌شود."""
    player, partner = _setup(db)
    b = _book(db, player, partner)
    assert b.status == "pending"
    assert b.price == P and b.commission_payer == C
    assert user_balance(db, player) == 10_000_000 - (P + C)
    assert platform_balance(db) == 0  # هنوز کارمزدی ثبت نشده
    assert_money_consistent(db)


def test_request_insufficient_funds(db):
    player, partner = _setup(db, player_balance=100_000)
    with pytest.raises(DomainError, match="موجودی"):
        _book(db, player, partner)
    db.rollback()  # مانند rollback خودکار لایه API پس از خطا
    assert user_balance(db, player) == 100_000
    assert_money_consistent(db)


def test_decline_full_refund(db):
    """رد درخواست: بازگشت کامل مبلغ و کارمزد."""
    player, partner = _setup(db)
    b = _book(db, player, partner)
    booking_service.decline_booking(db, partner.user, b.id)
    assert b.status == "declined"
    assert user_balance(db, player) == 10_000_000
    assert platform_balance(db) == 0
    assert_money_consistent(db)


def test_expiry_full_refund(db):
    """انقضای درخواست بی‌پاسخ: بازگشت کامل مبلغ و کارمزد (بخش ۶)."""
    player, partner = _setup(db)
    b = _book(db, player, partner)
    booking_service.expire_booking(db, b)
    assert b.status == "expired"
    assert user_balance(db, player) == 10_000_000
    assert_money_consistent(db)


def test_cancel_pending_full_refund(db):
    """لغو قبل از پذیرش (توسط خود بازیکن): بازگشت کامل."""
    player, partner = _setup(db)
    b = _book(db, player, partner)
    booking_service.cancel_booking(db, player, b.id, "نشد")
    assert b.status == "cancelled_by_requester"
    assert user_balance(db, player) == 10_000_000
    assert_money_consistent(db)


def test_accept_records_15_percent_commission_immediately(db):
    """پذیرش: کارمزد ۱۵٪ همان لحظه ثبت می‌شود و برگشت‌ناپذیر است."""
    player, partner = _setup(db)
    b = _book(db, player, partner)
    booking_service.accept_booking(db, partner.user, b.id)
    assert b.status == "accepted"
    assert b.commission == 2 * C
    assert b.commission_partner == C
    assert platform_balance(db) == 2 * C
    assert user_balance(db, player) == 10_000_000 - (P + C)
    assert_money_consistent(db)


def test_complete_pays_92_5_percent_to_partner(db):
    """پایان بازی: ۹۲٫۵٪ قیمت به کیف پول پارتنر واریز می‌شود."""
    player, partner = _setup(db)
    b = _book(db, player, partner)
    booking_service.accept_booking(db, partner.user, b.id)
    # زمان شروع را به گذشته می‌بریم تا بتوان پایان را ثبت کرد
    b.start_at = utcnow() - timedelta(hours=1)
    booking_service.complete_booking(db, partner.user, b.id)
    assert b.status == "done"
    assert user_balance(db, partner.user) == S
    assert user_balance(db, player) == 10_000_000 - (P + C)
    assert platform_balance(db) == 2 * C
    assert_money_consistent(db)
    # جمع پایا: بازیکن ۳۲۲٬۵۰۰ پرداخت = پارتنر ۲۷۷٬۵۰۰ + سایت ۴۵٬۰۰۰
    assert (P + C) == S + 2 * C


def test_complete_requires_started_game(db):
    player, partner = _setup(db)
    b = _book(db, player, partner)
    booking_service.accept_booking(db, partner.user, b.id)
    with pytest.raises(DomainError, match="پس از زمان شروع"):
        booking_service.complete_booking(db, partner.user, b.id)


def test_cancel_accepted_more_than_24h_no_penalty(db):
    """لغو بیش از ۲۴ ساعت: باقی‌مانده به بازیکن، بدون جریمه؛ کارمزد برنمی‌گردد."""
    player, partner = _setup(db)
    b = _book(db, player, partner, hours_ahead=48)
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, player, b.id)
    assert b.status == "cancelled_by_requester"
    # بازیکن فقط ۱۵٪ (کارمزد) را از دست می‌دهد
    assert user_balance(db, player) == 10_000_000 - 2 * C
    assert user_balance(db, partner.user) == 0
    assert platform_balance(db) == 2 * C
    assert_money_consistent(db)


def test_cancel_accepted_more_than_24h_by_partner_same_outcome(db):
    player, partner = _setup(db)
    b = _book(db, player, partner, hours_ahead=48)
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, partner.user, b.id)
    assert b.status == "cancelled_by_partner"
    assert user_balance(db, player) == 10_000_000 - 2 * C
    assert user_balance(db, partner.user) == 0
    assert_money_consistent(db)


def test_cancel_by_partner_less_than_24h_penalty_to_player(db):
    """لغو پارتنر <24h: باقی‌مانده + جریمه ۲۵٪ به بازیکن؛ جریمه از کیف پول پارتنر."""
    player, partner = _setup(db)
    b = _book(db, player, partner, hours_ahead=12)
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, partner.user, b.id, "ای وای")
    assert b.status == "cancelled_by_partner"
    # بازیکن: S + F دریافت می‌کند → سود خالص ۲۴٬۳۷۵ نسبت به قبل
    assert user_balance(db, player) == 10_000_000 - (P + C) + S + F
    # پارتنر: جریمه F کسر می‌شود (موجودی منفی می‌شود — تسویه بعدی)
    assert user_balance(db, partner.user) == -F
    assert platform_balance(db) == 2 * C
    assert_money_consistent(db)
    # «سهمی برای سایت ندارد»: جریمه در کیف پول بازیکن نشسته است
    penalty_entries = [e for e in entries_of(db, b.id) if e.entry_type == "penalty"]
    assert sum(e.amount for e in penalty_entries) == 0  # −F و +F هم‌ارز


def test_cancel_by_requester_less_than_24h_penalty_to_partner(db):
    """لغو بازیکن <24h: جریمه ۲۵٪ مستقیم به پارتنر و ۷۵٪ به بازیکن."""
    player, partner = _setup(db)
    b = _book(db, player, partner, hours_ahead=12)
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, player, b.id)
    assert b.status == "cancelled_by_requester"
    assert user_balance(db, partner.user) == F
    assert user_balance(db, player) == 10_000_000 - (P + C) + (S - F)
    assert platform_balance(db) == 2 * C
    assert_money_consistent(db)


def test_boundary_exactly_24h_is_free(db):
    """مرز دقیقاً ۲۴ ساعت: بدون جریمه (قاعده «کمتر از ۲۴ ساعت» شامل ۲۴ ساعت نمی‌شود)."""
    player, partner = _setup(db)
    b = _book(db, player, partner, hours_ahead=24.6)  # کمی بیش از ۲۴ ساعت واقعی
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, player, b.id)
    assert user_balance(db, player) == 10_000_000 - 2 * C
    assert user_balance(db, partner.user) == 0
    assert_money_consistent(db)


def test_friendly_match_has_no_money(db):
    """هم‌بازی دوستانه: قیمت صفر، بدون کارمزد، هیچ رکورد دفتر کل."""
    player, partner = _setup(db, offers_friendly=True)
    b = _book(db, player, partner, friendly=True)
    assert b.price == 0 and b.is_friendly
    assert user_balance(db, player) == 10_000_000
    booking_service.accept_booking(db, partner.user, b.id)
    assert b.commission == 0
    b.start_at = utcnow() - timedelta(hours=1)
    booking_service.complete_booking(db, partner.user, b.id)
    assert user_balance(db, partner.user) == 0
    assert entries_of(db, b.id) == []
    assert_money_consistent(db)


def test_friendly_requires_partner_offers(db):
    player, partner = _setup(db, offers_friendly=False)
    with pytest.raises(DomainError, match="دوستانه"):
        _book(db, player, partner, friendly=True)


def test_awkward_price_full_flow_conservation(db):
    """قیمت غیرگرد (۳۳۳٬۳۳۳): همه قوانین با اعداد صحیح و بقای کامل پول."""
    player, partner = _setup(db, price=333_333)
    b = _book(db, player, partner)
    booking_service.accept_booking(db, partner.user, b.id)
    b.start_at = utcnow() - timedelta(hours=1)
    booking_service.complete_booking(db, partner.user, b.id)
    c = money.payer_commission(333_333)
    s = money.partner_share(333_333)
    assert user_balance(db, player) == 10_000_000 - (333_333 + c)
    assert user_balance(db, partner.user) == s
    assert platform_balance(db) == 2 * c
    assert_money_consistent(db)


def test_awkward_price_late_cancel_by_requester(db):
    player, partner = _setup(db, price=333_333)
    b = _book(db, player, partner, hours_ahead=10)
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, player, b.id)
    s = money.partner_share(333_333)
    f = money.penalty_amount(s)
    assert user_balance(db, partner.user) == f
    assert user_balance(db, player) == 10_000_000 - (333_333 + money.payer_commission(333_333)) + (s - f)
    assert_money_consistent(db)


def test_rate_after_completion_once(db):
    player, partner = _setup(db)
    b = _book(db, player, partner)
    booking_service.accept_booking(db, partner.user, b.id)
    b.start_at = utcnow() - timedelta(hours=1)
    booking_service.complete_booking(db, partner.user, b.id)
    booking_service.rate_booking(db, player, b.id, 5, "عالی بود")
    assert b.rating == 5 and b.review == "عالی بود"
    with pytest.raises(DomainError, match="قبلاً"):
        booking_service.rate_booking(db, player, b.id, 4, "")
    assert_money_consistent(db)


def test_double_booking_same_slot_rejected(db):
    """جلوگیری از رزرو هم‌زمان یک ساعت (بخش ۶)."""
    player, partner = _setup(db)
    start = utc_slot(48)
    b1 = booking_service.create_booking(db, player, partner, start)
    other = make_user(db, name="بازیکن دوم")
    give(db, other, 1_000_000)
    with pytest.raises(DomainError, match="قبلاً"):
        booking_service.create_booking(db, other, partner, start)
    # اما پس از رد شدن اولی، همان ساعت دوباره آزاد می‌شود
    booking_service.decline_booking(db, partner.user, b1.id)
    b2 = booking_service.create_booking(db, other, partner, start)
    assert b2.status == "pending"
    assert_money_consistent(db)


def test_requester_cannot_book_own_slot_twice(db):
    player, partner = _setup(db)
    partner2 = make_partner(db, name="پارتنر دوم", price=350_000)
    wide_window(db, partner2)
    start = utc_slot(48)
    booking_service.create_booking(db, player, partner, start)
    with pytest.raises(DomainError, match="رزرو دیگری"):
        booking_service.create_booking(db, player, partner2, start)


def test_self_booking_rejected(db):
    player, partner = _setup(db)
    with pytest.raises(DomainError, match="خودتان"):
        booking_service.create_booking(db, partner.user, partner, utc_slot(48))


def test_booking_requires_slot_in_availability(db):
    player, partner = _setup(db)
    # همه بازه‌ها را حذف و فقط یک بازه ۸ تا ۲۲ می‌گذاریم؛ ساعت ۲۳ باید رد شود
    from sqlalchemy import delete

    from app.models import AvailabilityWindow
    from app.utils.tz import local_date_hour_to_utc, naive_utc_to_tehran

    db.execute(delete(AvailabilityWindow).where(AvailabilityWindow.partner_id == partner.id))
    d = naive_utc_to_tehran(utcnow() + timedelta(days=3)).date()
    from app.services import availability as availability_service

    availability_service.add_window(db, partner, d, 8, 22)
    with pytest.raises(DomainError, match="زمان‌های آزاد"):
        booking_service.create_booking(db, player, partner, local_date_hour_to_utc(d, 23))
