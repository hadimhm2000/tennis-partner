"""رزرو — مرور پیش از پرداخت، ثبت، جزئیات، لغو با پیش‌نمایش مبلغ، امتیاز و فایل تقویم."""
from datetime import timedelta, timezone
from urllib.parse import urlencode

from fastapi import Form, Request
from fastapi.responses import Response

from sqlalchemy import func, select

from app import money
from app.config import get_settings
from app.db import DbSession, Session
from app.models import Booking, LedgerEntry, PartnerProfile, User
from app.pages.common import CurrentUser, html_router, page_router
from app.services import booking as booking_service
from app.services import maintenance
from app.services import packages as packages_service
from app.services import payments as payments_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.ui import redirect, render
from app.utils.format import FA_SPORT
from app.utils.tz import local_date_hour_to_utc, parse_date_or_none, utcnow

router = page_router()
html = html_router()
settings = get_settings()


def _partner(db: Session, partner_id: int) -> PartnerProfile:
    partner = db.get(PartnerProfile, partner_id)
    if partner is None:
        raise DomainError("این پارتنر پیدا نشد", 404)
    return partner


def _offer(partner: PartnerProfile, sport: str):
    """رشته انتخاب‌شده با نرخ خودش؛ لینک قدیمی بدون رشته به رشته اول پارتنر می‌رسد."""
    offer = partner.offer(sport or None)
    if offer is None:
        raise DomainError("این پارتنر در این رشته بازی نمی‌کند")
    return offer


def _slot(date: str, hour: int):
    day = parse_date_or_none(date)
    if day is None or not 0 <= hour <= 23:
        raise DomainError("روز و ساعت بازی را از تقویم پارتنر انتخاب کنید")
    return day, local_date_hour_to_utc(day, hour)


def _price(db: Session, user: User, partner: PartnerProfile, friendly: bool, sport: str) -> dict:
    """صورت‌حساب رزرو — همان منطق create_booking تا عدد صفحه و عدد کسرشده یکی باشد."""
    if friendly:
        return {"session": 0, "fee": 0, "total": 0, "package": None}
    package = packages_service.get_active_package(db, user.id, partner.id, sport)
    session = package.price_per_session if package else partner.offer(sport).hourly_price
    return {
        "session": session, "fee": money.payer_commission(session),
        "total": payments_service.booking_amount_needed(db, user, partner, sport=sport), "package": package,
    }


@router.get("/book")
def book_review(
    request: Request, partner_id: int, slot: str = "", match_type: str = "singles", friendly: bool = False,
    sport: str = "", db: Session = DbSession, user: User = CurrentUser,
):
    """مرور رزرو — هیچ پولی پیش از دکمه این صفحه جابه‌جا نمی‌شود. slot = 2026-12-25_17"""
    partner = _partner(db, partner_id)
    if user.id == partner.user_id:
        raise DomainError("نمی‌توانید از خودتان رزرو کنید")
    if not partner.is_listed:
        raise DomainError("این پارتنر فعلاً رزرو نمی‌پذیرد")
    date, _, hour = slot.partition("_")
    day, start = _slot(date, int(hour) if hour.isascii() and hour.isdigit() else -1)
    friendly = friendly and partner.offers_friendly
    if partner.play_type != "both":
        match_type = partner.play_type
    offer = _offer(partner, sport)
    price = _price(db, user, partner, friendly, offer.sport)
    wallet = wallet_service.ensure_wallet(db, user)
    shortfall = max(0, price["total"] - wallet.balance)
    return render(
        request, "book.html", db=db, user=user, partner=partner, sport=offer.sport, start=start, date=day.isoformat(),
        hour=int(hour), match_type=match_type if match_type in ("singles", "doubles") else "singles",
        friendly=friendly, price=price, wallet=wallet,
        gateway=max(shortfall, settings.min_topup) if shortfall else 0,
        late=start - utcnow() < timedelta(hours=money.CANCEL_FREE_HOURS), expiry_hours=settings.booking_expiry_hours,
    )


