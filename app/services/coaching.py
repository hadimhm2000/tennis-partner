"""مربیان — صفحه عمومی، اشتراک، شاگردها، کلاس‌ها و دفتر حساب.

- پول کلاس از سایت رد نمی‌شود؛ دفتر حساب فقط یادداشت خود مربی است و به کیف پول ربط ندارد.
- تنها پرداخت واقعی این بخش اشتراک است: از کیف پول مربی به کیف پول سایت، در دفتر کل.
- جلسه‌ای که لغو نشده، پس از پایانش «برگزارشده» حساب می‌شود و شهریه‌اش به حساب شاگرد می‌نشیند.
"""
import secrets
from datetime import date, datetime, timedelta

import jdatetime
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import (
    Booking,
    CoachClass,
    CoachClassStudent,
    CoachEntry,
    CoachProfile,
    CoachReview,
    CoachStudent,
    CoachSubscription,
    PartnerProfile,
    SmsLog,
    User,
    Wallet,
)
from app.security import normalize_mobile
from app.services import notifications
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.utils.format import FA_SPORT, fa_digits, toman
from app.utils.tz import (
    FA_WEEKDAYS,
    TEHRAN_TZ,
    format_shamsi_date,
    format_shamsi_time,
    naive_utc_to_tehran,
    tehran_to_naive_utc,
    to_jalali,
    utcnow,
)

PLANS = {"monthly": 30, "yearly": 365}  # روز
MAX_WEEKS = 24


# ---------------------------------------------------------------- پروفایل و فهرست عمومی

def create_profile(db: Session, user: User, **values) -> CoachProfile:
    """ساخت صفحه مربی؛ ماه رایگان از همین لحظه شروع می‌شود و فقط یک بار است (هر کاربر یک صفحه)."""
    until = utcnow() + timedelta(days=get_settings().coach_trial_days)
    coach = CoachProfile(user_id=user.id, trial_ends_at=until, active_until=until, **values)
    db.add(coach)
    db.flush()
    return coach


def get_coach(db: Session, user: User) -> CoachProfile:
    coach = db.scalars(select(CoachProfile).where(CoachProfile.user_id == user.id)).first()
    if coach is None:
        raise DomainError("ابتدا صفحه مربی خود را بسازید", 404)
    return coach


def require_active(coach: CoachProfile) -> None:
    if not coach.is_active:
        raise DomainError("اشتراک مربی تمام شده است. اطلاعات شما محفوظ است؛ برای ثبت مورد تازه، اشتراک را تمدید کنید", 402)


def is_public(coach: CoachProfile) -> bool:
    return coach.is_listed and coach.is_active and coach.user.is_active


def search(db: Session, sport: str | None = None, text: str = "") -> list[CoachProfile]:
    stmt = (
        select(CoachProfile).join(User, User.id == CoachProfile.user_id)
        .where(CoachProfile.is_listed.is_(True), CoachProfile.active_until > utcnow(), User.is_active.is_(True))
        .options(selectinload(CoachProfile.user).selectinload(User.credentials))
    )
    if sport:
        stmt = stmt.where(CoachProfile.sports_csv.contains(f",{sport},"))
    if text:
        stmt = stmt.where(or_(
            User.full_name.icontains(text, autoescape=True), CoachProfile.location.icontains(text, autoescape=True)
        ))
    return list(db.scalars(stmt.order_by(CoachProfile.id)))


# ---------------------------------------------------------------- نظرها

def ratings(db: Session, coach_ids: list[int]) -> dict[int, tuple[float, int]]:
    if not coach_ids:
        return {}
    rows = db.execute(
        select(CoachReview.coach_id, func.avg(CoachReview.rating), func.count(CoachReview.id))
        .where(CoachReview.coach_id.in_(coach_ids)).group_by(CoachReview.coach_id)
    )
    return {cid: (round(float(avg), 1), int(n)) for cid, avg, n in rows}


