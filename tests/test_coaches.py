"""مربیان: ماه رایگان، اشتراک، شاگردها، کلاس‌ها و تداخل، خبر به شاگرد، دفتر حساب، پیام‌ها و دسترسی‌ها."""
from datetime import timedelta

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.models import CoachClass, CoachProfile, CoachStudent, Conversation, Message, SiteNotification, SmsLog, utcnow
from app.services import booking as booking_service
from app.services import chat, coaching, maintenance
from app.services.errors import DomainError
from app.utils.tz import naive_utc_to_tehran, next_days, tehran_now, to_jalali

from .conftest import assert_money_consistent, give, make_partner, make_user, platform_balance, user_balance, utc_slot, wide_window
from .test_regressions import balance, browser, pay

VALUES = dict(sports_csv=",tennis,paddle,", formats_csv=",private,", years_experience=5, location="یزد", bio="", session_price=500_000)


@pytest.fixture()
def school(db):
    from types import SimpleNamespace

    coach_user, player = make_user(db, name="سارا محمدی"), make_user(db, name="مینا احدی")
    coach = coaching.create_profile(db, coach_user, **VALUES)
    outsider = coaching.save_student(db, coach, "امید حسینی", "۰۹۳۵۰۰۰۰۰۱۱", 400_000, "")
    member = coaching.save_student(db, coach, "مینا", player.mobile, None, "")
    db.commit()
    return SimpleNamespace(db=db, user=coach_user, coach=coach, player=player, outsider=outsider, member=member)


def tomorrow(n=1):
    return next_days(n + 1)[n]


def add(s, day=None, start=17 * 60, minutes=60, seats=None, **kw):
    return coaching.create_classes(s.db, s.coach, "tennis", day or tomorrow(), start, minutes, "زمین ۲", kw.pop("court_fee", 0), "",
                                   seats or {s.outsider.id: 400_000}, **kw)


def expire(s):
    s.coach.active_until = utcnow() - timedelta(minutes=1)
    s.db.commit()


# ---------------------------------------------------------------- اشتراک

def test_first_month_is_free_then_page_closes_but_data_stays(school):
    s = school
    left = s.coach.active_until - utcnow()
    assert timedelta(days=29, hours=23) < left <= timedelta(days=30)
    assert "سارا محمدی" in browser().get("/coaches").text
    add(s)
    expire(s)
    assert "سارا محمدی" not in browser().get("/coaches").text
    assert browser().get(f"/coaches/{s.coach.id}").status_code == 404
    c = browser(s.user)
    for url in ("/coach", "/coach/students", f"/coach/students/{s.outsider.id}", "/coach/accounting", "/coach/subscription", "/coach/accounting.csv"):
        assert c.get(url).status_code == 200, url
    with pytest.raises(DomainError) as e:
        add(s, day=tomorrow(3))
    assert e.value.status_code == 402
    c.post("/ui/coach/students", data={"name": "تازه", "mobile": "09350000099"})
    with SessionLocal() as x:
        assert x.query(CoachStudent).count() == 2


def test_trial_cannot_be_restarted(school):
    expire(school)
    c = browser(school.user)
    c.post("/ui/coach/profile", data={"sports": "tennis", "formats": "private", "location": "یزد", "price_mode": "negotiable"})
    with SessionLocal() as x:
        coach = x.query(CoachProfile).one()
        assert not coach.is_active and coach.session_price is None


@pytest.mark.parametrize("plan,price,days", [("monthly", 1_000_000, 30), ("yearly", 10_000_000, 365)])
def test_buying_extends_from_current_end_and_money_adds_up(school, plan, price, days):
    s = school
    give(s.db, s.user, 12_000_000)
    end = s.coach.active_until
    c = browser(s.user)
    data = {"plan": plan, "until": end.isoformat()}
    assert c.post("/ui/coach/subscription", data=data).status_code == 303
    c.post("/ui/coach/subscription", data=data)  # کلیک دوم با همان صفحه
    s.db.expire_all()
    assert s.coach.active_until == end + timedelta(days=days)
    assert balance(s.user) == 12_000_000 - price and platform_balance(s.db) == price
    assert_money_consistent(s.db)


def test_expired_subscription_restarts_from_now_and_gateway_completes_it(school):
    s = school
    give(s.db, s.user, 300_000)
    expire(s)
    c = browser(s.user)
    r = c.post("/ui/coach/subscription", data={"plan": "monthly", "until": s.coach.active_until.isoformat()})
    r = pay(c, r)
    assert r.headers["location"] == "/coach/subscription"
    s.db.expire_all()
    assert timedelta(days=29, hours=23) < s.coach.active_until - utcnow() <= timedelta(days=30)
    assert user_balance(s.db, s.user) == 0
    assert_money_consistent(s.db)


