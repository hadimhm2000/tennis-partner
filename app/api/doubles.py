"""روتر بازی دوبل — پیدا کردن هم‌بازی برای بازی دوبل (رایگان).

GET /doubles برای مرورگر صفحه HTML و برای API پاسخ JSON می‌دهد (تطبیق محتوا).
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import DbSession
from app.models import User
from app.schemas import DoubleMatchIn
from app.services import doubles as doubles_service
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
        "creator_name": m.creator.display_name,
        "players": [p.user.display_name for p in m.players],
    }


@router.get("", summary="جست‌وجوی هم‌بازی — همه درخواست‌های بازی رایگان (تکی و دوبل)")
def list_matches(
    sport: str | None = Query(None, pattern="^(tennis|beach_tennis|paddle|pickleball)$"),
    match_type: str | None = Query(None, pattern="^(singles|doubles)$"),
    db: Session = DbSession,
    user: User = Depends(get_current_user),
):
    return [_match_dict(db, m) for m in doubles_service.list_matches(db, sport=sport, match_type=match_type)]


@router.post("", summary="ثبت درخواست بازی رایگان (تکی یا دوبل)")
def create_match(payload: DoubleMatchIn, db: Session = DbSession, user: User = Depends(get_current_user)):
    match = doubles_service.create_match(
        db, user, payload.sport, payload.date, payload.start_hour,
        payload.location, payload.level, payload.players_needed, payload.note,
        payload.match_type,
    )
    return _match_dict(db, match)


@router.post("/{match_id}/join", summary="پیوستن به بازی دوبل")
def join(match_id: int, db: Session = DbSession, user: User = Depends(get_current_user)):
    match = doubles_service.join_match(db, user, match_id)
    return _match_dict(db, match)


@router.post("/{match_id}/leave", summary="ترک بازی دوبل")
def leave(match_id: int, db: Session = DbSession, user: User = Depends(get_current_user)):
    match = doubles_service.leave_match(db, user, match_id)
    return _match_dict(db, match)


@router.post("/{match_id}/cancel", summary="لغو دعوت‌نامه (فقط سازنده)")
def cancel(match_id: int, db: Session = DbSession, user: User = Depends(get_current_user)):
    match = doubles_service.cancel_match(db, user, match_id)
    return _match_dict(db, match)
