/* NAS — interface administrateur */
"use strict";

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const fmtSize = (n) => {
  const u = ["o", "Ko", "Mo", "Go", "To"]; let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return n.toFixed(n < 10 && i > 0 ? 1 : 0) + " " + u[i];
};
const fmtDate = (ts) => new Date(ts * 1000).toLocaleString("fr-FR");

async function api(url, opts = {}) {
  if (opts.json) {
    opts.body = JSON.stringify(opts.json);
    opts.headers = { "Content-Type": "application/json" };
    delete opts.json;
  }
  const r = await fetch(url, opts);
  let data = {};
  try { data = await r.json(); } catch (e) { /* ignore */ }
  if (!r.ok) { toast(data.message || data.error || "Erreur " + r.status, "error"); throw new Error("api"); }
  return data;
}
function toast(msg, kind = "info", ms = 6000) {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), ms);
}

async function loadUsers() {
  const data = await api("/api/admin/users");
  const rows = $("#userRows");
  rows.innerHTML = "";
  for (const u of data.users) {
    const rem = u.quota_bytes - u.used_bytes;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><b>${u.username}</b>${u.is_admin ? " 👑" : ""}</td>
      <td><input type="number" step="0.5" min="0" value="${(u.quota_bytes / 1024 ** 3).toFixed(1)}" data-quota="${u.id}" style="width:80px"></td>
      <td>${fmtSize(u.used_bytes)}</td>
      <td style="color:${rem < 0 ? "var(--err)" : ""}">${fmtSize(rem)}</td>
      <td>${u.is_admin ? "oui" : "non"}</td>
      <td>
        <button onclick="saveQuota(${u.id})">💾 Quota</button>
        <button onclick="recalc(${u.id})">🔄 Recalculer</button>
        <button onclick="resetPwd(${u.id}, '${u.username}')">🔑</button>
        <button onclick="toggleAdmin(${u.id}, ${u.is_admin ? 0 : 1})">👑</button>
        <button class="danger" onclick="delUser(${u.id}, '${u.username}')">🗑️</button>
      </td>`;
    rows.appendChild(tr);
  }
}
async function saveQuota(id) {
  const v = document.querySelector(`[data-quota="${id}"]`).value;
  await api("/api/admin/users/" + id, { method: "POST", json: { quota_gb: +v } });
  toast("Quota mis à jour (peut devenir négatif pour l'utilisateur)", "success");
  loadUsers();
}
async function recalc(id) {
  const d = await api("/api/admin/recalc_quota/" + id, { method: "POST" });
  toast("Espace recalculé : " + fmtSize(d.used_bytes), "success");
  loadUsers();
}
async function resetPwd(id, name) {
  const p = prompt("Nouveau mot de passe pour " + name + " :");
  if (!p) return;
  await api("/api/admin/users/" + id, { method: "POST", json: { password: p } });
  toast("Mot de passe changé", "success");
}
async function toggleAdmin(id, val) {
  await api("/api/admin/users/" + id, { method: "POST", json: { is_admin: !!val } });
  loadUsers();
}
async function delUser(id, name) {
  if (!confirm("Supprimer le compte " + name + " ? (les fichiers restent sur le disque)")) return;
  await api("/api/admin/users/" + id + "/delete", { method: "POST" });
  loadUsers();
}

async function loadSettings() {
  const s = await api("/api/admin/settings");
  const f = $("#settingsForm");
  f.inactivity_minutes.value = s.inactivity_minutes;
  f.window_start.value = s.window_start;
  f.window_end.value = s.window_end;
  f.esp32_url.value = s.esp32_url || "";
  f.esp32_token.value = s.esp32_token || "";
  f.esp32_admin_pass.value = s.esp32_admin_pass || "";
  f.disk_margin_mb.value = s.disk_margin_mb || "500";
  f.trash_days.value = s.trash_days != null ? s.trash_days : "30";
  f.weather_lat.value = s.weather_lat || "";
  f.weather_lon.value = s.weather_lon || "";
  f.weather_city.value = s.weather_city || "";
  $("#ytdlpVersion").textContent = s.ytdlp_version ? `(v${s.ytdlp_version})` : "(absent)";
  const b = $("#btnUpdateYtdlp");
  b.disabled = !!s.update_running;
  b.title = s.update_running ? "Mise à jour déjà en file/en cours" : "Tâche prioritaire : passe devant toute la file";
  if (s.disk_free) {
    $("#diskInfo").textContent =
      `Disque : ${fmtSize(s.disk_free.total_bytes - s.disk_free.free_bytes)} utilisés sur ` +
      `${fmtSize(s.disk_free.total_bytes)} (libre : ${fmtSize(s.disk_free.free_bytes)})`;
  }
}

async function loadAdminTasks() {
  const data = await api("/api/admin/tasks");
  const rows = $("#adminTaskRows");
  rows.innerHTML = "";
  $("#btnPauseTasks").disabled = false;
  for (const t of data.tasks) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${t.id}</td><td>${t.username}</td><td>${t.kind}</td>
      <td>${t.status}</td><td>${t.progress ? t.progress.toFixed(0) + "%" : "—"}</td>`;
    rows.appendChild(tr);
  }
  if (!data.ffmpeg) toast("⚠️ ffmpeg est introuvable sur ce serveur : les tâches échoueront.", "error", 15000);
}

