import os
import pty
import re
import shutil
import signal
import subprocess
import threading
import time

from flask import Blueprint, abort, jsonify, request

from . import auth, db, paths, taskrunner
from . import settings as app_settings

bp = Blueprint("admin", __name__, url_prefix="/api/admin")


def _need_admin():
    user = paths.current_user()
    if not user or not user["is_admin"]:
        abort(403)
    return user


def _dir_size(path):
    total = 0
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                pass
    return total


# --- users ----------------------------------------------------------------

@bp.route("/users")
def users():
    _need_admin()
    rows = db.q("SELECT id, username, quota_bytes, used_bytes, is_admin, created FROM users ORDER BY username")
    return jsonify({"users": rows})


@bp.route("/users", methods=["POST"])
def create_user():
    admin = _need_admin()
    data = request.json or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or not password or username.startswith("."):
        return jsonify({"error": "pseudo/mot de passe invalide"}), 400
    if db.get_user_by_name(username):
        return jsonify({"error": "pseudo déjà pris"}), 400
    quota_gb = float(data.get("quota_gb", 10))
    db.ex("INSERT INTO users(username,pass_hash,quota_bytes,used_bytes,is_admin,created) VALUES(?,?,?,?,?,?)",
          (username, db.hash_password(password), int(quota_gb * 1024**3), 0,
           1 if data.get("is_admin") else 0, int(time.time())))
    paths.ensure_dirs(username)
    db.log_activity(admin["id"], "user_create", username)
    return jsonify({"ok": True})


@bp.route("/users/<int:user_id>", methods=["POST"])
def update_user(user_id):
    admin = _need_admin()
    data = request.json or {}
    user = db.get_user(user_id)
    if not user:
        abort(404)
    if "quota_gb" in data:
        db.ex("UPDATE users SET quota_bytes=? WHERE id=?",
              (int(float(data["quota_gb"]) * 1024**3), user_id))
    if "is_admin" in data:
        if user_id == admin["id"] and not data["is_admin"]:
            return jsonify({"error": "impossible de retirer son propre statut admin"}), 400
        db.ex("UPDATE users SET is_admin=? WHERE id=?", (1 if data["is_admin"] else 0, user_id))
    if data.get("password"):
        db.ex("UPDATE users SET pass_hash=? WHERE id=?",
              (db.hash_password(data["password"]), user_id))
        db.ex("DELETE FROM sessions WHERE user_id=?", (user_id,))
    db.log_activity(admin["id"], "user_update", user["username"])
    return jsonify({"ok": True})


