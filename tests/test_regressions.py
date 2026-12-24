"""هر تست اینجا یک باگ واقعی است که در بازبینی دی ۱۴۰۵ بازتولید شد و نباید برگردد."""
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import money
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.main import app
from app.models import (
    Booking,
    Payment,
    SessionPackage,
    SiteNotification,
    SlotAlert,
    SmsLog,
    User,
    utcnow,
)
from app.security import create_access_token
from app.services import booking as booking_service
from app.services import doubles as doubles_service
from app.services import maintenance, payments, slot_alerts
from app.services import wallet as wallet_service
from app.services.errors import DomainError
from app.utils.tz import local_date_hour_to_utc, next_days

from .conftest import assert_money_consistent, give, make_partner, make_user, user_balance, utc_slot, wide_window

FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
SHEBA = "IR130540102680020087909002"


def browser(user=None) -> TestClient:
    c = TestClient(app, follow_redirects=False)
    c.headers["accept"] = "text/html"
    if user is not None:
        c.cookies.set("token", create_access_token(user.id, user.role))
    return c


def balance(user) -> int:
    with SessionLocal() as s:
        return wallet_service.ensure_wallet(s, s.get(User, user.id)).balance


@pytest.fixture()
def world(db):
    """یک بازیکن، یک پارتنر با تقویم کاملاً آزاد، و ذخیره قطعی برای درخواست‌های HTTP."""
    player = make_user(db, name="مینا احدی")
    partner = make_partner(db, name="علی رضایی", price=300_000, offers_friendly=True)
    wide_window(db, partner)
    db.commit()
    return SimpleNamespace(db=db, player=player, partner=partner, day=next_days(5)[4].isoformat())


def pay(client, response, result="success"):
    authority = response.headers["location"].split("authority=")[1]
    return client.post("/wallet/mock-pay/decision", data={"authority": authority, "result": result})


# ---------------------------------------------------------------- پول

def test_deferred_booking_without_enough_money_leaves_nothing(world):
    """دو پرداخت باز برای دو ساعت: دومی پول کافی ندارد و نباید رزروی بدون کسر پول بسازد."""
    give(world.db, world.player, 300_000)
    c = browser(world.player)
    opened = [c.post("/ui/bookings", data={"partner_id": world.partner.id, "date": world.day, "hour": h}) for h in (10, 11)]
    for r in opened:
        assert "/wallet/mock-pay" in r.headers["location"]
        pay(c, r)
    with SessionLocal() as s:
        rows = list(s.scalars(select(Booking)))
        assert len(rows) == 1
        assert [p.result_ok for p in s.scalars(select(Payment).order_by(Payment.id))] == [True, False]
        assert_money_consistent(s)
        put_in = 300_000 + s.scalar(select(func.sum(Payment.amount)))
    c.post(f"/ui/bookings/{rows[0].id}/cancel", data={})
    assert balance(world.player) == put_in  # نه یک تومان بیشتر


def test_deferred_package_without_enough_money_is_not_free(world):
    give(world.db, world.player, 2_600_000)
    c = browser(world.player)
    opened = [c.post("/ui/packages/buy", data={"partner_id": world.partner.id}) for _ in range(2)]
    for r in opened:
        pay(c, r)
    with SessionLocal() as s:
        assert s.scalar(select(func.count(SessionPackage.id))) == 1
        assert_money_consistent(s)


def test_package_holder_pays_only_commission(world):
    from app.services import packages

    fee = money.payer_commission(money.package_session_price(300_000))
    give(world.db, world.player, 2_700_000 + fee)
    packages.purchase_package(world.db, world.player, world.partner)
    world.db.commit()
    assert payments.booking_amount_needed(world.db, world.player, world.partner) == fee
    r = browser(world.player).post("/ui/bookings", data={"partner_id": world.partner.id, "date": world.day, "hour": 10})
    assert r.headers["location"].startswith("/bookings/")  # بدون رفتن به درگاه
    assert balance(world.player) == 0


def test_cannot_cancel_after_start(world):
    give(world.db, world.player, 1_000_000)
    b = booking_service.create_booking(world.db, world.player, world.partner, utc_slot(48))
    booking_service.accept_booking(world.db, world.partner.user, b.id)
    b.start_at = utcnow() - timedelta(minutes=5)
    with pytest.raises(DomainError, match="رسیده یا گذشته"):
        booking_service.cancel_booking(world.db, world.player, b.id)
    assert b.status == "accepted"