async function loadActivity() {
  const data = await api("/api/admin/activity");
  $("#activityRows").innerHTML = data.activity.map(a =>
    `<tr><td>${fmtDate(a.ts)}</td><td>${a.username || "système"}</td>
     <td>${a.action}</td><td class="muted">${a.detail || ""}</td></tr>`).join("");
}

async function loadSysUpdate() {
  try {
    const d = await api("/api/admin/sysupdate/status");
    const bits = [];
    if (d.last) bits.push("Dernière mise à jour : " + d.last);
    bits.push(d.pio ? "platformio ✓" : "platformio absent (flash ESP32 sauté)");
    bits.push(d.usb ? ("ESP32 détecté en USB (" + d.usb_port + ") ✓") : "pas de carte USB");
    if (d.running) bits.push("⚠️ Mise à jour déjà en file/en cours");
    $("#sysMsg").textContent = bits.join(" — ");
  } catch (e) { /* silencieux */ }
}

let termId = null, termOffset = 0, termTimer = null;

async function termOpen() {
  const d = await api("/api/admin/terminal/open", { method: "POST" });
  termId = d.id; termOffset = 0;
  const pre = $("#termOut");
  pre.textContent = ""; pre.classList.remove("hidden");
  $("#termIn").classList.remove("hidden");
  $("#termIn").focus();
  $("#btnTermOpen").textContent = "✖ Fermer le terminal";
  termTimer = setInterval(termPoll, 700);
}
async function termPoll() {
  if (termId === null) return;
  try {
    const d = await api("/api/admin/terminal/read?id=" + termId + "&offset=" + termOffset);
    if (d.data) {
      const pre = $("#termOut");
      pre.textContent += d.data;
      pre.scrollTop = pre.scrollHeight;
    }
    termOffset = d.offset;
    if (!d.alive) { termStop(); toast("Terminal fermé.", "info"); }
  } catch (e) { termStop(); }
}
function termStop() {
  if (termTimer) { clearInterval(termTimer); termTimer = null; }
  const id = termId;
  termId = null;
  if (id !== null) api("/api/admin/terminal/close", { method: "POST", json: { id } }).catch(() => {});
  $("#btnTermOpen").textContent = "💻 Ouvrir le terminal";
}
function termSend() {
  const input = $("#termIn");
  const line = input.value;
  input.value = "";
  if (termId === null) return;
  api("/api/admin/terminal/write", { method: "POST", json: { id: termId, data: line + "\n" } }).catch(() => {});
}

async function powerAction(action, msg) {
  const d = await api("/api/admin/power", { method: "POST", json: { action } });
  $("#adminPowerMsg").textContent = msg || d.note || (d.ok ? "OK" : "Échec (ESP32 injoignable ?)");
  toast($("#adminPowerMsg").textContent, d.ok === false ? "error" : "success");
}

