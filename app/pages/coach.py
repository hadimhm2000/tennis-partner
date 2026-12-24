"""میز کار مربی — صفحه مربی، شاگردها، کلاس‌ها، دفتر حساب و اشتراک."""
import csv
import io
from datetime import datetime, timedelta

from fastapi import Form, Request
from fastapi.responses import Response

from app.config import get_settings
from app.db import DbSession, Session
from app.models import User
from app.pages.common import (
    CurrentUser,
    FormData,
    FormError,
    field_errors,
    page_router,
    read_choice,
    read_int,
    read_price,
    read_text,
)
from app.services import chat, coaching
from app.services import payments as payments_service
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.ui import redirect, render
from app.utils.format import FA_CLASS_FORMAT, FA_SPORT, fa_digits
from app.utils.tz import (
    FA_MONTHS,
    format_shamsi_date,
    naive_utc_to_tehran,
    parse_date_or_none,
    tehran_now,
    tehran_to_naive_utc,
    to_jalali,
    utcnow,
)

router = page_router()
settings = get_settings()
DURATIONS = (30, 45, 60, 75, 90, 120)


def _missed_note(missed: int) -> str:
    return f" سقف پیامک امروز پر شده و {fa_digits(missed)} پیامک نرفت؛ به آن شاگردها خودتان خبر بدهید." if missed else ""


# ---------------------------------------------------------------- نمای کلی

@router.get("/coach")
def dashboard(request: Request, db: Session = DbSession, user: User = CurrentUser):
    coach = user.coach_profile
    if coach is None:
        return render(
            request, "coach_intro.html", db=db, user=user, trial_days=settings.coach_trial_days,
            monthly=settings.coach_monthly_price, yearly=settings.coach_yearly_price,
        )
    now = tehran_now()
    today = tehran_to_naive_utc(datetime(now.year, now.month, now.day))
    week = coaching.classes_between(db, coach, today, today + timedelta(days=7), scheduled_only=True)
    by_day: dict = {}
    for k in week:
        by_day.setdefault(naive_utc_to_tehran(k.start_at).date(), []).append(k)
    j = to_jalali(now)
    people = coaching.students(db, coach, active_only=True)
    owed = coaching.balances(db, coach)
    return render(
        request, "coach.html", db=db, user=user, coach=coach, by_day=by_day, students=people,
        accounts=coaching.monthly_accounts(db, coach, j.year, j.month), month=FA_MONTHS[j.month - 1],
        debtors=sorted(((s, owed[s.id]) for s in people if owed.get(s.id, 0) > 0), key=lambda x: -x[1])[:4],
        messages=[i for i in chat.inbox(db, user) if i["as_coach"] and i["unread"]][:3],
        days_left=max(0, (coach.active_until - utcnow()).days),
    )


# ---------------------------------------------------------------- صفحه مربی

def _profile_page(request, db, user, form=None, errors=None, status=200):
    coach = user.coach_profile
    if form is None:
        form = {
            "sports": coach.sports if coach else ["tennis"], "formats": coach.formats if coach else ["private"],
            "years_experience": coach.years_experience if coach else "", "location": coach.location if coach else "یزد",
            "bio": coach.bio if coach else "", "price_mode": "fixed" if coach and coach.session_price else "negotiable" if coach else "fixed",
            "session_price": coach.session_price if coach else "", "is_listed": coach.is_listed if coach else True,
        }
    return render(
        request, "coach_profile.html", db=db, user=user, coach=coach, form=form, errors=errors or {}, status_code=status,
        trial_days=settings.coach_trial_days, monthly=settings.coach_monthly_price,
    )


@router.get("/coach/profile")
def profile_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _profile_page(request, db, user)


