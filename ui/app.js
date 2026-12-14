const STATUS_OPTIONS = ["Not applied", "Applied", "Interviewing", "Rejected", "Offer"];

const state = {
  view: "best_fit",
  company: null,
  search: "",
  data: null,
};

const els = {
  pageTitle: document.getElementById("page-title"),
  lastPoll: document.getElementById("last-poll"),
  content: document.getElementById("content"),
  banner: document.getElementById("status-banner"),
  companiesNav: document.getElementById("companies-nav"),
  searchInput: document.getElementById("search-input"),
  refreshBtn: document.getElementById("refresh-btn"),
  countBestFit: document.getElementById("count-best-fit"),
  countAllRoles: document.getElementById("count-all-roles"),
  countHackathons: document.getElementById("count-hackathons"),
};

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showBanner(msg) {
  if (!msg) {
    els.banner.classList.add("hidden");
    els.banner.textContent = "";
    return;
  }
  els.banner.textContent = msg;
  els.banner.classList.remove("hidden");
}

function scorePill(score) {
  if (score === null || score === undefined || score === "") {
    return `<span class="pill">—</span>`;
  }
  const n = Math.max(0, Math.min(100, Number(score)));
  const cls = n >= 75 ? "score-olive" : n >= 70 ? "score-blue" : "";
  const r = 7;
  const circ = 2 * Math.PI * r;
  const offset = circ * (1 - n / 100);
  return `
    <span class="score-badge ${cls}">
      <svg class="score-ring" viewBox="0 0 18 18" aria-hidden="true">
        <circle class="score-ring-bg" cx="9" cy="9" r="${r}"></circle>
        <circle class="score-ring-fg" cx="9" cy="9" r="${r}"
          stroke-dasharray="${circ.toFixed(1)}"
          stroke-dashoffset="${offset.toFixed(1)}"></circle>
      </svg>
      <span>${n}</span>
    </span>
  `;
}

function eligiblePill(eligible, reason) {
  const tip = reason ? ` title="${esc(reason)}"` : "";
  if (eligible === true) return `<span class="pill pill-olive"${tip}>Eligible</span>`;
  if (eligible === false) return `<span class="pill pill-maroon"${tip}>No</span>`;
  return `<span class="pill"${tip}>Pending</span>`;
}

function statusDropdown(jobId, current) {
  const opts = STATUS_OPTIONS.map((opt) => {
    const sel = opt.toLowerCase() === (current || "Not applied").toLowerCase() ? " selected" : "";
    return `<option value="${esc(opt)}"${sel}>${esc(opt)}</option>`;
  }).join("");
  return `<select class="status-select" data-job-id="${esc(jobId)}">${opts}</select>`;
}

function filterItems(items) {
  const q = state.search.trim().toLowerCase();
  if (!q) return items;
  return items.filter((item) =>
    `${item.company || ""} ${item.title || ""} ${item.location || ""} ${item.platform || ""}`
      .toLowerCase()
      .includes(q)
  );
}

function renderJobsTable(rows, showCompany) {
  const filtered = filterItems(rows);
  if (!filtered.length) {
    return `<div class="empty-state">No postings match this view.</div>`;
  }

  const body = filtered.map((r, idx) => `
    <tr style="animation-delay:${Math.min(idx * 18, 220)}ms">
      <td>${scorePill(r.score)}</td>
      ${showCompany ? `<td>${esc(r.company)}</td>` : ""}
      <td>
        <div class="role-title">${esc(r.title)}</div>
        ${r.fit_summary ? `<div class="role-sub">${esc(r.fit_summary)}</div>` : ""}
      </td>
      <td>${esc(r.location || "—")}</td>
      <td>${eligiblePill(r.eligible, r.eligibility_reason)}</td>
      <td>${statusDropdown(r.id, r.status)}</td>
      <td><button class="btn btn-primary apply-btn" data-url="${esc(r.apply_url)}">Apply</button></td>
    </tr>
  `).join("");

  return `
    <div class="panel table-wrap">
      <table>
        <thead>
          <tr>
            <th>Score</th>
            ${showCompany ? "<th>Company</th>" : ""}
            <th>Role</th>
            <th>Location</th>
            <th>Eligible</th>
            <th>Status</th>
            <th></th>
          </tr>
        </thead>
        <tbody>${body}</tbody>
      </table>
    </div>
  `;
}

function renderHackathons(items) {
  const filtered = filterItems(items);
  if (!filtered.length) {
    return `<div class="empty-state">No active hackathons right now.</div>`;
  }
  return `
    <div class="cards-grid">
      ${filtered.map((h, idx) => `
        <article class="card" style="animation-delay:${Math.min(idx * 22, 220)}ms">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <span class="pill pill-blue">${esc(h.platform)}</span>
            <span class="card-meta">${esc(h.mode)}</span>
          </div>
          <h2 class="card-title">${esc(h.title)}</h2>
          <div class="card-meta">${esc(h.date_text || "Dates not listed")}</div>
          <div class="card-footer">
            <span class="card-meta">${h.prize ? esc(h.prize) : ""}</span>
            <button class="btn btn-primary apply-btn" data-url="${esc(h.url)}">Open</button>
          </div>
        </article>
      `).join("")}
    </div>
  `;
}

