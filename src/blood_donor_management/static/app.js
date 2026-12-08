"use strict";

const state = {
  user: null,
  meta: null,
  currentView: "dashboard",
  donors: [],
  units: [],
  requests: [],
  donations: [],
  camps: [],
};

const VIEW_HEADERS = {
  dashboard: [
    "Operations Dashboard",
    "Real-time donor readiness, blood stock health, and urgent hospital fulfillment",
  ],
  donors: [
    "Donor Registry",
    "Manage donor profiles, clinical eligibility checks, and medical deferrals",
  ],
  inventory: [
    "Blood Inventory & Screening",
    "Track collected units, lab serology clearance, expiry dates, and cold storage",
  ],
  requests: [
    "Hospital Requests & Matching",
    "Create transfusion requests and issue clinically compatible units via FEFO",
  ],
  donations: [
    "Donations Log",
    "Complete record of blood donations linked to donors, bags, and drives",
  ],
  camps: [
    "Donation Camps & Drives",
    "Schedule community blood drives and track target collection progress",
  ],
  audit: [
    "System Audit Trail",
    "Traceable clinical and inventory events across all staff accounts",
  ],
};

function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function showToast(message, kind = "info") {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  let data = null;
  const contentType = resp.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await resp.json();
  }
  if (!resp.ok) {
    if (resp.status === 401 && path !== "/api/auth/login") {
      setAuthenticatedUser(null);
    }
    const errMsg = data?.error || `Request failed (${resp.status})`;
    throw new Error(errMsg);
  }
  return data;
}

function todayIso() {
  const now = new Date();
  const offset = now.getTimezoneOffset() * 60000;
  return new Date(now.getTime() - offset).toISOString().slice(0, 10);
}

function daysBetween(dateIsoA, dateIsoB) {
  const a = new Date(`${dateIsoA}T00:00:00Z`);
  const b = new Date(`${dateIsoB}T00:00:00Z`);
  return Math.round((b - a) / 86400000);
}

function statusPill(text, tone = "slate") {
  return `<span class="pill pill-${tone}">${escapeHtml(text)}</span>`;
}

function healthTone(health) {
  if (health === "Healthy") return "green";
  if (health === "Low") return "amber";
  return "red";
}

function screeningTone(status) {
  if (status === "Cleared") return "green";
  if (status === "Pending") return "amber";
  return "red";
}

function unitStatusTone(status) {
  if (status === "Available") return "green";
  if (status === "Reserved") return "blue";
  if (status === "Issued") return "slate";
  return "red";
}

function urgencyTone(urgency) {
  if (urgency === "Emergency") return "red";
  if (urgency === "Urgent") return "amber";
  return "slate";
}

function requestStatusTone(status) {
  if (status === "Fulfilled") return "green";
  if (status === "Partially Fulfilled") return "blue";
  if (status === "Pending") return "amber";
  return "slate";
}

function canScreenUnits() {
  return state.user && ["admin", "technician"].includes(state.user.role);
}

function canManageRequests() {
  return state.user && ["admin", "coordinator"].includes(state.user.role);
}

// --- Modal helpers ---
function openModal(title, htmlContent) {
  document.getElementById("modal-title").textContent = title;
  document.getElementById("modal-body").innerHTML = htmlContent;
  document.getElementById("modal-backdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
  document.getElementById("modal-body").innerHTML = "";
}

// --- Auth & Shell ---
function setAuthenticatedUser(user) {
  state.user = user;
  const loginScreen = document.getElementById("login-screen");
  const appShell = document.getElementById("app-shell");
  if (!user) {
    loginScreen.classList.remove("hidden");
    appShell.classList.add("hidden");
    return;
  }
  loginScreen.classList.add("hidden");
  appShell.classList.remove("hidden");
  document.getElementById("user-full-name").textContent = user.full_name;
  document.getElementById("user-role-badge").textContent = user.role;
  document.getElementById("user-avatar").textContent = (user.full_name || user.username)
    .slice(0, 1)
    .toUpperCase();

  document.getElementById("requests-add-btn").classList.toggle("hidden", !canManageRequests());
  document.getElementById("camps-add-btn").classList.toggle("hidden", !canManageRequests());
}

function populateSelectOptions(selectId, items, allLabel) {
  const el = document.getElementById(selectId);
  if (!el) return;
  const current = el.value;
  el.innerHTML = `<option value="">${escapeHtml(allLabel)}</option>` +
    items.map((item) => `<option value="${escapeHtml(item)}">${escapeHtml(item)}</option>`).join("");
  el.value = current;
}

function initFilterMetadata() {
  if (!state.meta) return;
  populateSelectOptions("donor-group-filter", state.meta.blood_groups, "All Blood Groups");
  populateSelectOptions("unit-group-filter", state.meta.blood_groups, "All Blood Groups");
  populateSelectOptions("unit-component-filter", state.meta.components, "All Components");
  populateSelectOptions("unit-status-filter", state.meta.unit_statuses, "All Statuses");
  populateSelectOptions("unit-screening-filter", state.meta.screening_statuses, "All Screening");
  populateSelectOptions("req-urgency-filter", state.meta.urgencies, "All Urgencies");
  populateSelectOptions("req-group-filter", state.meta.blood_groups, "All Blood Groups");
}

function switchView(viewName) {
  state.currentView = viewName;
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === viewName);
  });
  document.querySelectorAll(".view-section").forEach((sec) => {
    sec.classList.toggle("hidden", sec.id !== `view-${viewName}`);
  });
  const [title, subtitle] = VIEW_HEADERS[viewName] || ["HemaCare", ""];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = subtitle;
  loadCurrentView();
}

async function loadCurrentView() {
  try {
    if (state.currentView === "dashboard") await loadDashboard();
    else if (state.currentView === "donors") await loadDonors();
    else if (state.currentView === "inventory") await loadInventory();
    else if (state.currentView === "requests") await loadRequests();
    else if (state.currentView === "donations") await loadDonations();
    else if (state.currentView === "camps") await loadCamps();
    else if (state.currentView === "audit") await loadAuditLogs();
  } catch (err) {
    showToast(err.message, "error");
  }
}

