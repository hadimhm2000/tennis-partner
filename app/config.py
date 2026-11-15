"""پیکربندی برنامه — همه تنظیمات از متغیرهای محیطی یا فایل .env با پیشوند APP_ خوانده می‌شوند."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="APP_", extra="ignore")

    # عمومی
    app_name: str = "هم‌بازی تنیس"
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

    # زیرساخت
    use_celery: bool = False
    redis_url: str = "redis://redis:6379/0"

    # حالت توسعه: کد OTP در پاسخ API و صفحه ورود نشان داده می‌شود — در تولید حتماً False
    dev_mode: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