function renderSettings(cfg) {
  const rows = [
    ["Match threshold", cfg.match_threshold],
    ["Poll interval", `${cfg.poll_interval_hours} hours`],
    ["Max matches per cycle", cfg.max_matches_per_cycle],
    ["Score workers", cfg.score_workers],
    ["Nexus min score", cfg.nexus_min_score],
    ["Include US roles", cfg.include_us_roles ? "Yes" : "No (India only)"],
    ["Resume path", cfg.resume_path || "Not set"],
    ["Data folder", cfg.data_dir],
  ];
  return `
    <div class="panel settings-list">
      ${rows.map(([k, v]) => `
        <div class="settings-row">
          <div class="settings-key">${esc(k)}</div>
          <div class="settings-val">${esc(v)}</div>
        </div>
      `).join("")}
    </div>
  `;
}

function renderSidebar() {
  if (!state.data) return;
  const { counts } = state.data;
  els.countBestFit.textContent = counts.best_fit;
  els.countAllRoles.textContent = counts.all_roles;
  els.countHackathons.textContent = counts.hackathons;

  const companiesHtml = Object.entries(counts.companies || {}).map(([name, cnt]) => {
    const active = state.view === "company" && state.company === name ? " active" : "";
    return `
      <button class="nav-item${active}" data-view="company" data-company="${esc(name)}">
        <span>${esc(name)}</span>
        <span class="pill">${cnt}</span>
      </button>
    `;
  }).join("");
  els.companiesNav.innerHTML = companiesHtml;

  document.querySelectorAll(".sidebar .nav-item[data-view]").forEach((btn) => {
    const v = btn.dataset.view;
    if (v !== "company") {
      btn.classList.toggle("active", state.view === v);
    }
  });
}

function renderMain() {
  if (!state.data) return;
  els.lastPoll.textContent = `Last poll: ${state.data.last_poll}`;
  els.searchInput.classList.toggle("hidden", state.view === "settings");

  if (state.view === "best_fit") {
    els.pageTitle.textContent = "Best fit";
    els.content.innerHTML = renderJobsTable(state.data.best_fit, true);
  } else if (state.view === "all_roles") {
    els.pageTitle.textContent = "All roles";
    els.content.innerHTML = renderJobsTable(state.data.all_roles, true);
  } else if (state.view === "company") {
    els.pageTitle.textContent = state.company || "Company";
    const rows = state.data.all_roles.filter((r) => r.company === state.company);
    els.content.innerHTML = renderJobsTable(rows, false);
  } else if (state.view === "hackathons") {
    els.pageTitle.textContent = "Hackathons";
    els.content.innerHTML = renderHackathons(state.data.hackathons);
  } else if (state.view === "settings") {
    els.pageTitle.textContent = "Settings";
    els.content.innerHTML = renderSettings(state.data.settings);
  }
}

function apiUrl(path) {
  const base = window.__API_BASE__ || "";
  return `${base}${path}`;
}

async function loadData() {
  if (window.location.protocol === "tauri:" && !window.__API_BASE__) {
    return;
  }
  try {
    const resp = await fetch(apiUrl("/api/data"), { cache: "no-store" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    state.data = await resp.json();
    showBanner("");
    renderSidebar();
    renderMain();
  } catch (err) {
    showBanner(`Failed to load data: ${err.message}`);
  }
}
window.loadData = loadData;

let toastTimer = null;
function showToast(msg) {
  let el = document.getElementById("toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "toast";
    el.className = "toast";
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 2000);
}

async function updateStatus(jobId, status) {
  try {
    const resp = await fetch(apiUrl("/api/status"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: jobId, status }),
    });
    const out = await resp.json();
    if (!resp.ok) throw new Error(out.error || `HTTP ${resp.status}`);
    if (state.data) {
      for (const list of [state.data.best_fit, state.data.all_roles]) {
        const hit = list.find((r) => r.id === jobId);
        if (hit) hit.status = status;
      }
    }
    if (out.xlsx_error) {
      showBanner(`Saved to database, but ${out.xlsx_error}`);
    } else {
      showBanner("");
      showToast(`Status updated: ${status}`);
    }
  } catch (err) {
    showBanner(`Status update failed: ${err.message}`);
  }
}

async function openExternal(url) {
  if (!url) return;
  try {
    await fetch(apiUrl("/api/open"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
  } catch {
    window.open(url, "_blank", "noopener");
  }
}

document.addEventListener("click", (e) => {
  const navBtn = e.target.closest(".nav-item[data-view]");
  if (navBtn) {
    state.view = navBtn.dataset.view;
    state.company = navBtn.dataset.company || null;
    renderSidebar();
    renderMain();
    return;
  }
  const applyBtn = e.target.closest(".apply-btn");
  if (applyBtn) {
    openExternal(applyBtn.dataset.url);
  }
});

document.addEventListener("change", (e) => {
  const sel = e.target.closest(".status-select");
  if (sel) {
    updateStatus(sel.dataset.jobId, sel.value);
  }
});

els.searchInput.addEventListener("input", (e) => {
  state.search = e.target.value;
  renderMain();
});

els.refreshBtn.addEventListener("click", loadData);

window.addEventListener("focus", loadData);
setInterval(() => {
  if (document.visibilityState === "visible") {
    loadData();
  }
}, 60000);

loadData();
