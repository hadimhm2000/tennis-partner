"""روتر بسته‌های جلسه‌ای — POST /packages (بخش ۵)."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import DbSession
from app.models import PartnerProfile, User
from app.schemas import PackageIn
from app.services import packages as packages_service
from app.services.errors import DomainError

router = APIRouter(tags=["packages"])


@router.post("/packages", summary="خرید بسته ۱۰ جلسه‌ای با ۱۰٪ تخفیف")
def buy_package(payload: PackageIn, db: Session = DbSession, user: User = Depends(get_current_user)):
    if not user.accepted_rules_at:
        raise DomainError("پیش از خرید بسته باید قوانین را بپذیرید (صفحه «قوانین»)")
    partner = db.get(PartnerProfile, payload.partner_id)
    if partner is None:
        raise DomainError("پارتنر پیدا نشد", 404)
    package = packages_service.purchase_package(db, user, partner, payload.sport)
    return {
        "id": package.id,
        "sport": package.sport,
        "sessions_total": package.sessions_total,
        "sessions_remaining": package.sessions_remaining,
        "price_per_session": package.price_per_session,
        "total_paid": package.price_per_session * package.sessions_total,
    }
