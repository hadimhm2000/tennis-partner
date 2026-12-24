"""پیکربندی برنامه — همه تنظیمات از متغیرهای محیطی یا فایل .env با پیشوند APP_ خوانده می‌شوند."""
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="APP_", extra="ignore",
        hide_input_in_errors=True,  # رمزها در لاگ خطای راه‌اندازی چاپ نشوند
    )

    # عمومی
    app_name: str = "ست یار"
    environment: str = "dev"  # dev | production
    base_url: str = "http://localhost:8000"  # برای ساخت آدرس بازگشت درگاه

    # دیتابیس — در تولید: postgresql+psycopg://user:pass@db:5432/tennis
    database_url: str = "sqlite:///./tennis.db"

    # احراز هویت
    jwt_secret: str = "CHANGE-ME-in-production-please-use-a-long-random-secret-key"
    jwt_algorithm: str = "HS256"
    jwt_expire_days: int = 30

    # کد یکبار مصرف
    otp_ttl_minutes: int = 2
    otp_length: int = 6
    otp_max_attempts: int = 5            # بیشترین تلاش برای هر کد
    otp_request_cooldown_seconds: int = 60  # فاصله حداقلی بین دو درخواست کد
    otp_hourly_limit: int = 5            # بیشترین درخواست کد در ساعت برای هر شماره
    otp_ip_hourly_limit: int = 40        # بیشترین درخواست کد در ساعت از هر شبکه (اپراتورها IP مشترک دارند)

    # پیامک: console | kavenegar | melipayamak
    sms_provider: str = "console"
    kavenegar_api_key: str = ""
    kavenegar_sender: str = ""
    melipayamak_username: str = ""
    melipayamak_password: str = ""
    melipayamak_sender: str = ""

    # پرداخت: mock | zarinpal
    payment_provider: str = "mock"
    zarinpal_merchant_id: str = ""
    zarinpal_sandbox: bool = True
    zarinpal_amount_unit: str = "toman"  # toman | rial — بر اساس مستندات روز درگاه تنظیم شود

    # قوانین عملیاتی
    booking_expiry_hours: int = 12       # انقضای درخواست بی‌پاسخ (بخش ۶ سند)
    reminder_hours_before: int = 2       # یادآوری قبل از بازی (بخش ۶ سند)
    auto_complete_after_minutes: int = 60  # پایان خودکار بازی تأییدشده: ۶۰ دقیقه بعد از شروع (طول یک رزرو)
    min_topup: int = 20_000              # حداقل شارژ کیف پول (تومان)
    min_withdraw: int = 100_000          # حداقل برداشت (تومان)
    max_days_ahead: int = 14             # افق رزرو/نمایش زمان‌های آزاد

    # اشتراک مربیان (تومان)
    coach_trial_days: int = 30
    coach_monthly_price: int = 1_000_000
    coach_yearly_price: int = 10_000_000
    coach_daily_sms_limit: int = 100     # بیشترین پیامک کلاس در روز برای هر مربی

    # زیرساخت
    use_celery: bool = False
    redis_url: str = "redis://redis:6379/0"

    # حالت توسعه: کد OTP در پاسخ API و صفحه ورود نشان داده می‌شود — در تولید حتماً False
    dev_mode: bool = True

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @model_validator(mode="after")
    def _refuse_unsafe_production(self):
        """برنامه در تولید با تنظیمات ناامن اصلاً بالا نمی‌آید — بهتر از کیف پول رایگان برای همه."""
        if not self.is_production:
            return self
        problems = []
        if self.jwt_secret.startswith("CHANGE-ME") or len(self.jwt_secret) < 32:
            problems.append("APP_JWT_SECRET باید رشته تصادفی و دست‌کم ۳۲ نویسه باشد")
        if self.dev_mode:
            problems.append("APP_DEV_MODE باید false باشد (وگرنه کد ورود به همه نشان داده می‌شود)")
        if self.payment_provider == "mock":
            problems.append("APP_PAYMENT_PROVIDER=mock در تولید یعنی شارژ رایگان؛ zarinpal بگذارید")
        if self.payment_provider == "zarinpal" and not self.zarinpal_merchant_id:
            problems.append("APP_ZARINPAL_MERCHANT_ID خالی است")
        if self.payment_provider == "zarinpal" and self.zarinpal_sandbox:
            problems.append("APP_ZARINPAL_SANDBOX باید false باشد")
        if self.sms_provider == "console":
            problems.append("APP_SMS_PROVIDER باید kavenegar یا melipayamak باشد")
        if not self.base_url.startswith("https://"):
            problems.append("APP_BASE_URL باید با https:// شروع شود (کوکی ورود فقط روی HTTPS کار می‌کند)")
        if problems:
            raise ValueError("تنظیمات تولید ناامن است:\n- " + "\n- ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
