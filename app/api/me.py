"""روتر «من» — پروفایل، تأیید شماره، زمان‌های آزاد، رزروهای من، حسابداری (بخش ۵).

مسیرهای GET این روتر با تطبیق محتوا کار می‌کنند: مرورگر صفحه HTML می‌گیرد
و کلاینت API پاسخ JSON (مسیرهای بخش ۵ سند بدون تغییر می‌مانند).
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_partner_profile
from app.db import DbSession
from app.models import PartnerProfile, User
from app.schemas import AvailabilityIn, PhoneVerifyIn, ProfileIn
from app.security import normalize_mobile
from app.api.partners import sports_list
from app.services import accounting as accounting_service
from app.services import availability as availability_service
from app.services import booking as booking_service
from app.services import maintenance
from app.services import otp as otp_service
from app.services import packages as packages_service
from app.services import partners as partners_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.utils.tz import format_shamsi_date, format_shamsi_datetime

router = APIRouter(prefix="/me", tags=["me"])


@router.get("/profile", summary="پروفایل من")
def my_profile(db: Session = DbSession, user: User = Depends(get_current_user)):
    partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    return {
        "id": user.id,
        "mobile": user.mobile,
        "full_name": user.full_name,
        "phone_verified": user.phone_verified,
        "pending_mobile": user.pending_mobile,
        "role": user.role,
        "accepted_rules": bool(user.accepted_rules_at),
        "sheba": user.sheba,
        "wallet_balance": wallet_service.ensure_wallet(db, user).balance,
        "partner": _partner_dict(db, partner) if partner else None,
    }


def _partner_dict(db, p: PartnerProfile) -> dict:
    avg, count = booking_service.partner_rating(db, p.id)
    return {
        "id": p.id,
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
    }


@router.put("/profile", summary="ویرایش پروفایل (و ساخت پروفایل پارتنر)")
def update_profile(
    payload: ProfileIn, db: Session = DbSession, user: User = Depends(get_current_user)
):
    user.full_name = payload.full_name or user.full_name

    if payload.sheba:
        user.sheba = payload.sheba

    if payload.new_mobile:
        new_mobile = normalize_mobile(payload.new_mobile)
        if new_mobile != user.mobile:
            exists = db.query(User).filter(User.mobile == new_mobile, User.id != user.id).first()
            if exists:
                raise DomainError("این شماره به کاربر دیگری تعلق دارد")
            user.pending_mobile = new_mobile
            user.phone_verified = False

    if payload.partner is not None:
        partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
        data = payload.partner.model_dump(exclude={"sport", "level", "hourly_price", "sports"})
        if partner is None:
            partner = PartnerProfile(user_id=user.id)
            db.add(partner)
        for key, value in data.items():
            setattr(partner, key, value)
        partner.is_listed = True
        partners_service.set_sports(
            db, partner, {s.sport: (s.level, s.hourly_price) for s in payload.partner.sports}
        )

    return {"ok": True, "note": "برای فعال‌سازی شماره جدید، کد OTP آن را تأیید کنید." if user.pending_mobile else ""}


@router.post("/phone/verify", summary="تأیید شماره موبایل جدید")
def verify_phone(payload: PhoneVerifyIn, db: Session = DbSession, user: User = Depends(get_current_user)):
    otp_service.commit_pending_mobile(db, user, payload.code)
    return {"ok": True, "mobile": user.mobile}


@router.get("/availability", summary="زمان‌های آزاد من (پارتنر)")
def list_availability(
    db: Session = DbSession,
    user: User = Depends(get_current_user),
):
    partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    if partner is None:
        raise DomainError("ابتدا پروفایل پارتنر خود را کامل کنید", 404)
    return [
        {
            "id": w.id,
            "date": w.date.isoformat(),
            "date_shamsi": format_shamsi_date(w.date),
            "start_hour": w.start_hour,
            "end_hour": w.end_hour,
        }
        for w in availability_service.list_windows(db, partner)
    ]


@router.post("/availability", summary="ثبت بازه زمانی آزاد")
def add_availability(
    payload: AvailabilityIn,
    db: Session = DbSession,
    profile: PartnerProfile = Depends(get_partner_profile),
):
    window = availability_service.add_window(
        db, profile, payload.date.date(), payload.start_hour, payload.end_hour
    )
    return {"id": window.id, "date": window.date.isoformat()}


@router.delete("/availability/{window_id}", summary="حذف بازه زمانی آزاد")
def delete_availability(
    window_id: int,
    db: Session = DbSession,
    profile: PartnerProfile = Depends(get_partner_profile),
):
    availability_service.delete_window(db, profile, window_id)
    return {"ok": True}


@router.get("/bookings", summary="رزروهای من — نقش و بازه زمانی")
def my_bookings(
    role: str = Query("requester", pattern="^(requester|partner)$"),
    when: str = Query("upcoming", pattern="^(upcoming|past)$"),
    db: Session = DbSession,
    user: User = Depends(get_current_user),
):
    maintenance.run_maintenance_safe(db)
    return [_booking_dict(b) for b in booking_service.list_bookings(db, user, role, when)]


def _booking_dict(b) -> dict:
    return {
        "id": b.id,
        "start_at": b.start_at.isoformat(),
        "start_shamsi": format_shamsi_datetime(b.start_at),
        "price": b.price,
        "commission": b.commission,
        "status": b.status,
        "is_friendly": b.is_friendly,
        "package_id": b.package_id,
        "rating": b.rating,
        "review": b.review,
        "partner_name": b.partner.user.display_name,
        "requester_name": b.requester.display_name,
    }


@router.get("/accounting", summary="جدول حسابداری پارتنر")
def my_accounting(db: Session = DbSession, user: User = Depends(get_current_user)):
    return accounting_service.partner_accounting(db, user)


@router.get("/packages", summary="بسته‌های جلسه‌ای من")
def my_packages(db: Session = DbSession, user: User = Depends(get_current_user)):
    return [
        {
            "id": p.id,
            "partner_id": p.partner_id,
            "partner_name": p.partner.user.display_name,
            "sessions_total": p.sessions_total,
            "sessions_remaining": p.sessions_remaining,
            "price_per_session": p.price_per_session,
        }
        for p in packages_service.list_packages(db, user.id)
    ]


@router.post("/accept-rules", summary="پذیرش قوانین لغو و جریمه (بخش ۹)")
def accept_rules(db: Session = DbSession, user: User = Depends(get_current_user)):
    from app.models import utcnow

    user.accepted_rules_at = utcnow()
    return {"ok": True}
