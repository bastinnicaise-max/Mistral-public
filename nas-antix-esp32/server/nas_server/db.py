import hashlib
import os
import secrets
import sqlite3
import threading
import time

_LOCK = threading.RLock()
_CONN = None
_LOCK_TIMEOUT = 15.0  # s : au-dela, on prefere echouer que figer tout le serveur

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  pass_hash TEXT NOT NULL,
  quota_bytes INTEGER NOT NULL DEFAULT 0,
  used_bytes INTEGER NOT NULL DEFAULT 0,
  is_admin INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  message TEXT NOT NULL,
  kind TEXT DEFAULT 'info',
  created INTEGER NOT NULL,
  read INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  params TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  progress REAL DEFAULT 0,
  message TEXT DEFAULT '',
  src TEXT DEFAULT '',
  dst TEXT DEFAULT '',
  pid INTEGER DEFAULT 0,
  created INTEGER NOT NULL,
  started INTEGER DEFAULT 0,
  finished INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS shares(
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  path TEXT NOT NULL,
  created INTEGER NOT NULL,
  expires INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS activity(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER,
  action TEXT,
  detail TEXT,
  ts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trash_items(
  trash_name TEXT NOT NULL,
  user_id INTEGER NOT NULL,
  orig_path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dl_links(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  url TEXT NOT NULL,
  status TEXT DEFAULT 'pending',
  title TEXT DEFAULT '',
  error TEXT DEFAULT '',
  dir TEXT DEFAULT '',
  task_id INTEGER DEFAULT 0,
  size INTEGER DEFAULT 0,
  created INTEGER NOT NULL,
  updated INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS favorites(
  user_id INTEGER NOT NULL,
  path TEXT NOT NULL,
  PRIMARY KEY(user_id, path)
);
CREATE TABLE IF NOT EXISTS markers(
  user_id INTEGER NOT NULL,
  path TEXT NOT NULL,
  color TEXT DEFAULT 'red',
  PRIMARY KEY(user_id, path)
);
CREATE TABLE IF NOT EXISTS file_stats(
  user_id INTEGER NOT NULL,
  path TEXT NOT NULL,
  size INTEGER DEFAULT 0,
  mtime INTEGER DEFAULT 0,
  last_open INTEGER DEFAULT 0,
  PRIMARY KEY(user_id, path)
);
CREATE INDEX IF NOT EXISTS idx_sessions_exp ON sessions(expires);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, read);
CREATE INDEX IF NOT EXISTS idx_links_user ON dl_links(user_id, status);
"""

_MIGRATIONS = [
    "ALTER TABLE trash_items ADD COLUMN trashed_at INTEGER DEFAULT 0",
    "ALTER TABLE tasks ADD COLUMN priority INTEGER DEFAULT 0",
    "ALTER TABLE tasks ADD COLUMN seen INTEGER DEFAULT 0",
]


def init(db_path):
    global _CONN
    parent = os.path.dirname(db_path)
    mount = os.path.dirname(parent)
    if not os.path.isdir(mount):
        # ne pas recréer l'arborescence sur le disque système si le disque
        # de données n'est pas encore monté (démarrage avant la session)
        raise RuntimeError("disque de données absent (non monté ?) : %s" % parent)
    os.makedirs(parent, exist_ok=True)
    _CONN = sqlite3.connect(db_path, check_same_thread=False)
    _CONN.row_factory = sqlite3.Row
    _CONN.execute("PRAGMA journal_mode=WAL")
    with _LOCK:
        _CONN.executescript(SCHEMA)
        for stmt in _MIGRATIONS:
            try:
                _CONN.execute(stmt)
            except sqlite3.OperationalError:
                pass
        _CONN.commit()


def _db():
    if _CONN is None:
        raise RuntimeError("db.init() not called")
    return _CONN


def q(sql, args=()):
    # acquire avec timeout : si un thread restait jamais coince pendant une
    # ecriture (disque qui rame), l'acquisition sans limite figerait TOUS les
    # autres threads (site mort, status 'tourne') pour toujours. La, on
    # echoue en 15 s et la requete renvoie une erreur — le serveur reste vivant.
    if not _LOCK.acquire(timeout=_LOCK_TIMEOUT):
        raise sqlite3.OperationalError(
            "base occupée (verrou détenu > %.0f s)" % _LOCK_TIMEOUT)
    try:
        rows = _db().execute(sql, args).fetchall()
    finally:
        _LOCK.release()
    return [dict(r) for r in rows]


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def ex(sql, args=()):
    if not _LOCK.acquire(timeout=_LOCK_TIMEOUT):
        raise sqlite3.OperationalError(
            "base occupée (verrou détenu > %.0f s)" % _LOCK_TIMEOUT)
    try:
        cur = _db().execute(sql, args)
        _db().commit()
    finally:
        _LOCK.release()
    return cur


# --- passwords -----------------------------------------------------------

def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return "pbkdf2$120000$%s$%s" % (salt.hex(), digest.hex())


def verify_password(password, stored):
    try:
        _, iters, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iters)
        )
        return secrets.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False


# --- helpers -------------------------------------------------------------

def get_user(user_id):
    return q1("SELECT * FROM users WHERE id=?", (user_id,))


def get_user_by_name(username):
    return q1("SELECT * FROM users WHERE username=?", (username,))


def notify(user_id, message, kind="info"):
    ex(
        "INSERT INTO notifications(user_id,message,kind,created) VALUES(?,?,?,?)",
        (user_id, message, kind, int(time.time())),
    )


def log_activity(user_id, action, detail=""):
    ex(
        "INSERT INTO activity(user_id,action,detail,ts) VALUES(?,?,?,?)",
        (user_id, action, detail[:400], int(time.time())),
    )


def cleanup_sessions(session_days):
    ex("DELETE FROM sessions WHERE expires < ?", (int(time.time()),))
    ex(
        "DELETE FROM sessions WHERE expires > ?",
        (int(time.time()) + session_days * 86400 + 60,),
    )
