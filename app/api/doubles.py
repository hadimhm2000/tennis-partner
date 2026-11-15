"""روتر بازی دوبل — پیدا کردن هم‌بازی برای بازی دوبل (رایگان).

GET /doubles برای مرورگر صفحه HTML و برای API پاسخ JSON می‌دهد (تطبیق محتوا).
"""
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_db
from app.models import User
from app.schemas import DoubleMatchIn
from app.services import doubles as doubles_service
from app.services.errors import DomainError
from app.ui import wants_html
from app.utils.tz import format_shamsi_date

router = APIRouter(prefix="/doubles", tags=["doubles"])


def _match_dict(db: Session, m) -> dict:
    return {
        "id": m.id,
        "sport": m.sport,
        "date": m.date.isoformat(),
        "date_shamsi": format_shamsi_date(m.date),
        "start_hour": m.start_hour,
        "location": m.location,
        "level": m.level,
        "match_type": m.match_type,
        "players_needed": m.players_needed,
        "joined_count": len(m.players),
        "note": m.note,
        "status": m.status,
        "creator_name": m.creator.full_name or m.creator.mobile,
        "players": [p.user.full_name or p.user.mobile for p in m.players],
    }


@router.get("", summary="جست‌وجوی هم‌بازی — همه درخواست‌های بازی رایگان (تکی و دوبل)")
def list_matches(
    request: Request,
    sport: str | None = Query(None, pattern="^(tennis|beach_tennis|paddle)$"),
    match_type: str | None = Query(None, pattern="^(singles|doubles)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if wants_html(request):
        from app.api.pages import doubles_page

        return doubles_page(request, db, sport or "", match_type or "")
    return [_match_dict(db, m) for m in doubles_service.list_matches(db, sport=sport, match_type=match_type)]


@router.post("", summary="ثبت درخواست بازی رایگان (تکی یا دوبل)")
def create_match(payload: DoubleMatchIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    match = doubles_service.create_match(
        db, user, payload.sport, payload.date, payload.start_hour,
        payload.location, payload.level, payload.players_needed, payload.note,
        payload.match_type,
    )
    return _match_dict(db, match)


@router.post("/{match_id}/join", summary="پیوستن به بازی دوبل")
def join(match_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    match = doubles_service.join_match(db, user, match_id)
    return _match_dict(db, match)


@router.post("/{match_id}/leave", summary="ترک بازی دوبل")
def leave(match_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    match = doubles_service.leave_match(db, user, match_id)
    return _match_dict(db, match)


@router.post("/{match_id}/cancel", summary="لغو دعوت‌نامه (فقط سازنده)")
def cancel(match_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    match = doubles_service.cancel_match(db, user, match_id)
    return _match_dict(db, match)
