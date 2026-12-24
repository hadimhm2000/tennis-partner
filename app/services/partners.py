"""رشته‌های پارتنر — هر رشته نرخ و سطح خودش را دارد."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PartnerProfile, PartnerSport, SessionPackage
from app.services.errors import DomainError
from app.utils.format import FA_SPORT


def set_sports(db: Session, partner: PartnerProfile, wanted: dict[str, tuple[str, int]]) -> None:
    """رشته‌ها را برابر wanted می‌کند: {رشته: (سطح، قیمت)}. قیمت رزروهای قبلی عوض نمی‌شود."""
    if not wanted:
        raise DomainError("دست‌کم یک رشته را انتخاب کنید")
    for row in list(partner.sports):
        if row.sport in wanted:
            continue
        if partner.id and db.scalars(select(SessionPackage.id).where(
            SessionPackage.partner_id == partner.id, SessionPackage.sport == row.sport,
            SessionPackage.sessions_remaining > 0,
        ).limit(1)).first():
            raise DomainError(
                f"بازیکن‌هایی از شما بسته {FA_SPORT[row.sport]} خریده‌اند که هنوز جلسه دارد؛ "
                "تا تمام شدن آن نمی‌توانید این رشته را بردارید"
            )
        partner.sports.remove(row)
    for sport, (level, price) in wanted.items():
        row = partner.offer(sport)
        if row is None:
            partner.sports.append(PartnerSport(sport=sport, level=level, hourly_price=price))
        else:
            row.level, row.hourly_price = level, price
    db.flush()
