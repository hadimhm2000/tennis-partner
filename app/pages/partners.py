"""پارتنرها — جست‌وجو، صفحه پارتنر با تقویم ساعت‌ها، و «خبرم کن»."""
from datetime import date

from fastapi import Form, Request
from sqlalchemy import select

from app import money
from app.config import get_settings
from app.db import DbSession, Session
from app.models import Booking, PartnerProfile, User
from app.pages.common import CurrentUser, OptionalUser, html_router, page_router
from app.security import latin_digits
from app.services import availability as availability_service
from app.services import booking as booking_service
from app.services import maintenance, slot_alerts
from app.services import packages as packages_service
from app.services.errors import DomainError
from app.ui import redirect, render
from app.utils.format import FA_LEVEL, FA_SPORT
from app.utils.tz import local_date_hour_to_utc, next_days, parse_date_or_none, tehran_now

router = page_router()
html = html_router()
settings = get_settings()
PAGE_SIZE = 20


@html.get("/partners")
def partners_page(
    request: Request, db: Session = DbSession, user: User | None = OptionalUser,
    sport: str = "", level: str = "", max_price: str = "", play_type: str = "", friendly: str = "",
    day: str = "", page: str = "1",
):
    # فیلتر خالی یا ناشناخته یعنی «همه» — هیچ ترکیبی از فرم نباید به خطا برسد
    sport = sport if sport in FA_SPORT else ""
    level = level if level in FA_LEVEL else ""
    play_type = play_type if play_type in ("singles", "doubles") else ""
    price = latin_digits(max_price)
    price = int(price[:9]) if price.isascii() and price.isdigit() else None
    on = parse_date_or_none(day)
    friendly_only = friendly in ("1", "true", "on")

    maintenance.run_maintenance_safe(db)
    found = booking_service.search_partners(
        db, sport or None, level or None, price, on, play_type=play_type or None, friendly_only=friendly_only
    )
    page_no = max(1, int(page)) if page.isascii() and page.isdigit() else 1
    shown = found[(page_no - 1) * PAGE_SIZE: page_no * PAGE_SIZE]
    filters = {"sport": sport, "level": level, "max_price": price or "", "play_type": play_type,
               "friendly": "1" if friendly_only else "", "day": day if on else ""}
    return render(
        request, "partners.html", db=db, user=user, partners=shown, total=len(found),
        ratings=booking_service.partner_ratings(db, [p.id for p in shown]), f=filters,
        page=page_no, has_more=len(found) > page_no * PAGE_SIZE, days=next_days(settings.max_days_ahead),
        active_filters=sum(1 for v in filters.values() if v),
    )


def _calendar(db: Session, partner: PartnerProfile, user: User | None) -> list[dict]:
    """روزهای دارای زمان آزاد: هر ساعت free | taken | past؛ با وضعیت «خبرم کن» کاربر."""
    by_date: dict[date, set[int]] = {}
    for w in availability_service.list_windows(db, partner):
        by_date.setdefault(w.date, set()).update(range(w.start_hour, w.end_hour))
    taken = set(db.scalars(
        select(Booking.start_at).where(Booking.partner_id == partner.id, Booking.status.in_(("pending", "accepted")))
    ))
    alerts = slot_alerts.user_alert_starts(db, user.id, partner.id) if user else set()
    now = tehran_now()
    calendar = []
    for d in next_days(settings.max_days_ahead):
        hours = []
        for h in sorted(by_date.get(d, ())):
            if d == now.date() and h <= now.hour:
                continue
            start = local_date_hour_to_utc(d, h)
            hours.append({"h": h, "taken": start in taken, "alert": start in alerts})
        calendar.append({"date": d, "hours": hours, "free": sum(1 for x in hours if not x["taken"])})
    return calendar


@html.get("/partners/{partner_id}")
def partner_page(
    partner_id: int, request: Request, sport: str = "", db: Session = DbSession, user: User | None = OptionalUser
):
    maintenance.run_maintenance_safe(db)
    partner = db.get(PartnerProfile, partner_id)
    if partner is None or (not partner.is_listed and (user is None or user.id != partner.user_id)):
        raise DomainError("این پارتنر پیدا نشد", 404)
    offer = partner.offer(sport) or partner.offer(None)
    avg, count = booking_service.partner_rating(db, partner.id)
    calendar = _calendar(db, partner, user)
    first_free = next((day["date"] for day in calendar if day["free"]), None)
    return render(
        request, "partner.html", db=db, user=user, partner=partner, avg=avg, count=count,
        reviews=booking_service.partner_reviews(db, partner.id), calendar=calendar, first_free=first_free,
        offer=offer, packages={
            s.sport: packages_service.get_active_package(db, user.id, partner.id, s.sport) for s in partner.sports
        } if user else {},
        package_prices={s.sport: money.package_session_price(s.hourly_price) for s in partner.sports},
        is_me=user is not None and partner.user_id == user.id,
    )


@router.post("/ui/alerts")
def alert_toggle(
    db: Session = DbSession, user: User = CurrentUser,
    partner_id: int = Form(...), date: str = Form(...), hour: int = Form(...),
):
    partner = db.get(PartnerProfile, partner_id)
    day = parse_date_or_none(date)
    if partner is None or day is None or not 0 <= hour <= 23:
        raise DomainError("این ساعت پیدا نشد", 404)
    on = slot_alerts.toggle(db, user, partner, local_date_hour_to_utc(day, hour))
    return redirect(
        f"/partners/{partner_id}",
        ok="اگر این ساعت آزاد شود، در اعلان‌ها خبرتان می‌کنیم." if on else "دیگر برای این ساعت خبر نمی‌دهیم.",
    )
