"""سرویس پرداخت — شارژ کیف پول از درگاه (بخش ۲ و ۵ و ۸ سند).

- ارائه‌دهنده mock: برای توسعه و تست — صفحه پرداخت آزمایشی داخل خود سایت.
- ارائه‌دهنده zarinpal: درگاه زرین‌پال (PG v4)؛ درخواست پرداخت، ریدایرکت و
  «تأیید نهایی از طرف سرور درگاه» (verify سمت سرور — بخش ۸).
- مبلغ شارژ فقط از رکورد Payment خوانده می‌شود؛ هرگز از ورودی کاربر در callback.

نکته تولید: پیش از انتشار، واحد مبلغ (تومان/ریال) و آدرس‌ها را با مستندات
روز زرین‌پال تطبیق دهید (تنظیم ZARINPAL_AMOUNT_UNIT).
"""
import logging
import secrets
from datetime import timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Payment, User, utcnow
from app.services import wallet as wallet_service
from app.services.errors import DomainError

logger = logging.getLogger(__name__)

RECONCILE_AFTER = timedelta(minutes=5)   # کمتر از این، کاربر هنوز ممکن است در درگاه باشد
RECONCILE_GIVE_UP = timedelta(hours=24)  # بعد از این، پرداخت ناتمام ناموفق حساب می‌شود


class GatewayUnavailable(DomainError):
    """درگاه در دسترس نبود — وضعیت پرداخت نامشخص است و نباید «ناموفق» ثبت شود."""


ZARINPAL_REQUEST_URL = "{base}/pg/v4/payment/request.json"
ZARINPAL_VERIFY_URL = "{base}/pg/v4/payment/verify.json"
ZARINPAL_STARTPAY_URL = "{base}/pg/StartPay/{authority}"


def _amount_for_gateway(amount_toman: int) -> int:
    settings = get_settings()
    if settings.zarinpal_amount_unit == "rial":
        return amount_toman * 10
    return amount_toman


def _gateway_currency() -> str:
    """واحد مبلغ باید صریح فرستاده شود؛ پیش‌فرض زرین‌پال ریال است."""
    return "IRR" if get_settings().zarinpal_amount_unit == "rial" else "IRT"


def _zarinpal_post(url: str, payload: dict) -> dict:
    """تماس با زرین‌پال؛ قطعی شبکه و پاسخ ناخوانا به پیام قابل فهم تبدیل می‌شود."""
    try:
        with httpx.Client(timeout=15) as client:
            body = client.post(url, json=payload).json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("zarinpal unreachable: %s", exc)
        raise GatewayUnavailable("درگاه پرداخت الان پاسخ نمی‌دهد؛ چند دقیقه دیگر دوباره تلاش کنید", 502)
    data = (body or {}).get("data") if isinstance(body, dict) else None
    return data if isinstance(data, dict) else {}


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
    sport: str | None = None,
    plan: str | None = None,
) -> tuple[Payment, str]:
    """ساخت رکورد پرداخت و دریافت آدرس درگاه.

    purpose: topup (شارژ معمولی) | booking (پرداخت هزینه رزرو وقتی کیف پول کافی نیست)
    | package (خرید بسته) | subscription (اشتراک مربی).
    برای همه به‌جز topup، پس از تأیید پرداخت همان عملیات خودکار انجام می‌شود.
    """
    settings = get_settings()
    amount = int(amount)
    if amount < settings.min_topup:
        raise DomainError(f"حداقل مبلغ شارژ {settings.min_topup:,} تومان است")
    if purpose not in ("topup", "booking", "package", "subscription"):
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
        sport=sport,
        plan=plan,
    )
    db.add(payment)
    db.flush()

    callback_url = f"{settings.base_url.rstrip('/')}/wallet/callback"
    descriptions = {
        "topup": f"شارژ کیف پول {settings.app_name}",
        "booking": f"پرداخت هزینه رزرو بازی — {settings.app_name}",
        "package": f"پرداخت خرید بسته جلسه‌ای — {settings.app_name}",
        "subscription": f"اشتراک مربی — {settings.app_name}",
    }
    description = descriptions[purpose]

    if provider == "zarinpal":
        base = "https://sandbox.zarinpal.com" if settings.zarinpal_sandbox else "https://payment.zarinpal.com"
        data = _zarinpal_post(ZARINPAL_REQUEST_URL.format(base=base), {
            "merchant_id": settings.zarinpal_merchant_id,
            "amount": _amount_for_gateway(amount),
            "currency": _gateway_currency(),
            "description": description,
            "callback_url": callback_url,
        })
        authority = data.get("authority")
        if not authority or data.get("code") != 100:
            raise DomainError("ایجاد تراکنش در درگاه ناموفق بود")
        payment.authority = authority
        return payment, ZARINPAL_STARTPAY_URL.format(base=base, authority=authority)

    # حالت آزمایشی — درگاه ساختگی داخل سایت
    authority = f"MOCK-{secrets.token_hex(8)}"
    payment.authority = authority
    return payment, f"/wallet/mock-pay?authority={authority}"


