import hashlib
import json
import os
import time

from . import db, paths, taskrunner
from . import settings as app_settings

CACHE_TTL = 1800


def _walk_files(root, limit=20000):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append((p, st.st_size, int(st.st_mtime)))
            if len(out) >= limit:
                return out
    return out


def _human(n):
    for unit in ("o", "Ko", "Mo", "Go"):
        if n < 1024:
            return "%.1f %s" % (n, unit)
        n /= 1024.0
    return "%.1f To" % n


def _trash_info(user):
    trash = paths.trash_root(user["username"])
    total = 0
    soon = 0
    soon_bytes = 0
    days = max(1, app_settings.get_int("trash_days", 30))
    cutoff = time.time() - days * 86400
    soon_cutoff = time.time() - max(1, days - 7) * 86400
    rows = {r["trash_name"]: r for r in
            db.q("SELECT * FROM trash_items WHERE user_id=?", (user["id"],))}
    if os.path.isdir(trash):
        with os.scandir(trash) as it:
            for e in it:
                sz = taskrunner._tree_size(e.path)
                total += sz
                row = rows.get(e.name)
                ts = (row["trashed_at"] if row and row["trashed_at"] else 0) or int(e.stat().st_mtime)
                if ts <= cutoff:
                    soon += 1
                    soon_bytes += sz
    return total, soon, soon_bytes, days


def _last_open_map(user_id):
    return {r["path"]: r["last_open"] for r in
            db.q("SELECT path, last_open FROM file_stats WHERE user_id=?", (user_id,))}


def _duplicates(files):
    by_size = {}
    for p, sz, _mt in files:
        if sz >= 1024 * 1024:
            by_size.setdefault(sz, []).append(p)
    groups = []
    gain = 0
    for sz, paths_same in by_size.items():
        if len(paths_same) < 2:
            continue
        by_hash = {}
        for p in paths_same:
            try:
                with open(p, "rb") as f:
                    h = hashlib.md5(f.read(65536)).hexdigest()
            except OSError:
                continue
            by_hash.setdefault(h, []).append(p)
        for group in by_hash.values():
            if len(group) >= 2:
                groups.append([{"path": q, "size": sz} for q in sorted(group)])
                gain += sz * (len(group) - 1)
        if len(groups) >= 12:
            break
    return groups, gain


def compute(user):
    """Construit la liste des suggestions pour un utilisateur."""
    items = []
    root = paths.user_root(user["username"])
    remaining = user["quota_bytes"] - user["used_bytes"]
    files = _walk_files(root)

    trash_total, trash_soon, trash_soon_bytes, trash_days = _trash_info(user)
    if trash_total > 0:
        items.append({
            "kind": "trash", "icon": "🗑️",
            "title": "Vous avez %s dans votre corbeille" % _human(trash_total),
            "detail": "Videz-la pour libérer de l'espace (ce qui s'y trouve compte "
                      "toujours dans votre quota).",
            "bytes": trash_total,
        })
    if trash_soon > 0:
        items.append({
            "kind": "trash_soon", "icon": "⏳",
            "title": "%d fichier(s) de la corbeille seront supprimés définitivement "
                     "dans moins de 7 jours" % trash_soon,
            "detail": "%s seront libérés automatiquement (purge à %d jours). "
                      "Restaurez-les si vous en avez encore besoin."
                      % (_human(trash_soon_bytes), trash_days),
        })

    if remaining < max(user["quota_bytes"] // 10, 1024 ** 3) or remaining < 0:
        top = sorted(files, key=lambda f: -f[1])[:5]
        if top:
            items.append({
                "kind": "low_space", "icon": "📉",
                "title": "Vous n'avez bientôt plus d'espace de stockage",
                "detail": "Voici vos fichiers les plus volumineux que vous pourriez "
                          "supprimer afin d'en gagner.",
                "files": [{"path": paths.rel_to_user(p, user["username"]),
                           "name": os.path.basename(p), "size": sz} for p, sz, _mt in top],
                "gain": sum(sz for _p, sz, _mt in top),
            })

    unused_days = app_settings.get_int("suggest_unused_days", 90)
    opened = _last_open_map(user["id"])
    cutoff = time.time() - unused_days * 86400
    unused = [(p, sz, mt) for p, sz, mt in files
              if mt < cutoff and opened.get(paths.rel_to_user(p, user["username"]), 0) < cutoff
              and sz >= 1024 * 1024]
    if unused:
        top = sorted(unused, key=lambda f: -f[1])[:5]
        items.append({
            "kind": "unused", "icon": "🕰️",
            "title": "%d fichier(s) non utilisés depuis plus de %d jours" % (len(unused), unused_days),
            "detail": "Supprimez-les et gagnez %s. Les %d plus gros :"
                      % (_human(sum(sz for _p, sz, _mt in unused)), len(top)),
            "files": [{"path": paths.rel_to_user(p, user["username"]),
                       "name": os.path.basename(p), "size": sz} for p, sz, _mt in top],
            "gain": sum(sz for _p, sz, _mt in unused),
        })

    groups, dup_gain = _duplicates(files)
    if groups:
        n = sum(len(g) - 1 for g in groups)
        items.append({
            "kind": "duplicates", "icon": "👯",
            "title": "%d fichier(s) en double détecté(s)" % n,
            "detail": "Gardez-en un et supprimez l'autre pour libérer %s. "
                      "Les premiers groupes trouvés :" % _human(dup_gain),
            "groups": [[{"path": paths.rel_to_user(e["path"], user["username"]),
                         "name": os.path.basename(e["path"]), "size": e["size"]} for e in g]
                       for g in groups[:6]],
            "gain": dup_gain,
        })

    if remaining < user["quota_bytes"] // 3:
        big_videos = [(p, sz) for p, sz, _mt in files
                      if taskrunner.media_kind(p) == "video" and sz >= 100 * 1024 * 1024]
        if big_videos:
            top = sorted(big_videos, key=lambda f: -f[1])[:5]
            est = int(sum(sz for _p, sz in top) * 0.4)
            items.append({
                "kind": "compress", "icon": "🎞️",
                "title": "Vous pourriez compresser %d vidéo(s) et gagner environ %s"
                         % (len(big_videos), _human(est)),
                "detail": "Lancez une tâche de compression (CRF 26 par exemple) sur vos "
                          "plus grosses vidéos :",
                "files": [{"path": paths.rel_to_user(p, user["username"]),
                           "name": os.path.basename(p), "size": sz} for p, sz in top],
                "gain": est,
            })

    return items


def get(user, refresh=False):
    key = "suggest_cache_%d" % user["id"]
    if not refresh:
        raw = app_settings.get(key)
        if raw:
            try:
                cached = json.loads(raw)
                if time.time() - cached.get("ts", 0) < CACHE_TTL:
                    return cached.get("items", [])
            except ValueError:
                pass
    items = compute(user)
    app_settings.set(key, json.dumps({"ts": int(time.time()), "items": items}))
    return items
