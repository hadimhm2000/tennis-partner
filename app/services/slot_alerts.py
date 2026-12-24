"""«خبرم کن» — وقتی ساعت پُرِ یک پارتنر آزاد شد، به کاربرانی که منتظرش هستند اعلان می‌دهد."""
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.models import Booking, PartnerProfile, SlotAlert, User
from app.services import notifications
from app.services.errors import DomainError
from app.utils.tz import format_shamsi_datetime, utcnow


def toggle(db: Session, user: User, partner: PartnerProfile, start_at: datetime) -> bool:
    """ثبت یا لغو «خبرم کن»؛ خروجی True یعنی از این پس خبر داده می‌شود."""
    existing = db.scalars(
        select(SlotAlert).where(
            SlotAlert.user_id == user.id, SlotAlert.partner_id == partner.id, SlotAlert.start_at == start_at
        )
    ).first()
    if existing:
        db.delete(existing)
        return False
    if start_at <= utcnow():
        raise DomainError("این ساعت گذشته است")
    if user.id == partner.user_id:
        raise DomainError("این ساعت متعلق به خود شماست")
    taken = db.scalars(
        select(Booking.id).where(
            Booking.partner_id == partner.id,
            Booking.start_at == start_at,
            Booking.status.in_(("pending", "accepted")),
        )
    ).first()
    if taken is None:
        raise DomainError("این ساعت همین حالا آزاد است؛ می‌توانید رزروش کنید")
    db.add(SlotAlert(user_id=user.id, partner_id=partner.id, start_at=start_at))
    db.flush()
    return True


def user_alert_starts(db: Session, user_id: int, partner_id: int) -> set[datetime]:
    return set(db.scalars(
        select(SlotAlert.start_at).where(SlotAlert.user_id == user_id, SlotAlert.partner_id == partner_id)
    ))


def notify_slot_free(db: Session, partner: PartnerProfile, start_at: datetime) -> int:
    """ساعت آزاد شد → اعلان به منتظرها؛ هر درخواست فقط یک بار خبر می‌گیرد."""
    if start_at <= utcnow():
        return 0
    alerts = list(db.scalars(
        select(SlotAlert)
        .where(SlotAlert.partner_id == partner.id, SlotAlert.start_at == start_at)
        .options(selectinload(SlotAlert.user))
    ))
    for alert in alerts:
        notifications.push_site_notification(
            db, alert.user, "info",
            f"ساعت {partner.user.display_name} آزاد شد",
            f"{format_shamsi_datetime(start_at)} دوباره آزاد است. هر کس زودتر رزرو کند، ساعت مال اوست.",
            link=f"/partners/{partner.id}",
        )
    if alerts:
        db.execute(delete(SlotAlert).where(SlotAlert.id.in_([a.id for a in alerts])))
    return len(alerts)