def reviews(db: Session, coach: CoachProfile, limit: int = 10) -> list[CoachReview]:
    return list(db.scalars(
        select(CoachReview).where(CoachReview.coach_id == coach.id)
        .options(selectinload(CoachReview.user)).order_by(CoachReview.id.desc()).limit(limit)
    ))


def _is_students_user(user: User):
    """شاگردی که همین کاربر است: با پیوند مستقیم یا شماره یکسان (برای کسی که بعد از ثبت عضو شده)."""
    return or_(CoachStudent.user_id == user.id, CoachStudent.mobile == user.mobile)


def can_review(db: Session, coach: CoachProfile, user: User | None) -> bool:
    if user is None or user.id == coach.user_id:
        return False
    return db.scalars(
        select(CoachClassStudent.id)
        .join(CoachStudent, CoachStudent.id == CoachClassStudent.student_id)
        .join(CoachClass, CoachClass.id == CoachClassStudent.class_id)
        .where(CoachStudent.coach_id == coach.id, _is_students_user(user), CoachClassStudent.present.is_(True),
               CoachClass.status == "scheduled", CoachClass.end_at <= utcnow())
        .limit(1)
    ).first() is not None


def review(db: Session, coach: CoachProfile, user: User, rating: int, body: str) -> CoachReview:
    if not can_review(db, coach, user):
        raise DomainError("فقط کسی می‌تواند نظر بدهد که با این مربی کلاس داشته است", 403)
    row = db.scalars(select(CoachReview).where(CoachReview.coach_id == coach.id, CoachReview.user_id == user.id)).first()
    if row is None:
        row = CoachReview(coach_id=coach.id, user_id=user.id, rating=rating, body=body)
        db.add(row)
    else:
        row.rating, row.body = rating, body
    db.flush()
    return row


# ---------------------------------------------------------------- اشتراک

def plan_price(plan: str) -> int:
    settings = get_settings()
    prices = {"monthly": settings.coach_monthly_price, "yearly": settings.coach_yearly_price}
    if plan not in prices:
        raise DomainError("نوع اشتراک را انتخاب کنید")
    return prices[plan]


def buy_subscription(db: Session, user: User, plan: str) -> CoachSubscription:
    """کسر از کیف پول و تمدید. اگر هنوز اعتبار مانده باشد، مدت تازه به آخر آن اضافه می‌شود."""
    amount = plan_price(plan)
    coach = get_coach(db, user)
    wallet = wallet_service.ensure_wallet(db, user)
    platform = wallet_service.platform_wallet(db)
    with db.begin_nested():
        db.flush()
        wallet_service.lock_rows(db, CoachProfile, [coach.id])
        wallet_service.lock_rows(db, Wallet, [wallet.id, platform.id])
        if wallet.balance < amount:
            raise DomainError(f"موجودی کیف پول کافی نیست؛ {toman(amount)} لازم است")
        starts = max(utcnow(), coach.active_until)
        sub = CoachSubscription(
            coach_id=coach.id, plan=plan, amount=amount, starts_at=starts, ends_at=starts + timedelta(days=PLANS[plan])
        )
        db.add(sub)
        label = "ماهانه" if plan == "monthly" else "سالانه"
        wallet_service._entry(db, wallet, -amount, "subscription", description=f"اشتراک {label} مربی")
        wallet_service._entry(db, platform, amount, "subscription", description=f"اشتراک {label} مربی #{coach.id}")
        coach.active_until = sub.ends_at
        db.flush()
    return sub


def subscriptions(db: Session, coach: CoachProfile) -> list[CoachSubscription]:
    return list(db.scalars(
        select(CoachSubscription).where(CoachSubscription.coach_id == coach.id).order_by(CoachSubscription.id.desc())
    ))