@router.post("/ui/bookings")
def create_booking(
    db: Session = DbSession, user: User = CurrentUser,
    partner_id: int = Form(...), date: str = Form(...), hour: int = Form(...),
    friendly: bool = Form(False), match_type: str = Form("singles"), expected_total: int | None = Form(None),
    sport: str = Form(""),
):
    partner = _partner(db, partner_id)
    sport = _offer(partner, sport).sport
    _, start = _slot(date, hour)
    if not friendly:
        needed = payments_service.booking_amount_needed(db, user, partner, sport=sport)
        if expected_total is not None and expected_total != needed:
            query = urlencode({"partner_id": partner_id, "slot": f"{date}_{hour}", "match_type": match_type, "sport": sport})
            return redirect(f"/book?{query}", warn="قیمت این پارتنر همین حالا تغییر کرد. مبلغ تازه را ببینید و دوباره تأیید کنید.")
        # کیف پول کافی نیست → درگاه برای کسری؛ پس از پرداخت، رزرو خودکار ثبت می‌شود
        if wallet_service.ensure_wallet(db, user).balance < needed:
            booking_service.check_slot(db, user, partner, start, friendly, match_type, sport)
            _, url = payments_service.start_booking_payment(db, user, partner, start, match_type, sport)
            return redirect(url)
    booking = booking_service.create_booking(db, user, partner, start, friendly, match_type, sport)
    return redirect(f"/bookings/{booking.id}", ok="درخواست رزرو ثبت شد و به پارتنر خبر دادیم.")


@router.get("/bookings")
def bookings_page(
    request: Request, db: Session = DbSession, user: User = CurrentUser, role: str = "", when: str = "upcoming",
):
    maintenance.run_maintenance_safe(db)
    from app.pages.common import my_partner

    is_partner = my_partner(db, user) is not None
    role = role if role in ("requester", "partner") else "requester"
    when = when if when in ("upcoming", "past") else "upcoming"
    return render(
        request, "bookings.html", db=db, user=user, role=role, when=when, is_partner=is_partner,
        bookings=booking_service.list_bookings(db, user, role, when),
    )


def _timeline(b: Booking) -> list[dict]:
    """گام‌های رزرو برای کاربر: گذشته، اکنون و آینده."""
    if b.status in ("pending", "accepted", "done"):
        reached = {"pending": 1, "accepted": 2, "done": 3}[b.status]
        names = ["درخواست ثبت شد", "پارتنر پذیرفت" if reached >= 2 else "پاسخ پارتنر", "بازی انجام شد" if reached == 3 else "بازی"]
        return [{"name": n, "state": "done" if i < reached else "now" if i == reached else "next"} for i, n in enumerate(names)]
    return []


@html.get("/bookings/{booking_id}")
def booking_page(booking_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser):
    maintenance.run_maintenance_safe(db)
    b = booking_service.get_booking(db, user, booking_id)
    # آنچه واقعاً به کیف پول همین کاربر برگشته یا رسیده — از دفتر کل، نه از محاسبه دوباره
    received = db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.booking_id == b.id, LedgerEntry.wallet_id == wallet_service.ensure_wallet(db, user).id,
            LedgerEntry.entry_type != "reserve",
        )
    )
    return render(
        request, "booking.html", db=db, user=user, b=b, timeline=_timeline(b),
        is_partner=user.id == b.partner.user_id, is_requester=user.id == b.requester_id,
        can_cancel=b.status in booking_service.ACTIVE_STATUSES and b.start_at > utcnow(),
        paid=b.commission_payer + (0 if b.package_id else b.price),
        partner_fee=money.partner_commission(b.price), received=received,
        respond_by=b.created_at + timedelta(hours=settings.booking_expiry_hours),
    )


@router.get("/bookings/{booking_id}/cancel")
def cancel_page(booking_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser):
    """پیش از لغو، دقیقاً نشان می‌دهد چه مبلغی برمی‌گردد و چه مبلغی نه."""
    b = booking_service.get_booking(db, user, booking_id)
    if b.status not in booking_service.ACTIVE_STATUSES or b.start_at <= utcnow():
        raise DomainError("این رزرو دیگر قابل لغو نیست")
    initiator = booking_service.cancel_initiator(b, user)
    return render(
        request, "cancel.html", db=db, user=user, b=b, initiator=initiator,
        q=wallet_service.cancellation_quote(b, initiator),
    )


