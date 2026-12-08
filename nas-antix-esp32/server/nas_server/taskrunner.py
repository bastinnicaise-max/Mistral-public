import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import traceback

from . import config, db, paths
from . import settings as app_settings

FFMPEG = None
FFPROBE = None


def init_tools():
    global FFMPEG, FFPROBE
    FFMPEG = shutil.which(config.get("ffmpeg_path")) or shutil.which("ffmpeg")
    FFPROBE = shutil.which(config.get("ffprobe_path")) or shutil.which("ffprobe")


AUDIO_DEFAULTS = {
    "mp3": ("libmp3lame", ".mp3"),
    "wav": ("pcm_s16le", ".wav"),
    "ogg": ("libvorbis", ".ogg"),
    "flac": ("flac", ".flac"),
    "m4a": ("aac", ".m4a"),
    "opus": ("libopus", ".opus"),
}

VIDEO_DEFAULTS = {
    "mp4": ("libx264", "aac", ".mp4"),
    "mkv": ("libx264", "aac", ".mkv"),
    "webm": ("libvpx-vp9", "libopus", ".webm"),
    "avi": ("mpeg4", "libmp3lame", ".avi"),
    "mov": ("libx264", "aac", ".mov"),
    "flv": ("flv", "libmp3lame", ".flv"),
}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tiff", ".avif"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus", ".wma", ".aac", ".aiff"}
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".wmv", ".mpg", ".mpeg", ".ts", ".3gp"}


def media_kind(filename):
    ext = os.path.splitext(filename)[1].lower()
    if ext in IMAGE_EXTS:
        return "photo"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    return "other"


# --- ffprobe helpers ------------------------------------------------------

def probe(path):
    if not FFPROBE:
        return {}
    try:
        out = subprocess.run(
            [FFPROBE, "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", path],
            capture_output=True, timeout=60,
        ).stdout
        return json.loads(out or b"{}")
    except Exception:
        return {}


def duration_ms(path):
    info = probe(path)
    try:
        return int(float(info["format"]["duration"]) * 1000)
    except (KeyError, ValueError, TypeError):
        return 0


# --- command building -----------------------------------------------------

def build_ffmpeg_args(task, src, dst):
    p = json.loads(task["params"]) if isinstance(task["params"], str) else dict(task["params"])
    mode = p.get("mode", "convert")
    fmt = (p.get("format") or "").lower().lstrip(".")
    args = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]

    if mode == "cut":
        start = p.get("start") or ""
        end = p.get("end") or ""
        if start:
            args += ["-ss", str(start)]
        args += ["-i", src]
        if end:
            args += ["-to", str(end)]
        if p.get("reencode"):
            args += _encode_args(p, fmt, mode)
        else:
            args += ["-c", "copy"]
        args += ["-avoid_negative_ts", "make_zero"]
        return args + [dst]

    args += ["-i", src]
    args += _encode_args(p, fmt, mode)
    return args + [dst]


def _encode_args(p, fmt, mode):
    args = []
    kind = p.get("media_kind")
    if kind == "audio":
        codec, ext = AUDIO_DEFAULTS.get(fmt, ("libmp3lame", "." + (fmt or "mp3")))
        args += ["-vn", "-c:a", codec]
        if p.get("abitrate"):
            args += ["-b:a", p["abitrate"]]
        return args
    if kind == "photo":
        args += ["-frames:v", "1"]
        if p.get("scale_width"):
            args += ["-vf", "scale=%d:-2" % int(p["scale_width"])]
        if p.get("quality"):
            args += ["-q:v", str(p["quality"])]
        return args
    # video (convert / compress / cut+reencode)
    vdef = VIDEO_DEFAULTS.get(fmt, ("libx264", "aac", "." + (fmt or "mp4")))
    vcodec = p.get("vcodec") or vdef[0]
    acodec = p.get("acodec") or vdef[1]
    args += ["-c:v", vcodec]
    if vcodec not in ("copy",):
        if p.get("crf") not in (None, ""):
            args += ["-crf", str(p["crf"])]
        elif p.get("vbitrate"):
            args += ["-b:v", p["vbitrate"]]
        if vcodec == "libx264":
            args += ["-preset", p.get("preset") or "medium"]
        if p.get("scale_width"):
            args += ["-vf", "scale=%d:-2" % int(p["scale_width"])]
        if p.get("fps"):
            args += ["-r", str(p["fps"])]
        args += ["-pix_fmt", "yuv420p"]
    args += ["-c:a", acodec]
    if acodec not in ("copy",):
        if p.get("abitrate"):
            args += ["-b:a", p["abitrate"]]
    if fmt == "mp4" or (fmt == "mov"):
        args += ["-movflags", "+faststart"]
    return args


