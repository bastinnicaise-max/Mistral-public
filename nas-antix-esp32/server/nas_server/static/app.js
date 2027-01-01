/* NAS — interface cloud (fichiers, galerie, tâches, corbeille) */
"use strict";

let ME = null;
/* Dossier courant memorise dans la session : un rechargement de page
   (typique sur telephone apres le selecteur de fichiers) ne nous fait
   plus perdre le dossier ou l'on etait — sinon l'import repart a la racine. */
let CWD = (() => { try { return sessionStorage.getItem("nas_cwd") || ""; } catch (e) { return ""; } })();
let CURRENT_VIEW = "files";
let CAPS = null;
const SEL = new Set();

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

/* --- heartbeat : redirection vers l'ESP32 quand le NAS s'éteint ---------- */
let HB_ESP = "http://nas-power.local";
let HB_FAILS = 0, HB_REDIRECT = false;

function hbShowShutdown() {
  if (HB_REDIRECT) return;
  HB_REDIRECT = true;
  const o = document.getElementById("downOverlay");
  if (o) o.classList.remove("hidden");
  // l'ESP32 affichera « Maintenance en cours » pendant un test/une mise à
  // jour, sinon « PC éteint » avec le bouton normal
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
    // vis=1 seulement si la page est VISIBLE : un onglet cache (telephone en
    // poche, onglet oublie) ne doit pas compter comme une activite et
    // empecher pour toujours l'extinction « 30 min d'inactivite »
    const vis = (document.visibilityState === "visible") ? 1 : 0;
    const r = await fetch("/api/hb?vis=" + vis, { cache: "no-store" });
    const d = await r.json();
    if (d.esp_url) HB_ESP = d.esp_url;
    HB_FAILS = 0;
    const b = document.getElementById("mtBanner");
    if (b) b.classList.toggle("hidden", !d.maintenance);
    // extinction PROGRAMMEE (en attente de la fin des transferts) : banniere
    // visible par tous, annulable par l'admin
    const sd = document.getElementById("sdBanner");
    if (sd) {
      sd.classList.toggle("hidden", !d.pending_shutdown);
      const cancel = document.getElementById("sdCancel");
      if (cancel) cancel.classList.toggle("hidden", !(d.pending_shutdown && ME && ME.is_admin));
    }
    if (d.shutdown) { hbShowShutdown(); return; }   // extinction annoncée : on y va
    hbLater(3000);
  } catch (e) {
    // serveur inaccessible (arrêt manuel, coupure, extinction en cours) :
    // on sonde vite (1 s) et 2 échecs suffisent, pas la peine d'attendre
    HB_FAILS++;
    if (HB_FAILS >= 2) { hbShowShutdown(); return; }
    hbLater(1000);
  }
}

