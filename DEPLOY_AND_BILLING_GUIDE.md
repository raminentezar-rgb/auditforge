# راهنمای دپلوی آنلاین و اتصال درگاه پرداخت دلاری (AuditForge v1.1)

این پروژه اکنون کاملاً آمادهٔ انتشار عمومی (Production) روی سرورهای ابری و دریافت پرداخت دلاری جهانی با Webhookهای امن (HMAC) است.

---

## بخش ۱: انتخاب مسیر دپلوی آنلاین (۵ دقیقه‌ای)

### گزینه A — Render.com (ساده‌ترین دپلوی تک‌کلیکه با PostgreSQL)
فایل `render.yaml` آماده است:
1. ریپازیتوری `auditforge` را روی GitHub پوش کن.
2. در داشبورد Render روی **New → Blueprint** بزن و ریپو را انتخاب کن.
3. Render به‌صورت خودکار سرویس Docker + دیتابیس PostgreSQL + `SECRET_KEY` می‌سازد.
4. پس از گرفتن دامنه (مثلاً `https://auditforge.yourdomain.com`)، متغیر `APP_URL` را به آدرس واقعی تنظیم کن.

### گزینه B — Railway.app (بسیار سریع، مناسب میکرو-SaaS)
فایل `railway.json` و `Dockerfile` آماده است:
1. در Railway یک پروژه جدید از GitHub بساز و یک سرویس **PostgreSQL** به آن اضافه کن.
2. متغیرهای محیطی زیر را ست کن:
   - `DATABASE_URL` = ارجاع به `${{Postgres.DATABASE_URL}}` (سرویس به‌صورت خودکار `postgres://` را به `postgresql+psycopg://` تبدیل می‌کند)
   - `APP_URL=https://your-app.up.railway.app`
   - `LANDING_AS_HOME=true` (تا صفحه اصلی `/` لندینگ فروش انگلیسی باشد و اپلیکیشن روی `/app` در دسترس بماند)
   - `SECRET_KEY` = یک رشته تصادفی بلند

### گزینه C — Fly.io
فایل `fly.toml` آماده است:
```bash
fly launch --copy-config
fly postgres create
fly postgres attach <db-name>
fly secrets set APP_URL="https://auditforge.yourdomain.com" SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
fly deploy
```

### گزینه D — VPS اقتصادی (Hetzner / DigitalOcean — ماهانه ~\$5) + HTTPS خودکار
فایل‌های `docker-compose.yml` و `Caddyfile` آماده هستند:
1. روی سرور لینوکسی Docker نصب کن و فایل `.env` را از روی `.env.example` بساز.
2. اجرای اپلیکیشن + PostgreSQL 16:
   ```bash
   docker compose up -d --build
   ```
3. دامنه را در `Caddyfile` جایگزین کن و Caddy را اجرا کن تا گواهی SSL رایگان Let's Encrypt به‌صورت خودکار فعال شود.

---

## بخش ۲: اتصال واقعی درگاه‌های پرداخت دلاری + Webhook

تمامی درگاه‌ها در `app/services/billing.py` و `app/routes/billing.py` به صورت زنده پیاده‌سازی شده‌اند و وضعیت آماده‌باش هر درگاه در تب **White-Label & Plans → Live USD Gateway Readiness** و مسیر `/api/billing/status` نمایش داده می‌شود.

### ۱. Lemon Squeezy (بهترین برای SaaS جهانی — مدیریت خودکار مالیات VAT)
- **روش سریع (Hosted Checkout URLs):** دو محصول ماهانه (\$29 و \$79) بساز و لینک پرداختشان را در `.env` قرار بده:
  ```env
  BILLING_PROVIDER=lemonsqueezy
  LEMONSQUEEZY_CHECKOUT_URL_PRO=https://yourstore.lemonsqueezy.com/buy/xxxx
  LEMONSQUEEZY_CHECKOUT_URL_AGENCY=https://yourstore.lemonsqueezy.com/buy/yyyy
  LEMONSQUEEZY_WEBHOOK_SECRET=whsec_...
  ```
- **یا روش REST API:** مقادیر `LEMONSQUEEZY_API_KEY`, `LEMONSQUEEZY_STORE_ID`, `LEMONSQUEEZY_VARIANT_PRO`, `LEMONSQUEEZY_VARIANT_AGENCY` را ست کن.
- **تنظیم Webhook در پنل Lemon Squeezy:**
  - URL: `https://YOUR_DOMAIN/api/billing/webhooks/lemonsqueezy`
  - Events: `order_created`, `subscription_created`, `subscription_payment_success`, `subscription_cancelled`

### ۲. Stripe Checkout (برای حساب بانکی بین‌المللی / LLC)
```env
BILLING_PROVIDER=stripe
STRIPE_SECRET_KEY=sk_live_...
STRIPE_PRICE_ID_PRO=price_...
STRIPE_PRICE_ID_AGENCY=price_...
STRIPE_WEBHOOK_SECRET=whsec_...
```
- **Webhook در Stripe:**
  - URL: `https://YOUR_DOMAIN/api/billing/webhooks/stripe`
  - Events: `checkout.session.completed`, `invoice.paid`, `customer.subscription.deleted`

### ۳. Paddle Billing (Merchant of Record)
```env
BILLING_PROVIDER=paddle
PADDLE_ENV=live
PADDLE_API_KEY=pdl_live_...
PADDLE_PRICE_ID_PRO=pri_...
PADDLE_PRICE_ID_AGENCY=pri_...
PADDLE_WEBHOOK_SECRET=pdl_ntfset_...
```
- **Webhook در Paddle:** `https://YOUR_DOMAIN/api/billing/webhooks/paddle`

### ۴. کریپتو / USDT بدون محدودیت بانکی (NOWPayments یا Cryptomus)
- **NOWPayments (پیشنهادی برای USDT TRC20/ERC20):**
  ```env
  BILLING_PROVIDER=crypto
  CRYPTO_GATEWAY=nowpayments
  NOWPAYMENTS_API_KEY=...
  NOWPAYMENTS_IPN_SECRET=...
  ```
- **یا Cryptomus:**
  ```env
  BILLING_PROVIDER=crypto
  CRYPTO_GATEWAY=cryptomus
  CRYPTOMUS_MERCHANT_ID=...
  CRYPTOMUS_API_KEY=...
  ```
- **IPN / Webhook URL:** `https://YOUR_DOMAIN/api/billing/webhooks/crypto`

---

## بخش ۳: کلیدهای اختیاری برای Prospect Finder حرفه‌ای
ابزار **Prospect Finder** به صورت پیش‌فرض با **OpenStreetMap Places** به‌صورت کاملاً رایگان و بدون کلید API کار می‌کند. برای پوشش دقیق‌تر Google Maps (امتیاز و تعداد ریویوهای گوگل) می‌توانی یکی از این کلیدها را به `.env` اضافه کنی:
```env
SERPER_API_KEY=...
# یا
GOOGLE_PLACES_API_KEY=...
```
