"""تست ماژول پول — صحت اعداد صحیح، گرد کردن و مکمل‌بودن مبالغ."""
from app import money


def test_commission_is_int_and_exact_for_round_prices():
    # ۷٫۵٪ از ۳۰۰٬۰۰۰ = ۲۲٬۵۰۰
    assert money.payer_commission(300_000) == 22_500
    assert isinstance(money.payer_commission(300_000), int)
    assert money.partner_commission(300_000) == 22_500


def test_total_commission_is_15_percent():
    assert money.total_commission(400_000) == 60_000
    assert money.total_commission(600_000) == 90_000


def test_partner_share_is_92_5_percent():
    assert money.partner_share(300_000) == 277_500
    assert money.partner_share(400_000) == 370_000


def test_share_plus_commission_equals_price():
    """سهم پارتنر + کارمزد پارتنر == قیمت (هیچ تومانی گم نمی‌شود)."""
    for price in (300_000, 333_333, 417_999, 599_999, 600_000):
        assert money.partner_share(price) + money.partner_commission(price) == price


def test_penalty_complement():
    """جریمه + بازگشت == باقی‌مانده."""
    for remaining in (277_500, 250_001, 1, 99):
        assert money.penalty_amount(remaining) + money.refund_after_penalty(remaining) == remaining


def test_rounding_half_up():
    assert money.round_half_up(5, 10) == 1
    assert money.round_half_up(4, 10) == 0
    assert money.round_half_up(15, 10) == 2
    assert money.round_half_up(0, 7) == 0


def test_package_discount_10_percent():
    assert money.package_session_price(300_000) == 270_000
    assert money.package_session_price(450_000) == 405_000
    # قیمت‌های غیرگرد هم عدد صحیح می‌مانند (۳۳۳۳۳۳ × ۰٫۹ = ۲۹۹۹۹۹٫۷ → ۳۰۰۰۰۰)
    assert money.package_session_price(333_333) == 300_000


def test_plan_constants():
    # محدوده ۳۰۰ تا ۶۰۰ هزار به خواسته مالک برداشته شد؛ فقط سد اشتباه تایپی مانده است
    assert money.PRICE_MIN < 300_000 and money.PRICE_MAX > 600_000
    assert money.PACKAGE_SESSIONS == 10
    assert money.CANCEL_FREE_HOURS == 24
