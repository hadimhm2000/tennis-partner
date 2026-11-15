"""تست سطح HTTP/API — احراز هویت OTP، مجوزها، درگاه پرداخت آزمایشی، ادمین (بخش ۵ و ۸)."""
from datetime import timedelta

from app.config import get_settings
from app.db import SessionLocal
from app.models import Booking, LedgerEntry, PartnerProfile, Payment, User, Wallet
from app.services import wallet as wallet_service
from app.utils.tz import naive_utc_to_tehran, utcnow

from .conftest import assert_money_consistent


def _auth(client, mobile="09120001111"):
    """ورود کامل با OTP (کد توسعه از پاسخ خوانده می‌شود) → توکن Bearer.
    طبق بخش ۹ سند، کاربر تازه ثبت‌نام‌شده قوانین را می‌پذیرد."""
    r = client.post("/auth/otp/request", json={"mobile": mobile})
    assert r.status_code == 200, r.text
    code = r.json()["dev_code"]
    r = client.post("/auth/otp/verify", json={"mobile": mobile, "code": code})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.post("/me/accept-rules", headers=headers).status_code == 200
    return headers, r.json()["user"]


def _become_partner(client, headers, price=300_000):
    r = client.put("/me/profile", headers=headers, json={
        "full_name": "پارتنر API",
        "partner": {
            "sport": "tennis", "level": "advanced", "years_experience": 7,
            "hourly_price": price, "play_location": "یزد", "offers_friendly": True, "bio": "تست",
        },
    })
    assert r.status_code == 200, r.text


def _topup_via_mock(client, headers, amount=1_000_000):
    """شارژ کامل از درگاه آزمایشی — مثل جریان واقعی مرورگر."""
    r = client.post("/wallet/topup", headers=headers, json={"amount": amount})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["redirect_url"].startswith("/wallet/mock-pay")
    authority = data["redirect_url"].split("authority=")[1]
    # صفحه درگاه آزمایشی باز می‌شود
    r = client.get(f"/wallet/mock-pay?authority={authority}")
    assert r.status_code == 200
    # تصمیم «پرداخت موفق» → همان مسیر callback درگاه واقعی
    r = client.post("/wallet/mock-pay/decision", data={"authority": authority, "result": "success"}, headers=headers, follow_redirects=False)
    assert r.status_code in (303, 307), r.text
    return authority


# ---------------------------------------------------------------- احراز هویت

def test_otp_login_flow(client):
    headers, user = _auth(client)
    assert user["wallet_balance"] == 0
    r = client.get("/me/profile", headers=headers)
    assert r.status_code == 200
    assert r.json()["mobile"] == "09120001111"


def test_otp_wrong_code_and_attempts(client):
    client.post("/auth/otp/request", json={"mobile": "09120002222"})
    for _ in range(5):
        r = client.post("/auth/otp/verify", json={"mobile": "09120002222", "code": "000000"})
        assert r.status_code == 401
    # ششمین تلاش: قفل به دلیل بیشترین تلاش (بخش ۸)
    r = client.post("/auth/otp/verify", json={"mobile": "09120002222", "code": "000000"})
    assert r.status_code == 429


def test_otp_request_rate_limit(client):
    settings = get_settings()
    old = settings.otp_hourly_limit
    settings.otp_hourly_limit = 2
    try:
        assert client.post("/auth/otp/request", json={"mobile": "09120003333"}).status_code == 200
        assert client.post("/auth/otp/request", json={"mobile": "09120003333"}).status_code == 200
        r = client.post("/auth/otp/request", json={"mobile": "09120003333"})
        assert r.status_code == 429
    finally:
        settings.otp_hourly_limit = old


def test_otp_cooldown(client):
    settings = get_settings()
    old = settings.otp_request_cooldown_seconds
    settings.otp_request_cooldown_seconds = 3600
    try:
        assert client.post("/auth/otp/request", json={"mobile": "09120004444"}).status_code == 200
        r = client.post("/auth/otp/request", json={"mobile": "09120004444"})
        assert r.status_code == 429
    finally:
        settings.otp_request_cooldown_seconds = old


def test_invalid_mobile_rejected(client):
    r = client.post("/auth/otp/request", json={"mobile": "12345"})
    assert r.status_code in (400, 422)


