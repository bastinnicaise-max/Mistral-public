import time

from flask import Blueprint, make_response, redirect, render_template, request

from . import auth, config, db, paths

bp = Blueprint("main", __name__)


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
    return render_template("login.html", error=error)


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
        "server_time": int(time.time()),
    }