def test_unknown_plan_or_empty_wallet_changes_nothing(school):
    s = school
    end = s.coach.active_until
    with pytest.raises(DomainError):
        coaching.buy_subscription(s.db, s.user, "free")
    with pytest.raises(DomainError):
        coaching.buy_subscription(s.db, s.user, "yearly")
    assert s.coach.active_until == end


def test_expiry_notice_goes_once_per_period(school):
    s = school
    s.coach.active_until = s.coach.trial_ends_at = utcnow() + timedelta(days=2)
    s.db.commit()
    assert [coaching.notify_expiring(s.db) for _ in range(2)] == [1, 0]


# ---------------------------------------------------------------- کلاس‌ها

def test_weekly_series_and_one_message_per_student(school):
    s = school
    created, _ = add(s, weeks=4, seats={s.outsider.id: 400_000, s.member.id: 500_000})
    days = [naive_utc_to_tehran(k.start_at) for k in created]
    assert [(d.date() - days[0].date()).days for d in days] == [0, 7, 14, 21] and all((d.hour, d.minute) == (17, 0) for d in days)
    sms = s.db.query(SmsLog).all()
    assert sorted(m.recipient for m in sms) == sorted(["09350000011", s.player.mobile])
    assert "۴ جلسه" in sms[0].body and "سارا محمدی" in sms[0].body
    s.db.commit()
    assert "سارا محمدی" in browser(s.player).get("/classes").text
    assert s.db.query(SiteNotification).filter_by(user_id=s.player.id, kind="class").count() == 1


def test_overlap_blocks_whole_series_but_back_to_back_is_fine(school):
    s = school
    add(s, day=tomorrow(8), start=17 * 60)
    s.db.commit()
    with pytest.raises(DomainError) as e:
        add(s, day=tomorrow(1), start=17 * 60 + 30, weeks=3)
    assert "جلسه ۲" in e.value.message
    s.db.rollback()
    assert s.db.query(CoachClass).count() == 1
    add(s, day=tomorrow(8), start=18 * 60)
    add(s, day=tomorrow(8), start=16 * 60)


def test_overlap_with_accepted_partner_booking(school):
    s = school
    partner = make_partner(s.db)
    partner.user_id = s.user.id
    wide_window(s.db, partner)
    give(s.db, s.player, 1_000_000)
    b = booking_service.create_booking(s.db, s.player, partner, utc_slot(48))
    booking_service.accept_booking(s.db, s.user, b.id)
    local = naive_utc_to_tehran(b.start_at)
    with pytest.raises(DomainError) as e:
        add(s, day=local.date(), start=local.hour * 60 + 30)
    assert "بازی رزروشده" in e.value.message


def test_move_and_cancel_tell_students(school):
    s = school
    created, _ = add(s, weeks=3)
    coaching.move_class(s.db, s.coach, created[0].id, tomorrow(2), 10 * 60, 90, "زمین ۵")
    assert "عوض شد" in s.db.query(SmsLog).order_by(SmsLog.id.desc()).first().body and created[0].minutes == 90
    count, _ = coaching.cancel_class(s.db, s.coach, created[1].id, whole_series=True)
    assert count == 2 and [k.status for k in created] == ["scheduled", "cancelled", "cancelled"]
    assert "لغو شد" in s.db.query(SmsLog).order_by(SmsLog.id.desc()).first().body
    assert s.db.query(SmsLog).count() == 3


def test_past_class_is_recorded_without_message(school):
    s = school
    add(s, day=tehran_now().date() - timedelta(days=3))
    assert s.db.query(SmsLog).count() == 0


