"""سرویس پرداخت — شارژ کیف پول از درگاه (بخش ۲ و ۵ و ۸ سند).

- ارائه‌دهنده mock: برای توسعه و تست — صفحه پرداخت آزمایشی داخل خود سایت.
- ارائه‌دهنده zarinpal: درگاه زرین‌پال (PG v4)؛ درخواست پرداخت، ریدایرکت و
  «تأیید نهایی از طرف سرور درگاه» (verify سمت سرور — بخش ۸).
- مبلغ شارژ فقط از رکورد Payment خوانده می‌شود؛ هرگز از ورودی کاربر در callback.

نکته تولید: پیش از انتشار، واحد مبلغ (تومان/ریال) و آدرس‌ها را با مستندات
روز زرین‌پال تطبیق دهید (تنظیم ZARINPAL_AMOUNT_UNIT).
"""
import secrets

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Payment, User, utcnow
from app.services import wallet as wallet_service
from app.services.errors import DomainError

ZARINPAL_REQUEST_URL = "{base}/pg/v4/payment/request.json"
ZARINPAL_VERIFY_URL = "{base}/pg/v4/payment/verify.json"
ZARINPAL_STARTPAY_URL = "{base}/pg/StartPay/{authority}"


def _amount_for_gateway(amount_toman: int) -> int:
    settings = get_settings()
    if settings.zarinpal_amount_unit == "rial":
        return amount_toman * 10
    return amount_toman


def start_topup(db: Session, user: User, amount: int) -> tuple[Payment, str]:
    """POST /wallet/topup — شارژ معمولی کیف پول."""
    return start_payment(db, user, amount, purpose="topup")


def start_payment(
    db: Session,
    user: User,
    amount: int,
    purpose: str = "topup",
    partner_id: int | None = None,
    slot_start_at=None,
    match_type: str = "singles",
) -> tuple[Payment, str]:
    """ساخت رکورد پرداخت و دریافت آدرس درگاه.

    purpose: topup (شارژ معمولی) | booking (پرداخت هزینه رزرو وقتی کیف پول کافی نیست)
    | package (خرید بسته وقتی کیف پول کافی نیست).
    برای booking/package، پس از تأیید پرداخت همان عملیات خودکار انجام می‌شود.
    """
    settings = get_settings()
    amount = int(amount)
    if amount < settings.min_topup:
        raise DomainError(f"حداقل مبلغ شارژ {settings.min_topup:,} تومان است")
    if purpose not in ("topup", "booking", "package"):
        raise DomainError("نوع پرداخت نامعتبر است")

    provider = settings.payment_provider
    if provider == "zarinpal" and not settings.zarinpal_merchant_id:
        raise DomainError("شناسه پذیرنده زرین‌پال تنظیم نشده است")

    payment = Payment(
        user_id=user.id,
        amount=amount,
        status="pending",
        purpose=purpose,
        partner_id=partner_id,
        slot_start_at=slot_start_at,
        match_type=match_type if purpose == "booking" else "singles",
    )
    db.add(payment)
    db.flush()

    callback_url = f"{settings.base_url.rstrip('/')}/wallet/callback"
    descriptions = {
        "topup": f"شارژ کیف پول {settings.app_name}",
        "booking": f"پرداخت هزینه رزرو بازی — {settings.app_name}",
        "package": f"پرداخت خرید بسته جلسه‌ای — {settings.app_name}",
    }
    description = descriptions[purpose]

    if provider == "zarinpal":
        base = "https://sandbox.zarinpal.com" if settings.zarinpal_sandbox else "https://payment.zarinpal.com"
        payload = {
            "merchant_id": settings.zarinpal_merchant_id,
            "amount": _amount_for_gateway(amount),
            "description": description,
            "callback_url": callback_url,
        }
        with httpx.Client(timeout=15) as client:
            resp = client.post(ZARINPAL_REQUEST_URL.format(base=base), json=payload)
            resp.raise_for_status()
            data = (resp.json() or {}).get("data") or {}
        authority = data.get("authority")
        if not authority or data.get("code") != 100:
            raise DomainError("ایجاد تراکنش در درگاه ناموفق بود")
        payment.authority = authority
        return payment, ZARINPAL_STARTPAY_URL.format(base=base, authority=authority)

    # حالت آزمایشی — درگاه ساختگی داخل سایت
    authority = f"MOCK-{secrets.token_hex(8)}"
    payment.authority = authority
    return payment, f"/wallet/mock-pay?authority={authority}"


