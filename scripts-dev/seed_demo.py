"""داده نمایشی برای بررسی بصری سایت (فقط دیتابیس توسعه)."""
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.db import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    AvailabilityWindow,
    DoubleMatch,
    DoubleMatchPlayer,
    PartnerProfile,
    SiteNotification,
    User,
)
from app.services import wallet as wallet_service  # noqa: E402
from app.utils.tz import next_days  # noqa: E402
from app.models import utcnow  # noqa: E402

db = SessionLocal()

# کاربران
def upsert_user(mobile, name, role="player", sheba=None):
    u = db.query(User).filter(User.mobile == mobile).first()
    if u is None:
        u = User(mobile=mobile, full_name=name, phone_verified=True, role=role, sheba=sheba)
        db.add(u)
        db.flush()
    u.full_name = name
    u.accepted_rules_at = u.accepted_rules_at or utcnow()
    return u

admin = upsert_user("09130000001", "مدیر سایت", role="admin")
ali = upsert_user("09130000002", "علی رضایی", sheba="IR820540102680020087909002")
sara = upsert_user("09130000003", "سارا محمدی", sheba="IR120620000000100034556001")
reza = upsert_user("09130000004", "رضا کریمی")
mina = upsert_user("09130000005", "مینا احدی")

# پارتنرها
def upsert_partner(user, sport, level, years, price, loc, friendly, play_type, bio):
    p = db.query(PartnerProfile).filter(PartnerProfile.user_id == user.id).first()
    if p is None:
        p = PartnerProfile(user_id=user.id, sport=sport, level=level, years_experience=years,
                           hourly_price=price, play_location=loc, offers_friendly=friendly,
                           play_type=play_type, bio=bio)
        db.add(p)
        db.flush()
        return p
    p.sport, p.level, p.years_experience, p.hourly_price = sport, level, years, price
    p.play_location, p.offers_friendly, p.play_type, p.bio = loc, friendly, play_type, bio
    return p

p1 = upsert_partner(ali, "tennis", "advanced", 8, 400_000, "یزد", True, "both",
                    "پارتنر تنیس با ۸ سال سابقه؛ بازی تکی و دوبل، مناسب تمرین مسابقه‌ای.")
p2 = upsert_partner(sara, "beach_tennis", "pro", 10, 500_000, "یزد", True, "doubles",
                    "قهرمان تنیس ساحلی استان؛ فقط بازی دوبل.")
p3 = upsert_partner(reza, "paddle", "intermediate", 3, 350_000, "یزد", False, "both",
                    "عاشق پدل! سطح متوسط، منتظر هم‌بازی هستم.")

# زمان آزاد
db.query(AvailabilityWindow).delete()
for p in (p1, p2, p3):
    for i, d in enumerate(next_days(10)):
        if (i + p.id) % 2 == 0:
            db.add(AvailabilityWindow(partner_id=p.id, date=d, start_hour=9, end_hour=13))
            db.add(AvailabilityWindow(partner_id=p.id, date=d, start_hour=16, end_hour=21))

# کیف پول شارژ برای نمایش
w = wallet_service.ensure_wallet(db, mina)
if w.balance < 900_000:
    wallet_service._entry(db, w, 900_000, "topup", description="شارژ نمایشی")

# بازی دوبل
db.query(DoubleMatchPlayer).delete()
db.query(DoubleMatch).delete()
d1 = next_days(2)[0]
d2 = next_days(4)[0]
m1 = DoubleMatch(creator_id=ali.id, sport="tennis", date=d1, start_hour=18, location="مجموعه تنیس فرهنگیان یزد",
                 level="intermediate", players_needed=1, note="زمین رزرو شده؛ فقط یک نفر دیگر لازم داریم!", status="open")
m2 = DoubleMatch(creator_id=sara.id, sport="paddle", date=d2, start_hour=17, location="باشگاه پدل آفتاب",
                 level="advanced", players_needed=2, note="دو نفر برای دوبل پدل حرفه‌ای", status="open")
db.add_all([m1, m2])
db.flush()
db.add_all([
    DoubleMatchPlayer(match_id=m1.id, user_id=ali.id),
    DoubleMatchPlayer(match_id=m2.id, user_id=sara.id),
    DoubleMatchPlayer(match_id=m2.id, user_id=reza.id),
])

# اعلان نمونه برای علی
if not db.query(SiteNotification).filter(SiteNotification.user_id == ali.id).count():
    db.add(SiteNotification(user_id=ali.id, kind="request", title="🎾 درخواست بازی از مینا احدی",
                            body="درخواست بازی جدید از مینا احدی ثبت شد. برای پاسخ به سایت مراجعه کنید.",
                            link="/bookings"))
    db.add(SiteNotification(user_id=ali.id, kind="doubles", title="👥 رضا کریمی به بازی دوبل شما پیوست",
                            body="رضا کریمی به بازی شما پیوست.", link="/doubles"))

db.commit()
print("seed ok:", db.query(User).count(), "users,", db.query(PartnerProfile).count(), "partners")
db.close()
