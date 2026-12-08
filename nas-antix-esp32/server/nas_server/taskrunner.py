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
LIBREOFFICE = None
ENCODERS = set()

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

# Codecs requis par format cible : (encodeurs video acceptables, encodeurs audio acceptables)
FORMAT_REQUIREMENTS = {
    "video": {
        "mp4": (["libx264", "libx265", "mpeg4"], ["aac", "libmp3lame"]),
        "mkv": (["libx264", "libx265", "mpeg4", "libvpx-vp9"],
                ["aac", "libmp3lame", "libvorbis", "libopus", "flac"]),
        "webm": (["libvpx-vp9", "libvpx"], ["libopus", "libvorbis"]),
        "avi": (["mpeg4", "libx264"], ["libmp3lame", "aac"]),
        "mov": (["libx264", "libx265", "mpeg4"], ["aac", "libmp3lame"]),
        "flv": (["flv"], ["libmp3lame"]),
    },
    "audio": {
        "mp3": ["libmp3lame"],
        "wav": ["pcm_s16le"],
        "ogg": ["libvorbis"],
        "flac": ["flac"],
        "m4a": ["aac"],
        "opus": ["libopus"],
    },
    "photo": {
        "jpg": ["mjpeg"],
        "png": ["png"],
        "webp": ["libwebp"],
        "gif": ["gif"],
        "bmp": ["bmp"],
        "tiff": ["tiff"],
    },
}

EXT_FORMAT = {".mp4": "mp4", ".mov": "mov", ".mkv": "matroska", ".webm": "webm",
              ".avi": "avi", ".flv": "flv", ".mp3": "mp3", ".wav": "wav",
              ".ogg": "ogg", ".flac": "flac", ".m4a": "ipod", ".opus": "ogg"}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tiff", ".avif"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus", ".wma", ".aac", ".aiff", ".mka"}
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".wmv", ".mpg", ".mpeg", ".ts", ".3gp", ".m4v"}
PDF_EXTS = {".pdf"}
TEXT_EXTS = {".txt", ".md", ".log", ".csv", ".json", ".xml", ".yml", ".yaml", ".ini", ".conf", ".cfg",
             ".srt", ".ass", ".vtt", ".py", ".js", ".css", ".html", ".htm", ".c", ".cpp", ".h", ".hpp",
             ".java", ".sh", ".bat", ".sql", ".ts", ".jsx", ".tsx", ".rs", ".go", ".php", ".tex", ".nfo"}
DOC_EXTS = {".doc", ".docx", ".odt", ".rtf", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp"}
ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"}


def init_tools():
    global FFMPEG, FFPROBE, LIBREOFFICE, ENCODERS
    FFMPEG = shutil.which(config.get("ffmpeg_path")) or shutil.which("ffmpeg")
    FFPROBE = shutil.which(config.get("ffprobe_path")) or shutil.which("ffprobe")
    LIBREOFFICE = shutil.which("libreoffice") or shutil.which("soffice")
    ENCODERS = _probe_encoders()
    if FFMPEG:
        missing = [c for c in ("libx264", "aac", "libmp3lame") if c not in ENCODERS]
        print("[nas] ffmpeg %s (%d encodeurs)" % (
            "OK" if not missing else "AVERTISSEMENT (manque : %s)" % ", ".join(missing),
            len(ENCODERS)))
    else:
        print("[nas] ffmpeg introuvable : les tâches de conversion seront désactivées")


def _probe_encoders():
    if not FFMPEG:
        return set()
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-encoders"],
                             capture_output=True, timeout=60).stdout.decode("utf-8", "replace")
        names = set()
        for line in out.splitlines():
            m = re.match(r"\s*[AVS]\.[\w.]+\s+(\S+)", line)
            if m:
                names.add(m.group(1))
        return names
    except Exception:
        return set()


def format_ok(kind, fmt):
    req = FORMAT_REQUIREMENTS.get(kind, {}).get(fmt)
    if req is None:
        return False
    if kind == "video":
        return bool((set(req[0]) & ENCODERS) and (set(req[1]) & ENCODERS))
    return bool(set(req) & ENCODERS)


def capabilities():
    return {
        "ffmpeg": bool(FFMPEG),
        "doc_convert": bool(LIBREOFFICE),
        "video": {fmt: format_ok("video", fmt) for fmt in FORMAT_REQUIREMENTS["video"]},
        "audio": {fmt: format_ok("audio", fmt) for fmt in FORMAT_REQUIREMENTS["audio"]},
        "photo": {fmt: format_ok("photo", fmt) for fmt in FORMAT_REQUIREMENTS["photo"]},
        "vcodecs": sorted(c for c in ("libx264", "libx265", "mpeg4", "libvpx-vp9")
                          if c in ENCODERS),
    }


