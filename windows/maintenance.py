"""جای Celery Beat روی ویندوز: Task Scheduler هر ۵ دقیقه اجرایش می‌کند.

انقضای درخواست‌ها، یادآوری، پایان خودکار بازی و بازیابی پرداخت نیمه‌کاره.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)  # فایل .env از پوشه جاری خوانده می‌شود
sys.path.insert(0, str(ROOT))

from app.workers.tasks import run_maintenance_task  # noqa: E402

print(run_maintenance_task())
