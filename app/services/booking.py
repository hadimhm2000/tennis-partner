"""سرویس رزرو — چرخه عمر کامل درخواست بازی (بخش ۴ و ۵ و ۶ سند).

قواعد کلیدی:
- قیمت همیشه از دیتابیس خوانده می‌شود؛ هرگز از مرورگر (بخش ۸).
- جلوگیری از رزرو هم‌زمان یک ساعت: قفل ردیف پارتنر + بررسی هم‌پوشانی +
  قید یکتایی جزئی (partner_id, start_at) روی وضعیت‌های فعال در دیتابیس.
- هر رزرو یک ساعت کامل است؛ زمان‌ها UTC ذخیره و شمسی نمایش داده می‌شوند.
"""
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import AvailabilityWindow, Booking, PartnerProfile, PartnerSport, User
from app.services import availability as availability_service
from app.services import notifications, packages as packages_service, slot_alerts
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.utils.tz import naive_utc_to_tehran, utcnow

ACTIVE_STATUSES = ("pending", "accepted")

# قوانین هنگام ورود پذیرفته می‌شوند و دیگر وسط کار پرسیده نمی‌شوند.


def check_slot(
    db: Session,
    requester: User,
    partner: PartnerProfile,
    start_utc: datetime,
    friendly: bool = False,
    match_type: str = "singles",
    sport: str | None = None,
) -> None:
    """همه شرط‌های رزرو به‌جز پول — پیش از فرستادن کاربر به درگاه هم صدا زده می‌شود."""
    settings = get_settings()

    if requester.id == partner.user_id:
        raise DomainError("نمی‌توانید از خودتان رزرو کنید")

    if not partner.is_listed:
        raise DomainError("این پارتنر فعلاً رزرو نمی‌پذیرد")
    if partner.offer(sport) is None:
        raise DomainError("این پارتنر در این رشته بازی نمی‌کند")

    if match_type not in ("singles", "doubles"):
        raise DomainError("نوع بازی فقط تکی یا دوبل می‌تواند باشد")
    if not friendly and partner.play_type != "both" and partner.play_type != match_type:
        label = "تکی" if partner.play_type == "singles" else "دوبل"
        raise DomainError(f"این پارتنر فقط برای بازی {label} آماده است")

    now = utcnow()
    if start_utc <= now:
        raise DomainError("زمان شروع باید در آینده باشد")
    # توجه: تهران UTC+3:30 است؛ «ساعت کامل» به وقت تهران سنجیده می‌شود نه UTC
    local = naive_utc_to_tehran(start_utc)
    if local.minute != 0 or local.second != 0:
        raise DomainError("رزرو فقط برای ساعت کامل انجام می‌شود (مثال: ۱۷:۰۰)")
    if (local.date() - naive_utc_to_tehran(now).date()).days > settings.max_days_ahead:
        raise DomainError(f"بیشترین افق رزرو {settings.max_days_ahead} روز آینده است")

    if friendly and not partner.offers_friendly:
        raise DomainError("این پارتنر هم‌بازی دوستانه (رایگان) ارائه نمی‌دهد")

    if not availability_service.has_slot(db, partner.id, local.date(), local.hour):
        raise DomainError("این ساعت داخل زمان‌های آزاد پارتنر نیست")

    # قفل ردیف پارتنر برای جلوگیری از رزرو هم‌زمان یک ساعت (بخش ۶)
    wallet_service.lock_rows(db, PartnerProfile, [partner.id])

    clash = db.scalars(
        select(Booking).where(
            Booking.partner_id == partner.id,
            Booking.start_at == start_utc,
            Booking.status.in_(ACTIVE_STATUSES),
        )
    ).first()
    if clash:
        raise DomainError("این ساعت قبلاً برای این پارتنر رزرو شده است")

    own_clash = db.scalars(
        select(Booking).where(
            Booking.requester_id == requester.id,
            Booking.start_at == start_utc,
            Booking.status.in_(ACTIVE_STATUSES),
        )
    ).first()
    if own_clash:
        raise DomainError("شما در این ساعت رزرو دیگری دارید")