def target_extension(task):
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    fmt = (p.get("format") or "").lower().lstrip(".")
    kind = p.get("media_kind") or "video"
    if kind == "audio":
        return AUDIO_DEFAULTS.get(fmt, (None, "." + fmt))[1]
    if kind == "photo":
        return "." + (fmt or "png")
    return VIDEO_DEFAULTS.get(fmt, (None, None, "." + fmt))[2]


# --- worker ---------------------------------------------------------------

def pause_all():
    for t in db.q("SELECT * FROM tasks WHERE status='running'"):
        try:
            os.killpg(t["pid"], signal.SIGSTOP)
            db.ex("UPDATE tasks SET status='paused' WHERE id=?", (t["id"],))
        except (ProcessLookupError, PermissionError):
            db.ex("UPDATE tasks SET status='pending', pid=0 WHERE id=?", (t["id"],))


def resume_all():
    for t in db.q("SELECT * FROM tasks WHERE status='paused'"):
        try:
            os.killpg(t["pid"], signal.SIGCONT)
            db.ex("UPDATE tasks SET status='running' WHERE id=?", (t["id"],))
        except (ProcessLookupError, PermissionError):
            db.ex("UPDATE tasks SET status='pending', pid=0 WHERE id=?", (t["id"],))


def recover_after_boot():
    """Tasks that were running/paused die on reboot (pids gone): requeue them."""
    for t in db.q("SELECT * FROM tasks WHERE status IN ('running','paused')"):
        if t["dst"] and os.path.exists(t["dst"]):
            try:
                os.remove(t["dst"])
            except OSError:
                pass
        db.ex(
            "UPDATE tasks SET status='pending', pid=0, progress=0, "
            "message='Reprise apres redemarrage (recommence depuis le debut)' WHERE id=?",
            (t["id"],),
        )
        db.notify(t["user_id"], "Tâche #%d reprise après redémarrage du serveur (elle recommence du début)." % t["id"])


def in_window():
    lt = time.localtime()
    h = lt.tm_hour + lt.tm_min / 60.0
    return app_settings.get_float("window_start", 7) <= h < app_settings.get_float("window_end", 18)


def worker_loop():
    while True:
        time.sleep(2)
        try:
            _worker_tick()
        except Exception:
            traceback.print_exc()


def _worker_tick():
    if not FFMPEG:
        return
    paused_flag = app_settings.get("tasks_paused") == "1"
    if paused_flag or not in_window():
        pause_all()
        return
    resume_all()
    running = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE status='running'")["n"]
    if running:
        return
    task = db.q1("SELECT * FROM tasks WHERE status='pending' ORDER BY id LIMIT 1")
    if task:
        _start_task(task)


def _start_task(task):
    src = task["src"]
    if not os.path.isfile(src):
        db.ex("UPDATE tasks SET status='failed', message='Fichier source introuvable', finished=? WHERE id=?",
              (int(time.time()), task["id"]))
        db.notify(task["user_id"], "Tâche #%d échouée : fichier source introuvable." % task["id"])
        return
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    if not p.get("media_kind"):
        p["media_kind"] = media_kind(src)
        db.ex("UPDATE tasks SET params=? WHERE id=?", (json.dumps(p), task["id"]))

    dst_dir = os.path.dirname(src)
    base, ext = os.path.splitext(os.path.basename(src))
    wanted = target_extension(task)
    replace = bool(p.get("replace_original"))
    if replace or ext.lower() == wanted:
        dst = os.path.join(dst_dir, base + ".convert" + wanted)
    else:
        dst = os.path.join(dst_dir, base + wanted)
    dst = paths.unique_path(dst)

    args = build_ffmpeg_args(task, src, dst)
    args += ["-progress", "pipe:1", "-nostats"]
    total_ms = duration_ms(src)

    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, dst=?, message='' WHERE id=?",
          (int(time.time()), dst, task["id"]))
    os.makedirs(paths.logs_dir(), exist_ok=True)
    log_path = os.path.join(paths.logs_dir(), "task_%d.log" % task["id"])
    try:
        log_f = open(log_path, "wb")
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=log_f,
                                start_new_session=True)
    except Exception as exc:
        db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
              (str(exc)[:300], int(time.time()), task["id"]))
        return
    db.ex("UPDATE tasks SET pid=? WHERE id=?", (proc.pid, task["id"]))
    threading.Thread(target=_wait_task, args=(task["id"], proc, log_f, total_ms, replace),
                     daemon=True).start()


