"""حساب من — کیف پول، پروفایل، زمان‌های آزاد، بسته‌ها و درآمد پارتنر."""
from fastapi import Form, Request
from sqlalchemy import select

from app.config import get_settings
from app.db import DbSession, Session
from app.models import Credential, PartnerProfile, Payment, User, WithdrawalRequest
from app.pages.common import (
    CurrentUser,
    FormData,
    FormError,
    field_errors,
    html_router,
    my_partner,
    page_router,
    payment_result_redirect,
    read_choice,
    read_int,
    read_price,
    read_text,
)
from app.schemas import normalize_sheba
from app.services import accounting as accounting_service
from app.services import availability as availability_service
from app.services import packages as packages_service
from app.services import partners as partners_service
from app.services import payments as payments_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.ui import redirect, render
from app.utils.format import FA_CREDENTIAL, FA_LEVEL, FA_SPORT, fa_digits
from app.utils.tz import next_days, parse_date_or_none, tehran_now, to_jalali

router = page_router()
html = html_router()
settings = get_settings()


@router.get("/me")
def me_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return render(
        request, "me.html", db=db, user=user, partner=my_partner(db, user),
        wallet=wallet_service.ensure_wallet(db, user), coach=user.coach_profile,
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
    labels = {"topup": "شارژ کیف پول", "booking": "رزرو بازی", "package": "بسته جلسه‌ای", "subscription": "اشتراک مربی"}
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
    partner = my_partner(db, user)
    if form is None:  # فرم از داده ذخیره‌شده پر می‌شود تا قالب فقط یک شکل داده ببیند
        offers = partner.sports if partner else []
        prices = {o.hourly_price for o in offers}
        form = {
            "full_name": user.full_name, "sheba": user.sheba or "", "is_partner": bool(partner and partner.is_listed),
            "sports": [o.sport for o in offers], "same_price": len(prices) < 2,
            "price_all": next(iter(prices)) if len(prices) == 1 else "",
            "years_experience": partner.years_experience if partner else "", "bio": partner.bio if partner else "",
            "play_location": partner.play_location if partner else "یزد",
            "play_type": partner.play_type if partner else "both",
            "offers_friendly": bool(partner and partner.offers_friendly),
        }
        for o in offers:
            form[f"price_{o.sport}"], form[f"level_{o.sport}"] = o.hourly_price, o.level
    return render(
        request, "profile.html", db=db, user=user, partner=partner, form=form, errors=errors or {}, status_code=status,
        credentials=user.credentials,
    )


@html.get("/me/profile")
def profile_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _profile_page(request, db, user)


def _read_sports(form) -> dict[str, tuple[str, int]]:
    """رشته‌های انتخاب‌شده با سطح و قیمت؛ یا یک قیمت برای همه، یا قیمت جدا برای هر رشته."""
    chosen = [s for s in FA_SPORT if s in form.getlist("sports")]
    if not chosen:
        raise FormError("sports", "دست‌کم یک رشته را انتخاب کنید")
    same = form.get("same_price") == "true"
    shared = read_price(form.get("price_all", ""), "price_all", "قیمت هر ساعت") if same else 0
    wanted = {}
    for sport in chosen:
        level = read_choice(form.get(f"level_{sport}", ""), f"level_{sport}", FA_LEVEL, f"سطح خود در {FA_SPORT[sport]} را انتخاب کنید")
        price = shared or read_price(form.get(f"price_{sport}", ""), f"price_{sport}", f"قیمت {FA_SPORT[sport]}")
        wanted[sport] = (level, price)
    return wanted


@router.post("/ui/profile")
def profile_save(request: Request, db: Session = DbSession, user: User = CurrentUser, data=FormData):
    is_partner = data.get("is_partner") == "true"
    form = {k: v for k, v in data.items()}
    form.update(
        sports=data.getlist("sports"), is_partner=is_partner, same_price=data.get("same_price") == "true",
        offers_friendly=data.get("offers_friendly") == "true",
    )
    get = lambda key: data.get(key, "")  # noqa: E731
    try:
        user.full_name = read_text(get("full_name"), "full_name", "نام", 120, required=True)
        if get("sheba").strip():
            try:
                user.sheba = normalize_sheba(get("sheba"))
            except DomainError as exc:
                raise FormError("sheba", exc.message)
        partner = my_partner(db, user)
        if is_partner:
            sports = _read_sports(data)
            values = {
                "play_type": read_choice(get("play_type"), "play_type", ("singles", "doubles", "both"),
                                         "مشخص کنید تکی بازی می‌کنید، دوبل یا هر دو"),
                "years_experience": read_int(get("years_experience") or "0", "years_experience", "سال‌های سابقه", 0, 60),
                "play_location": read_text(get("play_location"), "play_location", "محل بازی", 120, required=True),
                "bio": read_text(get("bio"), "bio", "متن معرفی", 2000),
                "offers_friendly": form["offers_friendly"], "is_listed": True,
            }
            if partner is None:
                partner = PartnerProfile(user_id=user.id)
                db.add(partner)
            for key, value in values.items():
                setattr(partner, key, value)
            partners_service.set_sports(db, partner, sports)
        elif partner is not None:
            partner.is_listed = False  # رزروهای قبلی سر جایشان می‌مانند؛ فقط رزرو تازه بسته می‌شود
    except DomainError as exc:
        db.rollback()
        return _profile_page(request, db, user, form, field_errors(exc, "sports" if is_partner else "full_name"), 422)
    return redirect("/me/profile", ok="پروفایل ذخیره شد.")


# ---------------------------------------------------------------- افتخارات و مدارک

def _credentials_page(request, db, user, form=None, errors=None, status=200):
    return render(
        request, "credentials.html", db=db, user=user, items=user.credentials, this_year=to_jalali(tehran_now()).year,
        form=form or {}, errors=errors or {}, status_code=status,
    )


@router.get("/me/credentials")
def credentials_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _credentials_page(request, db, user)


@router.post("/ui/credentials")
def credential_add(
    request: Request, db: Session = DbSession, user: User = CurrentUser,
    kind: str = Form(""), title: str = Form(""), issuer: str = Form(""), year: str = Form(""),
):
    try:
        if len(user.credentials) >= 30:
            raise FormError("title", "بیشتر از ۳۰ مورد نمی‌شود ثبت کرد؛ موردهای کم‌اهمیت‌تر را حذف کنید")
        row = Credential(
            user_id=user.id, kind=read_choice(kind, "kind", FA_CREDENTIAL, "نوع را انتخاب کنید"),
            title=read_text(title, "title", "عنوان", 120, required=True),
            issuer=read_text(issuer, "issuer", "برگزارکننده یا صادرکننده", 120),
            year=read_int(year, "year", "سال", 1300, to_jalali(tehran_now()).year) if year.strip() else None,
        )
        db.add(row)
    except DomainError as exc:
        db.rollback()
        form = {"kind": kind, "title": title, "issuer": issuer, "year": year}
        return _credentials_page(request, db, user, form, field_errors(exc, "title"), 422)
    return redirect("/me/credentials", ok="ثبت شد و در صفحه عمومی شما دیده می‌شود.")


@router.post("/ui/credentials/{credential_id}/delete")
def credential_delete(credential_id: int, db: Session = DbSession, user: User = CurrentUser):
    row = db.get(Credential, credential_id)
    if row is None or row.user_id != user.id:
        raise DomainError("این مورد پیدا نشد", 404)
    db.delete(row)
    return redirect("/me/credentials", ok="حذف شد.")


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