def create_booking(
    db: Session,
    requester: User,
    partner: PartnerProfile,
    start_utc: datetime,
    friendly: bool = False,
    match_type: str = "singles",
    sport: str | None = None,
) -> Booking:
    """ایجاد درخواست رزرو — قیمت فقط از دیتابیس؛ رزرو پول طبق بخش ۴.

    match_type: تکی (singles) یا دوبل (doubles) — باید با play_type پارتنر سازگار باشد.
    """
    check_slot(db, requester, partner, start_utc, friendly, match_type, sport)
    offer = partner.offer(sport)

    # قیمت فقط از دیتابیس (بخش ۸) — با بسته: قیمت جلسه با تخفیف
    package = None
    if friendly:
        price = 0
    else:
        package = packages_service.get_active_package(db, requester.id, partner.id, offer.sport)
        price = package.price_per_session if package else offer.hourly_price

    booking = Booking(
        requester_id=requester.id,
        partner_id=partner.id,
        sport=offer.sport,
        start_at=start_utc,
        price=price,
        is_friendly=friendly,
        match_type=match_type,
        status="pending",
        package_id=package.id if package else None,
    )
    # همه یا هیچ: اگر کسر پول ممکن نشود، خود رزرو هم نباید بماند — حتی وقتی
    # فراخواننده خطا را می‌گیرد و ادامه می‌دهد (مثل رزرو خودکار پس از پرداخت).
    with db.begin_nested():
        db.add(booking)
        db.flush()
        wallet_service.hold_booking_funds(db, booking)
    notifications.notify_booking_event(db, "request", booking)
    return booking


def _load_and_check(db: Session, user: User, booking_id: int, lock: bool = False) -> Booking:
    # lock=True: دو کلیک هم‌زمان روی لغو/پذیرش نباید دو بار پول جابه‌جا کند
    if lock:
        db.flush()  # populate_existing تغییرات ذخیره‌نشده را بازنویسی می‌کند
    booking = (
        db.get(Booking, booking_id, with_for_update=True, populate_existing=True)
        if lock else db.get(Booking, booking_id)
    )
    if booking is None:
        raise DomainError("رزرو پیدا نشد", 404)
    if user.role != "admin" and user.id not in (booking.requester_id, booking.partner.user_id):
        # هر کاربر فقط به رزروهای خودش دسترسی دارد (بخش ۸)
        raise DomainError("به این رزرو دسترسی ندارید", 403)
    return booking


def get_booking(db: Session, user: User, booking_id: int) -> Booking:
    return _load_and_check(db, user, booking_id)


def accept_booking(db: Session, user: User, booking_id: int) -> Booking:
    """پذیرش پارتنر — کارمزد ۱۵٪ همان لحظه ثبت و برگشت‌ناپذیر می‌شود."""
    booking = _load_and_check(db, user, booking_id, lock=True)
    if booking.partner.user_id != user.id:
        raise DomainError("فقط پارتنر می‌تواند درخواست را بپذیرد", 403)
    if booking.status != "pending":
        raise DomainError("این درخواست در وضعیت قابل پذیرش نیست")
    if booking.start_at <= utcnow():
        raise DomainError("زمان شروع گذشته است؛ درخواست قابل پذیرش نیست")

    wallet_service.settle_commission(db, booking)
    booking.status = "accepted"
    notifications.notify_booking_event(db, "accept", booking)
    return booking


def decline_booking(db: Session, user: User, booking_id: int) -> Booking:
    """رد درخواست — بازگشت کامل مبلغ و کارمزد به بازیکن."""
    booking = _load_and_check(db, user, booking_id, lock=True)
    if booking.partner.user_id != user.id:
        raise DomainError("فقط پارتنر می‌تواند درخواست را رد کند", 403)
    if booking.status != "pending":
        raise DomainError("این درخواست در وضعیت قابل رد کردن نیست")

    wallet_service.release_hold(db, booking)
    booking.status = "declined"
    notifications.notify_booking_event(db, "decline", booking)
    slot_alerts.notify_slot_free(db, booking.partner, booking.start_at)
    return booking


def expire_booking(db: Session, booking: Booking) -> Booking:
    """انقضای درخواست بی‌پاسخ — بازگشت کامل مبلغ و کارمزد (بخش ۶ سند)."""
    if booking.status != "pending":
        return booking
    wallet_service.release_hold(db, booking)
    booking.status = "expired"
    notifications.notify_booking_event(db, "expired", booking)
    slot_alerts.notify_slot_free(db, booking.partner, booking.start_at)
    return booking


def cancel_initiator(booking: Booking, user: User) -> str:
    """چه کسی لغو می‌کند: requester | partner | admin (ادمین هیچ طرفی را جریمه نمی‌کند)."""
    if user.id == booking.requester_id:
        return "requester"
    if user.id == booking.partner.user_id:
        return "partner"
    return "admin"


