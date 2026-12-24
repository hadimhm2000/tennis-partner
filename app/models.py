"""مدل‌های داده — دقیقاً مطابق بخش ۳ سند.

قراردادها:
- همه مبلغ‌ها «عدد صحیح تومان» هستند؛ هرگز float (بخش ۴).
- همه زمان‌ها به‌صورت UTC ساده (naive) ذخیره می‌شوند و نمایش شمسی/تهرانی در لایه نمایش است (بخش ۲).
"""
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    """UTC جاری به‌صورت ساده — همه زمان‌ها با همین تابع ساخته می‌شوند."""
    from datetime import timezone

    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------- کاربر و پارتنر

class User(Base):
    """User سند: id، موبایل (یکتا)، نام، موبایل تأییدشده، نقش (بازیکن یا ادمین)."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    mobile: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120), default="")
    phone_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    pending_mobile: Mapped[str | None] = mapped_column(String(16), nullable=True)  # برای تغییر شماره
    role: Mapped[str] = mapped_column(String(16), default="player")  # player | admin
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    accepted_rules_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # تأیید قوانین (بخش ۹)
    sheba: Mapped[str | None] = mapped_column(String(26), nullable=True)  # شماره شبا برای واریز برداشت‌ها (IR + ۲۴ رقم)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    wallet: Mapped["Wallet | None"] = relationship(back_populates="user", uselist=False)
    partner_profile: Mapped["PartnerProfile | None"] = relationship(back_populates="user", uselist=False)

    @property
    def display_name(self) -> str:
        """نام قابل نمایش به دیگران — شماره موبایل هیچ‌وقت به کاربر دیگر نشان داده نمی‌شود."""
        return self.full_name or f"بازیکن {self.id}"

    __table_args__ = (CheckConstraint("role IN ('player','admin')", name="ck_user_role"),)


class PartnerProfile(Base):
    """PartnerProfile سند: رشته، سطح، سال سابقه، قیمت ساعتی (۳۰۰ تا ۶۰۰ هزار)، محل بازی، هم‌بازی دوستانه."""
    __tablename__ = "partner_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    sport: Mapped[str] = mapped_column(String(16))            # tennis | beach_tennis | paddle
    level: Mapped[str] = mapped_column(String(16))            # beginner | intermediate | advanced | pro
    years_experience: Mapped[int] = mapped_column(Integer, default=0)
    hourly_price: Mapped[int] = mapped_column(BigInteger)     # تومان؛ اعتبارسنجی بازه در سرویس
    play_location: Mapped[str] = mapped_column(String(120), default="یزد")  # شروع با یک شهر: یزد (بخش ۹)
    offers_friendly: Mapped[bool] = mapped_column(Boolean, default=False)   # هم‌بازی دوستانه (رایگان)
    play_type: Mapped[str] = mapped_column(String(16), default="both")     # singles | doubles | both — تکی/دوبل/هر دو
    bio: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped[User] = relationship(back_populates="partner_profile")
    availability_windows: Mapped[list["AvailabilityWindow"]] = relationship(
        back_populates="partner", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("sport IN ('tennis','beach_tennis','paddle')", name="ck_partner_sport"),
        CheckConstraint("level IN ('beginner','intermediate','advanced','pro')", name="ck_partner_level"),
        CheckConstraint("hourly_price >= 300000 AND hourly_price <= 600000", name="ck_partner_price_range"),
        CheckConstraint("play_type IN ('singles','doubles','both')", name="ck_partner_play_type"),
    )


class AvailabilityWindow(Base):
    """AvailabilityWindow سند: پارتنر، تاریخ، ساعت شروع، ساعت پایان (به وقت محلی تهران)."""
    __tablename__ = "availability_windows"

    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partner_profiles.id"), index=True)
    date: Mapped[date] = mapped_column(Date)   # تاریخ میلادی ذخیره، شمسی نمایش داده می‌شود
    start_hour: Mapped[int] = mapped_column(Integer)
    end_hour: Mapped[int] = mapped_column(Integer)

    partner: Mapped[PartnerProfile] = relationship(back_populates="availability_windows")

    __table_args__ = (
        CheckConstraint("start_hour >= 0 AND end_hour <= 24 AND start_hour < end_hour", name="ck_window_hours"),
        Index("ix_window_partner_date", "partner_id", "date"),
    )


# ---------------------------------------------------------------- رزرو

class Booking(Base):
    """Booking سند: درخواست‌دهنده، پارتنر، شروع، قیمت (صحیح)، کارمزد، وضعیت، دلیل لغو، امتیاز و نظر.

    هر رزرو یک ساعت است (اسلات ساعتی)؛ end = start + 1 ساعت.
    وضعیت‌ها: pending، accepted، declined، done، cancelled_by_partner،
    cancelled_by_requester و expired (بخش ۶: انقضای درخواست بی‌پاسخ).
    """
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(primary_key=True)
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partner_profiles.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime)  # UTC
    price: Mapped[int] = mapped_column(BigInteger, default=0)          # تومان صحیح؛ صفر = هم‌بازی دوستانه
    commission_payer: Mapped[int] = mapped_column(BigInteger, default=0)   # ۷٫۵٪ — هنگام درخواست
    commission_partner: Mapped[int] = mapped_column(BigInteger, default=0) # ۷٫۵٪ — هنگام پذیرش
    commission: Mapped[int] = mapped_column(BigInteger, default=0)     # جمع ۱۵٪ — هنگام پذیرش
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_friendly: Mapped[bool] = mapped_column(Boolean, default=False)  # هم‌بازی دوستانه: قیمت صفر، بدون کارمزد
    match_type: Mapped[str] = mapped_column(String(16), default="singles")  # singles | doubles — تکی یا دوبل
    package_id: Mapped[int | None] = mapped_column(ForeignKey("session_packages.id"), nullable=True)
    rating: Mapped[int | None] = mapped_column(Integer)                # ۱ تا ۵
    review: Mapped[str | None] = mapped_column(Text, nullable=True)
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    partner: Mapped[PartnerProfile] = relationship(foreign_keys=[partner_id])
    package: Mapped["SessionPackage | None"] = relationship(back_populates="bookings")

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','accepted','declined','done',"
            "'cancelled_by_partner','cancelled_by_requester','cancelled_by_admin','expired')",
            name="ck_booking_status",
        ),
        CheckConstraint("rating IS NULL OR (rating >= 1 AND rating <= 5)", name="ck_booking_rating"),
        CheckConstraint("price >= 0", name="ck_booking_price_nonneg"),
        CheckConstraint("match_type IN ('singles','doubles')", name="ck_booking_match_type"),
        Index("ix_booking_partner_status", "partner_id", "status"),
        Index("ix_booking_requester_status", "requester_id", "status"),
        Index("ix_booking_start_at", "start_at"),
        # ضامن نهایی جلوگیری از رزرو هم‌زمان؛ باید اینجا هم باشد وگرنه مایگریشن خودکار بعدی حذفش می‌کند
        Index(
            "uq_active_booking_slot", "partner_id", "start_at", unique=True,
            postgresql_where=text("status IN ('pending', 'accepted')"),
            sqlite_where=text("status IN ('pending', 'accepted')"),
        ),
    )


# ---------------------------------------------------------------- کیف پول و دفتر کل

class Wallet(Base):
    """Wallet سند: user_id، موجودی. کیف پول پلتفرم user_id تهی دارد و از PlatformAccount اشاره می‌شود."""
    __tablename__ = "wallets"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True, nullable=True, index=True)
    balance: Mapped[int] = mapped_column(BigInteger, default=0)  # تومان صحیح

    user: Mapped[User | None] = relationship(back_populates="wallet")
    ledger_entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="wallet")

    # موجودی همیشه باید با جمع رکوردهای دفتر کل برابر باشد (بخش ۳ و ۸ سند)


class PlatformAccount(Base):
    """PlatformAccount سند: یک کیف پول مخصوص درآمد سایت (کارمزد)."""
    __tablename__ = "platform_account"

    id: Mapped[int] = mapped_column(primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    wallet: Mapped[Wallet] = relationship()


class LedgerEntry(Base):
    """LedgerEntry سند: wallet_id، booking_id، مبلغ (مثبت یا منفی)، نوع، زمان.

    انواع: شارژ (topup)، رزرو (reserve)، بازگشت (refund)، سهم پارتنر (partner_share)،
    کارمزد (commission)، جریمه (penalty)، برداشت (withdrawal).
    """
    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), index=True)
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id"), nullable=True, index=True)
    package_id: Mapped[int | None] = mapped_column(ForeignKey("session_packages.id"), nullable=True, index=True)
    amount: Mapped[int] = mapped_column(BigInteger)  # مثبت = اعتبار، منفی = بدهی
    entry_type: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    wallet: Mapped[Wallet] = relationship(back_populates="ledger_entries")
    booking: Mapped[Booking | None] = relationship(back_populates="ledger_entries")
    package: Mapped["SessionPackage | None"] = relationship()

    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('topup','reserve','refund','partner_share','commission','penalty','withdrawal')",
            name="ck_ledger_type",
        ),
    )


Booking.ledger_entries = relationship("LedgerEntry", back_populates="booking")


# ---------------------------------------------------------------- بسته جلسات و پرداخت

class SessionPackage(Base):
    """SessionPackage سند: خریدار، پارتنر، جلسات باقی‌مانده، قیمت هر جلسه (با ۱۰٪ تخفیف)."""
    __tablename__ = "session_packages"

    id: Mapped[int] = mapped_column(primary_key=True)
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partner_profiles.id"), index=True)
    sessions_total: Mapped[int] = mapped_column(Integer)      # پیش‌فرض ۱۰
    sessions_remaining: Mapped[int] = mapped_column(Integer)
    price_per_session: Mapped[int] = mapped_column(BigInteger)  # قیمت ساعتی پارتنر با ۱۰٪ تخفیف
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    requester: Mapped[User] = relationship(foreign_keys=[requester_id])
    partner: Mapped[PartnerProfile] = relationship(foreign_keys=[partner_id])
    bookings: Mapped[list[Booking]] = relationship(back_populates="package")

    __table_args__ = (
        CheckConstraint("sessions_remaining >= 0 AND sessions_remaining <= sessions_total", name="ck_pkg_sessions"),
    )


class Payment(Base):
    """Payment سند: وضعیت و کد پیگیری درگاه برای شارژ کیف پول.

    purpose: topup (شارژ معمولی) | booking (پرداخت مستقیم هزینه رزرو) | package (خرید بسته).
    اگر purpose != topup باشد، پس از تأیید پرداخت همان عملیات اصلی به‌صورت خودکار انجام می‌شود.
    """
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)  # تومان صحیح
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | paid | failed
    authority: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)  # کد پیگیری درگاه
    gateway_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    purpose: Mapped[str] = mapped_column(String(16), default="topup")  # topup | booking | package
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("partner_profiles.id"), nullable=True)
    slot_start_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # شروع اسلات برای purpose=booking
    match_type: Mapped[str] = mapped_column(String(16), default="singles")  # تکی/دوبل برای رزرو معلق
    result_note: Mapped[str] = mapped_column(String(255), default="")  # نتیجه عملیات خودکار پس از پرداخت
    result_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # آیا رزرو/بسته واقعاً ثبت شد؟
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped[User] = relationship()

    __table_args__ = (
        CheckConstraint("status IN ('pending','paid','failed')", name="ck_payment_status"),
        CheckConstraint("purpose IN ('topup','booking','package')", name="ck_payment_purpose"),
    )


class SmsLog(Base):
    """SmsLog سند: گیرنده، متن، وضعیت ارسال، زمان."""
    __tablename__ = "sms_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    recipient: Mapped[str] = mapped_column(String(16), index=True)
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued | sent | failed | dev
    provider_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    __table_args__ = (CheckConstraint("status IN ('queued','sent','failed','dev')", name="ck_sms_status"),)


# ---------------------------------------------------------------- زیرساخت احراز هویت و تسویه

class SiteNotification(Base):
    """اعلان درون‌سایتی — بلافاصله بعد از هر رویداد (درخواست بازی، پذیرش، ...) ساخته می‌شود.

    زنگوله ناوبری شمار خوانده‌نشده‌ها را نشان می‌دهد؛ کاربر با باز کردن اعلان آن را می‌خواند.
    """
    __tablename__ = "site_notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24), default="info")  # request | accept | decline | cancel | complete | expired | payment | doubles | info
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(160), default="")  # مسیر داخلی برای رفتن به جزئیات
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id"), nullable=True, index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    user: Mapped[User] = relationship()

    __table_args__ = (
        CheckConstraint(
            "kind IN ('request','accept','decline','cancel','complete','expired','payment','doubles','info')",
            name="ck_notif_kind",
        ),
    )


class SlotAlert(Base):
    """«خبرم کن» — اگر ساعت پُر پارتنر آزاد شد، به کاربر اعلان بده."""
    __tablename__ = "slot_alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partner_profiles.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime)  # UTC
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped[User] = relationship()

    __table_args__ = (
        UniqueConstraint("user_id", "partner_id", "start_at", name="uq_slot_alert"),
        Index("ix_slot_alert_slot", "partner_id", "start_at"),
    )


# ---------------------------------------------------------------- بازی دوبل (پیدا کردن هم‌بازی)

class DoubleMatch(Base):
    """دعوت‌نامه بازی دوبل — رایگان؛ بازیکن‌ها برای تکمیل تیم ۲ یا ۳ نفره دعوت می‌کنند."""
    __tablename__ = "double_matches"

    id: Mapped[int] = mapped_column(primary_key=True)
    creator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    sport: Mapped[str] = mapped_column(String(16))            # tennis | beach_tennis | paddle
    date: Mapped[date] = mapped_column(Date)                  # تاریخ بازی (میلادی ذخیره، شمسی نمایش)
    start_hour: Mapped[int] = mapped_column(Integer)          # ساعت شروع به وقت تهران
    location: Mapped[str] = mapped_column(String(120), default="یزد")
    level: Mapped[str] = mapped_column(String(16), default="intermediate")  # سطح موردانتظار هم‌بازی
    match_type: Mapped[str] = mapped_column(String(16), default="doubles")  # singles | doubles — تکی یا دوبل
    players_needed: Mapped[int] = mapped_column(Integer, default=1)  # چند نفر دیگر لازم است (۱ تا ۳)
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | full | cancelled
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    creator: Mapped[User] = relationship(foreign_keys=[creator_id])
    players: Mapped[list["DoubleMatchPlayer"]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint("sport IN ('tennis','beach_tennis','paddle')", name="ck_dmatch_sport"),
        CheckConstraint("level IN ('beginner','intermediate','advanced','pro')", name="ck_dmatch_level"),
        CheckConstraint("players_needed >= 1 AND players_needed <= 3", name="ck_dmatch_needed"),
        CheckConstraint("status IN ('open','full','cancelled')", name="ck_dmatch_status"),
        CheckConstraint("match_type IN ('singles','doubles')", name="ck_dmatch_match_type"),
        CheckConstraint("start_hour >= 0 AND start_hour <= 23", name="ck_dmatch_hour"),
        Index("ix_dmatch_date", "date", "status"),
    )


class DoubleMatchPlayer(Base):
    """شرکت‌کننده بازی دوبل — سازنده خودش نفر اول است و بقیه با «پیوستن» اضافه می‌شوند."""
    __tablename__ = "double_match_players"

    id: Mapped[int] = mapped_column(primary_key=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("double_matches.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    match: Mapped[DoubleMatch] = relationship(back_populates="players")
    user: Mapped[User] = relationship()

    __table_args__ = (UniqueConstraint("match_id", "user_id", name="uq_dmatch_player"),)


class OtpRequest(Base):
    """درخواست کد یکبار مصرف — برای محدودیت تعداد درخواست و تلاش ورود (بخش ۸)."""
    __tablename__ = "otp_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    mobile: Mapped[str] = mapped_column(String(16), index=True)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True, index=True)  # سقف درخواست هر شبکه
    code_hash: Mapped[str] = mapped_column(String(128))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class WithdrawalRequest(Base):
    """درخواست برداشت پارتنر از کیف پول — تسویه دستی/شبا (بخش ۹ سند).

    رکورد دفتر کل نوع برداشت فقط هنگام تسویه توسط ادمین نوشته می‌شود.
    """
    __tablename__ = "withdrawal_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | settled | rejected
    sheba: Mapped[str] = mapped_column(String(26), default="")  # شبا ثبت‌شده کاربر هنگام درخواست
    note: Mapped[str] = mapped_column(String(255), default="")  # شماره پیگیری یا توضیح تسویه
    held: Mapped[bool] = mapped_column(Boolean, default=False)  # مبلغ از کیف پول کنار گذاشته شده است
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped[User] = relationship()

    __table_args__ = (
        CheckConstraint("status IN ('pending','settled','rejected')", name="ck_withdrawal_status"),
        UniqueConstraint("user_id", "created_at", name="uq_withdrawal_user_time"),
    )
