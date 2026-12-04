"use strict";

let latestState = null;

// ------------------------------------------------------------ alarm sound
// Two-tone siren made with the Web Audio API (no sound file needed). It plays
// while the cabinet reports alarmSounding (a CRITICAL/HIGH alarm that has not
// been silenced at the cabinet or acknowledged at the HMS).
const AlarmSound = {
  ctx: null,
  osc: null,
  gain: null,
  timer: null,
  high: false,

  unlock() {
    // Browsers only allow audio after the user has clicked on the page once.
    if (!this.ctx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      this.ctx = new Ctx();
    }
    if (this.ctx.state === "suspended") this.ctx.resume();
  },

  get playing() {
    return this.osc !== null;
  },

  start() {
    this.unlock();
    if (!this.ctx || this.osc) return;
    this.gain = this.ctx.createGain();
    this.gain.gain.value = 0.15;
    this.gain.connect(this.ctx.destination);
    this.osc = this.ctx.createOscillator();
    this.osc.type = "square";
    this.osc.frequency.value = 880;
    this.osc.connect(this.gain);
    this.osc.start();
    this.timer = setInterval(() => {
      this.high = !this.high;
      this.osc.frequency.setValueAtTime(this.high ? 660 : 880, this.ctx.currentTime);
    }, 400);
  },

  stop() {
    if (this.timer) clearInterval(this.timer);
    if (this.osc) {
      this.osc.stop();
      this.osc.disconnect();
      this.gain.disconnect();
    }
    this.osc = null;
    this.gain = null;
    this.timer = null;
  },

  update(sounding) {
    const row = document.getElementById("alarm-sound-row");
    const label = document.getElementById("alarm-sound-status");
    if (sounding) {
      this.start();
      row.classList.remove("hidden");
      const blocked = !this.ctx || this.ctx.state !== "running";
      label.textContent = blocked
        ? "ALARM - click anywhere on the page to enable sound"
        : "ALARM SOUNDING";
      label.classList.toggle("blocked", blocked);
    } else {
      this.stop();
      row.classList.add("hidden");
    }
  },
};

document.addEventListener("click", () => {
  AlarmSound.unlock();
  if (latestState) AlarmSound.update(!!latestState.alarmSounding);
}, true);

async function postJson(url, body) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  return resp.json();
}

function showFeedback(text, kind) {
  const el = document.getElementById("feedback");
  el.textContent = text;
  el.className = "feedback feedback-" + kind;
}

function formatUtcShort(isoStr) {
  if (!isoStr) return "-";
  return isoStr.replace("T", " ").replace(/\.\d+Z$/, "Z");
}

