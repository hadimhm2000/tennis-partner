"""تسک‌های پس‌زمینه — ارسال پیامک از صف و نگهداشت دوره‌ای (بخش ۶ سند)."""
from app.workers.celery_app import celery_app


@celery_app.task(name="app.workers.tasks.send_sms_task", bind=True, max_retries=3, default_retry_delay=10)
def send_sms_task(self, sms_log_id: int, body: str) -> str:
    """ارسال یک پیامک توسط کارگر؛ در خطای پنل تا سه بار دیگر تلاش می‌کند.

    متن از صف می‌آید نه از دیتابیس، چون کد ورود در SmsLog پوشیده ذخیره می‌شود.
    """
    from app.db import SessionLocal
    from app.models import SmsLog
    from app.services.notifications import _deliver

    db = SessionLocal()
    try:
        sms = db.get(SmsLog, sms_log_id)
        if sms is None or sms.status not in ("queued", "failed"):
            return "skip"
        _deliver(sms, body)
        db.commit()
        status = sms.status
    finally:
        db.close()
    if status == "failed" and self.request.retries < self.max_retries:
        raise self.retry()
    return status


@celery_app.task(name="app.workers.tasks.run_maintenance_task")
def run_maintenance_task() -> dict:
    """انقضای درخواست‌های بی‌پاسخ و ارسال یادآوری‌ها — هر ۵ دقیقه با Beat."""
    from app.db import SessionLocal, commit
    from app.services.maintenance import run_maintenance

    db = SessionLocal()
    try:
        result = run_maintenance(db)
        commit(db)
        return result
    finally:
        db.close()