def test_admin_cancel_penalises_nobody(world):
    from .conftest import next_hour_slot

    admin = make_user(world.db, role="admin")
    give(world.db, world.player, 1_000_000)
    b = booking_service.create_booking(world.db, world.player, world.partner, next_hour_slot())
    booking_service.accept_booking(world.db, world.partner.user, b.id)
    booking_service.cancel_booking(world.db, admin, b.id)
    assert b.status == "cancelled_by_admin"
    assert user_balance(world.db, world.partner.user) == 0
    assert user_balance(world.db, world.player) == 1_000_000 - 322_500 + 277_500
    assert_money_consistent(world.db)


@pytest.mark.parametrize("who,late", [("requester", False), ("requester", True), ("partner", False), ("partner", True)])
def test_cancel_preview_matches_reality(world, who, late):
    from .conftest import next_hour_slot

    give(world.db, world.player, 1_000_000)
    b = booking_service.create_booking(world.db, world.player, world.partner, next_hour_slot() if late else utc_slot(48))
    booking_service.accept_booking(world.db, world.partner.user, b.id)
    quote = wallet_service.cancellation_quote(b, who)
    before = user_balance(world.db, world.player)
    booking_service.cancel_booking(world.db, world.player if who == "requester" else world.partner.user, b.id)
    assert user_balance(world.db, world.player) - before == quote["refund"]
    assert abs(user_balance(world.db, world.partner.user)) == quote["penalty"]
    assert_money_consistent(world.db)


def test_withdrawal_holds_money_and_reject_returns_it(world):
    world.player.sheba = SHEBA
    give(world.db, world.player, 300_000)
    wr = wallet_service.request_withdrawal(world.db, world.player, 200_000)
    assert user_balance(world.db, world.player) == 100_000
    with pytest.raises(DomainError):
        booking_service.create_booking(world.db, world.player, world.partner, utc_slot(48))
    wallet_service.reject_withdrawal(world.db, wr)
    assert user_balance(world.db, world.player) == 300_000
    assert_money_consistent(world.db)


def test_old_withdrawal_without_hold_is_debited_on_settle(world):
    """درخواست‌هایی که پیش از این نسخه ثبت شده‌اند (held=False)."""
    from app.models import WithdrawalRequest

    give(world.db, world.player, 300_000)
    wr = WithdrawalRequest(user_id=world.player.id, amount=200_000, sheba=SHEBA, held=False)
    world.db.add(wr)
    world.db.flush()
    wallet_service.settle_withdrawal(world.db, wr)
    assert user_balance(world.db, world.player) == 100_000
    assert_money_consistent(world.db)


# ---------------------------------------------------------------- درگاه

@pytest.fixture()
def zarinpal(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "payment_provider", "zarinpal")
    monkeypatch.setattr(s, "zarinpal_merchant_id", "m")
    state = SimpleNamespace(sent=[], reply={"data": {"code": 100, "authority": "A1", "ref_id": 7}}, down=False)

    class Client:
        def __init__(self, **_): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass

        def post(self, url, json=None):
            if state.down:
                raise httpx.ConnectTimeout("down")
            state.sent.append(json)
            return SimpleNamespace(json=lambda: state.reply)

    monkeypatch.setattr(payments, "httpx", SimpleNamespace(Client=Client, HTTPError=httpx.HTTPError))
    return state


def test_zarinpal_currency_is_explicit(world, zarinpal):
    c = browser(world.player)
    r = c.post("/ui/topup", data={"amount": "100000"})
    assert r.headers["location"].endswith("/pg/StartPay/A1")
    c.get("/wallet/callback?Authority=A1&Status=OK")
    assert [(p["amount"], p["currency"]) for p in zarinpal.sent] == [(100_000, "IRT")] * 2
    assert balance(world.player) == 100_000


def test_gateway_timeout_keeps_payment_and_reconciles_later(world, zarinpal):
    c = browser(world.player)
    c.post("/ui/topup", data={"amount": "100000"})
    zarinpal.down = True
    r = c.get("/wallet/callback?Authority=A1&Status=OK")
    assert r.status_code == 303 and balance(world.player) == 0
    zarinpal.down = False
    with SessionLocal() as s:
        p = s.scalar(select(Payment))
        assert p.status == "pending"
        p.created_at = utcnow() - timedelta(minutes=10)
        s.commit()
        assert maintenance.run_maintenance(s)["payments_reconciled"] == 1
        assert maintenance.run_maintenance(s)["payments_reconciled"] == 0
        s.commit()
    assert balance(world.player) == 100_000


