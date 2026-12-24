"""تست قابلیت‌های جدید — شبا، تکی/دوبل، پدل، درگاه مستقیم رزرو/بسته، اعلان‌ها، بازی دوبل."""
from datetime import timedelta

from app.db import SessionLocal
from app.models import Booking, Payment, SiteNotification, User
from app.services import wallet as wallet_service
from app.utils.tz import naive_utc_to_tehran, utcnow

from .conftest import assert_money_consistent


def _auth(client, mobile="09123000001"):
    r = client.post("/auth/otp/request", json={"mobile": mobile})
    assert r.status_code == 200, r.text
    code = r.json()["dev_code"]
    r = client.post("/auth/otp/verify", json={"mobile": mobile, "code": code})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["user"]


def _become_partner(client, headers, price=300_000, sport="tennis", play_type="both"):
    r = client.put("/me/profile", headers=headers, json={
        "full_name": "پارتنر تست",
        "partner": {
            "sport": sport, "level": "advanced", "years_experience": 5,
            "hourly_price": price, "play_location": "یزد",
            "offers_friendly": True, "play_type": play_type, "bio": "",
        },
    })
    assert r.status_code == 200, r.text


VALID_SHEBA = "IR130540102680020087909002"


# ---------------------------------------------------------------- شبا و برداشت

def test_sheba_validation_and_mask(client):
    headers, user = _auth(client, "09123000010")

    # شبای کوتاه رد می‌شود
    r = client.put("/me/profile", headers=headers, json={"sheba": "IR123"})
    assert r.status_code in (400, 422)

    # شبای معتبر ذخیره می‌شود و در پروفایل برمی‌گردد
    r = client.put("/me/profile", headers=headers, json={"sheba": VALID_SHEBA.lower()})
    assert r.status_code == 200
    r = client.get("/me/profile", headers=headers)
    assert r.json()["sheba"] == VALID_SHEBA


def test_withdraw_stores_sheba(client):
    headers, user = _auth(client, "09123000011")
    r = client.put("/me/profile", headers=headers, json={"sheba": VALID_SHEBA})
    assert r.status_code == 200

    # شارژ از درگاه آزمایشی
    r = client.post("/wallet/topup", headers=headers, json={"amount": 100_000})
    authority = r.json()["redirect_url"].split("authority=")[1]
    client.post("/wallet/mock-pay/decision", data={"authority": authority, "result": "success"}, headers=headers)

    r = client.post("/wallet/withdraw", headers=headers, json={"amount": 100_000})
    assert r.status_code == 200, r.text

    db = SessionLocal()
    from app.models import WithdrawalRequest

    wr = db.query(WithdrawalRequest).filter(WithdrawalRequest.user_id == user["id"]).first()
    assert wr.sheba == VALID_SHEBA
    db.close()


# ---------------------------------------------------------------- تکی/دوبل و پدل

def test_match_type_and_play_type_rules(client):
    partner_headers, _ = _auth(client, "09123000020")
    _become_partner(client, partner_headers, play_type="doubles")  # فقط دوبل
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    player_headers, _ = _auth(client, "09123000021")
    r = client.post("/wallet/topup", headers=player_headers, json={"amount": 500_000})
    authority = r.json()["redirect_url"].split("authority=")[1]
    client.post("/wallet/mock-pay/decision", data={"authority": authority, "result": "success"}, headers=player_headers)

    # درخواست تکی رد می‌شود چون پارتنر فقط دوبل بازی می‌کند
    r = client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": f"{d}T17:00:00"})
    assert r.status_code == 400
    assert "دوبل" in r.json()["detail"]

    # درخواست دوبل قبول می‌شود و match_type ذخیره می‌شود
    r = client.post("/bookings", headers=player_headers, json={
        "partner_id": 1, "start": f"{d}T17:00:00", "match_type": "doubles",
    })
    assert r.status_code == 200, r.text
    assert r.json()["match_type"] == "doubles"


def test_paddle_sport(client):
    headers, _ = _auth(client, "09123000030")
    _become_partner(client, headers, sport="paddle")
    r = client.get("/partners?sport=paddle", headers=headers)
    assert r.status_code == 200
    assert len(r.json()) == 1
    assert r.json()[0]["sport"] == "paddle"
    assert r.json()[0]["play_type"] == "both"


# ---------------------------------------------------------------- درگاه مستقیم (کیف پول خالی)

