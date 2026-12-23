import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import traceback
import zipfile

from . import config, db, paths
from . import settings as app_settings

FFMPEG = None
FFPROBE = None
LIBREOFFICE = None
YTDLP = None
ENCODERS = set()

GATE_MSGS = {
    "Libérez de l'espace pour continuer",
    "Disque presque plein : tâche en attente",
    "En attente : conversions de cet utilisateur en cours",
}

DL_SELECTORS = {
    "best": "bv*+ba/b",
    "1080": "bv*[height<=1080]+ba/b[height<=1080]",
    "720": "bv*[height<=720]+ba/b[height<=720]",
    "480": "bv*[height<=480]+ba/b[height<=480]",
    "audio": "ba/b",
}

# Mise à jour yt-dlp : commandes essayées dans l'ordre (sudoers NOPASSWD pour
# les deux premières ; sans sudo en dernier recours, ex. environnement de test).
YTDLP_UPDATE_CMDS = [
    ["sudo", "-n", "/usr/bin/apt-get", "install", "-y", "--only-upgrade", "yt-dlp"],
    ["sudo", "-n", "/usr/bin/apt-get", "install", "-y", "yt-dlp"],
    ["sudo", "-n", "/usr/bin/python3", "-m", "pip", "install", "--upgrade", "yt-dlp"],
    ["python3", "-m", "pip", "install", "--upgrade", "--user", "yt-dlp"],
]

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


def disk_free_bytes():
    try:
        st = os.statvfs(config.get("data_root"))
        return st.f_bavail * st.f_frsize
    except OSError:
        return 0


def disk_margin():
    return app_settings.get_int("disk_margin_mb", 500) * 1024 * 1024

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
    global FFMPEG, FFPROBE, LIBREOFFICE, YTDLP, ENCODERS, FFMPEG_THREADS
    FFMPEG = shutil.which(config.get("ffmpeg_path")) or shutil.which("ffmpeg")
    FFPROBE = shutil.which(config.get("ffprobe_path")) or shutil.which("ffprobe")
    LIBREOFFICE = shutil.which("libreoffice") or shutil.which("soffice")
    YTDLP = shutil.which("yt-dlp")
    ENCODERS = _probe_encoders()
    # sur une petite machine, ffmpeg prend par defaut TOUS les coeurs : le
    # serveur web (et les imports en cours) n'a plus de CPU et le site
    # semble fige. On borne le nombre de threads d'encodage.
    FFMPEG_THREADS = max(1, min(2, os.cpu_count() or 1))
    print("[nas] yt-dlp : %s" % (YTDLP or "absent (téléchargements désactivés)"))
    if FFMPEG:
        missing = [c for c in ("libx264", "aac", "libmp3lame") if c not in ENCODERS]
        print("[nas] ffmpeg %s (%d encodeurs)" % (
            "OK" if not missing else "AVERTISSEMENT (manque : %s)" % ", ".join(missing),
            len(ENCODERS)))
    else:
        print("[nas] ffmpeg introuvable : les tâches de conversion seront désactivées")


def _low_prio():
    """preexec_fn : la tache lourde (ffmpeg, yt-dlp, LibreOffice) tourne en
    priorite basse pour que le serveur web garde la main sur la machine —
    sinon un encodage pendant un import fige tout le site."""
    try:
        os.nice(15)
    except Exception:
        pass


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
        "ytdlp": bool(YTDLP),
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
        if t["kind"] in ("update", "sysupdate"):
            # les mises a jour (modules / zip) sont prioritaires : on ne les
            # suspend pas (une sysupdate en cours a pid=-1 : la remettre
            # « pending » la ferait repartir de zero en boucle hors fenetre)
            continue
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
    # Le serveur tourne à nouveau : aucune extinction n'est plus « en cours ».
    # Sans ce reset, /api/hb répondait shutdown:true encore 5 min après le
    # boot → les navigateurs repartaient vers l'ESP32, qui les renvoyait vers
    # le NAS (PC allumé) → boucle de redirection jusqu'à expiration du délai.
    app_settings.set("poweroff_sent", "0")
    for t in db.q("SELECT * FROM tasks WHERE status IN ('running','paused')"):
        p = t["params"] if isinstance(t["params"], dict) else json.loads(t["params"])
        dst = t["dst"] or ""
        dur = p.get("duration_ms") or 0
        prog = t["progress"] or 0
        if t["kind"] == "download":
            # yt-dlp reprend tout seul le fichier .part laissé sur le disque
            db.ex("UPDATE tasks SET status='pending', pid=0, message=? WHERE id=?",
                  ("Reprise du téléchargement après redémarrage", t["id"]))
            db.notify(t["user_id"],
                      "Téléchargement #%d : reprise après redémarrage du serveur "
                      "(le fichier partiel est conservé)." % t["id"])
            continue
        if t["kind"] == "zip":
            _rm(dst + ".part")
            db.ex("UPDATE tasks SET status='pending', pid=0, progress=0, "
                  "message='Reprise : création du zip depuis le début' WHERE id=?", (t["id"],))
            continue
        if t["kind"] == "update":
            db.ex("UPDATE tasks SET status='pending', pid=0, message='' WHERE id=?", (t["id"],))
            continue
        if t["kind"] == "sysupdate":
            p2 = dict(p)
            if p2.get("_phase") == "restart":
                # l'ordinateur a redémarré (sudo reboot) avec le nouveau code :
                # on garde la tâche en cours, le worker mettra l'ESP32 à jour
                # par OTA puis conclura
                db.ex("UPDATE tasks SET status='running', pid=0, progress=85, "
                      "message='Redémarrage terminé : ESP32 par OTA (WiFi)…' "
                      "WHERE id=?", (t["id"],))
            else:
                db.ex("UPDATE tasks SET status='pending', pid=0, message='' WHERE id=?", (t["id"],))
            continue
        if t["kind"] == "selftest":
            p2 = dict(p)
            if p2.get("_phase") == "reboot":
                # le PC a redémarré pendant le test : on garde la tâche en
                # cours, le worker fera les vérifications post-redémarrage
                db.ex("UPDATE tasks SET status='running', pid=0, progress=80, "
                      "message='Vérifications après redémarrage…' WHERE id=?", (t["id"],))
            else:
                # test interrompu avant l'extinction : sortie de maintenance
                from . import powerctl
                powerctl.set_maintenance(False)
                db.ex("UPDATE tasks SET status='done', progress=100, finished=?, "
                      "message='Interrompu avant le redémarrage' WHERE id=?",
                      (int(time.time()), t["id"]))
            continue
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


def _today_at(ts, hour):
    lt = time.localtime(ts)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, int(hour),
                        int((hour % 1) * 60), 0, 0, 0, -1))


def _next_window_start(ts, w_start):
    nxt = _today_at(ts, w_start)
    if nxt <= ts:
        nxt += 86400
    return nxt


def project_wall_ts(work_seconds):
    """Timestamp prévu de fin d'une charge de travail (secondes effectives),
    en tenant compte de la pause nocturne (hors fenêtre 7h-18h)."""
    w_start = app_settings.get_float("window_start", 7)
    w_end = app_settings.get_float("window_end", 18)
    remaining = float(max(0.0, work_seconds))
    cur = time.time()
    for _ in range(400):
        h = time.localtime(cur)
        hour = h.tm_hour + h.tm_min / 60.0
        if hour < w_start or hour >= w_end:
            cur = _next_window_start(cur, w_start)
            continue
        end_ts = _today_at(cur, w_end)
        avail = end_ts - cur
        if remaining <= avail:
            return cur + remaining
        remaining -= avail
        cur = _next_window_start(end_ts, w_start)
    return cur + remaining


