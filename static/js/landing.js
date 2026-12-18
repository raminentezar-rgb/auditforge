/* AuditForge Sales Landing Page Interactive Controller */

(() => {
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  let billingCycle = "monthly";
  let plansCache = [];

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function scoreColor(val) {
    if (val >= 80) return "var(--pass)";
    if (val >= 55) return "var(--warn)";
    return "var(--crit)";
  }

  // --- Interactive Live Audit Demo ---
  async function runHeroAudit(url, demoMode = false, profile = "local_clinic") {
    const btn = $("#lp-audit-submit");
    btn.disabled = true;
    btn.textContent = "Auditing site...";
    try {
      const res = await fetch("/api/audits/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, demo_mode: demoMode, sample_profile: profile }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Audit failed.");

      $("#lp-demo-result").style.display = "block";
      $("#lp-res-domain").textContent = data.domain;
      $("#lp-res-meta").textContent =
        `${data.url} · HTTP ${data.http_status} · TTFB ${data.ttfb_ms} ms · ${data.page_size_kb} KB`;
      $("#lp-res-pdf").href = `/api/audits/${data.id}/pdf`;
      const fpLink = $("#lp-res-fixpack");
      if (fpLink) fpLink.href = `/api/audits/${data.id}/fix-pack/download`;
      $("#lp-res-share").href = `/report/${data.id}`;

      const metrics = [
        { label: "Overall", val: data.overall_score },
        { label: "SEO", val: data.seo_score },
        { label: "Speed", val: data.performance_score },
        { label: "Security", val: data.security_score },
        { label: "UX & CRO", val: data.ux_score },
        { label: "Sales Opp.", val: data.opportunity_score, accent: true },
      ];
      $("#lp-res-scores").innerHTML = metrics
        .map(
          (m) => `
          <div class="mini-score">
            <small>${m.label}</small>
            <strong style="color:${m.accent ? "var(--accent)" : scoreColor(m.val)}">${m.val}</strong>
          </div>
        `
        )
        .join("");

      const findings = ((data.details && data.details.findings) || [])
        .filter((f) => f.severity !== "passed")
        .slice(0, 3);
      $("#lp-res-issues").innerHTML = findings.length
        ? findings
            .map(
              (f) => `
            <div class="mini-issue">
              <span class="pill pill-${esc(f.severity)}">${esc(f.severity)}</span>
              <div><strong>${esc(f.title)}:</strong> ${esc(f.business_impact)}</div>
            </div>
          `
            )
            .join("")
        : `<div class="mini-issue"><span class="pill pill-passed">passed</span><div>Strong technical foundation — ideal candidate for an ongoing monthly retainer.</div></div>`;
    } catch (err) {
      alert(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Free Instant Audit";
    }
  }

  $("#lp-audit-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const url = $("#lp-audit-url").value.trim();
    if (url) runHeroAudit(url, false);
  });

  $$(".sample-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      $("#lp-audit-url").value = pill.dataset.url;
      runHeroAudit(pill.dataset.url, true, pill.dataset.profile);
    });
  });

  // --- Agency ROI Calculator ---
  function updateRoi() {
    const emails = Number($("#roi-emails").value);
    const rate = Number($("#roi-rate").value);
    const sprint = Number($("#roi-sprint").value);
    const retainer = Number($("#roi-retainer").value);

    $("#roi-emails-val").textContent = emails;
    $("#roi-rate-val").textContent = `${rate}%`;
    $("#roi-sprint-val").textContent = `$${sprint.toLocaleString("en-US")}`;
    $("#roi-retainer-val").textContent = `$${retainer}/mo`;

    const clients = Math.max(1, Math.round((emails * rate) / 100));
    const sprintRev = clients * sprint;
    const mrr6 = Math.round(clients * 0.5 * 6 * retainer);
    const multiple = Math.max(1, Math.round(sprintRev / 29));

    $("#roi-out-clients").textContent = clients;
    $("#roi-out-sprint").textContent = `$${sprintRev.toLocaleString("en-US")}`;
    $("#roi-out-mrr").textContent = `$${mrr6.toLocaleString("en-US")}/mo`;
    $("#roi-out-multiple").textContent = `${multiple}x`;
  }

  ["#roi-emails", "#roi-rate", "#roi-sprint", "#roi-retainer"].forEach((id) => {
    $(id).addEventListener("input", updateRoi);
  });
  updateRoi();

  // --- Dynamic Pricing & Live Checkout ---
  async function loadPricing() {
    try {
      const res = await fetch("/api/billing/plans");
      const data = await res.json();
      plansCache = data.plans || [];
      renderPricing();
    } catch (err) {
      console.error("Failed to load pricing:", err);
    }
  }

  function renderPricing() {
    const grid = $("#lp-pricing-grid");
    grid.innerHTML = plansCache
      .map((plan) => {
        const monthly = plan.price_monthly_usd;
        const displayPrice =
          billingCycle === "annual" && monthly > 0 ? Math.round(monthly * 0.8) : monthly;
        const isPro = plan.id === "pro";
        return `
          <article class="price-card ${isPro ? "featured" : ""}">
            ${isPro ? '<span class="popular-badge">Most Popular</span>' : ""}
            <div>
              <strong style="font-size:1.12rem;">${esc(plan.name)}</strong>
              <p style="margin:4px 0 0; font-size:0.86rem; color:var(--ink-secondary);">${esc(plan.tagline)}</p>
            </div>
            <div class="price-amount">
              $${displayPrice}<span>/month${billingCycle === "annual" && monthly > 0 ? " billed annually" : ""}</span>
            </div>
            <ul class="price-features">
              ${(plan.features || []).map((f) => `<li>${esc(f)}</li>`).join("")}
            </ul>
            ${
              monthly === 0
                ? `<a href="/app" class="btn btn-secondary" style="justify-content:center;">Start Free in Workspace</a>`
                : `<button type="button" class="btn btn-primary" data-checkout-plan="${esc(plan.id)}" style="justify-content:center;">Get ${esc(plan.name)} &rarr;</button>`
            }
          </article>
        `;
      })
      .join("");
  }

  $$(".toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      billingCycle = btn.dataset.cycle;
      $$(".toggle-btn").forEach((b) => b.classList.toggle("is-active", b === btn));
      renderPricing();
    });
  });

  $("#lp-pricing-grid").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-checkout-plan]");
    if (!btn) return;
    const planId = btn.dataset.checkoutPlan;
    const provider = $("#lp-checkout-provider").value;
    const email = ($("#lp-checkout-email").value || "").trim() || "founder@agency.com";
    const fb = $("#lp-checkout-feedback");

    btn.disabled = true;
    try {
      const res = await fetch("/api/billing/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_id: planId, provider, customer_email: email }),
      });
      const data = await res.json();
      fb.style.display = "block";
      if (data.status === "ready" && data.checkout_url && data.checkout_url.startsWith("http")) {
        fb.innerHTML = `<strong>Checkout Ready:</strong> Redirecting to ${esc(data.provider)}... <a href="${esc(data.checkout_url)}" target="_blank" rel="noopener">Open Checkout</a>`;
        window.open(data.checkout_url, "_blank", "noopener");
      } else if (data.status === "sandbox_activated") {
        fb.innerHTML = `<strong>${esc(data.message)}</strong> <a href="/app">Open Workspace &rarr;</a>`;
      } else {
        fb.textContent = data.message || "Configure gateway credentials in .env to enable live checkout.";
      }
    } catch (err) {
      fb.style.display = "block";
      fb.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });

  // --- Interactive Video Walkthrough Chapters & Optional YouTube Link ---
  const videoEl = $("#lp-tutorial-video");
  const chapterBtns = $$("#lp-chapter-list .chapter-btn");
  const showcaseEl = $("#lp-video-showcase");
  if (showcaseEl && showcaseEl.dataset.youtubeUrl) {
    const ytLink = $("#lp-youtube-ext-link");
    if (ytLink) {
      ytLink.href = showcaseEl.dataset.youtubeUrl;
      ytLink.style.display = "inline-flex";
    }
  }
  if (videoEl && chapterBtns.length) {
    chapterBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const sec = Number(btn.dataset.seek || 0);
        videoEl.currentTime = sec;
        videoEl.play().catch(() => {});
        chapterBtns.forEach((b) => b.classList.toggle("is-active", b === btn));
      });
    });
    videoEl.addEventListener("timeupdate", () => {
      const t = videoEl.currentTime;
      let activeBtn = chapterBtns[0];
      for (const btn of chapterBtns) {
        if (t >= Number(btn.dataset.seek || 0) - 0.3) activeBtn = btn;
      }
      chapterBtns.forEach((b) => b.classList.toggle("is-active", b === activeBtn));
    });
  }

  loadPricing();
})();
