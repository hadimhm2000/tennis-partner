# ست یار — نسخه واقعی (FastAPI)

بازارچه رزرو پارتنر تمرینی **تنیس**، **تنیس ساحلی** و **پدل**، بر اساس سند
«پلن توسعه پایتون: هم‌بازی و پارتنر تمرینی تنیس»:

- رشته‌ها: تنیس، تنیس ساحلی، پدل و پیکل‌بال. پارتنر برای هر رشته **نرخ و سطح جدا** (یا یک نرخ برای همه) می‌گذارد؛ محدوده قیمت وجود ندارد.
- **بخش مربیان:** صفحه عمومی، پیام، شاگردها، کلاس‌ها، دفتر حساب و اشتراک (بخش ۴.۱).
- بازیکن ساعت را انتخاب و از کیف پول پرداخت می‌کند؛ اگر کیف پول کافی نباشد
  **درگاه پرداخت برای همان مبلغ باز می‌شود** و پس از پرداخت، رزرو خودکار ثبت می‌گردد.
- همه مبلغ‌ها **عدد صحیح** تومان هستند و همه تغییرات مالی داخل **یک تراکنش** دیتابیس انجام می‌شود.
- بیش از ۱۵۰ تست، از جمله درخواست‌های هم‌زمان روی PostgreSQL، پایایی پول را ثابت می‌کنند.

## امکانات

| برای بازیکن | برای پارتنر |
|---|---|
| بازی رایگان: ساختن، پیوستن و **لینک دعوت** که بدون ورود باز می‌شود (`/doubles/{id}`) | ثبت زمان آزاد برای **چند روز با هم** |
| جای خالی هر بازی روی زمین همان رشته دیده می‌شود | درخواست‌های منتظر پاسخ در صفحه خانه، با پذیرفتن و رد کردن در همان‌جا |
| تقویم ساعت‌های پارتنر و **«آزاد شد خبرم کن»** برای ساعت پُر | صفحه درآمد و برداشت به شبا |
| **مرور رزرو** پیش از پرداخت: قیمت، کارمزد، جمع و قانون لغو | صفحه عمومی با امتیاز و نظر بازیکن‌ها |
| **پیش‌نمایش لغو**: دقیقاً چه مبلغی برمی‌گردد | |
| صفحه خانه با بازی بعدی و زمان مانده، **افزودن به تقویم گوشی** (`.ics`) و رزرو دوباره | |
| نصب روی گوشی (PWA) و صفحه «اینترنت قطع است» | |

همه بدون CDN: فونت، استایل و اسکریپت از خود سایت می‌آیند و مرحله ساخت (npm) وجود ندارد.

---

## ۱) راه‌اندازی سریع (توسعه — SQLite، بدون Redis)

```bash
cd tennis-partner
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt -c constraints.txt

cp .env.example .env            # پیش‌فرض‌ها برای توسعه آماده است
python -m alembic upgrade head  # ساخت جدول‌ها
python scripts-dev/seed_demo.py # اختیاری: داده نمایشی (دیتابیس توسعه را پاک می‌کند)
python -m uvicorn app.main:app --reload
```

سپس مرورگر: `http://localhost:8000`

- ورود با شماره موبایل و کد پیامکی است. در حالت توسعه (`APP_DEV_MODE=true`)
  کد روی صفحه ورود نشان داده می‌شود (بدون نیاز به پنل پیامک).
- درگاه پرداخت «آزمایشی» داخل سایت است (`APP_PAYMENT_PROVIDER=mock`) — دکمه
  «پرداخت موفق» همان مسیر تأیید سمت سرور درگاه واقعی را طی می‌کند.
- مستندات تعاملی API: `http://localhost:8000/docs`

**مخفی کردن کد OTP:** در `.env` مقدار `APP_DEV_MODE=false` (در تولید اجباری).

## ۲) استقرار تولید (Docker Compose — PostgreSQL)

۱. `.env` را بسازید و این‌ها را پر کنید:

```bash
cp .env.example .env
```

