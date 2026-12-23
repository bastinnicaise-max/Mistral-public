import os
import threading

from flask import Flask

from . import blueprint_admin, blueprint_esp32, blueprint_files, blueprint_main
from . import config, db, paths, taskrunner
from . import settings as app_settings


def bootstrap_admin():
    if db.q1("SELECT COUNT(*) AS n FROM users")["n"] > 0:
        return
    boot = config.get("bootstrap_admin") or {}
    username = (boot.get("username") or "admin").strip()
    password = boot.get("password") or "admin"
    quota_gb = config.get("default_quota_gb") or 10
    db.ex("INSERT INTO users(username,pass_hash,quota_bytes,used_bytes,is_admin,created) VALUES(?,?,?,?,1,?)",
          (username, db.hash_password(password), int(float(quota_gb) * 1024**3), 0,
           int(__import__("time").time())))
    paths.ensure_dirs(username)
    print("[nas] compte administrateur créé : %s (changez son mot de passe !)" % username)


def create_app(start_threads=True):
    config.load()
    db.init(_db_path())
    paths.ensure_dirs()
    taskrunner.init_tools()
    taskrunner.recover_after_boot()
    bootstrap_admin()
    if not app_settings.get("esp32_token"):
        # sans jeton, /esp32/ping rejetterait l'ESP32 en 403 pour toujours :
        # on en génère un, que le provisionnement poussera à la carte
        app_settings.set("esp32_token", os.urandom(16).hex())
    db.cleanup_sessions(config.get("session_days"))

    app = Flask(__name__)
    app.config["SECRET_KEY"] = config.get("secret_key")
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024**3  # 2 Go par requête (chunks)
    app.json.sort_keys = False

    # garde-fou anti-asphyxie : le serveur embarqué accepte un nombre de
    # threads ILLIMITÉ — quand la machine rame (disque saturé, encodage
    # ffmpeg, mémoire qui pousse la swap), chaque client qui réessaie ajoute
    # un thread, la file s'allonge, et le processus entier se fige (vivant
    # mais muet). On BORNE le nombre de requêtes traitées en parallèle ;
    # au-delà, réponse 503 immédiate au lieu d'empiler jusqu'à l'asphyxie.
    # /esp32/* est exempté (sondes légères : un ping raté pourrait faire
    # croire à l'ESP32 que le PC est tombé), ainsi que le heartbeat.
    from flask import g, jsonify, request as _rq
    _GATE = threading.BoundedSemaphore(max(4, int(config.get("max_concurrent") or 12)))

    @app.before_request
    def _gate_acquire():
        p = _rq.path
        if p.startswith("/esp32/") or p in ("/api/hb", "/api/me"):
            return None
        if not _GATE.acquire(blocking=False):
            return (jsonify({"error": "serveur saturé, réessayez dans un instant"}), 503)
        g._gated = True

    @app.teardown_request
    def _gate_release(exc=None):
        if g.pop("_gated", None):
            try:
                _GATE.release()
            except ValueError:
                pass

    app.register_blueprint(blueprint_main.bp)
    app.register_blueprint(blueprint_files.bp)
    app.register_blueprint(blueprint_admin.bp)
    app.register_blueprint(blueprint_esp32.bp)

    @app.context_processor
    def _asset_version():
        # cache-busting : /static/app.js?v=<mtime> — le navigateur recharge
        # le JS/CSS dès qu'on met le code à jour (sinon il peut garder une
        # vieille version en cache pendant des jours, avec des boutons morts)
        import os
        def asset_v(name):
            try:
                return str(int(os.stat(os.path.join(app.static_folder, name)).st_mtime))
            except OSError:
                return "0"
        return {"asset_v": asset_v}

    @app.errorhandler(401)
    def _401(e):
        return {"error": "unauthorized"}, 401

    @app.errorhandler(403)
    def _403(e):
        return {"error": "forbidden"}, 403

    @app.errorhandler(404)
    def _404(e):
        if request_is_api():
            return {"error": "not found"}, 404
        return e

    @app.errorhandler(400)
    def _400(e):
        return {"error": str(e.description if hasattr(e, "description") else e)}, 400

    if start_threads:
        threading.Thread(target=taskrunner.worker_loop, daemon=True).start()
        from . import powerctl
        threading.Thread(target=powerctl.watchdog_loop, daemon=True).start()
        threading.Thread(target=_esp_provision_loop, daemon=True).start()
        threading.Thread(target=selfcheck_loop, daemon=True).start()

    return app