def notify_expiring(db: Session) -> int:
    """سه روز مانده به پایان ماه رایگان یا اشتراک، یک بار خبر می‌دهد."""
    now = utcnow()
    rows = list(db.scalars(
        select(CoachProfile).where(
            CoachProfile.active_until > now, CoachProfile.active_until <= now + timedelta(days=3),
            or_(CoachProfile.expiry_notice_for.is_(None), CoachProfile.expiry_notice_for != CoachProfile.active_until),
        ).with_for_update(skip_locked=True).execution_options(populate_existing=True)
    ))
    for coach in rows:
        coach.expiry_notice_for = coach.active_until
        trial = coach.active_until == coach.trial_ends_at
        day = format_shamsi_date(naive_utc_to_tehran(coach.active_until))
        body = (f"{'ماه رایگان' if trial else 'اشتراک'} مربی شما {day} تمام می‌شود. "
                "بعد از آن صفحه‌تان در فهرست مربیان دیده نمی‌شود؛ اطلاعات شما پاک نمی‌شود.")
        notifications.push_site_notification(db, coach.user, "info", "اشتراک مربی رو به پایان است", body, "/coach/subscription")
        notifications.send_sms(db, coach.user.mobile, f"{get_settings().app_name}: {body}")
    return len(rows)


# ---------------------------------------------------------------- شاگردها

def students(db: Session, coach: CoachProfile, active_only: bool = False) -> list[CoachStudent]:
    stmt = select(CoachStudent).where(CoachStudent.coach_id == coach.id)
    if active_only:
        stmt = stmt.where(CoachStudent.is_active.is_(True))
    return list(db.scalars(stmt.order_by(CoachStudent.is_active.desc(), CoachStudent.name)))


def get_student(db: Session, coach: CoachProfile, student_id: int) -> CoachStudent:
    student = db.get(CoachStudent, student_id)
    if student is None or student.coach_id != coach.id:
        raise DomainError("این شاگرد پیدا نشد", 404)
    return student


def save_student(
    db: Session, coach: CoachProfile, name: str, mobile: str, session_price: int | None, note: str,
    student: CoachStudent | None = None, user: User | None = None,
) -> CoachStudent:
    require_active(coach)
    number = normalize_mobile(mobile) if mobile.strip() else None
    linked = (student.user_id if student else None) or (user.id if user else None)
    if number is None and linked is None:
        raise DomainError("شماره موبایل شاگرد را وارد کنید تا ساعت کلاس‌ها برایش پیامک شود", 422)
    if number == coach.user.mobile:
        raise DomainError("این شماره خود شماست", 422)
    if number:
        same = db.scalars(select(CoachStudent).where(
            CoachStudent.coach_id == coach.id, CoachStudent.mobile == number,
            CoachStudent.id != (student.id if student else 0),
        )).first()
        if same:
            raise DomainError(f"این شماره قبلاً برای «{same.name}» ثبت شده است", 422)
    if student is None:
        student = CoachStudent(coach_id=coach.id, user_id=linked)
        db.add(student)
    student.name, student.mobile, student.session_price, student.note = name, number, session_price, note
    db.flush()
    return student


def _student_user(db: Session, student: CoachStudent) -> User | None:
    if student.user_id:
        return db.get(User, student.user_id)
    return db.scalars(select(User).where(User.mobile == student.mobile)).first() if student.mobile else None


def balances(db: Session, coach: CoachProfile) -> dict[int, int]:
    """بدهی هر شاگرد: شهریه جلسه‌های برگزارشده منهای پرداخت‌ها. منفی یعنی پیش‌پرداخت مانده است."""
    owed = dict(db.execute(
        select(CoachClassStudent.student_id, func.sum(CoachClassStudent.fee))
        .join(CoachClass, CoachClass.id == CoachClassStudent.class_id)
        .where(CoachClass.coach_id == coach.id, CoachClass.status == "scheduled", CoachClass.end_at <= utcnow())
        .group_by(CoachClassStudent.student_id)
    ).all())
    paid = dict(db.execute(
        select(CoachEntry.student_id, func.sum(CoachEntry.amount))
        .where(CoachEntry.coach_id == coach.id, CoachEntry.kind == "received", CoachEntry.student_id.isnot(None))
        .group_by(CoachEntry.student_id)
    ).all())
    return {sid: int(owed.get(sid) or 0) - int(paid.get(sid) or 0) for sid in set(owed) | set(paid)}


