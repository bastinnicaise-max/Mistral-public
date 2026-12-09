import functools
import secrets
import time

from flask import abort, redirect, request

from . import db, paths
from . import settings as app_settings


def create_session(user_id, session_days):
    token = secrets.token_urlsafe(32)
    expires = int(time.time()) + session_days * 86400
    db.ex("INSERT INTO sessions(token,user_id,expires) VALUES(?,?,?)", (token, user_id, expires))
    return token


def destroy_session():
    token = request.cookies.get("nas_session")
    if token:
        db.ex("DELETE FROM sessions WHERE token=?", (token,))


def login_required(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        user = paths.current_user()
        if not user:
            if request.path.startswith("/api/"):
                abort(401)
            return redirect("/login")
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        user = paths.current_user()
        if not user:
            abort(401)
        if not user["is_admin"]:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def touch_activity():
    """Called on every authenticated request except ESP32 endpoints."""
    now = time.time()
    last = float(app_settings.get("last_activity", 0) or 0)
    if now - last > 30:
        app_settings.set("last_activity", now)