def _offer(partner, sport: str | None):
    offer = partner.offer(sport)
    if offer is None:
        raise DomainError("این پارتنر در این رشته بازی نمی‌کند")
    return offer


def booking_amount_needed(db: Session, user: User, partner, friendly: bool = False, sport: str | None = None) -> int:
    """مبلغ موردنیاز رزرو: قیمت + کارمزد ۷٫۵٪ پرداخت‌کننده.

    با بسته فعال: فقط کارمزد (قیمت جلسه از اعتبار بسته مصرف می‌شود).
    هم‌بازی دوستانه: صفر.
    """
    from app import money
    from app.services import packages as packages_service

    if friendly:
        return 0
    offer = _offer(partner, sport)
    package = packages_service.get_active_package(db, user.id, partner.id, offer.sport)
    price = package.price_per_session if package else offer.hourly_price
    fee = money.payer_commission(price)
    return fee if package else price + fee


def package_amount_needed(partner, sport: str | None = None) -> int:
    """مبلغ موردنیاز خرید بسته ۱۰ جلسه‌ای."""
    from app import money

    return money.package_session_price(_offer(partner, sport).hourly_price) * money.PACKAGE_SESSIONS


def start_booking_payment(
    db: Session, user: User, partner, start_utc, match_type: str = "singles", sport: str | None = None
) -> tuple[Payment, str]:
    """کیف پول کافی نیست → درگاه برای «کسری مبلغ رزرو» باز می‌شود.

    مبلغ پرداخت = کسری (حداقل حد مجاز شارژ)؛ پس از تأیید، رزرو خودکار ثبت می‌شود.
    """
    settings = get_settings()
    from app.services import wallet as wallet_service

    wallet = wallet_service.ensure_wallet(db, user)
    needed = booking_amount_needed(db, user, partner, sport=sport)
    shortfall = max(0, needed - int(wallet.balance))
    amount = max(shortfall, settings.min_topup)
    return start_payment(
        db, user, amount, purpose="booking",
        partner_id=partner.id, slot_start_at=start_utc, match_type=match_type, sport=_offer(partner, sport).sport,
    )


def start_package_payment(db: Session, user: User, partner, sport: str | None = None) -> tuple[Payment, str]:
    """کیف پول برای خرید بسته کافی نیست → درگاه برای کسری مبلغ بسته باز می‌شود."""
    settings = get_settings()
    from app.services import wallet as wallet_service

    wallet = wallet_service.ensure_wallet(db, user)
    needed = package_amount_needed(partner, sport)
    shortfall = max(0, needed - int(wallet.balance))
    amount = max(shortfall, settings.min_topup)
    return start_payment(db, user, amount, purpose="package", partner_id=partner.id, sport=_offer(partner, sport).sport)


