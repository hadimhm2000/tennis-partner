"""اسکیماهای ورودی/خروجی API — اعتبارسنجی با پیام‌های فارسی."""
import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app import money
from app.services.errors import DomainError


Sport = Literal["tennis", "beach_tennis", "paddle", "pickleball"]
Level = Literal["beginner", "intermediate", "advanced", "pro"]


class OTPRequestIn(BaseModel):
    mobile: str = Field(..., examples=["09123456789"])

    @field_validator("mobile")
    @classmethod
    def check_mobile(cls, v: str) -> str:
        from app.security import normalize_mobile

        return normalize_mobile(v)


class OTPVerifyIn(OTPRequestIn):
    code: str = Field(..., min_length=4, max_length=12)


SHEBA_PATTERN = "IR[0-9]{24}"


def normalize_sheba(raw: str) -> str:
    """نرمال‌سازی شبا: حذف فاصله، یکسان‌سازی IR — معتبر: IR + ۲۴ رقم."""
    from app.services.errors import DomainError

    from app.security import latin_digits

    value = latin_digits(raw).upper()
    if not value:
        raise DomainError("شماره شبا را وارد کنید (IR و سپس ۲۴ رقم)")
    if not value.startswith("IR"):
        value = "IR" + value.lstrip("irIr")
    if not re.fullmatch(SHEBA_PATTERN, value):
        raise DomainError("شماره شبا باید ۲۴ رقم بعد از IR داشته باشد")
    if int(value[4:] + "1827" + value[2:4]) % 97 != 1:  # رقم کنترل استاندارد IBAN (IR = 1827)
        raise DomainError("شماره شبا درست نیست؛ یکی از رقم‌ها اشتباه وارد شده است")
    return value


def check_price(v: int) -> int:
    """قیمت آزاد است؛ فقط عددهایی که به‌وضوح اشتباه تایپی‌اند رد می‌شوند."""
    if not (money.PRICE_MIN <= v <= money.PRICE_MAX):
        raise DomainError("قیمت را کامل و به تومان بنویسید؛ مثلاً ۴۰۰٬۰۰۰")
    return v


class PartnerSportIn(BaseModel):
    sport: Sport
    level: Level
    hourly_price: int = Field(..., gt=0)

    _price = field_validator("hourly_price")(check_price)


class PartnerProfileIn(BaseModel):
    """sports برای چند رشته؛ یا به شکل قدیمی sport و level و hourly_price برای یک رشته."""
    sport: Sport | None = None
    level: Level | None = None
    hourly_price: int | None = Field(None, gt=0)
    sports: list[PartnerSportIn] = Field(default_factory=list, max_length=4)
    years_experience: int = Field(0, ge=0, le=60)
    play_location: str = Field("یزد", max_length=120)
    offers_friendly: bool = False
    play_type: Literal["singles", "doubles", "both"] = "both"
    bio: str = Field("", max_length=2000)

    @model_validator(mode="after")
    def _fill_sports(self):
        if not self.sports:
            if not (self.sport and self.level and self.hourly_price):
                raise DomainError("دست‌کم یک رشته با سطح و قیمت لازم است")
            self.sports = [PartnerSportIn(sport=self.sport, level=self.level, hourly_price=self.hourly_price)]
        return self


class ProfileIn(BaseModel):
    full_name: str = Field("", max_length=120)
    new_mobile: str | None = None  # شماره جدید — نیازمند تأیید OTP
    sheba: str | None = None  # شماره شبا برای برداشت — IR + ۲۴ رقم
    partner: PartnerProfileIn | None = None

    @field_validator("sheba")
    @classmethod
    def check_sheba(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return normalize_sheba(v)


class PhoneVerifyIn(BaseModel):
    code: str = Field(..., min_length=4, max_length=8)


class AvailabilityIn(BaseModel):
    date: datetime  # تاریخ میلادی ISO؛ نمایش شمسی است
    start_hour: int = Field(..., ge=0, le=23)
    end_hour: int = Field(..., ge=1, le=24)

    @field_validator("end_hour")
    @classmethod
    def check_hours(cls, v: int, info) -> int:
        start = info.data.get("start_hour")
        if start is not None and v <= start:
            raise DomainError("ساعت پایان باید بعد از ساعت شروع باشد")
        return v


class BookingCreateIn(BaseModel):
    """توجه: هیچ مبلغی از مرورگر پذیرفته نمی‌شود — قیمت از دیتابیس خوانده می‌شود (بخش ۸)."""
    partner_id: int
    start: datetime  # ISO 8601؛ اگر بدون منطقه زمانی باشد به‌عنوان وقت تهران گرفته می‌شود
    friendly: bool = False
    match_type: Literal["singles", "doubles"] = "singles"  # تکی یا دوبل
    sport: Sport | None = None  # اگر نیاید، رشته اول پارتنر


class BookingCancelIn(BaseModel):
    reason: str = Field("", max_length=500)


class RateIn(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    review: str = Field("", max_length=500)


class TopupIn(BaseModel):
    amount: int = Field(..., gt=0)


class PackageIn(BaseModel):
    partner_id: int
    sport: Sport | None = None


class WithdrawIn(BaseModel):
    amount: int = Field(..., gt=0)


class WithdrawalActionIn(BaseModel):
    note: str = Field("", max_length=255)


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    partner_id: int
    requester_id: int
    sport: str
    start_at: datetime
    price: int
    commission: int
    status: str
    is_friendly: bool
    match_type: str = "singles"
    package_id: int | None = None
    rating: int | None = None
    review: str | None = None
    cancel_reason: str | None = None


class DoubleMatchIn(BaseModel):
    """ساخت دعوت‌نامه بازی دوبل — کاملاً رایگان."""
    sport: Sport
    date: date
    start_hour: int = Field(..., ge=6, le=23)
    location: str = Field("یزد", max_length=120)
    level: Level = "intermediate"
    match_type: Literal["singles", "doubles"] = "doubles"  # تکی یا دوبل
    players_needed: int = Field(1, ge=1, le=3)
    note: str = Field("", max_length=500)