@router.post("/ui/coach/profile")
def profile_save(
    request: Request, db: Session = DbSession, user: User = CurrentUser,
    sports: list[str] = Form([]), formats: list[str] = Form([]), years_experience: str = Form(""),
    location: str = Form(""), bio: str = Form(""), price_mode: str = Form(""), session_price: str = Form(""),
    is_listed: bool = Form(False),
):
    form = {"sports": sports, "formats": formats, "years_experience": years_experience, "location": location,
            "bio": bio, "price_mode": price_mode, "session_price": session_price, "is_listed": is_listed}
    try:
        chosen = [s for s in FA_SPORT if s in sports]
        kinds = [k for k in FA_CLASS_FORMAT if k in formats]
        if not chosen:
            raise FormError("sports", "دست‌کم یک رشته را انتخاب کنید")
        if not kinds:
            raise FormError("formats", "دست‌کم یک نوع کلاس را انتخاب کنید")
        read_choice(price_mode, "price_mode", ("fixed", "negotiable"), "مشخص کنید قیمت ثابت است یا توافقی")
        values = {
            "sports_csv": f",{','.join(chosen)},", "formats_csv": f",{','.join(kinds)},",
            "years_experience": read_int(years_experience or "0", "years_experience", "سال‌های سابقه", 0, 70),
            "location": read_text(location, "location", "محل تمرین", 160, required=True),
            "bio": read_text(bio, "bio", "متن معرفی", 2000),
            "session_price": read_price(session_price, "session_price", "قیمت هر جلسه") if price_mode == "fixed" else None,
        }
        coach = user.coach_profile
        if coach is None:
            coaching.create_profile(db, user, **values)
        else:
            for key, value in {**values, "is_listed": is_listed}.items():
                setattr(coach, key, value)
    except DomainError as exc:
        db.rollback()
        return _profile_page(request, db, user, form, field_errors(exc, "sports"), 422)
    if coach is None:
        return redirect("/coach", ok=f"صفحه مربی شما ساخته شد و {fa_digits(settings.coach_trial_days)} روز رایگان است.")
    return redirect("/coach/profile", ok="صفحه مربی ذخیره شد.")


# ---------------------------------------------------------------- شاگردها

def _students_page(request, db, user, form=None, errors=None, status=200):
    coach = coaching.get_coach(db, user)
    return render(
        request, "coach_students.html", db=db, user=user, coach=coach, students=coaching.students(db, coach),
        balances=coaching.balances(db, coach), form=form or {}, errors=errors or {}, status_code=status,
    )


@router.get("/coach/students")
def students_page(request: Request, db: Session = DbSession, user: User = CurrentUser, chat_id: str = ""):
    form = {}
    if chat_id.isascii() and chat_id.isdigit():  # از دکمه «افزودن به شاگردها» در گفت‌وگو
        conv = chat.get(db, user, int(chat_id))
        if conv.coach.user_id == user.id:
            form = {"chat_id": conv.id, "name": conv.user.display_name, "mobile": conv.user.mobile if conv.shares_mobile else ""}
    return _students_page(request, db, user, form)


def _student_values(name: str, mobile: str, session_price: str, note: str) -> dict:
    return {
        "name": read_text(name, "name", "نام شاگرد", 120, required=True), "mobile": mobile,
        "session_price": read_price(session_price, "session_price", "شهریه هر جلسه") if session_price.strip() else None,
        "note": read_text(note, "note", "یادداشت", 500),
    }


@router.post("/ui/coach/students")
def student_add(
    request: Request, db: Session = DbSession, user: User = CurrentUser, name: str = Form(""), mobile: str = Form(""),
    session_price: str = Form(""), note: str = Form(""), chat_id: str = Form(""),
):
    try:
        coach = coaching.get_coach(db, user)
        linked = None
        if chat_id.isascii() and chat_id.isdigit():
            conv = chat.get(db, user, int(chat_id))
            linked = conv.user if conv.coach_id == coach.id else None
        student = coaching.save_student(db, coach, **_student_values(name, mobile, session_price, note), user=linked)
    except DomainError as exc:
        db.rollback()
        form = {"name": name, "mobile": mobile, "session_price": session_price, "note": note, "chat_id": chat_id}
        return _students_page(request, db, user, form, field_errors(exc, "mobile"), 422)
    return redirect(f"/coach/students/{student.id}", ok=f"{student.name} به شاگردها اضافه شد.")


