import time

from flask import Blueprint, jsonify, request

from . import db
from . import settings as app_settings

bp = Blueprint("esp32", __name__, url_prefix="/esp32")


def _check_token():
    token = request.headers.get("X-ESP-Token", "")
    expected = app_settings.get("esp32_token", "")
    return bool(expected) and token == expected


def _pc_state():
    running = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE status='running'")["n"]
    # meme filtre que _tick : un import bloque faute d'espace (message
    # « Liberez de l'espace ») n'est pas une tache qui justifie un reveil
    waiting = db.q1(
        "SELECT COUNT(*) AS n FROM tasks WHERE (status='paused' OR "
        "(status='pending' AND message != 'Libérez de l''espace pour continuer'))"
    )["n"]
    po = float(app_settings.get("poweroff_sent", 0) or 0)
    return {
        "ok": True,
        "time": int(time.time()),
        "tasks_running": running,
        "tasks_waiting": waiting,
        "tasks_paused_flag": app_settings.get("tasks_paused") == "1",
        # extinction volontaire recente (< 10 min) : l'ESP32 s'en sert pour sa
        # veille anti-crash (ne JAMAIS rallumer un arret demande par le serveur)
        "poweroff": bool(po and time.time() - po < 600),
        # fenetre de travail : le firmware l'utilise pour sa veille anti-crash
        "win_start": int(app_settings.get_float("window_start", 7)),
        "win_end": int(app_settings.get_float("window_end", 18)),
    }


@bp.route("/register", methods=["POST"])
def register():
    """The ESP32 announces its own IP (DHCP-friendly): we update esp32_url."""
    if not _check_token():
        return jsonify({"ok": False, "error": "bad token"}), 403
    ip = ((request.json or {}).get("ip") or "").strip()
    parts = ip.split(".")
    if len(parts) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
        return jsonify({"ok": False, "error": "bad ip"}), 400
    url = "http://%s" % ip
    if app_settings.get("esp32_url") != url:
        app_settings.set("esp32_url", url)
        db.log_activity(None, "esp_register", "adresse ESP32 -> %s" % url)
    return jsonify({"ok": True, "esp32_url": url})


def _note_esp_ip():
    """L'ESP32 ping toutes les 5 s : son IP source est la source de vérité la
    plus fiable pour REDIRIGER les navigateurs. Les téléphones ne savent pas
    résoudre le mDNS « .local », et la résolution côté serveur (nss-mdns/
    avahi) peut échouer — on renvoyait alors nas-power.local aux clients."""
    ip = (request.remote_addr or "").strip()
    parts = ip.split(".")
    if len(parts) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
        return
    if not (ip.startswith("192.168.") or ip.startswith("10.")
            or ip.startswith("172.") or ip == "127.0.0.1"):
        return
    url = "http://%s" % ip
    if app_settings.get("esp_ip_resolved") != url:
        app_settings.set("esp_ip_resolved", url)
    app_settings.set("esp_ip_ts", int(time.time()))


@bp.route("/ping")
def ping():
    """Poll endpoint for the ESP32 (every 5 s). Does NOT count as user activity."""
    if not _check_token():
        return jsonify({"ok": False, "error": "bad token"}), 403
    _note_esp_ip()
    return jsonify(_pc_state())


@bp.route("/status")
def status():
    """Same as /ping but without token (local diagnostics only)."""
    return jsonify(_pc_state())


@bp.route("/shutdown", methods=["POST"])
def shutdown():
    """ESP32 asks for shutdown. Graceful by default (finish tasks), ?force=1 for immediate."""
    if not _check_token():
        return jsonify({"ok": False, "error": "bad token"}), 403
    if request.args.get("force") == "1":
        from . import powerctl
        powerctl.shutdown_now("arret force demande par ESP32")
        return jsonify({"ok": True, "mode": "force"})
    app_settings.set("esp_shutdown_request", 1)
    return jsonify({"ok": True, "mode": "graceful",
                    "note": "le serveur s'eteindra apres la fin des taches actives"})


@bp.route("/wake_schedule")
def wake_schedule():
    if not _check_token():
        return jsonify({"ok": False, "error": "bad token"}), 403
    # meme filtre que _tick : un import bloque faute d'espace (message
    # « Liberez de l'espace ») n'est pas une tache qui justifie un reveil
    waiting = db.q1(
        "SELECT COUNT(*) AS n FROM tasks WHERE (status='paused' OR "
        "(status='pending' AND message != 'Libérez de l''espace pour continuer'))"
    )["n"]
    return jsonify({
        "wake_hour": app_settings.get_int("window_start", 7) if waiting else None,
        "tasks_waiting": waiting,
    })