// --- Dashboard ---
async function loadDashboard() {
  const data = await api("/api/dashboard");
  const k = data.kpis;

  const badge = document.getElementById("nav-open-requests-badge");
  if (k.open_requests > 0) {
    badge.textContent = String(k.open_requests);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }

  document.getElementById("dashboard-kpis").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">Eligible Donors</div>
      <div class="kpi-value">${k.eligible_donors} <span class="muted" style="font-size:15px;font-weight:500">/ ${k.total_donors}</span></div>
      <div class="kpi-sub">${k.deferred_donors} temporarily deferred</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Cleared Units Ready</div>
      <div class="kpi-value" style="color:var(--emerald)">${k.available_cleared_units}</div>
      <div class="kpi-sub">${k.pending_screening_units} pending lab screening</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Expiring &le; 7 Days</div>
      <div class="kpi-value" style="color:${k.expiring_soon_units > 0 ? "var(--amber)" : "var(--text)"}">${k.expiring_soon_units}</div>
      <div class="kpi-sub">${k.reactive_units} reactive quarantined</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Open Blood Requests</div>
      <div class="kpi-value" style="color:${k.emergency_requests > 0 ? "var(--red)" : "var(--text)"}">${k.open_requests}</div>
      <div class="kpi-sub">${k.emergency_requests} emergency priority</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Active / Planned Camps</div>
      <div class="kpi-value">${k.active_camps}</div>
      <div class="kpi-sub">As of ${escapeHtml(data.as_of)}</div>
    </div>
  `;

  document.getElementById("blood-group-matrix").innerHTML = data.inventory_by_group
    .map(
      (g) => `
      <button type="button" class="group-tile" data-group-jump="${escapeHtml(g.blood_group)}">
        <div class="group-tile-top">
          <span class="blood-badge">${escapeHtml(g.blood_group)}</span>
          ${statusPill(g.stock_health, healthTone(g.stock_health))}
        </div>
        <div class="group-count">${g.available_cleared}</div>
        <div class="group-meta">
          ${g.pending_screening} pending &bull; ${g.expiring_soon} expiring
        </div>
      </button>
    `
    )
    .join("");

  document.querySelectorAll("[data-group-jump]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("unit-group-filter").value = btn.dataset.groupJump;
      document.getElementById("unit-status-filter").value = "Available";
      document.getElementById("unit-screening-filter").value = "Cleared";
      switchView("inventory");
    });
  });

  const openReqsEl = document.getElementById("dash-open-requests");
  if (!data.open_requests_list.length) {
    openReqsEl.innerHTML = `<p class="muted">No open hospital blood requests.</p>`;
  } else {
    openReqsEl.innerHTML = data.open_requests_list
      .map(
        (r) => `
        <div class="compact-row">
          <div>
            <strong>${escapeHtml(r.request_code)}</strong> &bull;
            <span class="blood-badge">${escapeHtml(r.blood_group)}</span>
            <span>${escapeHtml(r.component)} (${r.units_fulfilled}/${r.units_requested})</span>
            <div class="muted" style="font-size:12px">${escapeHtml(r.hospital_name)} &bull; Need by ${escapeHtml(r.required_by_date)}</div>
          </div>
          <div style="display:flex;align-items:center;gap:8px">
            ${statusPill(r.urgency, urgencyTone(r.urgency))}
            ${
              canManageRequests()
                ? `<button type="button" class="btn btn-primary btn-xs" data-match-req="${r.id}">Match</button>`
                : ""
            }
          </div>
        </div>
      `
      )
      .join("");
    openReqsEl.querySelectorAll("[data-match-req]").forEach((btn) => {
      btn.addEventListener("click", () => openMatchModal(Number(btn.dataset.matchReq)));
    });
  }

  const expEl = document.getElementById("dash-expiring-units");
  if (!data.expiring_soon_list.length) {
    expEl.innerHTML = `<p class="muted">No cleared units expiring within 7 days.</p>`;
  } else {
    expEl.innerHTML = data.expiring_soon_list
      .map((u) => {
        const dLeft = daysBetween(data.as_of, u.expiry_date);
        return `
          <div class="compact-row">
            <div>
              <strong>${escapeHtml(u.unit_code)}</strong> &bull;
              <span class="blood-badge">${escapeHtml(u.blood_group)}</span>
              <span>${escapeHtml(u.component)}</span>
              <div class="muted" style="font-size:12px">${escapeHtml(u.storage_location)}</div>
            </div>
            ${statusPill(dLeft === 0 ? "Expires today" : `${dLeft}d left`, dLeft <= 2 ? "red" : "amber")}
          </div>
        `;
      })
      .join("");
  }

  const auditEl = document.getElementById("dash-recent-audit");
  auditEl.innerHTML = data.recent_audits.length
    ? data.recent_audits
        .map(
          (a) => `
          <div class="audit-item">
            <div>
              <strong>${escapeHtml(a.actor_username)}</strong>
              <span class="pill pill-slate" style="margin:0 6px">${escapeHtml(a.action)}</span>
              <span>${escapeHtml(a.summary)}</span>
            </div>
            <span class="muted" style="font-size:12px;white-space:nowrap">${escapeHtml(a.created_at)}</span>
          </div>
        `
        )
        .join("")
    : `<p class="muted">No activity recorded yet.</p>`;
}

// --- Donors ---
async function loadDonors() {
  const params = new URLSearchParams();
  const q = document.getElementById("donor-search").value.trim();
  const bg = document.getElementById("donor-group-filter").value;
  const elig = document.getElementById("donor-eligibility-filter").value;
  if (q) params.set("q", q);
  if (bg) params.set("blood_group", bg);
  if (elig) params.set("eligible", elig);

  const data = await api(`/api/donors?${params.toString()}`);
  state.donors = data.donors;
  const tbody = document.getElementById("donors-tbody");
  if (!state.donors.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">No donors match your filters.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.donors
    .map((d) => {
      const elig = d.eligibility;
      const eligPill = elig.eligible
        ? statusPill("Eligible", "green")
        : statusPill(
            elig.next_eligible_date ? `Deferred until ${elig.next_eligible_date}` : elig.status,
            "amber"
          );
      return `
        <tr>
          <td><strong>${escapeHtml(d.donor_code)}</strong></td>
          <td>
            <div><strong>${escapeHtml(d.full_name)}</strong></div>
            <div class="muted" style="font-size:12px">${escapeHtml(d.city)} &bull; ${escapeHtml(d.phone)}</div>
          </td>
          <td><span class="blood-badge">${escapeHtml(d.blood_group)}</span></td>
          <td>
            <div>${elig.age_years}y &bull; ${escapeHtml(d.weight_kg)} kg</div>
            <div class="muted" style="font-size:12px">Hb: ${d.hemoglobin_g_dl ? `${escapeHtml(d.hemoglobin_g_dl)} g/dL` : "—"}</div>
          </td>
          <td>${d.last_donation_date ? escapeHtml(d.last_donation_date) : "<span class='muted'>Never</span>"}</td>
          <td>
            ${eligPill}
            ${
              elig.reasons.length
                ? `<div class="muted" style="font-size:11.5px;margin-top:3px">${escapeHtml(elig.reasons[0])}</div>`
                : ""
            }
          </td>
          <td><strong>${d.total_donations}</strong></td>
          <td>
            <div class="row-actions">
              <button type="button" class="btn btn-secondary btn-xs" data-view-donor="${d.id}">Profile</button>
              <button type="button" class="btn btn-primary btn-xs" data-donate-donor="${d.id}" ${elig.eligible ? "" : "disabled"}>Donate</button>
              <button type="button" class="btn btn-ghost btn-xs" data-edit-donor="${d.id}">Edit</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll("[data-view-donor]").forEach((btn) =>
    btn.addEventListener("click", () => openDonorProfileModal(Number(btn.dataset.viewDonor)))
  );
  tbody.querySelectorAll("[data-donate-donor]").forEach((btn) =>
    btn.addEventListener("click", () => openRecordDonationModal(Number(btn.dataset.donateDonor)))
  );
  tbody.querySelectorAll("[data-edit-donor]").forEach((btn) =>
    btn.addEventListener("click", () => openDonorFormModal(Number(btn.dataset.editDonor)))
  );
}

