"""سرویس زمان‌های آزاد پارتنر — AvailabilityWindow (بخش ۳ و ۵ سند)."""
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AvailabilityWindow, PartnerProfile
from app.services.errors import DomainError
from app.utils.tz import tehran_now


def add_window(db: Session, partner: PartnerProfile, d: date, start_hour: int, end_hour: int) -> AvailabilityWindow:
    settings = get_settings()
    today = tehran_now().date()
    if d < today:
        raise DomainError("نمی‌توان برای روزهای گذشته زمان آزاد ثبت کرد")
    if d > today.fromordinal(today.toordinal() + settings.max_days_ahead):
        raise DomainError(f"بیشترین افق ثبت زمان آزاد {settings.max_days_ahead} روز آینده است")
    if not (0 <= start_hour < end_hour <= 24):
        raise DomainError("بازه ساعت نامعتبر است (مثال: ۱۶ تا ۱۸)")

    for w in db.scalars(
        select(AvailabilityWindow).where(
            AvailabilityWindow.partner_id == partner.id, AvailabilityWindow.date == d
        )
    ):
        if start_hour < w.end_hour and w.start_hour < end_hour:
            raise DomainError("این بازه با زمان آزاد ثبت‌شده دیگری هم‌پوشانی دارد")

    window = AvailabilityWindow(partner_id=partner.id, date=d, start_hour=start_hour, end_hour=end_hour)
    db.add(window)
    db.flush()
    return window


def delete_window(db: Session, partner: PartnerProfile, window_id: int) -> None:
    window = db.get(AvailabilityWindow, window_id)
    if window is None or window.partner_id != partner.id:
        raise DomainError("این زمان آزاد برای شما ثبت نشده است", 404)
    db.delete(window)


def list_windows(db: Session, partner: PartnerProfile) -> list[AvailabilityWindow]:
    return list(
        db.scalars(
            select(AvailabilityWindow)
            .where(AvailabilityWindow.partner_id == partner.id)
            .order_by(AvailabilityWindow.date, AvailabilityWindow.start_hour)
        )
    )


def has_slot(db: Session, partner_id: int, d: date, hour: int) -> bool:
    """آیا این ساعت داخل یک بازه آزاد پارتنر است؟"""
    return (
        db.scalars(
            select(AvailabilityWindow)
            .where(
                AvailabilityWindow.partner_id == partner_id,
                AvailabilityWindow.date == d,
                AvailabilityWindow.start_hour <= hour,
                AvailabilityWindow.end_hour > hour,
            )
            .limit(1)
        ).first()
        is not None
    )