def media_kind(filename):
    ext = os.path.splitext(filename)[1].lower()
    if ext in IMAGE_EXTS:
        return "photo"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    return "other"


def file_kind(filename):
    """Catégorie pour l'affichage (icônes / aperçu intégré)."""
    ext = os.path.splitext(filename)[1].lower()
    if ext in PDF_EXTS:
        return "pdf"
    if ext in TEXT_EXTS:
        return "text"
    if ext in DOC_EXTS:
        return "doc"
    if ext in ARCHIVE_EXTS:
        return "archive"
    return media_kind(filename)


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

def _to_seconds(v):
    """Accepte 90, '90', '1:30' ou '01:02:03' -> secondes (float)."""
    if v in (None, ""):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    parts = str(v).strip().split(":")
    try:
        nums = [float(x) for x in parts]
    except ValueError:
        return 0.0
    sec = 0.0
    for n in nums:
        sec = sec * 60 + n
    return sec


def build_ffmpeg_args(task, src, dst, resume_ms=0):
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    mode = p.get("mode", "convert")
    fmt = (p.get("format") or "").lower().lstrip(".")
    start_s = _to_seconds(p.get("start"))
    end_s = _to_seconds(p.get("end"))
    args = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]

    if mode == "cut" and not p.get("reencode") and not resume_ms:
        if start_s:
            args += ["-ss", "%.3f" % start_s]
        args += ["-i", src]
        if end_s > start_s:
            args += ["-t", "%.3f" % (end_s - start_s)]
        args += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
        return args + [dst]

    if resume_ms:
        args += ["-ss", "%.3f" % (start_s + resume_ms / 1000.0)]
    elif start_s:
        args += ["-ss", "%.3f" % start_s]
    args += ["-i", src]
    if end_s > start_s:
        args += ["-t", "%.3f" % (end_s - start_s)]
    args += _encode_args(p, fmt, mode)
    return args + [dst]


def _encode_args(p, fmt, mode):
    args = []
    kind = p.get("media_kind")
    if kind == "audio":
        codec, ext = AUDIO_DEFAULTS.get(fmt, ("libmp3lame", "." + (fmt or "mp3")))
        if codec not in ENCODERS and ENCODERS:
            codec = {"aac": "libmp3lame", "libmp3lame": "aac"}.get(codec, codec)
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
    # vidéo (convert / compress / cut réencodé / reprise)
    vdef = VIDEO_DEFAULTS.get(fmt, ("libx264", "aac", "." + (fmt or "mp4")))
    vcodec = p.get("vcodec") or vdef[0]
    acodec = p.get("acodec") or vdef[1]
    if vcodec not in ENCODERS and ENCODERS:
        vcodec = next((c for c in ("libx264", "mpeg4") if c in ENCODERS), vcodec)
    if acodec not in ENCODERS and ENCODERS:
        acodec = next((c for c in ("aac", "libmp3lame") if c in ENCODERS), acodec)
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
    if fmt in ("mp4", "mov"):
        args += ["-movflags", "+faststart"]
    return args


def target_extension(task):
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    fmt = (p.get("format") or "").lower().lstrip(".")
    if task["kind"] == "document":
        return ".pdf"
    kind = p.get("media_kind") or "video"
    if kind == "audio":
        return AUDIO_DEFAULTS.get(fmt, (None, "." + fmt))[1]
    if kind == "photo":
        return "." + (fmt or "png")
    return VIDEO_DEFAULTS.get(fmt, (None, None, "." + fmt))[2]


# --- worker ---------------------------------------------------------------

def pause_all():
    for t in db.q("SELECT * FROM tasks WHERE status='running'"):
        if not t["pid"] or t["pid"] <= 1:
            db.ex("UPDATE tasks SET status='pending', pid=0 WHERE id=?", (t["id"],))
            continue
        try:
            os.killpg(t["pid"], signal.SIGSTOP)
            db.ex("UPDATE tasks SET status='paused' WHERE id=?", (t["id"],))
        except (ProcessLookupError, PermissionError):
            db.ex("UPDATE tasks SET status='pending', pid=0 WHERE id=?", (t["id"],))


def resume_all():
    for t in db.q("SELECT * FROM tasks WHERE status='paused'"):
        if not t["pid"] or t["pid"] <= 1:
            db.ex("UPDATE tasks SET status='pending', pid=0 WHERE id=?", (t["id"],))
            continue
        try:
            os.killpg(t["pid"], signal.SIGCONT)
            db.ex("UPDATE tasks SET status='running' WHERE id=?", (t["id"],))
        except (ProcessLookupError, PermissionError):
            db.ex("UPDATE tasks SET status='pending', pid=0 WHERE id=?", (t["id"],))


