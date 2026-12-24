"""سرویس بازی دوبل — پیدا کردن هم‌بازی برای بازی دوبل، کاملاً رایگان.

جریان:
- کاربر دعوت‌نامه می‌سازد (رشته، تاریخ، ساعت، محل، سطح، تعداد نفرات لازم ۱ تا ۳).
- سازنده خودش نفر اول است؛ دیگران با «پیوستن» اضافه می‌شوند.
- با تکمیل تعداد، وضعیت به full می‌رود؛ سازنده می‌تواند لغو کند.
- هیچ جابه‌جایی پولی ندارد (قیمت صفر — هم‌بازی رایگان).
"""
from datetime import date as date_type

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import DoubleMatch, DoubleMatchPlayer, User
from app.services import notifications
from app.services.errors import DomainError
from app.utils.tz import fa_hour, format_shamsi_date, tehran_now

DMATCH_SPORTS = ("tennis", "beach_tennis", "paddle")


def create_match(
    db: Session,
    creator: User,
    sport: str,
    d: date_type,
    start_hour: int,
    location: str = "یزد",
    level: str = "intermediate",
    players_needed: int = 1,
    note: str = "",
    match_type: str = "doubles",
) -> DoubleMatch:
    """ساخت درخواست بازی رایگان (تکی یا دوبل) — سازنده به‌صورت خودکار نفر اول است.

    بازی تکی همیشه یک هم‌بازی لازم دارد (دو نفر)؛ دوبل ۱ تا ۳ نفر دیگر.
    """
    if sport not in DMATCH_SPORTS:
        raise DomainError("رشته نامعتبر است (تنیس، تنیس ساحلی یا پدل)")
    if level not in ("beginner", "intermediate", "advanced", "pro"):
        raise DomainError("سطح نامعتبر است")
    if match_type not in ("singles", "doubles"):
        raise DomainError("نوع بازی فقط تکی یا دوبل می‌تواند باشد")
    if match_type == "singles":
        players_needed = 1
    if not (1 <= int(players_needed) <= 3):
        raise DomainError("تعداد نفرات لازم بین ۱ تا ۳ است")
    if not (0 <= int(start_hour) <= 23):
        raise DomainError("ساعت شروع نامعتبر است")
    today = tehran_now().date()
    if d < today:
        raise DomainError("تاریخ بازی نمی‌تواند در گذشته باشد")
    if d == today and start_hour <= tehran_now().hour:
        raise DomainError("ساعت شروع باید در آینده باشد")

    match = DoubleMatch(
        creator_id=creator.id,
        sport=sport,
        date=d,
        start_hour=int(start_hour),
        location=(location or "یزد").strip()[:120] or "یزد",
        level=level,
        match_type=match_type,
        players_needed=int(players_needed),
        note=(note or "").strip()[:500],
        status="open",
    )
    db.add(match)
    db.flush()
    db.add(DoubleMatchPlayer(match_id=match.id, user_id=creator.id))
    db.flush()
    _refresh_status(db, match)
    return match


def get_match(db: Session, match_id: int, lock: bool = False) -> DoubleMatch:
    if lock:
        db.flush()
        match = db.get(DoubleMatch, match_id, with_for_update=True, populate_existing=True)
    else:
        match = db.get(DoubleMatch, match_id)
    if match is None:
        raise DomainError("این دعوت‌نامه پیدا نشد", 404)
    return match


def join_match(db: Session, user: User, match_id: int) -> DoubleMatch:
    """پیوستن به بازی دوبل — اگر جا باشد."""
    match = get_match(db, match_id, lock=True)
    if is_past(match):
        raise DomainError("ساعت این بازی گذشته است")
    if match.status != "open":
        raise DomainError("این دعوت‌نامه دیگر باز نیست")
    if any(p.user_id == user.id for p in match.players):
        raise DomainError("شما قبلاً به این بازی پیوسته‌اید")
    if _player_count(db, match) >= 1 + match.players_needed:
        raise DomainError("ظرفیت این بازی تکمیل شده است")
    db.add(DoubleMatchPlayer(match_id=match.id, user_id=user.id))
    db.flush()
    _refresh_status(db, match)

    joiner_name = user.display_name
    if match.creator_id != user.id:
        notifications.push_site_notification(
            db, match.creator, "doubles",
            f"{joiner_name} به بازی شما پیوست",
            f"{joiner_name} به بازی {match_when(match)} پیوست.",
            link=f"/doubles/{match.id}",
        )
    return match


