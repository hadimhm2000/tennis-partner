"""حساب من — کیف پول، پروفایل، زمان‌های آزاد، بسته‌ها و درآمد پارتنر."""
from fastapi import Form, Request
from sqlalchemy import select

from app import money
from app.config import get_settings
from app.db import DbSession, Session
from app.models import PartnerProfile, Payment, User, WithdrawalRequest
from app.pages.common import (
    CurrentUser,
    FormError,
    field_errors,
    html_router,
    my_partner,
    page_router,
    payment_result_redirect,
    read_choice,
    read_int,
    read_text,
)
from app.schemas import normalize_sheba
from app.services import accounting as accounting_service
from app.services import availability as availability_service
from app.services import packages as packages_service
from app.services import payments as payments_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.ui import redirect, render
from app.utils.format import FA_LEVEL, FA_SPORT, fa_digits
from app.utils.tz import next_days, parse_date_or_none

router = page_router()
html = html_router()
settings = get_settings()


@router.get("/me")
def me_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return render(
        request, "me.html", db=db, user=user, partner=my_partner(db, user),
        wallet=wallet_service.ensure_wallet(db, user),
    )


# ---------------------------------------------------------------- کیف پول

def _wallet_page(request, db, user, form=None, errors=None, status=200):
    wallet = wallet_service.ensure_wallet(db, user)
    withdrawals = db.scalars(
        select(WithdrawalRequest).where(WithdrawalRequest.user_id == user.id)
        .order_by(WithdrawalRequest.id.desc()).limit(20)
    )
    return render(
        request, "wallet.html", db=db, user=user, wallet=wallet, withdrawals=list(withdrawals),
        entries=wallet_service.wallet_entries(db, wallet.id), payments=payments_service.list_payments(db, user.id)[:10],
        min_topup=settings.min_topup, min_withdraw=settings.min_withdraw,
        form=form or {}, errors=errors or {}, status_code=status,
    )


@router.get("/me/wallet")
def wallet_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _wallet_page(request, db, user)


@router.post("/ui/topup")
def topup(request: Request, db: Session = DbSession, user: User = CurrentUser, amount: str = Form("")):
    try:
        value = read_int(amount, "topup", "مبلغ شارژ", settings.min_topup, 100_000_000)
        _, url = payments_service.start_topup(db, user, value)
    except DomainError as exc:
        db.rollback()
        return _wallet_page(request, db, user, {"topup": amount}, field_errors(exc, "topup"), 422)
    return redirect(url)


@router.post("/ui/withdraw")
def withdraw(request: Request, db: Session = DbSession, user: User = CurrentUser, amount: str = Form("")):
    try:
        value = read_int(amount, "withdraw", "مبلغ برداشت", settings.min_withdraw)
        wallet_service.request_withdrawal(db, user, value)
    except DomainError as exc:
        db.rollback()
        return _wallet_page(request, db, user, {"withdraw": amount}, field_errors(exc, "withdraw"), 422)
    return redirect("/me/wallet", ok="درخواست برداشت ثبت شد. مبلغ از موجودی کنار گذاشته شد و پس از تأیید مدیر به شبای شما واریز می‌شود.")


# ---------------------------------------------------------------- درگاه آزمایشی (فقط توسعه)

@router.get("/wallet/mock-pay")
def mock_pay_page(request: Request, db: Session = DbSession, authority: str = ""):
    if settings.payment_provider != "mock":
        raise DomainError("درگاه آزمایشی غیرفعال است", 404)
    payment = db.scalars(select(Payment).where(Payment.authority == authority)).first()
    if payment is None:
        raise DomainError("این پرداخت پیدا نشد", 404)
    labels = {"topup": "شارژ کیف پول", "booking": "رزرو بازی", "package": "بسته جلسه‌ای"}
    return render(request, "mock_pay.html", payment=payment, purpose=labels[payment.purpose])


@router.post("/wallet/mock-pay/decision")
def mock_pay_decision(db: Session = DbSession, user: User = CurrentUser,
                      authority: str = Form(...), result: str = Form(...)):
    if settings.payment_provider != "mock":
        raise DomainError("درگاه آزمایشی غیرفعال است", 404)
    payment = payments_service.handle_callback(db, authority, "OK" if result == "success" else "NOK")
    return payment_result_redirect(payment)


# ---------------------------------------------------------------- پروفایل

def _profile_page(request, db, user, form=None, errors=None, status=200):
    return render(
        request, "profile.html", db=db, user=user, partner=my_partner(db, user),
        form=form or {}, errors=errors or {}, status_code=status,
        price_min=money.PRICE_MIN, price_max=money.PRICE_MAX,
    )


@html.get("/me/profile")
def profile_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _profile_page(request, db, user)


