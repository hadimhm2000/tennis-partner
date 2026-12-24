"""محاسبات مالی — همه مبلغ‌ها عدد صحیح تومان؛ گرد کردن نیم‌به‌بالا با تقسیم صحیح.

قوانین بخش ۴ سند:
- کارمزد کل ۱۵٪ = ۷٫۵٪ بر عهده پرداخت‌کننده + ۷٫۵٪ از سهم پارتنر.
- سهم پارتنر = ۹۲٫۵٪ قیمت.
- جریمه لغو دیرهنگام = ۲۵٪ «باقی‌مانده» (= سهم پارتنر) که مستقیم به طرف مقابل می‌رود.
- بسته جلسات: قیمت هر جلسه = قیمت ساعتی با ۱۰٪ تخفیف.

همه توابع «مکمل» می‌سازند تا هیچ تومانی در گرد کردن گم نشود؛
مثلاً refund_after_penalty = remaining - penalty_amount.
"""

COMMISSION_BP = 750        # ۷٫۵٪ به واحد «نقطه از ده‌هزار»
PENALTY_BP = 2500          # ۲۵٪
PACKAGE_DISCOUNT_BP = 1000 # ۱۰٪

# پارتنر و مربی قیمت را آزادانه تعیین می‌کنند. این دو عدد فقط جلوی اشتباه تایپی را می‌گیرند
# (مثل نوشتن «۴۰۰» به‌جای ۴۰۰٬۰۰۰).
PRICE_MIN = 10_000
PRICE_MAX = 100_000_000
PACKAGE_SESSIONS = 10      # بسته ۱۰ جلسه‌ای
CANCEL_FREE_HOURS = 24     # مرز لغو بدون جریمه


def round_half_up(numerator: int, denominator: int) -> int:
    """تقسیم صحیح با گرد کردن نیم‌به‌بالا (برای اعداد نامنفی)."""
    if denominator <= 0:
        raise ValueError("مخرج باید مثبت باشد")
    return (numerator * 2 + denominator) // (2 * denominator)


def payer_commission(price: int) -> int:
    """۷٫۵٪ قیمت — کارمزد بر عهده پرداخت‌کننده (روی قیمت اضافه می‌شود)."""
    return round_half_up(price * COMMISSION_BP, 10_000)


def partner_commission(price: int) -> int:
    """۷٫۵٪ قیمت — کارمزدی که هنگام پذیرش از سهم پارتنر کنار گذاشته می‌شود."""
    return round_half_up(price * COMMISSION_BP, 10_000)


def total_commission(price: int) -> int:
    """۱۵٪ قیمت — جمع دو نیمه کارمزد."""
    return payer_commission(price) + partner_commission(price)


def partner_share(price: int) -> int:
    """۹۲٫۵٪ قیمت — سهم پارتنر که تا پایان بازی نزد پلتفرم نگه داشته می‌شود."""
    return price - partner_commission(price)


def penalty_amount(remaining: int) -> int:
    """۲۵٪ باقی‌مانده — جریمه لغو دیرهنگام."""
    return round_half_up(remaining * PENALTY_BP, 10_000)


def refund_after_penalty(remaining: int) -> int:
    """۷۵٪ باقی‌مانده — بخشی که به بازیکن برمی‌گردد (مکمل جریمه)."""
    return remaining - penalty_amount(remaining)


def package_session_price(hourly_price: int) -> int:
    """قیمت هر جلسه بسته = قیمت ساعتی با ۱۰٪ تخفیف."""
    return round_half_up(hourly_price * (10_000 - PACKAGE_DISCOUNT_BP), 10_000)