def test_gateway_down_at_start_shows_message(world, zarinpal):
    zarinpal.down = True
    r = browser(world.player).post("/ui/topup", data={"amount": "100000"})
    assert r.status_code == 422 and "پاسخ نمی‌دهد" in r.text


# ---------------------------------------------------------------- تنظیمات تولید

def test_production_refuses_unsafe_settings():
    with pytest.raises(ValueError) as exc:
        Settings(_env_file=None, environment="production", dev_mode=True, payment_provider="mock")
    for word in ("JWT_SECRET", "DEV_MODE", "PAYMENT_PROVIDER", "SMS_PROVIDER", "BASE_URL"):
        assert word in str(exc.value)
    Settings(
        _env_file=None, environment="production", dev_mode=False, jwt_secret="x" * 40, payment_provider="zarinpal",
        zarinpal_merchant_id="m", zarinpal_sandbox=False, sms_provider="kavenegar", base_url="https://setyar.ir",
    )


# ---------------------------------------------------------------- جست‌وجو و فرم‌ها

@pytest.mark.parametrize("url", [
    "/partners?sport=&play_type=&level=&max_price=&day=", "/partners?sport=tennis&level=&max_price=۴۵۰٬۰۰۰",
    "/partners?sport=nonsense&page=abc", "/partners?max_price=ارزان", "/partners?page=٣", "/doubles?sport=&match_type=",
    "/doubles?sport=paddle&match_type=",
])
def test_every_filter_combination_renders(world, url):
    for c in (browser(), browser(world.player)):
        r = c.get(url)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]


def test_persian_digits_everywhere(world):
    c = browser()
    r = c.post("/login/step1", data={"mobile": world.player.mobile.translate(FA)})
    code = r.text.split("data-dev-code>")[1][:6]
    r = c.post("/login/step2", data={"mobile": world.player.mobile, "code": code.translate(FA), "next": "/me/wallet"})
    assert r.headers["location"] == "/me/wallet"
    assert "samesite=lax" in r.headers["set-cookie"].lower()  # برگشت از درگاه نباید کاربر را خارج کند
    r = c.post("/ui/topup", data={"amount": "۵۰٬۰۰۰ تومان"})
    assert "/wallet/mock-pay" in r.headers["location"]
    c.post("/ui/profile", data={"full_name": "مینا", "sheba": SHEBA.translate(FA)})
    with SessionLocal() as s:
        assert s.get(User, world.player.id).sheba == SHEBA


def test_invalid_form_keeps_input_and_marks_field(world):
    c = browser(world.player)
    r = c.post("/ui/profile", data={
        "full_name": "نام تازه", "sheba": "IR12", "is_partner": "true", "sports": "tennis", "level_tennis": "pro",
        "price_tennis": "400000", "play_type": "both", "play_location": "یزد", "bio": "متن بلند من",
    })
    assert r.status_code == 422
    assert "نام تازه" in r.text and "متن بلند من" in r.text and 'id="err-sheba"' in r.text
    with SessionLocal() as s:
        assert s.get(User, world.player.id).full_name == "مینا احدی"  # ذخیره نیمه‌کاره نداریم


@pytest.mark.parametrize("data,field", [
    ({"full_name": "x" * 200}, "full_name"),
    ({"full_name": "x", "is_partner": "true", "sports": "tennis", "level_tennis": "pro", "play_type": "both",
      "years_experience": "-5", "price_tennis": "400000", "play_location": "یزد"}, "years_experience"),
    ({"full_name": "x", "is_partner": "true", "sports": "tennis", "level_tennis": "pro", "play_type": "both",
      "price_tennis": "400", "play_location": "یزد"}, "price_tennis"),
])
def test_profile_limits(world, data, field):
    r = browser(world.player).post("/ui/profile", data=data)
    assert r.status_code == 422 and f'id="err-{field}"' in r.text


def test_wrong_sheba_check_digit_rejected(client):
    from app.schemas import normalize_sheba

    with pytest.raises(DomainError):
        normalize_sheba("IR" + "1" * 24)
    assert normalize_sheba("۱۳ ۰۵۴۰ ۱۰۲۶ ۸۰۰۲ ۰۰۸۷ ۹۰۹۰ ۰۲") == SHEBA


