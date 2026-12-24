"""بازی‌های رایگان — فهرست، ساخت، صفحه دعوت قابل اشتراک، پیوستن و ترک."""
from fastapi import Form, Request

from app.config import get_settings
from app.db import DbSession, Session
from app.models import User
from app.pages.common import (
    CurrentUser,
    FormError,
    OptionalUser,
    field_errors,
    html_router,
    page_router,
    read_choice,
    read_int,
    read_text,
)
from app.services import booking as booking_service
from app.services import doubles as doubles_service
from app.services.errors import DomainError
from app.ui import redirect, render
from app.utils.format import FA_LEVEL, FA_SPORT
from app.utils.tz import next_days, parse_date_or_none

router = page_router()
html = html_router()
settings = get_settings()
MATCH_TYPES = ("singles", "doubles")


@html.get("/doubles")
def matches_page(
    request: Request, db: Session = DbSession, user: User | None = OptionalUser,
    sport: str = "", match_type: str = "",
):
    sport = sport if sport in FA_SPORT else ""
    match_type = match_type if match_type in MATCH_TYPES else ""
    matches = doubles_service.list_matches(db, sport=sport or None, match_type=match_type or None)
    friendly = [
        p for p in booking_service.search_partners(
            db, sport or None, None, None, play_type=match_type or None, friendly_only=True
        )
        if user is None or p.user_id != user.id
    ][:6]
    return render(
        request, "matches.html", db=db, user=user, matches=matches, friendly_partners=friendly,
        sport=sport, match_type=match_type, joined_ids={m.id for m in matches if doubles_service.is_joined(m, user)},
    )


def _new_page(request, db, user, form=None, errors=None, status=200):
    return render(
        request, "match_new.html", db=db, user=user, days=next_days(settings.max_days_ahead),
        form=form or {}, errors=errors or {}, status_code=status,
    )


@router.get("/doubles/new")
def match_new(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _new_page(request, db, user)


@router.post("/ui/doubles/create")
def match_create(
    request: Request, db: Session = DbSession, user: User = CurrentUser,
    sport: str = Form(""), date: str = Form(""), start_hour: str = Form(""), location: str = Form(""),
    level: str = Form(""), players_needed: str = Form("1"), note: str = Form(""), match_type: str = Form("doubles"),
):
    form = {"sport": sport, "date": date, "start_hour": start_hour, "location": location, "level": level,
            "players_needed": players_needed, "note": note, "match_type": match_type}
    try:
        day = parse_date_or_none(date)
        if day is None:
            raise FormError("date", "روز بازی را انتخاب کنید")
        match = doubles_service.create_match(
            db, user,
            read_choice(sport, "sport", FA_SPORT, "رشته را انتخاب کنید"), day,
            read_int(start_hour, "start_hour", "ساعت شروع", 0, 23),
            read_text(location, "location", "محل بازی", 120, required=True),
            read_choice(level, "level", FA_LEVEL, "سطح را انتخاب کنید"),
            read_int(players_needed, "players_needed", "تعداد هم‌بازی", 1, 3),
            read_text(note, "note", "یادداشت", 500),
            read_choice(match_type, "match_type", MATCH_TYPES, "نوع بازی را انتخاب کنید"),
        )
    except DomainError as exc:
        db.rollback()
        return _new_page(request, db, user, form, field_errors(exc, "start_hour"), 422)
    return redirect(f"/doubles/{match.id}", ok="بازی ساخته شد. لینکش را برای دوستانتان بفرستید تا زودتر پر شود.")


@html.get("/doubles/{match_id}")
def match_page(match_id: int, request: Request, db: Session = DbSession, user: User | None = OptionalUser):
    """صفحه دعوت — بدون ورود هم باز می‌شود تا لینک در پیام‌رسان‌ها برای همه کار کند."""
    match = doubles_service.get_match(db, match_id)
    return render(
        request, "match.html", db=db, user=user, m=match,
        joined=doubles_service.is_joined(match, user), is_past=doubles_service.is_past(match),
        when=doubles_service.match_when(match),
    )


@router.post("/ui/doubles/{match_id}/join")
def match_join(match_id: int, db: Session = DbSession, user: User = CurrentUser):
    doubles_service.join_match(db, user, match_id)
    return redirect(f"/doubles/{match_id}", ok="به بازی پیوستید. به سازنده هم خبر دادیم.")


@router.post("/ui/doubles/{match_id}/leave")
def match_leave(match_id: int, db: Session = DbSession, user: User = CurrentUser):
    doubles_service.leave_match(db, user, match_id)
    return redirect(f"/doubles/{match_id}", ok="از بازی خارج شدید و جای شما آزاد شد.")


@router.post("/ui/doubles/{match_id}/cancel")
def match_cancel(match_id: int, db: Session = DbSession, user: User = CurrentUser):
    doubles_service.cancel_match(db, user, match_id)
    return redirect("/doubles", ok="بازی لغو شد و به بازیکن‌ها خبر دادیم.")