function renderState(s) {
  latestState = s;
  document.title = s.cabinetId + " - ADC";
  document.getElementById("cabinet-title").textContent = s.cabinetId;
  document.getElementById("seq-num").textContent = s.seq;
  document.getElementById("queue-len").textContent = s.queueLength;
  document.getElementById("hms-url").textContent = s.hmsUrl;

  // Connection badge
  const connEl = document.getElementById("conn-badge");
  connEl.textContent = s.connectionStatus;
  if (s.connectionStatus === "connected") {
    connEl.className = "badge badge-ok";
  } else if (s.connectionStatus === "reconnecting") {
    connEl.className = "badge badge-warn";
  } else {
    connEl.className = "badge badge-danger";
  }

  // HMS-mapped status badge
  const statusEl = document.getElementById("status-badge");
  statusEl.textContent = "HMS: " + s.hmsMappedStatus;
  if (s.hmsMappedStatus === "Online") {
    statusEl.className = "badge badge-ok";
  } else if (s.hmsMappedStatus === "Maintenance") {
    statusEl.className = "badge badge-warn";
  } else {
    statusEl.className = "badge badge-danger";
  }

  // ADC mode badge
  const modeEl = document.getElementById("mode-badge");
  modeEl.textContent = "Mode: " + s.mode + (s.mode === "Fault" && s.compartmentsLocked ? " (all compartments LOCKED)" : "");
  modeEl.className = "badge " + (s.mode === "Fault" ? "badge-danger" : "badge-neutral");

  // Link toggle button
  const linkBtn = document.getElementById("link-toggle-btn");
  if (s.linkUp) {
    linkBtn.textContent = "Unplug Link (Go Offline)";
    linkBtn.className = "btn btn-warning btn-lg";
  } else {
    linkBtn.textContent = "Plug In Link (Reconnect & Replay)";
    linkBtn.className = "btn btn-primary btn-lg";
  }

  // Login / Session view
  const loggedOutEl = document.getElementById("logged-out-view");
  const loggedInEl = document.getElementById("logged-in-view");
  const lockoutNote = document.getElementById("lockout-note");
  if (s.currentUser) {
    loggedOutEl.classList.add("hidden");
    loggedInEl.classList.remove("hidden");
    document.getElementById("user-id").textContent = s.currentUser.userId || "-";
    document.getElementById("user-badge").textContent = s.currentUser.badgeId || "-";
    document.getElementById("user-role").textContent = s.currentUser.role || "-";
    document.getElementById("user-source").textContent = s.currentUser.decidedBy || "-";
  } else {
    loggedOutEl.classList.remove("hidden");
    loggedInEl.classList.add("hidden");
    if (s.lockedOut) {
      lockoutNote.classList.remove("hidden");
      lockoutNote.textContent = "Locked out after 3 failed logins (" + s.lockoutRemainingS + " s remaining).";
    } else {
      lockoutNote.classList.add("hidden");
    }
  }

  // Active alarms (sound + visual)
  AlarmSound.update(!!s.alarmSounding);
  const alarmsSec = document.getElementById("alarms-section");
  const alarmsList = document.getElementById("alarms-list");
  if (s.activeAlarms && s.activeAlarms.length > 0) {
    alarmsSec.classList.remove("hidden");
    alarmsList.innerHTML = "";
    for (const a of s.activeAlarms) {
      const div = document.createElement("div");
      div.className = "alarm-item" + (a.severity === "LOW" ? " alarm-low" : "");
      let html = "<strong>" + a.alarmType + "</strong> (" + a.severity + ") - ID: " + a.alarmId;
      if (a.compartmentId) {
        html += " - Compartment " + a.compartmentId;
      }
      if (a.acknowledged) {
        html += '<span class="alarm-ack-tag">ACK by ' + (a.acknowledgedBy || "Operator") +
                " - sound silenced, visual alert active</span>";
      }
      div.innerHTML = html;
      alarmsList.appendChild(div);
    }
  } else {
    alarmsSec.classList.add("hidden");
  }

  // Orders table
  const metaEl = document.getElementById("schedule-meta");
  if (s.sync && s.sync.scheduleVersion !== null) {
    const cfg = s.sync.config || {};
    metaEl.textContent =
      "Schedule v" + s.sync.scheduleVersion +
      " | Window: -" + (cfg.doseWindowBeforeMin ?? 15) + "m / +" + (cfg.doseWindowAfterMin ?? 30) + "m" +
      " | Stale after: " + (cfg.staleAfterH ?? 24) + "h";
  } else {
    metaEl.textContent = "Waiting for SCHEDULE_SYNC...";
  }

  const ordersBody = document.getElementById("orders-body");
  ordersBody.innerHTML = "";
  if (!s.orders || s.orders.length === 0) {
    ordersBody.innerHTML = '<tr><td colspan="7" class="empty-cell">No orders synced yet.</td></tr>';
  } else {
    for (const o of s.orders) {
      const tr = document.createElement("tr");
      if (o.dueNow) tr.className = "due-row";

      let statusPill = "pill-gray";
      if (o.status === "APPROVED") statusPill = "pill-green";
      else if (o.status === "PENDING") statusPill = "pill-yellow";
      else if (o.status === "CANCELLED" || o.status === "SUPERSEDED") statusPill = "pill-red";

      let winPill = o.inWindow ? "pill-green" : "pill-gray";

      tr.innerHTML =
        "<td><strong>" + o.orderId + "</strong></td>" +
        "<td>" + o.patientId + "</td>" +
        "<td>" + o.medication + " (" + o.dose + ")</td>" +
        "<td>" + o.compartmentId + "</td>" +
        "<td>" + formatUtcShort(o.scheduledTime) + "</td>" +
        '<td><span class="pill ' + statusPill + '">' + o.status + '</span> ' +
        '<span class="pill ' + winPill + '">' + o.windowLabel + "</span></td>" +
        '<td><button type="button" class="btn ' + (o.dueNow ? "btn-success" : "btn-primary") +
        ' btn-sm dispense-btn" data-order="' + o.orderId + '" data-comp="' + o.compartmentId +
        '">Dispense</button></td>';
      ordersBody.appendChild(tr);
    }
    for (const btn of ordersBody.querySelectorAll(".dispense-btn")) {
      btn.addEventListener("click", async () => {
        const orderId = btn.getAttribute("data-order");
        const comp = btn.getAttribute("data-comp");
        const res = await postJson("/api/dispense", { orderId, compartmentId: comp });
        if (res.state) renderState(res.state);
        if (res.result === "ALLOW") {
          showFeedback(
            "DISPENSE ALLOW: " + orderId + " (" + res.medication + " from " + res.compartmentId +
            ") - decided by " + res.decidedBy + ". Remaining: " + res.remainingQuantity,
            "ok"
          );
        } else {
          showFeedback(
            "DISPENSE DENY: " + orderId + " - " + (res.reason || "DENY") +
            (res.message ? " (" + res.message + ")" : "") +
            (res.decidedBy ? " [decided by " + res.decidedBy + "]" : ""),
            "err"
          );
        }
      });
    }
  }

  // Inventory table
  const lowPct = (s.sync && s.sync.config && s.sync.config.lowStockPct) || 20;
  document.getElementById("low-stock-meta").textContent = "Low stock threshold: < " + lowPct + "%";

  const invBody = document.getElementById("inventory-body");
  invBody.innerHTML = "";
  for (const item of s.inventory || []) {
    const tr = document.createElement("tr");
    if (item.lowStock) tr.className = "low-stock-row";
    const lowTag = item.lowStock ? ' <span class="pill pill-red">LOW STOCK</span>' : "";
    tr.innerHTML =
      "<td><strong>" + item.compartmentId + "</strong></td>" +
      "<td>" + item.medication + " (" + item.dose + ")</td>" +
      "<td><strong>" + item.quantity + "</strong> / " + item.capacity + " (" + item.pct + "%)" + lowTag + "</td>" +
      '<td class="stock-actions">' +
      '<button type="button" class="btn btn-success btn-sm restock-full-btn" data-comp="' + item.compartmentId + '">Restock to ' + item.capacity + "</button>" +
      '<button type="button" class="btn btn-primary btn-sm restock-add-btn" data-comp="' + item.compartmentId + '">+10</button>' +
      '<button type="button" class="btn btn-secondary btn-sm restock-low-btn" data-comp="' + item.compartmentId + '">Set to 5</button>' +
      "</td>";
    invBody.appendChild(tr);
  }
  for (const btn of invBody.querySelectorAll(".restock-full-btn")) {
    btn.addEventListener("click", async () => {
      const comp = btn.getAttribute("data-comp");
      const res = await postJson("/api/restock", { compartmentId: comp });
      if (res.state) renderState(res.state);
      showFeedback("Restocked " + comp + " to " + res.quantity + "/" + res.capacity + ".", "ok");
    });
  }
  for (const btn of invBody.querySelectorAll(".restock-add-btn")) {
    btn.addEventListener("click", async () => {
      const comp = btn.getAttribute("data-comp");
      const res = await postJson("/api/restock", { compartmentId: comp, delta: 10 });
      if (res.state) renderState(res.state);
      showFeedback("Restocked " + comp + " to " + res.quantity + "/" + res.capacity + ".", "ok");
    });
  }
  for (const btn of invBody.querySelectorAll(".restock-low-btn")) {
    btn.addEventListener("click", async () => {
      const comp = btn.getAttribute("data-comp");
      const res = await postJson("/api/restock", { compartmentId: comp, quantity: 5 });
      if (res.state) renderState(res.state);
      showFeedback("Updated " + comp + " to " + res.quantity + "/" + res.capacity + ".", "info");
    });
  }

  // Activity log
  const logEl = document.getElementById("activity-log");
  logEl.innerHTML = "";
  for (const entry of s.activity || []) {
    const line = document.createElement("div");
    line.className = "log-line";
    line.textContent = "[" + formatUtcShort(entry.ts) + "] [" + entry.category + "] " + entry.message;
    logEl.appendChild(line);
  }
}

