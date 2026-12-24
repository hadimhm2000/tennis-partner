"""رمز عبور: قواعد، تعیین اجباری، ورود، سقف تلاش و بسته شدن نشست‌های قبلی."""
import time

import pytest

from app.db import SessionLocal
from app.models import LoginAttempt, User
from app.security import create_access_token
from app.services import passwords
from app.services.errors import DomainError

from .conftest import make_user
from .test_regressions import FA, browser

GOOD = "Baran-Yazd-88"


@pytest.fixture()
def fresh(db):
    user = make_user(db, name="مینا احدی")
    user.password_hash = None
    db.commit()
    return user


def token(user, via="otp", age=0):
    import jwt

    from app.config import get_settings

    raw = create_access_token(user.id, user.role, user.session_version, via)
    if age:
        s = get_settings()
        data = jwt.decode(raw, s.jwt_secret, algorithms=["HS256"])
        data["iat"] = int(time.time()) - age
        raw = jwt.encode(data, s.jwt_secret, algorithm="HS256")
    return raw


@pytest.mark.parametrize("raw,missing", [
    ("Ab1", {"length", "guess"}), ("alllower99", {"case"}), ("NoDigitsHere", {"digit"}), ("Password2026", {"guess"}),
    ("Aa123456zz", {"guess"}), ("Aa09123456789", {"guess"}), ("Aaaaaaa1", {"guess"}), (GOOD, set()), ("Tavana۴۷باران", set()),
])
def test_rules(raw, missing):
    assert set(passwords.failed_rules(raw, "09123456789")) == missing


def test_hash_is_salted_and_digit_script_does_not_matter():
    a, b = passwords.hash_password("Tavana47x"), passwords.hash_password("Tavana47x")
    assert a != b and "Tavana" not in a
    assert passwords.matches("Tavana۴۷x", a) and not passwords.matches("tavana47x", a) and not passwords.matches("x", None)


def test_password_is_required_after_login_then_works(fresh):
    c = browser(fresh)
    assert c.get("/me/wallet").headers["location"] == "/password?next=/me/wallet"
    page = c.get("/password?next=/me/wallet").text
    assert "دست‌کم ۸ نویسه" in page and "رمز فعلی" not in page
    r = c.post("/password", data={"password": "12345678", "next": "/me/wallet"})
    assert r.status_code == 422 and 'id="err-password"' in r.text and "12345678" not in r.text.split("err-password")[1][:60]
    r = c.post("/password", data={"password": GOOD, "next": "/me/wallet"})
    assert r.headers["location"] == "/me/wallet"

    c = browser()
    r = c.post("/login/password", data={"mobile": fresh.mobile.translate(FA), "password": GOOD, "next": "/me"})
    assert r.status_code == 303 and r.headers["location"] == "/me"
    assert c.get("/me").status_code == 200


def test_wrong_password_unknown_number_and_no_password_look_the_same(db, fresh):
    known = make_user(db)
    passwords.set_password(known, GOOD)
    db.commit()
    texts = set()
    for mobile in (known.mobile, fresh.mobile, "09990000000"):
        with pytest.raises(DomainError) as e:
            passwords.login(db, mobile, "Wrong-Pass-1")
        texts.add((e.value.message, e.value.status_code))
    assert len(texts) == 1


def test_lockout_even_with_right_password_and_reset_on_success(db):
    user = make_user(db)
    passwords.set_password(user, GOOD)
    db.commit()
    for _ in range(passwords.MAX_TRIES - 1):
        with pytest.raises(DomainError):
            passwords.login(db, user.mobile, "Wrong-Pass-1")
    assert passwords.login(db, user.mobile, GOOD).id == user.id
    db.commit()
    for _ in range(passwords.MAX_TRIES):
        with pytest.raises(DomainError):
            passwords.login(db, user.mobile, "Wrong-Pass-1")
    with pytest.raises(DomainError) as e:
        passwords.login(db, user.mobile, GOOD)
    assert e.value.status_code == 429
    db.query(LoginAttempt).update({LoginAttempt.created_at: LoginAttempt.created_at.type.python_type(2020, 1, 1)})
    db.commit()
    assert passwords.login(db, user.mobile, GOOD).id == user.id


def test_change_needs_current_and_closes_other_sessions(db):
    user = make_user(db)
    passwords.set_password(user, GOOD)
    db.commit()
    here, other = browser(), browser()
    for c in (here, other):
        c.cookies.set("token", token(user, "password"))
    assert "رمز فعلی" in here.get("/password").text
    assert 'id="err-current"' in here.post("/password", data={"password": "Another-Good-7", "current": "nope"}).text
    r = here.post("/password", data={"password": "Another-Good-7", "current": GOOD})
    assert r.status_code == 303
    here.cookies.clear()
    here.cookies.set("token", r.cookies["token"])
    assert here.get("/me").status_code == 200
    assert other.get("/me").headers["location"].startswith("/login")
    with SessionLocal() as s:
        assert passwords.matches("Another-Good-7", s.get(User, user.id).password_hash)


def test_forgotten_password_reset_only_right_after_sms_login(db):
    user = make_user(db)
    passwords.set_password(user, GOOD)
    db.commit()
    stale, now = browser(), browser()
    stale.cookies.set("token", token(user, "otp", age=3600))
    now.cookies.set("token", token(user, "otp"))
    assert "رمز فعلی" in stale.get("/password").text
    assert stale.post("/password", data={"password": "Another-Good-7"}).status_code == 401
    assert "رمز فعلی" not in now.get("/password").text
    assert now.post("/password", data={"password": "Another-Good-7"}).status_code == 303