def _dl_remaining_seconds(task, now):
    """Reste estimé d'un téléchargement d'après sa progression et son temps écoulé."""
    started = task["started"] or now
    elapsed = max(1.0, now - started)
    pct = task["progress"] or 0
    if pct <= 0:
        return None
    return max(0.0, elapsed * (100.0 - pct) / pct)


def queue_view(user_id=None):
    """File ordonnée (téléchargements et encodages suivent deux couloirs
    parallèles) + ETA en temps de travail + heure de fin prévue (pause nocturne
    incluse)."""
    speed = float(app_settings.get("encode_speed", 1.5) or 1.5)
    # tri identique au dispatch reel (priority DESC, id) : sans lui, une tache
    # prioritaire creee plus tard (mise a jour ZIP) s'affichait apres les
    # anciennes alors qu'elle passera devant
    rows = db.q("SELECT * FROM tasks WHERE status IN ('running','pending') ORDER BY "
                "CASE WHEN status='running' THEN 0 ELSE 1 END, priority DESC, id")
    now = time.time()
    dl_clock = 0.0
    enc_clock = 0.0
    dl_pos = 0
    enc_pos = 0
    out = []
    # Positions : la place 1 est celle d'une tache EN COURS du couloir. Sans
    # tache en cours dans le couloir, la premiere tache en attente est 1re —
    # l'ancien calcul (compteur + 1) affichait « 2e » pour la SEULE tache de
    # la file des qu'aucune tache ne tournait (cas d'une mise a jour
    # prioritaire toute seule : elle se voyait « deuxieme » a tort).
    for t in rows:
        p = t["params"] if isinstance(t["params"], dict) else json.loads(t["params"])
        is_dl = t["kind"] == "download"
        if t["status"] == "pending" and t["message"] == "Libérez de l'espace pour continuer":
            # hors file : n'occupe pas de position et n'alourdit pas les ETA
            if user_id is None or t["user_id"] == user_id:
                out.append({"id": t["id"], "position": None, "kind": t["kind"],
                            "eta_seconds": None, "eta_wall_ts": None,
                            "out_of_queue": True})
            continue
        if t["status"] == "running":
            pos = 1
            if is_dl:
                own = _dl_remaining_seconds(t, now)
                dl_pos = 1            # la place 1 du couloir est occupee
                dl_clock = own or 0.0
            else:
                enc_pos = 1
                dur = (p.get("duration_ms") or 0) / 1000.0
                done = (t["progress"] or 0) / 100.0 * dur
                remaining = max(0.0, dur - done)
                own = remaining / max(speed, 0.1)
                enc_clock = own
        else:
            if is_dl:
                dl_pos += 1
                pos = dl_pos
                own = None  # durée inconnue avant le début du téléchargement
            elif t["kind"] == "sysupdate":
                # mise a jour prioritaire : elle demarrera des que PLUS RIEN ne
                # tourne (les deux couloirs), puis installation + reboot
                # (~6 min). ETA = fin de la tache en cours la plus longue.
                enc_pos += 1
                pos = enc_pos
                own = max(dl_clock, enc_clock)
                enc_clock = own + 360.0
            else:
                enc_pos += 1
                pos = enc_pos
                dur = (p.get("duration_ms") or 0) / 1000.0
                own = enc_clock + dur / max(speed, 0.1)
                enc_clock = own
        if user_id is not None and t["user_id"] != user_id:
            continue
        wall_ts = int(project_wall_ts(own)) if own is not None else None
        out.append({"id": t["id"], "position": pos, "kind": t["kind"],
                    "eta_seconds": int(own) if own is not None else None,
                    "eta_wall_ts": wall_ts, "out_of_queue": False})
    return out


def worker_loop():
    last_purge = 0.0
    last_purge_seen = 0.0
    while True:
        time.sleep(2)
        try:
            _worker_tick()
            if time.time() - last_purge > 3600:
                last_purge = time.time()
                purge_old_trash()
            if time.time() - last_purge_seen > 600:
                last_purge_seen = time.time()
                purge_seen_tasks()
        except Exception:
            traceback.print_exc()


def _task_gate(task):
    """None si la tâche peut démarrer, sinon la raison (affichée à l'utilisateur).
    - Quota utilisateur dépassé -> la tâche SORT de la file (hors file) : les
      suivantes continuent normalement.
    - Disque physique presque plein -> TOUTES les tâches attendent (même celles
      qui remplacent l'original, car le staging écrit un fichier complet).
    """
    kind = task["kind"]
    if kind in ("update", "selftest", "sysupdate"):
        return None
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    if disk_free_bytes() < disk_margin():
        return "Disque presque plein : tâche en attente"
    adds_size = (kind in ("download", "zip", "document")
                 or (kind in ("convert", "compress", "cut") and not p.get("replace_original")))
    if adds_size:
        u = db.get_user(task["user_id"])
        if u and u["quota_bytes"] - u["used_bytes"] <= 0:
            return "Libérez de l'espace pour continuer"
        estimate = 0
        if kind == "zip":
            estimate = int(p.get("_total_bytes") or 0)
        elif kind in ("convert", "compress", "cut", "document") and task["src"]:
            try:
                estimate = os.path.getsize(task["src"])
            except OSError:
                estimate = 0
        if disk_free_bytes() < disk_margin() + estimate:
            return "Disque presque plein : tâche en attente"
    if kind == "download":
        n = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE user_id=? AND status IN ('pending','running') "
                  "AND kind IN ('convert','compress','cut','document')", (task["user_id"],))["n"]
        if n:
            return "En attente : conversions de cet utilisateur en cours"
    return None


