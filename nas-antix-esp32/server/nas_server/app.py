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

    return app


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
