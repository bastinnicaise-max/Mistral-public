/* NAS — interface cloud (fichiers, galerie, tâches, corbeille) */
"use strict";

let ME = null;
let CWD = "";
let CURRENT_VIEW = "files";
let CAPS = null;
const SEL = new Set();

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

function fmtSize(n) {
  if (n === 0) return "—";
  const u = ["o", "Ko", "Mo", "Go", "To"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return n.toFixed(n < 10 && i > 0 ? 1 : 0) + " " + u[i];
}
function fmtDate(ts) { return new Date(ts * 1000).toLocaleString("fr-FR"); }
function fmtDur(ms) {
  const s = Math.floor(ms / 1000);
  return String(Math.floor(s / 3600)).padStart(2, "0") + ":" +
    String(Math.floor((s % 3600) / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
}

async function api(url, opts = {}) {
  if (opts.json) {
    opts.body = JSON.stringify(opts.json);
    opts.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers);
    delete opts.json;
  }
  const r = await fetch(url, opts);
  if (r.status === 401) { location.href = "/login"; throw new Error("unauthorized"); }
  let data = {};
  try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) {
    const msg = data.message || data.error || ("Erreur " + r.status);
    toast(msg, "error");
    throw new Error(msg);
  }
  return data;
}

function toast(msg, kind = "info", ms = 5000) {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), ms);
}

function closeModal(id) { $("#" + id).classList.add("hidden"); }
function openModal(id) { $("#" + id).classList.remove("hidden"); }

function promptModal(title, def, cb) {
  $("#promptTitle").textContent = title;
  $("#promptInput").value = def || "";
  openModal("promptModal");
  $("#promptOk").onclick = () => {
    const v = $("#promptInput").value.trim();
    closeModal("promptModal");
    if (v) cb(v);
  };
  $("#promptInput").focus();
}

/* ---------- quota ---------- */
function renderQuota() {
  const rem = ME.remaining_bytes;
  const used = ME.used_bytes, quota = ME.quota_bytes;
  let label;
  if (rem < 0) {
    label = `⚠️ Dépassement de quota : ${fmtSize(-rem)} au-dessus de la limite`;
    label = label.replace("⚠️", "⚠️");
  } else {
    label = `💾 ${fmtSize(used)} / ${fmtSize(quota)} (reste ${fmtSize(rem)})`;
  }
  const el = $("#quotaLabel");
  el.textContent = label;
  el.style.color = rem < 0 ? "var(--err)" : "";
}

/* ---------- fichiers ---------- */
async function loadTree() {
  const data = await api("/api/tree?path=" + encodeURIComponent(CWD));
  const rows = $("#fileRows");
  rows.innerHTML = "";
  SEL.clear(); updateSelectionBar();
  $("#emptyMsg").classList.toggle("hidden", data.entries.length > 0);

  const crumbs = $("#breadcrumb");
  crumbs.innerHTML = `<a href="#" data-p="">🏠 racine</a>`;
  let acc = "";
  for (const part of CWD.split("/").filter(Boolean)) {
    acc += (acc ? "/" : "") + part;
    const p = acc;
    crumbs.innerHTML += ` / <a href="#" data-p="${p}">${part}</a>`;
  }
  $$("#breadcrumb a").forEach(a => a.onclick = (e) => { e.preventDefault(); CWD = a.dataset.p; loadTree(); });

  for (const e of data.entries) {
    const tr = document.createElement("tr");
    const icon = ICONS[e.kind] || "📄";
    const p = CWD ? CWD + "/" + e.name : e.name;
    let actions = "";
    if (e.is_dir) {
      actions = `<button onclick="openDir('${esc(e.name)}')">Ouvrir</button>`;
    } else {
      if (["photo", "video", "audio", "pdf", "text"].includes(e.kind))
        actions += `<button onclick="viewFile('${esc(e.name)}','${e.kind}')">Voir</button>`;
      actions += `<button onclick="downloadFile('${esc(e.name)}')">⬇️</button>`;
      if (["video", "audio", "photo", "doc"].includes(e.kind))
        actions += `<button onclick="openTaskModal('${esc(e.name)}','${e.kind}')">⚙️ Transformer</button>`;
    }
    actions += `<button onclick="askRename('${esc(e.name)}')">✏️</button>`;
    actions += `<button onclick="askShare('${esc(e.name)}')">🔗</button>`;
    actions += `<button onclick="askDelete('${esc(e.name)}')">🗑️</button>`;
    tr.innerHTML = `
      <td><input type="checkbox" class="selbox" data-p="${p}"></td>
      <td class="icon">${icon}</td>
      <td>${e.name}</td>
      <td>${e.is_dir ? "—" : fmtSize(e.size)}</td>
      <td>${fmtDate(e.mtime)}</td>
      <td class="rowactions">${actions}</td>`;
    tr.querySelector(".selbox").onchange = (ev) => {
      if (ev.target.checked) SEL.add(p); else SEL.delete(p);
      updateSelectionBar();
    };
    rows.appendChild(tr);
  }
  ME.remaining_bytes = data.remaining_bytes;
  renderQuota();
}

