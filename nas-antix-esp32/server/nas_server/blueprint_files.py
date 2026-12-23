import hashlib
import json
import os
import secrets
import shutil
import signal
import time
import zipfile

from flask import Blueprint, abort, after_this_request, jsonify, request, send_file

from . import auth, db, paths, powerctl, suggestions, taskrunner
from . import settings as app_settings

bp = Blueprint("files", __name__)


def _need_user():
    user = paths.current_user()
    if not user:
        abort(401)
    return user


def _user_path(user, relpath):
    return paths.safe_resolve(paths.user_root(user["username"]), relpath)


def _remaining(user):
    return user["quota_bytes"] - user["used_bytes"]


def _quota_guard(user, extra_bytes=0):
    """Negative remaining = over quota: block writes, allow reading/deleting."""
    if _remaining(user) + extra_bytes <= 0:
        return jsonify({
            "error": "quota",
            "message": "Quota dépassé : vous ne pouvez plus ajouter de fichiers. "
                       "Supprimez des fichiers pour libérer de l'espace."
        }), 403
    return None


def _add_used(user_id, delta):
    db.ex("UPDATE users SET used_bytes = MAX(0, used_bytes + ?) WHERE id=?", (delta, user_id))


def _tree_size(path):
    """Taille totale d'un fichier ou d'un dossier (pour le quota)."""
    return taskrunner._tree_size(path)


# --- tailles recursives des dossiers ---------------------------------------

_DIR_SIZE_CACHE = {}   # chemin -> (expiration, taille)
_DIR_SIZE_TTL = 120.0  # secondes : on ne reparcourt pas l'arbre a chaque clic


def _dir_size(path):
    """Taille recursive d'un dossier (cachee 2 min, 10 min si > 1 Go).

    Utilisee pour l'affichage : un dossier affiche la taille de tout ce
    qu'il contient, et non plus 0. Le cache evite de parcourir tout
    l'arbre a chaque rafraichissement de la liste.
    """
    now = time.time()
    hit = _DIR_SIZE_CACHE.get(path)
    if hit and hit[0] > now:
        return hit[1]
    total = 0
    try:
        # tout compte (fichiers caches inclus) : meme regle que le quota
        for dirpath, _dirnames, filenames in os.walk(path):
            for fn in filenames:
                total += taskrunner._safe_size(os.path.join(dirpath, fn))
    except OSError:
        pass
    ttl = 600.0 if total >= (1 << 30) else _DIR_SIZE_TTL
    _DIR_SIZE_CACHE[path] = (now + ttl, total)
    return total


def _entry_size(path, is_file):
    """Taille affichable d'une entree : fichier = sa taille, dossier = recursive."""
    if is_file:
        return taskrunner._safe_size(path)
    return _dir_size(path)


def _held_send_file(*args, **kwargs):
    """send_file + comptage comme activite : tant que le client recoit les
    donnees (video en lecture, telechargement en cours), le PC ne doit pas
    s'eteindre tout seul. Le compteur est libere dans le finally du generateur :
    la spec WSGI garantit l'appel a close() meme si le client deconnecte
    brutalement (call_on_close n'est pas suffisant selon les serveurs)."""
    resp = send_file(*args, **kwargs)
    inner = resp.response

    def _counted():
        powerctl.hold_open()
        try:
            try:
                for chunk in inner:
                    yield chunk
            finally:
                _close = getattr(inner, "close", None)
                if _close:
                    _close()
        finally:
            powerctl.release_open()

    resp.response = _counted()
    resp.direct_passthrough = False
    return resp


def _touch_file(user, rel):
    """Mémorise l'ouverture d'un fichier (pour les suggestions « inutilisé depuis… »)."""
    p = paths.safe_resolve(paths.user_root(user["username"]), rel)
    try:
        st = os.stat(p)
    except OSError:
        return
    db.ex("INSERT INTO file_stats(user_id,path,size,mtime,last_open) VALUES(?,?,?,?,?) "
          "ON CONFLICT(user_id,path) DO UPDATE SET size=excluded.size, "
          "mtime=excluded.mtime, last_open=excluded.last_open",
          (user["id"], rel, st.st_size, int(st.st_mtime), int(time.time())))


# --- browsing -------------------------------------------------------------

@bp.route("/api/tree")
def tree():
    user = _need_user()
    auth.touch_activity()
    rel = request.args.get("path", "")
    base = _user_path(user, rel)
    if not os.path.isdir(base):
        abort(404)
    entries = []
    with os.scandir(base) as it:
        for e in it:
            try:
                st = e.stat()
            except OSError:
                continue
            entries.append({
                "name": e.name,
                "is_dir": e.is_dir(),
                # taille recursive pour les dossiers (affichage « ce que contient le dossier »)
                "size": _entry_size(os.path.join(base, e.name), e.is_file()),
                "mtime": int(st.st_mtime),
                "kind": taskrunner.file_kind(e.name) if e.is_file() else "dir",
            })
    entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    favs = {r["path"] for r in db.q("SELECT path FROM favorites WHERE user_id=?", (user["id"],))}
    marks = {r["path"]: r["color"] for r in db.q("SELECT path, color FROM markers WHERE user_id=?", (user["id"],))}
    prefix = rel + "/" if rel else ""
    for e in entries:
        full = prefix + e["name"]
        e["fav"] = full in favs
        e["marker"] = marks.get(full)
    return jsonify({"path": rel, "entries": entries, "remaining_bytes": _remaining(user),
                    "favorites": sorted(favs)})


