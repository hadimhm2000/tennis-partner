"""سرویس کیف پول و دفتر کل — قلب قوانین مالی بخش ۴ سند.

اصول:
- همه مبلغ‌ها عدد صحیح تومان (app/money.py) — هرگز float.
- هر تغییر مالی = یک یا چند LedgerEntry + به‌روزرسانی موجودی، همه داخل همان
  تراکنشِ نشست جاری (commit تنها در پایان درخواست انجام می‌شود).
- موجودی هر کیف پول همیشه برابر جمع رکوردهای دفتر کل آن است (قابل بازسازی).
- پولِ «در حالت رزرو» از کیف پول بازیکن خارج و نزد پلتفرم نگه داشته می‌شود؛
  مجموع کل = شارژها − برداشت‌ها = موجودی‌ها + پولِ در escrow.

نقشه کامل جریان پول (P = قیمت، C = ۷٫۵٪، S = ۹۲٫۵٪ = سهم پارتنر، F = ۲۵٪ S):
- درخواست:        بازیکن −(P+C) رزرو
- رد/انقضا:       بازیکن +(P+C) بازگشت
- پذیرش:          پلتفرم +2C کارمزد (برگشت‌ناپذیر) — ۹۲٫۵٪ نزد پلتفرم می‌ماند
- پایان بازی:     پارتنر +S سهم پارتنر
- لغو >24س:       بازیکن +S بازگشت (کارمزد برنمی‌گردد)
- لغو پارتنر <24س: بازیکن +S بازگشت، پارتنر −F جریمه، بازیکن +F جریمه
- لغو بازیکن <24س: پارتنر +F جریمه، بازیکن +(S−F) بازگشت
- هم‌بازی دوستانه: هیچ حرکت مالی
"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import money
from app.models import (
    Booking,
    LedgerEntry,
    Payment,
    PlatformAccount,
    SessionPackage,
    User,
    Wallet,
    WithdrawalRequest,
    utcnow,
)
from app.services.errors import DomainError


# ---------------------------------------------------------------- ابزار پایه

def ensure_wallet(db: Session, user: User) -> Wallet:
    """کیف پول کاربر را می‌سازد/برمی‌گرداند (هر کاربر فقط یک کیف پول دارد)."""
    if user.id is None:
        raise DomainError("کاربر هنوز ذخیره نشده است")
    wallet = db.scalars(select(Wallet).where(Wallet.user_id == user.id)).first()
    if wallet is None:
        wallet = Wallet(user_id=user.id, balance=0)
        db.add(wallet)
        db.flush()
    return wallet


def platform_wallet(db: Session) -> Wallet:
    """کیف پول ویژه درآمد سایت — تنها جای که کارمزد به آن واریز می‌شود."""
    account = db.scalars(select(PlatformAccount).limit(1)).first()
    if account is None:
        wallet = Wallet(user_id=None, balance=0)
        db.add(wallet)
        db.flush()
        account = PlatformAccount(wallet_id=wallet.id)
        db.add(account)
        db.flush()
        return wallet
    return account.wallet


def lock_rows(db: Session, model, ids: list[int]):
    """قفل ردیف‌ها به ترتیب id برای جلوگیری از بن‌بست (بخش ۴: همه جابه‌جایی داخل تراکنش).

    در PostgreSQL معادل SELECT ... FOR UPDATE است؛ SQLite آن را نادیده می‌گیرد.
    populate_existing ضروری است: بدون آن SQLAlchemy مقدار قدیمیِ حافظه (موجودی پیش از قفل)
    را نگه می‌دارد و دو درخواست هم‌زمان روی هم می‌نویسند.
    """
    ids = sorted({i for i in ids if i is not None})
    if not ids:
        return []
    stmt = select(model).where(model.id.in_(ids)).order_by(model.id).with_for_update()
    stmt = stmt.execution_options(populate_existing=True)
    return list(db.scalars(stmt))


def _entry(
    db: Session,
    wallet: Wallet,
    amount: int,
    entry_type: str,
    booking: Booking | None = None,
    package: SessionPackage | None = None,
    description: str = "",
) -> LedgerEntry:
    """نوشتن یک رکورد دفتر کل و اعمال همان لحظه روی موجودی (int تضمین می‌شود)."""
    amount = int(amount)
    entry = LedgerEntry(
        wallet_id=wallet.id,
        booking_id=booking.id if booking is not None else None,
        package_id=package.id if package is not None else None,
        amount=amount,
        entry_type=entry_type,
        description=description,
    )
    db.add(entry)
    wallet.balance = int(wallet.balance) + amount
    return entry


def wallet_entries(db: Session, wallet_id: int, limit: int = 100) -> list[LedgerEntry]:
    return list(
        db.scalars(
            select(LedgerEntry)
            .where(LedgerEntry.wallet_id == wallet_id)
            .order_by(LedgerEntry.id.desc())
            .limit(limit)
        )
    )


# ---------------------------------------------------------------- شارژ و برداشت

def topup_credit(db: Session, user: User, amount: int, payment: Payment) -> LedgerEntry:
    """شارژ کیف پول پس از تأیید سمت سرور درگاه (§8: تأیید نهایی از طرف سرور درگاه)."""
    wallet = ensure_wallet(db, user)
    lock_rows(db, Wallet, [wallet.id])
    return _entry(
        db, wallet, int(amount), "topup",
        description=f"شارژ کیف پول — کد پیگیری {payment.gateway_ref or payment.authority or payment.id}",
    )


def request_withdrawal(db: Session, user: User, amount: int) -> WithdrawalRequest:
    """ثبت درخواست برداشت — تسویه دستی/شبا توسط ادمین (بخش ۹ سند).

    مبلغ همان لحظه از موجودی کنار گذاشته می‌شود تا پیش از تسویه خرج نشود؛
    اگر ادمین رد کند کامل برمی‌گردد.
    """
    from app.config import get_settings

    settings = get_settings()
    amount = int(amount)
    if amount < settings.min_withdraw:
        raise DomainError(f"حداقل مبلغ برداشت {settings.min_withdraw:,} تومان است")
    if not user.sheba:
        raise DomainError("برای برداشت، ابتدا شماره شبا خود را در پروفایل ثبت کنید")
    wallet = ensure_wallet(db, user)
    lock_rows(db, Wallet, [wallet.id])
    if wallet.balance < amount:
        raise DomainError("موجودی کیف پول برای این برداشت کافی نیست")
    pending = db.scalars(
        select(WithdrawalRequest).where(
            WithdrawalRequest.user_id == user.id, WithdrawalRequest.status == "pending"
        )
    ).first()
    if pending:
        raise DomainError("شما یک درخواست برداشت در انتظار تسویه دارید")
    wr = WithdrawalRequest(user_id=user.id, amount=amount, sheba=user.sheba, held=True)
    db.add(wr)
    db.flush()
    _entry(db, wallet, -amount, "withdrawal", description=f"درخواست برداشت به شبا {user.sheba}")
    return wr


def lock_withdrawal(db: Session, wid: int) -> WithdrawalRequest:
    wr = db.get(WithdrawalRequest, wid, with_for_update=True, populate_existing=True)
    if wr is None:
        raise DomainError("درخواست برداشت پیدا نشد", 404)
    return wr


def settle_withdrawal(db: Session, wr: WithdrawalRequest, note: str = "") -> WithdrawalRequest:
    """تسویه برداشت توسط ادمین. مبلغ هنگام درخواست از کیف پول کسر شده است؛
    فقط درخواست‌های قدیمی (held=False) همین‌جا کسر می‌شوند."""
    if wr.status != "pending":
        raise DomainError("این درخواست برداشت قبلاً تعیین وضعیت شده است")
    if not wr.held:
        wallet = ensure_wallet(db, db.get(User, wr.user_id))
        lock_rows(db, Wallet, [wallet.id])
        if wallet.balance < wr.amount:
            raise DomainError("موجودی فعلی کاربر برای تسویه کافی نیست")
        _entry(db, wallet, -wr.amount, "withdrawal", description=f"برداشت به حساب بانکی (شبا {wr.sheba or '—'})")
        wr.held = True
    wr.status = "settled"
    destination = note or wr.sheba or "تسویه دستی"
    wr.note = destination
    wr.settled_at = utcnow()
    return wr


def reject_withdrawal(db: Session, wr: WithdrawalRequest, note: str = "") -> WithdrawalRequest:
    if wr.status != "pending":
        raise DomainError("این درخواست برداشت قبلاً تعیین وضعیت شده است")
    if wr.held:
        wallet = ensure_wallet(db, db.get(User, wr.user_id))
        lock_rows(db, Wallet, [wallet.id])
        _entry(db, wallet, wr.amount, "withdrawal", description="بازگشت مبلغ برداشت ردشده")
        wr.held = False
    wr.status = "rejected"
    wr.note = note
    return wr


# ---------------------------------------------------------------- چرخه مالی رزرو

def hold_booking_funds(db: Session, booking: Booking) -> None:
    """درخواست رزرو: قیمت + ۷٫۵٪ کارمزد از کیف پول بازیکن کسر و رزرو می‌شود.

    اگر بسته جلسه‌ای داشته باشد، قیمت از اعتبار بسته و فقط کارمزد از کیف پول کسر می‌شود.
    """
    if booking.is_friendly:
        return  # هم‌بازی دوستانه: قیمت صفر، بدون کارمزد

    requester_wallet = ensure_wallet(db, booking.requester)
    lock_rows(db, Wallet, [requester_wallet.id])
    commission = money.payer_commission(booking.price)
    booking.commission_payer = commission

    if booking.package_id:
        package = booking.package
        if package is not None:
            lock_rows(db, SessionPackage, [package.id])
        if package is None or package.sessions_remaining < 1:
            raise DomainError("بسته جلسات معتبر نیست")
        if requester_wallet.balance < commission:
            raise DomainError(
                "موجودی کیف پول برای پرداخت کارمزد این جلسه کافی نیست؛ کیف پول را شارژ کنید"
            )
        package.sessions_remaining -= 1
        _entry(
            db, requester_wallet, -commission, "reserve", booking=booking,
            description=f"کارمزد ۷٫۵٪ رزرو جلسه از بسته (قیمت جلسه {booking.price:,} از اعتبار بسته)",
        )
    else:
        total = booking.price + commission
        if requester_wallet.balance < total:
            raise DomainError(
                f"موجودی کیف پول کافی نیست؛ {total:,} تومان لازم است "
                f"(قیمت {booking.price:,} + کارمزد {commission:,})"
            )
        _entry(
            db, requester_wallet, -total, "reserve", booking=booking,
            description=f"رزرو مبلغ بازی (قیمت {booking.price:,} + کارمزد ۷٫۵٪ {commission:,})",
        )


def release_hold(db: Session, booking: Booking) -> None:
    """رد یا انقضای درخواست (قبل از پذیرش): بازگشت کامل مبلغ و کارمزد."""
    if booking.is_friendly:
        return
    requester_wallet = ensure_wallet(db, booking.requester)
    lock_rows(db, Wallet, [requester_wallet.id])
    if booking.package_id:
        package = booking.package
        if package is not None:
            lock_rows(db, SessionPackage, [package.id])
            if package.sessions_remaining < package.sessions_total:
                package.sessions_remaining += 1  # جلسه به اعتبار بسته برمی‌گردد
        _entry(
            db, requester_wallet, booking.commission_payer, "refund", booking=booking,
            description="بازگشت کارمزد رزرو جلسه بسته (لغو قبل از پذیرش)",
        )
    else:
        _entry(
            db, requester_wallet, booking.price + booking.commission_payer, "refund", booking=booking,
            description="بازگشت کامل مبلغ و کارمزد (لغو قبل از پذیرش)",
        )


def settle_commission(db: Session, booking: Booking) -> None:
    """پذیرش پارتنر: کارمزد ۱۵٪ همان لحظه ثبت و برگشت‌ناپذیر است.

    ۷٫۵٪ بر عهده پرداخت‌کننده (روی قیمت اضافه شده) و ۷٫۵٪ از سهم پارتنر.
    باقی‌مانده (۹۲٫۵٪) تا پایان بازی نزد پلتفرم نگه داشته می‌شود.
    """
    if booking.is_friendly:
        booking.commission = 0
        return
    commission_partner = money.partner_commission(booking.price)
    booking.commission_partner = commission_partner
    booking.commission = booking.commission_payer + commission_partner
    platform = platform_wallet(db)
    lock_rows(db, Wallet, [platform.id])
    _entry(
        db, platform, booking.commission_payer, "commission", booking=booking,
        description=f"کارمزد ۷٫۵٪ پرداخت‌کننده (رزرو #{booking.id})",
    )
    _entry(
        db, platform, commission_partner, "commission", booking=booking,
        description=f"کارمزد ۷٫۵٪ سهم پارتنر (رزرو #{booking.id})",
    )


def payout_partner(db: Session, booking: Booking) -> None:
    """پایان بازی: باقی‌مانده (۹۲٫۵٪ قیمت) به کیف پول پارتنر واریز می‌شود."""
    if booking.is_friendly:
        return
    share = booking.price - booking.commission_partner
    partner_wallet = ensure_wallet(db, booking.partner.user)
    lock_rows(db, Wallet, [partner_wallet.id])
    _entry(
        db, partner_wallet, share, "partner_share", booking=booking,
        description=f"سهم پارتنر پس از پایان بازی (۹۲٫۵٪ قیمت {booking.price:,})",
    )


def cancellation_quote(booking: Booking, initiator: str) -> dict:
    """نتیجه مالی لغو، پیش از انجام آن — تنها منبع محاسبه برای صفحه تأیید و خود لغو.

    kind: free (دوستانه) | full (پیش از پذیرش) | early (بیش از ۲۴ ساعت) | late | admin
    """
    quote = {"kind": "free", "paid": 0, "refund": 0, "penalty": 0, "fee_lost": 0,
             "initiator": initiator, "session_back": False}
    if booking.is_friendly:
        return quote
    wallet_paid = booking.commission_payer + (0 if booking.package_id else booking.price)
    quote["paid"] = wallet_paid
    if booking.status == "pending":
        quote.update(kind="full", refund=wallet_paid, session_back=bool(booking.package_id))
        return quote
    remaining = booking.price - booking.commission_partner
    quote["fee_lost"] = booking.commission
    if initiator == "admin":
        quote.update(kind="admin", refund=remaining)
        return quote
    hours_left = (booking.start_at - utcnow()).total_seconds() / 3600
    if hours_left >= money.CANCEL_FREE_HOURS:
        quote.update(kind="early", refund=remaining)
        return quote
    penalty = money.penalty_amount(remaining)
    refund = remaining + penalty if initiator == "partner" else remaining - penalty
    quote.update(kind="late", refund=refund, penalty=penalty)
    return quote


def settle_cancellation(db: Session, booking: Booking, initiator: str) -> None:
    """لغو پس از پذیرش — دو شاخه اصلی بر اساس فاصله تا شروع بازی.

    - بیش از ۲۴ ساعت: باقی‌مانده به بازیکن برمی‌گردد، بدون جریمه؛ کارمزد برنمی‌گردد.
    - لغو توسط پارتنر (کمتر از ۲۴ ساعت): باقی‌مانده به بازیکن برمی‌گردد؛
      جریمه ۲۵٪ باقی‌مانده از کیف پول پارتنر کسر و مستقیم به بازیکن واریز می‌شود.
    - لغو توسط بازیکن (کمتر از ۲۴ ساعت): جریمه ۲۵٪ باقی‌مانده مستقیم به پارتنر
      و ۷۵٪ آن به بازیکن برمی‌گردد. سهمی برای سایت ندارد.
    """
    if booking.is_friendly:
        return
    remaining = booking.price - booking.commission_partner  # ۹۲٫۵٪
    requester_wallet = ensure_wallet(db, booking.requester)
    partner_wallet = ensure_wallet(db, booking.partner.user)
    lock_rows(db, Wallet, [requester_wallet.id, partner_wallet.id])

    quote = cancellation_quote(booking, initiator)
    if quote["kind"] == "admin":
        _entry(
            db, requester_wallet, remaining, "refund", booking=booking,
            description="لغو توسط مدیر سایت — بازگشت باقی‌مانده بدون جریمه",
        )
        return
    if quote["kind"] == "early":
        _entry(
            db, requester_wallet, remaining, "refund", booking=booking,
            description="لغو بیش از ۲۴ ساعت قبل از بازی — بازگشت باقی‌مانده بدون جریمه",
        )
        return

    penalty = quote["penalty"]
    if initiator == "partner":
        _entry(
            db, requester_wallet, remaining, "refund", booking=booking,
            description="لغو دیرهنگام توسط پارتنر — بازگشت باقی‌مانده به بازیکن",
        )
        # ممکن است موجودی پارتنر موقتاً منفی شود؛ تا تسویه بعدی جبران می‌شود
        _entry(
            db, partner_wallet, -penalty, "penalty", booking=booking,
            description="جریمه ۲۵٪ لغو دیرهنگام (کمتر از ۲۴ ساعت)",
        )
        _entry(
            db, requester_wallet, penalty, "penalty", booking=booking,
            description="دریافت جریمه لغو از پارتنر — مستقیم و بدون سهم سایت",
        )
    elif initiator == "requester":
        _entry(
            db, partner_wallet, penalty, "penalty", booking=booking,
            description="دریافت جریمه لغو دیرهنگام بازیکن — مستقیم و بدون سهم سایت",
        )
        _entry(
            db, requester_wallet, remaining - penalty, "refund", booking=booking,
            description="لغو دیرهنگام توسط بازیکن — بازگشت ۷۵٪ باقی‌مانده",
        )
    else:
        raise DomainError("طرف لغو نامعتبر است")


# ---------------------------------------------------------------- بسته جلسات

def charge_package_purchase(db: Session, requester: User, package: SessionPackage, total: int) -> None:
    """خرید بسته: کل مبلغ از کیف پول کسر و تا مصرف جلسات نزد پلتفرم نگه داشته می‌شود."""
    wallet = ensure_wallet(db, requester)
    lock_rows(db, Wallet, [wallet.id])
    if wallet.balance < total:
        raise DomainError(
            f"موجودی کیف پول برای خرید بسته کافی نیست؛ {total:,} تومان لازم است"
        )
    _entry(
        db, wallet, -int(total), "reserve", package=package,
        description=(
            f"خرید بسته {package.sessions_total} جلسه‌ای "
            f"(هر جلسه {package.price_per_session:,} تومان با ۱۰٪ تخفیف)"
        ),
    )


# ---------------------------------------------------------------- گزارش و صحت‌سنجی

def verify_ledger_integrity(db: Session) -> None:
    """موجودی هر کیف پول باید با جمع رکوردهایش برابر باشد — وگرنه خطا (بخش ۸)."""
    wallets = list(db.scalars(select(Wallet)))
    for wallet in wallets:
        total = db.scalar(
            select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(LedgerEntry.wallet_id == wallet.id)
        )
        if int(total) != int(wallet.balance):
            raise DomainError(
                f"ناسازگاری دفتر کل در کیف پول {wallet.id}: موجودی {wallet.balance} اما جمع رکوردها {total}"
            )


def system_totals(db: Session) -> dict:
    """گزارش مالی کل — پایه بررسی پایایی پول.

    برداشت‌ها در دفتر کل با علامت منفی ثبت می‌شوند؛ پایایی پول یعنی:
    شارژها + برداشت‌ها (منفی) = جمع موجودی‌ها + escrow
    """
    topups = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(LedgerEntry.entry_type == "topup")) or 0
    withdrawals = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(LedgerEntry.entry_type == "withdrawal")) or 0
    balances = db.scalar(select(func.coalesce(func.sum(Wallet.balance), 0))) or 0
    commission = platform_wallet(db).balance
    return {
        "topups": int(topups),
        "withdrawals": abs(int(withdrawals)),  # برای گزارش؛ در دفتر کل منفی است
        "balances_sum": int(balances),
        "commission_income": int(commission),
        # پول نزد پلتفرم: رزروهای فعال + اعتبار بسته‌های مصرف‌نشده
        "escrow": int(topups) + int(withdrawals) - int(balances),
    }