document.addEventListener("DOMContentLoaded", () => {
  // branchement défensif : si un élément manque (vieux cache HTML/JS mixte),
  // les autres boutons continuent de fonctionner au lieu de tout casser
  const on = (sel, ev, fn) => { const el = $(sel); if (el) el[ev] = fn; };
  loadUsers().catch(() => {}); loadSettings().catch(() => {});
  loadAdminTasks().catch(() => {}); loadActivity().catch(() => {});
  loadSysUpdate();

  on("#createUser", "onsubmit", async (e) => {
    e.preventDefault();
    const f = e.target;
    await api("/api/admin/users", { method: "POST", json: {
      username: f.username.value, password: f.password.value,
      quota_gb: +f.quota_gb.value, is_admin: f.is_admin.checked } });
    toast("Compte créé", "success");
    f.reset(); loadUsers();
  });
  on("#settingsForm", "onsubmit", async (e) => {
    e.preventDefault();
    const f = e.target;
    await api("/api/admin/settings", { method: "POST", json: {
      inactivity_minutes: f.inactivity_minutes.value,
      window_start: f.window_start.value, window_end: f.window_end.value,
      esp32_url: f.esp32_url.value.trim(), esp32_token: f.esp32_token.value.trim(),
      esp32_admin_pass: f.esp32_admin_pass.value,
      disk_margin_mb: f.disk_margin_mb.value, trash_days: f.trash_days.value,
      weather_lat: f.weather_lat.value.trim(), weather_lon: f.weather_lon.value.trim(),
      weather_city: f.weather_city.value.trim() } });
    toast("Réglages enregistrés", "success");
  });
  on("#btnEspSync", "onclick", async () => {
    $("#espSyncMsg").textContent = "Synchronisation en cours…";
    try {
      const d = await api("/api/admin/power", { method: "POST", json: { action: "esp_sync" } });
      $("#espSyncMsg").textContent = d.note || (d.ok ? "OK" : "Échec");
      toast(d.note || (d.ok ? "ESP32 synchronisé" : "Échec de synchronisation"), d.ok ? "success" : "error", 8000);
      loadSettings();   // affiche le jeton (régénéré si besoin) et les champs à jour
    } catch (e) {
      $("#espSyncMsg").textContent = "Échec de la requête de synchronisation.";
    }
  });
  on("#pwShutdown", "onclick", () => confirm("Éteindre le PC après les tâches actives ?") &&
    powerAction("shutdown"));
  on("#pwShutdownNow", "onclick", () => confirm("Éteindre IMMÉDIATEMENT le serveur ?") &&
    powerAction("shutdown_now"));
  on("#pwForce", "onclick", () => confirm("Arrêt forcé : l'ESP32 maintiendra le bouton 6 s. Continuer ?") &&
    powerAction("force_off"));
  on("#pwWakeSet", "onclick", () => powerAction("wake_schedule", "Réveil programmé à 7h00"));
  on("#pwWakeClear", "onclick", () => powerAction("wake_clear", "Réveil annulé"));
  on("#pwPing", "onclick", () => powerAction("esp_ping", "ESP32 joignable ✓"));
  on("#btnUpdateYtdlp", "onclick", async () => {
    if (!confirm("Lancer la mise à jour de yt-dlp maintenant (tâche prioritaire) ?")) return;
    const d = await api("/api/admin/update_ytdlp", { method: "POST" });
    toast("Mise à jour lancée (tâche #" + d.task_id + ") — elle passe devant toute la file.", "success");
    loadSettings();
  });
  on("#btnSysUpload", "onclick", () => $("#sysFile").click());
  on("#sysFile", "onchange", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (!confirm("Installer cette mise à jour ? Le serveur redémarrera (~2-5 min) et l'ESP32 sera reflasé s'il est branché en USB.")) return;
    const fd = new FormData();
    fd.append("zip", file);
    try {
      const r = await fetch("/api/admin/sysupdate/upload", { method: "POST", body: fd });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.message || d.error || ("Erreur " + r.status));
      toast(d.note || ("Mise à jour lancée (tâche #" + d.task_id + ") — le serveur redémarrera à l'installation."), "success", 10000);
    } catch (err) { toast("Échec de l'envoi : " + err.message, "error", 9000); }
    loadSysUpdate(); loadAdminTasks();
  });
  on("#btnSysFetch", "onclick", async () => {
    if (!confirm("Télécharger le zip depuis GitHub et l'installer ? Le serveur redémarrera (~2-5 min) et l'ESP32 sera reflasé s'il est branché en USB.")) return;
    try {
      const d = await api("/api/admin/sysupdate/fetch", { method: "POST", json: { url: $("#sysUrl").value.trim() } });
      toast(d.note || ("Téléchargement + installation lancés (tâche #" + d.task_id + ")."), "success", 10000);
    } catch (err) { /* toast déjà affiché */ }
    loadSysUpdate(); loadAdminTasks();
  });
  on("#btnSelftest", "onclick", async () => {
    if (!confirm("Le test complet vérifie la communication ESP32 puis REDÉMARRE réellement le NAS via le relais (~2 min d'indisponibilité). Les tâches en cours attendent la fin du redémarrage. Continuer ?")) return;
    try {
      const d = await api("/api/admin/selftest", { method: "POST" });
      toast("Test complet lancé (tâche #" + d.task_id + ") — il attend que la file soit vide avant de redémarrer.", "success", 10000);
      loadAdminTasks();
    } catch (e) { /* toast déjà affiché */ }
  });
  on("#btnTermOpen", "onclick", async () => {
    if (termId !== null) { termStop(); return; }
    try { await termOpen(); } catch (e) { /* toast déjà affiché */ }
  });
  on("#btnAptUpdate", "onclick", async () => {
    if (!confirm("Lancer « apt update + upgrade » dans le terminal ? Le sudo demandera le mot de passe admin.")) return;
    try {
      if (termId === null) await termOpen();
      $("#termIn").value = "sudo apt-get update && sudo apt-get upgrade -y";
      termSend();
    } catch (e) { /* toast déjà affiché */ }
  });
  on("#termIn", "onkeydown", (e) => { if (e.key === "Enter") termSend(); });
  on("#btnPauseTasks", "onclick", async () => {
    await api("/api/admin/tasks_pause", { method: "POST", json: { paused: true } });
    toast("Tâches en pause", "success"); loadAdminTasks();
  });
  on("#btnResumeTasks", "onclick", async () => {
    await api("/api/admin/tasks_pause", { method: "POST", json: { paused: false } });
    toast("Tâches relancées", "success"); loadAdminTasks();
  });
  setInterval(() => { loadAdminTasks(); }, 10000);
});
