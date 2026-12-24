"""پارتنر چندرشته‌ای: نرخ جدا یا یکسان، جست‌وجو، رزرو، بسته، خاموش کردن؛ و افتخارات."""
import pytest

from app import money
from app.db import SessionLocal
from app.models import Booking, Credential, PartnerProfile, Payment, SessionPackage
from app.services import booking as booking_service
from app.services import packages, partners
from app.services.errors import DomainError

from .conftest import assert_money_consistent, give, make_partner, make_user, user_balance, utc_slot, wide_window
from .test_regressions import FA, balance, browser, pay, world  # noqa: F401

BASE = {"full_name": "علی رضایی", "is_partner": "true", "play_type": "both", "years_experience": "۸", "play_location": "یزد"}


def offers(user):
    with SessionLocal() as s:
        p = s.query(PartnerProfile).filter_by(user_id=user.id).one()
        return {o.sport: (o.level, o.hourly_price) for o in p.sports}


def test_profile_with_separate_then_shared_prices(world):  # noqa: F811
    c = browser(world.player)
    r = c.post("/ui/profile", data={
        **BASE, "sports": ["tennis", "pickleball", "paddle"], "level_tennis": "pro", "price_tennis": "۱٬۲۰۰٬۰۰۰",
        "level_pickleball": "beginner", "price_pickleball": "150000", "level_paddle": "advanced", "price_paddle": "700000",
    })
    assert r.status_code == 303, r.text[:300]
    assert offers(world.player) == {"tennis": ("pro", 1_200_000), "pickleball": ("beginner", 150_000), "paddle": ("advanced", 700_000)}
    r = c.post("/ui/profile", data={
        **BASE, "sports": ["tennis", "pickleball"], "same_price": "true", "price_all": "400000".translate(FA),
        "level_tennis": "pro", "level_pickleball": "advanced", "price_tennis": "1",
    })
    assert r.status_code == 303
    assert offers(world.player) == {"tennis": ("pro", 400_000), "pickleball": ("advanced", 400_000)}
    page = c.get("/me/profile").text
    assert 'name="same_price" value="true" checked' in page


def test_profile_needs_a_sport_and_rejects_truncated_price(world):  # noqa: F811
    c = browser(world.player)
    assert 'id="err-sports"' in c.post("/ui/profile", data=BASE).text
    r = c.post("/ui/profile", data={**BASE, "sports": "tennis", "level_tennis": "pro", "same_price": "true", "price_all": "400"})
    assert 'id="err-price_all"' in r.text and "۴۰۰٬۰۰۰" in r.text


def test_search_matches_sport_level_and_price_on_the_same_row(db):
    p = make_partner(db, price=900_000, sport="tennis", level="pro")
    partners.set_sports(db, p, {"tennis": ("pro", 900_000), "paddle": ("beginner", 200_000)})
    find = lambda **k: [x.id for x in booking_service.search_partners(db, **k)]  # noqa: E731
    assert find(sport="paddle", level="beginner") == [p.id] == find(max_price=300_000)
    assert find(sport="tennis", max_price=300_000) == [] == find(sport="paddle", level="pro")
    p.is_listed = False
    db.flush()
    assert find() == []


def test_booking_uses_price_of_chosen_sport(world):  # noqa: F811
    partners.set_sports(world.db, world.partner, {"tennis": ("pro", 300_000), "pickleball": ("pro", 100_000)})
    give(world.db, world.player, 1_000_000)
    c, pid = browser(world.player), world.partner.id
    page = c.get(f"/book?partner_id={pid}&slot={world.day}_10&sport=pickleball").text
    assert "پیکل‌بال" in page and "۱۰۷٬۵۰۰" in page
    r = c.post("/ui/bookings", data={"partner_id": pid, "date": world.day, "hour": 10, "sport": "pickleball", "expected_total": 107_500})
    assert r.headers["location"].startswith("/bookings/")
    assert balance(world.player) == 1_000_000 - 107_500
    with SessionLocal() as s:
        b = s.query(Booking).one()
        assert (b.sport, b.price) == ("pickleball", 100_000)
    # رشته‌ای که ندارد، و دستکاری مبلغ ارزان‌تر برای رشته گران‌تر
    r = c.post("/ui/bookings", data={"partner_id": pid, "date": world.day, "hour": 11, "sport": "paddle"})
    assert balance(world.player) == 892_500
    c.post("/ui/bookings", data={"partner_id": pid, "date": world.day, "hour": 11, "sport": "tennis", "expected_total": 107_500})
    assert balance(world.player) == 892_500
    world.db.expire_all()
    assert_money_consistent(world.db)


