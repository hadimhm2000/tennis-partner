"""قالب‌بندی فارسی برای نمایش — اعداد، مبالغ، برچسب وضعیت‌ها."""
from app.utils.tz import FA_MONTHS  # noqa: F401  (صرفاً برای هم‌بخشی import)

FA_STATUS = {
    "pending": "در انتظار پاسخ",
    "accepted": "تأییدشده",
    "declined": "رد شده",
    "done": "انجام‌شده",
    "cancelled_by_requester": "لغو توسط بازیکن",
    "cancelled_by_partner": "لغو توسط پارتنر",
    "expired": "منقضی‌شده",
}

FA_ENTRY_TYPE = {
    "topup": "شارژ کیف پول",
    "reserve": "رزرو مبلغ",
    "refund": "بازگشت مبلغ",
    "partner_share": "سهم پارتنر",
    "commission": "کارمزد سایت",
    "penalty": "جریمه",
    "withdrawal": "برداشت",
}

FA_SPORT = {
    "tennis": "تنیس",
    "beach_tennis": "تنیس ساحلی",
    "paddle": "پدل",
}

FA_LEVEL = {
    "beginner": "مبتدی",
    "intermediate": "متوسط",
    "advanced": "پیشرفته",
    "pro": "حرفه‌ای",
}

FA_PLAY_TYPE = {
    "singles": "فقط بازی تکی",
    "doubles": "فقط بازی دوبل",
    "both": "تکی و دوبل",
}

FA_PLAY_TYPE_SHORT = {
    "singles": "تکی",
    "doubles": "دوبل",
    "both": "تکی/دوبل",
}

FA_MATCH_TYPE = {
    "singles": "بازی تکی",
    "doubles": "بازی دوبل",
}

FA_DMATCH_STATUS = {
    "open": "در جست‌وجوی هم‌بازی",
    "full": "تکمیل شد",
    "cancelled": "لغو شده",
}

FA_NOTIF_KIND = {
    "request": "درخواست بازی",
    "accept": "پذیرش رزرو",
    "decline": "رد رزرو",
    "cancel": "لغو بازی",
    "complete": "پایان بازی",
    "expired": "انقضای درخواست",
    "payment": "پرداخت",
    "doubles": "بازی دوبل",
    "info": "اطلاع",
}

FA_PAYMENT_STATUS = {
    "pending": "در انتظار",
    "paid": "پرداخت‌شده",
    "failed": "ناموفق",
}

FA_WITHDRAWAL_STATUS = {
    "pending": "در انتظار تسویه",
    "settled": "تسویه‌شده",
    "rejected": "رد شده",
}

_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_digits(s) -> str:
    """تبدیل ارقام لاتین به فارسی."""
    return str(s).translate(_DIGITS)


def mask_sheba(sheba: str | None) -> str:
    """شبای ماسک‌شده برای نمایش: IR•••• ۱۲۳۴"""
    if not sheba or len(sheba) < 10:
        return sheba or ""
    return f"{sheba[:4]}••••••••••••••••{sheba[-4:]}"


def toman(amount) -> str:
    """«۳۰۰٬۰۰۰ تومان» — با جداکننده فارسی و ارقام فارسی."""
    try:
        n = int(amount)
    except (TypeError, ValueError):
        return str(amount)
    sign = "-" if n < 0 else ""
    return f"{sign}{fa_digits(f'{abs(n):,}').replace(',', '٬')} تومان"


def signed_toman(amount) -> str:
    """مبلغ علامت‌دار برای دفتر کل: «+۲۷۷٬۵۰۰ تومان» / «−۳۲۲٬۵۰۰ تومان»."""
    n = int(amount)
    if n > 0:
        return f"+{toman(n)}"
    if n < 0:
        return toman(n).replace("-", "−", 1) if toman(n).startswith("-") else f"−{toman(abs(n))}"
    return toman(0)