async function zipSelection() {
  if (!SEL.size) return;
  toast("Préparation du zip…");
  const r = await fetch("/api/zip_multi", { method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ paths: Array.from(SEL) }) });
  if (!r.ok) { toast("Erreur zip", "error"); return; }
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "selection.zip";
  a.click();
  URL.revokeObjectURL(a.href);
}

async function deleteSelection() {
  if (!SEL.size || !confirm("Mettre " + SEL.size + " élément(s) à la corbeille ?")) return;
  for (const p of SEL) {
    await api("/api/delete", { method: "POST", json: { path: p } });
  }
  toast("Sélection mise à la corbeille", "success");
  loadTree();
}
function esc(s) { return s.replace(/\\/g, "\\\\").replace(/'/g, "\\'"); }

const ICONS = { dir: "📁", photo: "🖼️", video: "🎬", audio: "🎵", pdf: "📕",
  text: "📄", doc: "📘", archive: "🗜️", other: "📄" };

function updateSelectionBar() {
  const n = SEL.size;
  document.getElementById("selCount").textContent = n;
  document.getElementById("btnZipSel").classList.toggle("hidden", n === 0);
  document.getElementById("btnDelSel").classList.toggle("hidden", n === 0);
}
function openDir(name) { CWD = CWD ? CWD + "/" + name : name; loadTree(); }
function downloadFile(name) {
  location.href = "/api/download?path=" + encodeURIComponent(CWD ? CWD + "/" + name : name);
}

async function askDelete(name) {
  if (!confirm("Mettre « " + name + " » à la corbeille ?")) return;
  await api("/api/delete", { method: "POST", json: { path: CWD ? CWD + "/" + name : name } });
  toast("Déplacé à la corbeille", "success");
  loadTree();
}
async function askRename(name) {
  promptModal("Nouveau nom :", name, async (v) => {
    await api("/api/rename", { method: "POST", json: { path: CWD ? CWD + "/" + name : name, name: v } });
    loadTree();
  });
}
async function askShare(name) {
  const hours = prompt("Lien de partage valable combien d'heures ? (0 = illimité)", "24");
  if (hours === null) return;
  const d = await api("/api/share", { method: "POST", json: { path: CWD ? CWD + "/" + name : name, hours: +hours } });
  const url = location.origin + "/s/" + d.token;
  navigator.clipboard && navigator.clipboard.writeText(url);
  toast("Lien : " + url, "success", 12000);
}

/* ---------- upload ---------- */
async function uploadFiles(files) {
  if (ME.remaining_bytes <= 0) { toast("Quota dépassé : upload impossible.", "error"); return; }
  const area = $("#progressArea");
  area.classList.remove("hidden");
  area.innerHTML = "";
  for (const file of files) {
    const line = document.createElement("div");
    line.innerHTML = `${file.name} — <span>0%</span> <div class="progressline"><div style="width:0"></div></div>`;
    area.appendChild(line);
    const bar = line.querySelector(".progressline > div"), pct = line.querySelector("span");
    try {
      const uploadId = crypto.randomUUID();
      const CHUNK = 4 * 1024 * 1024;
      for (let offset = 0; offset < file.size; offset += CHUNK) {
        const blob = file.slice(offset, offset + CHUNK);
        const fd = new FormData();
        fd.append("upload_id", uploadId);
        fd.append("offset", offset);
        fd.append("blob", blob);
        await api("/api/upload_chunk", { method: "POST", body: fd });
        const done = Math.min(offset + CHUNK, file.size);
        pct.textContent = Math.round(done / file.size * 100) + "%";
        bar.style.width = (done / file.size * 100) + "%";
      }
      const fd = new FormData();
      fd.append("upload_id", uploadId);
      fd.append("dir", CWD);
      fd.append("name", file.name);
      const res = await api("/api/upload_finalize", { method: "POST", body: fd });
      ME.remaining_bytes = res.remaining_bytes;
    } catch (e) { /* toast déjà affiché */ }
    line.remove();
  }
  area.classList.add("hidden");
  renderQuota();
  loadTree();
}

/* ---------- galerie ---------- */
async function loadGallery(kind) {
  const data = await api("/api/gallery?kind=" + kind);
  const grid = $("#galleryGrid");
  grid.innerHTML = "";
  for (const it of data.items) {
    const tile = document.createElement("div");
    tile.className = "tile";
    const icon = { photo: "🖼️", video: "🎬", audio: "🎵" }[kind];
    tile.innerHTML = (kind === "photo")
      ? `<img loading="lazy" src="/api/thumb?path=${encodeURIComponent(it.path)}" onerror="this.outerHTML='<div class=ph>🖼️</div>'">`
      : `<div class="ph">${icon}</div>`;
    tile.innerHTML += `<div class="cap" title="${it.name}">${it.name}</div>
      <button class="del" title="Corbeille">🗑️</button>`;
    tile.onclick = () => viewFile(it.name, kind, it.path);
    tile.querySelector(".del").onclick = async (e) => {
      e.stopPropagation();
      if (!confirm("Mettre à la corbeille ?")) return;
      await api("/api/delete", { method: "POST", json: { path: it.path } });
      loadGallery(kind);
    };
    grid.appendChild(tile);
  }
}

/* ---------- visionneuse ---------- */
function viewFile(name, kind, path) {
  const p = path || (CWD ? CWD + "/" + name : name);
  const url = "/api/raw?path=" + encodeURIComponent(p);
  const c = $("#viewerContent");
  $("#viewerName").textContent = name;
  if (kind === "photo") c.innerHTML = `<img src="${url}">`;
  else if (kind === "video") c.innerHTML = `<video controls autoplay src="${url}"></video>`;
  else if (kind === "audio") c.innerHTML = `<div><h3 style="text-align:center">${name}</h3><audio controls autoplay src="${url}"></audio></div>`;
  else if (kind === "pdf") c.innerHTML = `<iframe src="${url}" style="width:94vw;height:82vh;border:0"></iframe>`;
  else if (kind === "text") {
    c.innerHTML = `<pre id="textPreview" class="textpre">chargement…</pre>`;
    fetch("/api/text?path=" + encodeURIComponent(p))
      .then(r => r.text()).then(t => { document.getElementById("textPreview").textContent = t; });
  }
  openModal("viewer");
}
function closeViewer() {
  $("#viewerContent").innerHTML = "";
  closeModal("viewer");
}

/* ---------- tâches ---------- */
function fmtEta(s) {
  if (s == null) return "—";
  if (s < 90) return s + " s";
  if (s < 5400) return Math.round(s / 60) + " min";
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
  return h + " h " + String(m).padStart(2, "0");
}

async function loadTasks() {
  const data = await api("/api/tasks");
  $("#windowInfo").textContent =
    `Fenêtre de travail : ${data.window[0]}h–${data.window[1]}h — ` +
    (data.in_window ? "✅ dans la fenêtre (les tâches tournent)" : "⏸ hors fenêtre (tâches en pause jusqu'à " + data.window[0] + "h)") +
    ` — vitesse ffmpeg : ×${data.speed}`;
  const rows = $("#taskRows");
  rows.innerHTML = "";
  for (const t of data.tasks) {
    const tr = document.createElement("tr");
    const active = ["pending", "running", "paused"].includes(t.status);
    const pct = t.status === "running" ? `<div class="progressline"><div style="width:${t.progress}%"></div></div> ${t.progress.toFixed(0)}%`
      : (t.status === "done" ? "100%" : "—");
    const pos = t.position ? (t.position === 1 ? "▶️ en cours" : `${t.position}ᵉ`) : "—";
    const eta = (t.status === "running" || t.status === "pending") ? fmtEta(t.eta_seconds) : "—";
    tr.innerHTML = `<td>${t.id}</td><td title="${t.src}">${t.src.split("/").pop()}</td>
      <td><span class="st st-${t.status}">${stLabel(t.status)}</span></td>
      <td>${pos}</td><td>${eta}</td><td>${pct}</td>
      <td class="muted">${t.message || ""}</td>
      <td>${active ? `<button onclick="cancelTask(${t.id})">✕</button>` : ""}</td>`;
    rows.appendChild(tr);
  }
}
function stLabel(s) {
  return { pending: "⏳ en attente", running: "▶️ en cours", paused: "⏸️ en pause",
    done: "✅ terminée", failed: "❌ échec", cancelled: "✖️ annulée" }[s] || s;
}
async function cancelTask(id) {
  await api("/api/tasks/" + id + "/cancel", { method: "POST" });
  loadTasks();
}

async function openTaskModal(name, kind) {
  if (!CAPS) { try { CAPS = await api("/api/capabilities"); } catch (e) { CAPS = {}; } }
  $("#taskModalTitle").textContent = "Transformer : " + name;
  const body = $("#taskModalBody");
  const path = CWD ? CWD + "/" + name : name;

  if (kind === "doc") {
    if (CAPS.doc_convert) {
      body.innerHTML = `
        <div class="stack">
          <p>Convertir ce document en <b>PDF</b> (via LibreOffice).</p>
          <label><input type="checkbox" id="tReplace"> Remplacer le fichier original (déconseillé)</label>
        </div>`;
      $("#taskSubmit").onclick = async () => {
        await api("/api/task", { method: "POST", json: { path, kind: "document", format: "pdf",
          replace_original: $("#tReplace").checked } });
        closeModal("taskModal"); toast("Conversion ajoutée à la file", "success"); showView("tasks");
      };
      openModal("taskModal");
    } else {
      body.innerHTML = `<p>La conversion de documents nécessite LibreOffice sur le serveur.
      Installez-le avec : <code>sudo apt install libreoffice-writer libreoffice-calc libreoffice-impress</code></p>`;
      $("#taskSubmit").style.display = "none";
      openModal("taskModal");
    }
    return;
  }

  const isVideo = kind === "video";
  const capKey = isVideo ? "video" : kind === "audio" ? "audio" : "photo";
  const avail = Object.entries((CAPS[capKey] || {})).filter(([, ok]) => ok).map(([f]) => f);
  if (!avail.length) {
    body.innerHTML = `<p>⚠️ ffmpeg est absent ou incapable de convertir vers ces formats sur ce serveur.</p>`;
    $("#taskSubmit").style.display = "none";
    openModal("taskModal");
    return;
  }
  const vcodecs = (CAPS.vcodecs || []);
  body.innerHTML = `
    <div class="stack">
      <label>Format cible <select id="tFormat">${avail.map(f => `<option>${f}</option>`).join("")}</select></label>
      <label><input type="checkbox" id="tReplace"> Remplacer le fichier original</label>
      <label><input type="checkbox" id="tKeepSmaller" checked> Ne garder le nouveau que s'il est plus petit</label>
      ${isVideo ? `
      <details><summary class="muted">✂️ Couper un extrait</summary>
        <div class="stack">
          <label>Début (ex 0:30 ou 90) <input id="tStart" placeholder="0:00"></label>
          <label>Fin (ex 2:15) <input id="tEnd" placeholder=""></label>
          <label><input type="checkbox" id="tReencode"> Réencoder pendant la coupe (plus lent, plus précis)</label>
        </div>
      </details>` : ""}
      <details><summary class="muted">Options avancées</summary>
        <div class="stack">
          ${isVideo ? `
          <label>Largeur (0 = inchangée) <input id="tScale" type="number" placeholder="1280"></label>
          <label>FPS (0 = inchangé) <input id="tFps" type="number" placeholder="30"></label>
          <label>Codec vidéo <select id="tVcodec">
            <option value="">auto</option>${vcodecs.map(c => `<option>${c}</option>`).join("")}</select></label>
          <label>CRF qualité x264 (18 = excellent, 28 = compressé) <input id="tCrf" type="number" placeholder="23"></label>
          <label>Bitrate vidéo (ex 2M) <input id="tVbitrate" placeholder="2M"></label>
          <label>Bitrate audio (ex 128k) <input id="tAbitrate" placeholder="128k"></label>`
          : kind === "audio" ? `
          <label>Bitrate audio (ex 192k) <input id="tAbitrate" placeholder="192k"></label>`
          : `
          <label>Largeur (0 = inchangée) <input id="tScale" type="number" placeholder="1280"></label>
          <label>Qualité (2 = max, 31 = min) <input id="tQuality" type="number" placeholder="4"></label>`}
        </div>
      </details>
    </div>`;
  $("#taskSubmit").style.display = "";
  $("#taskSubmit").onclick = async () => {
    const start = $("#tStart")?.value.trim() || "";
    const end = $("#tEnd")?.value.trim() || "";
    const isCut = isVideo && (start !== "" || end !== "");
    const payload = {
      path,
      kind: isCut ? "cut" : "convert",
      format: $("#tFormat").value,
      replace_original: $("#tReplace").checked,
      keep_if_smaller: $("#tKeepSmaller").checked,
      scale_width: +$("#tScale")?.value || null,
      fps: +$("#tFps")?.value || null,
      vcodec: $("#tVcodec")?.value || null,
      crf: $("#tCrf")?.value || null,
      vbitrate: $("#tVbitrate")?.value || null,
      abitrate: $("#tAbitrate")?.value || null,
      quality: $("#tQuality")?.value || null,
      start, end,
      reencode: !!(isCut && $("#tReencode") && $("#tReencode").checked),
    };
    await api("/api/task", { method: "POST", json: payload });
    closeModal("taskModal");
    toast("Tâche ajoutée à la file", "success");
    showView("tasks");
  };
  openModal("taskModal");
}

/* ---------- corbeille ---------- */
async function loadTrash() {
  const data = await api("/api/trash");
  $("#trashInfo").textContent = "Espace récupérable : " +
    fmtSize(data.entries.reduce((a, e) => a + e.size, 0));
  const rows = $("#trashRows");
  rows.innerHTML = "";
  for (const e of data.entries) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${e.original}</td><td>${e.is_dir ? "dossier" : fmtSize(e.size)}</td>
      <td>${fmtDate(e.deleted_at)}</td>
      <td><button onclick="restoreItem('${esc(e.name)}')">♻️ Restaurer</button>
      <button class="danger" onclick="killItem('${esc(e.name)}')">❌ Définitivement</button></td>`;
    rows.appendChild(tr);
  }
}
async function restoreItem(name) {
  await api("/api/restore", { method: "POST", json: { name } });
  toast("Restauré", "success"); loadTrash();
}
async function killItem(name) {
  if (!confirm("Supprimer définitivement ?")) return;
  const d = await api("/api/delete_permanent", { method: "POST", json: { name } });
  ME.remaining_bytes = d.remaining_bytes; renderQuota(); loadTrash();
}

/* ---------- notifications ---------- */
async function loadNotifications() {
  const data = await api("/api/notifications");
  const panel = $("#notifPanel");
  panel.innerHTML = data.notifications.length
    ? data.notifications.map(n =>
      `<div class="notif ${n.kind}"><b>${n.message}</b><div class="when">${fmtDate(n.created)}</div></div>`).join("")
    : `<div class="notif muted">Aucune notification.</div>`;
  $("#bellCount").textContent = ME.unread_notifications;
  $("#bellCount").classList.toggle("hidden", ME.unread_notifications === 0);
}

/* ---------- vues ---------- */
function showView(v) {
  CURRENT_VIEW = v;
  $$("main > section").forEach(s => s.classList.add("hidden"));
  $("#view-" + v).classList.remove("hidden");
  $$(".tab[data-view]").forEach(b => b.classList.toggle("active", b.dataset.view === v));
  if (v === "files") loadTree();
  if (v === "tasks") { loadTasks(); }
  if (v === "trash") loadTrash();
}

/* ---------- init ---------- */
document.addEventListener("DOMContentLoaded", async () => {
  ME = await api("/api/me");
  renderQuota();
  showView("files");
  loadNotifications();
  api("/api/capabilities").then(c => { CAPS = c; }).catch(() => {});

  $$(".tab[data-view]").forEach(b => b.onclick = () => showView(b.dataset.view));
  $$(".gkind").forEach(b => b.onclick = () => {
    $$(".gkind").forEach(x => x.classList.remove("active"));
    b.classList.add("active");
    loadGallery(b.dataset.kind);
  });
  $("#bell").onclick = () => {
    $("#notifPanel").classList.toggle("hidden");
    if (!$("#notifPanel").classList.contains("hidden")) {
      api("/api/notifications/read", { method: "POST" }).then(() => {
        ME.unread_notifications = 0; $("#bellCount").classList.add("hidden");
      });
    }
  };
  $("#btnUpload").onclick = () => $("#fileInput").click();
  $("#fileInput").onchange = (e) => { uploadFiles(Array.from(e.target.files)); e.target.value = ""; };
  $("#btnMkdir").onclick = () => promptModal("Nom du nouveau dossier :", "", async (v) => {
    await api("/api/mkdir", { method: "POST", json: { path: CWD ? CWD + "/" + v : v } });
    loadTree();
  });
  $("#btnZip").onclick = () => { location.href = "/api/zip?path=" + encodeURIComponent(CWD); };
  $("#btnZipSel").onclick = zipSelection;
  $("#btnDelSel").onclick = deleteSelection;
  $("#btnEmptyTrash").onclick = async () => {
    if (!confirm("Vider définitivement la corbeille ?")) return;
    const d = await api("/api/empty_trash", { method: "POST" });
    ME.remaining_bytes = d.remaining_bytes; renderQuota(); loadTrash();
  };
  $("#searchBox").addEventListener("keydown", async (e) => {
    if (e.key !== "Enter") return;
    const q = e.target.value.trim();
    if (!q) { loadTree(); return; }
    const d = await api("/api/search?q=" + encodeURIComponent(q));
    const rows = $("#fileRows");
    rows.innerHTML = "";
    $("#emptyMsg").classList.toggle("hidden", d.results.length > 0);
    $("#breadcrumb").innerHTML = `Résultats pour « ${q} » (${d.results.length})`;
    for (const r of d.results) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td class="icon">${r.is_dir ? "📁" : "📄"}</td>
        <td><a href="#" onclick="false">${r.path}</a></td>
        <td>${r.is_dir ? "—" : fmtSize(r.size)}</td><td>${fmtDate(r.mtime)}</td><td></td>`;
      tr.querySelector("a").onclick = (ev) => { ev.preventDefault(); CWD = r.path.split("/").slice(0, -1).join("/"); e.target.value = ""; loadTree(); };
      rows.appendChild(tr);
    }
  });
  setInterval(() => { if (CURRENT_VIEW === "tasks") loadTasks(); }, 4000);
});
