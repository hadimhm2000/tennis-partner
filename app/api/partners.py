"""روتر جست‌وجوی پارتنر — GET /partners?sport=&level=&max_price= (بخش ۵)."""
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_db
from app.models import User
from app.services import booking as booking_service
from app.services.errors import DomainError
from app.ui import wants_html
from app.utils.tz import format_shamsi_date, parse_date_or_none

router = APIRouter(tags=["partners"])


@router.get("/partners", summary="جست‌وجوی پارتنرها — JSON برای API، صفحه برای مرورگر")
def search_partners(
    request: Request,
    sport: str | None = Query(None, pattern="^(tennis|beach_tennis|paddle)$"),
    level: str | None = Query(None, pattern="^(beginner|intermediate|advanced|pro)$"),
    max_price: int | None = Query(None, gt=0),
    available_on: str | None = Query(None, description="YYYY-MM-DD میلادی"),
    play_type: str | None = Query(None, pattern="^(singles|doubles)$", description="تکی یا دوبل"),
    friendly: bool = Query(False, description="فقط پارتنرهای هم‌بازی رایگان"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.services import maintenance

    maintenance.run_maintenance_safe(db)
    if wants_html(request):
        from app.api.pages import partners_page

        return partners_page(
            request, db, sport or "", level or "", str(max_price or ""),
            play_type or "", "1" if friendly else "",
        )
    day = parse_date_or_none(available_on)
    partners = booking_service.search_partners(
        db, sport, level, max_price, day, play_type=play_type, friendly_only=friendly
    )
    return [
        {
            "id": p.id,
            "name": p.user.full_name or p.user.mobile,
            "sport": p.sport,
            "level": p.level,
            "years_experience": p.years_experience,
            "hourly_price": p.hourly_price,
            "play_location": p.play_location,
            "offers_friendly": p.offers_friendly,
            "play_type": p.play_type,
            "bio": p.bio,
            "rating_avg": booking_service.partner_rating(db, p.id)[0],
            "rating_count": booking_service.partner_rating(db, p.id)[1],
        }
        for p in partners
    ]


@router.get("/partners/{partner_id}", summary="جزئیات یک پارتنر و زمان‌های آزادش")
def partner_detail(
    request: Request,
    partner_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if wants_html(request):
        from app.api.pages import partner_page

        return partner_page(request, partner_id, db)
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
        "name": p.user.full_name or p.user.mobile,
        "sport": p.sport,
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