@bp.route("/api/capabilities")
def capabilities():
    user = _need_user()
    return jsonify(taskrunner.capabilities())


@bp.route("/api/search")
def search():
    user = _need_user()
    q = (request.args.get("q") or "").lower().strip()
    if not q:
        return jsonify({"results": []})
    root = paths.user_root(user["username"])
    results = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in dirnames + filenames:
            if q in name.lower():
                p = os.path.join(dirpath, name)
                rel = paths.rel_to_user(p, user["username"])
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                results.append({"path": rel, "is_dir": os.path.isdir(p),
                                "size": st.st_size, "mtime": int(st.st_mtime)})
                if len(results) >= 200:
                    break
        if len(results) >= 200:
            break
    return jsonify({"results": results})


@bp.route("/api/mkdir", methods=["POST"])
def mkdir():
    user = _need_user()
    rel = request.json.get("path", "")
    target = _user_path(user, rel)
    if os.path.exists(target):
        return jsonify({"error": "exists"}), 400
    os.makedirs(target, exist_ok=False)
    db.log_activity(user["id"], "mkdir", rel)
    return jsonify({"ok": True})


# --- upload (chunked) -----------------------------------------------------

# Destination memorisee par upload : chaque morceau porte le dossier cible,
# la finalisation le re-passe — si elle arrive a le perdre (bug client,
# vieux cache...), on retombe sur celui des morceaux plutot que la racine.
_UPLOAD_DIRS = {}


_LAST_TRANSFER_WRITE = [0.0]


@bp.route("/api/upload_chunk", methods=["POST"])
def upload_chunk():
    user = _need_user()
    auth.touch_activity()
    # delai de grace transfert : meme si les morceaux marquent une pause
    # (reseau lent, onglet en arriere-plan), le PC reste allume 10 min.
    # Ecrit au max une fois par 30 s (un commit SQLite par morceau de 4 Mo
    # sur un vieux disque = usure inutile et latence ajoutée).
    now = time.time()
    if now - _LAST_TRANSFER_WRITE[0] > 30:
        app_settings.set("transfer_until", now + 600)
        _LAST_TRANSFER_WRITE[0] = now
    upload_id = request.form.get("upload_id", "")
    if not upload_id or not upload_id.replace("-", "").isalnum():
        abort(400)
    offset = int(request.form.get("offset", 0))
    blob = request.files.get("blob")
    if blob is None:
        abort(400)
    # le dossier cible accompagne chaque morceau (meme valeur pour tout le
    # lot importe) : memorise au premier morceau,fige ensuite
    rel_dir = request.form.get("dir", "")
    if rel_dir or upload_id not in _UPLOAD_DIRS:
        _UPLOAD_DIRS[upload_id] = rel_dir
    # nettoyage : max 200 uploads en memoire
    if len(_UPLOAD_DIRS) > 200:
        for k in list(_UPLOAD_DIRS)[:100]:
            _UPLOAD_DIRS.pop(k, None)
    tmp = os.path.join(paths.tmp_dir(), upload_id + ".part")
    mode = "r+b" if offset > 0 and os.path.exists(tmp) else "wb"
    received = 0
    # un morceau en vol = transfert en cours : le PC ne doit pas s'eteindre
    # pendant l'import (l'ecriture d'un gros morceau de 4 Mo peut prendre
    # plusieurs secondes sur un vieux disque)
    powerctl.hold_open()
    try:
        with open(tmp, mode) as f:
            f.seek(offset)
            shutil.copyfileobj(blob, f, 1024 * 1024)
            received = f.tell()
    finally:
        powerctl.release_open()
    return jsonify({"ok": True, "received": received})


@bp.route("/api/upload_finalize", methods=["POST"])
def upload_finalize():
    user = _need_user()
    app_settings.set("transfer_until", time.time() + 600)
    upload_id = request.form.get("upload_id", "")
    rel_dir = request.form.get("dir", "")
    if not rel_dir and upload_id in _UPLOAD_DIRS:
        rel_dir = _UPLOAD_DIRS[upload_id]
    _UPLOAD_DIRS.pop(upload_id, None)
    name = os.path.basename(request.form.get("name", ""))
    if not upload_id or not name or name.startswith("."):
        abort(400)
    tmp = os.path.join(paths.tmp_dir(), upload_id + ".part")
    if not os.path.isfile(tmp):
        abort(404)
    size = os.path.getsize(tmp)
    if (_r := _quota_guard(user, -size)) :
        os.remove(tmp)
        return _r
    dest_dir = _user_path(user, rel_dir)
    os.makedirs(dest_dir, exist_ok=True)
    dest = paths.unique_path(os.path.join(dest_dir, name))
    shutil.move(tmp, dest)
    _add_used(user["id"], size)
    db.log_activity(user["id"], "upload", paths.rel_to_user(dest, user["username"]))
    return jsonify({"ok": True, "path": paths.rel_to_user(dest, user["username"]),
                    "size": size, "remaining_bytes": _remaining(db.get_user(user["id"]))})