def test_bad_mobile_stays_on_login(client):
    r = browser().post("/login/step1", data={"mobile": "0912"})
    assert r.status_code == 400 and 'id="err-mobile"' in r.text and 'value="0912"' in r.text


# ---------------------------------------------------------------- امنیت و حریم خصوصی

def test_otp_code_never_stored(client):
    code = client.post("/auth/otp/request", json={"mobile": "09120007001"}).json()["dev_code"]
    with SessionLocal() as s:
        assert code not in s.scalar(select(SmsLog.body))


def test_otp_ip_limit(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "otp_ip_hourly_limit", 2)
    codes = [client.post("/auth/otp/request", json={"mobile": f"0912000800{i}"}).status_code for i in range(3)]
    assert codes == [200, 200, 429]


@pytest.mark.parametrize("target", ["//evil.example", "/\\evil.example", "https://evil.example", ""])
def test_no_open_redirect(world, target):
    r = browser(world.player).post("/rules/accept", data={"next": target})
    assert r.headers["location"] == "/"


def test_mobile_is_never_shown_to_others(world):
    world.player.full_name = ""
    m = doubles_service.create_match(world.db, world.player, "tennis", next_days(3)[2], 17)
    world.db.commit()
    for c in (browser(), browser(world.partner.user)):
        for url in ("/doubles", f"/doubles/{m.id}"):
            assert world.player.mobile not in c.get(url).text
    c = browser(world.partner.user)
    c.headers["accept"] = "application/json"
    assert world.player.mobile not in c.get("/doubles").text


def test_message_in_url_is_not_displayed(world):
    r = browser(world.player).get("/me/wallet?ok=حساب شما مسدود شد&err=حساب شما مسدود شد")
    assert "مسدود" not in r.text


def test_forged_flash_cookie_is_ignored(world):
    c = browser(world.player)
    c.cookies.set("flash", "WyJvayIsImhhY2tlZCJd.badsignature")
    assert "hacked" not in c.get("/me/wallet").text


def test_commit_happens_before_response(world):
    """خطای ذخیره باید به کاربر برسد؛ نه این‌که پیام موفقیت ببیند."""
    from sqlalchemy.orm import Session

    events = []
    original = Session.commit

    async def spy(scope, receive, send):
        async def wrapped(message):
            if message["type"] == "http.response.start":
                events.append("response")
            await send(message)
        await app(scope, receive, wrapped)

    Session.commit = lambda self: (events.append("commit"), original(self))[1]
    try:
        c = TestClient(spy, follow_redirects=False)
        c.cookies.set("token", create_access_token(world.player.id, "player"))
        c.post("/ui/profile", data={"full_name": "نام"})
    finally:
        Session.commit = original
    assert events[0] == "commit" and events[-1] == "response"


def test_errors_are_persian_pages(world):
    c = browser(world.player)
    assert "پیدا نشد" in c.get("/no-such-page").text
    assert c.get("/partners/9999").status_code == 404
    assert c.get("/partners/abc").status_code == 404
    r = c.post("/ui/bookings/9999/cancel", headers={"referer": "http://testserver/bookings", "host": "testserver"})
    assert r.headers["location"] == "/bookings"
    assert browser().get("/me/wallet").headers["location"].startswith("/login?next=/me/wallet")


# ---------------------------------------------------------------- امکانات تازه

def test_guest_can_browse_and_returns_after_login(world):
    c = browser()
    assert c.get("/partners").status_code == 200
    assert "علی رضایی" in c.get(f"/partners/{world.partner.id}").text
    r = c.get(f"/book?partner_id={world.partner.id}&slot={world.day}_10&match_type=singles")
    assert r.status_code == 303 and "slot" in r.headers["location"]


def test_review_page_charges_nothing_and_price_change_is_caught(world):
    give(world.db, world.player, 1_000_000)
    c = browser(world.player)
    r = c.get(f"/book?partner_id={world.partner.id}&slot={world.day}_10")
    assert "۳۲۲٬۵۰۰" in r.text and balance(world.player) == 1_000_000
    form = {"partner_id": world.partner.id, "date": world.day, "hour": 10, "expected_total": 322_500}
    world.partner.hourly_price = 600_000
    world.db.commit()
    assert c.post("/ui/bookings", data=form).headers["location"].startswith("/book?")
    assert balance(world.player) == 1_000_000