def student_history(db: Session, student: CoachStudent) -> dict:
    """جلسه‌ها و پرداخت‌های یک شاگرد برای صفحه خودش."""
    seats = list(db.scalars(
        select(CoachClassStudent).join(CoachClass, CoachClass.id == CoachClassStudent.class_id)
        .where(CoachClassStudent.student_id == student.id, CoachClass.status == "scheduled")
        .options(selectinload(CoachClassStudent.klass)).order_by(CoachClass.start_at.desc()).limit(200)
    ))
    return {
        "upcoming": [s for s in reversed(seats) if not s.klass.is_held],
        "held": [s for s in seats if s.klass.is_held],
        "payments": list(db.scalars(
            select(CoachEntry).where(CoachEntry.student_id == student.id, CoachEntry.kind == "received")
            .order_by(CoachEntry.on_date.desc(), CoachEntry.id.desc()).limit(100)
        )),
    }


# ---------------------------------------------------------------- کلاس‌ها

def class_when(k: CoachClass) -> str:
    start, end = naive_utc_to_tehran(k.start_at), naive_utc_to_tehran(k.end_at)
    return f"{format_shamsi_date(start)}، ساعت {format_shamsi_time(start)} تا {format_shamsi_time(end)}"


def _overlaps(db: Session, coach: CoachProfile, start: datetime, end: datetime, skip_id: int = 0) -> str | None:
    clash = db.scalars(select(CoachClass).where(
        CoachClass.coach_id == coach.id, CoachClass.status == "scheduled", CoachClass.id != skip_id,
        CoachClass.start_at < end, CoachClass.end_at > start,
    ).limit(1)).first()
    if clash:
        return f"با کلاس {class_when(clash)} هم‌زمان است"
    game = db.scalars(
        select(Booking).join(PartnerProfile, PartnerProfile.id == Booking.partner_id).where(
            or_(PartnerProfile.user_id == coach.user_id, Booking.requester_id == coach.user_id),
            Booking.status == "accepted", Booking.start_at < end, Booking.start_at > start - timedelta(hours=1),
        ).limit(1)
    ).first()
    if game:
        local = naive_utc_to_tehran(game.start_at)
        return f"با بازی رزروشده شما، {format_shamsi_date(local)} ساعت {format_shamsi_time(local)}، هم‌زمان است"
    return None


def _message(db: Session, coach: CoachProfile, student: CoachStudent, title: str, body: str, klass: CoachClass) -> bool:
    """اعلان سایت و پیامک برای یک شاگرد؛ خروجی False یعنی پیامک به خاطر سقف روزانه نرفت."""
    user = _student_user(db, student)
    if user is not None:
        notifications.push_site_notification(db, user, "class", title, body, "/classes")
    number = user.mobile if user is not None else student.mobile
    if not number:
        return True
    sent = db.scalar(select(func.count(SmsLog.id)).where(
        SmsLog.sender_id == coach.user_id, SmsLog.created_at >= utcnow() - timedelta(days=1)
    )) or 0
    if sent >= get_settings().coach_daily_sms_limit:
        return False
    notifications.send_sms(db, number, body, sender_id=coach.user_id)
    return True


