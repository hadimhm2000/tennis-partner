"""تست: پایان خودکار بازی، فیلتر تکی/دوبل پارتنرها و درخواست‌های بازی رایگان (تکی/دوبل)."""
from datetime import timedelta

import pytest

from app.models import DoubleMatch
from app.services import booking as booking_service
from app.services import doubles as doubles_service
from app.services import maintenance
from app.services.errors import DomainError
from app.utils.tz import tehran_now, utcnow

from .conftest import (
    assert_money_consistent,
    give,
    make_partner,
    make_user,
    user_balance,
    utc_slot,
    wide_window,
)


def _accepted_booking(db):
    player = make_user(db, name="بازیکن")
    partner = make_partner(db, price=300_000)
    wide_window(db, partner)
    give(db, player, 1_000_000)
    b = booking_service.create_booking(db, player, partner, utc_slot(48))
    booking_service.accept_booking(db, partner.user, b.id)
    db.commit()
    return player, partner, b


# ---------------------------------------------------------------- پایان خودکار بازی

def test_accepted_booking_auto_completes_after_game_time(db):
    """بازی تأییدشده‌ای که ساعتش گذشته، بدون ثبت دستی پایان‌یافته می‌شود و سهم پارتنر واریز می‌شود."""
    player, partner, b = _accepted_booking(db)
    b.start_at = utcnow() - timedelta(minutes=61)
    result = maintenance.run_maintenance(db)
    assert result["auto_completed"] == 1
    assert b.status == "done"
    assert user_balance(db, partner.user) > 0
    assert_money_consistent(db)


def test_auto_complete_runs_once(db):
    player, partner, b = _accepted_booking(db)
    b.start_at = utcnow() - timedelta(minutes=90)
    maintenance.run_maintenance(db)
    balance = user_balance(db, partner.user)
    again = maintenance.run_maintenance(db)
    assert again["auto_completed"] == 0
    assert user_balance(db, partner.user) == balance


def test_game_in_progress_or_future_not_completed(db):
    player, partner, b = _accepted_booking(db)
    # بازی هنوز شروع نشده
    assert maintenance.run_maintenance(db)["auto_completed"] == 0
    assert b.status == "accepted"
    # بازی در حال انجام (۳۰ دقیقه از شروع گذشته)
    b.start_at = utcnow() - timedelta(minutes=30)
    assert maintenance.run_maintenance(db)["auto_completed"] == 0
    assert b.status == "accepted"


def test_cancelled_booking_is_never_auto_completed(db):
    player, partner, b = _accepted_booking(db)
    booking_service.cancel_booking(db, player, b.id, "نمی‌توانم بیایم")
    b.start_at = utcnow() - timedelta(hours=3)
    result = maintenance.run_maintenance(db)
    assert result["auto_completed"] == 0
    assert b.status == "cancelled_by_requester"
    assert_money_consistent(db)


def test_pending_booking_is_not_auto_completed(db):
    player = make_user(db, name="بازیکن")
    partner = make_partner(db)
    wide_window(db, partner)
    give(db, player, 1_000_000)
    b = booking_service.create_booking(db, player, partner, utc_slot(48))
    b.start_at = utcnow() - timedelta(hours=3)
    result = maintenance.run_maintenance(db)
    assert result["auto_completed"] == 0
    assert b.status == "expired"  # بی‌پاسخ ماند → منقضی (نه پایان‌یافته)


# ---------------------------------------------------------------- فیلتر تکی / دوبل پارتنرها

def _partner_with(db, play_type, name):
    p = make_partner(db, name=name)
    p.play_type = play_type
    db.flush()
    return p


def test_partner_search_filters_by_play_type(db):
    singles = _partner_with(db, "singles", "تکی")
    doubles = _partner_with(db, "doubles", "دوبل")
    both = _partner_with(db, "both", "هر دو")

    ids = lambda rows: {p.id for p in rows}  # noqa: E731
    assert ids(booking_service.search_partners(db, play_type="singles")) == {singles.id, both.id}
    assert ids(booking_service.search_partners(db, play_type="doubles")) == {doubles.id, both.id}
    assert ids(booking_service.search_partners(db)) == {singles.id, doubles.id, both.id}


def test_partner_search_friendly_only(db):
    paid = make_partner(db, name="پولی", offers_friendly=False)
    free = make_partner(db, name="رایگان", offers_friendly=True)
    found = {p.id for p in booking_service.search_partners(db, friendly_only=True)}
    assert found == {free.id}
    assert paid.id not in found


# ---------------------------------------------------------------- درخواست‌های بازی رایگان تکی/دوبل

def _tomorrow():
    return tehran_now().date() + timedelta(days=1)


def test_free_singles_match_always_needs_one_player(db):
    creator = make_user(db, name="سازنده")
    m = doubles_service.create_match(
        db, creator, "tennis", _tomorrow(), 17, players_needed=3, match_type="singles"
    )
    assert m.match_type == "singles"
    assert m.players_needed == 1  # تکی = دو نفر


def test_free_match_type_must_be_valid(db):
    creator = make_user(db, name="سازنده")
    with pytest.raises(DomainError):
        doubles_service.create_match(db, creator, "tennis", _tomorrow(), 17, match_type="triples")


def test_free_matches_filter_by_type_and_sport(db):
    creator = make_user(db, name="سازنده")
    s = doubles_service.create_match(db, creator, "tennis", _tomorrow(), 17, match_type="singles")
    d = doubles_service.create_match(db, creator, "paddle", _tomorrow(), 18, players_needed=3, match_type="doubles")
    default = doubles_service.create_match(db, creator, "tennis", _tomorrow(), 19)  # پیش‌فرض: دوبل
    assert default.match_type == "doubles"

    ids = lambda rows: {m.id for m in rows}  # noqa: E731
    assert ids(doubles_service.list_matches(db, match_type="singles")) == {s.id}
    assert ids(doubles_service.list_matches(db, match_type="doubles")) == {d.id, default.id}
    assert ids(doubles_service.list_matches(db, sport="paddle")) == {d.id}
    assert ids(doubles_service.list_matches(db)) == {s.id, d.id, default.id}
    assert db.query(DoubleMatch).count() == 3
