"""جدول حسابداری پارتنر — GET /me/accounting (بخش ۵ سند).

برای هر پارتنر: ردیف هر رزروِ دارای جریان مالی (قیمت > ۰) با قیمت، کارمزد،
جریمه و خالص دریافتی، به‌همراه جمع‌ها، موجودی کیف پول و مبلغ در انتظار واریز.
"""
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Booking, LedgerEntry, PartnerProfile, User, Wallet
from app.services import wallet as wallet_service
from app.utils.tz import format_shamsi_datetime


@dataclass
class AccountingRow:
    booking_id: int
    when: str
    price: int
    commission: int
    penalty: int          # منفی = جریمه پرداختی پارتنر، مثبت = جریمه دریافتی
    net: int              # خالص اثر روی کیف پول پارتنر
    status: str
    status_fa: str
    player: str


STATUS_FA = {
    "pending": "در انتظار پاسخ",
    "accepted": "تأییدشده",
    "declined": "رد شده",
    "done": "انجام‌شده",
    "cancelled_by_requester": "لغو توسط بازیکن",
    "cancelled_by_partner": "لغو توسط شما",
    "expired": "منقضی‌شده",
}


def partner_accounting(db: Session, user: User) -> dict:
    partner = db.scalars(select(PartnerProfile).where(PartnerProfile.user_id == user.id)).first()
    if partner is None:
        return {
            "is_partner": False,
            "message": "ابتدا پروفایل پارتنر را در صفحه «پروفایل» تکمیل کنید.",
        }

    bookings = list(
        db.scalars(
            select(Booking)
            .where(Booking.partner_id == partner.id, Booking.price > 0)
            .order_by(Booking.start_at.desc())
            .limit(200)
        )
    )

    rows: list[AccountingRow] = []
    totals = {"price": 0, "commission": 0, "penalty": 0, "net": 0}
    pending_payout = 0  # سهمِ رزروهای تأییدشده که هنوز واریز نشده

    for b in bookings:
        # جریمه‌های این رزرو روی کیف پول پارتنر
        penalty_entries = list(
            db.scalars(
                select(LedgerEntry).where(
                    LedgerEntry.booking_id == b.id, LedgerEntry.entry_type == "penalty"
                )
            )
        )
        partner_penalty = sum(
            e.amount
            for e in penalty_entries
            if e.wallet_id == (wallet_service.ensure_wallet(db, b.partner.user).id)
        )
        if b.status == "done":
            net = b.price - b.commission_partner
        else:
            net = partner_penalty
        row = AccountingRow(
            booking_id=b.id,
            when=format_shamsi_datetime(b.start_at),
            price=b.price,
            commission=b.commission,
            penalty=partner_penalty,
            net=net,
            status=b.status,
            status_fa=STATUS_FA.get(b.status, b.status),
            player=b.requester.full_name or b.requester.mobile,
        )
        rows.append(row)
        totals["price"] += b.price if b.status == "done" else 0
        totals["commission"] += b.commission if b.status == "done" else 0
        totals["penalty"] += partner_penalty
        totals["net"] += net
        if b.status == "accepted":
            pending_payout += b.price - b.commission_partner

    wallet = wallet_service.ensure_wallet(db, user)
    return {
        "is_partner": True,
        "rows": rows,
        "totals": totals,
        "wallet_balance": wallet.balance,
        "pending_payout": pending_payout,
        "ledger": [
            {
                "when": format_shamsi_datetime(e.created_at),
                "type": e.entry_type,
                "amount": e.amount,
                "description": e.description,
            }
            for e in wallet_service.wallet_entries(db, wallet.id, limit=100)
        ],
    }