# --- download / raw streaming / thumbnails --------------------------------

@bp.route("/api/download")
def download():
    user = _need_user()
    auth.touch_activity()
    rel = request.args.get("path", "")
    p = _user_path(user, rel)
    if not os.path.isfile(p):
        abort(404)
    _touch_file(user, rel)
    return _held_send_file(p, as_attachment=True, download_name=os.path.basename(p))


@bp.route("/api/raw")
def raw():
    user = _need_user()
    # regarder une video est une activite : elle rafraichit l'inactivite ET
    # garde le PC allume tant que le navigateur recoit les donnees
    auth.touch_activity()
    rel = request.args.get("path", "")
    p = _user_path(user, rel)
    if not os.path.isfile(p):
        abort(404)
    _touch_file(user, rel)
    return _held_send_file(p, conditional=True)


@bp.route("/api/thumb")
def thumb():
    user = _need_user()
    rel = request.args.get("path", "")
    p = _user_path(user, rel)
    if not os.path.isfile(p):
        abort(404)
    kind = taskrunner.media_kind(p)
    if kind not in ("photo", "video"):
        abort(404)
    cache = os.path.join(paths.thumbs_dir(),
                         hashlib.md5((user["username"] + "/" + rel).encode()).hexdigest() + ".jpg")
    if not os.path.exists(cache):
        if not taskrunner.FFMPEG:
            abort(404)
        os.makedirs(paths.thumbs_dir(), exist_ok=True)
        args = [taskrunner.FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]
        args += ["-ss", "2", "-i", p] if kind == "video" else ["-i", p]
        args += ["-threads", "1", "-frames:v", "1", "-vf", "scale='min(320,iw)':-2", cache]
        try:
            subprocess = __import__("subprocess")
            # priorité basse + 1 thread + timeout court : une grille de
            # médias lance autant de ffmpeg que de vignettes manquantes —
            # à pleine priorité c'était de quoi figer tout le serveur
            r = subprocess.run(args, capture_output=True, timeout=25,
                               preexec_fn=taskrunner._low_prio)
            if r.returncode != 0 or not os.path.exists(cache):
                abort(404)
        except Exception:
            abort(404)
    return send_file(cache, mimetype="image/jpeg", max_age=86400)


@bp.route("/api/zip")
def zip_folder():
    user = _need_user()
    rel = request.args.get("path", "")
    base = _user_path(user, rel)
    if not os.path.isdir(base):
        abort(404)
    os.makedirs(paths.tmp_dir(), exist_ok=True)
    out = os.path.join(paths.tmp_dir(), "zip_%s_%d.zip" % (user["username"], int(time.time() * 1000)))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                fp = os.path.join(dirpath, fn)
                zf.write(fp, os.path.relpath(fp, base))
    @after_this_request
    def _cleanup(response):
        try:
            os.remove(out)
        except OSError:
            pass
        return response
    return _held_send_file(out, as_attachment=True,
                           download_name=os.path.basename(base) or "archive.zip")


# --- rename / move --------------------------------------------------------

@bp.route("/api/zip_multi", methods=["POST"])
def zip_multi():
    user = _need_user()
    rels = (request.json or {}).get("paths", [])[:200]
    if not rels:
        abort(400)
    resolved = []
    for rel in rels:
        p = _user_path(user, rel)
        if os.path.exists(p):
            resolved.append((p, rel))
    if not resolved:
        abort(404)
    os.makedirs(paths.tmp_dir(), exist_ok=True)
    out = os.path.join(paths.tmp_dir(), "sel_%s_%d.zip" % (user["username"], int(time.time() * 1000)))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for p, rel in resolved:
            if os.path.isdir(p):
                for dirpath, dirnames, filenames in os.walk(p):
                    dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                    for fn in filenames:
                        fp = os.path.join(dirpath, fn)
                        zf.write(fp, os.path.join(rel, os.path.relpath(fp, p)))
            else:
                zf.write(p, os.path.basename(p))

    @after_this_request
    def _cleanup(response):
        try:
            os.remove(out)
        except OSError:
            pass
        return response
    return _held_send_file(out, as_attachment=True, download_name="selection.zip")