def test_endpoints_require_auth(client):
    for method, path in [
        ("get", "/me/profile"), ("get", "/me/bookings"), ("post", "/bookings"),
        ("get", "/admin/summary"), ("post", "/wallet/topup"), ("get", "/wallet/ledger"),
    ]:
        r = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 401, f"{path} → {r.status_code}"


# ---------------------------------------------------------------- پروفایل و پارتنر

def test_partner_profile_and_search_filters(client):
    headers, _ = _auth(client, "09120005555")
    _become_partner(client, headers, price=450_000)

    r = client.get("/partners?sport=tennis&level=advanced", headers=headers)
    assert r.status_code == 200
    items = r.json()
    assert len(items) == 1 and items[0]["hourly_price"] == 450_000

    # فیلتر max_price
    r = client.get("/partners?max_price=400000", headers=headers)
    assert r.json() == []
    r = client.get("/partners?max_price=500000", headers=headers)
    assert len(r.json()) == 1


def test_availability_crud_and_validation(client):
    headers, _ = _auth(client, "09120006666")
    _become_partner(client, headers)

    d = (naive_utc_to_tehran(utcnow() + timedelta(days=3))).date().isoformat()
    r = client.post("/me/availability", headers=headers, json={"date": d, "start_hour": 16, "end_hour": 19})
    assert r.status_code == 200, r.text
    r = client.get("/me/availability", headers=headers)
    assert len(r.json()) == 1

    # بازه هم‌پوشان رد می‌شود
    r = client.post("/me/availability", headers=headers, json={"date": d, "start_hour": 18, "end_hour": 20})
    assert r.status_code == 400

    # حذف
    wid = client.get("/me/availability", headers=headers).json()[0]["id"]
    assert client.delete(f"/me/availability/{wid}", headers=headers).status_code == 200
    assert client.get("/me/availability", headers=headers).json() == []


def test_availability_requires_partner_profile(client):
    headers, _ = _auth(client, "09120007777")
    r = client.get("/me/availability", headers=headers)
    assert r.status_code == 404


# ---------------------------------------------------------------- رزرو کامل E2E

