"""تسک‌های پس‌زمینه — ارسال پیامک از صف و نگهداشت دوره‌ای (بخش ۶ سند)."""
from app.workers.celery_app import celery_app


@celery_app.task(name="app.workers.tasks.send_sms_task", max_retries=3, default_retry_delay=10)
def send_sms_task(sms_log_id: int) -> str:
    """ارسال یک پیامک ثبت‌شده در SmsLog توسط کارگر."""
    from app.db import SessionLocal
    from app.models import SmsLog
    from app.services.notifications import _deliver

    db = SessionLocal()
    try:
        sms = db.get(SmsLog, sms_log_id)
        if sms is None or sms.status != "queued":
            return "skip"
        _deliver(sms)
        db.commit()
        return sms.status
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.run_maintenance_task")
def run_maintenance_task() -> dict:
    """انقضای درخواست‌های بی‌پاسخ و ارسال یادآوری‌ها — هر ۵ دقیقه با Beat."""
    from app.db import SessionLocal
    from app.services.maintenance import run_maintenance

    db = SessionLocal()
    try:
        result = run_maintenance(db)
        db.commit()
        return result
    finally:
        db.close()