def test_reminder_once_and_daily_sms_cap(school, monkeypatch):
    s = school
    now = tehran_now() + timedelta(minutes=70)
    add(s, day=now.date(), start=now.hour * 60 + now.minute // 15 * 15, minutes=30, notify=False)
    s.db.commit()
    assert maintenance.run_maintenance(s.db)["reminders_sent"] == 1
    assert maintenance.run_maintenance(s.db)["reminders_sent"] == 0
    assert s.db.query(SmsLog).filter(SmsLog.body.like("یادآوری%")).count() == 1
    monkeypatch.setattr(get_settings(), "coach_daily_sms_limit", 1)
    _, missed = add(s, day=tomorrow(5))
    assert missed == 1 and s.db.query(SmsLog).count() == 1


# ---------------------------------------------------------------- دفتر حساب

def test_accounts_debt_prepayment_absence_and_court(school):
    s = school
    day = tehran_now().date() - timedelta(days=1)
    j = to_jalali(day)
    (held,), _ = add(s, day=day, minutes=90, court_fee=100_000, seats={s.outsider.id: 400_000, s.member.id: 500_000})
    add(s, day=tomorrow())  # کلاس آینده هنوز بدهی نمی‌سازد
    coaching.add_entry(s.db, s.coach, "received", 600_000, day, "", s.outsider)
    coaching.add_entry(s.db, s.coach, "expense", 50_000, day, "توپ", None)
    assert coaching.balances(s.db, s.coach) == {s.outsider.id: -200_000, s.member.id: 500_000}
    a = coaching.monthly_accounts(s.db, s.coach, j.year, j.month)
    assert (a["sessions"], a["minutes"], a["fees"], a["received"], a["courts"], a["other"], a["net"], a["debt"]) == (
        1, 90, 900_000, 600_000, 100_000, 50_000, 450_000, 500_000)
    coaching.save_attendance(s.db, s.coach, held.id, {s.member.id: (False, 0)}, 120_000)
    assert coaching.balances(s.db, s.coach)[s.member.id] == 0
    s.db.commit()
    page = browser(s.user).get(f"/coach/accounting?month={j.year}-{j.month}").text
    assert "۴۳۰٬۰۰۰ تومان" in page


def test_month_boundaries_cover_leap_and_new_year():
    for year, month, length in [(1403, 12, 30), (1404, 12, 29), (1405, 6, 31), (1405, 7, 30)]:
        first, after = coaching.month_range(year, month)
        assert (after - first).days == length


def test_csv_neutralises_formulas(school):
    s = school
    coaching.save_student(s.db, s.coach, '=HYPERLINK("x")', s.outsider.mobile, None, "", student=s.outsider)
    add(s, day=tehran_now().date() - timedelta(days=1))
    s.db.commit()
    j = to_jalali(tehran_now().date() - timedelta(days=1))
    r = browser(s.user).get(f"/coach/accounting.csv?month={j.year}-{j.month}")
    assert r.content.startswith(b"\xef\xbb\xbf") and "'=HYPERLINK" in r.text and ",\"=HYPER" not in r.text


# ---------------------------------------------------------------- دسترسی

def test_coaches_cannot_touch_each_others_data(school):
    s = school
    (k,), _ = add(s)
    entry = coaching.add_entry(s.db, s.coach, "received", 1000, tehran_now().date(), "", s.outsider)
    other = make_user(s.db, name="مربی دیگر")
    coaching.create_profile(s.db, other, **VALUES)
    s.db.commit()
    c = browser(other)
    assert c.get(f"/coach/classes/{k.id}").status_code == 404 == c.get(f"/coach/students/{s.outsider.id}").status_code
    for url, data in [
        (f"/ui/coach/classes/{k.id}/cancel", {}), (f"/ui/coach/classes/{k.id}/attendance", {"court_fee": "9"}),
        (f"/ui/coach/entries/{entry.id}/delete", {}), (f"/ui/coach/students/{s.outsider.id}", {"name": "هک", "mobile": "09350000011"}),
        (f"/ui/coach/students/{s.outsider.id}/archive", {}),
        ("/ui/coach/classes", {"students": s.outsider.id, "date": tomorrow(4).isoformat(), "hour": 10, "minutes": 60, "location": "x", "sport": "tennis"}),
        ("/ui/coach/entries", {"kind": "received", "student": s.outsider.id, "amount": 5, "on": tehran_now().date().isoformat()}),
    ]:
        c.post(url, data=data)
    s.db.expire_all()
    assert k.status == "scheduled" and s.outsider.name == "امید حسینی" and s.outsider.is_active
    assert s.db.query(CoachClass).count() == 1 and len(coaching.balances(s.db, s.coach)) == 1


def test_everything_through_the_forms(school):
    s = school
    c = browser(s.user)
    r = c.post("/ui/coach/students", data={"name": "تارا", "mobile": "۰۹۳۵۰۰۰۰۰۱۲", "session_price": "۵۰۰٬۰۰۰"})
    sid = int(r.headers["location"].rsplit("/", 1)[1])
    assert 'id="err-mobile"' in c.post("/ui/coach/students", data={"name": "تکراری", "mobile": "09350000012"}).text
    base = {"date": tomorrow().isoformat(), "hour": "18", "minute": "30", "minutes": "90", "location": "زمین ۱", "sport": "tennis", "weeks": "2"}
    assert 'id="err-students"' in c.post("/ui/coach/classes", data=base).text
    r = c.post("/ui/coach/classes", data={**base, "students": sid, f"fee_{sid}": "۵۰۰٬۰۰۰", "court_fee": "100000", "notify": "true"})
    page = c.get(r.headers["location"]).text
    assert "ساعت ۱۸:۳۰ تا ۲۰:۰۰" in page and "تارا" in page and "۵۰۰" not in page.split("court_fee")[0].split("fee_")[0]
    assert 'id="err-date"' in c.post("/ui/coach/classes", data={**base, "students": sid}).text  # تداخل
    for url in ("/coach", "/coach/students", f"/coach/students/{sid}", "/coach/classes/new", "/coach/accounting?month=junk", "/coach/profile"):
        assert c.get(url).status_code == 200, url


# ---------------------------------------------------------------- پیام و نظر

def test_message_flow_privacy_and_share(school):
    s = school
    c, coach = browser(s.player), browser(s.user)
    r = c.post(f"/ui/coaches/{s.coach.id}/message", data={"body": "سلام <script>x</script>"})
    url = r.headers["location"]
    page = coach.get(url).text
    assert "<script>x" not in page and s.player.mobile not in page
    c.post(f"/ui{url}/share-mobile")
    assert s.player.mobile in coach.get(url).text
    coach.post(f"/ui{url}/share-mobile")  # مربی نمی‌تواند این را عوض کند
    assert s.player.mobile in coach.get(url).text
    coach.post(f"/ui{url}", data={"body": "سه‌شنبه خوب است"})
    assert c.get("/notifications/unread-count").json()["messages"] == 1
    assert "سه‌شنبه خوب است" in c.get(url).text
    assert c.get("/notifications/unread-count").json()["messages"] == 0
    stranger, admin = make_user(s.db), make_user(s.db, role="admin")
    s.db.commit()
    for other in (stranger, admin):
        assert browser(other).get(url).status_code == 404
        browser(other).post(f"/ui{url}", data={"body": "مزاحم"})
    with SessionLocal() as x:
        assert x.query(Message).count() == 2 and x.query(Conversation).count() == 1


def test_message_limits_and_expired_coach(school):
    s = school
    conv = chat.start(s.db, s.coach, s.player, "سلام", False)
    for _ in range(chat.BURST - 1):
        chat.send(s.db, conv, s.player, "باز هم")
    with pytest.raises(DomainError) as e:
        chat.send(s.db, conv, s.player, "یکی بیشتر")
    assert e.value.status_code == 429
    with pytest.raises(DomainError):
        chat.start(s.db, s.coach, s.user, "به خودم", False)
    expire(s)
    with pytest.raises(DomainError):
        chat.send(s.db, conv, s.user, "پاسخ بدون اشتراک")
    with pytest.raises(DomainError):
        chat.start(s.db, s.coach, make_user(s.db), "پیام به مربی غیرفعال", False)


def test_student_from_chat_without_number_still_gets_news(school):
    s = school
    nima = make_user(s.db, name="نیما صادقی")
    conv = chat.start(s.db, s.coach, nima, "سلام", False)
    s.db.commit()
    c = browser(s.user)
    page = c.get(f"/coach/students?chat_id={conv.id}").text
    assert "نیما صادقی" in page and nima.mobile not in page
    r = c.post("/ui/coach/students", data={"name": "نیما", "mobile": "", "chat_id": conv.id})
    sid = int(r.headers["location"].rsplit("/", 1)[1])
    assert nima.mobile not in c.get(r.headers["location"]).text
    add(s, seats={sid: 0})
    assert s.db.query(SmsLog).one().recipient == nima.mobile
    # بدون گفت‌وگو و بدون شماره پذیرفته نمی‌شود
    assert 'id="err-mobile"' in c.post("/ui/coach/students", data={"name": "ناشناس", "mobile": ""}).text


def test_only_real_students_review(school):
    s = school
    c = browser(s.player)
    c.post(f"/ui/coaches/{s.coach.id}/review", data={"rating": 5, "review": "عالی"})
    assert coaching.ratings(s.db, [s.coach.id]) == {}
    add(s, day=tehran_now().date() - timedelta(days=1), seats={s.member.id: 0})
    s.db.commit()
    for stars in (5, 3):
        c.post(f"/ui/coaches/{s.coach.id}/review", data={"rating": stars, "review": "خوب"})
    s.db.expire_all()
    assert coaching.ratings(s.db, [s.coach.id]) == {s.coach.id: (3.0, 1)}
    assert not coaching.can_review(s.db, s.coach, s.user)