@bp.route("/users/<int:user_id>/delete", methods=["POST"])
def delete_user(user_id):
    admin = _need_admin()
    user = db.get_user(user_id)
    if not user:
        abort(404)
    if user_id == admin["id"]:
        return jsonify({"error": "impossible de supprimer son propre compte"}), 400
    for t in db.q("SELECT * FROM tasks WHERE user_id=? AND status IN ('running','paused')", (user_id,)):
        if t["pid"] and t["pid"] > 1:
            try:
                os.killpg(t["pid"], signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
    db.ex("DELETE FROM sessions WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM notifications WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM tasks WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM trash_items WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM dl_links WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM favorites WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM markers WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM file_stats WHERE user_id=?", (user_id,))
    db.ex("DELETE FROM users WHERE id=?", (user_id,))
    db.log_activity(admin["id"], "user_delete", user["username"])
    return jsonify({"ok": True, "note": "les fichiers de l'utilisateur restent sur le disque"})


@bp.route("/recalc_quota/<int:user_id>", methods=["POST"])
def recalc_quota(user_id):
    _need_admin()
    user = db.get_user(user_id)
    if not user:
        abort(404)
    used = (_dir_size(paths.user_root(user["username"]))
            + _dir_size(paths.trash_root(user["username"])))
    db.ex("UPDATE users SET used_bytes=? WHERE id=?", (used, user_id))
    return jsonify({"ok": True, "used_bytes": used})


# --- settings -------------------------------------------------------------

@bp.route("/settings")
def get_settings():
    _need_admin()
    s = app_settings.all_admin()
    s["disk_free"] = _disk_free()
    s["ytdlp_version"] = taskrunner._ytdlp_version()
    s["update_running"] = db.q1(
        "SELECT COUNT(*) AS n FROM tasks WHERE kind='update' "
        "AND status IN ('pending','running')")["n"] > 0
    return jsonify(s)


@bp.route("/settings", methods=["POST"])
def set_settings():
    admin = _need_admin()
    data = request.json or {}
    allowed = {"inactivity_minutes", "window_start", "window_end", "esp32_url", "esp32_token",
               "esp32_admin_pass", "disk_margin_mb", "trash_days", "weather_lat", "weather_lon", "weather_city"}
    for k, v in data.items():
        if k not in allowed:
            continue
        v = v.strip() if isinstance(v, str) else v
        # secrets : champ laissé vide = on garde la valeur actuelle (jamais d'effacement
        # accidentel) ; URL vide = retour au nom mDNS automatique
        if k == "esp32_token" and not v:
            continue
        if k == "esp32_admin_pass" and not v:
            continue
        if k == "esp32_url" and not v:
            v = "http://nas-power.local"
        app_settings.set(k, v)
    db.log_activity(admin["id"], "settings", str({k: data[k] for k in data if k in allowed}))
    return jsonify({"ok": True})


def _disk_free():
    from . import config
    try:
        st = os.statvfs(config.get("data_root"))
        return {"free_bytes": st.f_bavail * st.f_frsize, "total_bytes": st.f_blocks * st.f_frsize}
    except OSError:
        return {"free_bytes": 0, "total_bytes": 0}


# --- tasks / activity / power --------------------------------------------

@bp.route("/tasks")
def all_tasks():
    admin = _need_admin()
    # l'admin consulte la liste : SES taches terminees sont marquees vues
    # (celles des autres utilisateurs ne sont marquees que par leur owner)
    db.ex("UPDATE tasks SET seen=? WHERE user_id=? AND seen=0 "
          "AND status IN ('done','failed','cancelled')", (int(time.time()), admin["id"]))
    rows = db.q("SELECT t.*, u.username FROM tasks t JOIN users u ON u.id=t.user_id "
                "ORDER BY t.id DESC LIMIT 200")
    return jsonify({"tasks": rows, "ffmpeg": bool(taskrunner.FFMPEG)})


@bp.route("/update_ytdlp", methods=["POST"])
def update_ytdlp():
    """Lance la mise à jour de yt-dlp en tâche PRIORITAIRE (passe devant toute
    la file, y compris hors fenêtre de travail)."""
    admin = _need_admin()
    dup = db.q1("SELECT id FROM tasks WHERE kind='update' AND status IN ('pending','running')")
    if dup:
        return jsonify({"ok": True, "task_id": dup["id"],
                        "note": "une mise à jour est déjà en file/en cours"})
    task_id = taskrunner.create_task(admin, "update", {"module": "yt-dlp"}, "yt-dlp",
                                     priority=1)
    db.log_activity(admin["id"], "update_ytdlp", "tâche #%d" % task_id)
    return jsonify({"ok": True, "task_id": task_id})


@bp.route("/maintenance", methods=["GET", "POST"])
def maintenance():
    admin = _need_admin()
    from . import powerctl
    if request.method == "GET":
        return jsonify({"enabled": powerctl.maintenance_enabled()})
    body = request.json or {}
    on = bool(body.get("enabled"))
    pushed = powerctl.set_maintenance(on)
    return jsonify({"ok": True, "enabled": on, "pushed": pushed,
                    "note": "ESP32 prévenu." if pushed else
                            "⚠️ ESP32 injoignable : le mode sera appliqué au "
                            "prochain contact (le réglage est mémorisé)."})


@bp.route("/selftest/last")
def selftest_last():
    _need_admin()
    import json as _json
    raw = app_settings.get("selftest_last") or ""
    try:
        data = _json.loads(raw)
    except (ValueError, TypeError):
        data = None
    return jsonify({"result": data})


@bp.route("/tasks_pause", methods=["POST"])
def tasks_pause():
    admin = _need_admin()
    pause = 1 if request.json.get("paused") else 0
    app_settings.set("tasks_paused", pause)
    if pause:
        taskrunner.pause_all()
    else:
        taskrunner.resume_all()
    db.log_activity(admin["id"], "tasks_pause", str(bool(pause)))
    return jsonify({"ok": True, "paused": bool(pause)})


@bp.route("/activity")
def activity():
    _need_admin()
    rows = db.q("SELECT a.*, u.username FROM activity a LEFT JOIN users u ON u.id=a.user_id "
                "ORDER BY a.id DESC LIMIT 200")
    return jsonify({"activity": rows})


@bp.route("/power", methods=["POST"])
def power():
    admin = _need_admin()
    from . import powerctl
    action = (request.json or {}).get("action")
    if action == "shutdown":
        app_settings.set("esp_shutdown_request", 1)
        app_settings.set("esp_shutdown_ts", time.time())
        # visible par tout le monde : personne ne doit decouvrir une extinction
        # programmee en voyant ses imports se couper
        for u in db.q("SELECT id FROM users"):
            db.notify(u["id"], "Extinction du NAS programmée : elle aura lieu "
                      "à la fin des tâches et transferts en cours.", kind="info")
        return jsonify({"ok": True, "note": "arrêt après la fin des tâches et transferts actifs"})
    if action == "cancel_shutdown":
        app_settings.set("esp_shutdown_request", 0)
        app_settings.set("esp_shutdown_ts", 0)
        db.log_activity(admin["id"], "poweroff", "extinction programmée annulée")
        return jsonify({"ok": True, "note": "extinction programmée annulée"})
    if action == "shutdown_now":
        powerctl.shutdown_now("arret immediat demande par admin %s" % admin["username"])
        return jsonify({"ok": True})
    if action == "force_off":
        ok = powerctl._esp_request("/api/force_off")
        return jsonify({"ok": ok, "note": "l'ESP32 maintient le bouton 6 s (PC bloqué)"})
    if action == "wake_schedule":
        ok = powerctl.schedule_wake(app_settings.get_int("window_start", 7), 0)
        return jsonify({"ok": ok})
    if action == "wake_clear":
        return jsonify({"ok": powerctl.clear_wake()})
    if action == "esp_sync":
        ok, note = powerctl.provision_esp()
        db.log_activity(admin["id"], "esp_sync", note)
        return jsonify({"ok": ok, "note": note})
    if action == "esp_ping":
        ok = powerctl._esp_request("/api/ping")
        return jsonify({"ok": ok})
    abort(400)


# --- test complet (communication + redémarrage réel via le relais) ---------

@bp.route("/selftest", methods=["POST"])
def selftest():
    admin = _need_admin()
    dup = db.q1("SELECT id FROM tasks WHERE kind='selftest' AND status IN ('pending','running')")
    if dup:
        return jsonify({"ok": True, "task_id": dup["id"],
                        "note": "un test complet est déjà en file/en cours"})
    task_id = taskrunner.create_task(admin, "selftest", {}, "test complet", priority=100)
    db.log_activity(admin["id"], "selftest", "tâche #%d" % task_id)
    return jsonify({"ok": True, "task_id": task_id})


# --- mise à jour logicielle (zip GitHub -> installation -> flash ESP32) ----

GITHUB_ZIP_DEFAULT = "https://github.com/bastinnicaise-max/Mistral-public/archive/refs/heads/main.zip"


def _sysupdate_dup():
    return db.q1("SELECT id FROM tasks WHERE kind='sysupdate' "
                 "AND status IN ('pending','running')")


@bp.route("/sysupdate/status")
def sysupdate_status():
    _need_admin()
    from . import powerctl
    try:
        ok_esp = powerctl.esp_healthy()
    except Exception:
        ok_esp = False
    return jsonify({
        "last": app_settings.get("sysupdate_last") or "",
        "esp": ok_esp,
        "running": bool(_sysupdate_dup()),
        "default_url": GITHUB_ZIP_DEFAULT,
    })


@bp.route("/sysupdate/upload", methods=["POST"])
def sysupdate_upload():
    admin = _need_admin()
    if _sysupdate_dup():
        return jsonify({"ok": True, "note": "une mise à jour est déjà en file/en cours"})
    f = request.files.get("zip")
    if f is None or not f.filename.lower().endswith(".zip"):
        abort(400)
    os.makedirs(paths.tmp_dir(), exist_ok=True)
    dest = os.path.join(paths.tmp_dir(), "sysupdate_%d.zip" % int(time.time() * 1000))
    f.save(dest)
    if os.path.getsize(dest) < 1000:
        os.remove(dest)
        abort(400)
    task_id = taskrunner.create_task(admin, "sysupdate", {"zip": dest, "name": f.filename},
                                     "mise à jour logiciel", priority=99)
    db.log_activity(admin["id"], "sysupdate", "tâche #%d (%s)" % (task_id, f.filename))
    return jsonify({"ok": True, "task_id": task_id})


@bp.route("/sysupdate/fetch", methods=["POST"])
def sysupdate_fetch():
    admin = _need_admin()
    if _sysupdate_dup():
        return jsonify({"ok": True, "note": "une mise à jour est déjà en file/en cours"})
    url = ((request.json or {}).get("url") or "").strip() or GITHUB_ZIP_DEFAULT
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or "").lower()
    if host not in ("github.com", "www.github.com", "codeload.github.com"):
        abort(400)
    task_id = taskrunner.create_task(admin, "sysupdate", {"url": url},
                                     "mise à jour logiciel", priority=99)
    db.log_activity(admin["id"], "sysupdate", "tâche #%d (%s)" % (task_id, url))
    return jsonify({"ok": True, "task_id": task_id})