def _worker_tick():
    paused_flag = app_settings.get("tasks_paused") == "1"
    if paused_flag:
        pause_all()
        return
    if app_settings.get("reboot_pending") == "1":
        # un test complet est en route : on ne démarre RIEN d'autre
        st = db.q1("SELECT * FROM tasks WHERE kind='selftest' AND status='running'")
        if st:
            p = st["params"] if isinstance(st["params"], dict) else json.loads(st["params"])
            if p.get("_phase") == "reboot":
                _finish_selftest(st)
            return
        app_settings.set("reboot_pending", "0")   # drapeau orphelin
        return
    # mise a jour logicielle : apres le reboot (sudo reboot), la tache est
    # restee en running avec pid=0 (recover_after_boot) ; AVANT ce correctif
    # personne ne la re-dispatchait (le worker ne regarde que les pending) :
    # l'OTA ne partait jamais et l'ESP32 restait bloque en maintenance.
    st2 = db.q1("SELECT * FROM tasks WHERE kind='sysupdate' AND status='running'")
    if st2:
        sp = st2["params"] if isinstance(st2["params"], dict) else json.loads(st2["params"])
        if sp.get("_phase") == "restart":
            _finish_sysupdate(st2)
            return
    # mise a jour logicielle via ZIP : PRIORITAIRE. Des qu'une est en file :
    # aucune nouvelle tache ne demarre (ni telechargement ni encodage) et on
    # attend la fin des taches EN COURS (le reboot ne doit en tuer aucune) ;
    # puis la mise a jour part, hors fenetre comprise.
    prio_up = db.q1("SELECT * FROM tasks WHERE kind='sysupdate' AND status='pending' "
                    "ORDER BY priority DESC, id LIMIT 1")
    if prio_up:
        if st2:
            # une autre mise a jour est deja en cours (phase installation) :
            # on n'en demarre PAS une deuxieme en parallele
            return
        running = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE status='running' "
                        "AND kind != 'sysupdate'")["n"]
        if running:
            wait_msg = "Prioritaire : démarrage dès la fin des tâches en cours…"
            if prio_up["message"] != wait_msg:
                db.ex("UPDATE tasks SET message=? WHERE id=?", (wait_msg, prio_up["id"]))
            return
        _start_sysupdate(prio_up)
        return
    if not in_window():
        pause_all()
        # la mise à jour des modules et le test complet sont prioritaires :
        # ils passent même hors fenêtre
        prio = db.q1("SELECT * FROM tasks WHERE status='pending' "
                     "AND kind IN ('update','selftest','sysupdate') "
                     "ORDER BY priority DESC, id LIMIT 1")
        if prio:
            if prio["kind"] == "update":
                _start_update(prio)
            elif prio["kind"] == "selftest":
                _start_selftest(prio)
            else:
                _start_sysupdate(prio)
        return
    resume_all()
    pend = db.q("SELECT * FROM tasks WHERE status='pending' ORDER BY priority DESC, id")
    for task in pend:
        reason = _task_gate(task)
        if reason and task["message"] != reason:
            db.ex("UPDATE tasks SET message=? WHERE id=?", (reason, task["id"]))
        elif not reason and task["message"] in GATE_MSGS:
            db.ex("UPDATE tasks SET message='' WHERE id=?", (task["id"],))

    running_dl = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE status='running' AND kind='download'")["n"]
    running_enc = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE status='running' AND kind!='download'")["n"]

    if running_dl == 0:
        task = next((t for t in pend if t["kind"] == "download" and not _task_gate(t)), None)
        if task:
            _start_download(task)
            return
    if running_enc == 0:
        task = next((t for t in pend if t["kind"] != "download" and not _task_gate(t)), None)
        if not task:
            return
        if task["kind"] == "document":
            if LIBREOFFICE:
                _start_document(task)
            else:
                db.ex("UPDATE tasks SET status='failed', message='LibreOffice absent', "
                      "finished=? WHERE id=?", (int(time.time()), task["id"]))
            return
        if task["kind"] == "zip":
            _start_zip(task)
            return
        if task["kind"] == "update":
            _start_update(task)
            return
        if task["kind"] == "selftest":
            _start_selftest(task)
            return
        if task["kind"] == "sysupdate":
            _start_sysupdate(task)
            return
        if not FFMPEG:
            db.ex("UPDATE tasks SET status='failed', message='ffmpeg absent', finished=? WHERE id=?",
                  (int(time.time()), task["id"]))
            db.notify(task["user_id"], "Tâche #%d impossible : ffmpeg absent du serveur." % task["id"],
                      kind="error")
            return
        _start_task(task)


# --- téléchargements yt-dlp ----------------------------------------------

def _add_used_raw(user_id, delta):
    """Ajoute de l'espace utilisé SANS plafonner à 0 : le quota restant peut
    devenir négatif (comme quand l'admin réduit l'allocation)."""
    db.ex("UPDATE users SET used_bytes = used_bytes + ? WHERE id=?", (delta, user_id))


def _safe_size(fp):
    try:
        return os.path.getsize(fp)
    except OSError:
        return 0


def _dir_snapshot(path):
    snap = {}
    for dirpath, _dirnames, filenames in os.walk(path):
        for fn in filenames:
            fp = os.path.join(dirpath, fn)
            sz = _safe_size(fp)
            if sz:
                snap[fp] = sz
    return snap


def _tree_size(path):
    """Taille totale d'un fichier ou d'un dossier."""
    if os.path.isfile(path):
        return _safe_size(path)
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for fn in filenames:
            total += _safe_size(os.path.join(dirpath, fn))
    return total


def _start_download(task):
    if not YTDLP:
        db.ex("UPDATE tasks SET status='failed', message='yt-dlp absent', finished=? WHERE id=?",
              (int(time.time()), task["id"]))
        p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
        if p.get("link_id"):
            db.ex("UPDATE dl_links SET status='error', error='yt-dlp absent sur le serveur', "
                  "updated=? WHERE id=?", (int(time.time()), p["link_id"]))
        return
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    out_dir = p.get("dest_dir_abs") or paths.user_root(
        db.get_user(task["user_id"])["username"])
    os.makedirs(out_dir, exist_ok=True)
    quality = p.get("quality") or "best"
    args = [YTDLP, "--newline", "--no-playlist", "--continue", "--retries", "5",
            "--no-simulate", "--print", "after_move:filepath",
            "-f", DL_SELECTORS.get(quality, DL_SELECTORS["best"]),
            "-o", os.path.join(out_dir, "%(title).100s.%(ext)s")]
    if quality == "audio":
        args += ["-x", "--audio-format", p.get("audio_format") or "mp3", "--audio-quality", "0"]
    args += [p["url"]]

    before = _dir_snapshot(out_dir)
    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, progress=0, message='' WHERE id=?",
          (int(time.time()), task["id"]))
    if p.get("link_id"):
        db.ex("UPDATE dl_links SET status='active', error='', updated=? WHERE id=?",
              (int(time.time()), p["link_id"]))
    os.makedirs(paths.logs_dir(), exist_ok=True)
    log_f = open(os.path.join(paths.logs_dir(), "task_%d.log" % task["id"]), "wb")
    try:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=log_f,
                                start_new_session=True, preexec_fn=_low_prio)
    except Exception as exc:
        db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
              (str(exc)[:300], int(time.time()), task["id"]))
        if p.get("link_id"):
            db.ex("UPDATE dl_links SET status='error', error=?, updated=? WHERE id=?",
                  (str(exc)[:200], int(time.time()), p["link_id"]))
        return
    db.ex("UPDATE tasks SET pid=? WHERE id=?", (proc.pid, task["id"]))
    threading.Thread(target=_wait_download,
                     args=(task["id"], proc, log_f, out_dir, before), daemon=True).start()


