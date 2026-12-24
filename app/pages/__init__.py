"""صفحه‌های مرورگری — Jinja2؛ منطق مالی همه از app/services می‌آید.

قاعده: مسیرها خطای دامنه را نمی‌گیرند مگر برای نشان دادن دوباره همان فرم (بعد از db.rollback).
خطای گرفته‌نشده کل تراکنش را برمی‌گرداند و app/main.py آن را به پیام قابل فهم تبدیل می‌کند.
"""
from app.pages import account, admin, bookings, coach, coaches, matches, partners, public

routers = [
    public.router, matches.router, matches.html, partners.router, partners.html,
    bookings.router, bookings.html, account.router, account.html, coaches.router, coach.router, admin.router,
]