def test_slot_alert_notifies_once_when_freed(world):
    waiting = make_user(world.db, name="نیما")
    give(world.db, world.player, 1_000_000)
    start = local_date_hour_to_utc(next_days(5)[4], 10)
    with pytest.raises(DomainError):  # ساعت آزاد نیازی به خبر ندارد
        slot_alerts.toggle(world.db, waiting, world.partner, start)
    b = booking_service.create_booking(world.db, world.player, world.partner, start)
    assert slot_alerts.toggle(world.db, waiting, world.partner, start) is True
    booking_service.decline_booking(world.db, world.partner.user, b.id)
    notes = list(world.db.scalars(select(SiteNotification).where(SiteNotification.user_id == waiting.id)))
    assert len(notes) == 1 and "آزاد شد" in notes[0].title
    assert world.db.scalar(select(func.count(SlotAlert.id))) == 0


def test_bulk_availability_skips_overlaps(db):
    partner = make_partner(db)
    db.commit()
    c = browser(partner.user)
    days = [d.isoformat() for d in next_days(4)[1:]]
    c.post("/ui/availability/add", data={"date": days[0], "start_hour": "16", "end_hour": "18"})
    c.post("/ui/availability/add", data={"date": days, "start_hour": "17", "end_hour": "20"})
    db.rollback()  # تصویر تازه از دیتابیس
    assert sorted((w.date.isoformat(), w.start_hour) for w in partner.availability_windows) == [
        (days[0], 16), (days[1], 17), (days[2], 17)]


def test_calendar_file(world):
    give(world.db, world.player, 1_000_000)
    b = booking_service.create_booking(world.db, world.player, world.partner, utc_slot(48))
    world.db.commit()
    r = browser(world.player).get(f"/bookings/{b.id}/calendar.ics")
    assert r.headers["content-type"].startswith("text/calendar")
    assert f"DTSTART:{b.start_at:%Y%m%dT%H%M%SZ}" in r.text and "TRIGGER:-PT2H" in r.text
    assert browser(make_user_committed(world.db)).get(f"/bookings/{b.id}/calendar.ics").status_code == 403


def make_user_committed(db):
    u = make_user(db)
    db.commit()
    return u


def test_cannot_join_past_match(world):
    m = doubles_service.create_match(world.db, world.player, "tennis", next_days(3)[2], 17)
    m.date = next_days(1)[0] - timedelta(days=2)
    with pytest.raises(DomainError, match="گذشته"):
        doubles_service.join_match(world.db, world.partner.user, m.id)


def test_opening_notification_marks_only_that_one(world):
    from app.services.notifications import push_site_notification, unread_count

    a = push_site_notification(world.db, world.player, "info", "یک", link="/bookings")
    push_site_notification(world.db, world.player, "info", "دو")
    world.db.commit()
    c = browser(world.player)
    assert c.post(f"/notifications/{a.id}/open").headers["location"] == "/bookings"
    assert browser(world.partner.user).post(f"/notifications/{a.id}/open").headers["location"] == "/"
    assert unread_count(world.db, world.player.id) == 1


def test_all_pages_render_for_each_role(world):
    give(world.db, world.player, 5_000_000)
    b = booking_service.create_booking(world.db, world.player, world.partner, utc_slot(48))
    admin = make_user(world.db, role="admin")
    world.db.commit()
    pages = ["/", "/partners", f"/partners/{world.partner.id}", "/doubles", "/doubles/new", "/bookings",
             "/bookings?role=partner&when=past", f"/bookings/{b.id}", f"/bookings/{b.id}/cancel", "/me", "/me/wallet",
             "/me/profile", "/me/availability", "/me/packages", "/me/accounting", "/notifications", "/rules", "/me/credentials",
             "/password", "/coaches", "/coach", "/coach/profile", "/messages", "/classes", "/find"]
    for user in (world.player, world.partner.user, admin):
        for url in pages:
            assert browser(user).get(url).status_code == 200, (user.full_name, url)
    assert browser(admin).get("/admin").status_code == 200
    assert browser(world.player).get("/admin").status_code == 403
    assert browser(world.player).get(f"/packages/new?partner_id={world.partner.id}").status_code == 200