def handle_callback(
    db: Session, authority: str, gateway_status: str = "OK", from_reconcile: bool = False
) -> Payment:
    """GET /wallet/callback — تأیید نهایی سمت سرور و شارژ یک‌بارهٔ کیف پول.

    - مبلغ فقط از رکورد Payment خوانده می‌شود (بخش ۸).
    - تکرار callback باعث شارژ دوباره نمی‌شود (idempotent).
    - اگر پرداخت برای رزرو/بسته باشد، پس از شارژ همان عملیات خودکار انجام می‌شود؛
      اگر اسلات در این فاصله پر شده باشد مبلغ در کیف پول می‌ماند و دلیل بازگردانده می‌شود.
    """
    settings = get_settings()
    if not authority:
        raise DomainError("کد پیگیری پرداخت نامعتبر است", 400)
    # قفل ردیف: دو callback هم‌زمان نباید دو بار شارژ کنند
    payment = db.scalars(
        select(Payment)
        .where(Payment.authority == authority)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if payment is None:
        raise DomainError("پرداخت پیدا نشد", 404)
    if payment.status == "paid":
        return payment  # تکرار callback — بی‌اثر
    if payment.status == "failed":
        return payment

    if gateway_status != "OK":
        payment.status = "failed"
        return payment

    user = db.get(User, payment.user_id)

    if settings.payment_provider == "zarinpal":
        base = "https://sandbox.zarinpal.com" if settings.zarinpal_sandbox else "https://payment.zarinpal.com"
        try:
            data = _zarinpal_post(ZARINPAL_VERIFY_URL.format(base=base), {
                "merchant_id": settings.zarinpal_merchant_id,
                "amount": _amount_for_gateway(payment.amount),
                "currency": _gateway_currency(),
                "authority": authority,
            })
        except GatewayUnavailable:
            # پول شاید کم شده باشد: پرداخت «در انتظار» می‌ماند و reconcile_pending دوباره می‌پرسد
            return payment
        if data.get("code") not in (100, 101):  # 101 = قبلاً تأییدشده
            if not from_reconcile:
                payment.status = "failed"
            return payment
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
    elif payment.purpose == "subscription":
        _run_deferred_subscription(db, payment, user)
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
        payment.result_ok = False
        return
    try:
        booking = booking_service.create_booking(
            db, user, partner, payment.slot_start_at, False, payment.match_type, payment.sport
        )
        payment.result_note = f"رزرو شماره {booking.id} ثبت شد و در انتظار پاسخ پارتنر است."
        payment.result_ok = True
    except DomainError as exc:
        payment.result_note = (
            f"پرداخت انجام شد اما رزرو ممکن نشد ({exc.message})؛ "
            "مبلغ در کیف پول شما محفوظ است."
        )[:255]
        payment.result_ok = False


def _run_deferred_package(db: Session, payment: Payment, user: User) -> None:
    """پس از پرداخت موفق: خرید خودکار بسته‌ای که کاربر انتخاب کرده بود."""
    from app.models import PartnerProfile
    from app.services import packages as packages_service
    from app.services.errors import DomainError

    partner = db.get(PartnerProfile, payment.partner_id) if payment.partner_id else None
    if partner is None:
        payment.result_note = "بسته معلق پیدا نشد؛ مبلغ به کیف پول شما اضافه شد."
        payment.result_ok = False
        return
    try:
        pkg = packages_service.purchase_package(db, user, partner, payment.sport)
        payment.result_note = f"بسته {pkg.sessions_total} جلسه‌ای خریداری شد."
        payment.result_ok = True
    except DomainError as exc:
        payment.result_note = (
            f"پرداخت انجام شد اما خرید بسته ممکن نشد ({exc.message})؛ "
            "مبلغ در کیف پول شما محفوظ است."
        )[:255]
        payment.result_ok = False


def _run_deferred_subscription(db: Session, payment: Payment, user: User) -> None:
    """پس از پرداخت موفق: فعال کردن اشتراک مربی از کیف پولی که همین حالا شارژ شد."""
    from app.services import coaching
    from app.utils.tz import format_shamsi_date, naive_utc_to_tehran

    try:
        sub = coaching.buy_subscription(db, user, payment.plan or "")
        payment.result_note = f"اشتراک مربی تا {format_shamsi_date(naive_utc_to_tehran(sub.ends_at))} فعال شد."
        payment.result_ok = True
    except DomainError as exc:
        payment.result_note = (
            f"پرداخت انجام شد اما اشتراک فعال نشد ({exc.message})؛ مبلغ در کیف پول شما محفوظ است."
        )[:255]
        payment.result_ok = False


def reconcile_pending(db: Session) -> int:
    """پرداخت‌های زرین‌پال که کاربر انجام داده ولی تأییدشان نیمه‌کاره مانده را دوباره می‌پرسد."""
    if get_settings().payment_provider != "zarinpal":
        return 0
    now = utcnow()
    rows = list(db.execute(
        select(Payment.authority, Payment.created_at)
        .where(Payment.status == "pending", Payment.authority.isnot(None),
               Payment.created_at <= now - RECONCILE_AFTER)
        .order_by(Payment.id)
        .limit(20)
    ))
    done = 0
    for authority, created_at in rows:
        payment = handle_callback(db, authority, "OK", from_reconcile=True)
        if payment.status == "paid":
            done += 1
        elif payment.status == "pending" and created_at <= now - RECONCILE_GIVE_UP:
            payment.status = "failed"
    return done


def list_payments(db: Session, user_id: int) -> list[Payment]:
    return list(
        db.scalars(
            select(Payment).where(Payment.user_id == user_id).order_by(Payment.id.desc()).limit(50)
        )
    )
