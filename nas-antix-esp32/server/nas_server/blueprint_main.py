import json
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import Blueprint, make_response, redirect, render_template, request

from . import auth, config, db, paths
from . import settings as app_settings

bp = Blueprint("main", __name__)

WEATHER_CODES = {
    0: "Ciel dégagé ☀️", 1: "Plutôt clair 🌤️", 2: "Partiellement nuageux ⛅",
    3: "Couvert ☁️", 45: "Brouillard 🌫️", 48: "Brouillard givrant 🌫️",
    51: "Bruine légère 🌦️", 53: "Bruine 🌦️", 55: "Bruine forte 🌧️",
    61: "Pluie légère 🌦️", 63: "Pluie 🌧️", 65: "Pluie forte 🌧️",
    71: "Neige légère 🌨️", 73: "Neige 🌨️", 75: "Neige forte ❄️",
    80: "Averses 🌦️", 81: "Averses 🌧️", 82: "Fortes averses ⛈️",
    95: "Orage ⛈️", 96: "Orage avec grêle ⛈️", 99: "Orage violent ⛈️",
}


def _fetch_weather():
    """Météo Open-Meteo (sans clé), mise en cache 30 min côté serveur pour
    éviter tout appel API superflu."""
    now = time.time()
    raw = app_settings.get("weather_cache")
    if raw:
        try:
            cached = json.loads(raw)
            if now - cached.get("ts", 0) < 1800:
                return cached.get("data")
        except ValueError:
            pass
    err_ts = app_settings.get_float("weather_err_ts", 0)
    if now - err_ts < 600:
        return None
    lat = app_settings.get("weather_lat") or "50.85"
    lon = app_settings.get("weather_lon") or "4.35"
    qs = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "current_weather": "true",
        "timezone": "auto", "windspeed_unit": "kmh",
    })
    try:
        with urllib.request.urlopen("https://api.open-meteo.com/v1/forecast?" + qs,
                                    timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cw = data.get("current_weather") or {}
        info = {
            "temp": round(cw.get("temperature", 0)),
            "wind": round(cw.get("windspeed", 0)),
            "text": WEATHER_CODES.get(int(cw.get("weathercode", 0)), ""),
            "city": app_settings.get("weather_city") or "",
        }
        app_settings.set("weather_cache", json.dumps({"ts": now, "data": info}))
        return info
    except (urllib.error.URLError, OSError, ValueError):
        app_settings.set("weather_err_ts", now)
        return None


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        user = db.get_user_by_name(username)
        if user and db.verify_password(password, user["pass_hash"]):
            token = auth.create_session(user["id"], config.get("session_days"))
            db.log_activity(user["id"], "login")
            resp = make_response(redirect("/"))
            resp.set_cookie("nas_session", token, httponly=True, samesite="Lax",
                            max_age=config.get("session_days") * 86400)
            return resp
        error = "Pseudo ou mot de passe incorrect."
        db.log_activity(None, "login_failed", username)
    return render_template("login.html", error=error, weather=_fetch_weather())


@bp.route("/logout")
def logout():
    auth.destroy_session()
    resp = make_response(redirect("/login"))
    resp.delete_cookie("nas_session")
    return resp


@bp.route("/")
def index():
    user = paths.current_user()
    if not user:
        return redirect("/login")
    auth.touch_activity()
    return render_template("cloud.html", user=user)


@bp.route("/admin")
def admin_page():
    user = paths.current_user()
    if not user or not user["is_admin"]:
        return redirect("/")
    auth.touch_activity()
    return render_template("admin.html", user=user)


@bp.route("/api/hb")
def heartbeat():
    """Battement de cœur du navigateur (toutes les ~5 s). Si une extinction
    est en cours (n'importe quelle source) -> le JS redirige vers la page
    ESP32. Si le serveur meurt sans avertir (arrêt manuel, coupure), le JS
    le détecte après 3 échecs et redirige aussi."""
    from . import powerctl
    user = paths.current_user()
    if user and request.args.get("vis") == "1":
        # presence d'un onglet VISIBLE = activite. Un onglet CACHE (telephone
        # en poche, onglet oublie) ne compte PLUS : il rafraichissait
        # last_activity en boucle et l'extinction « 30 min d'inactivite »
        # ne se declenchait jamais, meme sans personne devant l'ecran.
        auth.touch_activity()
    now = int(time.time())
    po = float(app_settings.get("poweroff_sent", 0) or 0)
    return {
        "ok": bool(user),
        "maintenance": app_settings.get("maintenance") == "1",
        "shutdown": bool(po and now - po < 300),   # extinction lancée < 5 min
        # extinction PROGRAMMEE en attente (fin des transferts/tâches) :
        # bannière visible par tous, annulable par l'admin
        "pending_shutdown": app_settings.get("esp_shutdown_request") == "1",
        "esp_url": powerctl.esp_url_clients(),   # IP résolue : tous les clients ne font pas de mDNS
        "server_time": now,
    }


@bp.route("/api/me")
def me():
    user = paths.current_user()
    if not user:
        return {"error": "unauthorized"}, 401
    auth.touch_activity()
    unread = db.q1("SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND read=0",
                   (user["id"],))["n"]
    return {
        "username": user["username"],
        "is_admin": bool(user["is_admin"]),
        "quota_bytes": user["quota_bytes"],
        "used_bytes": user["used_bytes"],
        "remaining_bytes": user["quota_bytes"] - user["used_bytes"],
        "unread_notifications": unread,
        # extinction programmee en attente (bouton admin / ESP32) : affichee
        # a tous pour que personne ne soit surpris par une coupure
        "pending_shutdown": app_settings.get("esp_shutdown_request") == "1",
        "server_time": int(time.time()),
    }
