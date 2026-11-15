"""نقطه ورود برنامه — FastAPI + روترها + مدیریت خطای دامنه (بخش ۵ سند).

اجرا (توسعه):  uvicorn app.main:app --reload
اجرا (تولید):  gunicorn app.main:app -w 4 -k uvicorn.workers.UvicornWorker
"""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api import admin, auth, bookings, doubles, me, packages as packages_api, pages, partners, wallet
from app.config import get_settings
from app.services.errors import DomainError

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    description=(
        "بازارچه رزرو پارتنر تمرینی تنیس و تنیس ساحلی — نسخه واقعی بر اساس سند پلن. "
        "همه مبلغ‌ها عدد صحیح تومان؛ همه تغییرات مالی داخل یک تراکنش."
    ),
    version="1.0.0",
    docs_url="/docs",
)


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError):
    """خطاهای قواعد کسب‌وکار: JSON برای کلاینت API، ریدایرکت مناسب برای مرورگر."""
    from urllib.parse import quote

    from app.ui import wants_html

    if wants_html(request):
        if exc.status_code == 401:
            return RedirectResponse(
                f"/login?err={quote(exc.message)}&next={quote(request.url.path)}",
                status_code=303,
            )
        return RedirectResponse(f"/?err={quote(exc.message)}", status_code=303)
    return JSONResponse({"detail": exc.message}, status_code=exc.status_code)


# روترهای JSON (بخش ۵)
app.include_router(auth.router)
app.include_router(me.router)
app.include_router(partners.router)
app.include_router(bookings.router)
app.include_router(wallet.router)
app.include_router(packages_api.router)
app.include_router(admin.router)
app.include_router(doubles.router)

# صفحات مرورگری
app.include_router(pages.router)

app.mount("/static", StaticFiles(directory=str(Path(__file__).resolve().parent.parent / "static")), name="static")

# مسیرهایی که نباید به قوانین ریدایرکت شوند
_RULES_EXEMPT = (
    "/rules", "/login", "/logout", "/static", "/health", "/docs", "/openapi.json",
    "/notifications/unread-count", "/wallet/mock-pay", "/wallet/callback", "/favicon.ico",
)


@app.middleware("http")
async def rules_gate_middleware(request: Request, call_next):
    """قوانین، همان لحظه بعد از ورود (یک‌بار) نشان داده می‌شود.

    اگر کاربرِ واردشده هنوز قوانین را نپذیرفته باشد، صفحات مرورگری به /rules
    هدایت می‌شوند؛ پس از پذیرش دیگر هیچ‌وقت پرسیده نمی‌شود (خواسته صریح کارفرما).
    درخواست‌های API/JSON دست‌نخورده می‌مانند.
    """
    path = request.url.path
    if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        token = request.cookies.get("token")
        if token and not path.startswith(_RULES_EXEMPT):
            from urllib.parse import quote

            from app.db import SessionLocal
            from app.models import User
            from app.security import decode_access_token

            try:
                payload = decode_access_token(token)
                db = SessionLocal()
                try:
                    user = db.get(User, int(payload["sub"]))
                    if user is not None and user.is_active and not user.accepted_rules_at:
                        return RedirectResponse(f"/rules?next={quote(path)}", status_code=303)
                finally:
                    db.close()
            except Exception:
                pass  # توکن نامعتبر → مسیرهای خودشان به ورود هدایت می‌کنند
    return await call_next(request)


@app.get("/health", tags=["ops"], summary="بررسی سلامت")
def health():
    return {"status": "ok", "app": settings.app_name}