def test_full_booking_flow_with_payments(client):
    """جریان کامل: دو کاربر، شارژ درگاه، رزرو، پذیرش، پایان، امتیاز + بقای پول."""
    # ۱) پارتنر
    partner_headers, partner_user = _auth(client, "09120008888")
    _become_partner(client, partner_headers, price=350_000)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    # ۲) بازیکن + شارژ کیف پول از درگاه آزمایشی
    player_headers, player_user = _auth(client, "09120009999")
    _topup_via_mock(client, player_headers, amount=1_000_000)

    db = SessionLocal()
    player = db.get(User, player_user["id"])
    assert wallet_service.ensure_wallet(db, player).balance == 1_000_000
    db.close()

    # ۳) رزرو (زمان ورودی به وقت تهران؛ قیمت از دیتابیس)
    start_local = f"{d}T17:00:00"
    r = client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": start_local})
    assert r.status_code == 200, r.text
    booking = r.json()
    assert booking["price"] == 350_000  # قیمت از دیتابیس — نه از مرورگر
    assert booking["status"] == "pending"

    # ۴) پذیرش توسط پارتنر
    r = client.post(f"/bookings/{booking['id']}/accept", headers=partner_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "accepted"

    # ۵) پایان بازی (زمان شروع را در دیتابیس به گذشته می‌بریم)
    db = SessionLocal()
    b = db.get(Booking, booking["id"])
    b.start_at = utcnow() - timedelta(hours=1)
    db.commit()
    db.close()
    r = client.post(f"/bookings/{booking['id']}/complete", headers=partner_headers)
    assert r.status_code == 200 and r.json()["status"] == "done"

    # ۶) امتیاز
    r = client.post(f"/bookings/{booking['id']}/rate", headers=player_headers, json={"rating": 5, "review": "خیلی خوب"})
    assert r.status_code == 200 and r.json()["rating"] == 5

    # ۷) صحت مالی نهایی
    db = SessionLocal()
    from app import money

    price = 350_000
    player = db.get(User, player_user["id"])
    partner_user_row = db.get(User, partner_user["id"])
    assert wallet_service.ensure_wallet(db, player).balance == 1_000_000 - int(price * 1.075)
    assert wallet_service.ensure_wallet(db, partner_user_row).balance == money.partner_share(price)
    assert wallet_service.platform_wallet(db).balance == money.total_commission(price)
    assert_money_consistent(db)
    db.close()


def test_booking_no_midflow_rules_gate(client):
    """قوانین هنگام ورود پذیرفته می‌شوند؛ دیگر وسط کار پرسیده نمی‌شوند
    (کاربر بدون accepted_rules_at هم می‌تواند رزرو کند — پذیرش در صفحه ورود انجام می‌شود)."""
    partner_headers, _ = _auth(client, "09120001010")
    _become_partner(client, partner_headers)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    player_headers, _ = _auth(client, "09120001011")
    db = SessionLocal()
    u = db.query(User).filter(User.mobile == "09120001011").first()
    u.accepted_rules_at = None
    db.commit()
    db.close()

    _topup_via_mock(client, player_headers, amount=500_000)
    r = client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": f"{d}T17:00:00"})
    assert r.status_code == 200, r.text


def test_booking_authorization(client):
    """هر کاربر فقط به رزروهای خودش دسترسی دارد (بخش ۸)."""
    partner_headers, _ = _auth(client, "09120001012")
    _become_partner(client, partner_headers)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    player_headers, _ = _auth(client, "09120001013")
    _topup_via_mock(client, player_headers, amount=500_000)
    r = client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": f"{d}T17:00:00"})
    bid = r.json()["id"]

    stranger_headers, _ = _auth(client, "09120001014")
    assert client.post(f"/bookings/{bid}/accept", headers=stranger_headers).status_code == 403
    assert client.post(f"/bookings/{bid}/cancel", headers=stranger_headers).status_code == 403
    assert client.get(f"/bookings/{bid}", headers=stranger_headers).status_code == 403
    assert client.get(f"/bookings/{bid}", headers=player_headers).status_code == 200


def test_double_booking_same_slot_via_api(client):
    partner_headers, _ = _auth(client, "09120001015")
    _become_partner(client, partner_headers)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    p1, _ = _auth(client, "09120001016")
    p2, _ = _auth(client, "09120001017")
    _topup_via_mock(client, p1, amount=500_000)
    _topup_via_mock(client, p2, amount=500_000)

    assert client.post("/bookings", headers=p1, json={"partner_id": 1, "start": f"{d}T17:00:00"}).status_code == 200
    r = client.post("/bookings", headers=p2, json={"partner_id": 1, "start": f"{d}T17:00:00"})
    assert r.status_code == 400
    assert "قبلاً" in r.json()["detail"]


# ---------------------------------------------------------------- کیف پول و درگاه

def test_mock_payment_idempotent_and_fail(client):
    headers, _ = _auth(client, "09120001018")
    authority = _topup_via_mock(client, headers, amount=200_000)

    # callback تکراری → شارژ دوباره نمی‌شود (بخش ۸: تأیید نهایی سمت سرور)
    r = client.get(f"/wallet/callback?Authority={authority}&Status=OK", follow_redirects=False)
    assert r.status_code == 303
    db = SessionLocal()
    user = db.query(User).filter(User.mobile == "09120001018").first()
    assert wallet_service.ensure_wallet(db, user).balance == 200_000
    db.close()

    # پرداخت ناموفق: اعتباری اضافه نمی‌شود
    r = client.post("/wallet/topup", headers=headers, json={"amount": 100_000})
    authority2 = r.json()["redirect_url"].split("authority=")[1]
    r = client.post("/wallet/mock-pay/decision", data={"authority": authority2, "result": "fail"}, headers=headers, follow_redirects=False)
    assert r.status_code == 303
    db = SessionLocal()
    user = db.query(User).filter(User.mobile == "09120001018").first()
    assert wallet_service.ensure_wallet(db, user).balance == 200_000
    payment = db.query(Payment).filter(Payment.authority == authority2).first()
    assert payment.status == "failed"
    db.close()


def test_topup_minimum(client):
    headers, _ = _auth(client, "09120001019")
    r = client.post("/wallet/topup", headers=headers, json={"amount": 1000})
    assert r.status_code == 400


# ---------------------------------------------------------------- بسته و ادمین

def test_package_buy_and_use_via_api(client):
    partner_headers, _ = _auth(client, "09120001020")
    _become_partner(client, partner_headers, price=400_000)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    player_headers, _ = _auth(client, "09120001021")
    _topup_via_mock(client, player_headers, amount=5_000_000)

    r = client.post("/packages", headers=player_headers, json={"partner_id": 1})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["sessions_total"] == 10
    assert data["price_per_session"] == 360_000  # ۱۰٪ تخفیف روی ۴۰۰ هزار

    # رزرو با بسته: فقط کارمزد از کیف پول
    balance_before = client.get("/wallet/ledger", headers=player_headers).json()["balance"]
    r = client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": f"{d}T17:00:00"})
    assert r.json()["price"] == 360_000
    balance_after = client.get("/wallet/ledger", headers=player_headers).json()["balance"]
    from app import money

    assert balance_before - balance_after == money.payer_commission(360_000)

    db = SessionLocal()
    assert_money_consistent(db)
    db.close()


def test_admin_endpoints_and_withdrawal_settlement(client):
    # ادمین
    admin_headers, _ = _auth(client, "09120001030")
    db = SessionLocal()
    admin_user = db.query(User).filter(User.mobile == "09120001030").first()
    admin_user.role = "admin"
    db.commit()
    db.close()

    # پارتنر + بازی که انجام می‌شود تا پارتنر درآمد داشته باشد
    partner_headers, pu = _auth(client, "09120001031")
    _become_partner(client, partner_headers, price=300_000)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})
    player_headers, _ = _auth(client, "09120001032")
    _topup_via_mock(client, player_headers, amount=1_000_000)
    bid = client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": f"{d}T17:00:00"}).json()["id"]
    client.post(f"/bookings/{bid}/accept", headers=partner_headers)
    db = SessionLocal()
    b = db.get(Booking, bid)
    b.start_at = utcnow() - timedelta(hours=1)
    db.commit()
    db.close()
    client.post(f"/bookings/{bid}/complete", headers=partner_headers)

    # غیرادمین دسترسی ندارد
    assert client.get("/admin/summary", headers=player_headers).status_code == 403

    # خلاصه ادمین
    r = client.get("/admin/summary", headers=admin_headers)
    assert r.status_code == 200
    summary = r.json()
    assert summary["commission_income"] == 45_000  # ۱۵٪ از ۳۰۰ هزار
    assert summary["gmv_done"] == 300_000
    assert summary["escrow"] == 0  # همه تسویه شده

    # درخواست برداشت پارتنر — نیازمند شبای ثبت‌شده در پروفایل
    r = client.post("/wallet/withdraw", headers=partner_headers, json={"amount": 200_000})
    assert r.status_code == 400  # بدون شبا رد می‌شود
    assert "شبا" in r.json()["detail"]

    r = client.put("/me/profile", headers=partner_headers, json={"sheba": "IR" + "82" + "0" * 22})
    assert r.status_code == 200, r.text
    r = client.post("/wallet/withdraw", headers=partner_headers, json={"amount": 200_000})
    assert r.status_code == 200, r.text
    wr_id = r.json()["id"]

    r = client.get("/admin/withdrawals", headers=admin_headers)
    wr_row = next(w for w in r.json() if w["id"] == wr_id)
    assert wr_row["status"] == "pending"
    assert wr_row["sheba"].startswith("IR")

    r = client.post(f"/admin/withdrawals/{wr_id}/settle", headers=admin_headers, json={"note": "واریز به شبا"})
    assert r.status_code == 200

    db = SessionLocal()
    partner_user_row = db.get(User, pu["id"])
    assert wallet_service.ensure_wallet(db, partner_user_row).balance == 277_500 - 200_000
    assert_money_consistent(db)
    db.close()

    # پیامک‌ها
    r = client.get("/admin/sms", headers=admin_headers)
    assert r.status_code == 200 and len(r.json()) > 0


def test_me_bookings_role_and_when(client):
    partner_headers, _ = _auth(client, "09120001040")
    _become_partner(client, partner_headers)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})
    player_headers, _ = _auth(client, "09120001041")
    _topup_via_mock(client, player_headers, amount=500_000)
    client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": f"{d}T17:00:00"})

    r = client.get("/me/bookings?role=requester&when=upcoming", headers=player_headers)
    assert len(r.json()) == 1
    r = client.get("/me/bookings?role=partner&when=upcoming", headers=partner_headers)
    assert len(r.json()) == 1
    r = client.get("/me/bookings?role=requester&when=past", headers=player_headers)
    assert r.json() == []


def test_accounting_endpoint(client):
    partner_headers, _ = _auth(client, "09120001050")
    _become_partner(client, partner_headers, price=300_000)
    r = client.get("/me/accounting", headers=partner_headers)
    assert r.status_code == 200
    data = r.json()
    assert data["is_partner"] is True
    assert data["wallet_balance"] == 0
