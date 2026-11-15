"""روتر کیف پول — شارژ از درگاه، callback، برداشت (بخش ۵ و ۹ سند)."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import get_db
from app.models import User, WithdrawalRequest
from app.schemas import TopupIn, WithdrawIn
from app.services import payments as payments_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError

router = APIRouter(prefix="/wallet", tags=["wallet"])


@router.post("/topup", summary="شروع شارژ کیف پول — خروجی: آدرس درگاه")
def topup(payload: TopupIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    payment, redirect_url = payments_service.start_topup(db, user, payload.amount)
    return {"payment_id": payment.id, "amount": payment.amount, "redirect_url": redirect_url}


@router.get("/callback", summary="بازگشت از درگاه — تأیید سمت سرور و شارژ")
def gateway_callback(
    request: Request,
    authority: str = "",
    Status: str = "OK",  # noqa: N803 — نام پارامتر زرین‌پال
    Authority: str = "",  # noqa: N803
    db: Session = Depends(get_db),
):
    """نقطه بازگشت مرورگر از درگاه؛ تأیید نهایی از سرور درگاه انجام می‌شود (بخش ۸).

    مقصد بازگشت بر اساس هدف پرداخت انتخاب می‌شود (شارژ / رزرو / بسته).
    """
    from urllib.parse import quote

    token = Authority or authority
    status = Status or "OK"
    try:
        payment = payments_service.handle_callback(db, token, status)
        ok = payment.status == "paid"
    except DomainError as exc:
        return RedirectResponse(f"/me/wallet?err={exc.message}", status_code=303)
    if ok:
        if payment.purpose == "booking":
            return RedirectResponse(
                f"/bookings?ok_payment={quote(payment.result_note or 'پرداخت رزرو انجام شد')}&role=requester",
                status_code=303,
            )
        if payment.purpose == "package":
            return RedirectResponse(
                f"/me/packages?ok={quote(payment.result_note or 'بسته با موفقیت خریداری شد')}",
                status_code=303,
            )
        return RedirectResponse(f"/me/wallet?ok=1&amount={payment.amount}", status_code=303)
    return RedirectResponse("/me/wallet?err=پرداخت ناموفق بود", status_code=303)


@router.post("/withdraw", summary="ثبت درخواست برداشت (تسویه توسط ادمین)")
def withdraw(payload: WithdrawIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    wr = wallet_service.request_withdrawal(db, user, payload.amount)
    return {"id": wr.id, "amount": wr.amount, "status": wr.status}


@router.get("/ledger", summary="دفتر کل کیف پول من")
def my_ledger(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    wallet = wallet_service.ensure_wallet(db, user)
    return {
        "balance": wallet.balance,
        "entries": [
            {
                "id": e.id,
                "amount": e.amount,
                "type": e.entry_type,
                "description": e.description,
                "created_at": e.created_at.isoformat(),
            }
            for e in wallet_service.wallet_entries(db, wallet.id)
        ],
    }


@router.get("/withdrawals", summary="درخواست‌های برداشت من")
def my_withdrawals(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(
        select(WithdrawalRequest)
        .where(WithdrawalRequest.user_id == user.id)
        .order_by(WithdrawalRequest.id.desc())
    )
    return [
        {"id": w.id, "amount": w.amount, "status": w.status, "note": w.note, "created_at": w.created_at.isoformat()}
        for w in rows
    ]