# --- terminal interactif (PTY réel, admin uniquement) ----------------------

TERM_IDLE_MAX = 15 * 60
TERM_MAX = 2
TERM_BUF_MAX = 200 * 1024

_terminals = {}
_term_lock = threading.Lock()
_term_next = [1]


# Nettoyage de l'affichage : les programmes plein écran/apt envoient des
# séquences d'échappement (couleurs, curseur, bracketed paste [?2004h/l…)
# et des retours chariot seuls pour réécrire une ligne (barres de progression).
# On retire les sequences ANSI et on transforme CRLF en LF ; les CR seuls
# sont CONSERVES : c'est le navigateur qui les applique (reecriture ligne).
TERM_ANSI_RE = re.compile(
    rb"\x1b\[[0-9;?<=>!]*[ -/]*[@-~]"       # CSI : couleurs, curseur, ?2004h/l…
    rb"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"   # OSC : titre de fenêtre…
    rb"|\x1b[()][0-9A-B]"                    # sélection de jeu de caractères
    rb"|\x1b[=>cM78]"                        # clavier, reset, save/restore
)


def _term_clean(data):
    data = data.replace(b"\r\n", b"\n")
    return TERM_ANSI_RE.sub(b"", data)


# Terminaux graphiques capables d'afficher la fenêtre miroir sur l'écran du PC
# (antiX). Le premier qui reste en vie 1,5 s est retenu ; sinon pas de miroir.
TERM_MIRROR_CANDIDATES = ["xterm", "lxterminal", "roxterm", "xfce4-terminal",
                          "sakura", "st", "urxvt", "terminator", "konsole",
                          "mate-terminal", "gnome-terminal"]


