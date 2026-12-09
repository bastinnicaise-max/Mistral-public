import json
import os
import secrets

DEFAULTS = {
    "host": "0.0.0.0",
    "port": 8000,
    "data_root": "/media/Donnees/NAS",
    "secret_key": "",
    "bootstrap_admin": {"username": "admin", "password": "admin"},
    "ffmpeg_path": "ffmpeg",
    "ffprobe_path": "ffprobe",
    "session_days": 30,
    "default_quota_gb": 10,
}

SEARCH_PATHS = [
    os.environ.get("NAS_SERVER_CONFIG", ""),
    "/etc/nas-server/config.json",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json"),
]

_raw = {}


def load():
    global _raw
    for p in SEARCH_PATHS:
        if p and os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                _raw = json.load(f)
            _raw["_path"] = p
            break
    else:
        _raw = {"_path": None}
    if not get("secret_key"):
        _raw["secret_key"] = secrets.token_hex(32)
    return _raw


def get(key):
    return _raw.get(key, DEFAULTS.get(key))