def booking_amount_needed(db: Session, user: User, partner, friendly: bool = False) -> int:
    """مبلغ موردنیاز رزرو: قیمت + کارمزد ۷٫۵٪ پرداخت‌کننده.

    با بسته فعال: فقط کارمزد (قیمت جلسه از اعتبار بسته مصرف می‌شود).
    هم‌بازی دوستانه: صفر.
    """
    from app import money
    from app.services import packages as packages_service

    if friendly:
        return 0
    package = packages_service.get_active_package(db, user.id, partner.id)
    price = package.price_per_session if package else partner.hourly_price
    return price + money.payer_commission(price)


def package_amount_needed(partner) -> int:
    """مبلغ موردنیاز خرید بسته ۱۰ جلسه‌ای."""
    from app import money

    return money.package_session_price(partner.hourly_price) * money.PACKAGE_SESSIONS


def start_booking_payment(db: Session, user: User, partner, start_utc, match_type: str = "singles") -> tuple[Payment, str]:
    """کیف پول کافی نیست → درگاه برای «کسری مبلغ رزرو» باز می‌شود.

    مبلغ پرداخت = کسری (حداقل حد مجاز شارژ)؛ پس از تأیید، رزرو خودکار ثبت می‌شود.
    """
    settings = get_settings()
    from app.services import wallet as wallet_service

    wallet = wallet_service.ensure_wallet(db, user)
    needed = booking_amount_needed(db, user, partner)
    shortfall = max(0, needed - int(wallet.balance))
    amount = max(shortfall, settings.min_topup)
    return start_payment(
        db, user, amount, purpose="booking",
        partner_id=partner.id, slot_start_at=start_utc, match_type=match_type,
    )


def start_package_payment(db: Session, user: User, partner) -> tuple[Payment, str]:
    """کیف پول برای خرید بسته کافی نیست → درگاه برای کسری مبلغ بسته باز می‌شود."""
    settings = get_settings()
    from app.services import wallet as wallet_service

    wallet = wallet_service.ensure_wallet(db, user)
    needed = package_amount_needed(partner)
    shortfall = max(0, needed - int(wallet.balance))
    amount = max(shortfall, settings.min_topup)
    return start_payment(db, user, amount, purpose="package", partner_id=partner.id)


