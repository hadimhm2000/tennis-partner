"""سرویس بسته ۱۰ جلسه‌ای — ۱۰٪ تخفیف روی قیمت هر جلسه (بخش ۳ و ۴ سند).

خرید بسته: کل مبلغ (۱۰ × قیمت جلسه با تخفیف) از کیف پول کسر و نزد پلتفرم
نگه داشته می‌شود؛ هر جلسه هنگام رزرو از اعتبار بسته مصرف می‌شود و فقط
کارمزد ۷٫۵٪ از کیف پول پرداخت می‌شود.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import money
from app.models import PartnerProfile, SessionPackage, User
from app.services import wallet as wallet_service
from app.services.errors import DomainError


def purchase_package(
    db: Session, requester: User, partner: PartnerProfile, sport: str | None = None
) -> SessionPackage:
    if requester.id == partner.user_id:
        raise DomainError("نمی‌توانید برای خودتان بسته بخرید")
    offer = partner.offer(sport)
    if offer is None or not partner.is_listed:
        raise DomainError("این پارتنر در این رشته رزرو نمی‌پذیرد")
    price_per_session = money.package_session_price(offer.hourly_price)
    total = price_per_session * money.PACKAGE_SESSIONS

    package = SessionPackage(
        requester_id=requester.id,
        partner_id=partner.id,
        sport=offer.sport,
        sessions_total=money.PACKAGE_SESSIONS,
        sessions_remaining=money.PACKAGE_SESSIONS,
        price_per_session=price_per_session,
    )
    with db.begin_nested():  # همه یا هیچ: بسته بدون پرداخت نباید ثبت شود
        db.add(package)
        db.flush()
        wallet_service.charge_package_purchase(db, requester, package, total)
    return package


def get_active_package(db: Session, requester_id: int, partner_id: int, sport: str) -> SessionPackage | None:
    """قدیمی‌ترین بسته فعال (با جلسه مصرف‌نشده) این بازیکن با این پارتنر در این رشته."""
    return db.scalars(
        select(SessionPackage)
        .where(
            SessionPackage.requester_id == requester_id,
            SessionPackage.partner_id == partner_id,
            SessionPackage.sport == sport,
            SessionPackage.sessions_remaining > 0,
        )
        .order_by(SessionPackage.id)
        .limit(1)
    ).first()


def list_packages(db: Session, requester_id: int) -> list[SessionPackage]:
    return list(
        db.scalars(
            select(SessionPackage)
            .options(selectinload(SessionPackage.partner).selectinload(PartnerProfile.user))
            .where(SessionPackage.requester_id == requester_id)
            .order_by(SessionPackage.id.desc())
        )
    )
