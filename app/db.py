"""اتصال دیتابیس و نشست SQLAlchemy 2."""
from collections.abc import Callable, Generator

from fastapi import Depends
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

settings = get_settings()
IS_SQLITE = settings.database_url.startswith("sqlite")

connect_args = {}
if IS_SQLITE:
    # SQLite برای چندنخی (uvicorn/تست) به این تنظیم نیاز دارد
    connect_args = {"check_same_thread": False}

engine = create_engine(
    settings.database_url,
    connect_args=connect_args,
    pool_pre_ping=True,
)

if IS_SQLITE:
    # بدون این دو رویداد، SAVEPOINT در SQLite تراکنش بیرونی را زودتر از موعد commit می‌کند
    # (روش پیشنهادی مستندات SQLAlchemy برای pysqlite).
    @event.listens_for(engine, "connect")
    def _sqlite_connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA journal_mode=WAL")  # خواندن صفحه جلوی نوشتن را نگیرد

    @event.listens_for(engine, "begin")
    def _sqlite_begin(conn):
        conn.exec_driver_sql("BEGIN")

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=True, expire_on_commit=False)


def after_commit(db: Session, fn: Callable[[], None]) -> None:
    """کاری که فقط پس از ذخیره قطعی باید انجام شود (مثل گذاشتن پیامک در صف)."""
    db.info.setdefault("after_commit", []).append(fn)


def commit(db: Session) -> None:
    """commit و سپس اجرای کارهای ثبت‌شده با after_commit."""
    db.commit()
    for fn in db.info.pop("after_commit", []):
        fn()


def get_db() -> Generator[Session, None, None]:
    """وابستگی FastAPI: نشست را می‌سازد، در صورت موفقیت commit و در خطا rollback می‌کند.

    همه تغییرات مالی باید داخل همین تراکنش یکی باشند (بخش ۴ سند).
    """
    db = SessionLocal()
    try:
        yield db
        commit(db)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# scope="function": commit باید پیش از فرستادن پاسخ انجام شود. در FastAPI ≥ 0.118 پیش‌فرض
# برعکس است و کاربر ممکن است پیام «ذخیره شد» ببیند در حالی که ذخیره شکست خورده است.
DbSession = Depends(get_db, scope="function")
