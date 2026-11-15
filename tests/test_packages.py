"""تست بسته ۱۰ جلسه‌ای — خرید، مصرف جلسه، انصراف و بقای پول (بخش ۳ و ۴)."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import money
from app.models import SessionPackage
from app.services import booking as booking_service
from app.services import packages as packages_service
from app.services.errors import DomainError
from app.utils.tz import utcnow

from .conftest import (
    assert_money_consistent,
    make_partner,
    make_user,
    give,
    platform_balance,
    user_balance,
    utc_slot,
    wide_window,
)

HOURLY = 300_000
PD = money.package_session_price(HOURLY)   # ۲۷۰٬۰۰۰ — با ۱۰٪ تخفیف
CD = money.payer_commission(PD)            # ۲۰٬۲۵۰
SD = money.partner_share(PD)               # ۲۴۹٬۷۵۰


def _setup(db, balance=20_000_000):
    player = make_user(db, name="خریدار بسته")
    partner = make_partner(db, price=HOURLY)
    wide_window(db, partner)
    give(db, player, balance)
    return player, partner


def test_package_purchase_debits_wallet(db):
    """خرید بسته: ۱۰ × قیمت جلسه با تخفیف از کیف پول کسر و نزد پلتفرم نگه داشته می‌شود."""
    player, partner = _setup(db)
    pkg = packages_service.purchase_package(db, player, partner)
    assert pkg.sessions_total == 10 and pkg.sessions_remaining == 10
    assert pkg.price_per_session == PD
    assert user_balance(db, player) == 20_000_000 - 10 * PD
    assert platform_balance(db) == 0  # پول بسته escrow است، نه درآمد
    assert_money_consistent(db)


def test_package_purchase_insufficient_funds(db):
    player, partner = _setup(db, balance=1_000_000)
    with pytest.raises(DomainError, match="بسته"):
        packages_service.purchase_package(db, player, partner)
    db.rollback()  # مانند rollback خودکار لایه API پس از خطا
    assert user_balance(db, player) == 1_000_000
    assert_money_consistent(db)


def test_booking_with_package_charges_only_commission(db):
    """با بسته: قیمت از اعتبار بسته و فقط کارمزد ۷٫۵٪ از کیف پول کسر می‌شود."""
    player, partner = _setup(db)
    packages_service.purchase_package(db, player, partner)
    balance_after_purchase = user_balance(db, player)

    b = booking_service.create_booking(db, player, partner, utc_slot(48))
    assert b.package_id is not None
    assert b.price == PD  # قیمت جلسه با تخفیف
    assert user_balance(db, player) == balance_after_purchase - CD
    pkg = db.get(SessionPackage, b.package_id)
    assert pkg.sessions_remaining == 9
    assert_money_consistent(db)


def test_decline_restores_session_and_commission(db):
    player, partner = _setup(db)
    packages_service.purchase_package(db, player, partner)
    b = booking_service.create_booking(db, player, partner, utc_slot(48))
    booking_service.decline_booking(db, partner.user, b.id)
    pkg = db.get(SessionPackage, b.package_id)
    assert pkg.sessions_remaining == 10
    assert user_balance(db, player) == 20_000_000 - 10 * PD
    assert_money_consistent(db)


def test_full_package_consumption_economics(db):
    """مصرف کامل ۱۰ جلسه: اقتصاد دقیقاً مثل رزرو عادی با قیمت تخفیف‌دار."""
    player, partner = _setup(db)
    packages_service.purchase_package(db, player, partner)

    for i in range(10):
        b = booking_service.create_booking(db, player, partner, utc_slot(24 * (i + 2) + 5))
        booking_service.accept_booking(db, partner.user, b.id)
        b.start_at = utcnow() - timedelta(hours=1)
        booking_service.complete_booking(db, partner.user, b.id)

    pkg = db.scalars(select(SessionPackage)).first()
    assert pkg.sessions_remaining == 0

    # بازیکن: بسته + ۱۰ کارمزد | پارتنر: ۱۰ × ۹۲٫۵٪ | سایت: ۱۰ × ۱۵٪
    assert user_balance(db, player) == 20_000_000 - 10 * PD - 10 * CD
    assert user_balance(db, partner.user) == 10 * SD
    assert platform_balance(db) == 10 * 2 * CD
    # جمع صفر: 10PD + 10CD == 10SD + 20CD
    assert 10 * PD + 10 * CD == 10 * SD + 10 * 2 * CD
    assert_money_consistent(db)


def test_partner_late_cancel_on_package_booking(db):
    """لغو دیرهنگام پارتنر روی جلسه بسته: بازیکن باقی‌مانده + جریمه نقدی می‌گیرد."""
    player, partner = _setup(db)
    packages_service.purchase_package(db, player, partner)
    b = booking_service.create_booking(db, player, partner, utc_slot(12))
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, partner.user, b.id)

    f = money.penalty_amount(SD)
    # بازیکن: بعد از خرید بسته فقط CD کارمزد داده؛ حالا SD + F نقد می‌گیرد
    assert user_balance(db, player) == 20_000_000 - 10 * PD - CD + SD + f
    assert user_balance(db, partner.user) == -f
    assert platform_balance(db) == 2 * CD
    # جلسه مصرف‌شده تلقی می‌شود (بسته ۹ جلسه می‌ماند)
    pkg = db.get(SessionPackage, b.package_id)
    assert pkg.sessions_remaining == 9
    assert_money_consistent(db)


def test_requester_late_cancel_on_package_booking(db):
    player, partner = _setup(db)
    packages_service.purchase_package(db, player, partner)
    b = booking_service.create_booking(db, player, partner, utc_slot(12))
    booking_service.accept_booking(db, partner.user, b.id)
    booking_service.cancel_booking(db, player, b.id)

    f = money.penalty_amount(SD)
    assert user_balance(db, partner.user) == f
    assert user_balance(db, player) == 20_000_000 - 10 * PD - CD + (SD - f)
    assert_money_consistent(db)


def test_mixed_package_and_cash_bookings(db):
    """بسته تمام شد → رزرو بعدی نقدی با قیمت عادی پارتنر."""
    player, partner = _setup(db)
    packages_service.purchase_package(db, player, partner)
    for i in range(10):
        b = booking_service.create_booking(db, player, partner, utc_slot(24 * (i + 2) + 5))
        booking_service.accept_booking(db, partner.user, b.id)
        b.start_at = utcnow() - timedelta(hours=1)
        booking_service.complete_booking(db, partner.user, b.id)

    b11 = booking_service.create_booking(db, player, partner, utc_slot(24 * 12))
    assert b11.package_id is None
    assert b11.price == HOURLY  # قیمت کامل، بدون تخفیف
    assert user_balance(db, player) == 20_000_000 - 10 * PD - 10 * CD - (HOURLY + money.payer_commission(HOURLY))
    assert_money_consistent(db)
