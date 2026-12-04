// DashboardView client. Polls the HMS every second (inside the 2 s display deadline).
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (t) => (t ? new Date(t).toLocaleTimeString([], { hour12: false }) : "");
const ICON = { Online: "✔", Maintenance: "🔧", Fault: "✖", Offline: "⏻" };
const POLL_MS = 1000;

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json" } });
  if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || res.statusText); }
  return res.json();
}

async function refresh() {
  let s, events;
  try { [s, events] = await Promise.all([api("/api/state"), api("/api/events")]); } catch { return; }
  renderCabinets(s.cabinets); renderAlarms(s.alarms); renderEvents(events);
  const critical = s.alarms.filter((a) => a.severity === "CRITICAL" && a.state === "RAISED");
  $("banner").hidden = critical.length === 0;
  $("banner").textContent = critical.map((a) => `CRITICAL: ${a.alarm_type} at ${a.cabinet_id}`).join("  ·  ");
  critical.length ? startSound() : stopSound();
}

function renderCabinets(cabs) {
  const by = (st) => cabs.filter((c) => c.status === st).length;
  $("summary").innerHTML = ["Online", "Maintenance", "Fault", "Offline"].map((st) => `<div><b>${by(st)}</b>${ICON[st]} ${st}</div>`).join("");
  $("cabinets").innerHTML = cabs.map((c) => {
    const notes = [];
    if (c.neverConnected) notes.push(`<li class="badnote">Never connected</li>`);
    else notes.push(`<li>Last heard ${c.lastHeardS ?? "?"} s ago</li>`);
    if (c.dataStale && !c.neverConnected) notes.push(`<li class="note">Data may be out of date${c.queueLength ? ` (${c.queueLength} queued)` : ""}</li>`);
    if (c.activeAlarms) notes.push(`<li class="badnote">${c.activeAlarms} active alarm(s)</li>`);
    if (c.lowStock && c.lowStock.length) notes.push(`<li class="note">Low stock: ${esc(c.lowStock.join(", "))} (pharmacy)</li>`);
    return `<article class="cab s-${c.status}"><h3>${esc(c.cabinetId)} <span class="pill">${ICON[c.status]} ${c.status}</span></h3>
      <div class="loc">${esc(c.location)}</div><ul>${notes.join("")}</ul></article>`;
  }).join("");
}

function renderAlarms(alarms) {
  $("alarm-rows").innerHTML = alarms.map((a) => `<tr><td class="sev-${a.severity}">${a.severity}</td><td>${esc(a.cabinet_id)}</td>
    <td>${esc(a.alarm_type)}${a.compartment_id ? " (" + esc(a.compartment_id) + ")" : ""}${a.alarm_type === "AUTH_LOCKOUT" ? " (security)" : a.alarm_type === "LOW_STOCK" ? " (pharmacy)" : ""}</td><td>${fmt(a.raised_at)}</td>
    <td>${a.state}${a.acknowledged_by ? " by " + esc(a.acknowledged_by) : ""}</td><td>${esc(a.notified.join(", "))}</td>
    <td>${a.state === "RAISED" ? `<button data-ack="${esc(a.alarm_id)}">Acknowledge</button>` : ""}</td></tr>`).join("")
    || `<tr><td colspan="7" class="muted">No active alarms</td></tr>`;
  $("alarm-rows").querySelectorAll("[data-ack]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/api/alarms/${encodeURIComponent(b.dataset.ack)}/ack`,
      { method: "POST", body: JSON.stringify({ user: $("operator").value || "Charge nurse" }) }).catch(() => {});
    refresh();
  }));
}

function renderEvents(rows) {
  $("event-rows").innerHTML = rows.map((e) => `<tr><td>${fmt(e.time)}</td><td>${fmt(e.receivedAt)}</td><td>${esc(e.cabinetId || "")}</td>
    <td>${e.seq ?? ""}</td><td>${esc(e.type)}</td><td><code>${esc(JSON.stringify(e.payload))}</code></td></tr>`).join("")
    || `<tr><td colspan="6" class="muted">No events yet</td></tr>`;
}

// ---------------------------------------------------------------- alarm sound
// Browsers only allow sound after a click, so the operator turns it on once.
let audio = null, osc = null;
$("sound").addEventListener("click", () => {
  audio = audio || new (window.AudioContext || window.webkitAudioContext)();
  $("sound").textContent = "Sound on"; $("sound").disabled = true;
});
function startSound() {
  if (osc || !audio) return;
  osc = audio.createOscillator(); const gain = audio.createGain();
  osc.frequency.value = 880; gain.gain.value = 0.05;
  osc.connect(gain).connect(audio.destination); osc.start();
  const g = gain.gain; let on = true;
  osc._timer = setInterval(() => { on = !on; g.value = on ? 0.05 : 0; }, 400);
}
function stopSound() { if (osc) { clearInterval(osc._timer); osc.stop(); osc = null; } }

setInterval(refresh, POLL_MS); refresh();
