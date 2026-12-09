import os
import signal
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
    _need_admin()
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
        return jsonify({"ok": True, "note": "arrêt après la fin des tâches actives"})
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