def _rm(path):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def recover_after_boot():
    """Après redémarrage du PC, les processus sont morts. Pour les vidéos déjà
    partiellement encodées, la partie encodée est conservée : elle devient
    « partie 1 », la suite est réencodée à partir de l'offset, puis les deux
    parties sont concaténées (flux copié, sans perte supplémentaire)."""
    for t in db.q("SELECT * FROM tasks WHERE status IN ('running','paused')"):
        p = t["params"] if isinstance(t["params"], dict) else json.loads(t["params"])
        dst = t["dst"] or ""
        dur = p.get("duration_ms") or 0
        prog = t["progress"] or 0
        resumable = (t["kind"] in ("convert", "compress", "cut")
                     and p.get("media_kind") == "video" and dur > 0
                     and 3 <= prog < 97)

        part1 = p.get("_part1")
        if part1 and not os.path.isfile(part1):
            part1 = None
        if dst and os.path.isfile(dst):
            if part1 is None:
                part1 = dst + ".part1"
                try:
                    os.rename(dst, part1)
                except OSError:
                    part1 = None
            else:
                _rm(dst)
        part2 = dst + ".part2"
        if os.path.isfile(part2):
            if part1:
                merged = part1 + ".merged"
                if _concat_parts(part1, part2, merged):
                    os.replace(merged, part1)
                _rm(part2)
            elif dst:
                try:
                    os.replace(part2, dst + ".part1")
                    part1 = dst + ".part1"
                except OSError:
                    pass

        if resumable and part1 and os.path.getsize(part1) > 64 * 1024:
            p["_part1"] = part1
            p["resume_ms"] = int((p.get("resume_ms") or 0) + prog / 100.0 * dur)
            pct = min(99, int(p["resume_ms"] / float(dur) * 100))
            db.ex("UPDATE tasks SET status='pending', pid=0, progress=?, params=?, "
                  "message=? WHERE id=?",
                  (pct, json.dumps(p), "Reprise à %d%% après redémarrage" % pct, t["id"]))
            db.notify(t["user_id"],
                      "Tâche #%d : reprise à %d%% après redémarrage du serveur "
                      "(la partie déjà encodée est conservée)." % (t["id"], pct))
            continue

        _rm(part1)
        _rm(part2)
        db.ex("UPDATE tasks SET status='pending', pid=0, progress=0, "
              "message='Reprise après redémarrage (depuis le début)' WHERE id=?", (t["id"],))
        db.notify(t["user_id"],
                  "Tâche #%d reprise après redémarrage du serveur (recommence du début)." % t["id"])


def in_window():
    lt = time.localtime()
    h = lt.tm_hour + lt.tm_min / 60.0
    return app_settings.get_float("window_start", 7) <= h < app_settings.get_float("window_end", 18)


def queue_view(user_id=None):
    """File ordonnée (en cours d'abord, puis en attente par id) + ETA."""
    speed = float(app_settings.get("encode_speed", 1.5) or 1.5)
    rows = db.q("SELECT * FROM tasks WHERE status IN ('running','pending') ORDER BY "
                "CASE WHEN status='running' THEN 0 ELSE 1 END, id")
    clock = 0.0
    out = []
    for i, t in enumerate(rows):
        p = t["params"] if isinstance(t["params"], dict) else json.loads(t["params"])
        dur = (p.get("duration_ms") or 0) / 1000.0
        if t["status"] == "running":
            done = (t["progress"] or 0) / 100.0 * dur
            remaining = max(0.0, dur - done)
            own_eta = remaining / max(speed, 0.1)
            clock = own_eta
            pos = 1
        else:
            own_eta = clock + dur / max(speed, 0.1)
            clock = own_eta
            pos = i + 1
        if user_id is not None and t["user_id"] != user_id:
            continue
        out.append({"id": t["id"], "position": pos, "eta_seconds": int(own_eta),
                    "eta_total_seconds": int(clock)})
    return out


def worker_loop():
    while True:
        time.sleep(2)
        try:
            _worker_tick()
        except Exception:
            traceback.print_exc()


def _worker_tick():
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
        if task["kind"] == "document":
            if LIBREOFFICE:
                _start_document(task)
            else:
                db.ex("UPDATE tasks SET status='failed', message='LibreOffice absent', "
                      "finished=? WHERE id=?", (int(time.time()), task["id"]))
            return
        if not FFMPEG:
            db.ex("UPDATE tasks SET status='failed', message='ffmpeg absent', finished=? WHERE id=?",
                  (int(time.time()), task["id"]))
            db.notify(task["user_id"], "Tâche #%d impossible : ffmpeg absent du serveur." % task["id"],
                      kind="error")
            return
        _start_task(task)