def test_gateway_booking_keeps_sport(world):  # noqa: F811
    partners.set_sports(world.db, world.partner, {"tennis": ("pro", 300_000), "pickleball": ("pro", 100_000)})
    world.db.commit()
    c = browser(world.player)
    r = c.post("/ui/bookings", data={"partner_id": world.partner.id, "date": world.day, "hour": 10, "sport": "pickleball"})
    with SessionLocal() as s:
        assert s.query(Payment).one().amount == 107_500
    pay(c, r)
    with SessionLocal() as s:
        assert s.query(Booking).one().sport == "pickleball"


def test_package_belongs_to_one_sport_and_blocks_removing_it(db):
    p, player = make_partner(db, price=300_000), make_user(db)
    wide_window(db, p)
    partners.set_sports(db, p, {"tennis": ("pro", 300_000), "paddle": ("pro", 200_000)})
    give(db, player, 5_000_000)
    pkg = packages.purchase_package(db, player, p, "paddle")
    assert pkg.price_per_session == money.package_session_price(200_000)
    tennis = booking_service.create_booking(db, player, p, utc_slot(30), sport="tennis")
    paddle = booking_service.create_booking(db, player, p, utc_slot(40), sport="paddle")
    assert tennis.package_id is None and tennis.price == 300_000 and paddle.package_id == pkg.id
    with pytest.raises(DomainError):
        partners.set_sports(db, p, {"tennis": ("pro", 300_000)})
    db.rollback()
    assert_money_consistent(db)


def test_switching_partner_off_hides_and_blocks_new_bookings_only(world):  # noqa: F811
    give(world.db, world.player, 1_000_000)
    b = booking_service.create_booking(world.db, world.player, world.partner, utc_slot(50))
    world.db.commit()
    me = browser(world.partner.user)
    assert me.post("/ui/profile", data={"full_name": "علی رضایی"}).status_code == 303
    c = browser(world.player)
    assert c.get(f"/partners/{world.partner.id}").status_code == 404
    c.post("/ui/bookings", data={"partner_id": world.partner.id, "date": world.day, "hour": 9})
    with SessionLocal() as s:
        assert s.query(Booking).count() == 1
    assert me.post(f"/ui/bookings/{b.id}/accept").headers["location"] == f"/bookings/{b.id}"


def test_credentials_are_public_owned_and_admin_verified(world):  # noqa: F811
    owner, stranger, admin = browser(world.partner.user), browser(world.player), browser(make_user(world.db, role="admin"))
    world.db.commit()
    assert owner.post("/ui/credentials", data={"kind": "honor", "title": "<b>قهرمان</b> استان", "year": "۱۴۰۲"}).status_code == 303
    assert 'id="err-year"' in owner.post("/ui/credentials", data={"kind": "honor", "title": "x", "year": "2024"}).text
    page = stranger.get(f"/partners/{world.partner.id}").text
    assert "قهرمان" in page and "<b>قهرمان</b>" not in page and 'tag-good">تأیید سایت' not in page
    with SessionLocal() as s:
        cid = s.query(Credential).one().id
    assert stranger.post(f"/ui/credentials/{cid}/delete").status_code == 303
    stranger.post(f"/ui/admin/credentials/{cid}/verify")
    with SessionLocal() as s:
        assert s.query(Credential).one().verified_at is None
    admin.post(f"/ui/admin/credentials/{cid}/verify")
    assert 'tag-good">تأیید سایت' in stranger.get(f"/partners/{world.partner.id}").text


def test_api_accepts_old_and_new_shape(client):
    from .test_api import _auth

    h, _ = _auth(client, "09121110001")
    old = {"sport": "pickleball", "level": "pro", "hourly_price": 90_000, "play_location": "یزد"}
    assert client.put("/me/profile", headers=h, json={"full_name": "الف", "partner": old}).status_code == 200
    new = {"sports": [{"sport": "tennis", "level": "pro", "hourly_price": 2_000_000}, {"sport": "paddle", "level": "beginner", "hourly_price": 50_000}]}
    assert client.put("/me/profile", headers=h, json={"full_name": "الف", "partner": new}).status_code == 200
    p = client.get("/me/profile", headers=h).json()["partner"]
    assert [s["sport"] for s in p["sports"]] == ["tennis", "paddle"] and p["hourly_price"] == 2_000_000
    assert user_balance and SessionPackage
