/* AuditForge Frontend Application Controller (Vanilla JS) */

(() => {
  const state = {
    activeAudit: null,
    activeFixPack: null,
    activeFilter: "all",
    leads: [],
    selectedLeadId: null,
    activeLeadChannel: "cold_email",
    activeLeadChannelsData: null,
    plansData: null,
    emailSettings: null,
    autopilotData: null,
    apSelectedNiches: [],
    apSelectedCities: [],
    discoveredProspects: [],
    lastProspectDemoMode: false,
  };

  // --- Helpers ---
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatUsd(n) {
    return "$" + Number(n || 0).toLocaleString("en-US");
  }

  function scoreTone(score) {
    if (score >= 80) return { text: "tone-good", bg: "bg-good" };
    if (score >= 55) return { text: "tone-warn", bg: "bg-warn" };
    return { text: "tone-crit", bg: "bg-crit" };
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("is-visible"), 3200);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!res.ok) {
      throw new Error(data.detail || `Request failed (${res.status})`);
    }
    return data;
  }

  // --- Navigation ---
  function switchView(viewName) {
    $$(".nav-tab").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.view === viewName);
    });
    $$(".view-panel").forEach((panel) => {
      panel.classList.toggle("is-active", panel.id === `view-${viewName}`);
    });
    if (viewName === "prospects") loadProspectPresets();
    if (viewName === "crm") {
      loadLeads();
      loadEmailSettings();
    }
    if (viewName === "autopilot") {
      loadAutopilotStatus();
    }
    if (viewName === "watchlist") loadMonitors();
    if (viewName === "settings") {
      loadBranding();
      loadEmailSettings();
      loadSenderPool();
      loadEmailLogs();
      loadPlans();
      loadBillingStatus();
      loadBillingTransactions();
    }
  }

  $$(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  $$("[data-footer-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchView(btn.dataset.footerView);
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  });

  function renderBrandWordmark(el, rawBrand) {
    if (!el) return;
    if (rawBrand.startsWith("AuditForge")) {
      const suffix = rawBrand.slice("AuditForge".length);
      el.innerHTML = `Audit<span class="brand-accent">Forge</span>${escapeHtml(suffix)}`;
    } else {
      el.textContent = rawBrand;
    }
  }

  // --- Overview KPIs ---
  async function refreshOverview() {
    try {
      const ov = await api("/api/overview");
      $("#kpi-open-pipeline").textContent = formatUsd(ov.open_pipeline_usd);
      $("#kpi-total-leads").textContent = `${ov.total_leads} tracked B2B leads`;
      $("#kpi-won-revenue").textContent = formatUsd(ov.won_revenue_usd);
      $("#kpi-retainer-mrr").textContent = `${formatUsd(ov.retainer_mrr_usd)}/mo`;
      $("#kpi-monitored-count").textContent = `${ov.monitored_sites} monitored sites`;
      $("#kpi-total-audits").textContent = ov.total_audits;
      $("#kpi-avg-score").textContent = ov.total_audits ? `Avg health: ${ov.avg_audit_score}/100` : "Avg health: —";
      $("#active-plan-chip").textContent = ov.active_plan;
      const rawBrand = ov.agency_name || "AuditForge";
      renderBrandWordmark($("#header-brand-name"), rawBrand);
      renderBrandWordmark($("#footer-brand-name"), rawBrand);
      const copyBrandEl = $("#footer-copy-brand");
      if (copyBrandEl) copyBrandEl.textContent = rawBrand;
      const emailEl = $("#footer-agency-email");
      if (emailEl && ov.agency_email) {
        emailEl.textContent = ov.agency_email;
        emailEl.href = `mailto:${ov.agency_email}`;
      }
      const webEl = $("#footer-agency-website");
      if (webEl && ov.agency_website) {
        const cleanUrl = ov.agency_website.startsWith("http")
          ? ov.agency_website
          : `https://${ov.agency_website}`;
        webEl.href = cleanUrl;
        webEl.textContent = cleanUrl.replace(/^https?:\/\//i, "").replace(/\/$/, "");
      }
    } catch (err) {
      console.error("Failed loading overview:", err);
    }
  }

  // --- Single Audit ---
  async function executeSingleAudit(url, demoMode = false, sampleProfile = "local_clinic") {
    const btn = $("#btn-run-audit");
    btn.disabled = true;
    btn.textContent = "Auditing...";
    try {
      const report = await api("/api/audits/run", {
        method: "POST",
        body: JSON.stringify({ url, demo_mode: demoMode, sample_profile: sampleProfile }),
      });
      renderActiveReport(report);
      await Promise.all([loadRecentAudits(), refreshOverview()]);
      showToast(`Audit complete for ${report.domain} (${report.overall_score}/100)`);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Website Audit";
    }
  }

  function renderActiveReport(report) {
    state.activeAudit = report;
    state.activeFixPack = null;
    state.activeFilter = "all";

    const fixPanel = $("#fix-pack-panel");
    if (fixPanel) fixPanel.style.display = "none";

    const card = $("#active-report-card");
    card.style.display = "block";
    $("#report-domain").textContent = report.domain;
    $("#report-meta").textContent =
      `${report.url} · HTTP ${report.http_status} · TTFB ${report.ttfb_ms} ms · ${report.page_size_kb} KB · Mode: ${report.mode}`;

    $("#btn-download-pdf").href = `/api/audits/${report.id}/pdf`;
    $("#btn-share-report").href = `/report/${report.id}`;
    const propBtn = $("#btn-open-proposal");
    if (propBtn) propBtn.href = `/proposal/${report.id}`;
    const dlFixBtn = $("#btn-download-fix-pack-md");
    if (dlFixBtn) dlFixBtn.href = `/api/audits/${report.id}/fix-pack/download`;

    const noteEl = $("#report-mode-note");
    if (report.details && report.details.note) {
      noteEl.textContent = report.details.note;
      noteEl.style.display = "block";
    } else {
      noteEl.style.display = "none";
    }

    const scoreItems = [
      { label: "Overall", val: report.overall_score, isOpp: false },
      { label: "SEO", val: report.seo_score, isOpp: false },
      { label: "Speed", val: report.performance_score, isOpp: false },
      { label: "Security", val: report.security_score, isOpp: false },
      { label: "UX & CRO", val: report.ux_score, isOpp: false },
      { label: "Sales Opp.", val: report.opportunity_score, isOpp: true },
    ];

    $("#report-scores-grid").innerHTML = scoreItems
      .map((item) => {
        const tone = item.isOpp ? { text: "tone-accent", bg: "bg-accent" } : scoreTone(item.val);
        return `
          <div class="score-cell">
            <div class="score-cell-label">${item.label}</div>
            <div class="score-cell-num ${tone.text}">${item.val}</div>
            <div class="score-bar"><div class="score-bar-fill ${tone.bg}" style="width: ${item.val}%"></div></div>
          </div>
        `;
      })
      .join("");

    $$("#findings-filter-bar .filter-chip").forEach((c) => {
      c.classList.toggle("is-active", c.dataset.filter === "all");
    });

    renderFindingsList();
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderFindingsList() {
    if (!state.activeAudit) return;
    const all = (state.activeAudit.details && state.activeAudit.details.findings) || [];
    const filtered = state.activeFilter === "all" ? all : all.filter((f) => f.severity === state.activeFilter);

    const container = $("#report-findings-list");
    if (!filtered.length) {
      container.innerHTML = `<div class="empty-state">No findings in this filter category.</div>`;
      return;
    }

    container.innerHTML = filtered
      .map(
        (item) => `
        <article class="finding-item">
          <div class="finding-top">
            <span class="badge badge-${escapeHtml(item.severity)}">${escapeHtml(item.severity)}</span>
            <span class="finding-cat">${escapeHtml(item.category)}</span>
            <span class="finding-metric">${escapeHtml(item.metric || "")}</span>
          </div>
          <h3 class="finding-title">${escapeHtml(item.title)}</h3>
          <p class="finding-impact"><strong>Business impact:</strong> ${escapeHtml(item.business_impact)}</p>
          <p class="finding-fix"><strong>Fix:</strong> ${escapeHtml(item.recommendation)}</p>
        </article>
      `
      )
      .join("");
  }

  $("#single-audit-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const url = $("#audit-url-input").value.trim();
    if (url) executeSingleAudit(url, false);
  });

  $$(".sample-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const url = btn.dataset.sampleUrl;
      const profile = btn.dataset.sampleProfile;
      $("#audit-url-input").value = url;
      executeSingleAudit(url, true, profile);
    });
  });

  $("#findings-filter-bar").addEventListener("click", (e) => {
    const chip = e.target.closest(".filter-chip");
    if (!chip) return;
    state.activeFilter = chip.dataset.filter;
    $$("#findings-filter-bar .filter-chip").forEach((c) => {
      c.classList.toggle("is-active", c === chip);
    });
    renderFindingsList();
  });

  // --- Implementation Fix Pack & Ready Code Snippets ---
  async function openFixPackForActiveAudit() {
    if (!state.activeAudit) return;
    const panel = $("#fix-pack-panel");
    const listEl = $("#fix-pack-list");
    const btn = $("#btn-open-fix-pack");
    if (!panel || !listEl) return;

    if (state.activeFixPack && state.activeFixPack.domain === state.activeAudit.domain && panel.style.display === "block") {
      panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
      return;
    }

    if (btn) {
      btn.disabled = true;
      btn.textContent = "Building Fix Pack...";
    }
    try {
      const pack = await api(`/api/audits/${state.activeAudit.id}/fix-pack`);
      state.activeFixPack = pack;
      renderFixPack(pack);
      panel.style.display = "block";
      panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      showToast(err.message);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Fix Pack & Code";
      }
    }
  }

  function renderFixPack(pack) {
    const liftEl = $("#fix-pack-lift-badge");
    const summaryEl = $("#fix-pack-summary");
    const listEl = $("#fix-pack-list");
    if (liftEl) {
      liftEl.textContent = `${pack.current_score} → ${pack.projected_score}/100 Est.`;
    }
    if (summaryEl) {
      summaryEl.textContent =
        `${pack.total_fixes} tailored fix guide(s) for ${pack.domain} · Est. effort: ${pack.estimated_effort} · Server: ${pack.detected_server || "Unknown"}`;
    }

    if (!pack.items || !pack.items.length) {
      listEl.innerHTML = `<div class="empty-state">All core technical checks passed on ${escapeHtml(pack.domain)} — no urgent code fixes needed!</div>`;
      return;
    }

    listEl.innerHTML = pack.items
      .map((item, idx) => {
        const stepsHtml = (item.steps || []).map((s) => `<li>${escapeHtml(s)}</li>`).join("");
        const snippets = item.snippets || [];
        let snippetBlock = "";
        if (snippets.length) {
          const tabsHtml = snippets
            .map(
              (sn, sIdx) =>
                `<button type="button" class="fix-snip-tab ${sIdx === 0 ? "is-active" : ""}" data-fix-idx="${idx}" data-snip-idx="${sIdx}">${escapeHtml(sn.label)}</button>`
            )
            .join("");
          snippetBlock = `
            <div class="fix-snippet-box" data-fix-box="${idx}">
              <div class="fix-snippet-bar">
                <div class="fix-snippet-tabs">${tabsHtml}</div>
                <button type="button" class="fix-copy-btn" data-copy-fix="${idx}" data-active-snip="0">Copy Code</button>
              </div>
              <pre class="fix-code-pre" data-code-fix="${idx}">${escapeHtml(snippets[0].code)}</pre>
            </div>
          `;
        }
        return `
          <article class="fix-card">
            <div class="fix-card-top">
              <div class="fix-card-meta">
                <span class="badge badge-${escapeHtml(item.severity)}">${escapeHtml(item.severity)}</span>
                <span class="finding-cat">${escapeHtml(item.category)}</span>
                <span class="finding-metric">~${escapeHtml(item.estimated_minutes)} min</span>
              </div>
              <span class="fix-where">${escapeHtml(item.where_to_apply)}</span>
            </div>
            <h4 class="fix-card-title">${idx + 1}. ${escapeHtml(item.title)}</h4>
            <ol class="fix-steps">${stepsHtml}</ol>
            ${snippetBlock}
          </article>
        `;
      })
      .join("");
  }

  const btnOpenFixPack = $("#btn-open-fix-pack");
  if (btnOpenFixPack) {
    btnOpenFixPack.addEventListener("click", openFixPackForActiveAudit);
  }
  const btnCloseFixPack = $("#btn-close-fix-pack");
  if (btnCloseFixPack) {
    btnCloseFixPack.addEventListener("click", () => {
      const panel = $("#fix-pack-panel");
      if (panel) panel.style.display = "none";
    });
  }

  const fixPackListEl = $("#fix-pack-list");
  if (fixPackListEl) {
    fixPackListEl.addEventListener("click", async (e) => {
      const tab = e.target.closest(".fix-snip-tab");
      if (tab && state.activeFixPack) {
        const fIdx = Number(tab.dataset.fixIdx);
        const sIdx = Number(tab.dataset.snipIdx);
        const item = state.activeFixPack.items[fIdx];
        const snip = item && item.snippets && item.snippets[sIdx];
        if (!snip) return;
        const box = fixPackListEl.querySelector(`[data-fix-box="${fIdx}"]`);
        if (box) {
          box.querySelectorAll(".fix-snip-tab").forEach((t) => t.classList.toggle("is-active", t === tab));
          const pre = box.querySelector(`[data-code-fix="${fIdx}"]`);
          if (pre) pre.textContent = snip.code;
          const cp = box.querySelector(`[data-copy-fix="${fIdx}"]`);
          if (cp) cp.dataset.activeSnip = String(sIdx);
        }
        return;
      }

      const copyBtn = e.target.closest(".fix-copy-btn");
      if (copyBtn && state.activeFixPack) {
        const fIdx = Number(copyBtn.dataset.copyFix);
        const sIdx = Number(copyBtn.dataset.activeSnip || 0);
        const item = state.activeFixPack.items[fIdx];
        const snip = item && item.snippets && item.snippets[sIdx];
        if (!snip) return;
        try {
          await navigator.clipboard.writeText(snip.code);
          const orig = copyBtn.textContent;
          copyBtn.textContent = "Copied!";
          showToast(`Copied "${snip.label}" snippet.`);
          setTimeout(() => {
            copyBtn.textContent = orig;
          }, 1600);
        } catch {
          showToast("Copy failed — please select and copy from the code box.");
        }
      }
    });
  }

  $("#btn-save-as-lead").addEventListener("click", async () => {
    if (!state.activeAudit) return;
    try {
      const domain = state.activeAudit.domain;
      const company = domain.replace(/^www\./, "").split(".")[0].replace(/-/g, " ");
      const formattedCompany = company.replace(/\b\w/g, (c) => c.toUpperCase());
      const lead = await api("/api/leads", {
        method: "POST",
        body: JSON.stringify({
          company_name: formattedCompany,
          website_url: state.activeAudit.url,
          niche: "Local Business",
          estimated_value_usd: 1200,
          audit_id: state.activeAudit.id,
        }),
      });
      state.selectedLeadId = lead.id;
      await refreshOverview();
      showToast(`Saved ${lead.company_name} to Lead CRM with personalized pitch.`);
      switchView("crm");
    } catch (err) {
      showToast(err.message);
    }
  });

  function syncSelectedAuditsUi() {
    const checked = $$(".audit-row-check:checked");
    const delBtn = $("#btn-delete-selected-audits");
    if (delBtn) {
      if (checked.length > 0) {
        delBtn.style.display = "inline-flex";
        delBtn.textContent = `Delete Selected (${checked.length})`;
      } else {
        delBtn.style.display = "none";
      }
    }
    const allBox = $("#audits-select-all");
    const total = $$(".audit-row-check").length;
    if (allBox) {
      allBox.checked = total > 0 && checked.length === total;
    }
  }

  async function loadRecentAudits() {
    try {
      const rows = await api("/api/audits?limit=30");
      const tbody = $("#recent-audits-tbody");
      const allBox = $("#audits-select-all");
      if (allBox) allBox.checked = false;
      if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No audits yet. Run your first audit above.</td></tr>`;
        syncSelectedAuditsUi();
        return;
      }
      tbody.innerHTML = rows
        .map((r) => {
          const t = scoreTone(r.overall_score);
          return `
            <tr>
              <td><input type="checkbox" class="audit-row-check" data-audit-id="${r.id}" aria-label="Select ${escapeHtml(r.domain)}"></td>
              <td><strong>${escapeHtml(r.domain)}</strong><div class="mono" style="color:var(--ink-muted)">${escapeHtml(r.mode)}</div></td>
              <td><strong class="${t.text}">${r.overall_score}/100</strong></td>
              <td>${r.seo_score}</td>
              <td>${r.performance_score}</td>
              <td>${r.security_score}</td>
              <td><span class="badge badge-neutral">${r.opportunity_score}/100</span></td>
              <td class="table-actions">
                <button type="button" class="btn btn-ghost" data-open-audit="${r.id}">Open</button>
                <button type="button" class="btn btn-ghost" data-open-fixpack="${r.id}">Fix Pack</button>
                <a class="btn btn-ghost" href="/api/audits/${r.id}/pdf" target="_blank" rel="noopener">PDF</a>
                <button type="button" class="btn btn-danger-ghost" data-delete-audit="${r.id}" data-delete-domain="${escapeHtml(r.domain)}" title="Delete this audit from database">Delete</button>
              </td>
            </tr>
          `;
        })
        .join("");
      syncSelectedAuditsUi();
    } catch (err) {
      console.error(err);
    }
  }

  $("#recent-audits-tbody").addEventListener("change", (e) => {
    if (e.target.classList.contains("audit-row-check")) {
      syncSelectedAuditsUi();
    }
  });

  const auditsSelectAll = $("#audits-select-all");
  if (auditsSelectAll) {
    auditsSelectAll.addEventListener("change", (e) => {
      $$(".audit-row-check").forEach((cb) => {
        cb.checked = e.target.checked;
      });
      syncSelectedAuditsUi();
    });
  }

  const btnDeleteSelectedAudits = $("#btn-delete-selected-audits");
  if (btnDeleteSelectedAudits) {
    btnDeleteSelectedAudits.addEventListener("click", async () => {
      const ids = $$(".audit-row-check:checked").map((cb) => cb.dataset.auditId);
      if (!ids.length) return;
      try {
        const res = await api("/api/audits/bulk-delete", {
          method: "POST",
          body: JSON.stringify({ ids }),
        });
        if (state.activeAudit && ids.includes(state.activeAudit.id)) {
          state.activeAudit = null;
          $("#active-report-card").style.display = "none";
        }
        await Promise.all([loadRecentAudits(), refreshOverview()]);
        showToast(`Deleted ${res.deleted_count} selected audit(s) from database.`);
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  const btnClearDemoAudits = $("#btn-clear-demo-audits");
  if (btnClearDemoAudits) {
    btnClearDemoAudits.addEventListener("click", async () => {
      if (!window.confirm("Remove all demo & fallback test audits? Your live scans will be kept.")) return;
      try {
        const res = await api("/api/audits/bulk-delete", {
          method: "POST",
          body: JSON.stringify({ only_demo: true }),
        });
        await Promise.all([loadRecentAudits(), refreshOverview()]);
        showToast(`Cleaned ${res.deleted_count} demo audit(s) from database.`);
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  const btnClearAllAudits = $("#btn-clear-all-audits");
  if (btnClearAllAudits) {
    btnClearAllAudits.addEventListener("click", async () => {
      if (!window.confirm("Delete ALL saved audit reports from the database? This cannot be undone.")) return;
      try {
        const res = await api("/api/audits/bulk-delete", {
          method: "POST",
          body: JSON.stringify({ delete_all: true }),
        });
        state.activeAudit = null;
        $("#active-report-card").style.display = "none";
        await Promise.all([loadRecentAudits(), refreshOverview()]);
        showToast(`Cleared all ${res.deleted_count} audit report(s).`);
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  $("#recent-audits-tbody").addEventListener("click", async (e) => {
    const delBtn = e.target.closest("[data-delete-audit]");
    if (delBtn) {
      const id = delBtn.dataset.deleteAudit;
      const dom = delBtn.dataset.deleteDomain || "domain";
      try {
        await api(`/api/audits/${id}`, { method: "DELETE" });
        if (state.activeAudit && state.activeAudit.id === id) {
          state.activeAudit = null;
          $("#active-report-card").style.display = "none";
        }
        await Promise.all([loadRecentAudits(), refreshOverview()]);
        showToast(`Deleted audit for ${dom}.`);
      } catch (err) {
        showToast(err.message);
      }
      return;
    }
    const fixBtn = e.target.closest("[data-open-fixpack]");
    if (fixBtn) {
      try {
        const detail = await api(`/api/audits/${fixBtn.dataset.openFixpack}`);
        renderActiveReport(detail);
        await openFixPackForActiveAudit();
      } catch (err) {
        showToast(err.message);
      }
      return;
    }
    const btn = e.target.closest("[data-open-audit]");
    if (!btn) return;
    try {
      const detail = await api(`/api/audits/${btn.dataset.openAudit}`);
      renderActiveReport(detail);
    } catch (err) {
      showToast(err.message);
    }
  });

  // --- Automated Foreign Prospect Finder ---
  let presetsLoaded = false;
  async function loadProspectPresets() {
    if (presetsLoaded) return;
    try {
      const data = await api("/api/prospects/presets");
      presetsLoaded = true;
      const providers = data.providers || {};
      const liveReady = Object.entries(providers)
        .filter(([k, v]) => k !== "demo" && v.ready)
        .map(([, v]) => v.label);
      const statusEl = $("#prospect-provider-status");
      if (statusEl) {
        statusEl.textContent = `Live sources ready: ${liveReady.join(" · ") || "Demo only"}`;
      }
    } catch (err) {
      console.error("Failed loading prospect presets:", err);
    }
  }

  // --- Smart Worldwide City Autocomplete Combobox ---
  const cityInput = $("#prospect-location-input");
  const cityMenu = $("#city-suggestions-menu");
  const cityClearBtn = $("#btn-clear-city");
  let citySuggestions = [];
  let cityHighlightIdx = -1;
  let cityDebounceTimer = null;
  let cityReqSeq = 0;

  function highlightMatch(text, query) {
    const safe = escapeHtml(text);
    const q = (query || "").trim();
    if (!q) return safe;
    const idx = text.toLowerCase().indexOf(q.toLowerCase());
    if (idx === -1) return safe;
    return (
      escapeHtml(text.slice(0, idx)) +
      `<mark>${escapeHtml(text.slice(idx, idx + q.length))}</mark>` +
      escapeHtml(text.slice(idx + q.length))
    );
  }

  function closeCityMenu() {
    if (!cityMenu || !cityInput) return;
    cityMenu.style.display = "none";
    cityInput.setAttribute("aria-expanded", "false");
    cityHighlightIdx = -1;
  }

  function renderCityDropdown(items, query) {
    if (!cityMenu || !cityInput) return;
    citySuggestions = items || [];
    cityHighlightIdx = citySuggestions.length ? 0 : -1;

    if (!citySuggestions.length) {
      cityMenu.innerHTML = `<div class="city-dropdown-empty">No matching city found for "${escapeHtml(query)}" — you can still press Enter to search it directly.</div>`;
      cityMenu.style.display = "block";
      cityInput.setAttribute("aria-expanded", "true");
      return;
    }

    const rowsHtml = citySuggestions
      .map((c, idx) => {
        const displayName = c.local_name ? `${c.name} (${c.local_name})` : c.name;
        const popHtml = c.population_label ? `<span class="city-pop">${escapeHtml(c.population_label)}</span>` : "";
        return `
          <button type="button" class="city-opt ${idx === 0 ? "is-highlighted" : ""}" role="option" data-city-idx="${idx}">
            <span class="city-opt-left">
              <span class="city-cc">${escapeHtml(c.country_code || "GL")}</span>
              <span class="city-opt-text">
                <span class="city-opt-name">${highlightMatch(displayName, query)}</span>
                <span class="city-opt-sub">${escapeHtml(c.subtitle || c.value)}</span>
              </span>
            </span>
            ${popHtml}
          </button>
        `;
      })
      .join("");

    cityMenu.innerHTML =
      rowsHtml +
      `<div class="city-dropdown-foot"><span>Worldwide search · 200,000+ cities</span><span>↑↓ Navigate · Enter to select</span></div>`;
    cityMenu.style.display = "block";
    cityInput.setAttribute("aria-expanded", "true");
  }

  function selectCitySuggestion(idx) {
    const item = citySuggestions[idx];
    if (!item || !cityInput) return;
    cityInput.value = item.value;
    closeCityMenu();
    const demoToggle = $("#prospect-demo-toggle");
    if (demoToggle) demoToggle.checked = false;
    const providerSel = $("#prospect-provider-select");
    if (providerSel && providerSel.value === "demo") providerSel.value = "auto";
  }

  function updateCityHighlight(newIdx) {
    if (!cityMenu || !citySuggestions.length) return;
    cityHighlightIdx = (newIdx + citySuggestions.length) % citySuggestions.length;
    const opts = Array.from(cityMenu.querySelectorAll(".city-opt"));
    opts.forEach((el, i) => {
      el.classList.toggle("is-highlighted", i === cityHighlightIdx);
      if (i === cityHighlightIdx) el.scrollIntoView({ block: "nearest" });
    });
  }

  async function fetchCitySuggestions(query) {
    const mySeq = ++cityReqSeq;
    try {
      const data = await api(`/api/prospects/cities?q=${encodeURIComponent(query)}&limit=10`);
      if (mySeq !== cityReqSeq) return;
      renderCityDropdown(data.cities || [], query);
    } catch (err) {
      console.error("City autocomplete failed:", err);
    }
  }

  if (cityInput && cityMenu) {
    cityInput.addEventListener("input", () => {
      const q = cityInput.value.trim();
      clearTimeout(cityDebounceTimer);
      cityDebounceTimer = setTimeout(() => fetchCitySuggestions(q), q.length <= 2 ? 60 : 180);
    });

    cityInput.addEventListener("focus", () => {
      fetchCitySuggestions(cityInput.value.trim());
    });

    cityInput.addEventListener("keydown", (e) => {
      if (cityMenu.style.display !== "block" || !citySuggestions.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        updateCityHighlight(cityHighlightIdx + 1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        updateCityHighlight(cityHighlightIdx - 1);
      } else if (e.key === "Enter" && cityHighlightIdx >= 0) {
        e.preventDefault();
        selectCitySuggestion(cityHighlightIdx);
      } else if (e.key === "Escape") {
        closeCityMenu();
      }
    });

    cityMenu.addEventListener("mousedown", (e) => {
      const opt = e.target.closest("[data-city-idx]");
      if (!opt) return;
      e.preventDefault();
      selectCitySuggestion(Number(opt.dataset.cityIdx));
    });

    document.addEventListener("click", (e) => {
      if (!e.target.closest("#prospect-city-combo")) {
        closeCityMenu();
      }
    });
  }

  if (cityClearBtn && cityInput) {
    cityClearBtn.addEventListener("click", () => {
      cityInput.value = "";
      cityInput.focus();
      fetchCitySuggestions("");
    });
  }

  $$("#prospect-city-chips [data-city]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("#prospect-location-input").value = btn.dataset.city;
      closeCityMenu();
      const demoToggle = $("#prospect-demo-toggle");
      if (demoToggle) demoToggle.checked = false;
      const providerSel = $("#prospect-provider-select");
      if (providerSel && providerSel.value === "demo") providerSel.value = "auto";
    });
  });

  const prospectNicheSel = $("#prospect-niche-select");
  if (prospectNicheSel) {
    prospectNicheSel.addEventListener("change", () => {
      const wrap = $("#prospect-custom-niche-wrap");
      const inp = $("#prospect-custom-niche-input");
      if (!wrap) return;
      const isCustom = prospectNicheSel.value === "custom";
      wrap.style.display = isCustom ? "flex" : "none";
      if (isCustom && inp) inp.focus();
    });
  }

  const prospectProviderSel = $("#prospect-provider-select");
  if (prospectProviderSel) {
    prospectProviderSel.addEventListener("change", () => {
      const demoToggle = $("#prospect-demo-toggle");
      if (!demoToggle) return;
      demoToggle.checked = prospectProviderSel.value === "demo";
    });
  }

  async function executeProspectDiscovery({ demoOverride = null } = {}) {
    const btn = $("#btn-discover-prospects");
    const demoBtn = $("#btn-prospect-demo-run");
    const rawNiche = $("#prospect-niche-select").value;
    const customNiche = ($("#prospect-custom-niche-input")?.value || "").trim();
    if (rawNiche === "custom" && !customNiche) {
      showToast("Please type a custom industry keyword (e.g. bakery, yacht charter, boutique hotel).");
      $("#prospect-custom-niche-input")?.focus();
      return;
    }
    const niche = rawNiche === "custom" ? customNiche : rawNiche;
    const location = $("#prospect-location-input").value.trim() || "Austin, TX";
    const provider = $("#prospect-provider-select").value;
    const limit = Number($("#prospect-limit-select").value || 10);
    const enrich = $("#prospect-enrich-toggle").checked;
    const demoMode = demoOverride !== null ? demoOverride : $("#prospect-demo-toggle").checked;

    btn.disabled = true;
    demoBtn.disabled = true;
    btn.textContent = demoMode ? "Loading demo prospects..." : "Discovering & enriching sites...";

    try {
      const res = await api("/api/prospects/discover", {
        method: "POST",
        body: JSON.stringify({
          niche,
          location,
          limit,
          provider: demoMode ? "demo" : provider,
          enrich_contacts: enrich,
          demo_mode: demoMode,
        }),
      });

      state.discoveredProspects = res.prospects || [];
      state.lastProspectDemoMode = res.provider_used.startsWith("demo");

      const card = $("#prospect-results-card");
      card.style.display = "block";
      const modeBadge = $("#prospect-mode-badge");
      if (modeBadge) {
        const isDemo = res.provider_used.startsWith("demo");
        modeBadge.style.display = "inline-flex";
        modeBadge.className = `badge ${isDemo ? "badge-warning" : "badge-passed"}`;
        modeBadge.textContent = isDemo
          ? res.provider_used === "demo_fallback"
            ? "DEMO FALLBACK"
            : "OFFLINE DEMO"
          : `LIVE · ${res.provider_used.toUpperCase()}`;
      }
      $("#prospect-results-summary").textContent =
        `Found ${res.count} foreign business(es) for ${res.niche} in ${res.location} via ${res.provider_used}.`;

      const noteEl = $("#prospect-results-note");
      if (res.note) {
        noteEl.textContent = res.note;
        noteEl.style.display = "block";
      } else {
        noteEl.style.display = "none";
      }

      renderDiscoveredProspects();
      showToast(`Discovered ${res.count} prospects in ${res.location}.`);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      demoBtn.disabled = false;
      btn.textContent = "Find Foreign Prospects";
    }
  }

  function renderDiscoveredProspects() {
    const tbody = $("#prospect-results-tbody");
    const list = state.discoveredProspects;
    const selectAll = $("#prospect-select-all");
    if (selectAll) selectAll.checked = true;

    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No businesses matched this query. Try another city or enable Instant Demo Dataset.</td></tr>`;
      return;
    }

    tbody.innerHTML = list
      .map((p, idx) => {
        const stackTags = (p.tech_stack || [])
          .map((t) => `<span class="tag-chip tag-chip--accent">${escapeHtml(t)}</span>`)
          .join("");
        const sigTags = (p.redesign_signals || [])
          .map((s) => {
            const cls = s.toLowerCase().includes("no https") ? "tag-chip--crit" : "tag-chip--warn";
            return `<span class="tag-chip ${cls}">${escapeHtml(s)}</span>`;
          })
          .join("");
        const emailHtml = p.contact_email
          ? `<div class="mono" style="color:var(--accent); font-weight:600;">${escapeHtml(p.contact_email)}</div>`
          : `<div style="color:var(--ink-muted); font-size:0.78rem;">No public email found</div>`;
        const phoneHtml = p.phone
          ? `<div class="mono" style="color:var(--ink-muted); font-size:0.76rem;">${escapeHtml(p.phone)}</div>`
          : "";
        return `
          <tr>
            <td><input type="checkbox" class="prospect-row-check" data-prospect-idx="${idx}" checked aria-label="Select ${escapeHtml(p.company_name)}"></td>
            <td>
              <strong>${escapeHtml(p.company_name)}</strong>
              <div class="mono" style="color:var(--ink-muted);">
                <a href="${escapeHtml(p.website_url)}" target="_blank" rel="noopener" style="color:inherit;">${escapeHtml(p.domain)}</a>
              </div>
              <div style="color:var(--ink-muted); font-size:0.75rem;">${escapeHtml(p.address || p.location)}</div>
            </td>
            <td>${emailHtml}${phoneHtml}</td>
            <td>
              <div class="signal-tags">
                ${stackTags}
                ${sigTags || '<span class="tag-chip">Ready for Full Audit</span>'}
              </div>
            </td>
            <td><strong>${formatUsd(p.estimated_deal_usd || 1200)}</strong></td>
            <td><span class="badge badge-neutral">${escapeHtml(p.source)}</span></td>
          </tr>
        `;
      })
      .join("");
  }

  function getSelectedProspects() {
    const checkedIndices = $$(".prospect-row-check:checked").map((el) => Number(el.dataset.prospectIdx));
    return checkedIndices.map((i) => state.discoveredProspects[i]).filter(Boolean);
  }

  $("#prospect-discover-form").addEventListener("submit", (e) => {
    e.preventDefault();
    executeProspectDiscovery();
  });

  $("#btn-prospect-demo-run").addEventListener("click", () => {
    executeProspectDiscovery({ demoOverride: true });
  });

  $("#prospect-select-all").addEventListener("change", (e) => {
    $$(".prospect-row-check").forEach((cb) => {
      cb.checked = e.target.checked;
    });
  });

  $("#btn-import-selected-prospects").addEventListener("click", async () => {
    const selected = getSelectedProspects();
    if (!selected.length) {
      showToast("Select at least one prospect to audit & import.");
      return;
    }
    const btn = $("#btn-import-selected-prospects");
    btn.disabled = true;
    btn.textContent = `Auditing ${selected.length} prospect(s)...`;
    try {
      const res = await api("/api/prospects/audit-and-import", {
        method: "POST",
        body: JSON.stringify({
          prospects: selected,
          niche: selected[0].niche || "Local Business",
          demo_mode: state.lastProspectDemoMode || $("#prospect-demo-toggle").checked,
        }),
      });
      await Promise.all([loadRecentAudits(), refreshOverview()]);
      showToast(`Audited & imported ${res.imported_count} lead(s) into Lead CRM with custom cold emails.`);
      switchView("crm");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Audit Selected & Push to CRM";
    }
  });

  $("#btn-send-prospects-to-batch").addEventListener("click", () => {
    const selected = getSelectedProspects();
    if (!selected.length) {
      showToast("Select at least one prospect first.");
      return;
    }
    $("#batch-urls-textarea").value = selected.map((p) => p.website_url).join("\n");
    $("#batch-niche-input").value = selected[0].niche || "Local Service Business";
    $("#batch-demo-mode").checked = state.lastProspectDemoMode;
    switchView("batch");
    showToast(`Copied ${selected.length} domain(s) into Batch Scanner.`);
  });

  $("#btn-export-prospects-csv").addEventListener("click", () => {
    const selected = getSelectedProspects();
    if (!selected.length) {
      showToast("No selected prospects to export.");
      return;
    }
    const headers = ["Company", "Domain", "Website", "Email", "Phone", "Niche", "Location", "Tech Stack", "Signals", "Est Deal USD"];
    const escapeCsv = (val) => `"${String(val ?? "").replace(/"/g, '""')}"`;
    const rows = selected.map((p) =>
      [
        p.company_name,
        p.domain,
        p.website_url,
        p.contact_email,
        p.phone,
        p.niche,
        p.location,
        (p.tech_stack || []).join("; "),
        (p.redesign_signals || []).join("; "),
        p.estimated_deal_usd,
      ]
        .map(escapeCsv)
        .join(",")
    );
    const csv = "\uFEFF" + [headers.join(","), ...rows].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "auditforge-prospects.csv";
    a.click();
    URL.revokeObjectURL(url);
    showToast(`Exported ${selected.length} prospect(s) to CSV.`);
  });

  // --- Batch Prospect Scanner ---
  $("#btn-load-sample-batch").addEventListener("click", () => {
    $("#batch-urls-textarea").value = [
      "http://brightsmile-dental-demo.com",
      "https://nordic-roast-coffee-demo.com",
      "https://pulsemetrics-cloud-demo.io",
    ].join("\n");
    $("#batch-niche-input").value = "Local Dental & Boutique Brands";
    $("#batch-demo-mode").checked = true;
    showToast("Loaded 3 sample prospect domains. Click Scan Prospects to run.");
  });

  $("#batch-scan-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const raw = $("#batch-urls-textarea").value;
    const urls = raw
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!urls.length) return;

    const btn = $("#btn-run-batch");
    btn.disabled = true;
    btn.textContent = `Scanning ${urls.length} domains...`;

    try {
      const res = await api("/api/audits/batch", {
        method: "POST",
        body: JSON.stringify({
          urls,
          niche: $("#batch-niche-input").value.trim() || "Local Business",
          auto_create_leads: $("#batch-auto-leads").checked,
          demo_mode: $("#batch-demo-mode").checked,
        }),
      });

      $("#batch-results-card").style.display = "block";
      $("#batch-results-summary").textContent =
        `Scanned ${res.scanned_count} domain(s) · Added ${res.leads_created} prospect(s) to Lead CRM · Sorted by highest Opportunity Score.`;

      $("#batch-results-tbody").innerHTML = res.results
        .map((item) => {
          if (!item.ok) {
            return `<tr><td colspan="6" style="color:var(--status-crit)">Failed: ${escapeHtml(item.url)} — ${escapeHtml(item.error)}</td></tr>`;
          }
          const a = item.audit;
          const t = scoreTone(a.overall_score);
          return `
            <tr>
              <td><strong>${escapeHtml(item.company_name)}</strong><div class="mono" style="color:var(--ink-muted)">${escapeHtml(a.domain)}</div></td>
              <td><strong class="${t.text}">${a.overall_score}/100</strong></td>
              <td><strong class="tone-accent">${a.opportunity_score}/100</strong></td>
              <td>${a.critical_count} critical · ${a.warning_count} warn</td>
              <td>${escapeHtml(item.pitch.subject)}</td>
              <td>
                <a class="btn btn-ghost" href="/api/audits/${a.id}/pdf" target="_blank" rel="noopener">PDF</a>
                <a class="btn btn-ghost" href="/report/${a.id}" target="_blank" rel="noopener">Link</a>
              </td>
            </tr>
          `;
        })
        .join("");

      await Promise.all([loadRecentAudits(), refreshOverview()]);
      showToast(`Batch scan finished: ${res.scanned_count} sites analyzed.`);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Scan Prospects & Rank Opportunities";
    }
  });

  $("#btn-goto-crm-from-batch").addEventListener("click", () => switchView("crm"));

  // --- Lead CRM & Outreach Studio ---
  async function loadLeads() {
    try {
      const stage = $("#crm-stage-filter").value;
      const query = stage ? `?stage=${encodeURIComponent(stage)}` : "";
      const csvBtn = $("#btn-export-leads-csv");
      if (csvBtn) csvBtn.href = `/api/leads/export.csv${query}`;
      const leads = await api(`/api/leads${query}`);
      state.leads = leads;

      const tbody = $("#crm-leads-tbody");
      if (!leads.length) {
        tbody.innerHTML = `<tr><td colspan="5" class="empty-state">No leads in this view yet.</td></tr>`;
        $("#pitch-editor-wrap").style.display = "none";
        $("#pitch-selected-company").textContent = "Select a lead on the left to inspect or copy their custom email.";
        return;
      }

      tbody.innerHTML = leads
        .map(
          (l) => `
          <tr data-lead-row="${l.id}" style="${l.id === state.selectedLeadId ? "background:var(--accent-soft)" : ""}">
            <td>
              <strong>${escapeHtml(l.company_name)}</strong>
              <div class="mono" style="color:var(--ink-muted); max-width:210px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml(l.website_url)}">${escapeHtml(l.website_url)}</div>
            </td>
            <td><span class="badge badge-neutral">${l.opportunity_score}/100</span></td>
            <td><strong>${formatUsd(l.estimated_value_usd)}</strong></td>
            <td>
              <select class="field-select" data-stage-select="${l.id}" style="min-width:108px; padding:5px 8px; font-size:0.8rem;">
                ${["new", "audit_sent", "replied", "proposal", "won", "lost"]
                  .map(
                    (st) =>
                      `<option value="${st}" ${l.stage === st ? "selected" : ""}>${st.replace("_", " ")}</option>`
                  )
                  .join("")}
              </select>
            </td>
            <td>
              <div class="table-actions">
                <button type="button" class="btn btn-ghost" data-inspect-lead="${l.id}">Pitch</button>
                <button type="button" class="btn btn-ghost" data-delete-lead="${l.id}" title="Delete lead">×</button>
              </div>
            </td>
          </tr>
        `
        )
        .join("");

      const active = leads.find((x) => x.id === state.selectedLeadId) || leads[0];
      selectLead(active.id);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function selectLead(leadId) {
    const lead = state.leads.find((x) => x.id === leadId);
    if (!lead) return;
    state.selectedLeadId = lead.id;
    state.activeLeadChannel = "cold_email";
    state.activeLeadChannelsData = null;

    $$("#crm-leads-tbody tr").forEach((tr) => {
      tr.style.background = tr.dataset.leadRow === lead.id ? "var(--accent-soft)" : "";
    });
    $$("#pitch-channel-bar .filter-chip").forEach((c) => {
      c.classList.toggle("is-active", c.dataset.channel === "cold_email");
    });

    $("#pitch-selected-company").textContent = `${lead.company_name} · ${lead.niche} · Site health ${lead.overall_site_score}/100`;
    $("#pitch-contact-email").value = lead.contact_email || "";
    $("#pitch-deal-value").value = lead.estimated_value_usd || 1200;
    $("#pitch-subject-input").value = lead.outreach_subject || "";
    $("#pitch-body-textarea").value = lead.outreach_body || "";
    const subjField = $("#pitch-subject-field");
    if (subjField) subjField.style.display = "flex";
    const bodyLabel = $("#pitch-body-label");
    if (bodyLabel) bodyLabel.textContent = "Email Body (Grounded in Real Audit Findings)";
    const waBtn = $("#btn-lead-whatsapp-link");
    if (waBtn) waBtn.style.display = "none";

    const pdfBtn = $("#btn-lead-pdf-link");
    const propBtn = $("#btn-lead-proposal-link");
    const attachPdfWrap = $("#pitch-pdf-toggle-wrap");
    const attachPdfChk = $("#pitch-attach-pdf");
    if (lead.audit_id) {
      pdfBtn.style.display = "inline-flex";
      pdfBtn.href = `/api/audits/${lead.audit_id}/pdf`;
      if (propBtn) {
        propBtn.style.display = "inline-flex";
        propBtn.href = `/proposal/${lead.audit_id}`;
      }
      if (attachPdfWrap) attachPdfWrap.style.display = "inline-flex";
      if (attachPdfChk) attachPdfChk.checked = state.emailSettings ? !!state.emailSettings.attach_pdf_default : true;
    } else {
      pdfBtn.style.display = "none";
      if (propBtn) propBtn.style.display = "none";
      if (attachPdfWrap) attachPdfWrap.style.display = "none";
      if (attachPdfChk) attachPdfChk.checked = false;
    }

    syncPitchEmailControls("cold_email");
    $("#pitch-editor-wrap").style.display = "block";
    loadLeadEmailHistory(lead.id);

    // Preload multi-channel follow-up & WhatsApp/LinkedIn DM in background
    try {
      const ch = await api(`/api/leads/${lead.id}/channels`);
      if (state.selectedLeadId === lead.id) {
        state.activeLeadChannelsData = ch;
      }
    } catch {
      // keep primary cold email seamlessly
    }
  }

  function syncPitchEmailControls(channelName) {
    const isDm = channelName === "social_dm";
    const controlsBar = $("#pitch-email-controls");
    const sendBtn = $("#btn-send-lead-email");
    const previewBtn = $("#btn-preview-lead-email");
    const copyBtn = $("#btn-copy-pitch");
    if (controlsBar) controlsBar.style.display = isDm ? "none" : "flex";
    if (sendBtn) sendBtn.style.display = isDm ? "none" : "inline-flex";
    if (previewBtn) previewBtn.style.display = isDm ? "none" : "inline-flex";
    if (copyBtn) {
      copyBtn.classList.toggle("btn-primary", isDm);
      copyBtn.classList.toggle("btn-secondary", !isDm);
    }
  }

  async function loadLeadEmailHistory(leadId) {
    const banner = $("#pitch-send-history");
    if (!banner) return;
    banner.style.display = "none";
    banner.classList.remove("is-failed");
    try {
      const logs = await api(`/api/email/logs?lead_id=${encodeURIComponent(leadId)}&limit=1`);
      if (state.selectedLeadId !== leadId || !logs.length) return;
      const latest = logs[0];
      const ts = (latest.sent_at || "").slice(0, 16).replace("T", " ");
      if (latest.status === "sent") {
        const pdfPart = latest.attached_pdf ? " · PDF attached" : "";
        banner.textContent = `Last email sent to ${latest.to_email} via ${String(latest.provider || "smtp").toUpperCase()}${pdfPart} · ${ts} UTC`;
        banner.style.display = "block";
      } else {
        banner.classList.add("is-failed");
        banner.textContent = `Last delivery attempt to ${latest.to_email} failed (${ts} UTC): ${latest.error_message || "Check email settings."}`;
        banner.style.display = "block";
      }
    } catch {
      // ignore history lookup errors cleanly
    }
  }

  function applyLeadChannel(channelName) {
    const lead = state.leads.find((x) => x.id === state.selectedLeadId);
    if (!lead) return;
    state.activeLeadChannel = channelName;
    $$("#pitch-channel-bar .filter-chip").forEach((c) => {
      c.classList.toggle("is-active", c.dataset.channel === channelName);
    });
    const ch = state.activeLeadChannelsData;
    const subjField = $("#pitch-subject-field");
    const bodyLabel = $("#pitch-body-label");
    const waBtn = $("#btn-lead-whatsapp-link");

    if (channelName === "cold_email") {
      if (subjField) subjField.style.display = "flex";
      if (bodyLabel) bodyLabel.textContent = "Cold Email Body (Grounded in Real Audit Findings)";
      $("#pitch-subject-input").value = lead.outreach_subject || (ch && ch.cold_email.subject) || "";
      $("#pitch-body-textarea").value = lead.outreach_body || (ch && ch.cold_email.body) || "";
      if (waBtn) waBtn.style.display = "none";
    } else if (channelName === "followup_email") {
      if (subjField) subjField.style.display = "flex";
      if (bodyLabel) bodyLabel.textContent = "Day-3 Follow-Up Email (Includes Live Report & Proposal Link)";
      $("#pitch-subject-input").value = (ch && ch.followup_email && ch.followup_email.subject) || `Re: ${lead.outreach_subject || ""}`;
      $("#pitch-body-textarea").value = (ch && ch.followup_email && ch.followup_email.body) || lead.outreach_body || "";
      if (waBtn) waBtn.style.display = "none";
    } else if (channelName === "social_dm") {
      if (subjField) subjField.style.display = "none";
      if (bodyLabel) bodyLabel.textContent = "WhatsApp / LinkedIn DM (Short Conversational Pitch)";
      const dmText = (ch && ch.social_dm && ch.social_dm.body) || lead.outreach_body || "";
      $("#pitch-body-textarea").value = dmText;
      if (waBtn) {
        waBtn.href = `https://wa.me/?text=${encodeURIComponent(dmText)}`;
        waBtn.style.display = "inline-flex";
      }
    }
    syncPitchEmailControls(channelName);
  }

  const pitchChannelBar = $("#pitch-channel-bar");
  if (pitchChannelBar) {
    pitchChannelBar.addEventListener("click", (e) => {
      const chip = e.target.closest(".filter-chip");
      if (!chip) return;
      applyLeadChannel(chip.dataset.channel);
    });
  }

  $("#crm-stage-filter").addEventListener("change", loadLeads);

  $("#crm-leads-tbody").addEventListener("click", async (e) => {
    const inspectBtn = e.target.closest("[data-inspect-lead]");
    if (inspectBtn) {
      selectLead(inspectBtn.dataset.inspectLead);
      return;
    }
    const delBtn = e.target.closest("[data-delete-lead]");
    if (delBtn) {
      try {
        await api(`/api/leads/${delBtn.dataset.deleteLead}`, { method: "DELETE" });
        await Promise.all([loadLeads(), refreshOverview()]);
        showToast("Lead removed.");
      } catch (err) {
        showToast(err.message);
      }
    }
  });

  $("#crm-leads-tbody").addEventListener("change", async (e) => {
    const sel = e.target.closest("[data-stage-select]");
    if (!sel) return;
    try {
      await api(`/api/leads/${sel.dataset.stageSelect}`, {
        method: "PATCH",
        body: JSON.stringify({ stage: sel.value }),
      });
      await refreshOverview();
      showToast(`Lead moved to ${sel.value.replace("_", " ")}.`);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("#btn-copy-pitch").addEventListener("click", async () => {
    const body = $("#pitch-body-textarea").value;
    const text =
      state.activeLeadChannel === "social_dm"
        ? body
        : `Subject: ${$("#pitch-subject-input").value}\n\n${body}`;
    try {
      await navigator.clipboard.writeText(text);
      showToast(
        state.activeLeadChannel === "social_dm"
          ? "WhatsApp / LinkedIn DM copied to clipboard."
          : "Personalized email copied to clipboard."
      );
    } catch {
      showToast("Select and copy the message text directly.");
    }
  });

  $("#btn-save-lead-changes").addEventListener("click", async () => {
    if (!state.selectedLeadId) return;
    try {
      await api(`/api/leads/${state.selectedLeadId}`, {
        method: "PATCH",
        body: JSON.stringify({
          contact_email: $("#pitch-contact-email").value.trim(),
          estimated_value_usd: Number($("#pitch-deal-value").value || 0),
          outreach_subject: $("#pitch-subject-input").value,
          outreach_body: $("#pitch-body-textarea").value,
        }),
      });
      await Promise.all([loadLeads(), refreshOverview()]);
      showToast("Lead & outreach pitch saved.");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("#btn-regenerate-pitch").addEventListener("click", async () => {
    if (!state.selectedLeadId) return;
    try {
      await api(`/api/leads/${state.selectedLeadId}/regenerate-pitch`, { method: "POST" });
      await loadLeads();
      showToast("Outreach pitch regenerated using current studio branding.");
    } catch (err) {
      showToast(err.message);
    }
  });

  // --- Built-in Outbound Email Preview & Real Delivery ---
  function jumpToEmailSettings() {
    closeEmailPreviewModal();
    switchView("settings");
    setTimeout(() => {
      const card = $("#email-delivery-card");
      if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 80);
  }

  function updateSenderStatusChip(cfg) {
    const chip = $("#pitch-sender-status");
    const txt = $("#pitch-sender-status-text");
    if (!chip || !txt || !cfg) return;
    chip.classList.remove("is-ready", "is-unconfigured");
    if (cfg.configured) {
      chip.classList.add("is-ready");
      if (cfg.pool_active_count && cfg.pool_active_count > 1) {
        txt.textContent = `Pool Ready · ${cfg.pool_active_count} Inboxes (${cfg.pool_daily_capacity}/d)`;
      } else {
        txt.textContent = `${String(cfg.provider || "smtp").toUpperCase()} Ready`;
      }
    } else {
      chip.classList.add("is-unconfigured");
      txt.textContent = "Configure Sender →";
    }
  }

  function buildCurrentLeadEmailPayload() {
    const lead = state.leads.find((x) => x.id === state.selectedLeadId);
    const channel = state.activeLeadChannel === "followup_email" ? "followup_email" : "cold_email";
    return {
      to_email: ($("#pitch-contact-email")?.value || "").trim(),
      subject: ($("#pitch-subject-input")?.value || "").trim(),
      body: ($("#pitch-body-textarea")?.value || "").trim(),
      attach_pdf: Boolean($("#pitch-attach-pdf")?.checked && lead && lead.audit_id),
      channel,
      deal_value_usd: Number($("#pitch-deal-value")?.value || 0),
    };
  }

  function closeEmailPreviewModal() {
    const modal = $("#email-preview-modal");
    if (modal) modal.style.display = "none";
  }

  async function openEmailPreviewModal() {
    if (!state.selectedLeadId) return;
    const btn = $("#btn-preview-lead-email");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Rendering Preview...";
    }
    try {
      const payload = buildCurrentLeadEmailPayload();
      const res = await api(`/api/leads/${state.selectedLeadId}/email-preview`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      $("#preview-env-from").textContent = res.from_display || "AuditForge Studio";
      $("#preview-env-to").textContent = res.to_email || "(Enter Prospect Email before sending)";
      $("#preview-env-subject").textContent = res.subject || "(No subject)";
      const pdfRow = $("#preview-env-pdf-row");
      const pdfName = $("#preview-env-pdf-name");
      if (pdfRow && pdfName) {
        if (res.attached_pdf && res.pdf_filename) {
          pdfName.textContent = res.pdf_filename;
          pdfRow.style.display = "flex";
        } else {
          pdfRow.style.display = "none";
        }
      }
      const iframe = $("#email-preview-iframe");
      if (iframe) iframe.srcdoc = res.html || "";

      const hint = $("#preview-sender-hint");
      if (hint) {
        if (res.email_configured) {
          hint.innerHTML = `Ready to deliver via <strong>${escapeHtml(String(res.provider || "smtp").toUpperCase())}</strong>.`;
        } else {
          hint.innerHTML = `Sender not configured yet — <button type="button" id="btn-preview-goto-email-cfg">Connect Gmail, SMTP, or Resend</button>`;
          const linkBtn = $("#btn-preview-goto-email-cfg");
          if (linkBtn) linkBtn.addEventListener("click", jumpToEmailSettings);
        }
      }

      const stage = $("#email-preview-stage");
      if (stage) stage.classList.remove("is-mobile");
      $$("#email-preview-viewport .filter-chip").forEach((c) => {
        c.classList.toggle("is-active", c.dataset.vp === "desktop");
      });

      const modal = $("#email-preview-modal");
      if (modal) modal.style.display = "flex";
    } catch (err) {
      showToast(err.message);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Preview Styled Email";
      }
    }
  }

  async function sendActiveLeadEmail(triggerBtn) {
    if (!state.selectedLeadId) return;
    const payload = buildCurrentLeadEmailPayload();
    if (!payload.to_email || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(payload.to_email)) {
      closeEmailPreviewModal();
      showToast("Please enter a valid Prospect Email address first.");
      $("#pitch-contact-email")?.focus();
      return;
    }
    if (!payload.subject) {
      showToast("Please enter an Email Subject before sending.");
      $("#pitch-subject-input")?.focus();
      return;
    }
    if (!payload.body) {
      showToast("Email Body cannot be empty.");
      $("#pitch-body-textarea")?.focus();
      return;
    }

    const originalHtml = triggerBtn ? triggerBtn.innerHTML : "";
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Sending Email...";
    }

    try {
      const res = await api(`/api/leads/${state.selectedLeadId}/send-email`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      closeEmailPreviewModal();
      showToast(res.message || `Email sent to ${payload.to_email}!`);
      await Promise.all([loadLeads(), refreshOverview(), loadEmailLogs()]);
      await loadLeadEmailHistory(state.selectedLeadId);
    } catch (err) {
      showToast(err.message);
      await loadLeadEmailHistory(state.selectedLeadId);
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.innerHTML = originalHtml;
      }
    }
  }

  const senderStatusBtn = $("#pitch-sender-status");
  if (senderStatusBtn) senderStatusBtn.addEventListener("click", jumpToEmailSettings);

  const previewEmailBtn = $("#btn-preview-lead-email");
  if (previewEmailBtn) previewEmailBtn.addEventListener("click", openEmailPreviewModal);

  const sendLeadEmailBtn = $("#btn-send-lead-email");
  if (sendLeadEmailBtn) {
    sendLeadEmailBtn.addEventListener("click", () => sendActiveLeadEmail(sendLeadEmailBtn));
  }

  const modalSendBtn = $("#btn-modal-send-email");
  if (modalSendBtn) {
    modalSendBtn.addEventListener("click", () => sendActiveLeadEmail(modalSendBtn));
  }

  $("#btn-close-email-modal")?.addEventListener("click", closeEmailPreviewModal);
  $("#btn-cancel-email-modal")?.addEventListener("click", closeEmailPreviewModal);
  $("#email-preview-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "email-preview-modal") closeEmailPreviewModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeEmailPreviewModal();
  });

  const vpSwitch = $("#email-preview-viewport");
  if (vpSwitch) {
    vpSwitch.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-vp]");
      if (!btn) return;
      const isMobile = btn.dataset.vp === "mobile";
      $("#email-preview-stage")?.classList.toggle("is-mobile", isMobile);
      $$("#email-preview-viewport .filter-chip").forEach((c) => {
        c.classList.toggle("is-active", c === btn);
      });
    });
  }

  // --- 24/7 Autonomous Outreach Autopilot ---
  const AP_TOP10_NICHES = [
    "dental", "medspa", "law_firm", "hotels_resorts", "real_estate",
    "roofing_hvac", "vet_clinic", "architecture_design", "car_dealerships", "accounting_tax",
  ];

  function renderApPickers(data) {
    const nichesEl = $("#ap-niches-picker");
    if (nichesEl && data.available_niches) {
      const selectedSet = new Set(state.apSelectedNiches);
      nichesEl.innerHTML = data.available_niches
        .map((n) => {
          const sel = selectedSet.has(n.id);
          return `<button type="button" class="ap-pick-chip ${sel ? "is-selected" : ""}" data-ap-niche="${escapeHtml(n.id)}">${escapeHtml(n.label)}</button>`;
        })
        .join("");
      const cnt = $("#ap-niche-count");
      if (cnt) cnt.textContent = String(state.apSelectedNiches.length);
    }

    const citiesEl = $("#ap-cities-picker");
    if (citiesEl) {
      const presetCities = (data.available_markets || []).map((m) => m.city);
      const merged = Array.from(new Set([...presetCities, ...state.apSelectedCities]));
      const selectedSet = new Set(state.apSelectedCities);
      citiesEl.innerHTML = merged
        .map((city) => {
          const sel = selectedSet.has(city);
          return `<button type="button" class="ap-pick-chip ${sel ? "is-selected" : ""}" data-ap-city="${escapeHtml(city)}">${escapeHtml(city)}</button>`;
        })
        .join("");
      const cCnt = $("#ap-city-count");
      if (cCnt) cCnt.textContent = String(state.apSelectedCities.length);
    }
  }

  function renderAutopilotUI(data, { syncForm = true } = {}) {
    state.autopilotData = data;
    const isActive = !!data.enabled;

    const navDot = $("#ap-nav-dot");
    if (navDot) navDot.classList.toggle("is-live", isActive);

    const hero = $("#ap-hero-card");
    if (hero) hero.classList.toggle("is-active", isActive);

    const badge = $("#ap-state-badge");
    if (badge) {
      badge.className = `badge ${isActive ? "badge-passed" : "badge-neutral"}`;
      badge.textContent = isActive ? "ACTIVE · 24/7" : "PAUSED";
    }

    const toggleBtn = $("#btn-ap-toggle");
    if (toggleBtn) {
      toggleBtn.textContent = isActive ? "Pause Autopilot" : "Activate Autopilot";
      toggleBtn.className = `btn ${isActive ? "btn-secondary" : "btn-primary"}`;
    }

    const statusLine = $("#ap-status-line");
    if (statusLine) statusLine.textContent = data.last_status_message || "";

    $("#ap-stat-sent-today").textContent = `${data.sent_today} / ${data.daily_email_limit}`;
    $("#ap-stat-remaining").textContent = `${data.daily_remaining} safe slots left today`;
    $("#ap-stat-queue").textContent = String(data.queued_ready_leads || 0);
    $("#ap-stat-followups").textContent = String((data.totals && data.totals.followups_sent) || 0);
    $("#ap-stat-followups-due").textContent = `${data.followup_due_count || 0} due right now`;
    $("#ap-stat-replies").textContent = String((data.totals && data.totals.replies_detected) || 0);

    const sp = data.sender_pool || {};
    const poolInfo = sp.active_count
      ? ` &middot; Rotation Pool: <strong>${sp.active_count} active inbox${sp.active_count > 1 ? "es" : ""} (${sp.total_daily_capacity}/day cap)</strong>`
      : "";
    const nextNote = $("#ap-next-target-note");
    if (nextNote) {
      if (!data.email_configured && data.mode === "full_auto") {
        nextNote.innerHTML = `<strong>Email sender not connected yet:</strong> Configure Gmail/SMTP, Brevo, or Resend in <em>White-Label &amp; Plans</em> before activating Full Autopilot.`;
      } else if (data.next_target) {
        nextNote.innerHTML = `<strong>Next rotation target:</strong> ${escapeHtml(data.next_target.city)} (${escapeHtml(data.next_target.local_time)} local) &middot; ${escapeHtml(data.next_target.niche_label)}${poolInfo}`;
      } else {
        nextNote.innerHTML = `<strong>Business-hour guard active:</strong> All selected markets are currently outside local working hours (sleeping).${poolInfo}`;
      }
    }

    const openBadge = $("#ap-open-markets-badge");
    if (openBadge) {
      openBadge.textContent = `${data.open_markets_count || 0} Open Now`;
      openBadge.className = `badge ${(data.open_markets_count || 0) > 0 ? "badge-passed" : "badge-warning"}`;
    }

    const radar = $("#ap-markets-radar");
    if (radar) {
      radar.innerHTML = (data.markets || [])
        .map((m) => {
          const isCapped = !!m.city_capped;
          const pillBadge = isCapped
            ? `<span class="badge badge-warning">CAPPED ${m.sent_today}/${m.city_cap}</span>`
            : m.is_open
              ? `<span class="badge badge-passed">OPEN · ${m.sent_today || 0}/${m.city_cap || 12}</span>`
              : `<span class="badge badge-neutral">${escapeHtml(String(m.status || "sleeping").toUpperCase())}</span>`;
          return `
            <div class="ap-market-pill ${m.is_open && !isCapped ? "is-open" : ""}">
              <div class="ap-market-top">
                <span class="ap-market-city">${escapeHtml(m.city)}</span>
                ${pillBadge}
              </div>
              <div class="ap-market-clock">${escapeHtml(m.local_day)} ${escapeHtml(m.local_time)} · ${escapeHtml(m.timezone.split("/").pop())}</div>
              <div class="ap-market-note">${escapeHtml(m.note)}</div>
            </div>
          `;
        })
        .join("");
    }

    if (syncForm) {
      state.apSelectedNiches = [...(data.target_niches || [])];
      state.apSelectedCities = [...(data.target_cities || [])];
      if ($("#ap-mode-select")) $("#ap-mode-select").value = data.mode || "full_auto";
      if ($("#ap-daily-limit")) $("#ap-daily-limit").value = data.daily_email_limit || 12;
      if ($("#ap-delay-min")) $("#ap-delay-min").value = data.min_delay_minutes || 6;
      if ($("#ap-max-score")) $("#ap-max-score").value = data.max_site_score || 78;
      if ($("#ap-start-hour")) $("#ap-start-hour").value = data.business_start_hour ?? 9;
      if ($("#ap-end-hour")) $("#ap-end-hour").value = data.business_end_hour ?? 17;
      if ($("#ap-followup-days")) $("#ap-followup-days").value = data.followup_after_days || 3;
      if ($("#ap-imap-host")) $("#ap-imap-host").value = data.imap_host || "imap.gmail.com";
      if ($("#ap-respect-hours")) $("#ap-respect-hours").checked = data.respect_business_hours !== false;
      if ($("#ap-allow-weekends")) $("#ap-allow-weekends").checked = !!data.allow_weekends;
      if ($("#ap-auto-followup")) $("#ap-auto-followup").checked = data.auto_followup_enabled !== false;
      if ($("#ap-attach-pdf")) $("#ap-attach-pdf").checked = data.attach_pdf !== false;
      if ($("#ap-imap-enabled")) $("#ap-imap-enabled").checked = data.imap_reply_check_enabled !== false;
      renderApPickers(data);
    }

    const tbody = $("#ap-events-tbody");
    if (tbody) {
      const evs = data.recent_events || [];
      if (!evs.length) {
        tbody.innerHTML = `<tr><td colspan="4" class="empty-state">No Autopilot activity yet. Click "Preview Next Action" or "Activate Autopilot" above.</td></tr>`;
      } else {
        const toneMap = {
          email_sent: "badge-passed",
          followup_sent: "badge-passed",
          reply_detected: "badge-passed",
          discovery: "badge-neutral",
          skipped: "badge-warning",
          error: "badge-critical",
          info: "badge-neutral",
        };
        tbody.innerHTML = evs
          .map((e) => {
            const cls = toneMap[e.event_type] || "badge-neutral";
            const ts = (e.created_at || "").slice(0, 16).replace("T", " ");
            const locPart = [e.city, e.niche].filter(Boolean).join(" · ") || "—";
            return `
              <tr>
                <td><span class="badge ${cls}">${escapeHtml(String(e.event_type).replace("_", " "))}</span></td>
                <td>
                  <strong>${escapeHtml(e.title)}</strong>
                  ${e.details ? `<div style="font-size:0.78rem; color:var(--ink-muted); margin-top:2px;">${escapeHtml(e.details)}</div>` : ""}
                </td>
                <td style="font-size:0.8rem; color:var(--ink-secondary);">${escapeHtml(locPart)}</td>
                <td class="mono" style="color:var(--ink-muted);">${escapeHtml(ts)}</td>
              </tr>
            `;
          })
          .join("");
      }
    }
  }

  async function loadAutopilotStatus({ syncForm = true } = {}) {
    try {
      const data = await api("/api/autopilot/status");
      renderAutopilotUI(data, { syncForm });
    } catch (err) {
      console.error("Failed loading autopilot status:", err);
    }
  }

  $("#btn-ap-toggle")?.addEventListener("click", async () => {
    const nextEnabled = !(state.autopilotData && state.autopilotData.enabled);
    const btn = $("#btn-ap-toggle");
    btn.disabled = true;
    try {
      const data = await api("/api/autopilot/toggle", {
        method: "POST",
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      renderAutopilotUI(data, { syncForm: false });
      showToast(nextEnabled ? "Autopilot ACTIVATED — running autonomously!" : "Autopilot paused.");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  async function triggerManualAutopilotCycle({ dryRun = false } = {}) {
    const btn = dryRun ? $("#btn-ap-dry-run") : $("#btn-ap-run-now");
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = dryRun ? "Simulating..." : "Running Smart Cycle...";
    try {
      const res = await api("/api/autopilot/run-now", {
        method: "POST",
        body: JSON.stringify({ dry_run: dryRun, ignore_business_hours: false }),
      });
      if (res.status) renderAutopilotUI(res.status, { syncForm: false });
      showToast((res.cycle && res.cycle.message) || "Autopilot cycle completed.");
      if (!dryRun) await refreshOverview();
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }

  $("#btn-ap-run-now")?.addEventListener("click", () => triggerManualAutopilotCycle({ dryRun: false }));
  $("#btn-ap-dry-run")?.addEventListener("click", () => triggerManualAutopilotCycle({ dryRun: true }));
  $("#btn-ap-refresh")?.addEventListener("click", () => loadAutopilotStatus({ syncForm: false }));

  $("#btn-ap-check-replies")?.addEventListener("click", async () => {
    const btn = $("#btn-ap-check-replies");
    btn.disabled = true;
    btn.textContent = "Checking Inbox...";
    try {
      const res = await api("/api/autopilot/check-replies", { method: "POST" });
      if (res.status) renderAutopilotUI(res.status, { syncForm: false });
      showToast((res.reply_check && res.reply_check.message) || "Inbox check complete.");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Check Gmail Replies";
    }
  });

  $("#btn-ap-clear-events")?.addEventListener("click", async () => {
    try {
      await api("/api/autopilot/events", { method: "DELETE" });
      await loadAutopilotStatus({ syncForm: false });
      showToast("Autopilot activity feed cleared.");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("#ap-niches-picker")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-ap-niche]");
    if (!btn) return;
    const id = btn.dataset.apNiche;
    if (state.apSelectedNiches.includes(id)) {
      if (state.apSelectedNiches.length > 1) {
        state.apSelectedNiches = state.apSelectedNiches.filter((x) => x !== id);
      }
    } else {
      state.apSelectedNiches.push(id);
    }
    if (state.autopilotData) renderApPickers(state.autopilotData);
  });

  $("#btn-ap-niches-top10")?.addEventListener("click", () => {
    state.apSelectedNiches = [...AP_TOP10_NICHES];
    if (state.autopilotData) renderApPickers(state.autopilotData);
  });

  $("#btn-ap-niches-all")?.addEventListener("click", () => {
    if (state.autopilotData && state.autopilotData.available_niches) {
      state.apSelectedNiches = state.autopilotData.available_niches.map((n) => n.id);
      renderApPickers(state.autopilotData);
    }
  });

  $("#ap-cities-picker")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-ap-city]");
    if (!btn) return;
    const city = btn.dataset.apCity;
    if (state.apSelectedCities.includes(city)) {
      if (state.apSelectedCities.length > 1) {
        state.apSelectedCities = state.apSelectedCities.filter((x) => x !== city);
      }
    } else {
      state.apSelectedCities.push(city);
    }
    if (state.autopilotData) renderApPickers(state.autopilotData);
  });

  $("#btn-ap-add-city")?.addEventListener("click", () => {
    const inp = $("#ap-add-city-input");
    const val = (inp?.value || "").trim();
    if (!val) return;
    if (!state.apSelectedCities.includes(val)) {
      state.apSelectedCities.push(val);
    }
    inp.value = "";
    if (state.autopilotData) renderApPickers(state.autopilotData);
  });

  $("#autopilot-config-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#btn-save-ap-config");
    btn.disabled = true;
    btn.textContent = "Saving...";
    try {
      const data = await api("/api/autopilot/config", {
        method: "PUT",
        body: JSON.stringify({
          mode: $("#ap-mode-select").value,
          daily_email_limit: Number($("#ap-daily-limit").value || 12),
          min_delay_minutes: Number($("#ap-delay-min").value || 6),
          max_site_score: Number($("#ap-max-score").value || 78),
          business_start_hour: Number($("#ap-start-hour").value || 9),
          business_end_hour: Number($("#ap-end-hour").value || 17),
          followup_after_days: Number($("#ap-followup-days").value || 3),
          imap_host: $("#ap-imap-host").value.trim() || "imap.gmail.com",
          respect_business_hours: $("#ap-respect-hours").checked,
          allow_weekends: $("#ap-allow-weekends").checked,
          auto_followup_enabled: $("#ap-auto-followup").checked,
          attach_pdf: $("#ap-attach-pdf").checked,
          imap_reply_check_enabled: $("#ap-imap-enabled").checked,
          target_niches: state.apSelectedNiches,
          target_cities: state.apSelectedCities,
        }),
      });
      renderAutopilotUI(data, { syncForm: true });
      showToast("Autopilot rules, industries, and global markets saved!");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save Autopilot Rules";
    }
  });

  // Live refresh while user is viewing Autopilot tab
  setInterval(() => {
    const apPanel = $("#view-autopilot");
    if (apPanel && apPanel.classList.contains("is-active")) {
      loadAutopilotStatus({ syncForm: false });
    }
  }, 20000);

  // --- Retainer Watchlist ---
  async function loadMonitors() {
    try {
      const items = await api("/api/monitors");
      const tbody = $("#monitors-tbody");
      if (!items.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No websites monitored yet. Add a client site above.</td></tr>`;
        return;
      }
      tbody.innerHTML = items
        .map((m) => {
          const t = scoreTone(m.last_score);
          const deltaLabel = m.score_delta > 0 ? `+${m.score_delta}` : `${m.score_delta}`;
          return `
            <tr>
              <td><strong>${escapeHtml(m.label)}</strong><div class="mono" style="color:var(--ink-muted)">${escapeHtml(m.url)}</div></td>
              <td><span class="badge badge-neutral">${escapeHtml(m.client_type)}</span></td>
              <td>${m.client_type === "client" ? formatUsd(m.monthly_retainer_usd) + "/mo" : "—"}</td>
              <td><strong class="${t.text}">${m.last_score}/100</strong></td>
              <td class="mono">${deltaLabel}</td>
              <td>${escapeHtml(m.alert_message || "Healthy")}</td>
              <td>
                <button type="button" class="btn btn-ghost" data-check-monitor="${m.id}">Re-check</button>
                <button type="button" class="btn btn-ghost" data-delete-monitor="${m.id}">×</button>
              </td>
            </tr>
          `;
        })
        .join("");
    } catch (err) {
      showToast(err.message);
    }
  }

  $("#add-monitor-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#btn-add-monitor");
    btn.disabled = true;
    btn.textContent = "Adding & Checking...";
    try {
      await api("/api/monitors", {
        method: "POST",
        body: JSON.stringify({
          label: $("#monitor-label-input").value.trim(),
          url: $("#monitor-url-input").value.trim(),
          client_type: $("#monitor-type-select").value,
          monthly_retainer_usd: Number($("#monitor-mrr-input").value || 0),
        }),
      });
      $("#monitor-label-input").value = "";
      $("#monitor-url-input").value = "";
      await Promise.all([loadMonitors(), refreshOverview()]);
      showToast("Website added to Watchlist with baseline audit.");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Add to Watchlist & Run Baseline Audit";
    }
  });

  $("#monitors-tbody").addEventListener("click", async (e) => {
    const checkBtn = e.target.closest("[data-check-monitor]");
    if (checkBtn) {
      checkBtn.disabled = true;
      try {
        await api(`/api/monitors/${checkBtn.dataset.checkMonitor}/check`, { method: "POST" });
        await Promise.all([loadMonitors(), refreshOverview()]);
        showToast("Watchlist check completed.");
      } catch (err) {
        showToast(err.message);
      } finally {
        checkBtn.disabled = false;
      }
      return;
    }
    const delBtn = e.target.closest("[data-delete-monitor]");
    if (delBtn) {
      try {
        await api(`/api/monitors/${delBtn.dataset.deleteMonitor}`, { method: "DELETE" });
        await Promise.all([loadMonitors(), refreshOverview()]);
        showToast("Removed from Watchlist.");
      } catch (err) {
        showToast(err.message);
      }
    }
  });

  // --- White-Label Branding & Plans ---
  async function loadBranding() {
    try {
      const b = await api("/api/billing/branding");
      $("#brand-agency-name").value = b.agency_name || "";
      $("#brand-agency-tagline").value = b.agency_tagline || "";
      $("#brand-agency-email").value = b.agency_email || "";
      $("#brand-agency-website").value = b.agency_website || "";
      $("#brand-accent-color").value = b.accent_color || "#0F766E";
      $("#brand-offer-price").value = b.default_offer_price_usd || 1200;
      $("#billing-provider-select").value = b.billing_provider || "mock";
    } catch (err) {
      console.error(err);
    }
  }

  $("#branding-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/billing/branding", {
        method: "PUT",
        body: JSON.stringify({
          agency_name: $("#brand-agency-name").value.trim(),
          agency_tagline: $("#brand-agency-tagline").value.trim(),
          agency_email: $("#brand-agency-email").value.trim(),
          agency_website: $("#brand-agency-website").value.trim(),
          accent_color: $("#brand-accent-color").value.trim(),
          default_offer_price_usd: Number($("#brand-offer-price").value || 1200),
        }),
      });
      await refreshOverview();
      showToast("White-label branding updated across PDFs and outreach emails.");
    } catch (err) {
      showToast(err.message);
    }
  });

  // --- Outbound Email Delivery Settings (SMTP / Gmail / Resend) ---
  function toggleEmailProviderFields(provider) {
    const isResend = provider === "resend";
    $$(".email-smtp-only").forEach((el) => {
      el.style.display = isResend ? "none" : "";
    });
    $$(".email-resend-only").forEach((el) => {
      el.style.display = isResend ? "" : "none";
    });
  }

  function applyEmailSettingsToUI(cfg) {
    state.emailSettings = cfg;
    updateSenderStatusChip(cfg);

    const badge = $("#email-settings-badge");
    if (badge) {
      if (cfg.pool_active_count && cfg.pool_active_count > 0) {
        badge.className = "badge badge-passed";
        badge.textContent = `${cfg.pool_active_count} Active Inbox${cfg.pool_active_count > 1 ? "es" : ""} · ${cfg.pool_daily_capacity}/day`;
      } else if (cfg.configured) {
        badge.className = "badge badge-passed";
        badge.textContent = `Connected · ${String(cfg.provider || "smtp").toUpperCase()}`;
      } else {
        badge.className = "badge badge-warning";
        badge.textContent = "Not Configured";
      }
    }

    const provSel = $("#email-provider-select");
    if (provSel) {
      provSel.value = cfg.provider || "smtp";
      toggleEmailProviderFields(provSel.value);
    }
    if ($("#email-from-name")) $("#email-from-name").value = cfg.from_name || "";
    if ($("#email-from-email")) $("#email-from-email").value = cfg.from_email || "";
    if ($("#email-reply-to")) $("#email-reply-to").value = cfg.reply_to_email || "";
    if ($("#email-smtp-host")) $("#email-smtp-host").value = cfg.smtp_host || "";
    if ($("#email-smtp-port")) $("#email-smtp-port").value = cfg.smtp_port || 587;
    if ($("#email-smtp-username")) $("#email-smtp-username").value = cfg.smtp_username || "";
    if ($("#email-smtp-tls")) $("#email-smtp-tls").checked = cfg.smtp_use_tls !== false;
    if ($("#email-attach-pdf-default")) $("#email-attach-pdf-default").checked = cfg.attach_pdf_default !== false;

    const passInp = $("#email-smtp-password");
    if (passInp) {
      passInp.value = "";
      passInp.placeholder = cfg.has_smtp_password
        ? "•••••••••••• (saved — leave blank to keep)"
        : "Enter password or 16-char Gmail App Password";
    }
    const keyInp = $("#email-resend-key");
    if (keyInp) {
      keyInp.value = "";
      keyInp.placeholder = cfg.has_resend_api_key
        ? "re_•••••••••• (saved — leave blank to keep)"
        : "re_xxxxxxxxxxxxxxxxxxxxxxxxx";
    }
  }

  async function loadEmailSettings() {
    try {
      const cfg = await api("/api/email/settings");
      applyEmailSettingsToUI(cfg);
    } catch (err) {
      console.error("Failed loading email settings:", err);
    }
  }

  // --- Multi-Sender Inbox Rotation Pool Controller ---
  function togglePoolProviderFields(provider) {
    const isApi = provider === "brevo" || provider === "resend";
    $$(".pool-smtp-only").forEach((el) => {
      el.style.display = isApi ? "none" : "";
    });
    $$(".pool-api-only").forEach((el) => {
      el.style.display = isApi ? "" : "none";
    });
    const keyLbl = $("#pool-api-key-label");
    const keyInp = $("#pool-sender-api-key");
    if (keyLbl && keyInp) {
      if (provider === "brevo") {
        keyLbl.textContent = "Brevo Transactional API Key (xkeysib-...)";
        keyInp.placeholder = "xkeysib-xxxxxxxxxxxxxxxxxxxxxxxxxxxx";
      } else {
        keyLbl.textContent = "Resend API Key (re_...)";
        keyInp.placeholder = "re_xxxxxxxxxxxxxxxxxxxxxxxxx";
      }
    }
  }

  function renderSenderPool(pool) {
    state.senderPool = pool;
    const summary = $("#sender-pool-summary-bar");
    if (summary) {
      if (pool.active_count > 0) {
        summary.innerHTML =
          `<strong>Active Rotation Pool:</strong> ${pool.active_count} active inbox${pool.active_count > 1 ? "es" : ""} &middot; ` +
          `<strong>Combined Safe Daily Capacity:</strong> ${pool.total_daily_capacity} emails/day ` +
          `(${pool.total_remaining_today} remaining today) &middot; ` +
          `<strong>Unified Reply-To:</strong> <code>${escapeHtml(pool.unified_reply_to || "sender default")}</code>`;
      } else {
        summary.innerHTML = `<strong>No active senders yet:</strong> Add 1 or more Gmail App Passwords (or Brevo/Resend API) below to unlock Multi-Sender Rotation.`;
      }
    }

    const badge = $("#email-settings-badge");
    if (badge && pool.active_count > 0) {
      badge.className = "badge badge-passed";
      badge.textContent = `${pool.active_count} Active Inbox${pool.active_count > 1 ? "es" : ""} · ${pool.total_daily_capacity}/day`;
    }

    // Keep Reply-To matching Sender Email by default (prevents Gmail cross-address spam flags)
    const lblInp = $("#pool-sender-label");
    if (lblInp && !lblInp.value) {
      lblInp.placeholder = `e.g. Gmail #${(pool.total_senders || 0) + 1} — Outreach`;
    }

    const tbody = $("#sender-pool-tbody");
    if (!tbody) return;
    const list = pool.senders || [];
    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No sender accounts added yet. Add your first Gmail or Brevo account below.</td></tr>`;
      return;
    }

    tbody.innerHTML = list
      .map((s) => {
        const statusBadge = !s.configured
          ? '<span class="badge badge-warning">Incomplete</span>'
          : s.is_active
            ? '<span class="badge badge-passed">ACTIVE</span>'
            : '<span class="badge badge-neutral">PAUSED</span>';
        const errHtml = s.last_error
          ? `<div style="font-size:0.72rem; color:var(--status-crit); margin-top:3px; max-width:220px;">${escapeHtml(s.last_error)}</div>`
          : "";
        return `
          <tr>
            <td>
              <strong>${escapeHtml(s.label)}</strong>
              <div class="mono" style="color:var(--ink-muted); font-size:0.77rem;">${escapeHtml(s.from_email)}</div>
            </td>
            <td><span class="badge badge-neutral">${escapeHtml(String(s.provider || "smtp").toUpperCase())}</span></td>
            <td class="mono" style="font-size:0.77rem; color:var(--ink-secondary);">${escapeHtml(s.reply_to_email || s.from_email)}</td>
            <td>
              <strong>${s.sent_today} / ${s.daily_limit}</strong>
              <div style="font-size:0.72rem; color:var(--ink-muted);">${s.remaining_today} left</div>
            </td>
            <td>${statusBadge}${errHtml}</td>
            <td>
              <div class="table-actions">
                <button type="button" class="btn btn-ghost" data-pool-test="${s.id}" data-pool-reply="${escapeHtml(s.reply_to_email || s.from_email)}">Test</button>
                <button type="button" class="btn btn-ghost" data-pool-toggle="${s.id}" data-pool-active="${s.is_active ? "1" : "0"}">${s.is_active ? "Pause" : "Resume"}</button>
                <button type="button" class="btn btn-ghost btn-danger-ghost" data-pool-delete="${s.id}" title="Remove sender">&times;</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  async function loadSenderPool() {
    try {
      const pool = await api("/api/email/senders");
      renderSenderPool(pool);
    } catch (err) {
      console.error("Failed loading sender pool:", err);
    }
  }

  $("#pool-sender-provider")?.addEventListener("change", (e) => {
    togglePoolProviderFields(e.target.value);
  });

  const POOL_PRESETS = {
    gmail: { provider: "smtp", host: "smtp.gmail.com", port: 465, limit: 12, note: "Gmail SSL 465 loaded (safe default: 12/day). Paste your Gmail & 16-char App Password." },
    brevo: { provider: "brevo", host: "", port: 465, limit: 50, note: "Brevo HTTP API loaded (300/day free, works over HTTPS 443!). Paste your Brevo API Key." },
    resend: { provider: "resend", host: "", port: 465, limit: 40, note: "Resend HTTP API loaded (100/day free, works over HTTPS 443!). Paste your Resend API Key." },
    zoho: { provider: "smtp", host: "smtp.zoho.com", port: 465, limit: 25, note: "Zoho Mail SSL 465 preset loaded (25/day)." },
    outlook: { provider: "smtp", host: "smtp.office365.com", port: 587, limit: 20, note: "Outlook / Office 365 preset loaded." },
  };

  $$("#pool-preset-chips [data-pool-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = POOL_PRESETS[btn.dataset.poolPreset];
      if (!p) return;
      $("#pool-sender-provider").value = p.provider;
      togglePoolProviderFields(p.provider);
      if (p.provider === "smtp") {
        $("#pool-sender-smtp-host").value = p.host;
        $("#pool-sender-smtp-port").value = p.port;
      }
      $("#pool-sender-daily-limit").value = p.limit;
      showToast(p.note);
    });
  });

  $("#add-sender-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#btn-add-pool-sender");
    btn.disabled = true;
    btn.textContent = "Adding Sender...";
    try {
      const fromEmail = $("#pool-sender-from-email").value.trim();
      const provider = $("#pool-sender-provider").value;
      const res = await api("/api/email/senders", {
        method: "POST",
        body: JSON.stringify({
          label: $("#pool-sender-label").value.trim(),
          provider,
          from_email: fromEmail,
          from_name: $("#pool-sender-from-name").value.trim(),
          reply_to_email: $("#pool-sender-reply-to").value.trim(),
          daily_limit: Number($("#pool-sender-daily-limit").value || 12),
          smtp_host: $("#pool-sender-smtp-host").value.trim() || "smtp.gmail.com",
          smtp_port: Number($("#pool-sender-smtp-port").value || 465),
          smtp_username: fromEmail,
          smtp_password: $("#pool-sender-smtp-pass").value.trim(),
          smtp_use_tls: true,
          api_key: $("#pool-sender-api-key").value.trim(),
          is_active: true,
        }),
      });
      $("#pool-sender-label").value = "";
      $("#pool-sender-from-email").value = "";
      $("#pool-sender-smtp-pass").value = "";
      $("#pool-sender-api-key").value = "";
      if (res.pool) renderSenderPool(res.pool);
      await Promise.all([loadEmailSettings(), loadAutopilotStatus({ syncForm: true })]);
      showToast(`Sender added! Combined capacity is now ${res.pool.total_daily_capacity} emails/day.`);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "+ Add Sender to Rotation Pool";
    }
  });

  $("#sender-pool-tbody")?.addEventListener("click", async (e) => {
    const testBtn = e.target.closest("[data-pool-test]");
    if (testBtn) {
      const sid = testBtn.dataset.poolTest;
      const target = ($("#email-test-to")?.value || "").trim() || testBtn.dataset.poolReply || "";
      if (!target) {
        showToast("Enter a recipient email in 'Verify Inbox Delivery' below first.");
        return;
      }
      testBtn.disabled = true;
      testBtn.textContent = "Testing...";
      try {
        const res = await api(`/api/email/senders/${sid}/test`, {
          method: "POST",
          body: JSON.stringify({ to_email: target }),
        });
        showToast(res.message || "Test email sent!");
        await Promise.all([loadSenderPool(), loadEmailLogs()]);
      } catch (err) {
        showToast(err.message);
        await Promise.all([loadSenderPool(), loadEmailLogs()]);
      } finally {
        testBtn.disabled = false;
        testBtn.textContent = "Test";
      }
      return;
    }

    const togBtn = e.target.closest("[data-pool-toggle]");
    if (togBtn) {
      const sid = togBtn.dataset.poolToggle;
      const nextActive = togBtn.dataset.poolActive !== "1";
      try {
        const pool = await api(`/api/email/senders/${sid}`, {
          method: "PATCH",
          body: JSON.stringify({ is_active: nextActive }),
        });
        renderSenderPool(pool);
        await Promise.all([loadEmailSettings(), loadAutopilotStatus({ syncForm: false })]);
        showToast(nextActive ? "Sender resumed in rotation pool." : "Sender paused.");
      } catch (err) {
        showToast(err.message);
      }
      return;
    }

    const delBtn = e.target.closest("[data-pool-delete]");
    if (delBtn) {
      const sid = delBtn.dataset.poolDelete;
      try {
        const pool = await api(`/api/email/senders/${sid}`, { method: "DELETE" });
        renderSenderPool(pool);
        await Promise.all([loadEmailSettings(), loadAutopilotStatus({ syncForm: false })]);
        showToast("Sender removed from rotation pool.");
      } catch (err) {
        showToast(err.message);
      }
    }
  });

  async function loadEmailLogs() {
    const tbody = $("#email-logs-tbody");
    if (!tbody) return;
    try {
      const logs = await api("/api/email/logs?limit=25");
      if (!logs.length) {
        tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No emails dispatched yet.</td></tr>`;
        return;
      }
      tbody.innerHTML = logs
        .map((log) => {
          const isSent = log.status === "sent";
          const cls = isSent ? "badge-passed" : "badge-critical";
          const dateStr = (log.sent_at || "").slice(0, 16).replace("T", " ");
          const errHint = !isSent && log.error_message
            ? `<div style="font-size:0.72rem; color:var(--status-crit); max-width:240px; white-space:normal; margin-top:3px;">${escapeHtml(log.error_message)}</div>`
            : "";
          return `
            <tr>
              <td class="mono">${escapeHtml(log.to_email)}</td>
              <td><strong>${escapeHtml(log.company_name || "—")}</strong></td>
              <td style="max-width:240px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml(log.subject)}">${escapeHtml(log.subject)}</td>
              <td>${log.attached_pdf ? '<span class="badge badge-neutral">PDF</span>' : "—"}</td>
              <td><span class="badge badge-neutral">${escapeHtml(String(log.provider || "smtp").toUpperCase())}</span></td>
              <td><span class="badge ${cls}" title="${escapeHtml(log.error_message || "")}">${escapeHtml(log.status)}</span>${errHint}</td>
              <td class="mono" style="color:var(--ink-muted);">${escapeHtml(dateStr)}</td>
            </tr>
          `;
        })
        .join("");
    } catch (err) {
      console.error("Failed loading email logs:", err);
    }
  }

  $("#email-provider-select")?.addEventListener("change", (e) => {
    toggleEmailProviderFields(e.target.value);
  });

  const MAIL_PRESETS = {
    gmail: { provider: "smtp", host: "smtp.gmail.com", port: 465, tls: true, note: "Gmail SSL preset loaded (port 465). Use your Gmail address and 16-character App Password." },
    zoho: { provider: "smtp", host: "smtp.zoho.com", port: 465, tls: true, note: "Zoho Mail SSL preset loaded (port 465)." },
    brevo: { provider: "smtp", host: "smtp-relay.brevo.com", port: 587, tls: true, note: "Brevo SMTP relay preset loaded." },
    outlook: { provider: "smtp", host: "smtp.office365.com", port: 587, tls: true, note: "Outlook / Microsoft 365 preset loaded." },
    resend: { provider: "resend", host: "", port: 587, tls: true, note: "Resend HTTP API selected. Paste your Resend API key and verified From Email." },
  };

  $$("#email-preset-chips [data-mail-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = MAIL_PRESETS[btn.dataset.mailPreset];
      if (!p) return;
      $("#email-provider-select").value = p.provider;
      toggleEmailProviderFields(p.provider);
      if (p.provider === "smtp") {
        $("#email-smtp-host").value = p.host;
        $("#email-smtp-port").value = p.port;
        $("#email-smtp-tls").checked = p.tls;
      }
      showToast(p.note);
    });
  });

  $("#email-settings-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#btn-save-email-settings");
    btn.disabled = true;
    btn.textContent = "Saving...";
    try {
      const payload = {
        provider: $("#email-provider-select").value,
        from_name: $("#email-from-name").value.trim(),
        from_email: $("#email-from-email").value.trim(),
        reply_to_email: $("#email-reply-to").value.trim(),
        smtp_host: $("#email-smtp-host").value.trim(),
        smtp_port: Number($("#email-smtp-port").value || 587),
        smtp_username: $("#email-smtp-username").value.trim(),
        smtp_password: $("#email-smtp-password").value || null,
        smtp_use_tls: $("#email-smtp-tls").checked,
        resend_api_key: $("#email-resend-key").value || null,
        attach_pdf_default: $("#email-attach-pdf-default").checked,
      };
      const saved = await api("/api/email/settings", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      applyEmailSettingsToUI(saved);
      showToast(
        saved.configured
          ? `Email delivery saved and ready via ${String(saved.provider).toUpperCase()}!`
          : `Settings saved. Still missing: ${(saved.missing_fields || []).join(", ")}.`
      );
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Save Email Settings";
    }
  });

  $("#email-test-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#btn-send-test-email");
    const to = $("#email-test-to").value.trim();
    if (!to) return;
    btn.disabled = true;
    btn.textContent = "Sending Test...";
    try {
      const res = await api("/api/email/test", {
        method: "POST",
        body: JSON.stringify({ to_email: to }),
      });
      showToast(res.message || `Test email sent to ${to}!`);
      await loadEmailLogs();
    } catch (err) {
      showToast(err.message);
      await loadEmailLogs();
    } finally {
      btn.disabled = false;
      btn.textContent = "Send Test Email";
    }
  });

  async function loadPlans() {
    try {
      const data = await api("/api/billing/plans");
      state.plansData = data;
      $("#billing-provider-select").value = data.active_provider || "mock";

      $("#plans-grid").innerHTML = data.plans
        .map((p) => {
          const current = p.id === data.active_plan_id;
          return `
            <article class="plan-card ${current ? "is-current" : ""}">
              <div style="display:flex; justify-content:space-between; align-items:center;">
                <strong>${escapeHtml(p.name)}</strong>
                ${current ? '<span class="badge badge-passed">Active</span>' : ""}
              </div>
              <div class="plan-price">$${p.price_monthly_usd}<span>/month</span></div>
              <p class="section-sub" style="margin:0;">${escapeHtml(p.tagline)}</p>
              <ul class="plan-features">
                ${p.features.map((f) => `<li>${escapeHtml(f)}</li>`).join("")}
              </ul>
              <button
                type="button"
                class="btn ${current ? "btn-secondary" : "btn-primary"}"
                data-select-plan="${p.id}"
                ${current ? "disabled" : ""}
              >
                ${current ? "Current Plan" : p.price_monthly_usd === 0 ? "Switch to Free" : "Activate / Checkout"}
              </button>
            </article>
          `;
        })
        .join("");
    } catch (err) {
      console.error(err);
    }
  }

  $("#plans-grid").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-select-plan]");
    if (!btn) return;
    const planId = btn.dataset.selectPlan;
    const provider = $("#billing-provider-select").value;

    try {
      if (planId === "free") {
        await api("/api/billing/switch-plan", {
          method: "POST",
          body: JSON.stringify({ plan_id: "free", billing_provider: provider }),
        });
        showToast("Switched to Starter Free tier.");
      } else {
        const res = await api("/api/billing/checkout", {
          method: "POST",
          body: JSON.stringify({ plan_id: planId, provider }),
        });
        showToast(res.message);
        if (res.status === "ready" && res.checkout_url && res.checkout_url.startsWith("http")) {
          window.open(res.checkout_url, "_blank", "noopener");
        }
      }
      await Promise.all([loadPlans(), refreshOverview(), loadBillingStatus(), loadBillingTransactions()]);
    } catch (err) {
      showToast(err.message);
    }
  });

  async function loadBillingStatus() {
    const grid = $("#gateway-readiness-grid");
    if (!grid) return;
    try {
      const data = await api("/api/billing/status");
      grid.innerHTML = (data.providers || [])
        .map((gw) => {
          const badgeCls = gw.configured ? "badge-passed" : "badge-warning";
          const badgeLabel = gw.configured ? "Live Ready" : "Needs .env Keys";
          const missingText = gw.missing_env && gw.missing_env.length
            ? `<div style="font-size:0.74rem; color:var(--ink-muted);">Missing: <code>${escapeHtml(gw.missing_env.join(", "))}</code></div>`
            : `<div style="font-size:0.74rem; color:var(--status-pass);">All required credentials detected.</div>`;
          const webhookHtml = gw.webhook_url
            ? `<div class="gateway-webhook">Webhook: ${escapeHtml(gw.webhook_url)}</div>`
            : "";
          return `
            <div class="gateway-card">
              <div class="gateway-card-head">
                <strong>${escapeHtml(gw.label)}</strong>
                <span class="badge ${badgeCls}">${badgeLabel}</span>
              </div>
              ${missingText}
              ${webhookHtml}
            </div>
          `;
        })
        .join("");
    } catch (err) {
      console.error("Failed loading gateway status:", err);
    }
  }

  async function loadBillingTransactions() {
    const tbody = $("#billing-transactions-tbody");
    if (!tbody) return;
    try {
      const txns = await api("/api/billing/transactions");
      if (!txns.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No transactions recorded yet.</td></tr>`;
        return;
      }
      tbody.innerHTML = txns
        .map((t) => {
          const cls = t.status === "paid" || t.status === "sandbox_activated"
            ? "badge-passed"
            : t.status === "failed"
              ? "badge-critical"
              : "badge-warning";
          const dateStr = (t.created_at || "").slice(0, 16).replace("T", " ");
          return `
            <tr>
              <td><strong>${escapeHtml(t.provider)}</strong></td>
              <td>${escapeHtml(t.plan_id)}</td>
              <td class="mono">${escapeHtml(t.customer_email || "—")}</td>
              <td><strong>${formatUsd(t.amount_usd)}</strong> ${escapeHtml(t.currency || "USD")}</td>
              <td><span class="badge ${cls}">${escapeHtml(t.status)}</span></td>
              <td class="mono" style="color:var(--ink-muted);">${escapeHtml(dateStr)}</td>
            </tr>
          `;
        })
        .join("");
    } catch (err) {
      console.error("Failed loading billing transactions:", err);
    }
  }

  // --- Initial Boot ---
  const widgetCodeEl = $("#widget-embed-code");
  if (widgetCodeEl) {
    const widgetUrl = `${window.location.origin}/widget`;
    widgetCodeEl.value = `<iframe src="${widgetUrl}" width="100%" height="560" style="border:0;border-radius:16px;overflow:hidden;" loading="lazy" title="Free Website Audit"></iframe>`;
  }
  const copyWidgetBtn = $("#btn-copy-widget-embed");
  if (copyWidgetBtn && widgetCodeEl) {
    copyWidgetBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(widgetCodeEl.value);
        showToast("Embeddable Lead-Capture Widget code copied!");
      } catch {
        showToast("Select and copy the iframe embed snippet directly.");
      }
    });
  }

  const validViews = new Set(["audit", "prospects", "batch", "crm", "autopilot", "watchlist", "settings"]);
  const initialHash = window.location.hash.replace(/^#/, "").trim();
  if (validViews.has(initialHash)) {
    switchView(initialHash);
  }
  Promise.all([refreshOverview(), loadRecentAudits(), loadAutopilotStatus({ syncForm: false })]);
})();
