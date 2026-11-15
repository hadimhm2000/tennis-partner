"""اتصال دیتابیس و نشست SQLAlchemy 2."""
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

settings = get_settings()

connect_args = {}
if settings.database_url.startswith("sqlite"):
    # SQLite برای چندنخی (uvicorn/تست) به این تنظیم نیاز دارد
    connect_args = {"check_same_thread": False}

engine = create_engine(
    settings.database_url,
    connect_args=connect_args,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=True, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """وابستگی FastAPI: نشست را می‌سازد، در صورت موفقیت commit و در خطا rollback می‌کند.

    همه تغییرات مالی باید داخل همین تراکنش یکی باشند (بخش ۴ سند).
    """
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