@bp.route("/api/zip_task", methods=["POST"])
def zip_task():
    """Création d'un zip en tant que tâche de la file (compte dans le quota)."""
    user = _need_user()
    data = request.json or {}
    rels = (data.get("paths") or [])[:200]
    if not rels:
        abort(400)
    total = 0
    for rel in rels:
        p = _user_path(user, rel)
        if os.path.exists(p):
            total += _tree_size(p)
    dest_dir = (data.get("dir") or "").strip("/")
    name = os.path.basename(data.get("name") or "archive.zip")
    if not name.endswith(".zip"):
        name += ".zip"
    params = {"paths": rels, "dir": dest_dir or "", "name": name, "_total_bytes": total}
    task_id = taskrunner.create_task(user, "zip", params, rels[0])
    return jsonify({"ok": True, "task_id": task_id})


# --- boîte de liens yt-dlp --------------------------------------------------

@bp.route("/api/dl_links", methods=["GET"])
def dl_links_list():
    user = _need_user()
    rows = db.q("SELECT * FROM dl_links WHERE user_id=? ORDER BY id DESC LIMIT 200",
                (user["id"],))
    tasks = {t["id"]: t for t in db.q(
        "SELECT id, status, progress, message FROM tasks WHERE user_id=? "
        "AND kind='download' ORDER BY id DESC LIMIT 500", (user["id"],))}
    for r in rows:
        t = tasks.get(r["task_id"])
        r["task_status"] = t["status"] if t else None
        r["progress"] = t["progress"] if t else 0
        r["task_message"] = t["message"] if t else ""
    return jsonify({"links": rows, "ytdlp": bool(taskrunner.YTDLP)})


@bp.route("/api/dl_links", methods=["POST"])
def dl_links_add():
    user = _need_user()
    data = request.json or {}
    urls = [u.strip() for u in (data.get("urls") or []) if u.strip()][:50]
    if not urls:
        abort(400)
    if not taskrunner.YTDLP:
        return jsonify({"error": "yt-dlp absent sur le serveur (installez-le ou "
                                 "relancez l'installateur)"}), 400
    dest_dir = (data.get("dir") or "Téléchargements").strip("/")
    dest_abs = _user_path(user, dest_dir)
    os.makedirs(dest_abs, exist_ok=True)
    quality = data.get("quality") or "best"
    if quality not in taskrunner.DL_SELECTORS:
        abort(400)
    compress = None
    if data.get("compress"):
        if not taskrunner.FFMPEG:
            return jsonify({"error": "ffmpeg absent : compression après téléchargement impossible"}), 400
        fmt = (data.get("compress_format") or "mp4").lower()
        if not taskrunner.format_ok("video", fmt):
            return jsonify({"error": "format %s non pris en charge par ce ffmpeg" % fmt}), 400
        compress = {"format": fmt,
                    "crf": data.get("compress_crf") or 26,
                    "scale_width": data.get("compress_scale") or None,
                    "preset": data.get("compress_preset") or None}
    now = int(time.time())
    created = []
    for url in urls:
        if not url.startswith(("http://", "https://")):
            continue
        link_id = db.ex(
            "INSERT INTO dl_links(user_id,url,status,dir,created,updated) "
            "VALUES(?,?,?,?,?,?)",
            (user["id"], url, "pending", dest_dir, now, now)).lastrowid
        params = {"url": url, "link_id": link_id, "quality": quality,
                  "dest_dir": dest_dir, "dest_dir_abs": dest_abs,
                  "compress": compress, "audio_format": data.get("audio_format") or "mp3"}
        task_id = taskrunner.create_task(user, "download", params, dest_dir)
        db.ex("UPDATE dl_links SET task_id=? WHERE id=?", (task_id, link_id))
        created.append({"link_id": link_id, "task_id": task_id, "url": url})
    if not created:
        return jsonify({"error": "aucune URL valide (http/https)"}), 400
    return jsonify({"ok": True, "created": created})


@bp.route("/api/dl_links/<int:link_id>/retry", methods=["POST"])
def dl_links_retry(link_id):
    user = _need_user()
    link = db.q1("SELECT * FROM dl_links WHERE id=? AND user_id=?", (link_id, user["id"]))
    if not link:
        abort(404)
    if link["status"] in ("pending", "active"):
        return jsonify({"error": "téléchargement déjà en file ou en cours"}), 400
    dest_abs = _user_path(user, link["dir"] or "Téléchargements")
    os.makedirs(dest_abs, exist_ok=True)
    now = int(time.time())
    db.ex("UPDATE dl_links SET status='pending', error='', updated=? WHERE id=?",
          (now, link_id))
    params = {"url": link["url"], "link_id": link_id, "quality": "best",
              "dest_dir": link["dir"] or "Téléchargements", "dest_dir_abs": dest_abs,
              "compress": None, "audio_format": "mp3"}
    task_id = taskrunner.create_task(user, "download", params, link["dir"] or "Téléchargements")
    db.ex("UPDATE dl_links SET task_id=? WHERE id=?", (task_id, link_id))
    return jsonify({"ok": True, "task_id": task_id})