@router.get("/bookings/{booking_id}/calendar.ics")
def booking_ics(booking_id: int, db: Session = DbSession, user: User = CurrentUser):
    b = booking_service.get_booking(db, user, booking_id)
    other = b.requester if user.id == b.partner.user_id else b.partner.user

    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    def stamp(dt) -> str:
        return dt.replace(tzinfo=timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SetYar//Booking//FA", "BEGIN:VEVENT",
        f"UID:booking-{b.id}@setyar", f"DTSTAMP:{stamp(b.created_at)}", f"DTSTART:{stamp(b.start_at)}",
        f"DTEND:{stamp(b.start_at + timedelta(hours=1))}",
        f"SUMMARY:{esc(FA_SPORT.get(b.sport, 'بازی') + ' با ' + other.display_name)}",
        f"LOCATION:{esc(b.partner.play_location)}", f"URL:{settings.base_url.rstrip('/')}/bookings/{b.id}",
        "BEGIN:VALARM", "TRIGGER:-PT2H", "ACTION:DISPLAY", "DESCRIPTION:یادآوری بازی", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR", "",
    ]
    return Response(
        "\r\n".join(lines), media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="setyar-{b.id}.ics"'},
    )


@router.post("/ui/bookings/{booking_id}/accept")
def accept(booking_id: int, db: Session = DbSession, user: User = CurrentUser):
    booking_service.accept_booking(db, user, booking_id)
    return redirect(f"/bookings/{booking_id}", ok="بازی را پذیرفتید و به بازیکن خبر دادیم.")


@router.post("/ui/bookings/{booking_id}/decline")
def decline(booking_id: int, db: Session = DbSession, user: User = CurrentUser):
    booking_service.decline_booking(db, user, booking_id)
    return redirect("/bookings?role=partner", ok="درخواست رد شد و مبلغ کامل به بازیکن برگشت.")


@router.post("/ui/bookings/{booking_id}/cancel")
def cancel(booking_id: int, db: Session = DbSession, user: User = CurrentUser, reason: str = Form("")):
    booking_service.cancel_booking(db, user, booking_id, reason=reason.strip()[:500])
    return redirect(f"/bookings/{booking_id}", ok="رزرو لغو شد.")


@router.post("/ui/bookings/{booking_id}/rate")
def rate(booking_id: int, db: Session = DbSession, user: User = CurrentUser,
         rating: int = Form(0), review: str = Form("")):
    if not 1 <= rating <= 5:
        raise DomainError("یکی از ستاره‌ها را انتخاب کنید")
    booking_service.rate_booking(db, user, booking_id, rating=rating, review=review)
    return redirect(f"/bookings/{booking_id}", ok="نظر شما ثبت شد و در صفحه پارتنر دیده می‌شود.")


# ---------------------------------------------------------------- بسته جلسه‌ای

@router.get("/packages/new")
def package_review(request: Request, partner_id: int, sport: str = "", db: Session = DbSession, user: User = CurrentUser):
    partner = _partner(db, partner_id)
    if user.id == partner.user_id:
        raise DomainError("نمی‌توانید برای خودتان بسته بخرید")
    offer = _offer(partner, sport)
    total = payments_service.package_amount_needed(partner, offer.sport)
    wallet = wallet_service.ensure_wallet(db, user)
    shortfall = max(0, total - wallet.balance)
    return render(
        request, "package_new.html", db=db, user=user, partner=partner, offer=offer, total=total, wallet=wallet,
        session=money.package_session_price(offer.hourly_price), sessions=money.PACKAGE_SESSIONS,
        gateway=max(shortfall, settings.min_topup) if shortfall else 0,
    )


@router.post("/ui/packages/buy")
def package_buy(db: Session = DbSession, user: User = CurrentUser,
                partner_id: int = Form(...), sport: str = Form(""), expected_total: int | None = Form(None)):
    partner = _partner(db, partner_id)
    sport = _offer(partner, sport).sport
    needed = payments_service.package_amount_needed(partner, sport)
    if expected_total is not None and expected_total != needed:
        return redirect(f"/packages/new?partner_id={partner_id}&sport={sport}", warn="قیمت این پارتنر همین حالا تغییر کرد. مبلغ تازه را ببینید.")
    if wallet_service.ensure_wallet(db, user).balance < needed:
        _, url = payments_service.start_package_payment(db, user, partner, sport)
        return redirect(url)
    pkg = packages_service.purchase_package(db, user, partner, sport)
    from app.utils.format import fa_digits

    return redirect("/me/packages", ok=f"بسته {fa_digits(pkg.sessions_total)} جلسه‌ای خریداری شد.")
