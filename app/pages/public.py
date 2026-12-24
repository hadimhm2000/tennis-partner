"""صفحه اول، ورود، قوانین، اعلان‌ها و فایل‌های نصب روی گوشی."""
from fastapi import Form, Request
from fastapi.responses import FileResponse, JSONResponse

from app.api.deps import client_ip
from app.config import get_settings
from app.db import DbSession, Session
from app.models import User, utcnow
from app.pages.common import (
    CurrentUser,
    OptionalUser,
    field_errors,
    my_partner,
    page_router,
    read_text,
)
from app.security import create_access_token, normalize_mobile
from app.services import booking as booking_service
from app.services import doubles as doubles_service
from app.services import maintenance
from app.services import notifications as notifications_service
from app.services import otp as otp_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.ui import ROOT, redirect, render, safe_path

router = page_router()
settings = get_settings()


@router.get("/")
def index(request: Request, db: Session = DbSession, user: User | None = OptionalUser):
    if user is None:
        matches = doubles_service.list_matches(db)[:3]
        return render(request, "index.html", db=db, matches=matches)

    maintenance.run_maintenance_safe(db)
    partner = my_partner(db, user)
    requests = []
    if partner:
        requests = [b for b in booking_service.list_bookings(db, user, "partner", "upcoming") if b.status == "pending"]
    joinable = [
        m for m in doubles_service.list_matches(db)
        if m.status == "open" and not doubles_service.is_joined(m, user)
    ]
    mine = [m for m in doubles_service.list_matches(db) if doubles_service.is_joined(m, user)]
    if partner:  # بازی‌های هم‌رشته با کاربر جلوتر می‌آیند
        joinable.sort(key=lambda m: m.sport != partner.sport)
    unrated = [
        b for b in booking_service.list_bookings(db, user, "requester", "past")
        if b.status == "done" and b.rating is None
    ][:1]
    return render(
        request, "home.html", db=db, user=user, partner=partner,
        next_booking=booking_service.next_booking(db, user), requests=requests[:3],
        requests_count=len(requests), joinable=joinable[:3], mine=mine[:2], unrated=unrated,
        wallet=wallet_service.ensure_wallet(db, user),
    )


# ---------------------------------------------------------------- ورود

def _login_page(request: Request, step: int, mobile: str = "", next_: str = "/", status: int = 200, **ctx):
    return render(
        request, "login.html", step=step, mobile=mobile, next=safe_path(next_), status_code=status,
        cooldown=settings.otp_request_cooldown_seconds, **ctx,
    )


@router.get("/login")
def login_page(request: Request, user: User | None = OptionalUser, next: str = "/"):
    if user is not None:
        return redirect(safe_path(next))
    return _login_page(request, 1, next_=next)


@router.post("/login/step1")
def login_step1(request: Request, db: Session = DbSession, mobile: str = Form(""), next: str = Form("/")):
    try:
        mobile = normalize_mobile(mobile)
        result = otp_service.request_otp(db, mobile, ip=client_ip(request))
    except DomainError as exc:
        db.rollback()
        return _login_page(request, 1, mobile, next, exc.status_code, errors=field_errors(exc, "mobile"))
    return _login_page(request, 2, mobile, next, dev_code=result.get("dev_code", ""))


@router.post("/login/step2")
def login_step2(
    request: Request, db: Session = DbSession, mobile: str = Form(""), code: str = Form(""), next: str = Form("/")
):
    try:
        user = otp_service.verify_otp(db, mobile, code)
    except DomainError as exc:
        db.rollback()
        return _login_page(request, 2, mobile, next, exc.status_code, errors=field_errors(exc, "code"))
    target = safe_path(next)
    if not user.accepted_rules_at:
        from urllib.parse import quote

        target = f"/rules?next={quote(target)}"
    response = redirect(target)
    # Lax و نه Strict: با Strict، کاربری که از درگاه بانک برمی‌گردد خارج‌شده دیده می‌شود.
    # فرم‌های POST از سایت‌های دیگر همچنان بدون کوکی می‌رسند.
    response.set_cookie(
        "token", create_access_token(user.id, user.role), httponly=True, samesite="lax",
        max_age=settings.jwt_expire_days * 24 * 3600, secure=settings.is_production,
    )
    return response


@router.post("/logout")
def logout():
    response = redirect("/", ok="از حساب خارج شدید.")
    response.delete_cookie("token")
    return response


# ---------------------------------------------------------------- قوانین

@router.get("/rules")
def rules_page(request: Request, db: Session = DbSession, user: User | None = OptionalUser, next: str = "/"):
    return render(request, "rules.html", db=db, user=user, next=safe_path(next))


@router.post("/rules/accept")
def rules_accept(
    request: Request, db: Session = DbSession, user: User = CurrentUser,
    next: str = Form("/"), full_name: str = Form(""),
):
    try:
        if not user.full_name:
            user.full_name = read_text(full_name, "full_name", "نام", 120, required=True)
    except DomainError as exc:
        return render(
            request, "rules.html", db=db, user=user, next=safe_path(next), status_code=422,
            errors=field_errors(exc, "full_name"), form={"full_name": full_name},
        )
    user.accepted_rules_at = utcnow()
    return redirect(safe_path(next))


# ---------------------------------------------------------------- اعلان‌ها

@router.get("/notifications")
def notifications_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    items = notifications_service.recent_notifications(db, user.id)
    return render(request, "notifications.html", db=db, user=user, items=items)


@router.post("/notifications/read-all")
def notifications_read_all(db: Session = DbSession, user: User = CurrentUser):
    notifications_service.mark_all_read(db, user.id)
    return redirect("/notifications")


@router.get("/notifications/unread-count")
def notifications_unread_count(db: Session = DbSession, user: User | None = OptionalUser):
    return {"count": notifications_service.unread_count(db, user.id) if user else 0}


@router.post("/notifications/{notification_id}/open")
def notification_open(notification_id: int, db: Session = DbSession, user: User = CurrentUser):
    return redirect(safe_path(notifications_service.open_notification(db, user.id, notification_id), "/notifications"))


# ---------------------------------------------------------------- نصب روی گوشی (PWA)

@router.get("/manifest.webmanifest")
def manifest():
    return JSONResponse(
        {
            "name": settings.app_name,
            "short_name": settings.app_name,
            "description": "پیدا کردن هم‌بازی و رزرو پارتنر تنیس، تنیس ساحلی و پدل",
            "lang": "fa", "dir": "rtl", "start_url": "/", "display": "standalone",
            "background_color": "#f3f6ec", "theme_color": "#17382a",
            "icons": [
                {"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            ],
            "shortcuts": [
                {"name": "رزروهای من", "url": "/bookings"},
                {"name": "پیدا کردن هم‌بازی", "url": "/doubles"},
            ],
        },
        media_type="application/manifest+json",
    )


@router.get("/sw.js")
def service_worker():
    # باید از ریشه سرو شود تا کل سایت را پوشش دهد
    return FileResponse(ROOT / "static" / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/offline")
def offline(request: Request):
    return render(request, "error.html", code="", title="اینترنت قطع است",
                  message="وقتی دوباره وصل شدید، صفحه را تازه کنید.")
