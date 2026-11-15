"""روتر ادمین — خلاصه مالی/عملیاتی، پیامک‌ها، برداشت‌ها، نگهداشت (بخش ۵)."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db import get_db
from app.models import Booking, PartnerProfile, Payment, SmsLog, User, WithdrawalRequest
from app.schemas import WithdrawalActionIn
from app.services import maintenance, wallet as wallet_service
from app.services.errors import DomainError
from app.utils.tz import format_shamsi_datetime

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/summary", summary="خلاصه عملیاتی و مالی سایت")
def admin_summary(db: Session = Depends(get_db)):
    maintenance.run_maintenance_safe(db)
    users_count = db.scalar(select(func.count(User.id))) or 0
    partners_count = db.scalar(select(func.count(PartnerProfile.id))) or 0
    bookings_by_status = dict(
        db.execute(select(Booking.status, func.count(Booking.id)).group_by(Booking.status)).all()
    )
    gmv = db.scalar(
        select(func.coalesce(func.sum(Booking.price), 0)).where(Booking.status == "done")
    ) or 0
    totals = wallet_service.system_totals(db)
    withdrawals_pending = list(
        db.scalars(
            select(WithdrawalRequest)
            .where(WithdrawalRequest.status == "pending")
            .order_by(WithdrawalRequest.id)
        )
    )
    return {
        "users": int(users_count),
        "partners": int(partners_count),
        "bookings_by_status": {k: int(v) for k, v in bookings_by_status.items()},
        "gmv_done": int(gmv),                      # گردش مالی رزروهای انجام‌شده
        "commission_income": totals["commission_income"],  # درآمد کارمزد سایت
        "escrow": totals["escrow"],                # پول نزد پلتفرم (رزرو فعال + اعتبار بسته‌ها)
        "topups": totals["topups"],
        "withdrawals": totals["withdrawals"],
        "withdrawals_pending": [
            {
                "id": w.id,
                "user": (w.user.full_name or w.user.mobile),
                "mobile": w.user.mobile,
                "amount": w.amount,
                "created_at": w.created_at.isoformat(),
            }
            for w in withdrawals_pending
        ],
    }


@router.get("/sms", summary="آخرین پیامک‌های ارسالی")
def admin_sms(db: Session = Depends(get_db)):
    rows = db.scalars(select(SmsLog).order_by(SmsLog.id.desc()).limit(100))
    return [
        {
            "id": s.id,
            "recipient": s.recipient,
            "body": s.body,
            "status": s.status,
            "created_at": s.created_at.isoformat(),
            "created_shamsi": format_shamsi_datetime(s.created_at),
        }
        for s in rows
    ]


@router.get("/withdrawals", summary="همه درخواست‌های برداشت")
def admin_withdrawals(db: Session = Depends(get_db)):
    rows = db.scalars(select(WithdrawalRequest).order_by(WithdrawalRequest.id.desc()).limit(100))
    return [
        {
            "id": w.id,
            "user": w.user.full_name or w.user.mobile,
            "mobile": w.user.mobile,
            "amount": w.amount,
            "status": w.status,
            "sheba": w.sheba,
            "note": w.note,
            "created_at": w.created_at.isoformat(),
        }
        for w in rows
    ]


@router.post("/withdrawals/{wid}/settle", summary="تسویه برداشت")
def settle_withdrawal(wid: int, payload: WithdrawalActionIn | None = None, db: Session = Depends(get_db)):
    wr = db.get(WithdrawalRequest, wid)
    if wr is None:
        raise DomainError("درخواست برداشت پیدا نشد", 404)
    wallet_service.settle_withdrawal(db, wr, (payload.note if payload else "") or "")
    return {"ok": True, "status": wr.status}


@router.post("/withdrawals/{wid}/reject", summary="رد برداشت")
def reject_withdrawal(wid: int, payload: WithdrawalActionIn | None = None, db: Session = Depends(get_db)):
    wr = db.get(WithdrawalRequest, wid)
    if wr is None:
        raise DomainError("درخواست برداشت پیدا نشد", 404)
    wallet_service.reject_withdrawal(db, wr, (payload.note if payload else "") or "")
    return {"ok": True, "status": wr.status}


@router.post("/run-maintenance", summary="اجرای دستی انقضا و یادآوری‌ها")
def run_maintenance(db: Session = Depends(get_db)):
    return maintenance.run_maintenance(db)


@router.get("/payments", summary="آخرین پرداخت‌های درگاه")
def admin_payments(db: Session = Depends(get_db)):
    rows = db.scalars(select(Payment).order_by(Payment.id.desc()).limit(100))
    return [
        {
            "id": p.id,
            "user": p.user.mobile,
            "amount": p.amount,
            "status": p.status,
            "authority": p.authority,
            "ref": p.gateway_ref,
            "created_at": p.created_at.isoformat(),
        }
        for p in rows
    ]
