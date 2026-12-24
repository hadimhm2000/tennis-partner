"""روتر کیف پول — شارژ از درگاه، callback، برداشت (بخش ۵ و ۹ سند)."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db import DbSession
from app.models import User, WithdrawalRequest
from app.schemas import TopupIn, WithdrawIn
from app.services import payments as payments_service
from app.services import wallet as wallet_service

router = APIRouter(prefix="/wallet", tags=["wallet"])


@router.post("/topup", summary="شروع شارژ کیف پول — خروجی: آدرس درگاه")
def topup(payload: TopupIn, db: Session = DbSession, user: User = Depends(get_current_user)):
    payment, redirect_url = payments_service.start_topup(db, user, payload.amount)
    return {"payment_id": payment.id, "amount": payment.amount, "redirect_url": redirect_url}


@router.get("/callback", summary="بازگشت از درگاه — تأیید سمت سرور و شارژ")
def gateway_callback(
    authority: str = "",
    Status: str = "OK",  # noqa: N803 — نام پارامتر زرین‌پال
    Authority: str = "",  # noqa: N803
    db: Session = DbSession,
):
    """نقطه بازگشت مرورگر از درگاه؛ تأیید نهایی از سرور درگاه انجام می‌شود (بخش ۸).

    مقصد بازگشت بر اساس هدف پرداخت انتخاب می‌شود (شارژ / رزرو / بسته).
    """
    from app.pages.common import payment_result_redirect

    payment = payments_service.handle_callback(db, Authority or authority, Status or "OK")
    return payment_result_redirect(payment)


@router.post("/withdraw", summary="ثبت درخواست برداشت (تسویه توسط ادمین)")
def withdraw(payload: WithdrawIn, db: Session = DbSession, user: User = Depends(get_current_user)):
    wr = wallet_service.request_withdrawal(db, user, payload.amount)
    return {"id": wr.id, "amount": wr.amount, "status": wr.status}


@router.get("/ledger", summary="دفتر کل کیف پول من")
def my_ledger(db: Session = DbSession, user: User = Depends(get_current_user)):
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
def my_withdrawals(db: Session = DbSession, user: User = Depends(get_current_user)):
    rows = db.scalars(
        select(WithdrawalRequest)
        .where(WithdrawalRequest.user_id == user.id)
        .order_by(WithdrawalRequest.id.desc())
    )
    return [
        {"id": w.id, "amount": w.amount, "status": w.status, "note": w.note, "created_at": w.created_at.isoformat()}
        for w in rows
    ]