def test_booking_gateway_fallback_auto_creates_booking(client):
    """کیف پول خالی → درگاه برای کسری مبلغ باز می‌شود → پس از پرداخت، رزرو خودکار ثبت می‌شود."""
    partner_headers, _ = _auth(client, "09123000040")
    _become_partner(client, partner_headers, price=300_000)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    player_headers, player_user = _auth(client, "09123000041")
    # بدون هیچ شارژی، فرم رزرو UI → ریدایرکت به درگاه
    r = client.post("/ui/bookings", data={
        "partner_id": 1, "date": d, "hour": 17, "match_type": "singles",
    }, headers=player_headers, follow_redirects=False)
    assert r.status_code == 303, r.text
    assert "/wallet/mock-pay" in r.headers["location"]

    authority = r.headers["location"].split("authority=")[1]
    db = SessionLocal()
    payment = db.query(Payment).filter(Payment.authority == authority).first()
    assert payment.purpose == "booking"
    assert payment.amount == 300_000 + 22_500  # دقیقاً کسری لازم (قیمت + کارمزد ۷.۵٪)
    db.close()

    # پرداخت موفق → رزرو خودکار + ریدایرکت به رزروها
    r = client.post("/wallet/mock-pay/decision", data={"authority": authority, "result": "success"},
                    headers=player_headers, follow_redirects=False)
    assert r.status_code == 303
    assert "/bookings" in r.headers["location"]

    db = SessionLocal()
    booking = db.query(Booking).filter(Booking.requester_id == player_user["id"]).first()
    assert booking is not None and booking.status == "pending"
    assert booking.match_type == "singles"
    payment = db.query(Payment).filter(Payment.authority == authority).first()
    assert "رزرو شماره" in payment.result_note
    # پول واریز و همان لحظه رزرو شده — موجودی صفر و پایایی پول برقرار
    player_row = db.get(User, player_user["id"])
    assert wallet_service.ensure_wallet(db, player_row).balance == 0
    assert_money_consistent(db)
    db.close()


def test_package_gateway_fallback_auto_purchases(client):
    partner_headers, _ = _auth(client, "09123000050")
    _become_partner(client, partner_headers, price=400_000)

    player_headers, player_user = _auth(client, "09123000051")
    r = client.post("/ui/packages/buy", data={"partner_id": 1},
                    headers=player_headers, follow_redirects=False)
    assert r.status_code == 303
    assert "/wallet/mock-pay" in r.headers["location"]
    authority = r.headers["location"].split("authority=")[1]

    db = SessionLocal()
    payment = db.query(Payment).filter(Payment.authority == authority).first()
    assert payment.purpose == "package"
    assert payment.amount == 360_000 * 10  # کل بسته با ۱۰٪ تخفیف
    db.close()

    r = client.post("/wallet/mock-pay/decision", data={"authority": authority, "result": "success"},
                    headers=player_headers, follow_redirects=False)
    assert r.status_code == 303
    assert "/me/packages" in r.headers["location"]

    r = client.get("/me/packages", headers=player_headers)
    assert len(r.json()) == 1
    assert r.json()[0]["sessions_remaining"] == 10

    db = SessionLocal()
    assert_money_consistent(db)
    db.close()


# ---------------------------------------------------------------- اعلان‌های درون‌سایتی

def test_site_notifications_flow(client):
    partner_headers, partner_user = _auth(client, "09123000060")
    _become_partner(client, partner_headers)
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()
    client.post("/me/availability", headers=partner_headers, json={"date": d, "start_hour": 10, "end_hour": 20})

    player_headers, _ = _auth(client, "09123000061")
    r = client.post("/wallet/topup", headers=player_headers, json={"amount": 500_000})
    authority = r.json()["redirect_url"].split("authority=")[1]
    client.post("/wallet/mock-pay/decision", data={"authority": authority, "result": "success"}, headers=player_headers)

    # قبل از رزرو، اعلانی نیست
    r = client.get("/notifications/unread-count", headers=partner_headers)
    assert r.json()["count"] == 0

    r = client.post("/bookings", headers=player_headers, json={"partner_id": 1, "start": f"{d}T17:00:00"})
    assert r.status_code == 200
    bid = r.json()["id"]

    # پارتنر بلافاصله اعلان خوانده‌نشده دارد (درخواست بازی)
    r = client.get("/notifications/unread-count", headers=partner_headers)
    assert r.json()["count"] == 1

    # پذیرش → اعلان برای بازیکن
    client.post(f"/bookings/{bid}/accept", headers=partner_headers)
    r = client.get("/notifications/unread-count", headers=player_headers)
    assert r.json()["count"] == 1

    # علامت‌گذاری همه به‌عنوان خوانده‌شده
    r = client.post("/notifications/read-all", headers=partner_headers, follow_redirects=False)
    assert r.status_code == 303
    r = client.get("/notifications/unread-count", headers=partner_headers)
    assert r.json()["count"] == 0

    db = SessionLocal()
    notif = db.query(SiteNotification).filter(SiteNotification.user_id == partner_user["id"]).first()
    assert notif.kind == "request"
    assert notif.read_at is not None
    db.close()