def _student_page(request, db, user, student_id, form=None, errors=None, status=200):
    coach = coaching.get_coach(db, user)
    student = coaching.get_student(db, coach, student_id)
    return render(
        request, "coach_student.html", db=db, user=user, coach=coach, s=student,
        history=coaching.student_history(db, student), balance=coaching.balances(db, coach).get(student.id, 0),
        form=form or {"name": student.name, "mobile": student.mobile or "", "session_price": student.session_price or "", "note": student.note},
        errors=errors or {}, status_code=status, today=tehran_now().date(), pay_days=_past_days(),
    )


@router.get("/coach/students/{student_id}")
def student_page(student_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _student_page(request, db, user, student_id)


@router.post("/ui/coach/students/{student_id}")
def student_save(
    student_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser, name: str = Form(""),
    mobile: str = Form(""), session_price: str = Form(""), note: str = Form(""),
):
    try:
        coach = coaching.get_coach(db, user)
        student = coaching.get_student(db, coach, student_id)
        coaching.save_student(db, coach, **_student_values(name, mobile, session_price, note), student=student)
    except DomainError as exc:
        if exc.status_code == 404:
            raise
        db.rollback()
        form = {"name": name, "mobile": mobile, "session_price": session_price, "note": note}
        return _student_page(request, db, user, student_id, form, field_errors(exc, "mobile"), 422)
    return redirect(f"/coach/students/{student_id}", ok="اطلاعات شاگرد ذخیره شد.")


@router.post("/ui/coach/students/{student_id}/archive")
def student_archive(student_id: int, db: Session = DbSession, user: User = CurrentUser):
    """شاگرد حذف نمی‌شود چون حساب و سابقه‌اش لازم است؛ فقط از فهرست انتخاب کلاس بیرون می‌رود."""
    student = coaching.get_student(db, coaching.get_coach(db, user), student_id)
    student.is_active = not student.is_active
    return redirect(f"/coach/students/{student_id}", ok="شاگرد دوباره فعال شد." if student.is_active else "شاگرد بایگانی شد. سابقه و حسابش می‌ماند.")


# ---------------------------------------------------------------- کلاس‌ها

def _days(back: int = 14, ahead: int = 60) -> list:
    today = tehran_now().date()
    return [today + timedelta(days=i) for i in range(-back, ahead + 1)]


def _past_days(back: int = 60) -> list:
    today = tehran_now().date()
    return [today - timedelta(days=i) for i in range(back + 1)]


def _read_time(date: str, hour: str, minute: str, minutes: str) -> tuple:
    day = parse_date_or_none(date)
    if day is None:
        raise FormError("date", "روز کلاس را انتخاب کنید")
    h, m = read_int(hour, "hour", "ساعت", 0, 23), read_int(minute, "hour", "دقیقه", 0, 59)
    length = read_int(minutes, "minutes", "مدت کلاس", min(DURATIONS), 300)
    return day, h * 60 + m, length


def _class_new_page(request, db, user, form, errors=None, status=200):
    coach = coaching.get_coach(db, user)
    coaching.require_active(coach)
    return render(
        request, "coach_class_new.html", db=db, user=user, coach=coach, students=coaching.students(db, coach, active_only=True),
        days=_days(), durations=DURATIONS, max_weeks=coaching.MAX_WEEKS, form=form, errors=errors or {}, status_code=status,
    )


@router.get("/coach/classes/new")
def class_new(request: Request, db: Session = DbSession, user: User = CurrentUser, student: str = ""):
    coach = coaching.get_coach(db, user)
    return _class_new_page(request, db, user, {
        "date": (tehran_now().date() + timedelta(days=1)).isoformat(), "hour": "17", "minute": "0", "minutes": "60",
        "location": coach.location, "weeks": "1", "students": [student], "notify": True, "sport": coach.sports[0],
    })


@router.post("/ui/coach/classes")
def class_create(request: Request, db: Session = DbSession, user: User = CurrentUser, data=FormData):
    form = {k: v for k, v in data.items()}
    form.update(students=data.getlist("students"), notify=data.get("notify") == "true")
    get = lambda key, default="": data.get(key, default)  # noqa: E731
    try:
        coach = coaching.get_coach(db, user)
        day, start, length = _read_time(get("date"), get("hour"), get("minute", "0"), get("minutes"))
        seats = {}
        for raw in form["students"]:
            student = coaching.get_student(db, coach, int(raw) if raw.isascii() and raw.isdigit() else 0)
            fee = get(f"fee_{student.id}").strip()
            seats[student.id] = read_int(fee, "students", f"شهریه {student.name}", 0, 1_000_000_000) if fee else 0
        if not seats:
            raise FormError("students", "دست‌کم یک شاگرد را انتخاب کنید")
        created, missed = coaching.create_classes(
            db, coach, read_choice(get("sport"), "sport", FA_SPORT, "رشته را انتخاب کنید"), day, start, length,
            read_text(get("location"), "location", "زمین", 160, required=True),
            read_int(get("court_fee") or "0", "court_fee", "هزینه زمین", 0, 1_000_000_000),
            read_text(get("note"), "note", "یادداشت", 500), seats,
            weeks=read_int(get("weeks", "1"), "weeks", "تعداد هفته‌ها", 1, coaching.MAX_WEEKS), notify=form["notify"],
        )
    except DomainError as exc:
        if exc.status_code in (402, 404):
            raise
        db.rollback()
        return _class_new_page(request, db, user, form, field_errors(exc, "date"), 422)
    many = f"{fa_digits(len(created))} جلسه ثبت شد." if len(created) > 1 else "کلاس ثبت شد."
    return redirect(f"/coach/classes/{created[0].id}", ok=many + _missed_note(missed))


def _class_page(request, db, user, class_id, form=None, errors=None, status=200):
    coach = coaching.get_coach(db, user)
    k = coaching.get_class(db, coach, class_id)
    local = naive_utc_to_tehran(k.start_at)
    return render(
        request, "coach_class.html", db=db, user=user, coach=coach, k=k, when=coaching.class_when(k), days=_days(0),
        durations=sorted({*DURATIONS, k.minutes}), form=form or {
            "date": local.date().isoformat(), "hour": str(local.hour), "minute": str(local.minute),
            "minutes": str(k.minutes), "location": k.location,
        }, errors=errors or {}, status_code=status,
    )


@router.get("/coach/classes/{class_id}")
def class_page(class_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser):
    return _class_page(request, db, user, class_id)


@router.post("/ui/coach/classes/{class_id}/move")
def class_move(
    class_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser, date: str = Form(""),
    hour: str = Form(""), minute: str = Form("0"), minutes: str = Form(""), location: str = Form(""),
):
    try:
        coach = coaching.get_coach(db, user)
        day, start, length = _read_time(date, hour, minute, minutes)
        missed = coaching.move_class(db, coach, class_id, day, start, length, read_text(location, "location", "زمین", 160, required=True))
    except DomainError as exc:
        if exc.status_code in (402, 404):
            raise
        db.rollback()
        form = {"date": date, "hour": hour, "minute": minute, "minutes": minutes, "location": location}
        return _class_page(request, db, user, class_id, form, field_errors(exc, "date"), 422)
    return redirect(f"/coach/classes/{class_id}", ok="تغییر کلاس ذخیره شد و به شاگردها خبر دادیم." + _missed_note(missed))


@router.post("/ui/coach/classes/{class_id}/cancel")
def class_cancel(class_id: int, db: Session = DbSession, user: User = CurrentUser, series: bool = Form(False)):
    count, missed = coaching.cancel_class(db, coaching.get_coach(db, user), class_id, whole_series=series)
    text = f"{fa_digits(count)} جلسه لغو شد." if count > 1 else "کلاس لغو شد."
    return redirect("/coach", ok=text + _missed_note(missed))


@router.post("/ui/coach/classes/{class_id}/attendance")
def class_attendance(class_id: int, db: Session = DbSession, user: User = CurrentUser, data=FormData):
    coach = coaching.get_coach(db, user)
    k = coaching.get_class(db, coach, class_id)
    rows = {
        s.student_id: (
            data.get(f"present_{s.student_id}") == "true",
            read_int(data.get(f"fee_{s.student_id}") or "0", "fee", f"شهریه {s.student.name}", 0, 1_000_000_000),
        ) for s in k.seats
    }
    court_fee = read_int(data.get("court_fee") or "0", "court_fee", "هزینه زمین", 0, 1_000_000_000)
    coaching.save_attendance(db, coach, class_id, rows, court_fee)
    return redirect(f"/coach/classes/{class_id}", ok="حضور و حساب این جلسه ذخیره شد.")


# ---------------------------------------------------------------- دفتر حساب

def _month(raw: str) -> tuple[int, int]:
    """«1405-10» → (۱۴۰۵، ۱۰)؛ ورودی نادرست یعنی ماه جاری."""
    now = to_jalali(tehran_now())
    try:
        year, month = (int(x) for x in raw.split("-"))
    except ValueError:
        return now.year, now.month
    return (year, month) if 1390 <= year <= now.year + 1 and 1 <= month <= 12 else (now.year, now.month)


def _accounting_page(request, db, user, month="", form=None, errors=None, status=200):
    coach = coaching.get_coach(db, user)
    year, m = _month(month)
    before = (year - 1, 12) if m == 1 else (year, m - 1)
    after = (year + 1, 1) if m == 12 else (year, m + 1)
    owed = coaching.balances(db, coach)
    return render(
        request, "coach_accounting.html", db=db, user=user, coach=coach, a=coaching.monthly_accounts(db, coach, year, m),
        title=f"{FA_MONTHS[m - 1]} {year}", month=f"{year}-{m}", prev=f"{before[0]}-{before[1]}", next=f"{after[0]}-{after[1]}",
        students=coaching.students(db, coach), owed=owed, days=_past_days(), form=form or {}, errors=errors or {}, status_code=status,
    )


@router.get("/coach/accounting")
def accounting_page(request: Request, db: Session = DbSession, user: User = CurrentUser, month: str = ""):
    return _accounting_page(request, db, user, month)


@router.post("/ui/coach/entries")
def entry_add(
    request: Request, db: Session = DbSession, user: User = CurrentUser, kind: str = Form(""), amount: str = Form(""),
    on: str = Form(""), student: str = Form(""), note: str = Form(""), month: str = Form(""), back: str = Form(""),
):
    try:
        coach = coaching.get_coach(db, user)
        read_choice(kind, "kind", ("received", "expense"), "دریافتی یا هزینه را انتخاب کنید")
        who = coaching.get_student(db, coach, int(student)) if student.isascii() and student.isdigit() else None
        day = parse_date_or_none(on)
        if day is None or day > tehran_now().date():
            raise FormError("on", "تاریخ را انتخاب کنید")
        if kind == "received" and who is None:
            raise FormError("student", "مشخص کنید از کدام شاگرد دریافت کرده‌اید")
        coaching.add_entry(db, coach, kind, read_int(amount, "amount", "مبلغ", 1, 10_000_000_000), day,
                           read_text(note, "note", "توضیح", 200), who)
    except DomainError as exc:
        if exc.status_code in (402, 404):
            raise
        db.rollback()
        form = {"kind": kind, "amount": amount, "on": on, "student": student, "note": note}
        return _accounting_page(request, db, user, month, form, field_errors(exc, "amount"), 422)
    target = f"/coach/students/{who.id}" if back == "student" and who else f"/coach/accounting?month={'%s-%s' % _month(month)}"
    return redirect(target, ok="ثبت شد.")


@router.post("/ui/coach/entries/{entry_id}/delete")
def entry_delete(entry_id: int, db: Session = DbSession, user: User = CurrentUser, month: str = Form("")):
    coaching.delete_entry(db, coaching.get_coach(db, user), entry_id)
    return redirect(f"/coach/accounting?month={'%s-%s' % _month(month)}", ok="ردیف حذف شد.")


@router.get("/coach/accounting.csv")
def accounting_csv(db: Session = DbSession, user: User = CurrentUser, month: str = ""):
    """خروجی اکسل همان ماه. خانه‌هایی که با = + - @ شروع شوند خنثی می‌شوند تا اکسل آن‌ها را فرمول نخواند."""
    coach = coaching.get_coach(db, user)
    year, m = _month(month)
    data = coaching.monthly_accounts(db, coach, year, m)

    def safe(text: str) -> str:
        return "'" + text if text[:1] in ("=", "+", "-", "@", "\t") else text

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["تاریخ", "نوع", "شاگرد", "شرح", "مدت (دقیقه)", "شهریه", "دریافتی", "هزینه"])
    for k in data["held"]:
        day = format_shamsi_date(naive_utc_to_tehran(k.start_at), False)
        for i, s in enumerate(k.seats):
            w.writerow([day, "کلاس", safe(s.student.name), safe(k.location) + ("" if s.present else "، غایب"),
                        k.minutes if i == 0 else "", s.fee, "", k.court_fee if i == 0 else ""])
    for e in data["entries"]:
        received = e.kind == "received"
        w.writerow([format_shamsi_date(e.on_date, False), "دریافتی" if received else "هزینه", safe(e.student.name) if e.student else "",
                    safe(e.note), "", "", e.amount if received else "", "" if received else e.amount])
    w.writerow([])
    w.writerow(["جمع", "", "", "", data["minutes"], data["fees"], data["received"], data["courts"] + data["other"]])
    return Response(
        "\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="coach-{year}-{m:02d}.csv"', "Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------- اشتراک

@router.get("/coach/subscription")
def subscription_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    coach = coaching.get_coach(db, user)
    return render(
        request, "coach_subscription.html", db=db, user=user, coach=coach, history=coaching.subscriptions(db, coach),
        wallet=wallet_service.ensure_wallet(db, user), monthly=settings.coach_monthly_price, yearly=settings.coach_yearly_price,
        min_topup=settings.min_topup, in_trial=coach.is_active and coach.active_until == coach.trial_ends_at,
    )


@router.post("/ui/coach/subscription")
def subscription_buy(db: Session = DbSession, user: User = CurrentUser, plan: str = Form(""), until: str = Form("")):
    coach = coaching.get_coach(db, user)
    amount = coaching.plan_price(plan)
    if until != coach.active_until.isoformat():  # دو کلیک یا صفحه کهنه نباید دو بار پول کم کند
        return redirect("/coach/subscription", warn="اشتراک شما همین حالا تغییر کرده است. تاریخ تازه را ببینید و اگر لازم بود دوباره بخرید.")
    balance = wallet_service.ensure_wallet(db, user).balance
    if balance < amount:
        _, url = payments_service.start_payment(
            db, user, max(amount - balance, settings.min_topup), purpose="subscription", plan=plan
        )
        return redirect(url)
    sub = coaching.buy_subscription(db, user, plan)
    return redirect("/coach/subscription", ok=f"اشتراک تا {format_shamsi_date(naive_utc_to_tehran(sub.ends_at))} فعال شد.")
