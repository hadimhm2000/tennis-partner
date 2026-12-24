"""راه‌اندازی تست‌ها — دیتابیس SQLite ایزوله، تنظیمات توسعه و ابزارهای کمکی.

نکته مهم: متغیرهای محیطی «قبل از» import ماژول‌های برنامه تنظیم می‌شوند تا
تنظیمات و engine روی محیط تست ساخته شوند.
"""
import os

# پیش‌فرض SQLite؛ برای تست هم‌زمانی: TEST_DATABASE_URL=postgresql+psycopg://...
os.environ["APP_DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite:////tmp/tennis_test.db")
os.environ["APP_DEV_MODE"] = "true"
os.environ["APP_OTP_REQUEST_COOLDOWN_SECONDS"] = "0"
os.environ["APP_OTP_HOURLY_LIMIT"] = "50"
os.environ["APP_OTP_MAX_ATTEMPTS"] = "5"
os.environ["APP_OTP_IP_HOURLY_LIMIT"] = "10000"
os.environ["APP_PAYMENT_PROVIDER"] = "mock"
os.environ["APP_SMS_PROVIDER"] = "console"
os.environ["APP_USE_CELERY"] = "false"
os.environ["APP_MIN_TOPUP"] = "10000"
os.environ["APP_MIN_WITHDRAW"] = "50000"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import SessionLocal, engine
from app.main import app
from app.models import (
    Base,
    Booking,
    LedgerEntry,
    PartnerProfile,
    SessionPackage,
    User,
    Wallet,
)

def _reset_db() -> None:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


@pytest.fixture()
def db():
    """نشست دیتابیس برای تست‌های سرویس‌محور."""
    _reset_db()
    session = SessionLocal()
    yield session
    session.close()
    Base.metadata.drop_all(engine)


@pytest.fixture()
def client():
    """کلاینت HTTP برای تست‌های API."""
    _reset_db()
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(engine)


# ---------------------------------------------------------------- ابزار ساخت داده

MOBILE_SEQ = iter(range(1, 100_000))


def _next_mobile(prefix: str = "0912") -> str:
    return f"{prefix}{next(MOBILE_SEQ):07d}"


def make_user(db, name="بازیکن تست", role="player", accept_rules=True) -> User:
    from app.models import utcnow
    from app.services import wallet as wallet_service

    user = User(mobile=_next_mobile(), full_name=name, phone_verified=True, role=role)
    if accept_rules:
        user.accepted_rules_at = utcnow()
        user.password_hash = "test"  # رمز و قوانین هر دو تمام؛ خود رمز در test_password.py آزموده می‌شود
    db.add(user)
    db.flush()
    wallet_service.ensure_wallet(db, user)
    return user


def make_partner(
    db,
    name="پارتنر تست",
    price=300_000,
    sport="tennis",
    level="intermediate",
    offers_friendly=False,
    years=5,
) -> PartnerProfile:
    user = make_user(db, name=name)
    partner = PartnerProfile(
        user_id=user.id,
        sport=sport,
        level=level,
        years_experience=years,
        hourly_price=price,
        play_location="یزد",
        offers_friendly=offers_friendly,
        bio="",
    )
    db.add(partner)
    db.flush()
    return partner


def give(db, user: User, amount: int) -> Wallet:
    """شارژ مستقیم کیف پول از طریق دفتر کل (شبیه تأیید درگاه) — با commit تا خطاهای بعدی
    فقط تغییرات همان سناریو را rollback کنند."""
    from app.services import wallet as wallet_service

    wallet = wallet_service.ensure_wallet(db, user)
    wallet_service._entry(db, wallet, int(amount), "topup", description="شارژ تست")
    db.commit()
    return wallet


def next_hour_slot():
    """اسلات «ساعتِ بعد» — همیشه در آینده و حداکثر ۲ ساعت دور‌تر (برای تست یادآوری)."""
    from datetime import timedelta

    from app.utils.tz import local_date_hour_to_utc, naive_utc_to_tehran, utcnow

    local = naive_utc_to_tehran(utcnow())
    h = local.hour + 1
    if h >= 24:
        return local_date_hour_to_utc(local.date() + timedelta(days=1), 0)
    return local_date_hour_to_utc(local.date(), h)