class _Term:
    def __init__(self):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ["TERM"] = "xterm-256color"
            try:
                os.execvp("bash", ["bash", "--norc", "-i"])
            except Exception:
                os._exit(1)
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.last = time.time()
        self.alive = True
        # fermeture différée (commande en cours au moment de la fermeture) :
        # close_deadline = date limite absolue (gros timeout : 1 h)
        self.close_deadline = 0.0
        # miroir sur l'écran du PC (fenêtre qui affiche la même chose que le web)
        self.mirror_fd = None
        self.mirror_proc = None
        self.mirror_fifo = None
        self._start_mirror()
        threading.Thread(target=self._reader, daemon=True).start()

    # --- miroir écran physique ------------------------------------------------
    def _start_mirror(self):
        try:
            term = next((shutil.which(c) for c in TERM_MIRROR_CANDIDATES
                         if shutil.which(c)), None)
            if not term:
                return
            fifo = "/tmp/nas-term-%d.fifo" % self.pid
            if os.path.exists(fifo):
                os.remove(fifo)
            os.mkfifo(fifo, 0o600)
            env = dict(os.environ)
            env.setdefault("DISPLAY", ":0")
            xa = os.path.expanduser("~/.Xauthority")
            if os.path.isfile(xa):
                env.setdefault("XAUTHORITY", xa)
            # O_RDWR : l'ouverture ne bloque jamais même sans lecteur, et
            # « cat fifo » reste en vie tant qu'on ne ferme pas ce descripteur
            fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
            proc = subprocess.Popen(
                [term, "-e", "cat", fifo], env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.5)
            if proc.poll() is not None:
                # ce terminal ne connaît pas « -e cat fichier » : suivant
                proc.wait()
                os.close(fd)
                os.remove(fifo)
                return
            self.mirror_fd = fd
            self.mirror_proc = proc
            self.mirror_fifo = fifo
        except Exception:
            self._stop_mirror()

    def _stop_mirror(self):
        # fermer le descripteur -> EOF -> « cat » se termine -> la fenêtre
        # graphique se ferme toute seule ; on force à 10 s au cas où
        if self.mirror_fd is not None:
            try:
                os.close(self.mirror_fd)
            except OSError:
                pass
            self.mirror_fd = None
        if self.mirror_fifo:
            try:
                os.remove(self.mirror_fifo)
            except OSError:
                pass
            self.mirror_fifo = None
        if self.mirror_proc is not None:
            proc, self.mirror_proc = self.mirror_proc, None
            def _kill():
                try:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                except Exception:
                    pass
            threading.Timer(10, _kill).start()

    # --- flux -----------------------------------------------------------------
    def _reader(self):
        try:
            while self.alive:
                data = os.read(self.fd, 4096)
                if not data:
                    break
                clean = _term_clean(data)
                with self.lock:
                    self.buf.extend(clean)
                    if len(self.buf) > TERM_BUF_MAX:
                        del self.buf[:len(self.buf) - TERM_BUF_MAX]
                    self.last = time.time()
                self._mirror_write(clean)
        except OSError:
            pass
        self.alive = False

    def _mirror_write(self, clean):
        if self.mirror_fd is None or not clean:
            return
        try:
            os.write(self.mirror_fd, clean)
        except OSError:
            # fenêtre fermée par l'utilisateur : on arrête d'écrire dessus
            try:
                os.close(self.mirror_fd)
            except OSError:
                pass
            self.mirror_fd = None

    def read(self, offset):
        with self.lock:
            data = bytes(self.buf[offset:])
            return offset + len(data), data

    def write(self, data):
        try:
            os.write(self.fd, data.encode("utf-8", "replace"))
            with self.lock:
                self.last = time.time()
            return True
        except OSError:
            self.alive = False
            return False

    def request_close(self):
        """Fermeture demandée depuis le web. Si une commande est en cours
        (sortie fraîche), on DIFFÈRE : la fenêtre miroir et la session
        restent en vie jusqu'à 60 s d'inactivité, avec un gros timeout
        absolu d'une heure."""
        with self.lock:
            busy = (time.time() - self.last) < 3.0
        if busy and not self.close_deadline:
            self.close_deadline = time.time() + 3600
            return False   # reporté
        self.close()
        return True

    def close(self):
        self.alive = False
        self._stop_mirror()
        try:
            os.kill(self.pid, signal.SIGHUP)
        except (OSError, ProcessLookupError):
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass


def _term_watchdog():
    """Vigile hors requêtes : purge des sessions mortes/inactives et
    application des fermetures différées (commande en cours)."""
    while True:
        time.sleep(10)
        now = time.time()
        victims = []
        victims_terms = []
        with _term_lock:
            for k, t in list(_terminals.items()):
                with t.lock:
                    idle = now - t.last
                if not t.alive or idle > TERM_IDLE_MAX:
                    victims.append(k)
                elif t.close_deadline and (idle > 60 or now >= t.close_deadline):
                    victims.append(k)
                else:
                    continue
                # on collecte l'objet AVANT le pop (sinon close() est perdu)
                victims_terms.append(_terminals.pop(k, None))
        # close() hors du lock : il peut etre long (kill, fifo...)
        for t in victims_terms:
            if t:
                t.close()


_term_watchdog_started = False
_term_watchdog_lock = threading.Lock()


def _ensure_term_watchdog():
    global _term_watchdog_started
    with _term_watchdog_lock:
        if not _term_watchdog_started:
            _term_watchdog_started = True
            threading.Thread(target=_term_watchdog, daemon=True).start()


def _term_reap():
    now = time.time()
    for k in [k for k, t in _terminals.items()
              if not t.alive or now - t.last > TERM_IDLE_MAX]:
        _terminals.pop(k).close()


