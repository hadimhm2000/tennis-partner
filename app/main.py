"""نقطه ورود برنامه — FastAPI + روترها + مدیریت خطا (بخش ۵ سند).

اجرا (توسعه):  uvicorn app.main:app --reload
اجرا (تولید):  gunicorn app.main:app -w 4 -k uvicorn.workers.UvicornWorker
"""
import logging
import mimetypes
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app import pages
from app.api import admin, auth, bookings, doubles, me, packages as packages_api, partners, wallet
from app.config import get_settings
from app.services.errors import DomainError
from app.ui import back_path, redirect, render, wants_html

logger = logging.getLogger(__name__)
settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    description=(
        "بازارچه رزرو پارتنر تمرینی تنیس، تنیس ساحلی و پدل. "
        "همه مبلغ‌ها عدد صحیح تومان؛ همه تغییرات مالی داخل یک تراکنش."
    ),
    version="2.0.0",
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)


# ---------------------------------------------------------------- خطاها
# خطا هیچ‌وقت JSON خام به کاربر مرورگر نشان نمی‌دهد: فرم به صفحه خودش برمی‌گردد و
# بازدید مستقیم صفحه خطای فارسی می‌گیرد. تراکنش پیش از رسیدن به اینجا rollback شده است.

def _error_page(request: Request, status: int, title: str, message: str):
    return render(request, "error.html", status_code=status, code=status, title=title, message=message)


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError):
    if not wants_html(request):
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)
    if exc.status_code == 401:
        target = back_path(request) if request.method == "POST" else request.url.path
        if request.method == "GET" and request.url.query:
            target += f"?{request.url.query}"
        return redirect(f"/login?next={quote(target)}", warn="برای ادامه وارد شوید.")
    if request.method == "POST":
        return redirect(back_path(request), err=exc.message)
    title = {403: "اجازه دیدن این صفحه را ندارید", 404: "پیدا نشد"}.get(exc.status_code, "این کار انجام نشد")
    return _error_page(request, exc.status_code, title, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    if not wants_html(request):
        return await request_validation_exception_handler(request, exc)
    if request.method == "POST":
        return redirect(back_path(request), err="بعضی از اطلاعات فرم کامل یا درست نیست. دوباره بررسی و ارسال کنید.")
    return _error_page(request, 404, "این صفحه پیدا نشد", "نشانی کامل نیست یا عوض شده است.")


@app.exception_handler(HTTPException)
async def http_error_handler(request: Request, exc: HTTPException):
    if not wants_html(request):
        return await http_exception_handler(request, exc)
    if exc.status_code == 404:
        return _error_page(request, 404, "این صفحه پیدا نشد", "نشانی عوض شده یا صفحه دیگر وجود ندارد.")
    return _error_page(request, exc.status_code, "این کار انجام نشد", "دوباره تلاش کنید.")


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception):
    logger.exception("unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    if not wants_html(request):
        return JSONResponse({"detail": "خطای داخلی سرور"}, status_code=500)
    return _error_page(request, 500, "مشکلی پیش آمد", "تغییری ذخیره نشد. چند لحظه دیگر دوباره تلاش کنید.")


# ---------------------------------------------------------------- مسیرها
# صفحه‌ها اول: مسیرهای مشترک (مثل /partners) فقط برای Accept: text/html از اینجا پاسخ می‌گیرند
for page_router in pages.routers:
    app.include_router(page_router)

for api_router in (auth, me, partners, bookings, wallet, packages_api, admin, doubles):
    app.include_router(api_router.router)

# ویندوز نوع فایل را از رجیستری می‌خواند و گاهی .js را text/plain می‌داند؛ با nosniff اسکریپت اجرا نمی‌شود
for _ext, _type in {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}.items():
    mimetypes.add_type(_type, _ext)
app.mount("/static", StaticFiles(directory=str(Path(__file__).resolve().parent.parent / "static")), name="static")


# ---------------------------------------------------------------- میان‌افزارها

# مسیرهایی که پیش از تعیین رمز و پذیرش قوانین هم باز می‌مانند
_ONBOARDING_EXEMPT = (
    "/rules", "/password", "/login", "/logout", "/static", "/health", "/docs", "/openapi.json", "/offline",
    "/notifications/unread-count", "/wallet/mock-pay", "/wallet/callback", "/favicon.ico", "/manifest", "/sw.js",
)


def _next_step(token: str, target: str) -> str:
    """قدم ناتمام کاربر (رمز یا قوانین)؛ اگر همه چیز کامل باشد خود target."""
    from app.db import SessionLocal
    from app.models import User
    from app.pages.common import onboarding
    from app.security import decode_access_token

    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])
    except (DomainError, KeyError, ValueError):
        return target  # توکن نامعتبر → خود صفحه به ورود هدایت می‌کند
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None or not user.is_active or payload.get("ver", 0) != user.session_version:
            return target
        return onboarding(user, target)


@app.middleware("http")
async def onboarding_middleware(request: Request, call_next):
    """تعیین رمز و سپس قوانین، همان لحظه بعد از ورود و فقط یک بار (خواسته صریح کارفرما).

    درخواست‌های API/JSON دست‌نخورده می‌مانند.
    """
    path = request.url.path
    token = request.cookies.get("token")
    if request.method == "GET" and token and wants_html(request) and not path.startswith(_ONBOARDING_EXEMPT):
        target = path + (f"?{request.url.query}" if request.url.query else "")
        step = await run_in_threadpool(_next_step, token, target)
        if step != target:
            return RedirectResponse(step, status_code=303)
    return await call_next(request)


# همه اسکریپت و استایل از خود سایت می‌آید. form-action باید درگاه را هم بپذیرد،
# چون ارسال فرم شارژ به آنجا ریدایرکت می‌شود.
_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; "
    "form-action 'self' https://*.zarinpal.com"
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.url.path != "/docs":  # صفحه docs فقط در توسعه است و از CDN بارگذاری می‌شود
        response.headers.setdefault("Content-Security-Policy", _CSP)
    if request.url.path.startswith("/static/") and "v" in request.query_params:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif "text/html" in response.headers.get("content-type", ""):
        response.headers.setdefault("Cache-Control", "no-store" if request.cookies.get("token") else "no-cache")
    return response


@app.get("/health", tags=["ops"], summary="بررسی سلامت")
def health():
    return {"status": "ok", "app": settings.app_name}
