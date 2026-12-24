"""درخواست‌های هم‌زمان — فقط روی PostgreSQL معنا دارد (SQLite قفل ردیف ندارد).

    TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost/test_db python -m pytest tests/test_concurrency.py
"""
import threading
from contextlib import suppress
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db import IS_SQLITE, SessionLocal
from app.models import Booking, DoubleMatchPlayer, LedgerEntry, utcnow
from app.services import booking as booking_service
from app.services import doubles as doubles_service
from app.services import payments
from app.services.errors import DomainError
from app.utils.tz import next_days

from .conftest import assert_money_consistent, give, make_partner, make_user, utc_slot, wide_window
from .test_regressions import browser

pytestmark = pytest.mark.skipif(IS_SQLITE, reason="به PostgreSQL نیاز دارد (TEST_DATABASE_URL)")
ROUNDS = range(5)


def together(*calls):
    barrier, out = threading.Barrier(len(calls)), []

    def run(fn):
        barrier.wait()
        out.append(fn())

    threads = [threading.Thread(target=run, args=(c,)) for c in calls]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out


def ledger_count(kind):
    with SessionLocal() as s:
        assert_money_consistent(s)
        return s.scalar(select(func.count(LedgerEntry.id)).where(LedgerEntry.entry_type == kind))


@pytest.mark.parametrize("_", ROUNDS)
def test_money_for_one_booking_buys_one(db, _):
    player = make_user(db)
    partners = [make_partner(db) for _ in range(2)]
    [wide_window(db, p) for p in partners]
    give(db, player, 400_000)
    day = next_days(4)[3].isoformat()
    a, b = browser(player), browser(player)
    together(
        lambda: a.post("/ui/bookings", data={"partner_id": partners[0].id, "date": day, "hour": 10}).status_code,
        lambda: b.post("/ui/bookings", data={"partner_id": partners[1].id, "date": day, "hour": 11}).status_code,
    )
    with SessionLocal() as s:
        assert s.scalar(select(func.count(Booking.id))) == 1
    assert ledger_count("reserve") == 1


@pytest.mark.parametrize("_", ROUNDS)
def test_double_click_cancel_refunds_once(db, _):
    player, partner = make_user(db), make_partner(db)
    wide_window(db, partner)
    give(db, player, 400_000)
    b = booking_service.create_booking(db, player, partner, utc_slot(48))
    db.commit()
    cs = [browser(player), browser(player)]
    together(*[lambda c=c: c.post(f"/ui/bookings/{b.id}/cancel", data={}).status_code for c in cs])
    assert ledger_count("refund") == 1


@pytest.mark.parametrize("_", ROUNDS)
def test_duplicate_callback_credits_once(db, _):
    player = make_user(db)
    payment, _url = payments.start_topup(db, player, 100_000)
    db.commit()
    cs = [browser(player), browser(player)]
    url = f"/wallet/callback?Authority={payment.authority}&Status=OK"
    together(*[lambda c=c: c.get(url).status_code for c in cs])
    assert ledger_count("topup") == 1


@pytest.mark.parametrize("_", ROUNDS)
def test_parallel_maintenance_pays_partner_once(db, _):
    player, partner = make_user(db), make_partner(db)
    wide_window(db, partner)
    give(db, player, 400_000)
    b = booking_service.create_booking(db, player, partner, utc_slot(48))
    booking_service.accept_booking(db, partner.user, b.id)
    b.start_at = utcnow() - timedelta(hours=2)
    db.commit()
    cs = [browser(player), browser(partner.user)]
    together(*[lambda c=c: c.get("/bookings").status_code for c in cs])
    assert ledger_count("partner_share") == 1


@pytest.mark.parametrize("_", ROUNDS)
def test_last_seat_goes_to_one_player(db, _):
    creator, others = make_user(db), [make_user(db) for _ in range(3)]
    m = doubles_service.create_match(db, creator, "tennis", next_days(3)[2], 17, match_type="singles")
    db.commit()
    cs = [browser(o) for o in others]
    together(*[lambda c=c: c.post(f"/ui/doubles/{m.id}/join").status_code for c in cs])
    with SessionLocal() as s:
        assert s.scalar(select(func.count(DoubleMatchPlayer.id))) == 2


def test_two_clicks_on_subscription_and_two_classes_in_one_slot(db):
    """دو خرید هم‌زمان با موجودی یک اشتراک، و دو کلاس هم‌زمان در یک ساعت: فقط یکی از هر کدام."""
    from app.models import CoachClass, CoachProfile, CoachSubscription, User
    from app.services import coaching
    from app.utils.tz import next_days

    user = make_user(db, name="مربی")
    coach = coaching.create_profile(db, user, sports_csv=",tennis,", formats_csv=",private,", session_price=None)
    student = coaching.save_student(db, coach, "شاگرد", "09350000011", None, "")
    give(db, user, 1_500_000)
    db.commit()
    uid, cid, sid, day = user.id, coach.id, student.id, next_days(3)[2]

    def buy():
        with SessionLocal() as s, suppress(DomainError):
            coaching.buy_subscription(s, s.get(User, uid), "monthly")
            s.commit()

    def add():
        with SessionLocal() as s, suppress(DomainError):
            coaching.create_classes(s, s.get(CoachProfile, cid), "tennis", day, 600, 60, "زمین", 0, "", {sid: 0}, notify=False)
            s.commit()

    together(*[buy] * 6, *[add] * 6)
    db.expire_all()
    assert db.query(CoachSubscription).count() == 1 and db.query(CoachClass).count() == 1
    assert_money_consistent(db)
