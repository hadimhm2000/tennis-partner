"""زمان — ذخیره UTC، نمایش شمسی، منطقه زمانی Asia/Tehran (بخش ۲ سند)."""
from datetime import date, datetime, timedelta, timezone

import jdatetime

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))  # Iran Standard Time (+03:30)


def utcnow() -> datetime:
    """UTC جاری به‌صورت ساده — استاندارد ذخیره‌سازی پروژه."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def tehran_now() -> datetime:
    """لحظه جاری به وقت تهران (آگاه از منطقه زمانی)."""
    return datetime.now(TEHRAN_TZ)


def naive_utc_to_tehran(dt: datetime) -> datetime:
    """تبدیل UTC ساده به وقت تهران."""
    return dt.replace(tzinfo=timezone.utc).astimezone(TEHRAN_TZ)


def tehran_to_naive_utc(dt: datetime) -> datetime:
    """تبدیل وقت تهران (آگاه یا ساده) به UTC ساده برای ذخیره."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TEHRAN_TZ)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def local_date_hour_to_utc(d: date, hour: int) -> datetime:
    """ساخت لحظه UTC از «تاریخ و ساعت به وقت تهران» — برای اسلات‌های رزرو."""
    local = datetime(d.year, d.month, d.day, hour, 0, tzinfo=TEHRAN_TZ)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_hour(hour: int) -> str:
    """۱۷ → «۱۷:۰۰»"""
    return f"{int(hour)}:00".translate(FA_DIGITS)


FA_MONTHS = [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
]
FA_WEEKDAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"]


def format_shamsi_time(dt_local: datetime) -> str:
    """«۱۷:۳۰» — ورودی به وقت تهران."""
    return f"{dt_local.hour}:{dt_local.minute:02d}".translate(FA_DIGITS)


def to_jalali(d: date | datetime) -> jdatetime.date:
    src = d.date() if isinstance(d, datetime) else d
    return jdatetime.date.fromgregorian(date=src)


def format_shamsi_date(d: date | datetime, with_weekday: bool = True) -> str:
    """«سه‌شنبه ۱۴ آبان ۱۴۰۳»"""
    j = to_jalali(d)
    wd = FA_WEEKDAYS[j.weekday()] + " " if with_weekday else ""
    return f"{wd}{j.day} {FA_MONTHS[j.month - 1]} {j.year}".translate(FA_DIGITS)


def shamsi_parts(d: date) -> dict:
    """اجزای تاریخ برای نوار روزها: نام روز، شماره، ماه و نسبت به امروز."""
    j = to_jalali(d)
    delta = (d - tehran_now().date()).days
    return {
        "weekday": FA_WEEKDAYS[j.weekday()],
        "day": str(j.day).translate(FA_DIGITS),
        "month": FA_MONTHS[j.month - 1],
        "relative": {0: "امروز", 1: "فردا"}.get(delta, FA_WEEKDAYS[j.weekday()]),
        "is_weekend": j.weekday() >= 5,
    }


def format_shamsi_datetime(dt_utc: datetime) -> str:
    """«سه‌شنبه ۱۴ آبان ۱۴۰۳، ساعت ۱۷» — ورودی UTC."""
    local = naive_utc_to_tehran(dt_utc)
    return f"{format_shamsi_date(local)}، ساعت {fa_hour(local.hour)}"


def parse_date_or_none(s: str | None) -> date | None:
    """«YYYY-MM-DD» میلادی به date؛ در خطا None."""
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def next_days(n: int) -> list[date]:
    """n روز آینده (به وقت تهران) برای نمایش زمان‌های آزاد."""
    today = tehran_now().date()
    return [today + timedelta(days=i) for i in range(n)]
