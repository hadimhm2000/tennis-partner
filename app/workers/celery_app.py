"""اپ Celery — صف کار و زمان‌بندی با Redis (بخش ۲ سند).

اجرا:  celery -A app.workers.celery_app worker --loglevel=info
زمان‌بندی: celery -A app.workers.celery_app beat --loglevel=info
فقط وقتی USE_CELERY=True و Redis در دسترس است استفاده می‌شود.
"""
from celery import Celery
from celery.schedules import crontab

from app.config import get_settings

settings = get_settings()

celery_app = Celery(
    "tennis_partner",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    timezone="Asia/Tehran",
    enable_utc=True,
    task_serializer="json",
    accept_content=["json"],
)

celery_app.conf.beat_schedule = {
    # هر ۵ دقیقه: انقضای درخواست‌های بی‌پاسخ + یادآوری ۲ ساعت قبل از بازی (بخش ۶)
    "run-maintenance": {
        "task": "app.workers.tasks.run_maintenance_task",
        "schedule": crontab(minute="*/5"),
    },
}
