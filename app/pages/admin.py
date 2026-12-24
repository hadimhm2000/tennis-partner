"""پنل مدیریت."""
from fastapi import Form, Request
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.db import DbSession, Session
from app.models import Booking, DoubleMatch, PartnerProfile, Payment, SmsLog, User, WithdrawalRequest
from app.pages.common import AdminUser, page_router
from app.services import maintenance
from app.services import wallet as wallet_service
from app.ui import redirect, render
from app.utils.format import fa_digits

router = page_router()


@router.get("/admin")
def admin_page(request: Request, db: Session = DbSession, user: User = AdminUser):
    maintenance.run_maintenance_safe(db)

    def count(model, *where) -> int:
        return db.scalar(select(func.count(model.id)).where(*where)) or 0

    withdrawals = list(db.scalars(
        select(WithdrawalRequest).options(selectinload(WithdrawalRequest.user))
        .order_by((WithdrawalRequest.status != "pending"), WithdrawalRequest.id.desc()).limit(50)
    ))
    return render(
        request, "admin.html", db=db, user=user,
        stats={
            "users": count(User), "partners": count(PartnerProfile), "bookings": count(Booking),
            "matches": count(DoubleMatch, DoubleMatch.status == "open"),
            "stuck_payments": count(Payment, Payment.status == "pending"),
            "failed_sms": count(SmsLog, SmsLog.status == "failed"),
        },
        totals=wallet_service.system_totals(db), withdrawals=withdrawals,
        statuses=dict(db.execute(select(Booking.status, func.count(Booking.id)).group_by(Booking.status)).all()),
        sms=list(db.scalars(select(SmsLog).order_by(SmsLog.id.desc()).limit(30))),
    )


@router.post("/ui/admin/withdrawals/{wid}/settle")
def settle(wid: int, db: Session = DbSession, user: User = AdminUser, note: str = Form("")):
    wallet_service.settle_withdrawal(db, wallet_service.lock_withdrawal(db, wid), note.strip()[:255])
    return redirect("/admin", ok="برداشت تسویه‌شده ثبت شد.")


@router.post("/ui/admin/withdrawals/{wid}/reject")
def reject(wid: int, db: Session = DbSession, user: User = AdminUser, note: str = Form("")):
    wallet_service.reject_withdrawal(db, wallet_service.lock_withdrawal(db, wid), note.strip()[:255])
    return redirect("/admin", ok="برداشت رد شد و مبلغ به کیف پول کاربر برگشت.")


@router.post("/ui/admin/maintenance")
def run(db: Session = DbSession, user: User = AdminUser):
    r = maintenance.run_maintenance(db)
    return redirect("/admin", ok=fa_digits(
        f"منقضی: {r['expired']}، یادآوری: {r['reminders_sent']}، پایان خودکار: {r['auto_completed']}، "
        f"پرداخت بازیابی‌شده: {r['payments_reconciled']}"
    ))