| کلید | مقدار |
|---|---|
| `POSTGRES_PASSWORD` | رمز دیتابیس |
| `APP_JWT_SECRET` | خروجی `openssl rand -hex 32` |
| `APP_BASE_URL` | `https://دامنه` |
| `APP_PAYMENT_PROVIDER` | `zarinpal` |
| `APP_ZARINPAL_MERCHANT_ID` و `APP_ZARINPAL_SANDBOX=false` | از پنل زرین‌پال |
| `APP_SMS_PROVIDER` و کلیدهایش | `kavenegar` یا `melipayamak` |

اگر چیزی ناامن بماند (درگاه آزمایشی، کلید پیش‌فرض، ...) برنامه بالا نمی‌آید و دلیلش را می‌نویسد.

۲. گواهی HTTPS بگیرید. ورود بدون HTTPS کار نمی‌کند، چون کوکی فقط امن فرستاده می‌شود.

```bash
docker compose up -d nginx            # پورت ۸۰ برای تأیید دامنه
docker run --rm -v tennis-partner_certs:/etc/letsencrypt -v tennis-partner_acme:/var/www/certbot \
  certbot/certbot certonly --webroot -w /var/www/certbot -d example.ir
sed -i 's/example.ir/دامنه-شما/g' nginx/https.conf
```

۳. سایت را بالا بیاورید. مایگریشن دیتابیس خودکار پیش از `web` اجرا می‌شود.

```bash
docker compose -f docker-compose.yml -f docker-compose.https.yml up -d --build
```

سرویس‌ها: `db`، `redis`، `migrate` (یک‌بار)، `web`، `worker` و `beat` (پیامک، انقضا، یادآوری،
پایان خودکار، بازیابی پرداخت نیمه‌کاره) و `nginx`.

پشتیبان‌گیری روزانه (بخش ۲ سند):

```bash
# crontab سرور:
0 3 * * *  /srv/app/scripts/backup.sh >> /var/log/tennis-backup.log 2>&1
```


### ویندوز سرور (بدون Docker)

روی ویندوز `uvicorn` به‌صورت سرویس، Caddy برای HTTPS و Task Scheduler به‌جای Celery کار می‌کنند. Redis لازم نیست.
پیش‌نیاز: Git، Python 3.13 (۶۴ بیتی، **Install for all users**) و PostgreSQL 16. همه دستورها در PowerShell با دسترسی Administrator:

```powershell
# ۱) کد و وابستگی‌ها
$env:PYTHONUTF8 = "1"
git clone https://github.com/hadimhm2000/tennis-partner.git C:\setyar
cd C:\setyar
icacls C:\setyar /inheritance:r /grant "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-19:(OI)(CI)RX"
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt

# ۲) دیتابیس (رمز را فقط از حرف و رقم انگلیسی بسازید)
$env:Path += ";C:\Program Files\PostgreSQL\16\bin"
psql -U postgres -c "CREATE USER tennis WITH PASSWORD 'DB_PASSWORD'"
createdb -U postgres -O tennis -E UTF8 -T template0 tennis

# ۳) تنظیمات
copy .env.example .env
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"   # برای APP_JWT_SECRET
notepad .env

# ۴) جدول‌ها
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m alembic upgrade head

# ۵) سرویس سایت
[Net.ServicePointManager]::SecurityProtocol = "Tls12"
Invoke-WebRequest https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe -OutFile windows\setyar-service.exe
mkdir windows\logs
icacls windows\logs /grant "*S-1-5-19:(OI)(CI)M"
.\windows\setyar-service.exe install
sc.exe config setyar obj= "NT AUTHORITY\LocalService"
Start-Service setyar
Invoke-RestMethod http://127.0.0.1:8000/health

# ۶) HTTPS (دامنه باید به IP سرور وصل و پورت‌های ۸۰ و ۴۴۳ آزاد باشند)
mkdir C:\caddy
icacls C:\caddy /inheritance:r /grant "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F"
Invoke-WebRequest "https://caddyserver.com/api/download?os=windows&arch=amd64" -OutFile C:\caddy\caddy.exe
copy windows\Caddyfile C:\caddy\Caddyfile
notepad C:\caddy\Caddyfile          # example.ir را با دامنه عوض کنید
C:\caddy\caddy.exe validate --config C:\caddy\Caddyfile
New-NetFirewallRule -DisplayName "SetYar web" -Direction Inbound -Protocol TCP -LocalPort 80,443 -Action Allow
sc.exe create caddy start= auto binPath= "C:\caddy\caddy.exe run --config C:\caddy\Caddyfile"
Start-Service caddy

# ۷) کارهای زمان‌بندی‌شده: نگهداشت هر ۵ دقیقه، پشتیبان هر شب
schtasks /Create /F /TN "SetYar maintenance" /SC MINUTE /MO 5 /RU "NT AUTHORITY\LocalService" /TR "C:\setyar\.venv\Scripts\python.exe C:\setyar\windows\maintenance.py"
schtasks /Create /F /TN "SetYar backup" /SC DAILY /ST 03:00 /RU SYSTEM /TR "powershell -NoProfile -ExecutionPolicy Bypass -File C:\setyar\windows\backup.ps1"
```