def _wait_task(task_id, proc, log_f, total_ms, replace):
    import re
    try:
        for line in proc.stdout:
            m = re.match(rb"out_time_ms=(\d+)", line.strip())
            if m and total_ms:
                pct = min(99.0, float(m.group(1)) / 1000.0 / (total_ms / 1000.0) * 100.0)
                db.ex("UPDATE tasks SET progress=? WHERE id=?", (round(pct, 1), task_id))
        rc = proc.wait()
    except Exception:
        rc = -1
    finally:
        try:
            log_f.close()
        except Exception:
            pass
    _finalize(task_id, rc, replace)


def _finalize(task_id, rc, replace):
    task = db.q1("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not task or task["status"] not in ("running", "paused"):
        return
    now = int(time.time())
    if rc != 0:
        tail = ""
        try:
            with open(os.path.join(paths.logs_dir(), "task_%d.log" % task_id), "rb") as f:
                tail = f.read()[-500:].decode("utf-8", "replace")
        except OSError:
            pass
        if os.path.exists(task["dst"] or ""):
            try:
                os.remove(task["dst"])
            except OSError:
                pass
        db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
              (tail[-300:] or "ffmpeg code %s" % rc, now, task_id))
        db.notify(task["user_id"], "Tâche #%d (%s) échouée : %s" %
                  (task_id, task["kind"], (tail.strip().splitlines() or ["erreur ffmpeg"])[-1][:200]),
                  kind="error")
        return

    src_size = os.path.getsize(task["src"]) if os.path.exists(task["src"]) else 0
    dst_size = os.path.getsize(task["dst"]) if os.path.exists(task["dst"]) else 0
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    msg = "Tâche #%d (%s) terminée : %s" % (task_id, task["kind"], os.path.basename(task["dst"]))

    if dst_size == 0:
        db.ex("UPDATE tasks SET status='failed', message='Fichier de sortie vide', finished=? WHERE id=?",
              (now, task_id))
        db.notify(task["user_id"], "Tâche #%d échouée : fichier de sortie vide." % task_id, kind="error")
        return

    if p.get("keep_if_smaller") and dst_size >= src_size and src_size > 0:
        os.remove(task["dst"])
        msg += " — le nouveau fichier est plus grand (%s > %s), original conservé." % (
            _human(dst_size), _human(src_size))
        db.ex("UPDATE tasks SET status='done', message=?, finished=? WHERE id=?",
              (msg, now, task_id))
        db.notify(task["user_id"], msg, kind="info")
        return

    if replace:
        os.replace(task["dst"], task["src"])
        delta = dst_size - src_size
        db.ex("UPDATE users SET used_bytes = used_bytes + ? WHERE id=?", (delta, task["user_id"]))
    else:
        db.ex("UPDATE users SET used_bytes = used_bytes + ? WHERE id=?", (dst_size, task["user_id"]))

    db.ex("UPDATE tasks SET status='done', progress=100, message=?, finished=? WHERE id=?",
          (msg, now, task_id))
    db.notify(task["user_id"], msg, kind="success")


def _human(n):
    for unit in ("o", "Ko", "Mo", "Go"):
        if n < 1024:
            return "%.1f %s" % (n, unit)
        n /= 1024.0
    return "%.1f To" % n


def create_task(user, kind, params, src_abs):
    task_id = db.ex(
        "INSERT INTO tasks(user_id,kind,params,status,src,created) VALUES(?,?,?,?,?,?)",
        (user["id"], kind, json.dumps(params), "pending", src_abs, int(time.time())),
    ).lastrowid
    db.log_activity(user["id"], "task_create", "#%d %s %s" % (task_id, kind, src_abs))
    return task_id
