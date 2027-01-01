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
  // 503 = serveur sature (plafond) : on reessaie tout seul, l'admin ne doit
  // rien voir pendant une charge passagere
  for (let attempt = 0; attempt < 4; attempt++) {
    const r = await fetch(url, opts);
    if (r.status === 503) {
      await new Promise((res) => setTimeout(res, 1500));
      continue;
    }
    let data = {};
    try { data = await r.json(); } catch (e) { /* ignore */ }
    if (!r.ok) { toast(data.message || data.error || "Erreur " + r.status, "error"); throw new Error("api"); }
    return data;
  }
  toast("Le NAS est occupé, réessaie dans un instant.", "error");
  throw new Error("api");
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

/* --- maintenance + résultats du dernier test complet --------------------- */
async function loadMaintenance() {
  const d = await api("/api/admin/maintenance");
  const b = $("#btnMaintenance"), s = $("#mtState");
  if (b) {
    b.dataset.on = d.enabled ? "1" : "0";
    b.textContent = d.enabled ? "🔓 Désactiver le mode maintenance" : "🛠️ Activer le mode maintenance";
  }
  if (s) s.textContent = d.enabled ? "⚠️ Mode maintenance ACTIF (page ESP32 bloquée)."
                                   : "Inactif — fonctionnement normal.";
}

async function loadSelftestLast() {
  const d = await api("/api/admin/selftest/last");
  const el = $("#selftestLast");
  if (!el) return;
  const r = d.result;
  if (!r || !r.checks || !r.checks.length) {
    el.textContent = "Jamais lancé.";
    return;
  }
  const lines = r.checks.map(c =>
    (c.ok ? "✅" : "❌") + " " + c.name + (c.note ? " — " + c.note : ""));
  const when = fmtDate(r.ts) + (r.phase === "final" ? " (après redémarrage)"
              : r.phase === "pre" ? " (avant redémarrage)" : "");
  const boot = r.boot_s ? " — redémarrage en " + r.boot_s + " s" : "";
  el.innerHTML = "<b>" + (r.ok ? "✅ Test réussi" : "❌ Test en échec") + "</b> — "
    + when + boot + "<br>" + lines.join("<br>");
}

/* --- heartbeat : redirection vers l'ESP32 quand le NAS s'éteint ---------- */
let HB_ESP = "http://nas-power.local";
let HB_FAILS = 0, HB_REDIRECT = false;

function hbShowShutdown() {
  if (HB_REDIRECT) return;
  HB_REDIRECT = true;
  const o = document.getElementById("downOverlay");
  if (o) o.classList.remove("hidden");
  setTimeout(() => { location.href = HB_ESP; }, 3000);
}

let HB_TIMER = null;
function hbLater(ms) {
  if (HB_TIMER) clearTimeout(HB_TIMER);
  HB_TIMER = setTimeout(hbTick, ms);
}

async function hbTick() {
  if (HB_REDIRECT) return;
  try {
    // vis=1 seulement si la page est visible (un onglet cache ne compte
    // pas comme une activite : sinon l'extinction d'inactivite ne part jamais)
    const vis = (document.visibilityState === "visible") ? 1 : 0;
    const r = await fetch("/api/hb?vis=" + vis, { cache: "no-store" });
    const d = await r.json();
    if (d.esp_url) HB_ESP = d.esp_url;
    HB_FAILS = 0;
    const b = document.getElementById("mtBanner");
    if (b) b.classList.toggle("hidden", !d.maintenance);
    if (d.shutdown) { hbShowShutdown(); return; }   // extinction annoncee : on y va
    hbLater(3000);
  } catch (e) {
    // serveur inaccessible (arret manuel, coupure, extinction en cours) :
    // on sonde vite (1 s) et 2 echecs suffisent, pas la peine d'attendre
    HB_FAILS++;
    if (HB_FAILS >= 2) { hbShowShutdown(); return; }
    hbLater(1000);
  }
}

function startHeartbeat() {
  hbTick();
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
    bits.push(d.esp ? "ESP32 joignable ✓ (OTA possible)" : "⚠️ ESP32 injoignable (OTA impossible)");
    if (d.running) bits.push("⚠️ Mise à jour déjà en file/en cours");
    $("#sysMsg").textContent = bits.join(" — ");
  } catch (e) { /* silencieux */ }
}

let termId = null, termOffset = 0, termTimer = null;
let termText = "";

// Mini-émulateur : les codes ANSI sont déjà retirés côté serveur, il reste
// à appliquer les CR seuls (réécriture de la ligne courante : barres apt,
// « Reading package lists... ») et les backspaces.
function termApply(chunk) {
  for (const ch of chunk) {
    if (ch === "\r") {
      const i = termText.lastIndexOf("\n");
      termText = termText.slice(0, i + 1);
    } else if (ch === "\b") {
      const i = termText.lastIndexOf("\n");
      if (termText.length > i + 1) termText = termText.slice(0, -1);
    } else {
      termText += ch;
    }
  }
  if (termText.length > 400000) termText = termText.slice(-200000);
}