async function pollState() {
  try {
    const resp = await fetch("/api/state");
    if (resp.ok) {
      const data = await resp.json();
      renderState(data);
    }
  } catch (err) {
    // Ignore transient poll errors while server restarts
  }
}

document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const badgeId = document.getElementById("badge-input").value;
  const pin = document.getElementById("pin-input").value;
  const res = await postJson("/api/login", { badgeId, pin });
  if (res.state) renderState(res.state);
  if (res.result === "ALLOW") {
    showFeedback("LOGIN ALLOW: " + res.userId + " (" + res.role + ") via " + res.decidedBy, "ok");
  } else {
    showFeedback("LOGIN DENY: " + (res.message || res.reason), "err");
  }
});

document.getElementById("logout-btn").addEventListener("click", async () => {
  const res = await postJson("/api/logout", {});
  if (res.state) renderState(res.state);
  showFeedback("Logged out.", "info");
});

document.getElementById("link-toggle-btn").addEventListener("click", async () => {
  const wantUp = latestState ? !latestState.linkUp : false;
  const res = await postJson("/api/link", { up: wantUp });
  if (res.state) renderState(res.state);
  showFeedback(
    wantUp
      ? "Link restored. Reconnecting and replaying queued messages."
      : "Link dropped (unplugged). Heartbeats stopped and events will queue.",
    wantUp ? "ok" : "info"
  );
});