def leave_match(db: Session, user: User, match_id: int) -> DoubleMatch:
    """ترک بازی (به‌جز سازنده) — اگر باز بماند جای خالی دوباره آزاد می‌شود."""
    match = get_match(db, match_id, lock=True)
    if match.creator_id == user.id:
        raise DomainError("سازنده نمی‌تواند بازی را ترک کند؛ فقط می‌تواند لغو کند")
    player = next((p for p in match.players if p.user_id == user.id), None)
    if player is None:
        raise DomainError("شما عضو این بازی نیستید")
    db.delete(player)
    db.flush()
    if match.status == "full":
        match.status = "open"
    notifications.push_site_notification(
        db, match.creator, "doubles",
        f"{user.display_name} از بازی شما خارج شد",
        f"یک جای خالی در بازی {match_when(match)} باز شد و دوباره در فهرست دیده می‌شود.",
        link=f"/doubles/{match.id}",
    )
    return match


def cancel_match(db: Session, user: User, match_id: int) -> DoubleMatch:
    """لغو دعوت‌نامه — فقط سازنده."""
    match = get_match(db, match_id, lock=True)
    if match.creator_id != user.id:
        raise DomainError("فقط سازنده بازی می‌تواند لغو کند", 403)
    if match.status == "cancelled":
        raise DomainError("این بازی قبلاً لغو شده است")
    match.status = "cancelled"
    for p in match.players:
        if p.user_id != user.id:
            member = db.get(User, p.user_id)
            notifications.push_site_notification(
                db, member, "doubles",
                "بازی لغو شد",
                f"بازی {match_when(match)} توسط سازنده لغو شد.",
                link=f"/doubles/{match.id}",
            )
    return match


def match_when(match: DoubleMatch) -> str:
    """«پنجشنبه ۳ دی ۱۴۰۵، ساعت ۱۷:۰۰»"""
    return f"{format_shamsi_date(match.date)}، ساعت {fa_hour(match.start_hour)}"


def is_past(match: DoubleMatch) -> bool:
    now = tehran_now()
    return match.date < now.date() or (match.date == now.date() and match.start_hour <= now.hour)


def _player_count(db: Session, match: DoubleMatch) -> int:
    """شمار واقعی شرکت‌کنندگان — پرس‌وجوی مستقیم برای جلوگیری از کش رابطه."""
    return int(
        db.scalar(
            select(func.count(DoubleMatchPlayer.id)).where(DoubleMatchPlayer.match_id == match.id)
        )
        or 0
    )


def _refresh_status(db: Session, match: DoubleMatch) -> None:
    """اگر همه جای‌ها پر شده باشند → full."""
    if match.status == "open" and _player_count(db, match) >= 1 + match.players_needed:
        match.status = "full"


def list_matches(
    db: Session,
    include_past: bool = False,
    sport: str | None = None,
    match_type: str | None = None,
) -> list[DoubleMatch]:
    """همه درخواست‌های بازی رایگان — پیشِ رو (و اختیاری گذشته)، با فیلتر رشته و تکی/دوبل."""
    stmt = select(DoubleMatch).order_by(DoubleMatch.date.asc(), DoubleMatch.start_hour.asc())
    if sport in DMATCH_SPORTS:
        stmt = stmt.where(DoubleMatch.sport == sport)
    if match_type in ("singles", "doubles"):
        stmt = stmt.where(DoubleMatch.match_type == match_type)
    today = tehran_now().date()
    if not include_past:
        stmt = stmt.where(
            (DoubleMatch.date > today)
            | ((DoubleMatch.date == today) & (DoubleMatch.start_hour > tehran_now().hour))
        )
        stmt = stmt.where(DoubleMatch.status != "cancelled")
    stmt = stmt.options(
        selectinload(DoubleMatch.creator),
        selectinload(DoubleMatch.players).selectinload(DoubleMatchPlayer.user),
    )
    return list(db.scalars(stmt))


def is_joined(match: DoubleMatch, user) -> bool:
    if user is None:
        return False
    return any(p.user_id == user.id for p in match.players)
