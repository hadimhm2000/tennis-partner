"""پیام بین کاربر و مربی — برای هماهنگی کلاس."""
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.models import CoachProfile, Conversation, Message, SiteNotification, User
from app.services import coaching, notifications
from app.services.errors import DomainError
from app.utils.tz import utcnow

MAX_LENGTH = 1500
BURST = 20                      # بیشترین پیام یک نفر در ده دقیقه
NEW_CHATS_PER_DAY = 15          # جلوی پیام انبوه به همه مربی‌ها


def _role(conv: Conversation, user: User) -> str | None:
    if user.id == conv.user_id:
        return "user"
    if user.id == conv.coach.user_id:
        return "coach"
    return None


def get(db: Session, user: User, conversation_id: int) -> Conversation:
    """فقط دو طرف گفت‌وگو؛ مدیر سایت هم پیام خصوصی دیگران را نمی‌بیند."""
    conv = db.get(Conversation, conversation_id)
    if conv is None or _role(conv, user) is None:
        raise DomainError("این گفت‌وگو پیدا نشد", 404)
    return conv


def find(db: Session, coach: CoachProfile, user: User) -> Conversation | None:
    return db.scalars(select(Conversation).where(Conversation.coach_id == coach.id, Conversation.user_id == user.id)).first()


def start(db: Session, coach: CoachProfile, user: User, body: str, shares_mobile: bool) -> Conversation:
    if user.id == coach.user_id:
        raise DomainError("این صفحه خود شماست")
    conv = find(db, coach, user)
    if conv is None:
        if not coaching.is_public(coach):
            raise DomainError("این مربی فعلاً پیام نمی‌پذیرد")
        today = db.scalar(select(func.count(Conversation.id)).where(
            Conversation.user_id == user.id, Conversation.created_at >= utcnow() - timedelta(days=1)
        )) or 0
        if today >= NEW_CHATS_PER_DAY:
            raise DomainError("امروز به مربی‌های زیادی پیام داده‌اید؛ فردا دوباره امتحان کنید", 429)
        conv = Conversation(coach_id=coach.id, user_id=user.id)
        db.add(conv)
        db.flush()
    conv.shares_mobile = conv.shares_mobile or shares_mobile
    send(db, conv, user, body)
    return conv


def send(db: Session, conv: Conversation, sender: User, body: str) -> Message:
    body = (body or "").strip()
    if not body:
        raise DomainError("متن پیام را بنویسید", 422)
    if len(body) > MAX_LENGTH:
        raise DomainError(f"پیام نباید بیشتر از {MAX_LENGTH:,} نویسه باشد", 422)
    if _role(conv, sender) == "coach":
        coaching.require_active(conv.coach)
    recent = db.scalar(select(func.count(Message.id)).where(
        Message.sender_id == sender.id, Message.created_at >= utcnow() - timedelta(minutes=10)
    )) or 0
    if recent >= BURST:
        raise DomainError("پیام‌ها پشت سر هم زیاد شد؛ چند دقیقه صبر کنید", 429)
    message = Message(conversation_id=conv.id, sender_id=sender.id, body=body)
    db.add(message)
    conv.last_at = utcnow()
    db.flush()
    other = conv.coach.user if sender.id == conv.user_id else conv.user
    link = f"/messages/{conv.id}"
    # تا وقتی اعلان قبلی همین گفت‌وگو خوانده نشده، زنگوله را با هر پیام پر نکن
    waiting = db.scalars(select(SiteNotification.id).where(
        SiteNotification.user_id == other.id, SiteNotification.link == link, SiteNotification.read_at.is_(None)
    ).limit(1)).first()
    if waiting is None:
        notifications.push_site_notification(
            db, other, "message", f"پیام تازه از {sender.display_name}", body[:140] + ("…" if len(body) > 140 else ""), link
        )
    return message


def mark_read(db: Session, conv: Conversation, reader: User) -> None:
    now = utcnow()
    db.execute(update(Message).where(
        Message.conversation_id == conv.id, Message.sender_id != reader.id, Message.read_at.is_(None)
    ).values(read_at=now))
    db.execute(update(SiteNotification).where(
        SiteNotification.user_id == reader.id, SiteNotification.link == f"/messages/{conv.id}",
        SiteNotification.read_at.is_(None),
    ).values(read_at=now))


def _mine(user: User):
    return or_(Conversation.user_id == user.id, CoachProfile.user_id == user.id)


def inbox(db: Session, user: User) -> list[dict]:
    """گفت‌وگوها با آخرین پیام و تعداد خوانده‌نشده."""
    convs = list(db.scalars(
        select(Conversation).join(CoachProfile, CoachProfile.id == Conversation.coach_id).where(_mine(user))
        .options(selectinload(Conversation.user), selectinload(Conversation.coach).selectinload(CoachProfile.user))
        .order_by(Conversation.last_at.desc()).limit(100)
    ))
    ids = [c.id for c in convs]
    if not ids:
        return []
    newest = select(func.max(Message.id)).where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id)
    last = {m.conversation_id: m for m in db.scalars(select(Message).where(Message.id.in_(newest)))}
    unread = dict(db.execute(
        select(Message.conversation_id, func.count(Message.id)).where(
            Message.conversation_id.in_(ids), Message.sender_id != user.id, Message.read_at.is_(None)
        ).group_by(Message.conversation_id)
    ).all())
    return [{
        "conv": c, "other": c.coach.user if c.user_id == user.id else c.user, "as_coach": c.user_id != user.id,
        "last": last.get(c.id), "unread": unread.get(c.id, 0),
    } for c in convs]


def unread_count(db: Session, user: User) -> int:
    return db.scalar(
        select(func.count(Message.id)).join(Conversation, Conversation.id == Message.conversation_id)
        .join(CoachProfile, CoachProfile.id == Conversation.coach_id)
        .where(_mine(user), Message.sender_id != user.id, Message.read_at.is_(None))
    ) or 0
