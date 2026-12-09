import json

from . import db

_DEFAULTS = {
    "inactivity_minutes": "30",
    "window_start": "7",
    "window_end": "18",
    "esp32_url": "",
    "esp32_token": "",
    "esp32_admin_pass": "",
    "tasks_paused": "0",
    "last_activity": "0",
    "poweroff_sent": "0",
    "esp_shutdown_request": "0",
    "disk_margin_mb": "500",
    "trash_days": "30",
    "suggest_unused_days": "90",
    "weather_lat": "50.85",
    "weather_lon": "4.35",
    "weather_city": "",
    "weather_cache": "",
    "weather_err_ts": "0",
}


def get(key, default=None):
    row = db.q1("SELECT value FROM settings WHERE key=?", (key,))
    if row is not None:
        return row["value"]
    return _DEFAULTS.get(key, default)


def set(key, value):
    db.ex(
        "INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def get_int(key, default=0):
    try:
        return int(float(get(key, default)))
    except (TypeError, ValueError):
        return int(default)


def get_float(key, default=0.0):
    try:
        return float(get(key, default))
    except (TypeError, ValueError):
        return float(default)


def all_admin():
    keys = [
        "inactivity_minutes",
        "window_start",
        "window_end",
        "esp32_url",
        "esp32_token",
        "esp32_admin_pass",
        "tasks_paused",
        "disk_margin_mb",
        "trash_days",
        "weather_lat",
        "weather_lon",
        "weather_city",
    ]
    return {k: get(k, _DEFAULTS.get(k, "")) for k in keys}


def set_many(d):
    for k, v in d.items():
        if k in _DEFAULTS:
            set(k, v)