@bp.route("/terminal/open", methods=["POST"])
def terminal_open():
    _need_admin()
    with _term_lock:
        _term_reap()
        while len(_terminals) >= TERM_MAX:
            oldest = min(_terminals, key=lambda k: _terminals[k].last)
            _terminals.pop(oldest).close()
        try:
            term = _Term()
        except (OSError, ImportError):
            abort(500)
        tid = _term_next[0]
        _term_next[0] += 1
        _terminals[tid] = term
    _ensure_term_watchdog()
    return jsonify({"ok": True, "id": tid, "offset": 0, "data": ""})


@bp.route("/terminal/read")
def terminal_read():
    _need_admin()
    tid = request.args.get("id", 0, type=int)
    offset = request.args.get("offset", 0, type=int)
    with _term_lock:
        _term_reap()
        term = _terminals.get(tid)
    if term is None:
        return jsonify({"ok": False, "alive": False, "data": "", "offset": offset})
    new_off, data = term.read(offset)
    return jsonify({"ok": True, "alive": term.alive,
                    "data": data.decode("utf-8", "replace"), "offset": new_off})


@bp.route("/terminal/write", methods=["POST"])
def terminal_write():
    _need_admin()
    body = request.json or {}
    tid = int(body.get("id", 0))
    data = str(body.get("data", ""))
    with _term_lock:
        _term_reap()
        term = _terminals.get(tid)
    if term is None:
        return jsonify({"ok": False, "alive": False})
    return jsonify({"ok": term.write(data), "alive": term.alive})


@bp.route("/terminal/close", methods=["POST"])
def terminal_close():
    _need_admin()
    tid = int((request.json or {}).get("id", 0))
    deferred = False
    with _term_lock:
        term = _terminals.get(tid)
        if term is not None:
            deferred = not term.request_close()
            if not deferred:
                _terminals.pop(tid, None)
    if term is not None and not deferred:
        term.close()
    return jsonify({"ok": True, "deferred": deferred})