def _class_text(coach: CoachProfile, k: CoachClass, weeks: int = 1) -> str:
    where = f"، {k.location}" if k.location else ""
    if weeks > 1:
        start = naive_utc_to_tehran(k.start_at)
        weekday = FA_WEEKDAYS[to_jalali(start).weekday()]
        return (f"کلاس {FA_SPORT[k.sport]} شما با {coach.user.display_name}: {weekday}‌ها ساعت {format_shamsi_time(start)}، "
                f"{fa_digits(weeks)} جلسه از {format_shamsi_date(start, False)}{where}.")
    return f"کلاس {FA_SPORT[k.sport]} شما با {coach.user.display_name}: {class_when(k)}{where}."


def create_classes(
    db: Session, coach: CoachProfile, sport: str, day: date, minute_of_day: int, minutes: int, location: str,
    court_fee: int, note: str, seats: dict[int, int], weeks: int = 1, notify: bool = True,
) -> tuple[list[CoachClass], int]:
    """یک کلاس یا سری هفتگی؛ seats = {شناسه شاگرد: شهریه هر جلسه}. خروجی: کلاس‌ها و تعداد پیامک‌های نرفته.

    اگر حتی یک جلسه از سری تداخل داشته باشد هیچ‌کدام ثبت نمی‌شود تا برنامه نصفه نماند.
    """
    require_active(coach)
    if sport not in coach.sports:
        raise DomainError("این رشته در صفحه مربی شما نیست", 422)
    if not 1 <= weeks <= MAX_WEEKS:
        raise DomainError(f"تعداد هفته‌ها بین ۱ تا {MAX_WEEKS} است", 422)
    if not seats:
        raise DomainError("دست‌کم یک شاگرد را انتخاب کنید", 422)
    people = [get_student(db, coach, sid) for sid in seats]
    wallet_service.lock_rows(db, CoachProfile, [coach.id])  # دو ثبت هم‌زمان نباید روی هم بیفتند
    midnight = datetime(day.year, day.month, day.day, tzinfo=TEHRAN_TZ)
    series = secrets.token_hex(8) if weeks > 1 else None
    created = []
    for i in range(weeks):
        start = tehran_to_naive_utc(midnight + timedelta(days=7 * i, minutes=minute_of_day))
        end = start + timedelta(minutes=minutes)
        clash = _overlaps(db, coach, start, end)
        if clash:
            prefix = f"جلسه {fa_digits(i + 1)} " if weeks > 1 else "این ساعت "
            raise DomainError(prefix + clash, 422)
        klass = CoachClass(
            coach_id=coach.id, sport=sport, start_at=start, end_at=end, location=location, court_fee=court_fee,
            note=note, series=series, seats=[CoachClassStudent(student_id=p.id, fee=seats[p.id]) for p in people],
        )
        db.add(klass)
        db.flush()
        created.append(klass)
    missed = 0
    if notify and created[-1].start_at > utcnow():
        first = next(k for k in created if k.start_at > utcnow())
        text = _class_text(coach, first, sum(k.start_at > utcnow() for k in created))
        for p in people:
            missed += not _message(db, coach, p, "کلاس تازه برای شما ثبت شد", text, first)
    return created, missed


def get_class(db: Session, coach: CoachProfile, class_id: int, lock: bool = False) -> CoachClass:
    if lock:
        db.flush()
    klass = db.get(CoachClass, class_id, with_for_update=True, populate_existing=True) if lock else db.get(CoachClass, class_id)
    if klass is None or klass.coach_id != coach.id:
        raise DomainError("این کلاس پیدا نشد", 404)
    return klass