کلیدهای `.env` همان جدول بالا هستند، به‌علاوه این‌ها:

```
APP_ENVIRONMENT=production
APP_DEV_MODE=false
APP_USE_CELERY=false
APP_DATABASE_URL=postgresql+psycopg://tennis:DB_PASSWORD@127.0.0.1:5432/tennis
```

به‌روزرسانی:

```powershell
cd C:\setyar
powershell -ExecutionPolicy Bypass -File windows\backup.ps1
git pull
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt
Stop-Service setyar
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m alembic upgrade head
Start-Service setyar
```

لاگ سایت در `C:\setyar\windows\logs` است.

---

## ۳) نقشه پروژه

```
app/
  main.py        برنامه، تبدیل خطا به پیام فارسی، سرصفحه‌های امنیتی
  db.py          نشست دیتابیس؛ commit پیش از فرستادن پاسخ، rollback با هر خطا
  api/           مسیرهای JSON
  pages/         صفحه‌های مرورگری (public, matches, partners, bookings, account, coaches, coach, admin)
  services/      منطق: wallet (دفتر کل)، booking، payments، packages، doubles، coaching، chat، passwords، ...
  ui.py          Jinja2، پیام یک‌بارمصرف امضاشده، مسیر امن بازگشت
templates/       _ui.html اجزای مشترک (زمین، کارت بازی، برچسب، خطای فیلد)
static/          app.css سیستم طراحی، app.js رفتارها، sw.js صفحه آفلاین، fonts/
alembic/  tests/  nginx/  docker-compose.yml  docker-compose.https.yml
```

**یک آدرس، دو پاسخ:** مسیرهایی مثل `/partners` برای مرورگر (`Accept: text/html`) از `app/pages` صفحه
می‌گیرند و برای کلاینت API از `app/api` پاسخ JSON (کلاس `HtmlRoute` در `app/pages/common.py`).

**قاعده پول:** ردیف‌ها با `lock_rows` یا `lock=True` قفل می‌شوند و مسیرها خطا را نمی‌بلعند. اگر فرمی
باید با خطا دوباره نشان داده شود، اول `db.rollback()`.

**طراحی:** هر رشته زمین خودش را دارد؛ تنیس سبز، ساحلی شنی، پدل آبی، پیکل‌بال ارغوانی. رنگ‌ها و اندازه‌ها در بالای
`static/app.css`. متن رابط با «شما» و همه ارقام فارسی (فیلترهای `fa`، `toman`، `hour`).

## ۴) قوانین مالی (بخش ۴ سند) — پیاده‌سازی دقیق

قراردادها: همه مبالغ `int` تومان؛ گرد کردن نیم‌به‌بالا با تقسیم صحیح؛
هر تغییر مالی = رکورد دفتر کل + به‌روزرسانی موجودی، در همان تراکنش.

