"""روتر صفحات مرورگری — Jinja2 + HTMX (بخش ۲ سند: نمایش قابل انتقال).

نکته: تمام منطق مالی همین صفحات نیز از همان سرویس‌های تست‌شده استفاده می‌کند.
ورود با کوکی httponly + SameSite=Strict (محافظت پایه CSRF برای فرم‌های same-site).
"""
from datetime import date, timedelta
from urllib.parse import quote


from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import (
    AvailabilityWindow,
    Booking,
    PartnerProfile,
    Payment,
    SmsLog,
    User,
    WithdrawalRequest,
    utcnow,
)
from app.security import create_access_token, normalize_mobile
from app.services import accounting as accounting_service
from app.services import availability as availability_service
from app.services import booking as booking_service
from app.services import doubles as doubles_service
from app.services import maintenance
from app.services import notifications as notifications_service
from app.services import otp as otp_service
from app.services import packages as packages_service
from app.services import payments as payments_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.ui import render
from app.utils.tz import (
    local_date_hour_to_utc,
    naive_utc_to_tehran,
    next_days,
    parse_date_or_none,
    tehran_now,
)

router = APIRouter(include_in_schema=False)

settings = get_settings()


def _login_redirect(request: Request) -> RedirectResponse:
    return RedirectResponse(f"/login?err={quote('ابتدا وارد شوید')}&next={quote(request.url.path)}", status_code=303)


def _back(path: str, exc: Exception) -> RedirectResponse:
    return RedirectResponse(f"{path}?err={quote(str(exc))}", status_code=303)


# ---------------------------------------------------------------- عمومی و ورود

@router.get("/")
def index(request: Request, db: Session = Depends(get_db)):
    return render(request, "index.html", db=db)


@router.get("/login")
def login_page(request: Request, db: Session = Depends(get_db)):
    return render(request, "login.html", db=db, step=1, mobile="", dev_code="")


@router.post("/login/step1")
def login_step1(request: Request, db: Session = Depends(get_db), mobile: str = Form(...)):
    mobile_clean = normalize_mobile(mobile)
    try:
        result = otp_service.request_otp(db, mobile_clean)
    except DomainError as exc:
        return render(request, "login.html", db=db, step=1, mobile=mobile_clean, dev_code="", error=str(exc))
    return render(
        request, "login.html", db=db, step=2, mobile=mobile_clean,
        dev_code=result.get("dev_code", ""), ttl=result.get("expires_in_minutes", 2),
    )


@router.post("/login/step2")
def login_step2(request: Request, db: Session = Depends(get_db), mobile: str = Form(...), code: str = Form(...)):
    try:
        user = otp_service.verify_otp(db, mobile, code)
    except DomainError as exc:
        return render(request, "login.html", db=db, step=2, mobile=mobile, dev_code="", error=str(exc))
    token = create_access_token(user.id, user.role)
    nxt = request.query_params.get("next") or "/partners"
    if not nxt.startswith("/"):
        nxt = "/partners"
    # قوانین همان‌جا بعد از ورود نشان داده می‌شود و دیگر وسط کار پرسیده نمی‌شود
    if not user.accepted_rules_at:
        nxt = f"/rules?next={quote(nxt)}"
    response = RedirectResponse(nxt, status_code=303)
    response.set_cookie(
        "token", token, httponly=True, samesite="strict",
        max_age=settings.jwt_expire_days * 24 * 3600,
        secure=(settings.environment == "production"),
    )
    return response


@router.get("/logout")
def logout():
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie("token")
    return response


@router.get("/rules")
def rules_page(request: Request, db: Session = Depends(get_db)):
    return render(request, "rules.html", db=db)


@router.post("/rules/accept")
def rules_accept(request: Request, db: Session = Depends(get_db), next: str = Form("")):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    user.accepted_rules_at = utcnow()
    target = next or request.query_params.get("next") or "/partners"
    if not target.startswith("/"):
        target = "/partners"
    return RedirectResponse(target, status_code=303)


