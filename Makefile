# راه‌های میان‌بر توسعه
.PHONY: install dev test migrate upgrade revision shell backup clean

install:            ## نصب وابستگی‌ها
	pip install -r requirements.txt

dev:                ## اجرای سرور توسعه (SQLite)
	python -m uvicorn app.main:app --reload

upgrade:            ## اعمال مایگریشن‌ها
	python -m alembic upgrade head

revision:           ## ساخت مایگریشن جدید از تغییر مدل‌ها
	python -m alembic revision --autogenerate -m "$(m)"

test:               ## اجرای همه تست‌ها (۶۳ تست — قوانین مالی بخش ۴ و ۸)
	python -m pytest tests/ -v

backup:             ## پشتیبان‌گیری دستی (در تولید)
	bash scripts/backup.sh

clean:              ## پاک‌سازی کش
	find . -name __pycache__ -type d -exec rm -rf {} + ; rm -rf .pytest_cache