| رویداد | حرکت پول (P=قیمت، C=۷٫۵٪، S=۹۲٫۵٪=P−C، F=۲۵٪×S) |
|---|---|
| درخواست رزرو | بازیکن −(P+C) رزرو |
| درخواست با بسته | بازیکن −C رزرو؛ قیمت جلسه از اعتبار بسته (جلسه مصرف می‌شود) |
| رد / انقضا / لغو قبل از پذیرش | بازیکن +(P+C) بازگشت کامل (بسته: +C و برگشت جلسه) |
| پذیرش پارتنر | پلتفرم +2C کارمزد — **برگشت‌ناپذیر**؛ S نزد پلتفرم می‌ماند |
| پایان بازی | پارتنر +S سهم پارتنر |
| لغو بیش از ۲۴ ساعت | بازیکن +S بازگشت؛ بدون جریمه؛ کارمزد برنمی‌گردد |
| لغو پارتنر کمتر از ۲۴ ساعت | بازیکن +S و +F؛ پارتنر −F (مستقیم به بازیکن؛ بدون سهم سایت) |
| لغو توسط مدیر | بازیکن +S بازگشت؛ بدون جریمه برای هیچ طرف |
| لغو بازیکن کمتر از ۲۴ ساعت | پارتنر +F (مستقیم)؛ بازیکن +(S−F) |
| هم‌بازی دوستانه | هیچ حرکت مالی (قیمت صفر، بدون کارمزد) |
| خرید بسته ۱۰ جلسه‌ای | بازیکن −(10×قیمت جلسه با ۱۰٪ تخفیف) رزرو (escrow) |

**پایایی پول** که تست‌ها در هر گام ثابت می‌کنند:

```
شارژها − برداشت‌ها = مجموع موجودی کیف پول‌ها + پولِ نزد پلتفرم (escrow)
```

مثال عددی (قیمت ۳۰۰٬۰۰۰): بازیکن ۳۲۲٬۵۰۰ می‌پردازد؛ سایت ۴۵٬۰۰۰ (۱۵٪)؛
پارتنر ۲۷۷٬۵۰۰ (۹۲٫۵٪). جریمه لغو دیرهنگام = ۶۹٬۳۷۵ (۲۵٪ باقی‌مانده).

### ۴.۱) مربیان و ورود

- ماه اول رایگان (`APP_COACH_TRIAL_DAYS=30`)، بعد `APP_COACH_MONTHLY_PRICE=1000000` یا `APP_COACH_YEARLY_PRICE=10000000`.
  اشتراک از کیف پول مربی به کیف پول سایت می‌رود (نوع `subscription` در دفتر کل)، به آخر مدت فعلی اضافه می‌شود و خودکار تمدید نمی‌شود.
- با پایان اشتراک: صفحه مربی از فهرست بیرون می‌رود و ثبت تازه بسته می‌شود؛ دیدن داده‌ها، خروجی اکسل و لغو کلاس باز می‌ماند.
- پول کلاس از سایت رد نمی‌شود. `coach_entries` یادداشت مربی است و به کیف پول ربط ندارد.
- کلاس لغونشده پس از پایانش برگزارشده حساب می‌شود. بدهی شاگرد = شهریه جلسه‌های برگزارشده − دریافتی‌ها.
- پیامک کلاس برای هر مربی روزی حداکثر `APP_COACH_DAILY_SMS_LIMIT=100` است.
- هر کاربر پس از اولین ورود باید رمز بگذارد (`app/services/passwords.py`: قواعد، scrypt، ۵ تلاش در ۱۵ دقیقه). تا ۱۵ دقیقه پس از ورود با کد
  می‌تواند بدون رمز قبلی رمز نو بگذارد؛ تغییر رمز نشست‌های دیگر را می‌بندد.

## ۵) API (بخش ۵ سند)