# ---------------------------------------------------------------- اعلان‌های درون‌سایتی

@router.get("/notifications")
def notifications_page(request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    items = notifications_service.recent_notifications(db, user.id)
    unread = sum(1 for n in items if n.read_at is None)
    return render(request, "notifications.html", db=db, items=items, unread=unread)


@router.post("/notifications/read-all")
def notifications_read_all(request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    notifications_service.mark_all_read(db, user.id)
    return RedirectResponse("/notifications", status_code=303)


@router.get("/notifications/unread-count")
def notifications_unread_count(request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return {"count": 0}
    return {"count": notifications_service.unread_count(db, user.id)}


# ---------------------------------------------------------------- جست‌وجوی پارتنر
# توجه: توابع partners_page و partner_page از داخل روتر /partners (تطبیق محتوا)
# صدا زده می‌شوند؛ اینجا فقط تعریف شده‌اند و مسیر مستقل ندارند.

def partners_page(
    request: Request,
    db: Session,
    sport: str = "",
    level: str = "",
    max_price: str = "",
    play_type: str = "",
    friendly: str = "",
):
    maintenance.run_maintenance_safe(db)
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    mp = int(max_price) if max_price.isdigit() else None
    play_type = play_type if play_type in ("singles", "doubles") else ""
    friendly_only = friendly in ("1", "true", "on")
    partners = booking_service.search_partners(
        db, sport or None, level or None, mp,
        play_type=play_type or None, friendly_only=friendly_only,
    )
    items = []
    for p in partners:
        avg, count = booking_service.partner_rating(db, p.id)
        items.append({"p": p, "avg": avg, "count": count})
    return render(
        request, "partners.html", db=db, items=items, sport=sport, level=level,
        max_price=max_price, play_type=play_type, friendly=friendly_only,
    )


def partner_page(request: Request, partner_id: int, db: Session):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    partner = db.get(PartnerProfile, partner_id)
    if partner is None:
        return _back("/partners", DomainError("پارتنر پیدا نشد", 404))
    avg, count = booking_service.partner_rating(db, partner.id)

    windows = availability_service.list_windows(db, partner)
    by_date: dict[date, list[AvailabilityWindow]] = {}
    for w in windows:
        by_date.setdefault(w.date, []).append(w)

    # اسلات‌های رزروشده (فعال) برای غیرفعال کردن دکمه‌ها
    active_starts = {
        b.start_at
        for b in db.scalars(
            select(Booking).where(
                Booking.partner_id == partner.id, Booking.status.in_(("pending", "accepted"))
            )
        )
    }

    days = next_days(settings.max_days_ahead)
    slots = []
    today = tehran_now().date()
    now_h = tehran_now().hour
    for d in days:
        day_windows = by_date.get(d, [])
        if not day_windows:
            continue
        hours = []
        for w in day_windows:
            for h in range(w.start_hour, w.end_hour):
                start_utc = local_date_hour_to_utc(d, h)
                booked = start_utc in active_starts
                past = (d == today and h <= now_h)
                hours.append({"h": h, "booked": booked, "past": past})
        slots.append({"date": d, "hours": hours})

    my_packages = [
        p for p in packages_service.list_packages(db, user.id) if p.partner_id == partner.id and p.sessions_remaining > 0
    ]
    wallet = wallet_service.ensure_wallet(db, user)
    needed = payments_service.booking_amount_needed(db, user, partner)
    return render(
        request, "partner.html", db=db, partner=partner, avg=avg, count=count,
        slots=slots, my_package=my_packages[0] if my_packages else None,
        package_price=money_pkg(partner),
        wallet_balance=wallet.balance, booking_needed=needed,
    )


def money_pkg(partner: PartnerProfile) -> int:
    from app import money

    return money.package_session_price(partner.hourly_price)


# ---------------------------------------------------------------- رزروها

@router.get("/bookings")
def bookings_page(
    request: Request,
    db: Session = Depends(get_db),
    role: str = "requester",
    when: str = "upcoming",
    ok_booking: str = "",
):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    maintenance.run_maintenance_safe(db)
    role = role if role in ("requester", "partner") else "requester"
    when = when if when in ("upcoming", "past") else "upcoming"
    bookings = booking_service.list_bookings(db, user, role, when)
    now = utcnow()
    items = [
        {
            "b": b,
            "can_accept": role == "partner" and b.status == "pending",
            "can_decline": role == "partner" and b.status == "pending",
            "can_cancel": b.status in ("pending", "accepted"),
            # پایان بازی خودکار است؛ دیگر دکمه‌ی «ثبت پایان» لازم نیست
            "auto_finish_at": b.start_at + timedelta(minutes=settings.auto_complete_after_minutes)
            if b.status == "accepted" else None,
            "can_rate": role == "requester" and b.status == "done" and b.rating is None,
        }
        for b in bookings
    ]
    # تأییدیه برجسته رزرو تازه ثبت‌شده (ok_booking=<id>)
    just_created = None
    if ok_booking.isdigit():
        b = db.get(Booking, int(ok_booking))
        if b is not None and user.id in (b.requester_id, b.partner.user_id):
            just_created = b
    # پیام پرداخت درگاه (ok_payment=...) — نتیجه رزرو خودکار پس از پرداخت
    ok_payment = request.query_params.get("ok_payment", "")
    return render(
        request, "bookings.html", db=db, items=items, role=role, when=when,
        just_created=just_created, **({"ok": ok_payment} if ok_payment else {}),
    )


@router.post("/ui/bookings")
def ui_create_booking(
    request: Request,
    db: Session = Depends(get_db),
    partner_id: int = Form(...),
    date: str = Form(...),
    hour: int = Form(...),
    friendly: bool = Form(False),
    match_type: str = Form("singles"),
):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    partner = db.get(PartnerProfile, partner_id)
    if partner is None:
        return _back("/partners", DomainError("پارتنر پیدا نشد", 404))
    d = parse_date_or_none(date)
    if d is None:
        return _back(f"/partners/{partner_id}", DomainError("تاریخ نامعتبر است"))
    start_utc = local_date_hour_to_utc(d, hour)

    # پرداخت فقط از کیف پول نیست: اگر موجودی کافی نباشد، درگاه برای کسری مبلغ باز می‌شود
    if not friendly:
        wallet = wallet_service.ensure_wallet(db, user)
        needed = payments_service.booking_amount_needed(db, user, partner)
        if wallet.balance < needed:
            try:
                _payment, redirect_url = payments_service.start_booking_payment(
                    db, user, partner, start_utc, match_type
                )
            except DomainError as exc:
                return _back(f"/partners/{partner_id}", exc)
            return RedirectResponse(redirect_url, status_code=303)

    try:
        booking = booking_service.create_booking(db, user, partner, start_utc, friendly, match_type)
    except DomainError as exc:
        return _back(f"/partners/{partner_id}", exc)
    return RedirectResponse(f"/bookings?ok_booking={booking.id}&role=requester", status_code=303)


def _booking_action(request: Request, db: Session, booking_id: int, fn, back_path="/bookings", **kwargs):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    try:
        fn(db, user, booking_id, **kwargs)
    except DomainError as exc:
        return _back(back_path, exc)
    return RedirectResponse(back_path, status_code=303)


@router.post("/ui/bookings/{booking_id}/accept")
def ui_accept(booking_id: int, request: Request, db: Session = Depends(get_db)):
    return _booking_action(request, db, booking_id, booking_service.accept_booking)


@router.post("/ui/bookings/{booking_id}/decline")
def ui_decline(booking_id: int, request: Request, db: Session = Depends(get_db)):
    return _booking_action(request, db, booking_id, booking_service.decline_booking)


@router.post("/ui/bookings/{booking_id}/cancel")
def ui_cancel(booking_id: int, request: Request, db: Session = Depends(get_db), reason: str = Form("")):
    return _booking_action(request, db, booking_id, booking_service.cancel_booking, reason=reason)


@router.post("/ui/bookings/{booking_id}/complete")
def ui_complete(booking_id: int, request: Request, db: Session = Depends(get_db)):
    return _booking_action(request, db, booking_id, booking_service.complete_booking)


@router.post("/ui/bookings/{booking_id}/rate")
def ui_rate(booking_id: int, request: Request, db: Session = Depends(get_db), rating: int = Form(...), review: str = Form("")):
    return _booking_action(request, db, booking_id, booking_service.rate_booking, rating=rating, review=review)


# ---------------------------------------------------------------- کیف پول

@router.get("/me/wallet")
def wallet_page(request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    wallet = wallet_service.ensure_wallet(db, user)
    entries = wallet_service.wallet_entries(db, wallet.id)
    withdrawals = db.scalars(
        select(WithdrawalRequest).where(WithdrawalRequest.user_id == user.id).order_by(WithdrawalRequest.id.desc())
    )
    payments = payments_service.list_payments(db, user.id)
    return render(
        request, "wallet.html", db=db, wallet=wallet, entries=entries,
        withdrawals=list(withdrawals), payments=payments,
        has_sheba=bool(user.sheba), sheba_masked=user.sheba or "",
    )


@router.post("/ui/topup")
def ui_topup(request: Request, db: Session = Depends(get_db), amount: int = Form(...)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    try:
        payment, redirect_url = payments_service.start_topup(db, user, amount)
    except DomainError as exc:
        return _back("/me/wallet", exc)
    return RedirectResponse(redirect_url, status_code=303)


@router.get("/wallet/mock-pay")
def mock_pay_page(request: Request, db: Session = Depends(get_db), authority: str = ""):
    """درگاه آزمایشی — فقط وقتی PAYMENT_PROVIDER=mock است."""
    payment = db.scalars(select(Payment).where(Payment.authority == authority)).first()
    if payment is None:
        return _back("/me/wallet", DomainError("پرداخت پیدا نشد", 404))
    if settings.payment_provider != "mock":
        return _back("/me/wallet", DomainError("درگاه آزمایشی غیرفعال است"))
    purpose_labels = {
        "topup": "شارژ کیف پول",
        "booking": "پرداخت هزینه رزرو بازی",
        "package": "پرداخت خرید بسته جلسه‌ای",
    }
    return render(
        request, "mock_pay.html", db=db, payment=payment,
        purpose_label=purpose_labels.get(payment.purpose, "پرداخت"),
    )


def _payment_success_redirect(payment: Payment) -> RedirectResponse:
    """مقصد بازگشت پس از پرداخت موفق — بر اساس هدف پرداخت."""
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
    return RedirectResponse(f"/me/wallet?ok={quote('کیف پول شارژ شد')}&amount={payment.amount}", status_code=303)


@router.post("/wallet/mock-pay/decision")
def mock_pay_decision(request: Request, db: Session = Depends(get_db), authority: str = Form(...), result: str = Form(...)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    try:
        payment = payments_service.handle_callback(db, authority, "OK" if result == "success" else "NOK")
    except DomainError as exc:
        return _back("/me/wallet", exc)
    if payment.status == "paid":
        return _payment_success_redirect(payment)
    return _back("/me/wallet", DomainError("پرداخت ناموفق بود"))


@router.post("/ui/withdraw")
def ui_withdraw(request: Request, db: Session = Depends(get_db), amount: int = Form(...)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    try:
        wallet_service.request_withdrawal(db, user, amount)
    except DomainError as exc:
        return _back("/me/wallet", exc)
    return RedirectResponse(f"/me/wallet?ok={quote('درخواست برداشت ثبت شد و پس از تسویه ادمین انجام می‌شود')}", status_code=303)


# ---------------------------------------------------------------- زمان‌های آزاد

def availability_page(request: Request, db: Session):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    if partner is None:
        return render(request, "availability.html", db=db, partner=None, windows=[], days=[])
    windows = availability_service.list_windows(db, partner)
    return render(
        request, "availability.html", db=db, partner=partner, windows=windows,
        days=next_days(settings.max_days_ahead),
    )


@router.post("/ui/availability/add")
def ui_availability_add(
    request: Request,
    db: Session = Depends(get_db),
    date: str = Form(...),
    start_hour: int = Form(...),
    end_hour: int = Form(...),
):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    if partner is None:
        return _back("/me/profile", DomainError("ابتدا پروفایل پارتنر را کامل کنید"))
    d = parse_date_or_none(date)
    if d is None:
        return _back("/me/availability", DomainError("تاریخ نامعتبر است"))
    try:
        availability_service.add_window(db, partner, d, start_hour, end_hour)
    except DomainError as exc:
        return _back("/me/availability", exc)
    return RedirectResponse("/me/availability?ok=زمان آزاد ثبت شد", status_code=303)


@router.post("/ui/availability/{window_id}/delete")
def ui_availability_delete(window_id: int, request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    if partner is None:
        return _back("/me/availability", DomainError("پروفایل پارتنر یافت نشد"))
    try:
        availability_service.delete_window(db, partner, window_id)
    except DomainError as exc:
        return _back("/me/availability", exc)
    return RedirectResponse("/me/availability", status_code=303)


# ---------------------------------------------------------------- جستجوی همبازی (درخواست‌های بازی رایگان، تکی و دوبل)

def doubles_page(request: Request, db: Session, sport: str = "", match_type: str = ""):
    """«جستجوی همبازی» — همه درخواست‌های بازی رایگان + پارتنرهای هم‌بازی رایگان."""
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    sport = sport if sport in ("tennis", "beach_tennis", "paddle") else ""
    match_type = match_type if match_type in ("singles", "doubles") else ""
    matches = doubles_service.list_matches(db, sport=sport or None, match_type=match_type or None)
    items = []
    for m in matches:
        items.append({
            "m": m,
            "joined": doubles_service.is_joined(m, user),
            "is_creator": user is not None and m.creator_id == user.id,
            "joined_count": len(m.players),
            "capacity": 1 + m.players_needed,
        })

    # پارتنرهایی که هم‌بازی رایگان ارائه می‌دهند (خود کاربر حذف می‌شود)
    friendly_partners = [
        p for p in booking_service.search_partners(
            db, sport or None, None, None, play_type=match_type or None, friendly_only=True,
        )
        if user is None or p.user_id != user.id
    ]
    return render(
        request, "doubles.html", db=db, items=items, friendly_partners=friendly_partners,
        sport=sport, match_type=match_type,
        days=next_days(settings.max_days_ahead),
    )


@router.post("/ui/doubles/create")
def ui_doubles_create(
    request: Request,
    db: Session = Depends(get_db),
    sport: str = Form(...),
    date: str = Form(...),
    start_hour: int = Form(...),
    location: str = Form("یزد"),
    level: str = Form("intermediate"),
    players_needed: int = Form(1),
    note: str = Form(""),
    match_type: str = Form("doubles"),
):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    d = parse_date_or_none(date)
    if d is None:
        return _back("/doubles", DomainError("تاریخ نامعتبر است"))
    try:
        doubles_service.create_match(
            db, user, sport, d, start_hour, location, level, players_needed, note, match_type
        )
    except DomainError as exc:
        return _back("/doubles", exc)
    return RedirectResponse("/doubles?ok=درخواست بازی رایگان شما ثبت شد", status_code=303)


@router.post("/ui/doubles/{match_id}/join")
def ui_doubles_join(match_id: int, request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    try:
        doubles_service.join_match(db, user, match_id)
    except DomainError as exc:
        return _back("/doubles", exc)
    return RedirectResponse("/doubles?ok=به بازی پیوستید", status_code=303)


@router.post("/ui/doubles/{match_id}/leave")
def ui_doubles_leave(match_id: int, request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    try:
        doubles_service.leave_match(db, user, match_id)
    except DomainError as exc:
        return _back("/doubles", exc)
    return RedirectResponse("/doubles", status_code=303)


@router.post("/ui/doubles/{match_id}/cancel")
def ui_doubles_cancel(match_id: int, request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    try:
        doubles_service.cancel_match(db, user, match_id)
    except DomainError as exc:
        return _back("/doubles", exc)
    return RedirectResponse("/doubles?ok=درخواست بازی لغو شد", status_code=303)


# ---------------------------------------------------------------- پروفایل

def profile_page(request: Request, db: Session):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    return render(request, "profile.html", db=db, partner=partner)


@router.post("/ui/profile")
def ui_profile_save(
    request: Request,
    db: Session = Depends(get_db),
    full_name: str = Form(""),
    sport: str = Form(""),
    level: str = Form(""),
    years_experience: int = Form(0),
    hourly_price: int = Form(0),
    play_location: str = Form("یزد"),
    offers_friendly: bool = Form(False),
    play_type: str = Form(""),
    bio: str = Form(""),
    sheba: str = Form(""),
):
    from app.schemas import normalize_sheba
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    if full_name:
        user.full_name = full_name

    # شماره شبا برای واریز برداشت‌ها — اختیاری؛ اگر خالی باشد دست نمی‌خورد
    if sheba.strip():
        try:
            user.sheba = normalize_sheba(sheba)
        except DomainError as exc:
            return _back("/me/profile", exc)

    if sport:  # فقط اگر بخش پارتنر پر شود
        from app import money

        if not (money.PRICE_MIN <= hourly_price <= money.PRICE_MAX):
            return _back("/me/profile", DomainError(
                f"قیمت ساعتی باید بین {money.PRICE_MIN:,} و {money.PRICE_MAX:,} تومان باشد"))
        if sport not in ("tennis", "beach_tennis", "paddle"):
            return _back("/me/profile", DomainError("رشته نامعتبر است"))
        if level not in ("beginner", "intermediate", "advanced", "pro"):
            return _back("/me/profile", DomainError("سطح نامعتبر است"))
        # انتخاب نوع بازی اجباری است: تکی، دوبل یا هر دو — پیش‌فرض ندارد
        if play_type not in ("singles", "doubles", "both"):
            return _back("/me/profile", DomainError("نوع بازی را انتخاب کنید: تکی، دوبل یا هر دو"))
        partner = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
        if partner is None:
            partner = PartnerProfile(user_id=user.id)
            db.add(partner)
        partner.sport = sport
        partner.level = level
        partner.years_experience = years_experience
        partner.hourly_price = hourly_price
        partner.play_location = play_location or "یزد"
        partner.offers_friendly = offers_friendly
        partner.play_type = play_type
        partner.bio = bio
    return RedirectResponse("/me/profile?ok=پروفایل ذخیره شد", status_code=303)


# ---------------------------------------------------------------- بسته‌ها و حسابداری

def packages_page(request: Request, db: Session):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    pkgs = packages_service.list_packages(db, user.id)
    return render(request, "packages.html", db=db, packages=pkgs)


@router.post("/ui/packages/buy")
def ui_buy_package(request: Request, db: Session = Depends(get_db), partner_id: int = Form(...)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    partner = db.get(PartnerProfile, partner_id)
    if partner is None:
        return _back("/partners", DomainError("پارتنر پیدا نشد", 404))

    # اگر کیف پول کافی نیست، درگاه برای کسری مبلغ بسته باز می‌شود
    wallet = wallet_service.ensure_wallet(db, user)
    needed = payments_service.package_amount_needed(partner)
    if wallet.balance < needed:
        try:
            _payment, redirect_url = payments_service.start_package_payment(db, user, partner)
        except DomainError as exc:
            return _back(f"/partners/{partner_id}", exc)
        return RedirectResponse(redirect_url, status_code=303)

    try:
        pkg = packages_service.purchase_package(db, user, partner)
    except DomainError as exc:
        return _back(f"/partners/{partner_id}", exc)
    return RedirectResponse(
        f"/me/packages?ok={quote(f'بسته {pkg.sessions_total} جلسه‌ای خریداری شد')}", status_code=303
    )


def accounting_page(request: Request, db: Session):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    data = accounting_service.partner_accounting(db, user)
    return render(request, "accounting.html", db=db, data=data)


# ---------------------------------------------------------------- ادمین

@router.get("/admin")
def admin_page(request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None:
        return _login_redirect(request)
    if user.role != "admin":
        return _back("/", DomainError("این بخش فقط برای مدیران است", 403))
    maintenance.run_maintenance_safe(db)
    from app.models import DoubleMatch

    open_doubles = db.scalar(
        select(func.count()).select_from(DoubleMatch).where(DoubleMatch.status == "open")
    ) or 0
    summary = {
        "users": db.query(User).count(),
        "partners": db.query(PartnerProfile).count(),
        "bookings": db.query(Booking).count(),
        "doubles": int(open_doubles),
    }
    withdrawals = db.scalars(
        select(WithdrawalRequest).order_by(WithdrawalRequest.id.desc()).limit(50)
    )
    sms = db.scalars(select(SmsLog).order_by(SmsLog.id.desc()).limit(30))
    statuses = dict(db.execute(select(Booking.status, func.count(Booking.id)).group_by(Booking.status)).all())
    totals = wallet_service.system_totals(db)
    return render(
        request, "admin.html", db=db, summary=summary, totals=totals,
        withdrawals=list(withdrawals), sms=list(sms), statuses=statuses,
    )


@router.post("/ui/admin/withdrawals/{wid}/settle")
def ui_settle_withdrawal(wid: int, request: Request, db: Session = Depends(get_db), note: str = Form("")):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None or user.role != "admin":
        return _login_redirect(request)
    wr = db.get(WithdrawalRequest, wid)
    if wr is None:
        return _back("/admin", DomainError("درخواست پیدا نشد", 404))
    try:
        wallet_service.settle_withdrawal(db, wr, note)
    except DomainError as exc:
        return _back("/admin", exc)
    return RedirectResponse("/admin?ok=تسویه انجام شد", status_code=303)


@router.post("/ui/admin/withdrawals/{wid}/reject")
def ui_reject_withdrawal(wid: int, request: Request, db: Session = Depends(get_db), note: str = Form("")):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None or user.role != "admin":
        return _login_redirect(request)
    wr = db.get(WithdrawalRequest, wid)
    if wr is None:
        return _back("/admin", DomainError("درخواست پیدا نشد", 404))
    wallet_service.reject_withdrawal(db, wr, note)
    return RedirectResponse("/admin", status_code=303)


@router.post("/ui/admin/maintenance")
def ui_maintenance(request: Request, db: Session = Depends(get_db)):
    from app.ui import get_optional_user

    user = get_optional_user(request, db)
    if user is None or user.role != "admin":
        return _login_redirect(request)
    result = maintenance.run_maintenance(db)
    msg = quote(
        f"انقضا: {result['expired']} — یادآوری: {result['reminders_sent']} — "
        f"پایان خودکار: {result['auto_completed']}"
    )
    return RedirectResponse(f"/admin?ok={msg}", status_code=303)