def _wait_download(task_id, proc, log_f, out_dir, before):
    last_write = 0.0
    produced_path = None
    pct = 0.0
    try:
        for line in proc.stdout:
            s = line.strip()
            if not s:
                continue
            if not s.startswith(b"["):
                produced_path = s.decode("utf-8", "replace").strip()
                continue
            m = re.match(rb"\[download\]\s+(\d+(?:\.\d+)?)%", s)
            if m:
                pct = float(m.group(1))
                now = time.time()
                if now - last_write > 2:
                    last_write = now
                    db.ex("UPDATE tasks SET progress=? WHERE id=?",
                          (round(min(pct, 99.0), 1), task_id))
        rc = proc.wait()
    except Exception:
        rc = -1
    finally:
        try:
            log_f.close()
        except Exception:
            pass
    now_ts = int(time.time())
    task = db.q1("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not task or task["status"] not in ("running", "paused"):
        return
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    link_id = p.get("link_id")

    if rc != 0:
        tail = ""
        try:
            with open(os.path.join(paths.logs_dir(), "task_%d.log" % task_id), "rb") as f:
                tail = f.read()[-500:].decode("utf-8", "replace")
        except OSError:
            pass
        msg = (tail.strip().splitlines() or ["erreur yt-dlp"])[-1][:200]
        db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
              (msg, now_ts, task_id))
        db.notify(task["user_id"], "Téléchargement échoué : %s (le fichier partiel est "
                  "conservé ; relancez depuis la boîte de liens pour reprendre)." % msg,
                  kind="error")
        if link_id:
            db.ex("UPDATE dl_links SET status='error', error=?, updated=? WHERE id=?",
                  (msg, now_ts, link_id))
        return

    after = _dir_snapshot(out_dir)
    new_files = {f: sz for f, sz in after.items()
                 if f not in before and not f.endswith(".part")}
    if produced_path and produced_path not in new_files and os.path.isfile(produced_path):
        new_files[produced_path] = _safe_size(produced_path)
    if not new_files:
        db.ex("UPDATE tasks SET status='failed', message='aucun fichier téléchargé', "
              "finished=? WHERE id=?", (now_ts, task_id))
        if link_id:
            db.ex("UPDATE dl_links SET status='error', error='aucun fichier téléchargé', "
                  "updated=? WHERE id=?", (now_ts, link_id))
        return

    total = sum(new_files.values())
    _add_used_raw(task["user_id"], total)
    main_file = max(new_files, key=lambda f: new_files[f])
    title = os.path.basename(main_file)
    msg = "Téléchargement terminé : %s" % title
    db.ex("UPDATE tasks SET status='done', progress=100, dst=?, message=?, finished=? WHERE id=?",
          (main_file, msg, now_ts, task_id))
    if link_id:
        db.ex("UPDATE dl_links SET status='done', title=?, size=?, error='', updated=? WHERE id=?",
              (title, total, now_ts, link_id))
    db.notify(task["user_id"], msg, kind="success")

    comp = p.get("compress")
    if comp and (p.get("quality") or "best") != "audio":
        cparams = {
            "mode": "compress", "format": comp.get("format") or "mp4",
            "media_kind": "video", "replace_original": True, "keep_if_smaller": True,
            "crf": comp.get("crf") or 26, "scale_width": comp.get("scale_width") or None,
            "preset": comp.get("preset") or None,
            "replace_download": True, "download_task": task_id,
        }
        if comp.get("vcodec"):
            cparams["vcodec"] = comp["vcodec"]
        cparams["duration_ms"] = duration_ms(main_file)
        new_id = db.ex(
            "INSERT INTO tasks(user_id,kind,params,status,src,created) VALUES(?,?,?,?,?,?)",
            (task["user_id"], "compress", json.dumps(cparams), "pending",
             main_file, now_ts)).lastrowid
        if link_id:
            db.ex("UPDATE dl_links SET task_id=? WHERE id=?", (new_id, link_id))
        db.notify(task["user_id"],
                  "Compression de « %s » ajoutée à la file (elle ne remplacera le fichier "
                  "que si le résultat est plus petit)." % title, kind="info")


# --- création de zip (tâche one-shot, annulable) ---------------------------

def _collect_zip_files(rel_paths, username):
    files = []
    for rel in rel_paths:
        p = paths.safe_resolve(paths.user_root(username), rel)
        if os.path.isdir(p):
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fn in filenames:
                    fp = os.path.join(dirpath, fn)
                    files.append((fp, os.path.join(rel, os.path.relpath(fp, p))))
        elif os.path.isfile(p):
            files.append((p, os.path.basename(p)))
    return files


def _start_zip(task):
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    user = db.get_user(task["user_id"])
    files = _collect_zip_files(p.get("paths") or [], user["username"])
    if not files:
        db.ex("UPDATE tasks SET status='failed', message='aucun fichier à compresser', "
              "finished=? WHERE id=?", (int(time.time()), task["id"]))
        return
    dst_dir = paths.safe_resolve(paths.user_root(user["username"]), p.get("dir") or "")
    os.makedirs(dst_dir, exist_ok=True)
    dst = paths.unique_path(os.path.join(dst_dir, p.get("name") or "archive.zip"))
    partial = dst + ".part"
    total = sum(_safe_size(fp) for fp, _rel in files)
    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, dst=?, progress=0, message='' "
          "WHERE id=?", (int(time.time()), dst, task["id"]))
    threading.Thread(target=_wait_zip,
                     args=(task["id"], files, partial, dst, total), daemon=True).start()


def _wait_zip(task_id, files, partial, dst, total):
    done = 0
    last_write = 0.0
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as zf:
            for fp, arcname in files:
                st = db.q1("SELECT status FROM tasks WHERE id=?", (task_id,))
                if not st or st["status"] not in ("running", "paused"):
                    try:
                        os.remove(partial)
                    except OSError:
                        pass
                    return
                zf.write(fp, arcname)
                done += _safe_size(fp)
                now = time.time()
                if total and now - last_write > 2:
                    last_write = now
                    db.ex("UPDATE tasks SET progress=? WHERE id=?",
                          (round(min(99.0, done / total * 100.0), 1), task_id))
        os.replace(partial, dst)
    except Exception as exc:
        _rm(partial)
        st = db.q1("SELECT status, user_id FROM tasks WHERE id=?", (task_id,))
        if st and st["status"] in ("running", "paused"):
            db.ex("UPDATE tasks SET status='failed', message=?, finished=? WHERE id=?",
                  (str(exc)[:200], int(time.time()), task_id))
            db.notify(st["user_id"], "Création du zip échouée : %s" % str(exc)[:150],
                      kind="error")
        return
    size = _safe_size(dst)
    task = db.q1("SELECT * FROM tasks WHERE id=?", (task_id,))
    if not task or task["status"] not in ("running", "paused"):
        return
    _add_used_raw(task["user_id"], size)
    msg = "Archive créée : %s" % os.path.basename(dst)
    db.ex("UPDATE tasks SET status='done', progress=100, message=?, finished=? WHERE id=?",
          (msg, int(time.time()), task_id))
    db.notify(task["user_id"], msg, kind="success")


# --- mise à jour des modules (tâche prioritaire admin) ---------------------

def _ytdlp_version():
    exe = shutil.which("yt-dlp")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, timeout=30)
        v = r.stdout.decode("utf-8", "replace").strip()
        return v or None
    except Exception:
        return None


