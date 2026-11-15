"""روتر رزرو — POST /bookings و اکشن‌های چرخه عمر (بخش ۵)."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_db
from app.models import PartnerProfile, User
from app.schemas import BookingCancelIn, BookingCreateIn, BookingOut, RateIn
from app.services import booking as booking_service
from app.services.errors import DomainError
from app.utils.tz import tehran_to_naive_utc

router = APIRouter(prefix="/bookings", tags=["bookings"])


def _to_utc(dt) -> "object":
    """ورودی ISO — اگر ساده باشد به‌عنوان وقت تهران تفسیر و به UTC تبدیل می‌شود."""
    return tehran_to_naive_utc(dt)


@router.post("", response_model=BookingOut, summary="ایجاد درخواست رزرو")
def create_booking(payload: BookingCreateIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    partner = db.get(PartnerProfile, payload.partner_id)
    if partner is None:
        raise DomainError("پارتنر پیدا نشد", 404)
    start_utc = _to_utc(payload.start)
    booking = booking_service.create_booking(db, user, partner, start_utc, payload.friendly, payload.match_type)
    return booking


@router.get("/{booking_id}", response_model=BookingOut, summary="جزئیات یک رزرو")
def get_booking(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return booking_service.get_booking(db, user, booking_id)


@router.post("/{booking_id}/accept", response_model=BookingOut, summary="پذیرش توسط پارتنر")
def accept(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return booking_service.accept_booking(db, user, booking_id)


@router.post("/{booking_id}/decline", response_model=BookingOut, summary="رد توسط پارتنر")
def decline(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return booking_service.decline_booking(db, user, booking_id)


@router.post("/{booking_id}/cancel", response_model=BookingOut, summary="لغو توسط بازیکن یا پارتنر")
def cancel(
    booking_id: int,
    payload: BookingCancelIn | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    reason = payload.reason if payload else ""
    return booking_service.cancel_booking(db, user, booking_id, reason)


@router.post("/{booking_id}/complete", response_model=BookingOut, summary="ثبت پایان بازی")
def complete(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return booking_service.complete_booking(db, user, booking_id)


@router.post("/{booking_id}/rate", response_model=BookingOut, summary="امتیاز و نظر پس از پایان")
def rate(
    booking_id: int,
    payload: RateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return booking_service.rate_booking(db, user, booking_id, payload.rating, payload.review)
