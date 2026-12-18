# AuditForge — Product Hunt Launch Kit & Growth Copy

Everything ready to copy-paste for launching **AuditForge** on Product Hunt, Reddit, X (Twitter), and Indie Hackers.

---

## 1. Product Hunt Listing Metadata

- **Product Name:** AuditForge
- **Tagline (58 chars — max 60):** Turn broken local websites into $1,500 clients & retainers
- **Short Description (247 chars — max 260):**
  AuditForge discovers local business leads in US/UK/CA/AU cities, audits their sites across SEO, Speed, Security & CRO, exports white-label PDF reports with your studio brand, writes tailored cold emails, and monitors monthly client retainers.
- **Topics:** `SaaS`, `SEO Tools`, `Marketing`, `Sales`, `Developer Tools`, `Freelance`
- **Landing Page URL:** `https://your-domain.com/launch` (or set `LANDING_AS_HOME=true` in `.env` so `/` serves the sales landing page directly!)
- **Live Interactive Demo URL:** `https://your-domain.com/app`

---

## 2. Maker First Comment (Paste Immediately After Launch)

> Hey Product Hunt!
>
> I built **AuditForge** because of a painful workflow every freelance web designer and small SEO agency hits when trying to land international B2B clients:
>
> 1. You open Google Maps and manually copy 20 dental clinic or roofing websites.
> 2. You hunt for their contact email and CMS tech stack.
> 3. You run Lighthouse / SSL / SEO checks one by one.
> 4. You spend 45 minutes designing a PDF report and writing a cold email that doesn't sound like spam.
>
> **AuditForge collapses that entire 2-hour workflow into 60 seconds:**
> - **Automated Prospect Finder:** Pick a high-ticket niche + foreign city (Austin, Miami, London, Toronto, Sydney) -> pulls real local businesses via OpenStreetMap Places (free, zero API key) or Serper/Google Places, and auto-extracts public emails & CMS signals (WordPress, Wix, Legacy jQuery, No HTTPS).
> - **4-Pillar Audit Engine:** Scores SEO, Speed (TTFB + payload), Security Headers, and UX/CRO, plus calculates a **Sales Opportunity Score**.
> - **White-Label PDF & Live Shareable Links:** One click exports a clean ReportLab PDF or shareable `/report/{id}` URL with your studio name, brand color, and booking CTA.
> - **Lead CRM & Retainer Watchlist:** Auto-writes a cold email grounded in their exact 3 broken metrics, exports CSV for Instantly/Smartlead, and tracks $79–$149/mo recurring client maintenance retainers.
>
> You can test the live auditor directly on the landing page with zero signup!
>
> Would love your brutal feedback: **which niche or outreach integration should we build next?**

---

## 3. Gallery Carousel Blueprint (5 High-Converting Screenshots)

1. **Slide 1 — Hero Promise + Live Scorecard:** Screenshot of `/launch` showing the headline, live audit bar, and a Dental Clinic score (`42/100`) alongside Sales Opportunity (`84/100`).
2. **Slide 2 — Automated Foreign Prospect Finder:** Screenshot of `/app` -> `Prospect Finder` tab showing discovered clinics in `Austin, TX` with extracted emails, `WordPress` / `No HTTPS` chips, and `Audit Selected & Push to CRM`.
3. **Slide 3 — White-Label PDF + Shareable Client Report:** Side-by-side of `/report/{id}` and the downloaded PDF branded with your custom studio name and teal accent.
4. **Slide 4 — Lead CRM & Auto-Written Cold Pitch:** Screenshot of `Lead CRM` showing the pipeline stages (`New` -> `Won`), deal values (`$1,500`), and the grounded email citing real audit issues.
5. **Slide 5 — Retainer Watchlist MRR + ROI Calculator:** Screenshot of `Watchlist` tracking monthly client retainers (`$99/mo`) and score deltas.

---

## 4. Launch Day Checklist (UTC / Pacific Time)

- **T-48h:** Deploy to Render / Railway / Fly.io or VPS with `LANDING_AS_HOME=true`, custom domain + HTTPS, and PostgreSQL (`DATABASE_URL`).
- **T-24h:** Connect live payment gateway (Lemon Squeezy / Stripe / Paddle / NOWPayments USDT) and test 1 real webhook end-to-end.
- **00:01 PT (Launch):** Publish listing + immediately post Maker First Comment.
- **Hour 1–4:** Reply to every single comment within 10 minutes; run a free live audit for commenters who drop their URL!
- **Hour 4:** Post launch story on X/Twitter + LinkedIn + Reddit (`r/SideProject`, `r/freelance`, `r/webdev`, `r/SEO`).

---

## 5. X (Twitter) Launch Thread Template

**Tweet 1:**
Most web designers struggle to get $1,500 clients because their cold emails say "I can redesign your website."

Business owners don't buy redesigns. They buy proof that their current site is leaking leads.

So I built AuditForge — live on Product Hunt today: [link]

**Tweet 2:**
Here's what used to take 2 hours per batch of leads:
- Finding local businesses in US/UK/CA cities
- Digging up public emails & checking if they run old WordPress/Wix
- Auditing SEO, speed, SSL & CRO
- Building a branded PDF + cold pitch

AuditForge does all 4 in 60 seconds.

**Tweet 3:**
Drop your website (or a client's domain) in the replies and I'll run an AuditForge scan + share your white-label report link for free!

---

## 6. Reddit Launch Post (`r/SideProject` / `r/freelance`)

**Title:** I built a Micro-SaaS that finds local businesses with broken websites, exports white-label PDF audits, and writes tailored cold pitches (Python + FastAPI)

**Body:**
Hey everyone — I built AuditForge to solve my own freelance web dev / SEO outbound workflow.

Instead of stitching together a Maps scraper, Lighthouse, a PDF template, a CRM, and a monitoring tool, AuditForge packs the whole agency acquisition flow into one lightweight FastAPI app:
- Free live foreign prospect finder (OpenStreetMap Places + optional Serper/Google Places) with email & CMS stack extraction
- Concurrent batch scanner that ranks domains by Sales Opportunity Score
- White-label PDF & shareable `/report/{id}` web links
- Auto-generated cold emails citing 3 exact technical issues found on their domain
- Client Retainer Watchlist to turn one-time redesigns into $79–$149/mo recurring maintenance

Live demo (no signup needed): [your-url]
Happy to answer technical questions about FastAPI/ReportLab/Overpass or hear what agencies want added next!