def _start_update(task):
    before = _ytdlp_version()
    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, progress=10, "
          "message='Mise à jour de yt-dlp en cours…' WHERE id=?",
          (int(time.time()), task["id"]))
    os.makedirs(paths.logs_dir(), exist_ok=True)
    log_f = open(os.path.join(paths.logs_dir(), "task_%d.log" % task["id"]), "wb")
    log_f.write(("version avant : %s\n" % (before or "absent")).encode())
    rc = -1
    used_cmd = None
    for cmd in YTDLP_UPDATE_CMDS:
        log_f.write(("> %s\n" % " ".join(cmd)).encode())
        log_f.flush()
        try:
            r = subprocess.run(cmd, stdout=log_f, stderr=log_f, timeout=1800)
            rc = r.returncode
        except Exception as exc:
            log_f.write(("erreur : %s\n" % exc).encode())
            rc = -1
        if rc == 0:
            used_cmd = cmd
            break
    after = _ytdlp_version()
    init_tools()
    log_f.write(("version après : %s\n" % (after or "absent")).encode())
    log_f.close()
    now = int(time.time())
    task2 = db.q1("SELECT status FROM tasks WHERE id=?", (task["id"],))
    if not task2 or task2["status"] not in ("running", "paused"):
        return  # annulée
    if after is None:
        db.ex("UPDATE tasks SET status='failed', progress=0, message='yt-dlp introuvable "
              "après mise à jour', finished=? WHERE id=?", (now, task["id"]))
        db.notify(task["user_id"], "Mise à jour yt-dlp échouée (voir le journal de la "
                  "tâche #%d)." % task["id"], kind="error")
        return
    if before and after == before and rc != 0:
        db.ex("UPDATE tasks SET status='failed', progress=0, message='aucune commande de "
              "mise à jour disponible (sudoers ?)', finished=? WHERE id=?", (now, task["id"]))
        db.notify(task["user_id"], "Mise à jour yt-dlp impossible : aucune commande "
                  "autorisée n'a fonctionné. Relancez l'installateur pour mettre à jour "
                  "le fichier sudoers.", kind="error")
        return
    msg = "yt-dlp %s -> %s" % (before or "absent", after)
    db.ex("UPDATE tasks SET status='done', progress=100, message=?, finished=? WHERE id=?",
          (msg, now, task["id"]))
    db.notify(task["user_id"], "Mise à jour terminée : %s" % msg, kind="success")


# --- test complet : communication ESP32 + redémarrage via le relais --------

def _selftest_cancelled(task_id):
    t2 = db.q1("SELECT status FROM tasks WHERE id=?", (task_id,))
    return not t2 or t2["status"] != "running"


def _selftest_local_checks():
    """Batterie de tests locaux : liste de dicts {name, ok, note}.
    Les tests critiques (disque, base, communication ESP32) bloquent le
    redémarrage ; les autres sont informatifs mais comptent dans le résultat."""
    checks = []
    init_tools()

    def _ver(cmd):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=20)
            line = ((r.stdout or r.stderr or b"").decode("utf-8", "replace")
                    .strip().splitlines() or [""])[0]
            return (r.returncode == 0, line[:80] or "installé")
        except Exception as exc:
            return False, str(exc)[:80]

    ok, note = _ver([FFMPEG, "-version"]) if FFMPEG else (False, "absent")
    checks.append({"name": "ffmpeg", "ok": ok, "note": note, "critical": False})
    ok, note = _ver([FFPROBE, "-version"]) if FFPROBE else (False, "absent")
    checks.append({"name": "ffprobe", "ok": ok, "note": note, "critical": False})
    ok, note = _ver([YTDLP, "--version"]) if YTDLP else (False, "absent")
    checks.append({"name": "yt-dlp", "ok": ok, "note": note, "critical": False})

    free_gb = disk_free_bytes() / 1024**3
    margin_gb = disk_margin() / 1024**3
    checks.append({"name": "disque (marge respectée)", "critical": True,
                   "ok": disk_free_bytes() > disk_margin(),
                   "note": "%.1f Go libres (marge %.1f Go)" % (free_gb, margin_gb)})

    # écriture/lecture/suppression réelle sur le disque de données
    try:
        probe = os.path.join(config.get("data_root"), ".selftest_%d" % int(time.time()))
        with open(probe, "w") as f:
            f.write("nas-selftest")
        with open(probe) as f:
            good = f.read() == "nas-selftest"
        os.remove(probe)
        checks.append({"name": "écriture sur le disque de données", "critical": True,
                       "ok": good, "note": "écrit/lu/supprimé" if good else "contenu altéré"})
    except Exception as exc:
        checks.append({"name": "écriture sur le disque de données", "critical": True,
                       "ok": False, "note": str(exc)[:80]})

    try:
        ic = db.q1("PRAGMA integrity_check")["integrity_check"]
        n_users = db.q1("SELECT COUNT(*) AS n FROM users")["n"]
        checks.append({"name": "base de données", "critical": True,
                       "ok": ic == "ok", "note": "%s (%d comptes)" % (ic, n_users)})
    except Exception as exc:
        checks.append({"name": "base de données", "critical": True,
                       "ok": False, "note": str(exc)[:80]})

    # le serveur web répond-il localement ?
    try:
        import socket
        port = int(config.get("port") or 8000)
        s = socket.create_connection(("127.0.0.1", port), timeout=3)
        s.close()
        checks.append({"name": "serveur web (port %d)" % port,
                       "ok": True, "note": "connexion locale OK", "critical": False})
    except Exception as exc:
        checks.append({"name": "serveur web", "ok": False, "critical": False,
                       "note": str(exc)[:80]})

    try:
        import socket
        infos = socket.getaddrinfo("nas-power.local", None)
        ip = infos[0][4][0] if infos else "?"
        checks.append({"name": "mDNS nas-power.local", "ok": True, "critical": False,
                       "note": "résout vers %s" % ip})
    except Exception:
        checks.append({"name": "mDNS nas-power.local", "ok": False, "critical": False,
                       "note": "ne résout pas (l'IP directe reste utilisable)"})

    checks.append({"name": "do-update.sh (mises à jour)",
                   "ok": os.path.isfile("/opt/nas-server/do-update.sh"),
                   "note": "installé" if os.path.isfile("/opt/nas-server/do-update.sh")
                           else "absent (installation manuelle ?)", "critical": False})
    checks.append({"name": "annonce mDNS du NAS (avahi)",
                   "ok": os.path.isfile("/etc/avahi/services/nas-server.service"),
                   "note": "publiée" if os.path.isfile("/etc/avahi/services/nas-server.service")
                           else "absente (l'ESP32 découvre le NAS par IP directe)",
                   "critical": False})
    return checks


def _selftest_save(checks, phase, extra=None):
    data = {"ts": int(time.time()), "phase": phase, "ok": all(c["ok"] for c in checks),
            "checks": checks}
    if extra:
        data.update(extra)
    app_settings.set("selftest_last", json.dumps(data))


