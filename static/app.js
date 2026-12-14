const state = {
  parts: [],
  jobs: [],
  suppliers: [],
  trialBalance: null,
};

const fmtMoney = (val) =>
  "Rs. " +
  Number(val || 0).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

const fmtQty = (val) => Number(val || 0).toFixed(3).replace(/\.?0+$/, "");

const esc = (str) =>
  String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

function showToast(message, type = "success") {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.className =
    "fixed top-5 right-5 z-50 max-w-md rounded-lg px-4 py-3 text-sm font-medium shadow-lg " +
    (type === "error"
      ? "bg-red-600 text-white"
      : "bg-emerald-600 text-white");
  el.classList.remove("hidden");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.classList.add("hidden"), 4500);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join(", ")
      : data.detail || `Request failed (${res.status})`;
    throw new Error(detail);
  }
  return data;
}

function switchTab(tab) {
  ["inventory", "jobs", "ledger"].forEach((t) => {
    document.getElementById(`tab-${t}`).classList.toggle("hidden", t !== tab);
    const btn = document.getElementById(`tab-btn-${t}`);
    if (t === tab) {
      btn.className =
        "pb-3 text-sm font-semibold border-b-2 border-indigo-600 text-indigo-600";
    } else {
      btn.className =
        "pb-3 text-sm font-medium border-b-2 border-transparent text-slate-500 hover:text-slate-800";
    }
  });
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

function openReceiveModal() {
  if (state.suppliers.length === 0) {
    showToast("Add a supplier first before receiving a bill.", "error");
    return openModal("modal-supplier");
  }
  if (state.parts.length === 0) {
    showToast("Add a part SKU first before receiving stock.", "error");
    return openModal("modal-part");
  }
  document.getElementById("receive-date").value = new Date().toISOString().slice(0, 10);
  document.getElementById("receive-inv-num").value = `INV-${Math.floor(1000 + Math.random() * 9000)}`;
  document.getElementById("receive-supplier").innerHTML = state.suppliers
    .map((s) => `<option value="${s.id}">${esc(s.name)} (${s.credit_days}d credit)</option>`)
    .join("");
  document.getElementById("receive-part").innerHTML = state.parts
    .map((p) => `<option value="${p.id}">[${esc(p.sku)}] ${esc(p.canonical_name)}</option>`)
    .join("");
  openModal("modal-receive");
}

function openConsumeModal(jobId, jobNumber) {
  document.getElementById("consume-job-id").value = jobId;
  document.getElementById("consume-job-label").textContent = jobNumber;
  document.getElementById("consume-part").innerHTML = state.parts
    .map(
      (p) =>
        `<option value="${p.id}">[${esc(p.sku)}] ${esc(p.canonical_name)} — ${fmtQty(
          p.stock_on_hand
        )} ${esc(p.unit)} on hand</option>`
    )
    .join("");
  suggestSellPrice();
  openModal("modal-consume");
}

function suggestSellPrice() {
  const partId = document.getElementById("consume-part").value;
  const part = state.parts.find((p) => p.id === partId);
  if (!part) return;
  const cost = Number(part.weighted_avg_cost || 0);
  const markup = Number(part.default_markup_pct || 0);
  const suggested = cost > 0 ? (cost * (1 + markup / 100)).toFixed(2) : "";
  document.getElementById("consume-sell-price").value = suggested;
}

function openCloseJobModal(jobId, jobNumber, laborCharge) {
  document.getElementById("close-job-id").value = jobId;
  document.getElementById("close-job-label").textContent = jobNumber;
  document.getElementById("close-job-labor").value = Number(laborCharge || 0).toFixed(2);
  openModal("modal-close-job");
}

async function loadAll() {
  try {
    const [parts, jobs, suppliers, trialBalance] = await Promise.all([
      api("/parts"),
      api("/jobs"),
      api("/suppliers"),
      api("/reports/trial-balance"),
    ]);
    state.parts = parts;
    state.jobs = jobs;
    state.suppliers = suppliers;
    state.trialBalance = trialBalance;

    renderKPIs();
    renderParts();
    renderJobs();
    renderTrialBalance();
  } catch (err) {
    showToast(`Failed to load dashboard: ${err.message}`, "error");
  }
}

function renderKPIs() {
  const lowCount = state.parts.filter(
    (p) => Number(p.stock_on_hand) <= Number(p.reorder_level)
  ).length;

  const invValue = state.parts.reduce(
    (sum, p) => sum + Number(p.stock_on_hand) * Number(p.weighted_avg_cost),
    0
  );

  const openJobs = state.jobs.filter(
    (j) => j.status === "OPEN" || j.status === "IN_PROGRESS"
  ).length;
  const closedJobs = state.jobs.filter((j) => j.status === "INVOICED").length;

  document.getElementById("kpi-skus").textContent = state.parts.length;
  const lowEl = document.getElementById("kpi-low-stock");
  lowEl.textContent = lowCount > 0 ? `${lowCount} SKU(s) at/below reorder level` : "All SKUs well stocked";
  lowEl.className = lowCount > 0 ? "mt-1 text-xs font-medium text-amber-600" : "mt-1 text-xs text-emerald-600";

  document.getElementById("kpi-inv-value").textContent = fmtMoney(invValue);
  document.getElementById("kpi-open-jobs").textContent = openJobs;
  document.getElementById("kpi-closed-jobs").textContent = `${closedJobs} invoiced job(s)`;

  const tb = state.trialBalance;
  const badge = document.getElementById("kpi-ledger-badge");
  if (tb && tb.is_balanced) {
    badge.textContent = "BALANCED";
    badge.className = "inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold bg-emerald-100 text-emerald-800";
  } else {
    badge.textContent = "IMBALANCED";
    badge.className = "inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold bg-red-100 text-red-800";
  }
  document.getElementById("kpi-ledger-total").textContent = tb
    ? `Total: ${fmtMoney(tb.grand_total_debit)}`
    : "—";
}

function renderParts() {
  const tbody = document.getElementById("parts-tbody");
  if (!state.parts.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="px-4 py-8 text-center text-slate-400">No parts in catalog yet.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.parts
    .map((p) => {
      const stock = Number(p.stock_on_hand);
      const reorder = Number(p.reorder_level);
      const isOut = stock <= 0;
      const isLow = stock > 0 && stock <= reorder;

      const statusBadge = isOut
        ? `<span class="rounded-full bg-red-100 text-red-700 px-2.5 py-0.5 text-xs font-semibold">Out of Stock</span>`
        : isLow
        ? `<span class="rounded-full bg-amber-100 text-amber-800 px-2.5 py-0.5 text-xs font-semibold">Low Stock</span>`
        : `<span class="rounded-full bg-emerald-100 text-emerald-800 px-2.5 py-0.5 text-xs font-semibold">Healthy</span>`;

      return `
        <tr class="hover:bg-slate-50">
          <td class="px-4 py-3 font-mono text-xs font-semibold text-indigo-700">${esc(p.sku)}</td>
          <td class="px-4 py-3">
            <div class="font-medium text-slate-900">${esc(p.canonical_name)}</div>
            ${p.vehicle_compatibility ? `<div class="text-xs text-slate-400">${esc(p.vehicle_compatibility)}</div>` : ""}
          </td>
          <td class="px-4 py-3 text-slate-600">${esc(p.category)}</td>
          <td class="px-4 py-3 text-right font-semibold text-slate-900">${fmtQty(p.stock_on_hand)} <span class="text-xs font-normal text-slate-400">${esc(p.unit)}</span></td>
          <td class="px-4 py-3 text-right text-slate-500">${fmtQty(p.reorder_level)}</td>
          <td class="px-4 py-3 text-right font-medium text-slate-800">${fmtMoney(p.weighted_avg_cost)}</td>
          <td class="px-4 py-3 text-center">${statusBadge}</td>
        </tr>
      `;
    })
    .join("");
}

function renderJobs() {
  const grid = document.getElementById("jobs-grid");
  if (!state.jobs.length) {
    grid.innerHTML = `<div class="col-span-full bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-400">No repair jobs yet. Click "+ Open Repair Job" to create one.</div>`;
    return;
  }

  grid.innerHTML = state.jobs
    .map((j) => {
      const isOpen = j.status === "OPEN" || j.status === "IN_PROGRESS";
      const badge = isOpen
        ? `<span class="rounded-full bg-blue-100 text-blue-800 px-2.5 py-0.5 text-xs font-semibold">${esc(j.status)}</span>`
        : `<span class="rounded-full bg-emerald-100 text-emerald-800 px-2.5 py-0.5 text-xs font-semibold">${esc(j.status)}</span>`;

      return `
        <div class="bg-white rounded-xl border border-slate-200 p-5 shadow-sm flex flex-col justify-between gap-4">
          <div class="space-y-2">
            <div class="flex items-start justify-between gap-2">
              <div>
                <span class="font-mono text-xs font-bold text-indigo-600">${esc(j.job_number)}</span>
                <h3 class="text-sm font-semibold text-slate-900">${esc(j.vehicle_model)}</h3>
              </div>
              ${badge}
            </div>
            <div class="text-xs text-slate-600 space-y-1 pt-1">
              <div><span class="text-slate-400">Plate:</span> <span class="font-medium">${esc(j.vehicle_plate)}</span></div>
              <div><span class="text-slate-400">Customer:</span> ${esc(j.customer_name)}</div>
              <div><span class="text-slate-400">Labor Charge:</span> <span class="font-medium">${fmtMoney(j.labor_charge)}</span></div>
              ${j.notes ? `<div class="text-slate-500 italic pt-1">"${esc(j.notes)}"</div>` : ""}
            </div>
          </div>
          ${
            isOpen
              ? `<div class="flex gap-2 pt-2 border-t border-slate-100">
                  <button onclick="openConsumeModal('${j.id}', '${esc(j.job_number)}')" class="flex-1 px-3 py-2 rounded-lg border border-slate-300 hover:bg-slate-50 text-xs font-semibold text-slate-700">
                    + Install Part
                  </button>
                  <button onclick="openCloseJobModal('${j.id}', '${esc(j.job_number)}', '${j.labor_charge}')" class="flex-1 px-3 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white">
                    Close & Bill
                  </button>
                </div>`
              : `<div class="pt-2 border-t border-slate-100 text-xs text-slate-400">
                  Closed on ${j.closed_at ? new Date(j.closed_at).toLocaleDateString() : "—"}
                </div>`
          }
        </div>
      `;
    })
    .join("");
}

function renderTrialBalance() {
  const tb = state.trialBalance;
  if (!tb) return;

  const pill = document.getElementById("ledger-status-pill");
  if (tb.is_balanced) {
    pill.textContent = "Trial Balance Verified: Debits = Credits";
    pill.className = "inline-flex items-center rounded-full px-3 py-1 text-xs font-semibold bg-emerald-100 text-emerald-800";
  } else {
    pill.textContent = "Ledger Imbalance Detected";
    pill.className = "inline-flex items-center rounded-full px-3 py-1 text-xs font-semibold bg-red-100 text-red-800";
  }

  document.getElementById("ledger-tbody").innerHTML = tb.accounts
    .map(
      (a) => `
      <tr class="hover:bg-slate-50">
        <td class="px-4 py-3 font-mono text-xs font-semibold text-slate-600">${esc(a.code)}</td>
        <td class="px-4 py-3 font-medium text-slate-900">${esc(a.name)}</td>
        <td class="px-4 py-3">
          <span class="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">${esc(a.account_type)}</span>
        </td>
        <td class="px-4 py-3 text-right font-mono text-slate-800">${fmtMoney(a.total_debit)}</td>
        <td class="px-4 py-3 text-right font-mono text-slate-800">${fmtMoney(a.total_credit)}</td>
      </tr>
    `
    )
    .join("");

  document.getElementById("ledger-tfoot").innerHTML = `
    <tr>
      <td colspan="3" class="px-4 py-3 text-right uppercase text-xs tracking-wider text-slate-600">Grand Total</td>
      <td class="px-4 py-3 text-right font-mono">${fmtMoney(tb.grand_total_debit)}</td>
      <td class="px-4 py-3 text-right font-mono">${fmtMoney(tb.grand_total_credit)}</td>
    </tr>
  `;
}

document.getElementById("form-supplier").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    await api("/suppliers", {
      method: "POST",
      body: JSON.stringify({
        name: fd.get("name"),
        phone: fd.get("phone") || null,
        address: fd.get("address") || null,
        credit_days: Number(fd.get("credit_days") || 0),
      }),
    });
    e.target.reset();
    closeModal("modal-supplier");
    showToast("Supplier added successfully!");
    await loadAll();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("form-part").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    await api("/parts", {
      method: "POST",
      body: JSON.stringify({
        sku: String(fd.get("sku")).trim().toUpperCase(),
        canonical_name: fd.get("canonical_name"),
        category: fd.get("category"),
        vehicle_compatibility: fd.get("vehicle_compatibility") || null,
        unit: fd.get("unit"),
        reorder_level: fd.get("reorder_level"),
        default_markup_pct: fd.get("default_markup_pct"),
      }),
    });
    e.target.reset();
    closeModal("modal-part");
    showToast("New part SKU created!");
    await loadAll();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("form-receive").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const part = state.parts.find((p) => p.id === fd.get("part_id"));
  try {
    const invoice = await api("/invoices", {
      method: "POST",
      body: JSON.stringify({
        supplier_id: fd.get("supplier_id"),
        invoice_number: fd.get("invoice_number"),
        invoice_date: fd.get("invoice_date"),
        tax_amount: fd.get("tax_amount") || "0.00",
        items: [
          {
            part_id: fd.get("part_id"),
            raw_description: part ? part.canonical_name : "Purchased Part",
            quantity: fd.get("quantity"),
            unit_cost: fd.get("unit_cost"),
          },
        ],
      }),
    });

    await api(`/invoices/${invoice.id}/post`, {
      method: "POST",
      body: JSON.stringify({
        paid_from_account_code: fd.get("paid_from_account_code") || null,
      }),
    });

    e.target.reset();
    closeModal("modal-receive");
    showToast(`Bill #${invoice.invoice_number} posted to inventory & ledger!`);
    await loadAll();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("form-job").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    await api("/jobs", {
      method: "POST",
      body: JSON.stringify({
        job_number: String(fd.get("job_number")).trim().toUpperCase(),
        vehicle_plate: String(fd.get("vehicle_plate")).trim().toUpperCase(),
        vehicle_model: fd.get("vehicle_model"),
        customer_name: fd.get("customer_name"),
        labor_charge: fd.get("labor_charge") || "0.00",
        notes: fd.get("notes") || null,
      }),
    });
    e.target.reset();
    closeModal("modal-job");
    showToast("Repair job opened!");
    await loadAll();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("form-consume").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const jobId = fd.get("job_id");
  try {
    await api(`/jobs/${jobId}/consume-part`, {
      method: "POST",
      body: JSON.stringify({
        part_id: fd.get("part_id"),
        quantity: fd.get("quantity"),
        unit_sell_price: fd.get("unit_sell_price"),
        note: fd.get("note") || null,
      }),
    });
    e.target.reset();
    closeModal("modal-consume");
    showToast("Part installed & COGS posted!");
    await loadAll();
  } catch (err) {
    showToast(err.message, "error");
  }
});

document.getElementById("form-close-job").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const jobId = fd.get("job_id");
  try {
    const summary = await api(`/jobs/${jobId}/close`, {
      method: "POST",
      body: JSON.stringify({
        payment_account_code: fd.get("payment_account_code"),
        final_labor_charge: fd.get("final_labor_charge") || null,
      }),
    });
    closeModal("modal-close-job");
    document.getElementById("profit-body").innerHTML = `
      <div class="flex justify-between py-1"><span class="text-slate-500">Job Number</span><span class="font-mono font-semibold">${esc(summary.job_number)}</span></div>
      <div class="flex justify-between py-1"><span class="text-slate-500">Parts Billed</span><span>${fmtMoney(summary.parts_revenue)}</span></div>
      <div class="flex justify-between py-1"><span class="text-slate-500">Labor Revenue</span><span>${fmtMoney(summary.labor_revenue)}</span></div>
      <div class="flex justify-between py-1.5 border-t border-slate-200 font-semibold"><span>Total Billed</span><span>${fmtMoney(summary.total_billed)}</span></div>
      <div class="flex justify-between py-1 text-slate-600"><span>Parts COGS (Weighted Avg)</span><span>- ${fmtMoney(summary.parts_cogs)}</span></div>
      <div class="flex justify-between py-2 border-t border-slate-200 text-base font-bold text-emerald-700">
        <span>Gross Profit</span>
        <span>${fmtMoney(summary.gross_profit)} (${Number(summary.profit_margin_pct).toFixed(2)}%)</span>
      </div>
    `;
    openModal("modal-profit");
    await loadAll();
  } catch (err) {
    showToast(err.message, "error");
  }
});

loadAll();