def handle_callback(db: Session, authority: str, gateway_status: str = "OK") -> Payment:
    """GET /wallet/callback — تأیید نهایی سمت سرور و شارژ یک‌بارهٔ کیف پول.

    - مبلغ فقط از رکورد Payment خوانده می‌شود (بخش ۸).
    - تکرار callback باعث شارژ دوباره نمی‌شود (idempotent).
    - اگر پرداخت برای رزرو/بسته باشد، پس از شارژ همان عملیات خودکار انجام می‌شود؛
      اگر اسلات در این فاصله پر شده باشد مبلغ در کیف پول می‌ماند و دلیل بازگردانده می‌شود.
    """
    settings = get_settings()
    if not authority:
        raise DomainError("کد پیگیری پرداخت نامعتبر است", 400)
    payment = db.scalars(select(Payment).where(Payment.authority == authority)).first()
    if payment is None:
        raise DomainError("پرداخت پیدا نشد", 404)
    if payment.status == "paid":
        return payment  # تکرار callback — بی‌اثر
    if payment.status == "failed":
        raise DomainError("این پرداخت قبلاً ناموفق ثبت شده است")

    if gateway_status != "OK":
        payment.status = "failed"
        return payment

    user = db.get(User, payment.user_id)

    if settings.payment_provider == "zarinpal":
        base = "https://sandbox.zarinpal.com" if settings.zarinpal_sandbox else "https://payment.zarinpal.com"
        payload = {
            "merchant_id": settings.zarinpal_merchant_id,
            "amount": _amount_for_gateway(payment.amount),
            "authority": authority,
        }
        with httpx.Client(timeout=15) as client:
            resp = client.post(ZARINPAL_VERIFY_URL.format(base=base), json=payload)
            resp.raise_for_status()
            data = (resp.json() or {}).get("data") or {}
        code = data.get("code")
        if code not in (100, 101):  # 101 = قبلاً تأییدشده
            payment.status = "failed"
            raise DomainError("تأیید پرداخت از طرف درگاه ناموفق بود")
        payment.gateway_ref = str(data.get("ref_id", "") or "")
    else:
        payment.gateway_ref = f"MOCKREF-{secrets.token_hex(4)}"

    payment.status = "paid"
    payment.paid_at = utcnow()
    wallet_service.topup_credit(db, user, payment.amount, payment)

    # عملیات خودکار پس از پرداخت (رزرو / خرید بسته)
    if payment.purpose == "booking":
        _run_deferred_booking(db, payment, user)
    elif payment.purpose == "package":
        _run_deferred_package(db, payment, user)
    return payment


def _run_deferred_booking(db: Session, payment: Payment, user: User) -> None:
    """پس از پرداخت موفق: ثبت خودکار درخواست رزروی که کاربر انتخاب کرده بود.

    اگر در فاصله پرداخت اسلات گرفته شده باشد، مبلغ در کیف پول می‌ماند و دلیل ثبت می‌شود.
    """
    from app.models import PartnerProfile
    from app.services import booking as booking_service
    from app.services.errors import DomainError

    partner = db.get(PartnerProfile, payment.partner_id) if payment.partner_id else None
    if partner is None or payment.slot_start_at is None:
        payment.result_note = "رزرو معلق پیدا نشد؛ مبلغ به کیف پول شما اضافه شد."
        return
    try:
        booking = booking_service.create_booking(
            db, user, partner, payment.slot_start_at, False, payment.match_type
        )
        payment.result_note = f"رزرو شماره {booking.id} ثبت شد و در انتظار پاسخ پارتنر است."
    except DomainError as exc:
        payment.result_note = (
            f"پرداخت انجام شد اما رزرو ممکن نشد ({exc.message})؛ "
            "مبلغ در کیف پول شما محفوظ است."
        )


def _run_deferred_package(db: Session, payment: Payment, user: User) -> None:
    """پس از پرداخت موفق: خرید خودکار بسته‌ای که کاربر انتخاب کرده بود."""
    from app.models import PartnerProfile
    from app.services import packages as packages_service
    from app.services.errors import DomainError

    partner = db.get(PartnerProfile, payment.partner_id) if payment.partner_id else None
    if partner is None:
        payment.result_note = "بسته معلق پیدا نشد؛ مبلغ به کیف پول شما اضافه شد."
        return
    try:
        pkg = packages_service.purchase_package(db, user, partner)
        payment.result_note = f"بسته {pkg.sessions_total} جلسه‌ای خریداری شد."
    except DomainError as exc:
        payment.result_note = (
            f"پرداخت انجام شد اما خرید بسته ممکن نشد ({exc.message})؛ "
            "مبلغ در کیف پول شما محفوظ است."
        )


def list_payments(db: Session, user_id: int) -> list[Payment]:
    return list(
        db.scalars(
            select(Payment).where(Payment.user_id == user_id).order_by(Payment.id.desc()).limit(50)
        )
    )