| روش و مسیر | توضیح |
|---|---|
| `POST /auth/otp/request` و `POST /auth/otp/verify` | ورود با کد پیامکی → JWT |
| `GET/PUT /me/profile` و `POST /me/phone/verify` | پروفایل (+شبا) و تأیید شماره جدید |
| `GET /partners?sport=&level=&max_price=` | جست‌وجوی پارتنر (+`available_on`، رشته پدل) |
| `GET/POST/DELETE /me/availability` | زمان‌های آزاد پارتنر |
| `POST /bookings` (با `match_type` تکی/دوبل) و `POST /bookings/{id}/accept` `/decline` `/cancel` `/complete` `/rate` | چرخه کامل رزرو |
| `GET /me/bookings?role=requester|partner&when=upcoming|past` | رزروهای من |
| `GET /me/accounting` | جدول حسابداری پارتنر |
| `POST /wallet/topup` و `GET /wallet/callback` | شارژ از درگاه + تأیید سمت سرور |
| `POST /packages` | خرید بسته ۱۰ جلسه‌ای |
| `GET/POST /doubles` + `/{id}/join` `/leave` `/cancel` | بازی دوبل — دعوت‌نامه و پیوستن (رایگان) |
| `GET /admin/summary` و `GET /admin/sms` | پنل ادمین |

مسیرهای تکمیلی: `GET /wallet/ledger`، `POST /wallet/withdraw` (نیازمند شبا)،
`GET /admin/withdrawals` + `settle/reject`، `POST /admin/run-maintenance`،
`POST /me/accept-rules`، `GET /health`، `GET /docs`.

**تطبیق محتوا:** مسیرهای GET مشترک (مثل `/partners`) برای مرورگر صفحه HTML و
برای کلاینت API پاسخ JSON می‌دهند؛ بنابراین مسیرهای بخش ۵ دست‌نخورده مانده‌اند.

## ۶) تست‌ها

```bash
python -m pytest tests/                 # روی SQLite
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost/test_db python -m pytest tests/
```

دومی تست‌های هم‌زمانی (`test_concurrency.py`) را هم اجرا می‌کند و دیتابیس `test_db` را پاک می‌کند.
`test_regressions.py` برای هر باگ پیداشده یک تست دارد تا برنگردد.

## ۷) تصمیم‌های پیاده‌سازی (مواردی که سند صریح نگفته بود)

1. **هر رزرو یک ساعت کامل است** (اسلات ساعتی) — مطابق «جلوگیری از رزرو هم‌زمان یک ساعت».
2. **لغو بعد از پذیرش روی جلسه بسته:** جلسه مصرف‌شده تلقی می‌شود و بازگشت‌ها
   نقدی و مطابق همان قواعد لغوی رزرو عادی است (جریمه/باقی‌مانده). دلیل: کارمزد
   ۱۵٪ پس از پذیرش برگشت‌ناپذیر است و بازگرداندن «اعتبار کامل جلسه» پایایی پول را می‌شکند.
3. **جریمه لغو دیرهنگام پارتنر** ممکن است موجودی او را موقتاً منفی کند (تسویه در
   درآمد بعدی یا برداشت مسدود می‌شود). جایگزین (سقف جریمه به اندازه موجودی) پول گم می‌کند.
4. **وضعیت `expired`** به وضعیت‌های سند اضافه شد (لازمه بخش ۶ — انقضای بی‌پاسخ‌ها).
5. **برداشت پارتنر** به‌صورت «درخواست + تسویه دستی ادمین (کارت به کارت/شبا)»
   پیاده شد (پیشنهاد بخش ۹ سند). مبلغ همان لحظه درخواست از موجودی کنار می‌رود و با رد شدن برمی‌گردد.
6. **قوانین لغو و جریمه** در `/rules` نمایش داده می‌شود و **همان ابتدای ورود** یک‌بار
   پذیرفته می‌شود (میدل‌ور `rules_gate` کاربر پذیرانده را به قوانین می‌برد)؛
   در حین کار دیگر پرسیده نمی‌شود.