def _start_document(task):
    src = task["src"]
    if not os.path.isfile(src):
        db.ex("UPDATE tasks SET status='failed', message='Fichier source introuvable', finished=? WHERE id=?",
              (int(time.time()), task["id"]))
        return
    dst = paths.unique_path(os.path.join(os.path.dirname(src),
                                         os.path.splitext(os.path.basename(src))[0] + ".pdf"))
    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, dst=?, progress=50, message='' WHERE id=?",
          (int(time.time()), dst, task["id"]))
    os.makedirs(paths.logs_dir(), exist_ok=True)
    log_f = open(os.path.join(paths.logs_dir(), "task_%d.log" % task["id"]), "wb")
    outdir = os.path.join(paths.tmp_dir(), "doc_%d" % task["id"])
    os.makedirs(outdir, exist_ok=True)
    cmd = [LIBREOFFICE, "--headless", "--convert-to", "pdf", "--outdir", outdir, src]
    try:
        proc = subprocess.Popen(cmd, stdout=log_f, stderr=log_f, start_new_session=True)
    except Exception as exc:
        db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
              (str(exc)[:300], int(time.time()), task["id"]))
        return
    db.ex("UPDATE tasks SET pid=? WHERE id=?", (proc.pid, task["id"]))
    threading.Thread(target=_wait_document, args=(task["id"], proc, log_f, outdir, dst),
                     daemon=True).start()


def _wait_document(task_id, proc, log_f, outdir, dst):
    rc = proc.wait()
    try:
        log_f.close()
    except Exception:
        pass
    now = int(time.time())
    task = db.q1("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not task or task["status"] not in ("running", "paused"):
        return
    if rc != 0:
        db.ex("UPDATE tasks SET status='failed', message='LibreOffice code %s', finished=? WHERE id=?" % rc,
              (now, task_id))
        db.notify(task["user_id"], "Tâche #%d (document) échouée." % task_id, kind="error")
        return
    produced = os.path.join(outdir, os.path.splitext(os.path.basename(task["src"]))[0] + ".pdf")
    if not os.path.isfile(produced):
        db.ex("UPDATE tasks SET status='failed', message='PDF non produit', finished=? WHERE id=?",
              (now, task_id))
        db.notify(task["user_id"], "Tâche #%d (document) échouée : PDF non produit." % task_id,
                  kind="error")
        return
    shutil.move(produced, dst)
    os.rmdir(outdir)
    size = os.path.getsize(dst)
    db.ex("UPDATE users SET used_bytes = used_bytes + ? WHERE id=?", (size, task["user_id"]))
    msg = "Tâche #%d (document) terminée : %s" % (task_id, os.path.basename(dst))
    db.ex("UPDATE tasks SET status='done', progress=100, message=?, finished=? WHERE id=?",
          (msg, now, task_id))
    db.notify(task["user_id"], msg, kind="success")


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
    if not p.get("duration_ms") and p.get("media_kind") in ("video", "audio"):
        p["duration_ms"] = duration_ms(src)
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

    resume_ms = int(p.get("resume_ms") or 0)
    start_s = _to_seconds(p.get("start"))
    offset_ms = resume_ms + int(start_s * 1000)
    staging = dst + ".part2" if (resume_ms and p.get("media_kind") == "video") else dst
    args = build_ffmpeg_args(task, src, staging, resume_ms)
    if staging != dst:
        args = args[:-1] + ["-f", EXT_FORMAT.get(wanted, "matroska"), staging]
    args += ["-progress", "pipe:1", "-nostats"]
    if p.get("mode") == "cut" and _to_seconds(p.get("end")) > start_s:
        total_ms = int((_to_seconds(p.get("end")) - start_s) * 1000)
    else:
        total_ms = p.get("duration_ms") or duration_ms(src)

    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, dst=?, progress=?, message='' WHERE id=?",
          (int(time.time()), dst, 0, task["id"]))
    os.makedirs(paths.logs_dir(), exist_ok=True)
    log_path = os.path.join(paths.logs_dir(), "task_%d.log" % task["id"])
    try:
        log_f = open(log_path, "wb")
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=log_f,
                                start_new_session=True)
    except Exception as exc:
        traceback.print_exc()
        db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
              (str(exc)[:300], int(time.time()), task["id"]))
        return
    db.ex("UPDATE tasks SET pid=? WHERE id=?", (proc.pid, task["id"]))
    threading.Thread(target=_wait_task,
                     args=(task["id"], proc, log_f, total_ms, replace, staging == dst, offset_ms),
                     daemon=True).start()