@bp.route("/api/dl_links/<int:link_id>", methods=["DELETE"])
def dl_links_delete(link_id):
    user = _need_user()
    link = db.q1("SELECT * FROM dl_links WHERE id=? AND user_id=?", (link_id, user["id"]))
    if not link:
        abort(404)
    t = db.q1("SELECT * FROM tasks WHERE id=? AND user_id=?", (link["task_id"], user["id"])) \
        if link["task_id"] else None
    if t and t["status"] in ("pending", "running", "paused"):
        if t["status"] == "pending":
            db.ex("UPDATE tasks SET status='cancelled', finished=? WHERE id=?",
                  (int(time.time()), t["id"]))
        elif t["pid"] and t["pid"] > 1:
            try:
                os.killpg(t["pid"], signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            db.ex("UPDATE tasks SET status='cancelled', pid=0, finished=? WHERE id=?",
                  (int(time.time()), t["id"]))
    db.ex("DELETE FROM dl_links WHERE id=? AND user_id=?", (link_id, user["id"]))
    return jsonify({"ok": True})


# --- favoris et marqueurs ---------------------------------------------------

@bp.route("/api/favorites", methods=["GET"])
def favorites_list():
    user = _need_user()
    rows = db.q("SELECT path FROM favorites WHERE user_id=? ORDER BY path", (user["id"],))
    out = []
    for r in rows:
        p = paths.safe_resolve(paths.user_root(user["username"]), r["path"])
        if not os.path.exists(p):
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        is_f = os.path.isfile(p)
        out.append({"path": r["path"], "name": os.path.basename(p),
                    "is_dir": not is_f, "size": _entry_size(p, is_f),
                    "mtime": int(st.st_mtime),
                    "kind": taskrunner.file_kind(p) if is_f else "dir"})
    return jsonify({"favorites": out})


@bp.route("/api/favorites", methods=["POST"])
def favorites_toggle():
    user = _need_user()
    rel = (request.json or {}).get("path", "")
    _user_path(user, rel)
    if db.q1("SELECT 1 AS x FROM favorites WHERE user_id=? AND path=?", (user["id"], rel)):
        db.ex("DELETE FROM favorites WHERE user_id=? AND path=?", (user["id"], rel))
        return jsonify({"ok": True, "fav": False})
    db.ex("INSERT INTO favorites(user_id,path) VALUES(?,?)", (user["id"], rel))
    return jsonify({"ok": True, "fav": True})


@bp.route("/api/marker", methods=["POST"])
def marker_set():
    user = _need_user()
    data = request.json or {}
    rel = data.get("path", "")
    color = data.get("color")
    _user_path(user, rel)
    if color not in ("red", "orange", "green", "blue", None, ""):
        abort(400)
    if color:
        db.ex("INSERT INTO markers(user_id,path,color) VALUES(?,?,?) "
              "ON CONFLICT(user_id,path) DO UPDATE SET color=excluded.color",
              (user["id"], rel, color))
    else:
        db.ex("DELETE FROM markers WHERE user_id=? AND path=?", (user["id"], rel))
    return jsonify({"ok": True, "marker": color or None})


# --- suggestions ------------------------------------------------------------

@bp.route("/api/suggestions")
def get_suggestions():
    user = _need_user()
    refresh = request.args.get("refresh") == "1"
    return jsonify({"suggestions": suggestions.get(user, refresh=refresh),
                    "remaining_bytes": _remaining(db.get_user(user["id"]))})


@bp.route("/api/rename", methods=["POST"])
def rename():
    user = _need_user()
    rel = request.json.get("path", "")
    new_name = os.path.basename(request.json.get("name", ""))
    p = _user_path(user, rel)
    if not new_name or new_name.startswith("."):
        abort(400)
    target = os.path.join(os.path.dirname(p), new_name)
    if os.path.exists(target):
        return jsonify({"error": "exists"}), 400
    os.rename(p, target)
    db.log_activity(user["id"], "rename", "%s -> %s" % (rel, new_name))
    return jsonify({"ok": True})


@bp.route("/api/move", methods=["POST"])
def move():
    user = _need_user()
    src = _user_path(user, request.json.get("src", ""))
    dst_dir = _user_path(user, request.json.get("dst_dir", ""))
    if not os.path.exists(src) or not os.path.isdir(dst_dir):
        abort(404)
    target = paths.unique_path(os.path.join(dst_dir, os.path.basename(src)))
    shutil.move(src, target)
    db.log_activity(user["id"], "move", request.json.get("src", ""))
    return jsonify({"ok": True})


# --- trash ----------------------------------------------------------------

@bp.route("/api/delete", methods=["POST"])
def delete():
    user = _need_user()
    rel = request.json.get("path", "")
    p = _user_path(user, rel)
    if p == paths.user_root(user["username"]):
        abort(400)
    if not os.path.exists(p):
        abort(404)
    trash = paths.trash_root(user["username"])
    os.makedirs(trash, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(trash, "%s_%s" % (stamp, os.path.basename(p)))
    shutil.move(p, dest)
    db.ex("INSERT INTO trash_items(trash_name,user_id,orig_path,trashed_at) VALUES(?,?,?,?)",
          (os.path.basename(dest), user["id"], rel, int(time.time())))
    db.log_activity(user["id"], "trash", rel)
    return jsonify({"ok": True})


@bp.route("/api/trash")
def trash_list():
    user = _need_user()
    trash = paths.trash_root(user["username"])
    entries = []
    if os.path.isdir(trash):
        with os.scandir(trash) as it:
            for e in it:
                try:
                    st = e.stat()
                except OSError:
                    continue
                row = db.q1("SELECT * FROM trash_items WHERE trash_name=? AND user_id=?",
                            (e.name, user["id"]))
                deleted_at = (row["trashed_at"] if row and row["trashed_at"] else 0) \
                    or int(st.st_mtime)
                days = app_settings.get_int("trash_days", 30)
                entries.append({
                    "name": e.name, "is_dir": e.is_dir(),
                    "size": _entry_size(os.path.join(trash, e.name), e.is_file()),
                    "deleted_at": deleted_at,
                    "days_left": max(0, days - (int(time.time()) - deleted_at) // 86400),
                    "kind": taskrunner.file_kind(e.name) if e.is_file() else "dir",
                    "original": e.name.split("_", 1)[1] if "_" in e.name else e.name,
                })
    entries.sort(key=lambda x: -x["deleted_at"])
    return jsonify({"entries": entries, "remaining_bytes": _remaining(user),
                    "trash_days": app_settings.get_int("trash_days", 30)})


@bp.route("/api/trash/raw")
def trash_raw():
    """Visionner un fichier de la corbeille (comme /api/raw)."""
    user = _need_user()
    auth.touch_activity()
    name = os.path.basename(request.args.get("name", ""))
    p = paths.safe_resolve(paths.trash_root(user["username"]), name)
    if not os.path.isfile(p):
        abort(404)
    return _held_send_file(p, conditional=True)


@bp.route("/api/trash/download")
def trash_download():
    """Télécharger un fichier de la corbeille."""
    user = _need_user()
    auth.touch_activity()
    name = os.path.basename(request.args.get("name", ""))
    p = paths.safe_resolve(paths.trash_root(user["username"]), name)
    if not os.path.isfile(p):
        abort(404)
    return _held_send_file(p, as_attachment=True, download_name=
                           (name.split("_", 1)[1] if "_" in name else name))


@bp.route("/api/restore", methods=["POST"])
def restore():
    user = _need_user()
    name = os.path.basename(request.json.get("name", ""))
    trash = paths.trash_root(user["username"])
    src = paths.safe_resolve(trash, name)
    if not os.path.exists(src):
        abort(404)
    row = db.q1("SELECT * FROM trash_items WHERE trash_name=? AND user_id=?", (name, user["id"]))
    original = row["orig_path"] if row else (name.split("_", 1)[1] if "_" in name else name)
    dest = paths.unique_path(os.path.join(paths.user_root(user["username"]), original))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.move(src, dest)
    if row:
        db.ex("DELETE FROM trash_items WHERE trash_name=? AND user_id=?", (name, user["id"]))
    db.log_activity(user["id"], "restore", name)
    return jsonify({"ok": True})


@bp.route("/api/delete_permanent", methods=["POST"])
def delete_permanent():
    user = _need_user()
    name = os.path.basename(request.json.get("name", ""))
    trash = paths.trash_root(user["username"])
    p = paths.safe_resolve(trash, name)
    if not os.path.exists(p):
        abort(404)
    size = _tree_size(p)
    if os.path.isdir(p):
        shutil.rmtree(p)
    else:
        os.remove(p)
    if size:
        _add_used(user["id"], -size)
    db.ex("DELETE FROM trash_items WHERE trash_name=? AND user_id=?", (name, user["id"]))
    db.log_activity(user["id"], "delete_permanent", name)
    return jsonify({"ok": True, "remaining_bytes": _remaining(db.get_user(user["id"]))})


@bp.route("/api/empty_trash", methods=["POST"])
def empty_trash():
    user = _need_user()
    trash = paths.trash_root(user["username"])
    freed = 0
    if os.path.isdir(trash):
        with os.scandir(trash) as it:
            for e in it:
                try:
                    freed += _tree_size(e.path)
                    if e.is_dir():
                        shutil.rmtree(e.path)
                    else:
                        os.remove(e.path)
                except OSError:
                    pass
    if freed:
        _add_used(user["id"], -freed)
    db.ex("DELETE FROM trash_items WHERE user_id=?", (user["id"],))
    db.log_activity(user["id"], "empty_trash", "%d o liberés" % freed)
    return jsonify({"ok": True, "remaining_bytes": _remaining(db.get_user(user["id"]))})


# --- gallery --------------------------------------------------------------

@bp.route("/api/gallery")
def gallery():
    user = _need_user()
    auth.touch_activity()
    kind = request.args.get("kind", "photo")
    root = paths.user_root(user["username"])
    items = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if taskrunner.media_kind(fn) == kind:
                p = os.path.join(dirpath, fn)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                items.append({"path": paths.rel_to_user(p, user["username"]),
                              "name": fn, "size": st.st_size, "mtime": int(st.st_mtime)})
    items.sort(key=lambda x: -x["mtime"])
    return jsonify({"items": items[:500]})


@bp.route("/api/text")
def text_preview():
    user = _need_user()
    p = _user_path(user, request.args.get("path", ""))
    if not os.path.isfile(p):
        abort(404)
    if taskrunner.file_kind(p) not in ("text",):
        abort(400)
    with open(p, "rb") as f:
        data = f.read(200 * 1024)
    return data.decode("utf-8", "replace"), 200, {"Content-Type": "text/plain; charset=utf-8"}


# --- tasks ----------------------------------------------------------------

@bp.route("/api/task", methods=["POST"])
def create_task():
    user = _need_user()
    data = request.json or {}
    rel = data.get("path", "")
    kind = data.get("kind", "convert")
    if kind not in ("convert", "cut", "compress", "document"):
        abort(400)
    src = _user_path(user, rel)
    if not os.path.isfile(src):
        abort(404)
    p = {
        "mode": kind,
        "format": (data.get("format") or "").lower().lstrip("."),
        "replace_original": bool(data.get("replace_original")),
        "keep_if_smaller": bool(data.get("keep_if_smaller")),
        "vcodec": data.get("vcodec") or None,
        "acodec": data.get("acodec") or None,
        "vbitrate": data.get("vbitrate") or None,
        "abitrate": data.get("abitrate") or None,
        "crf": data.get("crf") if data.get("crf", "") not in ("", None) else None,
        "preset": data.get("preset") or None,
        "scale_width": int(data["scale_width"]) if data.get("scale_width") else None,
        "fps": data.get("fps") or None,
        "quality": data.get("quality") or None,
        "start": data.get("start") or None,
        "end": data.get("end") or None,
        "reencode": bool(data.get("reencode")),
    }
    if kind == "document":
        if not taskrunner.LIBREOFFICE:
            return jsonify({"error": "LibreOffice absent : installez-le pour convertir les documents"}), 400
        if taskrunner.file_kind(src) not in ("doc", "text", "photo"):
            return jsonify({"error": "type de document non convertible"}), 400
        p["media_kind"] = "doc"
        p["format"] = "pdf"
    else:
        if not taskrunner.FFMPEG:
            return jsonify({"error": "ffmpeg absent sur ce serveur"}), 500
        p["media_kind"] = taskrunner.media_kind(src)
        if not p["format"]:
            return jsonify({"error": "format cible manquant"}), 400
        if p["format"] in taskrunner.AUDIO_DEFAULTS:
            p["media_kind"] = "audio"
        if not taskrunner.format_ok(p["media_kind"], p["format"]):
            return jsonify({"error": "format %s non pris en charge par ce ffmpeg" % p["format"]}), 400
        if p["media_kind"] in ("video", "audio"):
            p["duration_ms"] = taskrunner.duration_ms(src)
    task_id = taskrunner.create_task(user, kind, p, src)
    return jsonify({"ok": True, "task_id": task_id})


@bp.route("/api/tasks")
def list_tasks():
    user = _need_user()
    now = int(time.time())
    # Consulter la liste = voir ses taches : les terminees disparaitront
    # de la liste 1 h plus tard (purge dans taskrunner.purge_seen_tasks).
    db.ex("UPDATE tasks SET seen=? WHERE user_id=? AND seen=0 "
          "AND status IN ('done','failed','cancelled')", (now, user["id"]))
    rows = db.q("SELECT * FROM tasks WHERE user_id=? ORDER BY id DESC LIMIT 100", (user["id"],))
    qv = {e["id"]: e for e in taskrunner.queue_view(user["id"])}
    for t in rows:
        t["params"] = json.loads(t["params"])
        if t["status"] == "running" and t["finished"] == 0:
            t["elapsed"] = now - (t["started"] or now)
        info = qv.get(t["id"])
        if info and t["status"] in ("running", "pending"):
            t["position"] = info["position"]
            t["eta_seconds"] = info["eta_seconds"]
            t["eta_wall_ts"] = info.get("eta_wall_ts")
            t["out_of_queue"] = info.get("out_of_queue", False)
        else:
            t["position"] = None
            t["eta_seconds"] = None
            t["eta_wall_ts"] = None
            t["out_of_queue"] = False
        t["blocked"] = t["message"] in taskrunner.GATE_MSGS
    return jsonify({"tasks": rows, "window": [app_settings.get_float("window_start", 7),
                                              app_settings.get_float("window_end", 18)],
                    "in_window": taskrunner.in_window(),
                    "speed": app_settings.get("encode_speed", "1.5"),
                    "disk_free": taskrunner.disk_free_bytes(),
                    "disk_margin": taskrunner.disk_margin()})


@bp.route("/api/tasks/<int:task_id>/cancel", methods=["POST"])
def cancel_task(task_id):
    user = _need_user()
    t = db.q1("SELECT * FROM tasks WHERE id=? AND user_id=?", (task_id, user["id"]))
    if not t:
        abort(404)
    now = int(time.time())
    if t["status"] == "pending":
        db.ex("UPDATE tasks SET status='cancelled', finished=? WHERE id=?", (now, task_id))
        _sync_link_after_cancel(t, "annulé (en file)")
    elif t["status"] in ("running", "paused"):
        if t["kind"] == "zip":
            # le thread zip s'arrête de lui-même en voyant le statut changer
            db.ex("UPDATE tasks SET status='cancelled', pid=0, finished=? WHERE id=?",
                  (now, task_id))
            try:
                os.remove((t["dst"] or "") + ".part")
            except OSError:
                pass
        else:
            if t["pid"] and t["pid"] > 1:
                try:
                    os.killpg(t["pid"], signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    try:
                        os.kill(t["pid"], signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
            params = json.loads(t["params"]) if isinstance(t["params"], str) else t["params"]
            if t["kind"] == "download":
                # le .part est conservé pour pouvoir reprendre plus tard
                _sync_link_after_cancel(t, "annulé")
            else:
                for f in (t["dst"], (t["dst"] or "") + ".part2", params.get("_part1")):
                    if f and os.path.exists(f):
                        try:
                            os.remove(f)
                        except OSError:
                            pass
            db.ex("UPDATE tasks SET status='cancelled', pid=0, finished=? WHERE id=?",
                  (now, task_id))
    else:
        return jsonify({"error": "tache deja terminee"}), 400
    return jsonify({"ok": True})


def _sync_link_after_cancel(task, message):
    p = task["params"] if isinstance(task["params"], dict) else json.loads(task["params"])
    link_id = p.get("link_id") if p else None
    if not link_id:
        return
    link = db.q1("SELECT * FROM dl_links WHERE id=? AND user_id=?", (link_id, task["user_id"]))
    if link and link["status"] in ("pending", "active"):
        db.ex("UPDATE dl_links SET status='cancelled', error=?, updated=? WHERE id=?",
              (message, int(time.time()), link_id))


# --- notifications --------------------------------------------------------

@bp.route("/api/notifications")
def notifications():
    user = _need_user()
    rows = db.q("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 50", (user["id"],))
    return jsonify({"notifications": rows})


@bp.route("/api/notifications/read", methods=["POST"])
def notifications_read():
    user = _need_user()
    db.ex("UPDATE notifications SET read=1 WHERE user_id=?", (user["id"],))
    return jsonify({"ok": True})


# --- share links ----------------------------------------------------------

@bp.route("/api/share", methods=["POST"])
def share():
    user = _need_user()
    rel = request.json.get("path", "")
    hours = int(request.json.get("hours", 24))
    p = _user_path(user, rel)
    if not os.path.exists(p):
        abort(404)
    token = secrets.token_urlsafe(16)
    db.ex("INSERT INTO shares(token,user_id,path,created,expires) VALUES(?,?,?,?,?)",
          (token, user["id"], rel, int(time.time()),
           int(time.time()) + hours * 3600 if hours > 0 else 0))
    return jsonify({"ok": True, "token": token, "hours": hours})


@bp.route("/s/<token>")
def shared(token):
    row = db.q1("SELECT * FROM shares WHERE token=?", (token,))
    if not row:
        abort(404)
    if row["expires"] and row["expires"] < time.time():
        db.ex("DELETE FROM shares WHERE token=?", (token,))
        abort(410)
    user = db.get_user(row["user_id"])
    if not user:
        abort(404)
    p = paths.safe_resolve(paths.user_root(user["username"]), row["path"])
    if not os.path.exists(p):
        abort(404)
    if os.path.isdir(p):
        return jsonify({"error": "dossier: utilisez /s/<token>?zip=1"}), 400
    return _held_send_file(p, as_attachment=True, download_name=os.path.basename(p))


@bp.route("/s/<token>/zip")
def shared_zip(token):
    row = db.q1("SELECT * FROM shares WHERE token=?", (token,))
    if not row:
        abort(404)
    if row["expires"] and row["expires"] < time.time():
        abort(410)
    user = db.get_user(row["user_id"])
    p = paths.safe_resolve(paths.user_root(user["username"]), row["path"])
    if not os.path.isdir(p):
        abort(404)
    out = os.path.join(paths.tmp_dir(), "share_%s.zip" % token[:8])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(p):
            for fn in filenames:
                fp = os.path.join(dirpath, fn)
                zf.write(fp, os.path.relpath(fp, p))
    @after_this_request
    def _cleanup(response):
        try:
            os.remove(out)
        except OSError:
            pass
        return response
    return _held_send_file(out, as_attachment=True, download_name=os.path.basename(p) + ".zip")
