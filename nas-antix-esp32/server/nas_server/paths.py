import os
import posixpath
import secrets

from flask import abort, g

from . import db


def user_root(username):
    from . import config
    return os.path.join(config.get("data_root"), "users", username)


def trash_root(username):
    from . import config
    return os.path.join(config.get("data_root"), "trash", username)


def thumbs_dir():
    from . import config
    return os.path.join(config.get("data_root"), "thumbs")


def tmp_dir():
    from . import config
    return os.path.join(config.get("data_root"), "tmp")


def logs_dir():
    from . import config
    return os.path.join(config.get("data_root"), "logs")


def ensure_dirs(username=None):
    from . import config
    base = config.get("data_root")
    for d in [base, os.path.join(base, "users"), os.path.join(base, "trash"),
              thumbs_dir(), tmp_dir(), logs_dir()]:
        os.makedirs(d, exist_ok=True)
    if username:
        os.makedirs(user_root(username), exist_ok=True)
        os.makedirs(trash_root(username), exist_ok=True)


def safe_resolve(base, relpath):
    """Resolve relpath under base; abort(404) on escape attempts."""
    rel = (relpath or "").strip().replace("\\", "/").lstrip("/")
    if rel in ("", "."):
        return base
    if any(part in ("..",) for part in rel.split("/")):
        abort(400, "Chemin invalide")
    path = os.path.normpath(os.path.join(base, rel))
    if not (path == base or path.startswith(base + os.sep)):
        abort(400, "Chemin invalide")
    return path


def rel_to_user(path, username):
    root = user_root(username)
    return os.path.relpath(path, root).replace(os.sep, "/")


def unique_path(path):
    if not os.path.exists(path):
        return path
    d = os.path.dirname(path)
    name, ext = os.path.splitext(os.path.basename(path))
    i = 1
    while True:
        candidate = os.path.join(d, "%s (%d)%s" % (name, i, ext))
        if not os.path.exists(candidate):
            return candidate
        i += 1


def current_user():
    if not hasattr(g, "_user"):
        g._user = None
        from flask import request
        token = request.cookies.get("nas_session")
        if token:
            row = db.q1("SELECT * FROM sessions WHERE token=?", (token,))
            if row and row["expires"] > __import__("time").time():
                g._user = db.get_user(row["user_id"])
    return g._user