def cancel_booking(db: Session, user: User, booking_id: int, reason: str = "") -> Booking:
    """لغو توسط بازیکن یا پارتنر — قواعد بخش ۴ بر اساس فاصله تا شروع.

    قبل از پذیرش: بازگشت کامل مبلغ و کارمزد.
    بعد از پذیرش: بیش از ۲۴ ساعت بدون جریمه؛ کمتر از ۲۴ ساعت با جریمه ۲۵٪.
    """
    booking = _load_and_check(db, user, booking_id, lock=True)
    if booking.status not in ACTIVE_STATUSES:
        raise DomainError("این رزرو در وضعیت قابل لغو نیست")

    if booking.start_at <= utcnow():
        raise DomainError("ساعت بازی رسیده یا گذشته است؛ دیگر نمی‌توان رزرو را لغو کرد")

    initiator = cancel_initiator(booking, user)
    if booking.status == "pending":
        wallet_service.release_hold(db, booking)  # بازگشت کامل قبل از پذیرش
    else:
        wallet_service.settle_cancellation(db, booking, initiator)

    booking.status = f"cancelled_by_{initiator}"
    booking.cancel_reason = reason or None
    notifications.notify_booking_event(db, "cancel", booking)
    slot_alerts.notify_slot_free(db, booking.partner, booking.start_at)
    return booking


def complete_booking(db: Session, user: User, booking_id: int) -> Booking:
    """پایان بازی — ۹۲٫۵٪ قیمت به کیف پول پارتنر واریز می‌شود."""
    booking = _load_and_check(db, user, booking_id, lock=True)
    if booking.status != "accepted":
        raise DomainError("فقط رزرو تأییدشده قابل اتمام است")
    if utcnow() < booking.start_at:
        raise DomainError("پایان بازی را پس از زمان شروع آن ثبت کنید")

    return _finalize_completion(db, booking)


def _finalize_completion(db: Session, booking: Booking) -> Booking:
    """واریز سهم پارتنر و بستن رزرو — مشترک بین ثبت دستی و پایان خودکار."""
    wallet_service.payout_partner(db, booking)
    booking.status = "done"
    notifications.notify_booking_event(db, "complete", booking)
    return booking


def auto_complete_booking(db: Session, booking: Booking) -> Booking:
    """پایان خودکار بازی — وقتی زمان بازی تمام شد و رزرو لغو نشده، بدون انتظار برای تأیید کاربر.

    فقط رزروهای «تأییدشده» بسته می‌شوند؛ شرط زمانی را فراخواننده (maintenance) بررسی می‌کند.
    """
    if booking.status != "accepted":
        return booking
    return _finalize_completion(db, booking)


def rate_booking(db: Session, user: User, booking_id: int, rating: int, review: str = "") -> Booking:
    """ثبت امتیاز و نظر بازیکن پس از پایان بازی."""
    booking = _load_and_check(db, user, booking_id, lock=True)
    if booking.requester_id != user.id:
        raise DomainError("فقط بازیکنِ درخواست‌دهنده می‌تواند امتیاز بدهد", 403)
    if booking.status != "done":
        raise DomainError("امتیازدهی فقط پس از پایان بازی ممکن است")
    if booking.rating is not None:
        raise DomainError("برای این بازی قبلاً امتیاز ثبت شده است")
    if not (1 <= int(rating) <= 5):
        raise DomainError("امتیاز باید بین ۱ تا ۵ باشد")

    booking.rating = int(rating)
    booking.review = (review or "").strip()[:500] or None
    return booking


def list_bookings(
    db: Session, user: User, role: str = "requester", when: str = "upcoming"
) -> list[Booking]:
    """GET /me/bookings?role=requester|partner&when=upcoming|past"""
    now = utcnow()
    stmt = select(Booking).options(
        selectinload(Booking.requester), selectinload(Booking.partner).selectinload(PartnerProfile.user)
    )
    if role == "partner":
        stmt = stmt.join(PartnerProfile, Booking.partner_id == PartnerProfile.id).where(
            PartnerProfile.user_id == user.id
        )
    else:
        stmt = stmt.where(Booking.requester_id == user.id)

    if when == "upcoming":
        stmt = stmt.where(Booking.start_at >= now, Booking.status.in_(ACTIVE_STATUSES))
    else:
        stmt = stmt.where(or_(Booking.start_at < now, Booking.status.notin_(ACTIVE_STATUSES)))
    stmt = stmt.order_by(Booking.start_at.asc() if when == "upcoming" else Booking.start_at.desc())
    return list(db.scalars(stmt))