def _start_selftest(task):
    """Tâche prioritaire : large batterie de tests (outils, disque avec
    écriture réelle, base, serveur web, mDNS, ESP32), puis — SEULEMENT quand
    aucune autre tâche n'est en cours ou en file — mode maintenance, armement
    d'un démarrage différé et extinction propre. Après le redémarrage (relais),
    le worker revérifie tout et conclut ; les résultats restent consultables
    dans l'admin (selftest_last)."""
    from . import powerctl   # import local : powerctl importe ce module
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    if p.get("_phase") == "reboot":
        _finish_selftest(task)
        return
    now = int(time.time())
    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, progress=5, "
          "message='Test : batterie locale de vérifications…' WHERE id=?", (now, task["id"]))
    checks = _selftest_local_checks()
    db.ex("UPDATE tasks SET progress=25, message='Test : communication ESP32…' WHERE id=?",
          (task["id"],))
    comm = powerctl.esp_healthy()
    if not comm:
        powerctl.provision_esp()
        comm = powerctl.esp_healthy()
    checks.append({"name": "communication ESP32 (ping + jeton)", "critical": True,
                   "ok": comm, "note": "ping OK" if comm else "injoignable (provision tenté)"})
    _selftest_save(checks, "pre")
    summary = " ; ".join("%s %s" % ("\u2713" if c["ok"] else "\u2717", c["name"])
                         for c in checks)
    blocked = [c["name"] for c in checks if not c["ok"] and c.get("critical")]
    if blocked:
        app_settings.set("reboot_pending", "0")
        db.ex("UPDATE tasks SET status='failed', progress=0, finished=?, "
              "message=? WHERE id=?", (int(time.time()), "Échec : " + summary, task["id"]))
        db.notify(task["user_id"],
                  "Test complet échoué avant redémarrage : %s." % summary, kind="error")
        return
    db.ex("UPDATE tasks SET progress=40, message=? WHERE id=?",
          ("Tests locaux OK (%s). Attente de la fin des autres tâches…" % summary, task["id"]))
    # le redémarrage tuerait les tâches en cours : on n'y va que file vide
    app_settings.set("reboot_pending", "1")
    while True:
        if _selftest_cancelled(task["id"]):
            app_settings.set("reboot_pending", "0")
            return
        n = db.q1("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('running','pending') "
                  "AND id != ?", (task["id"],))["n"]
        if n == 0:
            break
        db.ex("UPDATE tasks SET message='Test : attente de la fin des autres tâches "
              "(%d en cours ou en file)…' WHERE id=?" % n, (task["id"],))
        time.sleep(5)
    if _selftest_cancelled(task["id"]):
        app_settings.set("reboot_pending", "0")
        return
    db.ex("UPDATE tasks SET progress=55, message=? WHERE id=?",
          ("Test : maintenance + armement du démarrage relais sur l'ESP32…", task["id"]))
    powerctl.set_maintenance(True)   # personne ne peut rallumer le PC pendant le test
    if not powerctl._esp_request("/api/boot_delay", {"delay": 45}, timeout=8):
        app_settings.set("reboot_pending", "0")
        powerctl.set_maintenance(False)
        db.ex("UPDATE tasks SET status='failed', progress=0, finished=?, message=? "
              "WHERE id=?", (int(time.time()),
                             "Impossible d'armer le démarrage relais (ESP32 injoignable)",
                             task["id"]))
        db.notify(task["user_id"], "Test complet échoué : ESP32 injoignable pour "
                  "armer le redémarrage.", kind="error")
        return
    p2 = dict(p)
    p2["_phase"] = "reboot"
    p2["_off_ts"] = int(time.time())
    db.ex("UPDATE tasks SET progress=60, params=?, message=? WHERE id=?",
          (json.dumps(p2), "Redémarrage : extinction propre, puis appui relais "
           "automatique par l'ESP32 (retour dans ~2 min)…", task["id"]))
    db.notify(task["user_id"], "Test complet : le NAS redémarre maintenant "
              "(extinction propre puis rallumage par le relais).")
    time.sleep(2)
    powerctl._do_poweroff("test complet : redémarrage via le relais")


def _finish_selftest(task):
    """Après le redémarrage : large re-vérification, sortie de maintenance,
    résultats finaux (avec la durée réelle du redémarrage) dans selftest_last."""
    from . import powerctl
    app_settings.set("reboot_pending", "0")
    powerctl.set_maintenance(False)
    now = int(time.time())
    init_tools()
    checks = _selftest_local_checks()
    comm = powerctl.esp_healthy()
    if not comm:
        powerctl.provision_esp()
        comm = powerctl.esp_healthy()
    checks.append({"name": "communication ESP32 après redémarrage", "critical": True,
                   "ok": comm, "note": "ping OK" if comm else "injoignable"})
    checks.append({"name": "redémarrage via le relais", "ok": True, "critical": True,
                   "note": "le PC a redémarré tout seul"})
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    boot_s = now - int(p.get("_off_ts") or now)
    _selftest_save(checks, "final", {"boot_s": boot_s})
    summary = " ; ".join("%s %s" % ("\u2713" if c["ok"] else "\u2717", c["name"])
                         for c in checks)
    ok_all = all(c["ok"] for c in checks)
    if ok_all:
        db.ex("UPDATE tasks SET status='done', progress=100, finished=?, message=? "
              "WHERE id=?", (now, "Test complet réussi (%d s de redémarrage) : %s"
                             % (boot_s, summary), task["id"]))
        db.notify(task["user_id"], "Test complet réussi après redémarrage "
                  "(redémarrage en %d s). Résultats visibles dans l'admin." % boot_s,
                  kind="success")
    else:
        db.ex("UPDATE tasks SET status='failed', progress=0, finished=?, message=? "
              "WHERE id=?", (now, "Test complet échoué après redémarrage : " + summary,
                             task["id"]))
        db.notify(task["user_id"], "Test complet échoué après redémarrage : %s." % summary,
                  kind="error")


# --- mise à jour logicielle : zip GitHub -> vérification -> install -> flash -

def _sysupdate_cancelled(task_id):
    t2 = db.q1("SELECT status FROM tasks WHERE id=?", (task_id,))
    return not t2 or t2["status"] != "running"


def _stage_dir(task_id):
    return os.path.join(paths.tmp_dir(), "sysupdate_%d" % task_id)


def _download_zip(url, dest):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "nas-server-sysupdate"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f, 1024 * 1024)


