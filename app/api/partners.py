"""روتر جست‌وجوی پارتنر — GET /partners?sport=&level=&max_price= (بخش ۵)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import DbSession
from app.models import User
from app.services import booking as booking_service
from app.services.errors import DomainError
from app.utils.tz import format_shamsi_date, parse_date_or_none

router = APIRouter(tags=["partners"])


def sports_list(partner) -> list[dict]:
    """همه رشته‌های پارتنر؛ فیلدهای sport/level/hourly_price همان رشته اول‌اند."""
    return [{"sport": s.sport, "level": s.level, "hourly_price": s.hourly_price} for s in partner.sports]


@router.get("/partners", summary="جست‌وجوی پارتنرها — JSON برای API، صفحه برای مرورگر")
def search_partners(
    sport: str | None = Query(None, pattern="^(tennis|beach_tennis|paddle|pickleball)$"),
    level: str | None = Query(None, pattern="^(beginner|intermediate|advanced|pro)$"),
    max_price: int | None = Query(None, gt=0),
    available_on: str | None = Query(None, description="YYYY-MM-DD میلادی"),
    play_type: str | None = Query(None, pattern="^(singles|doubles)$", description="تکی یا دوبل"),
    friendly: bool = Query(False, description="فقط پارتنرهای هم‌بازی رایگان"),
    db: Session = DbSession,
    user: User = Depends(get_current_user),
):
    from app.services import maintenance

    maintenance.run_maintenance_safe(db)
    day = parse_date_or_none(available_on)
    partners = booking_service.search_partners(
        db, sport, level, max_price, day, play_type=play_type, friendly_only=friendly
    )
    ratings = booking_service.partner_ratings(db, [p.id for p in partners])
    return [
        {
            "id": p.id,
            "name": p.user.display_name,
            "sport": p.sport,
            "sports": sports_list(p),
            "level": p.level,
            "years_experience": p.years_experience,
            "hourly_price": p.hourly_price,
            "play_location": p.play_location,
            "offers_friendly": p.offers_friendly,
            "play_type": p.play_type,
            "bio": p.bio,
            "rating_avg": ratings.get(p.id, (0.0, 0))[0],
            "rating_count": ratings.get(p.id, (0.0, 0))[1],
        }
        for p in partners
    ]


@router.get("/partners/{partner_id}", summary="جزئیات یک پارتنر و زمان‌های آزادش")
def partner_detail(
    partner_id: int,
    db: Session = DbSession,
    user: User = Depends(get_current_user),
):
    from sqlalchemy import select

    from app.models import AvailabilityWindow, PartnerProfile

    p = db.get(PartnerProfile, partner_id)
    if p is None:
        raise DomainError("پارتنر پیدا نشد", 404)
    avg, count = booking_service.partner_rating(db, p.id)
    windows = [
        {
            "id": w.id,
            "date": w.date.isoformat(),
            "date_shamsi": format_shamsi_date(w.date),
            "start_hour": w.start_hour,
            "end_hour": w.end_hour,
        }
        for w in db.scalars(
            select(AvailabilityWindow)
            .where(AvailabilityWindow.partner_id == p.id)
            .order_by(AvailabilityWindow.date, AvailabilityWindow.start_hour)
        )
    ]
    return {
        "id": p.id,
        "name": p.user.display_name,
        "sport": p.sport,
        "sports": sports_list(p),
        "level": p.level,
        "years_experience": p.years_experience,
        "hourly_price": p.hourly_price,
        "play_location": p.play_location,
        "offers_friendly": p.offers_friendly,
        "play_type": p.play_type,
        "bio": p.bio,
        "rating_avg": avg,
        "rating_count": count,
        "availability": windows,
    }