@router.post("/ui/profile")
def profile_save(
    request: Request, db: Session = DbSession, user: User = CurrentUser,
    full_name: str = Form(""), sheba: str = Form(""), is_partner: bool = Form(False),
    sport: str = Form(""), level: str = Form(""), years_experience: str = Form("0"), hourly_price: str = Form(""),
    play_location: str = Form(""), offers_friendly: bool = Form(False), play_type: str = Form(""), bio: str = Form(""),
):
    form = {
        "full_name": full_name, "sheba": sheba, "is_partner": is_partner, "sport": sport, "level": level,
        "years_experience": years_experience, "hourly_price": hourly_price, "play_location": play_location,
        "offers_friendly": offers_friendly, "play_type": play_type, "bio": bio, "_sent": True,
    }
    try:
        user.full_name = read_text(full_name, "full_name", "نام", 120, required=True)
        if sheba.strip():
            try:
                user.sheba = normalize_sheba(sheba)
            except DomainError as exc:
                raise FormError("sheba", exc.message)
        if is_partner:
            values = {
                "sport": read_choice(sport, "sport", FA_SPORT, "رشته را انتخاب کنید"),
                "level": read_choice(level, "level", FA_LEVEL, "سطح را انتخاب کنید"),
                "play_type": read_choice(play_type, "play_type", ("singles", "doubles", "both"),
                                         "مشخص کنید تکی بازی می‌کنید، دوبل یا هر دو"),
                "years_experience": read_int(years_experience or "0", "years_experience", "سال‌های سابقه", 0, 60),
                "hourly_price": read_int(hourly_price, "hourly_price", "قیمت هر ساعت", money.PRICE_MIN, money.PRICE_MAX),
                "play_location": read_text(play_location, "play_location", "محل بازی", 120, required=True),
                "bio": read_text(bio, "bio", "متن معرفی", 2000),
                "offers_friendly": offers_friendly,
            }
            partner = my_partner(db, user)
            if partner is None:
                db.add(PartnerProfile(user_id=user.id, **values))
            else:
                for key, value in values.items():
                    setattr(partner, key, value)
    except DomainError as exc:
        db.rollback()
        return _profile_page(request, db, user, form, field_errors(exc, "full_name"), 422)
    return redirect("/me/profile", ok="پروفایل ذخیره شد.")


# ---------------------------------------------------------------- زمان‌های آزاد

def _availability_page(request, db, user, form=None, errors=None, status=200):
    partner = my_partner(db, user)
    by_day: dict = {}
    for w in availability_service.list_windows(db, partner) if partner else []:
        by_day.setdefault(w.date, []).append(w)
    return render(
        request, "availability.html", db=db, user=user, partner=partner, by_day=by_day,
        days=next_days(settings.max_days_ahead), form=form or {}, errors=errors or {}, status_code=status,
    )


@html.get("/me/availability")
def availability_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _availability_page(request, db, user)


@router.post("/ui/availability/add")
def availability_add(
    request: Request, db: Session = DbSession, user: User = CurrentUser,
    date: list[str] = Form([]), start_hour: str = Form(""), end_hour: str = Form(""),
):
    partner = my_partner(db, user)
    if partner is None:
        raise DomainError("ابتدا پروفایل پارتنر را کامل کنید")
    try:
        start = read_int(start_hour, "end_hour", "ساعت شروع", 0, 23)
        end = read_int(end_hour, "end_hour", "ساعت پایان", 1, 24)
        if end <= start:
            raise FormError("end_hour", "ساعت پایان باید بعد از ساعت شروع باشد")
        days = [d for d in map(parse_date_or_none, date) if d]
        if not days:
            raise FormError("date", "دست‌کم یک روز را انتخاب کنید")
        added, skipped = availability_service.add_windows(db, partner, days, start, end)
    except DomainError as exc:
        db.rollback()
        return _availability_page(
            request, db, user, {"date": date, "start_hour": start_hour, "end_hour": end_hour},
            field_errors(exc, "date"), 422,
        )
    note = f" {fa_digits(skipped)} روز رد شد، چون در همان ساعت‌ها زمان ثبت‌شده داشت." if skipped else ""
    return redirect("/me/availability", ok=f"زمان آزاد برای {fa_digits(added)} روز ثبت شد.{note}")


@router.post("/ui/availability/{window_id}/delete")
def availability_delete(window_id: int, db: Session = DbSession, user: User = CurrentUser):
    partner = my_partner(db, user)
    if partner is None:
        raise DomainError("پروفایل پارتنر پیدا نشد", 404)
    availability_service.delete_window(db, partner, window_id)
    return redirect("/me/availability", ok="زمان آزاد حذف شد.")


# ---------------------------------------------------------------- بسته‌ها و درآمد

@html.get("/me/packages")
def packages_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return render(request, "packages.html", db=db, user=user, packages=packages_service.list_packages(db, user.id))


@html.get("/me/accounting")
def accounting_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return render(request, "accounting.html", db=db, user=user, data=accounting_service.partner_accounting(db, user))