function startHeartbeat() {
  hbTick();
}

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
  // 503 = serveur sature (plafond de requetes) : ce n'est PAS une erreur,
  // on reessaie tout seul quelques fois — l'utilisateur ne doit rien voir
  for (let attempt = 0; attempt < 4; attempt++) {
    const r = await fetch(url, opts);
    if (r.status === 401) { location.href = "/login"; throw new Error("unauthorized"); }
    if (r.status === 503) {
      await new Promise((res) => setTimeout(res, 1500));
      continue;
    }
    let data = {};
    try { data = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) {
      const msg = data.message || data.error || ("Erreur " + r.status);
      toast(msg, "error");
      throw new Error(msg);
    }
    return data;
  }
  toast("Le NAS est occupé, réessaie dans un instant.", "error");
  throw new Error("serveur saturé");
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
  let data;
  try {
    data = await api("/api/tree?path=" + encodeURIComponent(CWD));
  } catch (err) {
    if (CWD) {   // dossier disparu (purge, autre session...) -> retour a la racine
      CWD = "";
      try { sessionStorage.setItem("nas_cwd", ""); } catch (e) {}
      return loadTree();
    }
    throw err;
  }
  try { sessionStorage.setItem("nas_cwd", CWD); } catch (e) {}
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
    const dot = e.marker ? `<span class="markdot ${e.marker}" title="marqueur"></span>` : "";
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
    actions += `<button onclick="toggleFav('${esc(e.name)}', ${e.fav ? "true" : "false"})" title="Favori">${e.fav ? "⭐" : "☆"}</button>`;
    actions += `<select class="marksel" onchange="setMarker('${esc(e.name)}', this.value)" title="Marqueur">
      <option value="" ${!e.marker ? "selected" : ""}>○</option>
      <option value="red" ${e.marker === "red" ? "selected" : ""}>🔴</option>
      <option value="orange" ${e.marker === "orange" ? "selected" : ""}>🟠</option>
      <option value="green" ${e.marker === "green" ? "selected" : ""}>🟢</option>
      <option value="blue" ${e.marker === "blue" ? "selected" : ""}>🔵</option>
    </select>`;
    actions += `<button onclick="askRename('${esc(e.name)}')">✏️</button>`;
    actions += `<button onclick="askShare('${esc(e.name)}')">🔗</button>`;
    actions += `<button onclick="askDelete('${esc(e.name)}')">🗑️</button>`;
    tr.innerHTML = `
      <td><input type="checkbox" class="selbox" data-p="${p}"></td>
      <td class="icon">${icon}</td>
      <td>${dot} ${e.name}</td>
      <td>${e.is_dir ? (e.size ? fmtSize(e.size) : "—") : fmtSize(e.size)}</td>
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

async function zipTask(paths, name, dir) {
  const d = await api("/api/zip_task", { method: "POST",
    json: { paths, name: name || "archive.zip", dir: dir || "" } });
  toast("Création du zip ajoutée à la file (tâche #" + d.task_id + ")", "success");
  showView("tasks");
}

async function zipSelection() {
  if (!SEL.size) return;
  await zipTask(Array.from(SEL), "selection.zip", "");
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

/* ---------- favoris / marqueurs ---------- */
async function toggleFav(name, isFav) {
  await api("/api/favorites", { method: "POST", json: { path: CWD ? CWD + "/" + name : name } });
  toast(isFav ? "Retiré des favoris" : "Ajouté aux favoris", "success", 2500);
  loadTree();
}
async function setMarker(name, color) {
  await api("/api/marker", { method: "POST", json: { path: CWD ? CWD + "/" + name : name, color: color || null } });
  loadTree();
}

/* ---------- suggestions ---------- */
async function loadSuggestions(refresh) {
  const box = $("#suggList");
  box.innerHTML = `<span class="muted">Analyse en cours…</span>`;
  const d = await api("/api/suggestions" + (refresh ? "?refresh=1" : ""));
  if (!d.suggestions.length) {
    box.innerHTML = `<span class="muted">Rien à signaler 👍</span>`;
    return;
  }
  box.innerHTML = "";
  for (const s of d.suggestions) {
    const card = document.createElement("div");
    card.className = "suggcard";
    let filesHtml = "";
    for (const f of (s.files || [])) {
      filesHtml += `<div class="suggfile"><span title="${f.path}">${f.name}</span>
        <span>${fmtSize(f.size)}</span>
        <button onclick="deleteByPath('${esc(f.path)}')">🗑️</button>
        ${s.kind === "compress" ? `<button onclick="quickCompress('${esc(f.path)}')">⚙️ Compresser</button>` : ""}</div>`;
    }
    let groupsHtml = "";
    for (const g of (s.groups || [])) {
      groupsHtml += `<div class="sugggroup">` + g.map((f, i) =>
        `<div class="suggfile"><span title="${f.path}">${f.name}</span><span>${fmtSize(f.size)}</span>
         <button ${i === 0 ? "disabled title=\"à garder\"" : `onclick="deleteByPath('${esc(f.path)}')"`}>${i === 0 ? "👍 garder" : "🗑️"}</button></div>`).join("") + `</div>`;
    }
    card.innerHTML = `<div class="sugghead"><b>${s.icon || "💡"} ${s.title}</b>
      ${s.gain ? `<span class="muted">gain possible : ${fmtSize(s.gain)}</span>` : ""}</div>
      <div class="muted">${s.detail || ""}</div>${filesHtml}${groupsHtml}
      ${s.kind === "trash" ? `<button onclick="emptyTrashFromSugg()">🗑️ Vider la corbeille</button>` : ""}`;
    box.appendChild(card);
  }
}
async function deleteByPath(p) {
  if (!confirm("Mettre « " + p.split("/").pop() + " » à la corbeille ?")) return;
  await api("/api/delete", { method: "POST", json: { path: p } });
  toast("Mis à la corbeille", "success");
  loadSuggestions(true);
}
async function quickCompress(p) {
  await api("/api/task", { method: "POST", json: { path: p, kind: "compress", format: "mp4",
    crf: "26", replace_original: true, keep_if_smaller: true } });
  toast("Compression ajoutée à la file (remplacement seulement si plus petit)", "success");
}
async function emptyTrashFromSugg() {
  if (!confirm("Vider définitivement la corbeille ?")) return;
  const d = await api("/api/empty_trash", { method: "POST" });
  ME.remaining_bytes = d.remaining_bytes; renderQuota();
  toast("Corbeille vidée", "success");
  loadSuggestions(true);
}

/* ---------- boîte de liens yt-dlp ---------- */
async function loadLinks() {
  const d = await api("/api/dl_links");
  $("#dlInfo").textContent = d.ytdlp ? "" : "⚠️ yt-dlp absent sur le serveur.";
  const rows = $("#dlRows");
  rows.innerHTML = "";
  for (const l of d.links) {
    const tr = document.createElement("tr");
    const label = l.title || l.url;
    const running = ["pending", "active"].includes(l.status);
    const pct = l.status === "active" && l.progress ?
      `<div class="progressline"><div style="width:${l.progress}%"></div></div> ${l.progress.toFixed(0)}%` : "";
    let actions = "";
    if (["error", "cancelled"].includes(l.status))
      actions += `<button onclick="retryLink(${l.id})">↻ Relancer</button>`;
    actions += `<button onclick="removeLink(${l.id}, ${running})">✖ Retirer</button>`;
    tr.innerHTML = `<td class="dlurl ${l.status === "done" ? "done" : ""}" title="${l.url}">${label}</td>
      <td><span class="st st-${l.status === "active" ? "running" : l.status}">${dlLabel(l.status)}</span> ${pct}</td>
      <td>${l.size ? fmtSize(l.size) : "—"}</td>
      <td class="muted">${l.error || (l.status === "pending" ? (l.task_message || "en file") : "")}</td>
      <td class="rowactions">${actions}</td>`;
    rows.appendChild(tr);
  }
}
function dlLabel(s) {
  return { pending: "⏳ en file", active: "▶️ en cours", done: "✅ téléchargé",
    error: "❌ échec", cancelled: "✖️ annulé" }[s] || s;
}
async function addLinks() {
  const urls = $("#dlUrls").value.split("\n").map(s => s.trim()).filter(Boolean);
  if (!urls.length) { toast("Collez au moins un lien.", "error"); return; }
  const json = { urls, dir: $("#dlDir").value.trim() || "Téléchargements",
    quality: $("#dlQuality").value, compress: $("#dlCompress").checked };
  if (json.compress) {
    json.compress_format = $("#dlCfmt").value;
    json.compress_scale = +$("#dlCscale").value || null;
    json.compress_crf = +$("#dlCcrf").value || 26;
  }
  await api("/api/dl_links", { method: "POST", json });
  $("#dlUrls").value = "";
  toast("Liens ajoutés à la file", "success");
  loadLinks();
}
async function retryLink(id) {
  await api("/api/dl_links/" + id + "/retry", { method: "POST" });
  toast("Relancé — la reprise se fera là où le téléchargement s'était arrêté.", "success");
  loadLinks();
}
async function removeLink(id, running) {
  if (running && !confirm("Ce téléchargement est en file/en cours : l'annuler et retirer le lien ?")) return;
  await api("/api/dl_links/" + id, { method: "DELETE" });
  loadLinks();
}

/* ---------- favoris (vue) ---------- */
async function loadFavorites() {
  const d = await api("/api/favorites");
  const rows = $("#favRows");
  rows.innerHTML = "";
  $("#favEmpty").classList.toggle("hidden", d.favorites.length > 0);
  for (const f of d.favorites) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td class="icon">${ICONS[f.kind] || "📄"}</td>
      <td title="${f.path}">${f.name}</td>
      <td>${f.is_dir ? (f.size ? fmtSize(f.size) : "—") : fmtSize(f.size)}</td><td>${fmtDate(f.mtime)}</td>
      <td class="rowactions">
        ${!f.is_dir && ["photo", "video", "audio", "pdf", "text"].includes(f.kind) ?
          `<button onclick="viewFile('${esc(f.name)}','${f.kind}','${esc(f.path)}')">Voir</button>` : ""}
        ${!f.is_dir ? `<button onclick="location.href='/api/download?path=${encodeURIComponent(f.path)}'">⬇️</button>` : ""}
        <button onclick="unfav('${esc(f.path)}')">☆ Retirer</button>
      </td>`;
    rows.appendChild(tr);
  }
}
async function unfav(p) {
  await api("/api/favorites", { method: "POST", json: { path: p } });
  loadFavorites();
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

/* ---------- upload (dock de progression en bas à droite) ---------- */
function newUploadId() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
}