def cancel_class(db: Session, coach: CoachProfile, class_id: int, whole_series: bool = False) -> tuple[int, int]:
    """لغو یک جلسه یا همه جلسه‌های پیشِ رو در سری. مربی با اشتراک تمام‌شده هم باید بتواند لغو کند."""
    klass = get_class(db, coach, class_id, lock=True)
    if klass.status == "cancelled":
        raise DomainError("این کلاس قبلاً لغو شده است")
    targets = [klass]
    if whole_series and klass.series:
        targets = list(db.scalars(
            select(CoachClass).where(CoachClass.coach_id == coach.id, CoachClass.series == klass.series,
                                     CoachClass.status == "scheduled", CoachClass.start_at >= klass.start_at)
            .order_by(CoachClass.start_at).with_for_update()
        ))
    for k in targets:
        k.status = "cancelled"
    missed = 0
    if klass.start_at > utcnow():
        many = f" و {fa_digits(len(targets) - 1)} جلسه بعد از آن" if len(targets) > 1 else ""
        text = f"کلاس {class_when(klass)}{many} با {coach.user.display_name} لغو شد."
        for seat in klass.seats:
            missed += not _message(db, coach, seat.student, "کلاس شما لغو شد", text, klass)
    return len(targets), missed


def move_class(db: Session, coach: CoachProfile, class_id: int, day: date, minute_of_day: int, minutes: int, location: str) -> int:
    require_active(coach)
    klass = get_class(db, coach, class_id, lock=True)
    if klass.status == "cancelled" or klass.is_held:
        raise DomainError("فقط کلاسی که هنوز برگزار نشده جابه‌جا می‌شود")
    wallet_service.lock_rows(db, CoachProfile, [coach.id])
    start = tehran_to_naive_utc(datetime(day.year, day.month, day.day, tzinfo=TEHRAN_TZ) + timedelta(minutes=minute_of_day))
    if start <= utcnow():
        raise DomainError("زمان تازه باید در آینده باشد", 422)
    end = start + timedelta(minutes=minutes)
    clash = _overlaps(db, coach, start, end, skip_id=klass.id)
    if clash:
        raise DomainError("این ساعت " + clash, 422)
    if (klass.start_at, klass.end_at, klass.location) == (start, end, location):
        return 0
    before = class_when(klass)
    klass.start_at, klass.end_at, klass.location, klass.reminder_sent = start, end, location, False
    text = f"زمان یا محل کلاس شما با {coach.user.display_name} عوض شد. قبلاً: {before}. حالا: {class_when(klass)}{'، ' + location if location else ''}."
    return sum(not _message(db, coach, s.student, "زمان کلاس عوض شد", text, klass) for s in klass.seats)


def save_attendance(db: Session, coach: CoachProfile, class_id: int, rows: dict[int, tuple[bool, int]], court_fee: int) -> None:
    """حضور و شهریه هر شاگرد؛ rows = {شناسه شاگرد: (حاضر، شهریه)}"""
    require_active(coach)
    klass = get_class(db, coach, class_id, lock=True)
    if klass.status == "cancelled":
        raise DomainError("این کلاس لغو شده است")
    for seat in klass.seats:
        if seat.student_id in rows:
            seat.present, seat.fee = rows[seat.student_id]
    klass.court_fee = court_fee


def classes_between(db: Session, coach: CoachProfile, start: datetime, end: datetime, scheduled_only: bool = False) -> list[CoachClass]:
    stmt = select(CoachClass).where(CoachClass.coach_id == coach.id, CoachClass.start_at >= start, CoachClass.start_at < end)
    if scheduled_only:
        stmt = stmt.where(CoachClass.status == "scheduled")
    return list(db.scalars(
        stmt.options(selectinload(CoachClass.seats).selectinload(CoachClassStudent.student)).order_by(CoachClass.start_at)
    ))


def my_classes(db: Session, user: User, upcoming: bool = True, limit: int = 60) -> list[CoachClass]:
    """کلاس‌هایی که این کاربر شاگرد آن‌هاست."""
    now = utcnow()
    stmt = (
        select(CoachClass).join(CoachClassStudent, CoachClassStudent.class_id == CoachClass.id)
        .join(CoachStudent, CoachStudent.id == CoachClassStudent.student_id)
        .where(_is_students_user(user), CoachClass.end_at > now if upcoming else CoachClass.end_at <= now)
        .options(selectinload(CoachClass.coach).selectinload(CoachProfile.user)).distinct()
    )
    if upcoming:
        stmt = stmt.where(CoachClass.status == "scheduled").order_by(CoachClass.start_at)
    else:
        stmt = stmt.order_by(CoachClass.start_at.desc())
    return list(db.scalars(stmt.limit(limit)))