# ---------------------------------------------------------------- بازی دوبل

def test_doubles_board_flow(client):
    creator_headers, creator = _auth(client, "09123000070")
    joiner_headers, joiner = _auth(client, "09123000071")
    d = (naive_utc_to_tehran(utcnow() + timedelta(days=2))).date().isoformat()

    # ساخت دعوت‌نامه: به ۱ نفر دیگر نیاز دارد
    r = client.post("/doubles", headers=creator_headers, json={
        "sport": "paddle", "date": d, "start_hour": 18,
        "location": "یزد", "level": "intermediate", "players_needed": 1, "note": "بیایید بازی کنیم",
    })
    assert r.status_code == 200, r.text
    match_id = r.json()["id"]
    assert r.json()["joined_count"] == 1  # سازنده خودش نفر اول

    # دعوت‌نامه در فهرست است
    r = client.get("/doubles", headers=joiner_headers)
    assert len(r.json()) == 1

    # سازنده نمی‌تواند دوباره پیوند شود
    r = client.post(f"/doubles/{match_id}/join", headers=creator_headers)
    assert r.status_code == 400

    # پیوستن نفر دوم → تکمیل ظرفیت → full + اعلان به سازنده
    r = client.post(f"/doubles/{match_id}/join", headers=joiner_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "full"

    r = client.get("/notifications/unread-count", headers=creator_headers)
    assert r.json()["count"] == 1  # اعلان پیوستن

    # نفر سوم جا ندارد
    third_headers, _ = _auth(client, "09123000072")
    r = client.post(f"/doubles/{match_id}/join", headers=third_headers)
    assert r.status_code == 400

    # ترک توسط بازیکن → دوباره باز می‌شود
    r = client.post(f"/doubles/{match_id}/leave", headers=joiner_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "open"

    # سازنده نمی‌تواند ترک کند؛ فقط لغو
    r = client.post(f"/doubles/{match_id}/leave", headers=creator_headers)
    assert r.status_code == 400
    r = client.post(f"/doubles/{match_id}/cancel", headers=creator_headers)
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"

    # لغو‌شده در فهرست پیشِ رو نیست
    r = client.get("/doubles", headers=joiner_headers)
    assert r.json() == []


def test_doubles_date_validation(client):
    headers, _ = _auth(client, "09123000080")
    past = (naive_utc_to_tehran(utcnow() - timedelta(days=2))).date().isoformat()
    r = client.post("/doubles", headers=headers, json={
        "sport": "tennis", "date": past, "start_hour": 18,
    })
    assert r.status_code == 400
    assert "گذشته" in r.json()["detail"]


# ---------------------------------------------------------------- قوانین هنگام ورود

def test_rules_gate_middleware_shows_rules_once(client):
    """کاربر تازهوارد صفحات را تا زمان پذیرش قوانین نمی‌بیند؛ بعد از پذیرش آزاد است."""
    headers, user = _auth(client, "09123000090")
    db = SessionLocal()
    u = db.get(User, user["id"])
    u.accepted_rules_at = None
    u.password_hash = None
    db.commit()
    db.close()

    # اول تعیین رمز، بعد قوانین
    token = headers["Authorization"].split(" ", 1)[1]
    r = client.get("/partners", cookies={"token": token}, follow_redirects=False, headers={"Accept": "text/html"})
    assert r.status_code == 303 and r.headers["location"] == "/password?next=/partners"
    db = SessionLocal()
    db.get(User, user["id"]).password_hash = "test"
    db.commit()
    db.close()
    r = client.get("/partners", cookies={"token": token}, follow_redirects=False,
                   headers={"Accept": "text/html"})
    assert r.status_code == 303
    assert r.headers["location"].startswith("/rules?next=")

    # درخواست JSON تحت تأثیر نیست
    r = client.get("/partners", headers=headers)
    assert r.status_code == 200

    # پذیرش قوانین → دیگر ریدایرکتی نیست
    assert client.post("/me/accept-rules", headers=headers).status_code == 200
    r = client.get("/partners", cookies={"token": token}, follow_redirects=False,
                   headers={"Accept": "text/html"})
    assert r.status_code == 200