document.getElementById("report-fault-btn").addEventListener("click", async () => {
  const alarmType = document.getElementById("fault-type").value;
  const compartmentId = document.getElementById("fault-comp").value || null;
  const res = await postJson("/api/fault", { alarmType, compartmentId });
  if (res.state) renderState(res.state);
  if (res.ok) {
    showFeedback("Fault raised: " + alarmType + " (" + res.alarm.alarmId + "). Cabinet in Fault mode, compartments locked.", "err");
  } else {
    showFeedback("Could not raise fault: " + res.error, "err");
  }
});

document.getElementById("repair-btn").addEventListener("click", async () => {
  const res = await postJson("/api/repair", {});
  if (res.state) renderState(res.state);
  showFeedback(
    "Repair complete: Maintenance -> Self-test passed -> Cleared " +
    (res.clearedAlarms ? res.clearedAlarms.length : 0) + " fault alarm(s) -> Normal.",
    "ok"
  );
});

document.getElementById("return-btn").addEventListener("click", async () => {
  const compartmentId = document.getElementById("return-comp").value;
  const quantity = parseInt(document.getElementById("return-qty").value, 10) || 1;
  const res = await postJson("/api/return", { compartmentId, quantity, action: "RETURN" });
  if (res.state) renderState(res.state);
  if (res.ok) {
    showFeedback("Returned " + quantity + " to " + compartmentId + " (now " + res.quantity + ").", "ok");
  } else {
    showFeedback(res.error || "Return failed.", "err");
  }
});

document.getElementById("waste-btn").addEventListener("click", async () => {
  const compartmentId = document.getElementById("return-comp").value;
  const quantity = parseInt(document.getElementById("return-qty").value, 10) || 1;
  const res = await postJson("/api/return", { compartmentId, quantity, action: "WASTE" });
  if (res.state) renderState(res.state);
  if (res.ok) {
    showFeedback("Recorded waste of " + quantity + " from " + compartmentId + " (now " + res.quantity + ").", "info");
  } else {
    showFeedback(res.error || "Waste failed.", "err");
  }
});

document.getElementById("silence-btn").addEventListener("click", async () => {
  const res = await postJson("/api/silence", {});
  if (res.state) renderState(res.state);
  showFeedback("Alarm sound silenced. The visual alert stays until the fault is repaired.", "info");
});

pollState();
setInterval(pollState, 1000);
