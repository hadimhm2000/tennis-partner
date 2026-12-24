"""قالب‌بندی فارسی برای نمایش — اعداد، مبالغ، برچسب وضعیت‌ها."""
import re

from app.utils.tz import FA_DIGITS

FA_STATUS = {
    "pending": "در انتظار پاسخ",
    "accepted": "تأییدشده",
    "declined": "رد شده",
    "done": "انجام‌شده",
    "cancelled_by_requester": "لغو توسط بازیکن",
    "cancelled_by_partner": "لغو توسط پارتنر",
    "cancelled_by_admin": "لغو توسط مدیر سایت",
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
    "subscription": "اشتراک مربی",
}

FA_SPORT = {
    "tennis": "تنیس",
    "beach_tennis": "تنیس ساحلی",
    "paddle": "پدل",
    "pickleball": "پیکل‌بال",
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
    "open": "جا دارد",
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
    "class": "کلاس",
    "message": "پیام",
    "info": "اطلاع",
}

FA_CREDENTIAL = {
    "honor": "افتخار",
    "coaching": "مدرک مربیگری",
    "referee": "مدرک داوری",
    "other": "مورد دیگر",
}

FA_CLASS_FORMAT = {
    "private": "خصوصی",
    "semi": "نیمه‌خصوصی",
    "group": "گروهی",
}

FA_PLAN = {
    "monthly": "ماهانه",
    "yearly": "سالانه",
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

_DIGITS = FA_DIGITS


def fa_digits(s) -> str:
    """تبدیل ارقام لاتین به فارسی."""
    return str(s).translate(_DIGITS)


def fa_text(s) -> str:
    """متن آماده برای نمایش: ارقام فارسی و جداکننده هزارگان فارسی."""
    return fa_digits(re.sub(r"(?<=\d),(?=\d{3})", "٬", "" if s is None else str(s)))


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


def duration(minutes) -> str:
    """«۱ ساعت و ۳۰ دقیقه»"""
    h, m = divmod(int(minutes), 60)
    parts = ([f"{h} ساعت"] if h else []) + ([f"{m} دقیقه"] if m or not h else [])
    return fa_digits(" و ".join(parts))