def partner_rating(db: Session, partner_id: int) -> tuple[float, int]:
    """میانگین امتیاز و تعداد آرای رزروهای انجام‌شده."""
    avg = db.scalar(
        select(func.avg(Booking.rating)).where(
            Booking.partner_id == partner_id, Booking.rating.isnot(None)
        )
    )
    count = db.scalar(
        select(func.count(Booking.id)).where(
            Booking.partner_id == partner_id, Booking.rating.isnot(None)
        )
    )
    return (round(float(avg), 1) if avg is not None else 0.0), int(count or 0)


def partner_ratings(db: Session, partner_ids: list[int]) -> dict[int, tuple[float, int]]:
    """میانگین و تعداد امتیاز چند پارتنر با یک پرس‌وجو (برای فهرست‌ها)."""
    if not partner_ids:
        return {}
    rows = db.execute(
        select(Booking.partner_id, func.avg(Booking.rating), func.count(Booking.rating))
        .where(Booking.partner_id.in_(partner_ids), Booking.rating.isnot(None))
        .group_by(Booking.partner_id)
    )
    return {pid: (round(float(avg), 1), int(count)) for pid, avg, count in rows}


def partner_reviews(db: Session, partner_id: int, limit: int = 6) -> list[Booking]:
    """تازه‌ترین نظرهای نوشته‌شده درباره یک پارتنر."""
    return list(db.scalars(
        select(Booking)
        .where(Booking.partner_id == partner_id, Booking.review.isnot(None))
        .options(selectinload(Booking.requester))
        .order_by(Booking.start_at.desc())
        .limit(limit)
    ))


def next_booking(db: Session, user: User) -> Booking | None:
    """نزدیک‌ترین بازی پیشِ روی کاربر — چه بازیکن باشد چه پارتنر."""
    return db.scalars(
        select(Booking)
        .join(PartnerProfile, Booking.partner_id == PartnerProfile.id)
        .where(
            or_(Booking.requester_id == user.id, PartnerProfile.user_id == user.id),
            Booking.status.in_(ACTIVE_STATUSES),
            Booking.start_at >= utcnow(),
        )
        .order_by(Booking.start_at)
        .limit(1)
    ).first()


def search_partners(
    db: Session,
    sport: str | None = None,
    level: str | None = None,
    max_price: int | None = None,
    available_on=None,
    play_type: str | None = None,
    friendly_only: bool = False,
) -> list[PartnerProfile]:
    """GET /partners?sport=&level=&max_price=&play_type=&friendly= — همراه با میانگین امتیاز.

    play_type: اگر «تکی» انتخاب شود فقط پارتنرهای تکی (و «هر دو») نشان داده می‌شوند؛
    اگر «دوبل» انتخاب شود فقط پارتنرهای دوبل (و «هر دو»).
    friendly_only: فقط پارتنرهایی که هم‌بازی رایگان ارائه می‌دهند.
    """
    # رشته، سطح و قیمت باید در «یک» ردیف جور باشند: پدل حرفه‌ای با قیمت پدل، نه با قیمت تنیس
    offers = select(PartnerSport.partner_id, func.min(PartnerSport.hourly_price).label("price"))
    if sport:
        offers = offers.where(PartnerSport.sport == sport)
    if level:
        offers = offers.where(PartnerSport.level == level)
    if max_price is not None:
        offers = offers.where(PartnerSport.hourly_price <= int(max_price))
    offers = offers.group_by(PartnerSport.partner_id).subquery()

    stmt = (
        select(PartnerProfile)
        .join(offers, offers.c.partner_id == PartnerProfile.id)
        .where(PartnerProfile.is_listed.is_(True))
        .options(selectinload(PartnerProfile.user).selectinload(User.credentials))
    )
    if play_type in ("singles", "doubles"):
        stmt = stmt.where(PartnerProfile.play_type.in_((play_type, "both")))
    if friendly_only:
        stmt = stmt.where(PartnerProfile.offers_friendly.is_(True))
    if available_on is not None:
        stmt = stmt.where(PartnerProfile.id.in_(
            select(AvailabilityWindow.partner_id).where(AvailabilityWindow.date == available_on)
        ))
    stmt = stmt.order_by(offers.c.price.asc(), PartnerProfile.id)
    return list(db.scalars(stmt))