7. **زمان‌ها** UTC ساده ذخیره می‌شوند؛ ورودی API اگر بدون منطقه زمانی باشد به‌عنوان
   **وقت تهران** تفسیر می‌شود؛ نمایش همه‌جا شمسی (jdatetime). توجه: تهران +۳:۳۰ است،
   پس «ساعت کامل» به وقت تهران سنجیده می‌شود نه UTC.
8. **جلوگیری از رزرو هم‌زمان:** هم قفل ردیف پارتنر (`FOR UPDATE` در PostgreSQL) و هم
   قید یکتایی جزئی `(partner_id, start_at) WHERE status IN ('pending','accepted')`.
9. **رتبه‌بندی** فقط پس از پایان بازی و فقط توسط بازیکنِ همان رزرو.

## ۸) امنیت (بخش ۸ سند)

- هیچ مبلغی از مرورگر پذیرفته نمی‌شود؛ قیمت همیشه از دیتابیس خوانده می‌شود
  (اسکیمای `BookingCreateIn` اصلاً فیلد قیمت ندارد).
- تأیید نهایی پرداخت **سمت سرور درگاه** انجام می‌شود و callback تکراری بی‌اثر است.
- محدودیت تعداد درخواست OTP (سقف ساعری + فاصله ۶۰ ثانیه‌ای) و تعداد تلاش ورود (۵ بار).
- هر کاربر فقط به رزروها و کیف پول خودش دسترسی دارد (بررسی در سرویس‌ها).
- کد OTP فقط به‌صورت HMAC-SHA256 ذخیره می‌شود؛ مقایسه زمان-ثابت.
- توکن در کوکی `httponly` با `SameSite=Lax` یا سرصفحه Bearer. Strict کاربر برگشته از درگاه را خارج می‌کرد.
- شماره موبایل هیچ‌وقت به کاربر دیگر نشان داده نمی‌شود؛ کد ورود در گزارش پیامک پوشیده ذخیره می‌شود.
- سقف درخواست کد برای هر شماره و هر شبکه؛ CSP بدون اسکریپت خارجی؛ `/docs` در تولید خاموش.
- لاگ کامل هر تغییر مالی در `LedgerEntry` + امکان بازسازی موجودی از دفتر کل
  (`wallet_service.verify_ledger_integrity`).

## ۹) چک‌لیست پیش از انتشار (بخش ۹ سند)

- [ ] نماد اعتماد الکترونیکی و دامنه ثبت‌شده برای درگاه (نیازمندی زرین‌پال)
- [ ] یک پرداخت واقعی کوچک برای اطمینان از مبلغ (واحد `IRT` صریح فرستاده می‌شود)
- [ ] قالب تأییدشده پیامک OTP در کاوه‌نگار/ملی‌پیامک + کلید API
- [ ] روش تسویه برداشت‌ها (فعلاً دستی/شبا در پنل ادمین)
- [ ] متن قوانین لغو/جریمه در `/rules` و ثبت پذیرش کاربران (پیاده شده)
- [ ] شروع با یک شهر (یزد — پیش‌فرض پروفایل) و تعداد کم پارتنر
- [ ] `APP_DEV_MODE=false`، `APP_JWT_SECRET` تصادفی بلند، `APP_ENVIRONMENT=production`
- [ ] فعال‌سازی پشتیبان‌گیری روزانه (`scripts/backup.sh` در crontab)
- [ ] گواهی HTTPS (بخش ۲)

## ۱۰) شروع سریع برای ادمین سایت

اولین کاربر را ادمین کنید:

```bash
docker compose exec web python -c "
from app.db import SessionLocal
from app.models import User
db = SessionLocal()
u = db.query(User).filter(User.mobile=='09xxxxxxxxx').first()
u.role = 'admin'; db.commit(); print('admin ok:', u.mobile)"
```

سپس: پنل ادمین `/admin` — خلاصه مالی (کارمزد، escrow، GMV)، تسویه برداشت‌ها،
لاگ پیامک‌ها و اجرای دستی انقضا/یادآوری.
