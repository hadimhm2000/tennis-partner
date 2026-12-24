"""داده نمایشی برای بررسی بصری سایت — فقط دیتابیس توسعه؛ همه داده‌های قبلی همان جدول‌ها پاک می‌شود."""
import os
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import get_settings  # noqa: E402

if get_settings().is_production:
    sys.exit("این اسکریپت در محیط تولید اجرا نمی‌شود.")

from app.db import SessionLocal  # noqa: E402
from app.models import AvailabilityWindow, Base, Booking, CoachReview, Credential, PartnerProfile, PartnerSport, User, utcnow  # noqa: E402
from app.services import booking as booking_service  # noqa: E402
from app.services import chat, coaching, passwords
from app.services import doubles as doubles_service  # noqa: E402
from app.services import wallet as wallet_service  # noqa: E402
from app.utils.tz import local_date_hour_to_utc, next_days, tehran_now  # noqa: E402

PASSWORD = passwords.hash_password("Setar3-Yazd")  # رمز همه حساب‌های نمایشی
db = SessionLocal()
for table in reversed(Base.metadata.sorted_tables):
    db.execute(table.delete())


def user(n, name, role="player", sheba=None, balance=0):
    u = User(mobile=f"0913000000{n}", full_name=name, phone_verified=True, role=role, sheba=sheba,
             accepted_rules_at=utcnow(), password_hash=PASSWORD)
    db.add(u)
    db.flush()
    wallet = wallet_service.ensure_wallet(db, u)
    if balance:
        wallet_service._entry(db, wallet, balance, "topup", description="شارژ نمایشی")
    return u


def partner(u, offers, years, friendly, play_type, bio, location):
    p = PartnerProfile(user_id=u.id, years_experience=years, sports=[PartnerSport(sport=s, level=lv, hourly_price=pr) for s, lv, pr in offers],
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

p_ali = partner(ali, [("tennis", "advanced", 400_000), ("pickleball", "intermediate", 280_000)], 8, True, "both",
                "هشت سال سابقه بازی و تمرین مسابقه‌ای. برای کسانی که می‌خواهند سرویس و بازی پای تور را بهتر کنند.", "مجموعه تنیس فرهنگیان")
p_sara = partner(sara, [("beach_tennis", "pro", 750_000)], 10, True, "doubles", "تمرین دوبل تنیس ساحلی، از سطح متوسط به بالا.", "زمین ساحلی صفاییه")
p_reza = partner(reza, [("paddle", "intermediate", 350_000)], 3, False, "both", "", "باشگاه پدل آفتاب")

# بازی‌های گذشته با نظر
for i, (who, stars, text) in enumerate([
    (nima, 5, "خیلی منظم و دقیق. بعد از دو جلسه سرویسم کاملاً عوض شد."),
    (reza, 4, "تمرین خوبی بود، فقط زمین کمی شلوغ بود."),
]):
    b = Booking(requester_id=who.id, partner_id=p_ali.id, sport="tennis", start_at=utcnow().replace(minute=30, second=0, microsecond=0) - timedelta(days=6 + i * 5),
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

doubles_service.create_match(db, mina, "pickleball", days[3], 19, "سالن پیکل‌بال آزادی", "intermediate", 2, "")

for who, kind, title, issuer, year, ok in [
    (ali, "honor", "مقام دوم دوبل مردان استان", "هیئت تنیس یزد", 1402, True),
    (ali, "coaching", "مربیگری درجه ۳", "فدراسیون تنیس", 1400, False),
    (sara, "coaching", "مربیگری درجه ۲", "فدراسیون تنیس", 1399, True),
    (sara, "referee", "داوری درجه ۳", "فدراسیون تنیس", 1401, False),
]:
    db.add(Credential(user_id=who.id, kind=kind, title=title, issuer=issuer, year=year, verified_at=utcnow() if ok else None))

# مربی با شاگرد، کلاس گذشته و آینده، حساب و پیام
c_sara = coaching.create_profile(
    db, sara, sports_csv=",tennis,beach_tennis,", formats_csv=",private,semi,", years_experience=10,
    location="یزد، مجموعه تنیس فرهنگیان", session_price=600_000,
    bio="از پایه تا سطح مسابقه. برای کودکان راکت و توپ مناسب سن دارم.")
c_ali = coaching.create_profile(db, ali, sports_csv=",tennis,", formats_csv=",group,", years_experience=4,
                                location="یزد، باشگاه آزادی", session_price=None, bio="")
s_mina = coaching.save_student(db, c_sara, "مینا احدی", mina.mobile, 600_000, "فورهند خوب، سرویس نیاز به کار دارد")
s_omid = coaching.save_student(db, c_sara, "امید حسینی", "09350000011", 500_000, "")
s_tara = coaching.save_student(db, c_sara, "تارا نوری", "09350000012", 500_000, "")
today = tehran_now().date()
for back in (9, 6, 2):
    coaching.create_classes(db, c_sara, "tennis", today - timedelta(days=back), 17 * 60, 60, "زمین ۲ فرهنگیان", 150_000, "",
                            {s_mina.id: 600_000} if back != 6 else {s_omid.id: 500_000, s_tara.id: 500_000})
coaching.create_classes(db, c_sara, "tennis", today + timedelta(days=1), 17 * 60 + 30, 90, "زمین ۲ فرهنگیان", 200_000, "", {s_mina.id: 600_000}, weeks=8)
coaching.create_classes(db, c_sara, "beach_tennis", today + timedelta(days=3), 9 * 60, 60, "زمین ساحلی صفاییه", 0, "", {s_omid.id: 500_000, s_tara.id: 500_000})
coaching.add_entry(db, c_sara, "received", 600_000, today - timedelta(days=8), "کارت به کارت", s_mina)
coaching.add_entry(db, c_sara, "received", 500_000, today - timedelta(days=1), "", s_omid)
coaching.add_entry(db, c_sara, "expense", 420_000, today - timedelta(days=3), "یک بسته توپ", None)
db.add(CoachReview(coach_id=c_sara.id, user_id=mina.id, rating=5, body="با حوصله توضیح می‌دهد و برای هر جلسه برنامه دارد."))
conv = chat.start(db, c_sara, nima, "سلام. برای کلاس خصوصی تنیس می‌خواستم هماهنگ کنم.\nسطح من: مبتدی\nوقت آزاد: یکشنبه و سه‌شنبه عصر", True)
chat.send(db, conv, sara, "سلام نیما جان. سه‌شنبه‌ها ساعت ۱۹ جا دارم. جلسه اول را سه‌شنبه همین هفته بگذاریم؟")
chat.send(db, conv, nima, "عالی است، می‌آیم.")

db.commit()
wallet_service.verify_ledger_integrity(db)
print("seed ok:", db.query(User).count(), "users,", db.query(PartnerProfile).count(), "partners")
db.close()