def _extract_zip(zip_path, stage):
    """Extrait le zip dans stage. Retourne None ou un message d'erreur."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = [n for n in z.namelist() if n and not n.endswith("/")]
            if not names:
                return "zip vide"
            for n in names:
                if n.startswith("/") or ".." in n.split("/") or ":\\" in n:
                    return "zip invalide : chemin suspect (%s)" % n[:60]
            z.extractall(stage)
    except zipfile.BadZipFile:
        return "fichier zip invalide"
    return None


def _find_app_root(stage):
    """Localise le dossier qui contient server/nas_server/app.py (le zip
    GitHub de ce dépôt imbrique : repo-branche/nas-antix-esp32/server/...)."""
    pending = [stage]
    for _ in range(3):
        for cand in pending:
            if os.path.isfile(os.path.join(cand, "server", "nas_server", "app.py")):
                return cand
        nxt = []
        for base in pending:
            if os.path.isdir(base):
                nxt.extend(os.path.join(base, d) for d in os.listdir(base)
                           if os.path.isdir(os.path.join(base, d)) and not d.startswith("."))
        pending = nxt
        if not pending:
            break
    return None


def _flatten_app_root(stage):
    """Ramène le dossier applicatif trouvé à la racine de stage."""
    root = _find_app_root(stage)
    if root is None:
        return "zip invalide : server/nas_server introuvable dans le zip"
    if root == stage:
        return None
    tmp = stage + "_ok"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for entry in os.listdir(root):
        os.rename(os.path.join(root, entry), os.path.join(tmp, entry))
    shutil.rmtree(stage, ignore_errors=True)
    os.rename(tmp, stage)
    return None


def _verify_staging(stage):
    app_src = os.path.join(stage, "server")
    for rel in ("server/nas_server/app.py", "server/nas_server/taskrunner.py",
                "server/nas_server/powerctl.py", "server/scripts/install_antix.sh",
                "esp32/src/main.cpp", "esp32/platformio.ini"):
        if not os.path.isfile(os.path.join(stage, rel)):
            return "fichier manquant dans le zip : %s" % rel
    r = subprocess.run(["python3", "-m", "compileall", "-q",
                        os.path.join(app_src, "nas_server")], capture_output=True)
    if r.returncode != 0:
        return "code Python non compilable dans le zip"
    return None


def _try_flash_esp32(stage):
    """OTA : envoie à l'ESP32 (par WiFi) le firmware compilé que la CI GitHub
    dépose dans le dépôt (esp32/firmware.bin, donc présent dans le zip). La
    carte écrit dans le slot inactif, vérifie, redémarre toute seule."""
    bin_path = None
    for root, _dirs, files in os.walk(os.path.join(stage, "esp32")):
        if "firmware.bin" in files:
            bin_path = os.path.join(root, "firmware.bin")
            break
    if not bin_path:
        return "firmware absent du zip (OTA sautée : la CI GitHub n'a pas " \
               "encore compilé le firmware de cette version)"
    from . import powerctl
    token = powerctl.esp32_token()
    base = powerctl._resolve_esp(powerctl.esp32_url()) or powerctl.MDNS_DEFAULT
    with open(bin_path, "rb") as f:
        data = f.read()
    bnd = "----nasota%d" % int(time.time() * 1000)
    body = (("--%s\r\nContent-Disposition: form-data; name=\"firmware\"; "
             "filename=\"firmware.bin\"\r\nContent-Type: application/octet-stream\r\n\r\n" % bnd)
            .encode() + data + ("\r\n--%s--\r\n" % bnd).encode())
    import urllib.request
    req = urllib.request.Request(
        base + "/api/ota", data=body, method="POST",
        headers={"X-ESP-Token": token,
                 "Content-Type": "multipart/form-data; boundary=" + bnd})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            if resp.status != 200:
                return "OTA refusée par l'ESP32 (HTTP %d)" % resp.status
    except Exception as exc:
        return "OTA échouée (%s)" % exc
    for _ in range(25):
        time.sleep(3)
        if powerctl.esp_healthy():
            return "ESP32 mise à jour par OTA ✓"
    return "firmware envoyé par OTA, mais l'ESP32 ne répond pas encore " \
           "(vérifiez son portail ; le nouveau firmware a peut-être changé " \
           "le WiFi)"


# --- mise à jour : ré-affirmation de l'état ESP32 -------------------------

_reaffirm_ev = None   # Event d'arrêt du thread de ré-affirmation courant


def _esp_reaffirm_stop():
    """Arrête le thread de ré-affirmation (fin de mise à jour, échec, annulation)."""
    global _reaffirm_ev
    if _reaffirm_ev is not None:
        _reaffirm_ev.set()


def _esp_reaffirm_loop(stop_ev):
    """Ré-affirme l'état « Mise à jour » sur l'ESP32 toutes les 30 s pendant
    TOUTE l'installation : un seul push au début ne suffit pas — si la carte
    redémarre ou ne revient que plus tard, elle serait restée en « PC éteint »
    et les utilisateurs auraient pu rallumer le PC en pleine mise à jour.
    Le push /api/update est persisté en NVS côté carte, celui de maintenance
    couvre les vieux firmwares sans /api/update. Le thread s'arrête tout seul
    dès que l'état bascule (set_update_mode(False)) ou via stop_ev, et meurt
    avec le processus au redémarrage de l'ordinateur."""
    from . import powerctl
    while not stop_ev.is_set() and powerctl.update_mode_enabled():
        powerctl._esp_request("/api/update", {"on": True}, timeout=6)
        if stop_ev.is_set() or not powerctl.update_mode_enabled():
            return
        powerctl._esp_request("/api/maintenance", {"enabled": True}, timeout=6)
        # sommeil découpé : on s'arrête dès la fin de la mise à jour, sans
        # laisser traîner un push qui remettrait la maintenance après coup
        for _ in range(60):
            if stop_ev.is_set() or not powerctl.update_mode_enabled():
                return
            time.sleep(0.5)


def _start_sysupdate(task):
    """Tâche prioritaire : télécharge (ou récupère le zip téléversé), dézippe,
    SUPPRIME le zip, vérifie le code, puis lance l'installation en root via
    /opt/nas-server/do-update.sh (whitelist sudoers ; script d'installation
    avec LibreOffice). Le serveur n'est PAS arrêté : à la fin, il redémarre
    simplement l'ordinateur (sudo reboot) et la tâche se conclut au
    redémarrage (ESP32 mise à jour par OTA)."""
    from . import powerctl
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    if p.get("_phase") == "restart":
        _finish_sysupdate(task)
        return
    now = int(time.time())

    def fail(msg):
        db.ex("UPDATE tasks SET status='failed', progress=0, finished=?, message=? "
              "WHERE id=?", (int(time.time()), msg, task["id"]))
        db.notify(task["user_id"], "Mise à jour du logiciel échouée : %s" % msg, kind="error")

    db.ex("UPDATE tasks SET status='running', pid=-1, started=?, progress=10, "
          "message='Mise à jour : préparation…' WHERE id=?", (now, task["id"]))
    zip_path = p.get("zip") or ""
    if not zip_path and p.get("url"):
        zip_path = os.path.join(paths.tmp_dir(), "sysupdate_%d.zip" % task["id"])
        db.ex("UPDATE tasks SET progress=15, message='Mise à jour : téléchargement "
              "du zip depuis GitHub…' WHERE id=?", (task["id"],))
        try:
            _download_zip(p["url"], zip_path)
        except Exception as exc:
            fail("téléchargement impossible (%s)" % exc)
            return
    if not zip_path or not os.path.isfile(zip_path):
        fail("zip introuvable")
        return
    stage = _stage_dir(task["id"])
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage, exist_ok=True)
    db.ex("UPDATE tasks SET progress=30, message='Mise à jour : extraction et "
          "suppression du zip…' WHERE id=?", (task["id"],))
    err = _extract_zip(zip_path, stage)
    if not err:
        err = _flatten_app_root(stage)
    if not err:
        try:
            os.remove(zip_path)
        except OSError:
            pass
    db.ex("UPDATE tasks SET progress=45, message='Mise à jour : vérification des "
          "fichiers…' WHERE id=?", (task["id"],))
    err = err or _verify_staging(stage)
    if err:
        shutil.rmtree(stage, ignore_errors=True)
        fail(err)
        return
    if _sysupdate_cancelled(task["id"]):
        shutil.rmtree(stage, ignore_errors=True)
        return
    # 1) ESP32 D'ABORD : OTA par WiFi tant que le serveur tourne encore (le
    # firmware.bin compile par la CI GitHub est dans le zip)
    db.ex("UPDATE tasks SET progress=55, message='Mise \u00e0 jour : ESP32 par OTA (WiFi)\u2026' "
          "WHERE id=?", (task["id"],))
    ota_note = _try_flash_esp32(stage)
    if _sysupdate_cancelled(task["id"]):
        shutil.rmtree(stage, ignore_errors=True)
        return
    # 2) état « Mise à jour » sur l'ESP32 : page dédiée, allumage refusé
    #    (+ maintenance pour les vieux firmwares et la redirection web)
    powerctl.set_update_mode(True)
    powerctl.set_maintenance(True)
    app_settings.set("poweroff_sent", str(time.time()))
    # ré-affirmation périodique de l'état ESP32 pendant toute l'installation
    global _reaffirm_ev
    _reaffirm_ev = threading.Event()
    threading.Thread(target=_esp_reaffirm_loop, args=(_reaffirm_ev,), daemon=True).start()
    p2 = dict(p)
    p2["_phase"] = "restart"
    p2["_ota_note"] = ota_note
    db.ex("UPDATE tasks SET progress=70, params=?, message=? WHERE id=?",
          (json.dumps(p2), "ESP32 : " + ota_note + " \u2014 Installation : script "
           "d\u2019installation (LibreOffice inclus), puis red\u00e9marrage (~2-5 min)\u2026",
           task["id"]))
    try:
        r = subprocess.run(["sudo", "-n", "/opt/nas-server/do-update.sh", stage],
                           capture_output=True, timeout=3600)
    except FileNotFoundError:
        # pas de sudo (environnement de test / installation manuelle) : on conclut ici
        shutil.rmtree(stage, ignore_errors=True)
        _esp_reaffirm_stop()
        powerctl.set_update_mode(False)
        powerctl.set_maintenance(False)
        db.ex("UPDATE tasks SET status='done', progress=100, finished=?, message=? "
              "WHERE id=?", (int(time.time()), "Mise \u00e0 jour install\u00e9e (sans sudo) ; "
                             + ota_note, task["id"]))
        db.notify(task["user_id"], "Mise \u00e0 jour install\u00e9e. %s" % ota_note, kind="success")
        return
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or b"").decode("utf-8", "replace")[-250:]
        shutil.rmtree(stage, ignore_errors=True)
        _esp_reaffirm_stop()
        powerctl.set_update_mode(False)
        powerctl.set_maintenance(False)
        fail("installation \u00e9chou\u00e9e : %s" % (tail.strip() or "code %d" % r.returncode))
        return
    # 3) Installation terminee : on ne stoppe pas le serveur, on redemarre
    # simplement l'ordinateur. Au boot, le nouveau code se lance et le worker
    # conclut la tache (phase _phase="restart").
    db.ex("UPDATE tasks SET progress=85, message='Installation termin\u00e9e : "
          "red\u00e9marrage de l\u2019ordinateur (sudo reboot)\u2026' WHERE id=?", (task["id"],))
    time.sleep(2)
    # sudoers n'autorise que les CHEMINS COMPLETS (/sbin/reboot...) : un
    # "sudo -n reboot" (nom seul) depend du secure_path et peut etre refuse
    # sans bruit -> c'etait la cause des mises a jour sans redemarrage.
    rebooted = False
    for cmd in (["sudo", "-n", "/sbin/reboot"],
                ["sudo", "-n", "/usr/sbin/reboot"],
                ["sudo", "-n", "reboot"],
                ["sudo", "-n", "/sbin/shutdown", "-r", "now"],
                ["sudo", "-n", "shutdown", "-r", "now"]):
        try:
            if subprocess.run(cmd, capture_output=True, timeout=60).returncode == 0:
                rebooted = True
                break
        except Exception:
            continue
    if rebooted:
        # le processus meurt avec la machine ; la tache se conclut au boot
        return
    # pas de redemarrage possible : on conclut quand meme (le nouveau code
    # est installe, il prendra effet au prochain redemarrage) mais on PREVIENT
    db.log_activity(None, "poweroff", "mise a jour : reboot automatique impossible")
    p3 = dict(p2)
    p3["_reboot_failed"] = 1
    db.ex("UPDATE tasks SET params=? WHERE id=?", (json.dumps(p3), task["id"]))
    _finish_sysupdate(task)