async function termOpen() {
  const d = await api("/api/admin/terminal/open", { method: "POST" });
  termId = d.id; termOffset = 0; termText = "";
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
      termApply(d.data);
      pre.textContent = termText;
      pre.scrollTop = pre.scrollHeight;
    }
    termOffset = d.offset;
    if (!d.alive) { termStop(); toast("Terminal fermé.", "info"); }
  } catch (e) { termStop(); }
}
async function termStop() {
  if (termTimer) { clearInterval(termTimer); termTimer = null; }
  const id = termId;
  termId = null;
  if (id !== null) {
    try {
      const d = await api("/api/admin/terminal/close", { method: "POST", json: { id } });
      if (d.deferred) {
        toast("Commande en cours : fermeture reportée (60 s après la fin, max 1 h).", "info");
      }
    } catch (e) { /* session déjà fermée */ }
  }
  $("#btnTermOpen").textContent = "💻 Ouvrir le terminal";
}

// Onglet/page fermée : on prévient le serveur (fermeture différée si une
// commande tourne). sendBeacon survit à la fermeture de la page.
window.addEventListener("pagehide", () => {
  if (termId === null) return;
  const id = termId;
  termId = null;
  try {
    navigator.sendBeacon("/api/admin/terminal/close",
      new Blob([JSON.stringify({ id })], { type: "application/json" }));
  } catch (e) { /* rien de plus à faire */ }
});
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
  startHeartbeat();
  loadMaintenance().catch(() => {});
  loadSelftestLast().catch(() => {});

  on("#btnMaintenance", "onclick", async () => {
    try {
      const cur = $("#btnMaintenance").dataset.on === "1";
      if (!confirm(cur ? "Désactiver le mode maintenance ?"
                       : "Activer le mode maintenance ? La page ESP32 affichera "
                         + "« Maintenance en cours » et refusera d'allumer le PC.")) return;
      const d = await api("/api/admin/maintenance", { method: "POST", json: { enabled: !cur } });
      toast(d.note || (d.enabled ? "Maintenance activée." : "Maintenance désactivée."),
            d.enabled ? "success" : "info", 8000);
      loadMaintenance();
    } catch (e) { /* toast déjà affiché */ }
  });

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
    if (!confirm("Installer cette mise à jour ? L'ordinateur redémarrera tout seul (~2-5 min) et l'ESP32 sera mise à jour par OTA (WiFi).")) return;
    const fd = new FormData();
    fd.append("zip", file);
    try {
      const r = await fetch("/api/admin/sysupdate/upload", { method: "POST", body: fd });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.message || d.error || ("Erreur " + r.status));
      toast(d.note || ("Mise à jour lancée (tâche #" + d.task_id + ") — l'ordinateur redémarrera à la fin de l'installation."), "success", 10000);
    } catch (err) { toast("Échec de l'envoi : " + err.message, "error", 9000); }
    loadSysUpdate(); loadAdminTasks();
  });
  on("#btnSysFetch", "onclick", async () => {
    if (!confirm("Télécharger le zip depuis GitHub et l'installer ? L'ordinateur redémarrera tout seul (~2-5 min) et l'ESP32 sera mise à jour par OTA (WiFi).")) return;
    try {
      const d = await api("/api/admin/sysupdate/fetch", { method: "POST", json: { url: $("#sysUrl").value.trim() } });
      toast(d.note || ("Téléchargement + installation lancés (tâche #" + d.task_id + ")."), "success", 10000);
    } catch (err) { /* toast déjà affiché */ }
    loadSysUpdate(); loadAdminTasks();
  });
  on("#btnSelftest", "onclick", async () => {
    if (!confirm("Le test complet lance une large batterie de vérifications puis REDÉMARRE réellement le NAS via le relais (~2 min d'indisponibilité). Pendant le redémarrage, la page ESP32 affiche « Maintenance en cours » et les visiteurs du NAS sont redirigés vers elle. Continuer ?")) return;
    try {
      const d = await api("/api/admin/selftest", { method: "POST" });
      toast("Test complet lancé (tâche #" + d.task_id + ") — il attend que la file soit vide avant de redémarrer.", "success", 10000);
      loadAdminTasks();
      setTimeout(() => { loadSelftestLast().catch(() => {}); }, 15000);
      setTimeout(() => { loadSelftestLast().catch(() => {}); }, 45000);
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
  setInterval(() => { loadAdminTasks(); loadSelftestLast().catch(() => {}); }, 10000);
});