def selfcheck_loop():
    """Gardien anti-figeage : le PC peut rester ALLUME alors que le serveur ne
    repond plus (saturation memoire pendant de gros transferts sur une vieille
    machine 32 bits, thread bloque...). On teste une vraie requete HTTP locale
    toutes les 30 s ; au bout de 3 echecs (~90 s), on ecrit la pile de TOUS
    les threads + la memoire dans le log (diagnostic de la cause), puis on
    tue le processus proprement : le cron nas-watchdog relance le service
    une minute plus tard. Sans ca, le serveur restait fige pour toujours,
    le status init.d disait « tourne » (pid existant) et les sites etaient morts."""
    import os
    import sys
    import time
    import traceback
    import urllib.request
    port = config.get("port") or 8000
    # NOTE : /status vit dans le blueprint esp32 (url_prefix=/esp32)
    url = "http://127.0.0.1:%d/esp32/status" % port
    time.sleep(120)   # grace de demarrage (le disque peut arriver tard)
    fails = 0
    while True:
        time.sleep(30)
        ok = False
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                ok = 200 <= r.status < 300
        except Exception:
            ok = False
        if ok:
            fails = 0
            continue
        fails += 1
        print("[selfcheck] le serveur ne repond pas en local (%d/3)" % fails,
              flush=True)
        if fails < 3:
            if fails == 2:
                # on va bientot nous tuer et relancer (~2 min d'interruption
                # VOLONTAIRE) : on preveille l'ESP32 pour que la veille
                # anti-crash ne prenne pas ce redemarrage pour un crash et
                # n'appuie pas sur le bouton (sur ce cablage, un appui
                # pendant que le PC tourne l'ETEINT !)
                try:
                    from . import powerctl
                    powerctl._esp_request("/api/restarting", timeout=2)
                    print("[selfcheck] redemarrage annonce a l'ESP32", flush=True)
                except Exception:
                    pass
            continue
        try:
            print("[selfcheck] FIGEAGE detecte — piles de tous les threads :",
                  flush=True)
            for tid, frame in sys._current_frames().items():
                print("--- thread %s ---" % tid, flush=True)
                print("".join(traceback.format_stack(frame)), flush=True)
            try:
                with open("/proc/self/status") as f:
                    for line in f:
                        if line.startswith(("VmRSS", "VmSize", "Threads")):
                            print("[selfcheck] " + line.strip(), flush=True)
            except OSError:
                pass
        except Exception:
            pass
        print("[selfcheck] redemarrage du serveur (le cron nas-watchdog "
              "relancera le service)", flush=True)
        os._exit(1)


def _esp_provision_loop():
    """Veille permanente : toutes les 60 s, contrôle de santé de l'ESP32 ;
    si le ping échoue (carte éteinte, jeton désaligné après un reflash,
    URL périmée), on re-provisionne URL + jeton + mot de passe admin."""
    import time
    from . import powerctl
    time.sleep(15)
    while True:
        try:
            if not powerctl.esp_healthy():
                ok, note = powerctl.provision_esp()
                print("[nas] ESP32 : %s" % note)
        except Exception as exc:
            print("[nas] veille ESP32 : %s" % exc)
        time.sleep(60)


def request_is_api():
    from flask import request
    return request.path.startswith("/api/") or request.path.startswith("/esp32/")


def _db_path():
    import os
    return os.path.join(config.get("data_root"), "nas.db")


def main():
    import time
    # machine 32 bits : la pile par défaut d'un thread Linux est de 8 Mo
    # VIRTUELS ; le serveur crée un thread par requête et l'espace
    # d'adressage 32 bits (~3 Go) sature bien avant la RAM réelle dès qu'il
    # y a du monde. 512 Ko par thread suffisent largement pour Flask.
    try:
        threading.stack_size(512 * 1024)
    except (ValueError, RuntimeError):
        pass
    app = None
    while app is None:
        try:
            app = create_app(start_threads=True)
        except Exception as e:
            print("[nas] démarrage impossible (%s) — nouvel essai dans 10 s "
                  "(le disque de données est peut-être monté après la session)" % e,
                  flush=True)
            time.sleep(10)
    app_settings.set("last_activity", time.time())
    app.run(host=config.get("host"), port=config.get("port"), threaded=True,
            use_reloader=False)


if __name__ == "__main__":
    main()