def send_reminders(db: Session) -> int:
    """یادآوری کلاس، هم‌زمان با یادآوری بازی‌ها."""
    now = utcnow()
    due = list(db.scalars(
        select(CoachClass).where(
            CoachClass.status == "scheduled", CoachClass.reminder_sent.is_(False), CoachClass.start_at > now,
            CoachClass.start_at <= now + timedelta(hours=get_settings().reminder_hours_before),
        ).with_for_update(skip_locked=True).execution_options(populate_existing=True)
    ))
    for k in due:
        k.reminder_sent = True
        names = "، ".join(s.student.name for s in k.seats)
        notifications.push_site_notification(
            db, k.coach.user, "class", f"یادآوری کلاس با {names}"[:160], class_when(k), f"/coach/classes/{k.id}"
        )
        for seat in k.seats:
            _message(db, k.coach, seat.student, "یادآوری کلاس", "یادآوری: " + _class_text(k.coach, k), k)
    return len(due)


# ---------------------------------------------------------------- دفتر حساب ماهانه

def month_range(year: int, month: int) -> tuple[date, date]:
    """روز اول این ماه شمسی و ماه بعد، به میلادی."""
    first = jdatetime.date(year, month, 1)
    after = jdatetime.date(year + 1, 1, 1) if month == 12 else jdatetime.date(year, month + 1, 1)
    return first.togregorian(), after.togregorian()


def add_entry(db: Session, coach: CoachProfile, kind: str, amount: int, on: date, note: str, student: CoachStudent | None) -> CoachEntry:
    require_active(coach)
    if kind == "received" and student is None:
        raise DomainError("مشخص کنید از کدام شاگرد دریافت کرده‌اید", 422)
    row = CoachEntry(coach_id=coach.id, kind=kind, amount=amount, on_date=on, note=note,
                     student_id=student.id if student and kind == "received" else None)
    db.add(row)
    db.flush()
    return row


def delete_entry(db: Session, coach: CoachProfile, entry_id: int) -> None:
    row = db.get(CoachEntry, entry_id)
    if row is None or row.coach_id != coach.id:
        raise DomainError("این ردیف پیدا نشد", 404)
    db.delete(row)


def monthly_accounts(db: Session, coach: CoachProfile, year: int, month: int) -> dict:
    """حساب یک ماه شمسی: کلاس‌های برگزارشده، ساعت و هزینه زمین، دریافتی‌ها، هزینه‌ها و خالص."""
    first, after = month_range(year, month)
    start, end = (tehran_to_naive_utc(datetime(d.year, d.month, d.day)) for d in (first, after))
    held = [k for k in classes_between(db, coach, start, end, scheduled_only=True) if k.is_held]
    entries = list(db.scalars(
        select(CoachEntry).where(CoachEntry.coach_id == coach.id, CoachEntry.on_date >= first, CoachEntry.on_date < after)
        .options(selectinload(CoachEntry.student)).order_by(CoachEntry.on_date.desc(), CoachEntry.id.desc())
    ))
    received = sum(e.amount for e in entries if e.kind == "received")
    other = sum(e.amount for e in entries if e.kind == "expense")
    courts = sum(k.court_fee for k in held)
    owed = balances(db, coach)
    return {
        "held": list(reversed(held)), "entries": entries, "sessions": len(held),
        "minutes": sum(k.minutes for k in held), "fees": sum(s.fee for k in held for s in k.seats),
        "received": received, "courts": courts, "other": other, "net": received - courts - other,
        "debt": sum(v for v in owed.values() if v > 0),
    }