def wide_window(db, partner: PartnerProfile, days_ahead: int = 13):
    """بازه آزاد گسترده برای کل افق ۱۴ روزهٔ رزرو (ساعت ۰ تا ۲۴)."""
    from app.services import availability as availability_service
    from app.utils.tz import next_days

    for d in next_days(days_ahead + 1):
        availability_service.add_window(db, partner, d, 0, 24)


def utc_slot(hours_ahead: float):
    """اسلات ساعتیِ گرد در آینده، نزدیک به ساعت درخواستی (كل روز آزاد است در تست‌ها)."""
    from datetime import timedelta

    from app.utils.tz import local_date_hour_to_utc, naive_utc_to_tehran, utcnow

    target = utcnow() + timedelta(hours=hours_ahead)
    local = naive_utc_to_tehran(target)
    h = local.hour if (local.minute == 0 and local.second == 0) else local.hour + 1
    if h >= 24:
        return local_date_hour_to_utc(local.date() + timedelta(days=1), 0)
    return local_date_hour_to_utc(local.date(), h)


# ---------------------------------------------------------------- ابزار صحت‌سنجی پول

def expected_escrow(db) -> int:
    """پولی که باید نزد پلتفرم نگه داشته شده باشد — از وضعیت رزروها و بسته‌ها."""
    escrow = 0
    packages = list(db.scalars(select(SessionPackage)))
    for p in packages:
        escrow += p.sessions_remaining * p.price_per_session

    for b in db.scalars(select(Booking)):
        if b.is_friendly:
            continue
        if b.status == "pending":
            escrow += b.commission_payer + b.price  # قیمت + کارمزد (بسته: جلسه + کارمزد)
        elif b.status == "accepted":
            escrow += b.price - b.commission_partner  # ۹۲٫۵٪
    return escrow


def assert_money_consistent(db) -> None:
    """قانون طلایی بخش ۸: مجموع پول قبل و بعد از هر سناریو باید برابر باشد.

    ۱) موجودی هر کیف پول == جمع رکوردهای دفتر کل آن (قابل بازسازی).
    ۲) شارژها − برداشت‌ها == جمع موجودی‌ها + پولِ در escrow.
    """
    wallets = list(db.scalars(select(Wallet)))
    balances_sum = 0
    for w in wallets:
        total = db.scalar(
            select(func.sum(LedgerEntry.amount)).where(LedgerEntry.wallet_id == w.id)
        )
        assert int(w.balance) == int(total or 0), (
            f"کیف پول {w.id}: موجودی {w.balance} اما جمع دفتر کل {total}"
        )
        balances_sum += int(w.balance)

    topups = db.scalar(
        select(func.sum(LedgerEntry.amount)).where(LedgerEntry.entry_type == "topup")
    )
    withdrawals = db.scalar(
        select(func.sum(LedgerEntry.amount)).where(LedgerEntry.entry_type == "withdrawal")
    )
    escrow_should = expected_escrow(db)
    # توجه: رکوردهای برداشت منفی‌اند → شارژ + برداشت(منفی) − موجودی‌ها = escrow
    escrow_actual = int(topups or 0) + int(withdrawals or 0) - balances_sum
    assert escrow_actual == escrow_should, (
        f"escrow واقعی {escrow_actual} اما مورد انتظار {escrow_should}"
    )


def user_balance(db, user: User) -> int:
    from app.services import wallet as wallet_service

    return wallet_service.ensure_wallet(db, user).balance


def platform_balance(db) -> int:
    from app.services import wallet as wallet_service

    return wallet_service.platform_wallet(db).balance


def entries_of(db, booking_id: int) -> list[LedgerEntry]:
    return list(
        db.scalars(select(LedgerEntry).where(LedgerEntry.booking_id == booking_id).order_by(LedgerEntry.id))
    )