def _finish_sysupdate(task):
    """Apres le redemarrage de l'ordinateur (sudo reboot) avec le nouveau
    code : nettoyage, sortie de l'etat \u00ab Mise \u00e0 jour \u00bb et de la
    maintenance, conclusion. L'ESP32 a DEJA ete mise a jour par OTA avant
    l'installation (tant que le serveur tournait encore)."""
    from . import powerctl
    now = int(time.time())
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    note = p.get("_ota_note") or "ESP32 deja a jour"
    if p.get("_reboot_failed"):
        note += (" ; redemarrage automatique impossible (sudo) : "
                 "redemarrez le PC manuellement pour activer la nouvelle version")
    stage = _stage_dir(task["id"])
    shutil.rmtree(stage, ignore_errors=True)
    _esp_reaffirm_stop()
    powerctl.set_update_mode(False)
    powerctl.set_maintenance(False)
    db.ex("UPDATE tasks SET status='done', progress=100, finished=?, message=? "
          "WHERE id=?", (now, "Mise \u00e0 jour install\u00e9e ; ESP32 : " + note, task["id"]))
    db.notify(task["user_id"], "Mise \u00e0 jour du logiciel install\u00e9e. ESP32 : %s" % note,
              kind="success")
    app_settings.set("sysupdate_last", time.strftime("%d/%m/%Y %H:%M") + " \u2014 " + note)


# --- maintenance : purge des taches terminees ------------------------------

def purge_seen_tasks():
    """La liste des taches ne s'engorge pas : une tache terminee (done, failed
    ou cancelled) est supprimee
    - 1 h apres que l'utilisateur qui l'a lancee l'a vue (consultation de la
      liste des taches -> colonne `seen` posee par l'endpoint),
    - ou 48 h apres sa terminaison meme si personne ne l'a vue (timeout)."""
    now = int(time.time())
    db.ex("DELETE FROM tasks WHERE status IN ('done','failed','cancelled') AND ("
          "(seen>0 AND seen<=?) OR (finished>0 AND finished<=?))",
          (now - 3600, now - 48 * 3600))


# --- maintenance : purge automatique de la corbeille -----------------------

def purge_old_trash():
    days = app_settings.get_int("trash_days", 30)
    if days <= 0:
        return
    cutoff = int(time.time()) - days * 86400
    rows = db.q("SELECT t.*, u.username FROM trash_items t JOIN users u ON u.id=t.user_id")
    for r in rows:
        p = os.path.join(paths.trash_root(r["username"]), r["trash_name"])
        if not os.path.exists(p):
            db.ex("DELETE FROM trash_items WHERE trash_name=? AND user_id=?",
                  (r["trash_name"], r["user_id"]))
            continue
        ts = r["trashed_at"] or 0
        if not ts:
            try:
                ts = int(os.path.getmtime(p))
            except OSError:
                continue
        if ts >= cutoff:
            continue
        size = _tree_size(p)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            _rm(p)
        if size:
            db.ex("UPDATE users SET used_bytes = MAX(0, used_bytes - ?) WHERE id=?",
                  (size, r["user_id"]))
        db.ex("DELETE FROM trash_items WHERE trash_name=? AND user_id=?",
              (r["trash_name"], r["user_id"]))
        db.notify(r["user_id"], "Corbeille : « %s » supprimé automatiquement "
                  "(plus de %d jours)." % (r["trash_name"], days), kind="info")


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
        proc = subprocess.Popen(cmd, stdout=log_f, stderr=log_f, start_new_session=True,
                                preexec_fn=_low_prio)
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
    args += ["-threads", str(FFMPEG_THREADS), "-progress", "pipe:1", "-nostats"]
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
                                start_new_session=True, preexec_fn=_low_prio)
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


def create_task(user, kind, params, src_abs, priority=0):
    task_id = db.ex(
        "INSERT INTO tasks(user_id,kind,params,status,src,created,priority) "
        "VALUES(?,?,?,?,?,?,?)",
        (user["id"], kind, json.dumps(params), "pending", src_abs, int(time.time()), priority),
    ).lastrowid
    db.log_activity(user["id"], "task_create", "#%d %s %s" % (task_id, kind, src_abs))
    return task_id