def _wait_task(task_id, proc, log_f, total_ms, replace, direct_output, offset_ms=0):
    start = time.time()
    last_speed_write = 0.0
    try:
        for line in proc.stdout:
            m = re.match(rb"out_time_ms=(\d+)", line.strip())
            if m and total_ms:
                encoded_ms = int(m.group(1)) // 1000  # out_time_ms est en microsecondes
                pct = min(99.0, (offset_ms + encoded_ms) / float(total_ms) * 100.0)
                db.ex("UPDATE tasks SET progress=? WHERE id=?", (round(pct, 1), task_id))
                elapsed = time.time() - start
                if elapsed > 8 and time.time() - last_speed_write > 10:
                    last_speed_write = time.time()
                    app_settings.set("encode_speed", round(encoded_ms / 1000.0 / elapsed, 2))
        rc = proc.wait()
    except Exception:
        rc = -1
    finally:
        try:
            log_f.close()
        except Exception:
            pass
    _finalize(task_id, rc, replace, direct_output)


def _concat_parts(part1, part2, dst):
    """Concatène deux segments encodés avec des réglages identiques (copy)."""
    lst = paths.unique_path(os.path.join(paths.tmp_dir(), "concat_%d.txt" % int(time.time() * 1000)))
    try:
        os.makedirs(paths.tmp_dir(), exist_ok=True)
        with open(lst, "w") as f:
            f.write("file '%s'\nfile '%s'\n" % (part1, part2))
        r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                            "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", dst],
                           capture_output=True, timeout=3600)
        return r.returncode == 0 and os.path.isfile(dst)
    except Exception:
        return False
    finally:
        try:
            os.remove(lst)
        except OSError:
            pass


def _finalize(task_id, rc, replace, direct_output):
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
        for f in (task["dst"], (task["dst"] or "") + ".part2"):
            if f and os.path.exists(f):
                try:
                    os.remove(f)
                except OSError:
                    pass
        db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
              (tail[-300:] or "ffmpeg code %s" % rc, now, task_id))
        db.notify(task["user_id"], "Tâche #%d (%s) échouée : %s" %
                  (task_id, task["kind"], (tail.strip().splitlines() or ["erreur ffmpeg"])[-1][:200]),
                  kind="error")
        return

    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    dst = task["dst"]

    # Reprise : assembler partie 1 (avant redémarrage) + partie 2 (nouvelle)
    if not direct_output and p.get("_part1"):
        part1 = p["_part1"]
        part2 = dst + ".part2"
        if os.path.isfile(part1) and os.path.isfile(part2):
            if _concat_parts(part1, part2, dst):
                os.remove(part1)
                os.remove(part2)
            else:
                os.replace(part2, dst)
                db.notify(task["user_id"],
                          "Tâche #%d : la concaténation a échoué, seule la partie "
                          "réencodée est conservée." % task_id, kind="error")
        elif os.path.isfile(part2):
            os.replace(part2, dst)
        p.pop("_part1", None)
        db.ex("UPDATE tasks SET params=? WHERE id=?", (json.dumps(p), task_id))

    if not os.path.isfile(dst):
        db.ex("UPDATE tasks SET status='failed', message='Sortie absente', finished=? WHERE id=?",
              (now, task_id))
        return

    src_size = os.path.getsize(task["src"]) if os.path.exists(task["src"]) else 0
    dst_size = os.path.getsize(dst)
    msg = "Tâche #%d (%s) terminée : %s" % (task_id, task["kind"], os.path.basename(dst))
    if p.get("resume_ms"):
        msg += " (repris à %s)" % time.strftime("%H:%M:%S", time.gmtime(p["resume_ms"] / 1000.0))

    if dst_size == 0:
        db.ex("UPDATE tasks SET status='failed', message='Fichier de sortie vide', finished=? WHERE id=?",
              (now, task_id))
        db.notify(task["user_id"], "Tâche #%d échouée : fichier de sortie vide." % task_id, kind="error")
        return

    if p.get("keep_if_smaller") and src_size > 0 and dst_size >= src_size:
        os.remove(dst)
        msg += " — le nouveau fichier est plus grand (%s > %s), original conservé." % (
            _human(dst_size), _human(src_size))
        db.ex("UPDATE tasks SET status='done', message=?, finished=? WHERE id=?", (msg, now, task_id))
        db.notify(task["user_id"], msg, kind="info")
        return

    if replace:
        os.replace(dst, task["src"])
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
