"""رمز عبور — قواعد، هش و ورود با رمز.

قواعد همین‌جا تعریف می‌شوند و static/app.js همان‌ها را هنگام تایپ نشان می‌دهد؛
تصمیم نهایی همیشه با سرور است.
"""
import base64
import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import LoginAttempt, User
from app.security import ARABIC_DIGITS, PERSIAN_DIGITS, normalize_mobile
from app.services.errors import DomainError
from app.utils.tz import utcnow

MIN_LENGTH = 8
MAX_LENGTH = 128
MAX_TRIES = 5                         # برای هر شماره
MAX_TRIES_PER_IP = 40                 # اپراتورها IP مشترک دارند
WINDOW = timedelta(minutes=15)
FRESH_OTP = timedelta(minutes=15)     # تا این مدت پس از ورود با کد، رمز نو بدون رمز قبلی

_N, _R, _P = 2 ** 14, 8, 5            # scrypt طبق توصیه OWASP (حدود ۱۶ مگابایت حافظه)

# بخش‌هایی که رمز را حدس‌پذیر می‌کنند، حتی اگر بقیه قواعد رعایت شده باشد
_GUESSABLE = ("password", "passw0rd", "p@ssw0rd", "qwerty", "123456", "abcdef", "abc123", "iloveyou", "admin", "tennis123", "setyar")

RULES = [
    ("length", f"دست‌کم {MIN_LENGTH} نویسه"),
    ("case", "حرف انگلیسی بزرگ و کوچک، مثل A و a"),
    ("digit", "دست‌کم یک عدد"),
    ("guess", "بدون شماره موبایل یا رمزهای رایج مثل 123456"),
]


def canonical(raw: str) -> str:
    """ارقام فارسی و عربی مثل لاتین حساب می‌شوند تا رمز به زبان صفحه‌کلید وابسته نباشد."""
    table = str.maketrans(PERSIAN_DIGITS + ARABIC_DIGITS, "0123456789" * 2)
    return (raw or "").translate(table)


def failed_rules(raw: str, mobile: str = "") -> list[str]:
    """کلید قواعدی که رعایت نشده‌اند؛ فهرست خالی یعنی رمز قوی است."""
    pw = canonical(raw)
    low = pw.lower()
    digits = re.sub(r"\D", "", pw)
    failed = []
    if len(pw) < MIN_LENGTH:
        failed.append("length")
    if not (re.search(r"[a-z]", pw) and re.search(r"[A-Z]", pw)):
        failed.append("case")
    if not digits:
        failed.append("digit")
    tail = mobile[-7:]
    if any(word in low for word in _GUESSABLE) or (tail and tail in digits) or len(set(low)) < 4:
        failed.append("guess")
    return failed


def check_strength(raw: str, mobile: str = "") -> None:
    if len(raw or "") > MAX_LENGTH:
        raise DomainError(f"رمز نباید بیشتر از {MAX_LENGTH} نویسه باشد", 422)
    failed = failed_rules(raw, mobile)
    if failed:
        names = dict(RULES)
        raise DomainError("رمز هنوز قوی نیست. کم دارد: " + "؛ ".join(names[k] for k in failed), 422)


def hash_password(raw: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(canonical(raw).encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "$".join(["scrypt", str(_N), str(_R), str(_P), base64.b64encode(salt).decode(), base64.b64encode(digest).decode()])


def matches(raw: str, stored: str | None) -> bool:
    try:
        _, n, r, p, salt, digest = (stored or "").split("$")
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            canonical(raw)[:MAX_LENGTH].encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


_DUMMY = hash_password(secrets.token_hex(16))  # تا زمان پاسخ نشان ندهد شماره عضو سایت هست یا نه


def set_password(user: User, raw: str) -> None:
    """رمز تازه؛ همه نشست‌های باز دیگر با بالا رفتن session_version بسته می‌شوند."""
    check_strength(raw, user.mobile)
    if user.password_hash:
        user.session_version += 1
    user.password_hash = hash_password(raw)


def _too_many(db: Session, mobile: str, ip: str | None) -> bool:
    since = utcnow() - WINDOW

    def count(where) -> int:
        return db.scalar(select(func.count(LoginAttempt.id)).where(where, LoginAttempt.created_at >= since)) or 0

    return count(LoginAttempt.mobile == mobile) >= MAX_TRIES or bool(
        ip and count(LoginAttempt.ip == ip) >= MAX_TRIES_PER_IP
    )


def register_failure(db: Session, mobile: str, ip: str | None = None) -> None:
    db.add(LoginAttempt(mobile=mobile, ip=ip))
    db.commit()  # شمارنده باید با وجود خطای بعدی ذخیره بماند


def login(db: Session, raw_mobile: str, password: str, ip: str | None = None) -> User:
    """ورود با رمز. پیام خطا برای شماره ناآشنا، بدون رمز و رمز غلط یکی است."""
    mobile = normalize_mobile(raw_mobile)
    if _too_many(db, mobile, ip):
        raise DomainError("تلاش‌های ناموفق زیاد بود. ۱۵ دقیقه دیگر دوباره امتحان کنید یا با کد پیامکی وارد شوید", 429)
    user = db.scalars(select(User).where(User.mobile == mobile)).first()
    ok = matches(password, user.password_hash if user and user.password_hash else _DUMMY)
    if not ok or user is None or not user.password_hash:
        register_failure(db, mobile, ip)
        raise DomainError("شماره یا رمز درست نیست. اگر رمز نگذاشته‌اید یا یادتان نیست، با کد پیامکی وارد شوید", 401)
    if not user.is_active:
        raise DomainError("حساب شما غیرفعال است", 403)
    db.execute(delete(LoginAttempt).where(LoginAttempt.mobile == mobile))
    return user


def confirm_current(db: Session, user: User, raw: str, ip: str | None = None) -> None:
    """رمز فعلی پیش از تغییر؛ همان سقف تلاش ورود را دارد."""
    if _too_many(db, user.mobile, ip):
        raise DomainError("تلاش‌های ناموفق زیاد بود. ۱۵ دقیقه دیگر دوباره امتحان کنید", 429)
    if not matches(raw, user.password_hash):
        register_failure(db, user.mobile, ip)
        error = DomainError("رمز فعلی درست نیست", 401)
        error.field = "current"
        raise error


def purge_attempts(db: Session) -> None:
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < utcnow() - timedelta(days=1)))
