"""داده نمایشی برای بررسی بصری سایت — فقط دیتابیس توسعه؛ همه داده‌های قبلی همان جدول‌ها پاک می‌شود."""
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import get_settings  # noqa: E402

if get_settings().is_production:
    sys.exit("این اسکریپت در محیط تولید اجرا نمی‌شود.")

from app.db import SessionLocal  # noqa: E402
from app.models import AvailabilityWindow, Base, Booking, PartnerProfile, User, utcnow  # noqa: E402
from app.services import booking as booking_service  # noqa: E402
from app.services import doubles as doubles_service  # noqa: E402
from app.services import wallet as wallet_service  # noqa: E402
from app.utils.tz import local_date_hour_to_utc, next_days  # noqa: E402

db = SessionLocal()
for table in reversed(Base.metadata.sorted_tables):
    db.execute(table.delete())


def user(n, name, role="player", sheba=None, balance=0):
    u = User(mobile=f"0913000000{n}", full_name=name, phone_verified=True, role=role, sheba=sheba,
             accepted_rules_at=utcnow())
    db.add(u)
    db.flush()
    wallet = wallet_service.ensure_wallet(db, u)
    if balance:
        wallet_service._entry(db, wallet, balance, "topup", description="شارژ نمایشی")
    return u


def partner(u, sport, level, years, price, friendly, play_type, bio, location):
    p = PartnerProfile(user_id=u.id, sport=sport, level=level, years_experience=years, hourly_price=price,
                       play_location=location, offers_friendly=friendly, play_type=play_type, bio=bio)
    db.add(p)
    db.flush()
    for i, d in enumerate(next_days(14)):
        if (i + p.id) % 3:
            db.add(AvailabilityWindow(partner_id=p.id, date=d, start_hour=9, end_hour=12))
            db.add(AvailabilityWindow(partner_id=p.id, date=d, start_hour=16, end_hour=21))
    db.flush()
    return p


admin = user(1, "مدیر سایت", role="admin")
ali = user(2, "علی رضایی", sheba="IR130540102680020087909002")
sara = user(3, "سارا محمدی")
reza = user(4, "رضا کریمی", balance=2_000_000)
mina = user(5, "مینا احدی", balance=1_500_000)
nima = user(6, "نیما صادقی", balance=2_000_000)

p_ali = partner(ali, "tennis", "advanced", 8, 400_000, True, "both",
                "هشت سال سابقه بازی و تمرین مسابقه‌ای. برای کسانی که می‌خواهند سرویس و بازی پای تور را بهتر کنند.", "مجموعه تنیس فرهنگیان")
p_sara = partner(sara, "beach_tennis", "pro", 10, 500_000, True, "doubles", "تمرین دوبل تنیس ساحلی، از سطح متوسط به بالا.", "زمین ساحلی صفاییه")
p_reza = partner(reza, "paddle", "intermediate", 3, 350_000, False, "both", "", "باشگاه پدل آفتاب")

# بازی‌های گذشته با نظر
for i, (who, stars, text) in enumerate([
    (nima, 5, "خیلی منظم و دقیق. بعد از دو جلسه سرویسم کاملاً عوض شد."),
    (reza, 4, "تمرین خوبی بود، فقط زمین کمی شلوغ بود."),
]):
    b = Booking(requester_id=who.id, partner_id=p_ali.id, start_at=utcnow().replace(minute=30, second=0, microsecond=0) - timedelta(days=6 + i * 5),
                price=400_000, status="pending")
    db.add(b)
    db.flush()
    wallet_service.hold_booking_funds(db, b)
    wallet_service.settle_commission(db, b)
    wallet_service.payout_partner(db, b)
    b.status, b.rating, b.review = "done", stars, text


def slot(p):
    """نزدیک‌ترین ساعت آزاد فردا به بعد"""
    w = db.query(AvailabilityWindow).filter(AvailabilityWindow.partner_id == p.id, AvailabilityWindow.date >= next_days(2)[1],
                                            AvailabilityWindow.start_hour == 16).order_by(AvailabilityWindow.date).first()
    return w.date


d = slot(p_ali)
b1 = booking_service.create_booking(db, mina, p_ali, local_date_hour_to_utc(d, 17))
booking_service.accept_booking(db, ali, b1.id)
booking_service.create_booking(db, nima, p_ali, local_date_hour_to_utc(d, 18), match_type="doubles")

days = next_days(6)
doubles_service.create_match(db, ali, "tennis", days[1], 18, "مجموعه تنیس فرهنگیان", "intermediate", 1, "زمین رزرو شده و سه نفریم.")
m = doubles_service.create_match(db, sara, "paddle", days[2], 17, "باشگاه پدل آفتاب", "advanced", 3, "")
doubles_service.join_match(db, reza, m.id)
doubles_service.create_match(db, nima, "beach_tennis", days[4], 9, "زمین ساحلی صفاییه", "beginner", 1, "تازه شروع کرده‌ام.", "singles")

db.commit()
wallet_service.verify_ledger_integrity(db)
print("seed ok:", db.query(User).count(), "users,", db.query(PartnerProfile).count(), "partners")
db.close()