function postForm(url, fd, onprog) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => { if (onprog && e.lengthComputable) onprog(e.loaded, e.total); };
    xhr.onload = () => {
      if (xhr.status === 401) { location.href = "/login"; reject(new Error("unauthorized")); return; }
      const data = xhr.response || {};
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new Error(data.message || data.error || ("Erreur " + xhr.status)));
    };
    xhr.onerror = () => reject(new Error("connexion interrompue"));
    xhr.send(fd);
  });
}

function upRow(name, dir) {
  const row = document.createElement("div");
  row.className = "uprow";
  const dest = dir ? "📁 " + dir : "🏠 racine";
  row.innerHTML = `<div class="upname" title="${name}"></div>
    <div class="upmeta"><span class="updest">vers ${dest}</span> — <span class="upst">en attente…</span></div>
    <div class="progressline"><div style="width:0"></div></div>`;
  row.querySelector(".upname").textContent = name;
  $("#upRows").appendChild(row);
  $("#uploadDock").classList.remove("hidden");
  return row;
}

async function uploadFiles(files) {
  if (ME.remaining_bytes <= 0) { toast("Quota dépassé : upload impossible.", "error"); return; }
  const list = Array.from(files);
  if (!list.length) return;
  /* destination decidee UNE SEULE FOIS pour tout le lot (selection Ctrl):
     tous les fichiers de la selection vont au meme endroit, fige au clic,
     meme si l'utilisateur change de dossier pendant le transfert */
  const batchDir = CWD;
  for (const file of list) {
    const targetDir = batchDir;
    const row = upRow(file.name, targetDir);
    const st = row.querySelector(".upst");
    const bar = row.querySelector(".progressline > div");
    try {
      const uploadId = newUploadId();
      const CHUNK = 1 * 1024 * 1024;   // 1 Mo : plus leger par requete sur la vieille machine 32 bits
      const total = file.size || 1;
      const send = (offset, blob) => {
        let lastT = 0, lastB = 0;
        const fd = new FormData();
        fd.append("upload_id", uploadId);
        fd.append("offset", offset);
        fd.append("dir", targetDir);
        fd.append("blob", blob);
        return postForm("/api/upload_chunk", fd, (loaded, t) => {
          const done = offset + loaded;
          const pct = Math.min(100, Math.round(done / total * 100));
          bar.style.width = pct + "%";
          const now = Date.now();
          if (loaded > 0 && now - lastT > 500) {
            const bps = lastB ? (loaded - lastB) * 1000 / (now - lastT) : 0;
            lastT = now; lastB = loaded;
            if (bps > 0) {
              const eta = fmtDur((total - done) / bps * 1000);
              st.textContent = pct + "% — " + fmtSize(bps) + "/s — reste " + eta;
            } else st.textContent = pct + "%";
          }
        });
      };
      if (file.size === 0) {
        await send(0, file.slice(0, 0));
      } else {
        for (let offset = 0; offset < file.size; offset += CHUNK) {
          await send(offset, file.slice(offset, Math.min(offset + CHUNK, file.size)));
        }
      }
      st.textContent = "finalisation…";
      const fd = new FormData();
      fd.append("upload_id", uploadId);
      fd.append("dir", targetDir);
      fd.append("name", file.name);
      const res = await postForm("/api/upload_finalize", fd);
      ME.remaining_bytes = res.remaining_bytes;
      bar.style.width = "100%";
      st.textContent = "✓ importé — " + (res.path || "?");   // chemin final reel confirme par le serveur
      row.classList.add("upok");
      setTimeout(() => { row.remove(); if (!$("#upRows").children.length) $("#uploadDock").classList.add("hidden"); }, 4000);
    } catch (e) {
      st.textContent = "✗ " + (e.message || "échec");
      row.classList.add("upfail");
      toast("Import échoué pour « " + file.name + " » : " + (e.message || "erreur"), "error", 9000);
    }
  }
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
    // place 1 en attente = prochaine a demarrer (file vide) : on n'affiche
    // pas "en cours" si la tache ne l'est pas encore
    const pos = t.out_of_queue ? "🚫 hors file" :
      (t.status === "running") ? "▶️ en cours" :
      (t.position ? (t.position === 1 ? "1ᵉʳ (prochain)" : `${t.position}ᵉ`) : "—");
    const blocked = t.blocked && t.status === "pending";
    const eta = blocked ? "—" : (t.status === "running" || t.status === "pending") ? fmtEta(t.eta_seconds) : "—";
    const wall = blocked ? "—" :
      (t.status === "pending" && t.eta_wall_ts) ? "≈ " + new Date(t.eta_wall_ts * 1000).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) :
      (t.status === "running" && t.eta_wall_ts) ? "≈ " + new Date(t.eta_wall_ts * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }) : "—";
    const kindLabel = { download: "⬇️ téléchargement", zip: "🗜️ zip", document: "📄 document",
      convert: "🔄 conversion", compress: "🗜️ compression", cut: "✂️ découpe",
      update: "⬆️ mise à jour", sysupdate: "🚀 mise à jour système" }[t.kind] || t.kind;
    const name = t.kind === "download" ? (t.params?.url || t.src) :
      t.kind === "update" ? (t.params?.module || "yt-dlp") :
      t.kind === "sysupdate" ? (t.params?.name || t.params?.url || "depuis GitHub") :
      (t.src || "").split("/").pop();
    tr.innerHTML = `<td>${t.id}</td><td title="${t.src}">${name}</td>
      <td>${kindLabel}</td>
      <td><span class="st st-${t.status}">${stLabel(t.status)}</span></td>
      <td>${pos}</td><td>${eta}</td><td>${wall}</td><td>${pct}</td>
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
    fmtSize(data.entries.reduce((a, e) => a + e.size, 0)) +
    ` (purge automatique après ${data.trash_days} jours)`;
  const rows = $("#trashRows");
  rows.innerHTML = "";
  for (const e of data.entries) {
    const tr = document.createElement("tr");
    let actions = `<button onclick="restoreItem('${esc(e.name)}')">♻️ Restaurer</button>`;
    if (!e.is_dir) {
      if (["photo", "video", "audio", "pdf", "text"].includes(e.kind))
        actions += `<button onclick="viewTrash('${esc(e.name)}','${e.kind}')">Voir</button>`;
      actions += `<button onclick="downloadTrash('${esc(e.name)}')">⬇️</button>`;
    }
    actions += `<button class="danger" onclick="killItem('${esc(e.name)}')">❌ Définitivement</button>`;
    tr.innerHTML = `<td>${e.original}</td><td>${e.is_dir ? (e.size ? fmtSize(e.size) : "dossier") : fmtSize(e.size)}</td>
      <td>${fmtDate(e.deleted_at)}</td>
      <td>${e.days_left <= 0 ? "imminente" : "dans " + e.days_left + " j"}</td>
      <td class="rowactions">${actions}</td>`;
    rows.appendChild(tr);
  }
}
function viewTrash(name, kind) {
  const url = "/api/trash/raw?name=" + encodeURIComponent(name);
  const c = $("#viewerContent");
  $("#viewerName").textContent = "[corbeille] " + name;
  if (kind === "photo") c.innerHTML = `<img src="${url}">`;
  else if (kind === "video") c.innerHTML = `<video controls src="${url}"></video>`;
  else if (kind === "audio") c.innerHTML = `<audio controls src="${url}"></audio>`;
  else c.innerHTML = `<iframe src="${url}" style="width:94vw;height:82vh;border:0"></iframe>`;
  openModal("viewer");
}
function downloadTrash(name) {
  location.href = "/api/trash/download?name=" + encodeURIComponent(name);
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
  if (v === "links") loadLinks();
  if (v === "favorites") loadFavorites();
  if (v === "trash") loadTrash();
}

/* ---------- init ---------- */
document.addEventListener("DOMContentLoaded", async () => {
  // branchement défensif d'abord : si une donnée initiale échoue (session
  // expirée, serveur qui redémarre), les boutons restent fonctionnels
  const on = (sel, ev, fn) => { const el = $(sel); if (el) el[ev] = fn; };
  $$(".tab[data-view]").forEach(b => b.onclick = () => showView(b.dataset.view));
  $$(".gkind").forEach(b => b.onclick = () => {
    $$(".gkind").forEach(x => x.classList.remove("active"));
    b.classList.add("active");
    loadGallery(b.dataset.kind);
  });
  on("#bell", "onclick", () => {
    $("#notifPanel").classList.toggle("hidden");
    if (!$("#notifPanel").classList.contains("hidden")) {
      api("/api/notifications/read", { method: "POST" }).then(() => {
        ME.unread_notifications = 0; $("#bellCount").classList.add("hidden");
      });
    }
  });
  on("#btnUpload", "onclick", () => $("#fileInput").click());
  on("#fileInput", "onchange", (e) => { uploadFiles(Array.from(e.target.files)); e.target.value = ""; });
  on("#btnMkdir", "onclick", () => promptModal("Nom du nouveau dossier :", "", async (v) => {
    await api("/api/mkdir", { method: "POST", json: { path: CWD ? CWD + "/" + v : v } });
    loadTree();
  }));
  on("#btnZip", "onclick", () => zipTask([CWD || ""], (CWD.split("/").pop() || "archive") + ".zip", ""));
  on("#btnZipSel", "onclick", zipSelection);
  on("#btnDelSel", "onclick", deleteSelection);
  on("#btnEmptyTrash", "onclick", async () => {
    if (!confirm("Vider définitivement la corbeille ?")) return;
    const d = await api("/api/empty_trash", { method: "POST" });
    ME.remaining_bytes = d.remaining_bytes; renderQuota(); loadTrash();
  });
  on("#searchBox", "onkeydown", async (e) => {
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
  on("#btnDlAdd", "onclick", addLinks);
  on("#upClose", "onclick", () => { $("#upRows").innerHTML = ""; $("#uploadDock").classList.add("hidden"); });
  on("#sdCancel", "onclick", async () => {
    try {
      await api("/api/admin/power", { method: "POST", json: { action: "cancel_shutdown" } });
      $("#sdBanner").classList.add("hidden");
      toast("Extinction programmée annulée.", "success");
    } catch (e) { toast("Annulation impossible : " + (e.message || "erreur"), "error"); }
  });
  startHeartbeat();
  try {
    ME = await api("/api/me");
    renderQuota();
    showView("files");
    loadNotifications();
    api("/api/capabilities").then(c => { CAPS = c; }).catch(() => {});
    loadSuggestions(false).catch(() => {});
  } catch (e) {
    toast("Session expirée ou serveur injoignable — rechargez la page.", "error", 10000);
    showView("files");
  }
  setInterval(() => {
    if (CURRENT_VIEW === "tasks") loadTasks();
    if (CURRENT_VIEW === "links") loadLinks();
  }, 4000);
});