async function openDonorProfileModal(donorId) {
  try {
    const { donor } = await api(`/api/donors/${donorId}`);
    const elig = donor.eligibility;
    const historyHtml = donor.donations.length
      ? `<table>
          <thead><tr><th>Code</th><th>Date</th><th>Component</th><th>Volume</th><th>Hb</th><th>Bag</th></tr></thead>
          <tbody>
            ${donor.donations
              .map(
                (dn) => `
              <tr>
                <td>${escapeHtml(dn.donation_code)}</td>
                <td>${escapeHtml(dn.donation_date)}</td>
                <td>${escapeHtml(dn.component)}</td>
                <td>${dn.volume_ml} mL</td>
                <td>${dn.hemoglobin_g_dl} g/dL</td>
                <td>${escapeHtml(dn.unit_code || "—")}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>`
      : `<p class="muted">No recorded donations yet.</p>`;

    openModal(
      `Donor Profile — ${donor.donor_code}`,
      `
      <div class="stack-md">
        <div class="compact-row">
          <div>
            <h3 style="margin:0">${escapeHtml(donor.full_name)} <span class="blood-badge">${escapeHtml(donor.blood_group)}</span></h3>
            <p class="muted">${escapeHtml(donor.gender)} &bull; DOB ${escapeHtml(donor.date_of_birth)} (${elig.age_years} yrs) &bull; ${escapeHtml(donor.city)}</p>
            <p class="muted">${escapeHtml(donor.phone)}${donor.email ? ` &bull; ${escapeHtml(donor.email)}` : ""}</p>
          </div>
          ${elig.eligible ? statusPill("Eligible to Donate", "green") : statusPill(elig.status, "amber")}
        </div>

        <div class="alert ${elig.eligible ? "alert-success" : "alert-info"}">
          ${
            elig.eligible
              ? "All clinical eligibility checks passed (age, weight, hemoglobin, 56-day interval, no active deferral)."
              : `<strong>Deferral Reasons:</strong> ${elig.reasons.map(escapeHtml).join(" ")} ${
                  elig.next_eligible_date ? `<br/>Next eligible date: <strong>${escapeHtml(elig.next_eligible_date)}</strong>` : ""
                }`
          }
        </div>

        <div>
          <h4 style="margin:0 0 8px">Donation History (${donor.total_donations})</h4>
          <div class="table-wrap">${historyHtml}</div>
        </div>
      </div>
      `
    );
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function openDonorFormModal(donorId = null) {
  let donor = null;
  if (donorId) {
    const res = await api(`/api/donors/${donorId}`);
    donor = res.donor;
  }
  const bgOpts = state.meta.blood_groups
    .map(
      (g) => `<option value="${escapeHtml(g)}" ${donor?.blood_group === g ? "selected" : ""}>${escapeHtml(g)}</option>`
    )
    .join("");
  const genderOpts = state.meta.genders
    .map(
      (g) => `<option value="${escapeHtml(g)}" ${donor?.gender === g ? "selected" : ""}>${escapeHtml(g)}</option>`
    )
    .join("");

  openModal(
    donor ? `Edit Donor ${donor.donor_code}` : "Register New Blood Donor",
    `
    <form id="donor-form" class="form-grid">
      <div class="field">
        <label for="df-name">Full Name *</label>
        <input id="df-name" name="full_name" required value="${escapeHtml(donor?.full_name || "")}" />
      </div>
      <div class="field">
        <label for="df-bg">Blood Group *</label>
        <select id="df-bg" name="blood_group" required>${bgOpts}</select>
      </div>
      <div class="field">
        <label for="df-dob">Date of Birth *</label>
        <input id="df-dob" name="date_of_birth" type="date" required value="${escapeHtml(donor?.date_of_birth || "1996-05-15")}" />
      </div>
      <div class="field">
        <label for="df-gender">Gender *</label>
        <select id="df-gender" name="gender" required>${genderOpts}</select>
      </div>
      <div class="field">
        <label for="df-phone">Phone *</label>
        <input id="df-phone" name="phone" required value="${escapeHtml(donor?.phone || "")}" placeholder="+1-555-0140" />
      </div>
      <div class="field">
        <label for="df-email">Email</label>
        <input id="df-email" name="email" type="email" value="${escapeHtml(donor?.email || "")}" />
      </div>
      <div class="field">
        <label for="df-city">City *</label>
        <input id="df-city" name="city" required value="${escapeHtml(donor?.city || "")}" />
      </div>
      <div class="field">
        <label for="df-weight">Weight (kg) *</label>
        <input id="df-weight" name="weight_kg" type="number" step="0.1" min="20" max="300" required value="${escapeHtml(donor?.weight_kg ?? "65")}" />
      </div>
      <div class="field">
        <label for="df-hb">Hemoglobin (g/dL)</label>
        <input id="df-hb" name="hemoglobin_g_dl" type="number" step="0.1" min="4" max="22" value="${escapeHtml(donor?.hemoglobin_g_dl ?? "13.8")}" />
      </div>
      <div class="field">
        <label for="df-last">Last Donation Date</label>
        <input id="df-last" name="last_donation_date" type="date" value="${escapeHtml(donor?.last_donation_date || "")}" />
      </div>
      <div class="field">
        <label for="df-def-until">Medical Deferral Until</label>
        <input id="df-def-until" name="medical_deferral_until" type="date" value="${escapeHtml(donor?.medical_deferral_until || "")}" />
      </div>
      <div class="field">
        <label for="df-def-reason">Deferral Reason</label>
        <input id="df-def-reason" name="deferral_reason" value="${escapeHtml(donor?.deferral_reason || "")}" placeholder="Optional reason" />
      </div>
      <div class="field field-span-2">
        <label for="df-notes">Clinical Notes</label>
        <textarea id="df-notes" name="notes" rows="2">${escapeHtml(donor?.notes || "")}</textarea>
      </div>
      <div id="donor-form-err" class="alert alert-danger field-span-2 hidden"></div>
      <div class="modal-footer field-span-2">
        <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
        <button type="submit" class="btn btn-primary">${donor ? "Save Changes" : "Register Donor"}</button>
      </div>
    </form>
    `
  );

  document.getElementById("donor-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const payload = {
      full_name: form.full_name.value.trim(),
      blood_group: form.blood_group.value,
      date_of_birth: form.date_of_birth.value,
      gender: form.gender.value,
      phone: form.phone.value.trim(),
      email: form.email.value.trim() || null,
      city: form.city.value.trim(),
      weight_kg: Number(form.weight_kg.value),
      hemoglobin_g_dl: form.hemoglobin_g_dl.value ? Number(form.hemoglobin_g_dl.value) : null,
      last_donation_date: form.last_donation_date.value || null,
      medical_deferral_until: form.medical_deferral_until.value || null,
      deferral_reason: form.deferral_reason.value.trim() || null,
      notes: form.notes.value.trim() || null,
    };
    try {
      if (donor) {
        await api(`/api/donors/${donor.id}`, { method: "PATCH", body: JSON.stringify(payload) });
        showToast("Donor profile updated.", "success");
      } else {
        await api("/api/donors", { method: "POST", body: JSON.stringify(payload) });
        showToast("Donor registered successfully.", "success");
      }
      closeModal();
      loadCurrentView();
    } catch (err) {
      const errBox = document.getElementById("donor-form-err");
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    }
  });
}

async function openRecordDonationModal(preselectedDonorId = null) {
  try {
    const [donorsRes, campsRes] = await Promise.all([
      api("/api/donors?eligible=true"),
      api("/api/camps"),
    ]);
    const eligibleDonors = donorsRes.donors;
    if (!eligibleDonors.length) {
      showToast("No eligible donors available right now.", "error");
      return;
    }
    const donorOpts = eligibleDonors
      .map(
        (d) =>
          `<option value="${d.id}" ${d.id === preselectedDonorId ? "selected" : ""}>${escapeHtml(
            `${d.donor_code} — ${d.full_name} (${d.blood_group})`
          )}</option>`
      )
      .join("");
    const campOpts =
      `<option value="">Walk-in / Main Center</option>` +
      campsRes.camps
        .filter((c) => c.status !== "Cancelled")
        .map((c) => `<option value="${c.id}">${escapeHtml(`${c.camp_code} — ${c.name} (${c.camp_date})`)}</option>`)
        .join("");
    const compOpts = state.meta.components
      .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`)
      .join("");

    openModal(
      "Record Blood Donation",
      `
      <form id="donation-form" class="form-grid">
        <div class="field field-span-2">
          <label for="don-donor">Eligible Donor *</label>
          <select id="don-donor" name="donor_id" required>${donorOpts}</select>
        </div>
        <div class="field">
          <label for="don-comp">Component *</label>
          <select id="don-comp" name="component" required>${compOpts}</select>
        </div>
        <div class="field">
          <label for="don-date">Donation Date *</label>
          <input id="don-date" name="donation_date" type="date" required value="${todayIso()}" />
        </div>
        <div class="field">
          <label for="don-vol">Volume (mL) *</label>
          <input id="don-vol" name="volume_ml" type="number" min="100" max="600" required value="450" />
        </div>
        <div class="field">
          <label for="don-hb">Pre-Donation Hemoglobin (g/dL) *</label>
          <input id="don-hb" name="hemoglobin_g_dl" type="number" step="0.1" min="4" max="22" required value="13.8" />
        </div>
        <div class="field">
          <label for="don-sys">BP Systolic (mmHg)</label>
          <input id="don-sys" name="bp_systolic" type="number" min="70" max="240" value="120" />
        </div>
        <div class="field">
          <label for="don-dia">BP Diastolic (mmHg)</label>
          <input id="don-dia" name="bp_diastolic" type="number" min="40" max="150" value="80" />
        </div>
        <div class="field">
          <label for="don-camp">Donation Camp (Optional)</label>
          <select id="don-camp" name="camp_id">${campOpts}</select>
        </div>
        <div class="field">
          <label for="don-loc">Storage Location</label>
          <input id="don-loc" name="storage_location" value="Main Bank - Fridge A" />
        </div>
        <div id="donation-form-err" class="alert alert-danger field-span-2 hidden"></div>
        <div class="modal-footer field-span-2">
          <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
          <button type="submit" class="btn btn-primary">Record Donation &amp; Create Bag</button>
        </div>
      </form>
      `
    );

    const defaultVolumes = {
      "Whole Blood": 450,
      "Packed RBC": 300,
      Platelets: 250,
      "Fresh Frozen Plasma": 220,
    };
    document.getElementById("don-comp").addEventListener("change", (e) => {
      document.getElementById("don-vol").value = defaultVolumes[e.target.value] || 450;
    });

    document.getElementById("donation-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const form = e.target;
      const payload = {
        donor_id: Number(form.donor_id.value),
        component: form.component.value,
        donation_date: form.donation_date.value,
        volume_ml: Number(form.volume_ml.value),
        hemoglobin_g_dl: Number(form.hemoglobin_g_dl.value),
        bp_systolic: form.bp_systolic.value ? Number(form.bp_systolic.value) : null,
        bp_diastolic: form.bp_diastolic.value ? Number(form.bp_diastolic.value) : null,
        camp_id: form.camp_id.value ? Number(form.camp_id.value) : null,
        storage_location: form.storage_location.value.trim() || "Main Bank - Fridge A",
      };
      try {
        const res = await api("/api/donations", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast(
          `Donation ${res.donation.donation_code} saved. Created unit ${res.unit.unit_code} (Pending Screening).`,
          "success"
        );
        closeModal();
        loadCurrentView();
      } catch (err) {
        const errBox = document.getElementById("donation-form-err");
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      }
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

// --- Inventory ---
async function loadInventory() {
  const params = new URLSearchParams();
  const bg = document.getElementById("unit-group-filter").value;
  const comp = document.getElementById("unit-component-filter").value;
  const status = document.getElementById("unit-status-filter").value;
  const scr = document.getElementById("unit-screening-filter").value;
  const expSoon = document.getElementById("unit-expiring-filter").checked;
  if (bg) params.set("blood_group", bg);
  if (comp) params.set("component", comp);
  if (status) params.set("status", status);
  if (scr) params.set("screening_status", scr);
  if (expSoon) params.set("expiring_days", "7");

  const data = await api(`/api/units?${params.toString()}`);
  state.units = data.units;
  const tbody = document.getElementById("units-tbody");
  if (!state.units.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">No blood units match your filters.</td></tr>`;
    return;
  }

  const today = todayIso();
  tbody.innerHTML = state.units
    .map((u) => {
      const dLeft = daysBetween(today, u.expiry_date);
      const expNote =
        u.status === "Issued"
          ? `<span class="muted">Issued ${u.issued_request_code ? `(${escapeHtml(u.issued_request_code)})` : ""}</span>`
          : dLeft < 0
          ? `<span style="color:var(--red);font-weight:600">Expired</span>`
          : dLeft <= 7
          ? `<span style="color:var(--amber);font-weight:600">${dLeft}d remaining</span>`
          : `<span class="muted">${dLeft}d remaining</span>`;

      const actions = [];
      if (u.status !== "Issued" && u.status !== "Expired" && u.status !== "Discarded") {
        if (canScreenUnits() && u.screening_status === "Pending") {
          actions.push(
            `<button type="button" class="btn btn-success btn-xs" data-unit-clear="${u.id}">Clear Lab</button>`
          );
          actions.push(
            `<button type="button" class="btn btn-danger-soft btn-xs" data-unit-reactive="${u.id}">Reactive</button>`
          );
        }
        if (u.status === "Available" && u.screening_status === "Cleared") {
          actions.push(
            `<button type="button" class="btn btn-secondary btn-xs" data-unit-reserve="${u.id}">Reserve</button>`
          );
        } else if (u.status === "Reserved") {
          actions.push(
            `<button type="button" class="btn btn-secondary btn-xs" data-unit-release="${u.id}">Release</button>`
          );
        }
        actions.push(
          `<button type="button" class="btn btn-ghost btn-xs" data-unit-discard="${u.id}">Discard</button>`
        );
      }

      return `
        <tr>
          <td>
            <strong>${escapeHtml(u.unit_code)}</strong>
            <div class="muted" style="font-size:11.5px">${escapeHtml(u.donor_code)}</div>
          </td>
          <td><span class="blood-badge">${escapeHtml(u.blood_group)}</span></td>
          <td>
            <div>${escapeHtml(u.component)}</div>
            <div class="muted" style="font-size:12px">${u.volume_ml} mL</div>
          </td>
          <td>
            <div>${escapeHtml(u.collected_date)} &rarr; <strong>${escapeHtml(u.expiry_date)}</strong></div>
            <div style="font-size:11.5px">${expNote}</div>
          </td>
          <td>${statusPill(u.screening_status, screeningTone(u.screening_status))}</td>
          <td>${statusPill(u.status, unitStatusTone(u.status))}</td>
          <td>${escapeHtml(u.storage_location)}</td>
          <td><div class="row-actions">${actions.join("") || "<span class='muted'>—</span>"}</div></td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll("[data-unit-clear]").forEach((b) =>
    b.addEventListener("click", () => patchUnit(Number(b.dataset.unitClear), { screening_status: "Cleared" }, "Unit screening cleared."))
  );
  tbody.querySelectorAll("[data-unit-reactive]").forEach((b) =>
    b.addEventListener("click", () => patchUnit(Number(b.dataset.unitReactive), { screening_status: "Reactive" }, "Unit marked Reactive & quarantined."))
  );
  tbody.querySelectorAll("[data-unit-reserve]").forEach((b) =>
    b.addEventListener("click", () => patchUnit(Number(b.dataset.unitReserve), { status: "Reserved" }, "Unit reserved."))
  );
  tbody.querySelectorAll("[data-unit-release]").forEach((b) =>
    b.addEventListener("click", () => patchUnit(Number(b.dataset.unitRelease), { status: "Available" }, "Unit released back to Available."))
  );
  tbody.querySelectorAll("[data-unit-discard]").forEach((b) =>
    b.addEventListener("click", () => patchUnit(Number(b.dataset.unitDiscard), { status: "Discarded" }, "Unit marked Discarded."))
  );
}

async function patchUnit(unitId, payload, okMsg) {
  try {
    await api(`/api/units/${unitId}`, { method: "PATCH", body: JSON.stringify(payload) });
    showToast(okMsg, "success");
    loadCurrentView();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function runExpiryScan() {
  try {
    const res = await api("/api/units/expire-scan", { method: "POST", body: "{}" });
    showToast(
      res.expired_count
        ? `Expiry scan marked ${res.expired_count} expired unit(s).`
        : "Expiry scan complete — no newly expired units found.",
      res.expired_count ? "info" : "success"
    );
    loadCurrentView();
  } catch (err) {
    showToast(err.message, "error");
  }
}

// --- Requests & Matching ---
async function loadRequests() {
  const params = new URLSearchParams();
  const st = document.getElementById("req-status-filter").value;
  const urg = document.getElementById("req-urgency-filter").value;
  const bg = document.getElementById("req-group-filter").value;
  if (st) params.set("status", st);
  if (urg) params.set("urgency", urg);
  if (bg) params.set("blood_group", bg);

  const data = await api(`/api/requests?${params.toString()}`);
  state.requests = data.requests;
  const tbody = document.getElementById("requests-tbody");
  if (!state.requests.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">No blood requests match your filters.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.requests
    .map((r) => {
      const pct = Math.min(100, Math.round((r.units_fulfilled / r.units_requested) * 100));
      const open = r.status === "Pending" || r.status === "Partially Fulfilled";
      return `
        <tr>
          <td><strong>${escapeHtml(r.request_code)}</strong></td>
          <td>
            <div><strong>${escapeHtml(r.patient_name)}</strong></div>
            <div class="muted" style="font-size:12px">${escapeHtml(r.hospital_name)}${r.ward_or_department ? ` &bull; ${escapeHtml(r.ward_or_department)}` : ""}</div>
          </td>
          <td>
            <span class="blood-badge">${escapeHtml(r.blood_group)}</span>
            <span style="margin-left:4px">${escapeHtml(r.component)}</span>
          </td>
          <td style="min-width:120px">
            <div><strong>${r.units_fulfilled} / ${r.units_requested}</strong> units</div>
            <div class="progress-track">
              <div class="progress-fill ${pct === 100 ? "green" : ""}" style="width:${pct}%"></div>
            </div>
          </td>
          <td>${statusPill(r.urgency, urgencyTone(r.urgency))}</td>
          <td>${escapeHtml(r.required_by_date)}</td>
          <td>${statusPill(r.status, requestStatusTone(r.status))}</td>
          <td>
            <div class="row-actions">
              ${
                open && canManageRequests()
                  ? `<button type="button" class="btn btn-primary btn-xs" data-match-req="${r.id}">Match &amp; Issue</button>
                     <button type="button" class="btn btn-ghost btn-xs" data-cancel-req="${r.id}">Cancel</button>`
                  : `<span class="muted">—</span>`
              }
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll("[data-match-req]").forEach((b) =>
    b.addEventListener("click", () => openMatchModal(Number(b.dataset.matchReq)))
  );
  tbody.querySelectorAll("[data-cancel-req]").forEach((b) =>
    b.addEventListener("click", () => cancelRequest(Number(b.dataset.cancelReq)))
  );
}

async function cancelRequest(requestId) {
  try {
    await api(`/api/requests/${requestId}`, {
      method: "PATCH",
      body: JSON.stringify({ status: "Cancelled" }),
    });
    showToast("Blood request cancelled.", "info");
    loadCurrentView();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function openCreateRequestModal() {
  const bgOpts = state.meta.blood_groups
    .map((g) => `<option value="${escapeHtml(g)}">${escapeHtml(g)}</option>`)
    .join("");
  const compOpts = state.meta.components
    .map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`)
    .join("");
  const urgOpts = state.meta.urgencies
    .map((u) => `<option value="${escapeHtml(u)}">${escapeHtml(u)}</option>`)
    .join("");

  openModal(
    "New Hospital Blood Request",
    `
    <form id="request-form" class="form-grid">
      <div class="field">
        <label for="rf-patient">Patient Name / Case Ref *</label>
        <input id="rf-patient" name="patient_name" required placeholder="e.g. Case #4021 - M. Patel" />
      </div>
      <div class="field">
        <label for="rf-hospital">Hospital Name *</label>
        <input id="rf-hospital" name="hospital_name" required placeholder="e.g. City General Hospital" />
      </div>
      <div class="field">
        <label for="rf-ward">Ward / Department</label>
        <input id="rf-ward" name="ward_or_department" placeholder="e.g. Trauma ICU" />
      </div>
      <div class="field">
        <label for="rf-contact">Physician / Ward Contact</label>
        <input id="rf-contact" name="requested_by_contact" placeholder="+1-555-0199" />
      </div>
      <div class="field">
        <label for="rf-bg">Required Blood Group *</label>
        <select id="rf-bg" name="blood_group" required>${bgOpts}</select>
      </div>
      <div class="field">
        <label for="rf-comp">Component *</label>
        <select id="rf-comp" name="component" required>${compOpts}</select>
      </div>
      <div class="field">
        <label for="rf-units">Units Requested *</label>
        <input id="rf-units" name="units_requested" type="number" min="1" max="50" required value="2" />
      </div>
      <div class="field">
        <label for="rf-urgency">Urgency *</label>
        <select id="rf-urgency" name="urgency" required>${urgOpts}</select>
      </div>
      <div class="field">
        <label for="rf-date">Required By Date *</label>
        <input id="rf-date" name="required_by_date" type="date" required value="${todayIso()}" />
      </div>
      <div class="field field-span-2">
        <label for="rf-notes">Clinical Notes</label>
        <textarea id="rf-notes" name="notes" rows="2"></textarea>
      </div>
      <div id="request-form-err" class="alert alert-danger field-span-2 hidden"></div>
      <div class="modal-footer field-span-2">
        <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
        <button type="submit" class="btn btn-primary">Create Request</button>
      </div>
    </form>
    `
  );

  document.getElementById("request-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const payload = {
      patient_name: form.patient_name.value.trim(),
      hospital_name: form.hospital_name.value.trim(),
      ward_or_department: form.ward_or_department.value.trim() || null,
      requested_by_contact: form.requested_by_contact.value.trim() || null,
      blood_group: form.blood_group.value,
      component: form.component.value,
      units_requested: Number(form.units_requested.value),
      urgency: form.urgency.value,
      required_by_date: form.required_by_date.value,
      notes: form.notes.value.trim() || null,
    };
    try {
      await api("/api/requests", { method: "POST", body: JSON.stringify(payload) });
      showToast("Blood request created.", "success");
      closeModal();
      loadCurrentView();
    } catch (err) {
      const errBox = document.getElementById("request-form-err");
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    }
  });
}

async function openMatchModal(requestId) {
  try {
    const data = await api(`/api/requests/${requestId}/compatible-units`);
    const req = data.request;
    const units = data.units;
    const remaining = data.remaining_units;
    const groupsHtml = data.compatible_groups
      .map((g) => `<span class="blood-badge">${escapeHtml(g)}</span>`)
      .join(" ");

    const unitsTable = units.length
      ? `<table>
          <thead>
            <tr>
              <th>Select</th>
              <th>Unit Code</th>
              <th>Group</th>
              <th>Match Priority</th>
              <th>Expiry (FEFO)</th>
              <th>Storage</th>
            </tr>
          </thead>
          <tbody>
            ${units
              .map(
                (u, idx) => `
              <tr>
                <td><input type="checkbox" class="match-unit-cb" value="${u.id}" ${idx < remaining ? "checked" : ""} /></td>
                <td><strong>${escapeHtml(u.unit_code)}</strong></td>
                <td><span class="blood-badge">${escapeHtml(u.blood_group)}</span></td>
                <td>${statusPill(u.match_type, u.match_type === "Exact Match" ? "green" : "blue")}</td>
                <td><strong>${escapeHtml(u.expiry_date)}</strong></td>
                <td>${escapeHtml(u.storage_location)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>`
      : `<div class="alert alert-danger">No cleared, non-expired compatible ${escapeHtml(req.component)} units currently available in inventory.</div>`;

    openModal(
      `Compatibility Matcher — ${req.request_code}`,
      `
      <div class="stack-md">
        <div class="compact-row">
          <div>
            <strong>${escapeHtml(req.patient_name)}</strong> (${escapeHtml(req.hospital_name)})
            <div class="muted" style="font-size:12.5px">
              Needs <strong>${remaining}</strong> more unit(s) of
              <span class="blood-badge">${escapeHtml(req.blood_group)}</span> ${escapeHtml(req.component)}
            </div>
          </div>
          ${statusPill(req.urgency, urgencyTone(req.urgency))}
        </div>

        <div>
          <div style="font-size:12px;font-weight:600;color:var(--muted);margin-bottom:6px">
            Clinically Compatible Donor Groups (Exact Match Priority + FEFO):
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap">${groupsHtml}</div>
        </div>

        <div class="table-wrap">${unitsTable}</div>
        <div id="match-err" class="alert alert-danger hidden"></div>
        <div class="modal-footer">
          <button type="button" class="btn btn-secondary" onclick="closeModal()">Close</button>
          ${
            units.length && remaining > 0
              ? `<button id="issue-selected-btn" type="button" class="btn btn-primary">Issue Selected Units</button>`
              : ""
          }
        </div>
      </div>
      `
    );

    const issueBtn = document.getElementById("issue-selected-btn");
    if (issueBtn) {
      issueBtn.addEventListener("click", async () => {
        const selected = Array.from(document.querySelectorAll(".match-unit-cb:checked")).map((cb) =>
          Number(cb.value)
        );
        const errBox = document.getElementById("match-err");
        if (!selected.length) {
          errBox.textContent = "Select at least one blood unit to issue.";
          errBox.classList.remove("hidden");
          return;
        }
        try {
          const res = await api(`/api/requests/${requestId}/fulfill`, {
            method: "POST",
            body: JSON.stringify({ unit_ids: selected }),
          });
          showToast(
            `Issued ${res.issued_units.length} unit(s) to ${res.request.request_code} (${res.request.status}).`,
            "success"
          );
          closeModal();
          loadCurrentView();
        } catch (err) {
          errBox.textContent = err.message;
          errBox.classList.remove("hidden");
        }
      });
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

// --- Donations Log ---
async function loadDonations() {
  const data = await api("/api/donations");
  state.donations = data.donations;
  const tbody = document.getElementById("donations-tbody");
  if (!state.donations.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="muted">No donations recorded yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.donations
    .map(
      (d) => `
      <tr>
        <td><strong>${escapeHtml(d.donation_code)}</strong></td>
        <td>
          <strong>${escapeHtml(d.donor_name)}</strong>
          <div class="muted" style="font-size:12px">${escapeHtml(d.donor_code)}</div>
        </td>
        <td><span class="blood-badge">${escapeHtml(d.blood_group)}</span></td>
        <td>${escapeHtml(d.component)} (${d.volume_ml} mL)</td>
        <td>
          <div>Hb: ${escapeHtml(d.hemoglobin_g_dl)} g/dL</div>
          <div class="muted" style="font-size:12px">BP: ${
            d.bp_systolic && d.bp_diastolic ? `${d.bp_systolic}/${d.bp_diastolic}` : "—"
          }</div>
        </td>
        <td>${escapeHtml(d.donation_date)}</td>
        <td>
          <div><strong>${escapeHtml(d.unit_code || "—")}</strong></div>
          <div>${d.screening_status ? statusPill(d.screening_status, screeningTone(d.screening_status)) : ""}</div>
        </td>
        <td>${d.camp_name ? escapeHtml(d.camp_name) : "<span class='muted'>Walk-in</span>"}</td>
      </tr>
    `
    )
    .join("");
}

// --- Camps ---
async function loadCamps() {
  const data = await api("/api/camps");
  state.camps = data.camps;
  const grid = document.getElementById("camps-grid");
  if (!state.camps.length) {
    grid.innerHTML = `<p class="muted">No blood donation camps scheduled yet.</p>`;
    return;
  }

  const toneMap = {
    Planned: "blue",
    Active: "green",
    Completed: "slate",
    Cancelled: "red",
  };
  grid.innerHTML = state.camps
    .map((c) => {
      const pct = Math.min(100, Math.round((c.collected_units / c.target_units) * 100));
      return `
        <div class="camp-card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
            <strong>${escapeHtml(c.camp_code)}</strong>
            ${statusPill(c.status, toneMap[c.status] || "slate")}
          </div>
          <div>
            <h4 style="margin:0 0 3px;font-size:15px">${escapeHtml(c.name)}</h4>
            <div class="muted" style="font-size:12.5px">${escapeHtml(c.location)}, ${escapeHtml(c.city)}</div>
            <div class="muted" style="font-size:12.5px">Date: <strong>${escapeHtml(c.camp_date)}</strong> &bull; ${escapeHtml(c.organizer)}</div>
          </div>
          <div>
            <div style="display:flex;justify-content:space-between;font-size:12.5px">
              <span>Collected</span>
              <strong>${c.collected_units} / ${c.target_units} units (${pct}%)</strong>
            </div>
            <div class="progress-track">
              <div class="progress-fill ${pct >= 100 ? "green" : ""}" style="width:${pct}%"></div>
            </div>
          </div>
          ${
            canManageRequests() && c.status !== "Completed" && c.status !== "Cancelled"
              ? `<div class="row-actions">
                  ${c.status === "Planned" ? `<button type="button" class="btn btn-secondary btn-xs" data-camp-status="Active" data-camp-id="${c.id}">Mark Active</button>` : ""}
                  <button type="button" class="btn btn-success btn-xs" data-camp-status="Completed" data-camp-id="${c.id}">Complete</button>
                </div>`
              : ""
          }
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-camp-status]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/camps/${btn.dataset.campId}`, {
          method: "PATCH",
          body: JSON.stringify({ status: btn.dataset.campStatus }),
        });
        showToast("Camp status updated.", "success");
        loadCamps();
      } catch (err) {
        showToast(err.message, "error");
      }
    })
  );
}

function openCreateCampModal() {
  openModal(
    "Schedule Donation Camp",
    `
    <form id="camp-form" class="form-grid">
      <div class="field field-span-2">
        <label for="cf-name">Camp Name *</label>
        <input id="cf-name" name="name" required placeholder="e.g. City Tech Park Blood Drive" />
      </div>
      <div class="field">
        <label for="cf-loc">Venue / Location *</label>
        <input id="cf-loc" name="location" required placeholder="Building A Atrium" />
      </div>
      <div class="field">
        <label for="cf-city">City *</label>
        <input id="cf-city" name="city" required />
      </div>
      <div class="field">
        <label for="cf-org">Organizer *</label>
        <input id="cf-org" name="organizer" required placeholder="Red Cross Youth Chapter" />
      </div>
      <div class="field">
        <label for="cf-date">Camp Date *</label>
        <input id="cf-date" name="camp_date" type="date" required value="${todayIso()}" />
      </div>
      <div class="field">
        <label for="cf-target">Target Units *</label>
        <input id="cf-target" name="target_units" type="number" min="5" max="2000" required value="50" />
      </div>
      <div class="field">
        <label for="cf-status">Initial Status</label>
        <select id="cf-status" name="status">
          <option value="Planned">Planned</option>
          <option value="Active">Active</option>
        </select>
      </div>
      <div id="camp-form-err" class="alert alert-danger field-span-2 hidden"></div>
      <div class="modal-footer field-span-2">
        <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
        <button type="submit" class="btn btn-primary">Schedule Camp</button>
      </div>
    </form>
    `
  );

  document.getElementById("camp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const payload = {
      name: form.name.value.trim(),
      location: form.location.value.trim(),
      city: form.city.value.trim(),
      organizer: form.organizer.value.trim(),
      camp_date: form.camp_date.value,
      target_units: Number(form.target_units.value),
      status: form.status.value,
    };
    try {
      await api("/api/camps", { method: "POST", body: JSON.stringify(payload) });
      showToast("Donation camp scheduled.", "success");
      closeModal();
      loadCurrentView();
    } catch (err) {
      const errBox = document.getElementById("camp-form-err");
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    }
  });
}

// --- Audit ---
async function loadAuditLogs() {
  const data = await api("/api/audit-logs?limit=120");
  const tbody = document.getElementById("audit-tbody");
  tbody.innerHTML = data.audit_logs.length
    ? data.audit_logs
        .map(
          (a) => `
        <tr>
          <td style="white-space:nowrap">${escapeHtml(a.created_at)}</td>
          <td><strong>${escapeHtml(a.actor_username)}</strong></td>
          <td><span class="pill pill-slate">${escapeHtml(a.action)}</span></td>
          <td>${escapeHtml(a.entity_type)}${a.entity_id ? ` #${a.entity_id}` : ""}</td>
          <td>${escapeHtml(a.summary)}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="muted">No audit entries yet.</td></tr>`;
}

// --- Event Wiring & Boot ---
window.closeModal = closeModal;

async function bootstrap() {
  document.querySelectorAll(".demo-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.getElementById("login-username").value = pill.dataset.user;
      document.getElementById("login-password").value = pill.dataset.pass;
    });
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errBox = document.getElementById("login-error");
    errBox.classList.add("hidden");
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: document.getElementById("login-username").value.trim(),
          password: document.getElementById("login-password").value,
        }),
      });
      setAuthenticatedUser(res.user);
      switchView("dashboard");
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    }
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST", body: "{}" });
    setAuthenticatedUser(null);
  });

  document.querySelectorAll(".nav-item").forEach((btn) =>
    btn.addEventListener("click", () => switchView(btn.dataset.view))
  );
  document.querySelectorAll("[data-goto]").forEach((btn) =>
    btn.addEventListener("click", () => switchView(btn.dataset.goto))
  );

  document.getElementById("modal-close-btn").addEventListener("click", closeModal);
  document.getElementById("modal-backdrop").addEventListener("click", (e) => {
    if (e.target.id === "modal-backdrop") closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
  });

  // Action buttons
  document.getElementById("quick-register-donor-btn").addEventListener("click", () => openDonorFormModal());
  document.getElementById("donors-add-btn").addEventListener("click", () => openDonorFormModal());
  document.getElementById("quick-record-donation-btn").addEventListener("click", () => openRecordDonationModal());
  document.getElementById("donations-record-btn").addEventListener("click", () => openRecordDonationModal());
  document.getElementById("requests-add-btn").addEventListener("click", () => openCreateRequestModal());
  document.getElementById("camps-add-btn").addEventListener("click", () => openCreateCampModal());
  document.getElementById("dash-expire-scan-btn").addEventListener("click", runExpiryScan);
  document.getElementById("inventory-expire-scan-btn").addEventListener("click", runExpiryScan);
  document.getElementById("audit-refresh-btn").addEventListener("click", loadAuditLogs);

  // Filters
  document.getElementById("donor-search").addEventListener("input", loadDonors);
  ["donor-group-filter", "donor-eligibility-filter"].forEach((id) =>
    document.getElementById(id).addEventListener("change", loadDonors)
  );
  [
    "unit-group-filter",
    "unit-component-filter",
    "unit-status-filter",
    "unit-screening-filter",
    "unit-expiring-filter",
  ].forEach((id) => document.getElementById(id).addEventListener("change", loadInventory));
  ["req-status-filter", "req-urgency-filter", "req-group-filter"].forEach((id) =>
    document.getElementById(id).addEventListener("change", loadRequests)
  );

  try {
    const [meta, me] = await Promise.all([api("/api/meta"), api("/api/auth/me")]);
    state.meta = meta;
    initFilterMetadata();
    if (me.user) {
      setAuthenticatedUser(me.user);
      switchView("dashboard");
    } else {
      setAuthenticatedUser(null);
    }
  } catch (err) {
    showToast(err.message, "error");
    setAuthenticatedUser(null);
  }
}

document.addEventListener("DOMContentLoaded", bootstrap);
