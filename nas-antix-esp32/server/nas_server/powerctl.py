import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

from . import config, db
from . import settings as app_settings
from . import taskrunner

POWEROFF_CMD = "/sbin/poweroff"
SUDO = "/usr/bin/sudo"
DEFAULT_ESP_TOKEN = "change-moi-jeton-secret"
MDNS_DEFAULT = "http://nas-power.local"


def esp32_url():
    return (app_settings.get("esp32_url") or "").rstrip("/")


# --- activite « en vol » (lecture video, transferts) -----------------------

# Compteur de travaux utilisateur EN COURS cote serveur : lecture d'une video
# via /api/raw (le navigateur garde la requete ouverte pendant toute la
# lecture), morceau d'upload en vol, telechargement en cours. Tant que ce
# compteur est > 0, l'extinction AUTOMATIQUE est suspendue — exactement comme
# une video « garde le PC allume sans bouger la souris ». Les demandes
# EXPLICITES (bouton admin, bouton physique ESP32) passent toujours.
_HOLDS = 0
_HOLDS_LOCK = threading.Lock()


def hold_open():
    """Declare le debut d'un travail en vol (stream, transfert)."""
    global _HOLDS
    with _HOLDS_LOCK:
        _HOLDS += 1


def release_open():
    """Fin d'un travail en vol (appele meme si le client deconnecte brutalement)."""
    global _HOLDS
    with _HOLDS_LOCK:
        _HOLDS = max(0, _HOLDS - 1)


def active_holds():
    with _HOLDS_LOCK:
        return _HOLDS


def maintenance_enabled():
    return app_settings.get("maintenance") == "1"


_maint_reaffirm_ev = None   # arrêt du thread de ré-affirmation maintenance


def _maintenance_reaffirm_loop(stop_ev):
    """Ré-affirme le mode maintenance toutes les 30 s tant qu'il est actif :
    l'état ESP32 est en RAM — si la carte redémarre, elle perdrait la
    maintenance et la veille anti-crash pourrait rallumer le PC."""
    while not stop_ev.is_set() and maintenance_enabled():
        _esp_request("/api/maintenance", {"enabled": True}, timeout=6)
        for _ in range(60):
            if stop_ev.is_set() or not maintenance_enabled():
                return
            time.sleep(0.5)


def set_maintenance(on, push=True):
    """Mode maintenance : posé par l'admin, ou AVANT un test complet / une
    mise à jour (redémarrage). Poussé à l'ESP32 : sa page affiche alors
    « Maintenance en cours » et refuse d'allumer le PC. Pendant toute la
    maintenance, un thread ré-affirme l'état à l'ESP32 (survit au reboot de
    la carte) et le serveur s'interdit toute extinction automatique."""
    global _maint_reaffirm_ev
    app_settings.set("maintenance", "1" if on else "0")
    ok = True
    if push:
        ok = _esp_request("/api/maintenance", {"enabled": bool(on)}, timeout=6)
    if on:
        _maint_reaffirm_ev = threading.Event()
        threading.Thread(target=_maintenance_reaffirm_loop,
                         args=(_maint_reaffirm_ev,), daemon=True).start()
    elif _maint_reaffirm_ev is not None:
        _maint_reaffirm_ev.set()
    db.log_activity(None, "maintenance", "%s (push ESP32 : %s)"
                    % ("ON" if on else "OFF", "ok" if ok else "échec"))
    return ok


def update_mode_enabled():
    return app_settings.get("esp_update") == "1"


def set_update_mode(on, push=True):
    """État « Mise à jour » sur l'ESP32 (firmware récent) : sa page affiche
    « Mise à jour en cours » et refuse d'allumer le PC pendant l'installation.
    Vieux firmware (pas de /api/update) : on retombe sur la maintenance, qui
    grise aussi le bouton."""
    app_settings.set("esp_update", "1" if on else "0")
    if not push:
        return True
    ok = _esp_request("/api/update", {"on": bool(on)}, timeout=6)
    if not ok and on:
        _esp_request("/api/maintenance", {"enabled": True}, timeout=6)
    db.log_activity(None, "maintenance", "état mise à jour %s (push ESP32 : %s)"
                    % ("ON" if on else "OFF", "ok" if ok else "secours maintenance"))
    return ok


_RESOLVE_LOCK = threading.Lock()
# cache memoire du dernier resultat de resolution : SANS lui, si l'ESP32
# devenait injoignable > 15 min (cache disque epuise), CHAQUE /api/hb
# (exempte du plafond de requetes) declenchait sa propre resolution mDNS
# bloquante 5-20 s -> les threads hb s'accumulaient sans limite -> site
# entier fige. La : 1 seule resolution a la fois, resultat partage 60 s,
# et apres un echec on ne reessaie qu'apres 60 s.
_RESOLVE_MEM = {"url": None, "ts": 0.0, "fail_ts": 0.0}
_RESOLVE_TTL = 60.0


def esp_url_clients():
    """URL ESP32 à donner aux navigateurs : IP impérativement, car tous les
    clients ne savent pas résoudre le mDNS « .local » (Android, Windows sans
    Bonjour). Priorité à l'IP source des pings de la carte (fraîche, < 15 min,
    enregistrée par /esp32/ping) : elle arrive toutes les 5 s et ne dépend
    d'aucune résolution (nss-mdns/avahi peuvent être absents du serveur).
    Sinon une URL déjà en IP, sinon la résolution serveur, sinon la dernière
    IP connue, sinon le nom mDNS en dernier recours."""
    ip_url = app_settings.get("esp_ip_resolved") or ""
    ts = float(app_settings.get("esp_ip_ts", 0) or 0)
    now = time.time()
    if ip_url and now - ts < 900:
        _RESOLVE_MEM["url"] = ip_url
        _RESOLVE_MEM["ts"] = now
        return ip_url
    base = esp32_url() or MDNS_DEFAULT
    if ".local" not in base:
        return base
    # deja resolu recemment en memoire (par un autre heartbeat) ?
    if _RESOLVE_MEM["url"] and now - _RESOLVE_MEM["ts"] < _RESOLVE_TTL:
        return _RESOLVE_MEM["url"]
    # echec recent ? inutile de re-bloquer : reponse immediate
    if now - _RESOLVE_MEM["fail_ts"] < _RESOLVE_TTL:
        return ip_url or base
    with _RESOLVE_LOCK:
        # un autre thread a peut-etre resolu pendant l'attente du verrou
        if _RESOLVE_MEM["url"] and time.time() - _RESOLVE_MEM["ts"] < _RESOLVE_TTL:
            return _RESOLVE_MEM["url"]
        resolved = _resolve_esp(base)
        if resolved != base:
            _RESOLVE_MEM["url"] = resolved
            _RESOLVE_MEM["ts"] = time.time()
            app_settings.set("esp_ip_resolved", resolved)
            app_settings.set("esp_ip_ts", int(time.time()))
            return resolved
        _RESOLVE_MEM["fail_ts"] = time.time()
    return ip_url or base


def esp32_token():
    return app_settings.get("esp32_token") or ""


def esp32_admin_pass():
    return app_settings.get("esp32_admin_pass") or ""


def _resolve_esp(base):
    """Resolve a http://nas-power.local base to its IP (avahi fallback)."""
    import socket
    import subprocess
    m = base.split("//", 1)
    if len(m) != 2 or not m[1].endswith(".local"):
        return base
    host = m[1].split("/", 1)[0]
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET)
        ip = infos[0][4][0]
        return base.replace(host, ip, 1)
    except OSError:
        pass
    try:
        out = subprocess.run(["/usr/bin/avahi-resolve", "-n", host],
                             capture_output=True, timeout=5).stdout.decode()
        ip = out.split()[-1] if out.strip() else ""
        if ip:
            return base.replace(host, ip, 1)
    except (OSError, subprocess.SubprocessError):
        pass
    return base


def esp_healthy():
    """True si l'ESP32 répond au ping avec le bon jeton (contrôle de santé
    léger, utilisé par la boucle de réparation automatique)."""
    import urllib.request
    base = _resolve_esp(esp32_url()) or MDNS_DEFAULT
    req = urllib.request.Request(base + "/api/ping",
                                 headers={"X-ESP-Token": esp32_token()})
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            return resp.status == 200
    except urllib.error.HTTPError:
        return False   # 403 : jeton refusé -> réparation nécessaire
    except (urllib.error.URLError, OSError):
        return False


def server_url():
    """URL du serveur NAS vue depuis le réseau local."""
    import socket
    override = (config.get("public_url") or "").rstrip("/")
    if override:
        return override
    port = config.get("port") or 8000
    ip = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except OSError:
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            ip = ""
    if not ip or ip.startswith("127."):
        return ""
    return "http://%s:%s" % (ip, port)


def provision_esp():
    """Push our URL, token and admin password into the ESP32 (auto setup).
    Returns (ok, note). A factory-fresh ESP32 still holds the default token,
    which is accepted once for the first provisioning."""
    base = esp32_url()
    if not base:
        return False, "adresse de l'ESP32 non configurée (réglages admin)"
    token = esp32_token()
    if not token:
        # auto-réparation : un jeton absent/effacé est régénéré ici même,
        # la synchronisation reste possible sans repasser par les réglages
        token = os.urandom(16).hex()
        app_settings.set("esp32_token", token)
    url = server_url()
    if not url:
        return False, "URL du serveur introuvable (pas de réseau ?)"
    payload = {"pcurl": url, "token": token}
    ap = esp32_admin_pass()
    if ap:
        payload["adminpass"] = ap

    def _try(cand):
        if token and _esp_request("/api/provision", payload, timeout=5, base=cand):
            return True, "URL, jeton et mot de passe admin envoyés à l'ESP32"
        if token and _esp_request("/api/provision", payload, timeout=5,
                                  token=DEFAULT_ESP_TOKEN, base=cand):
            return True, "ESP32 neuf configuré automatiquement (jeton d'usine accepté)"
        if ap and _esp_request("/api/provision", payload, timeout=5, token="",
                               admin_pass=ap, base=cand):
            return True, "ESP32 réapparié via le mot de passe admin commun"
        return False, ""

    # URL configurée d'abord ; si elle est morte (vieille IP statique alors
    # que l'ESP32 est en DHCP), secours automatique sur le nom mDNS, et le
    # réglage est corrigé pour les fois suivantes
    candidates = [_resolve_esp(base)]
    if base.rstrip("/") != MDNS_DEFAULT and candidates[0].rstrip("/") != MDNS_DEFAULT:
        candidates.append(MDNS_DEFAULT)
    for cand in candidates:
        ok, note = _try(cand)
        if ok:
            if cand == MDNS_DEFAULT and base.rstrip("/") != MDNS_DEFAULT:
                app_settings.set("esp32_url", MDNS_DEFAULT)
                db.log_activity(None, "esp_sync",
                                "URL ESP32 injoignable (%s) -> réglage corrigé sur %s" % (base, MDNS_DEFAULT))
            return True, note
    return False, "ESP32 injoignable sur %s (vérifiez qu'il est allumé et son IP)" % candidates[0]


def _esp_request(path, payload=None, timeout=4, token=None, base=None,
                 admin_pass=None):
    """POST JSON to the ESP32. Returns True on success, False otherwise."""
    base = base or _resolve_esp(esp32_url())
    if not base:
        return False
    url = base + path
    data = None
    headers = {"X-ESP-Token": token if token is not None else esp32_token()}
    if admin_pass:
        headers["X-Admin-Pass"] = admin_pass
    if payload is not None:
        import json
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def schedule_wake(hour, minute):
    """Tell the ESP32 to power the PC on at hour:minute (stored in NVS)."""
    ok = _esp_request("/api/wake", {"enabled": True, "hour": hour, "minute": minute})
    if ok:
        # marqueur : ce reveil a ete programme par le serveur (pas par
        # l'utilisateur dans le portail de la carte). _sync_wake_schedule
        # s'en servira pour l'ANNULER tout seul quand plus rien n'attend —
        # sans ca, la carte réveillait le PC CHAQUE JOUR a 7h pour toujours,
        # meme quand toutes les taches etaient terminees depuis longtemps.
        app_settings.set("wake_by_server", 1)
    db.log_activity(None, "wake_schedule", "ESP32 wake %02d:%02d -> %s" % (hour, minute, ok))
    return ok


def clear_wake():
    ok = _esp_request("/api/wake", {"enabled": False})
    if ok:
        app_settings.set("wake_by_server", 0)
    return ok


def _waiting_tasks():
    """Taches qui justifient un reveil : en attente (hors file quota
    exclue — un import bloque faute d'espace n'est pas une raison de
    reveiller le PC tous les matins) ou en pause."""
    r = db.q1(
        "SELECT COUNT(*) AS n FROM tasks WHERE (status='paused' OR "
        "(status='pending' AND message != 'Libérez de l''espace pour continuer'))"
    )
    return r["n"] if r else 0


def _sync_wake_schedule(w_start, first=False):
    """Réconcilie le réveil programmé sur la carte avec la réalité de la
    file : on (re)programme s'il reste des tâches, on ANNULE si plus rien
    n'attend. Appelée toutes les 10 min par _tick — c'est ce qui manquait :
    une fois armé, le réveil 7h ne s'éteignait JAMAIS tout seul."""
    waiting = _waiting_tasks()
    marked = app_settings.get("wake_by_server") == "1"
    # premier passage apres une mise a jour : la NVS de la carte peut avoir
    # un reveil arme par une ANCIENNE version (sans marqueur) — s'il ne
    # reste rien a traiter, on l'annule une fois pour toutes
    if waiting > 0:
        if not marked:
            schedule_wake(w_start, 0)
        return
    if marked or first:
        if clear_wake():
            db.log_activity(None, "wake_schedule",
                            "reveil annule : plus aucune tache en attente%s"
                            % (" (nettoyage apres mise a jour)" if first else ""))


def esp32_shutdown_request():
    """Ask the ESP32 to request a graceful shutdown from the PC (round trip)."""
    return _esp_request("/api/request_shutdown")


def _do_poweroff(reason):
    # poweroff_sent est RAFRAICI a chaque demande : c'est lui qui declenche la
    # redirection immediate des navigateurs vers l'ESP32 via /api/hb. L'ancien
    # anti-rebond (return sans rien faire pendant 2 min) pouvait avaler un
    # « arret immediat » sans meme annoncer l'extinction.
    now = time.time()
    last = float(app_settings.get("poweroff_sent", 0) or 0)
    app_settings.set("poweroff_sent", now)
    if last > 0 and now - last < 120:
        return   # extinction deja lancee il y a moins de 2 min : on ne relance pas
    db.log_activity(None, "poweroff", reason)
    # notification pour les admins : la prochaine extinction inattendue
    # s'expliquera toute seule (qui, quel chemin, quand)
    try:
        for a in db.q("SELECT id FROM users WHERE is_admin=1"):
            db.notify(a["id"], "Extinction du PC : %s" % reason, kind="info")
    except Exception:
        pass
    # Annonce DIRECTE a l'ESP32 AVANT de lancer la commande : le ping toutes
    # les 5 s est trop lent — systemd tue le serveur en 1-2 s apres poweroff,
    # l'ESP32 peut ne jamais voir poweroff:true au ping et la veille anti-crash
    # rallumait alors le PC juste apres l'extinction (appui « non volontaire »).
    # /api/manual_off arme volontaryUntil + wdVoluntary cote carte : plus jamais
    # de rallumage pour une extinction demandee par le serveur. Best-effort :
    # si la carte est injoignable, le ping reste le second filet.
    try:
        _esp_request("/api/manual_off", timeout=3)
    except Exception:
        pass
    # cascade de chemins complets (meme cause que le reboot manquant des mises
    # a jour : sudoers n'autorise que des chemins complets). Si TOUT echoue,
    # on ANNULE l'annonce : sinon l'ESP32 affiche « s'eteint » et les
    # navigateurs sont renvoyes vers lui pendant que le PC tourne encore.
    ok = False
    for cmd in ([SUDO, "-n", "/sbin/poweroff"],
                [SUDO, "-n", "/usr/sbin/poweroff"],
                [SUDO, "-n", "poweroff"],
                [SUDO, "-n", "/sbin/shutdown", "-h", "now"],
                [SUDO, "-n", "shutdown", "-h", "now"]):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=15)
            if r.returncode == 0:
                ok = True
                break
        except subprocess.TimeoutExpired:
            # le PC s'eteint : notre processus meurt avec la machine
            ok = True
            break
        except (FileNotFoundError, OSError):
            continue
    if not ok:
        app_settings.set("poweroff_sent", "0")
        db.log_activity(None, "poweroff",
                        "ECHEC de l'extinction (sudoers ?) : annonce annulee")
        for a in db.q("SELECT id FROM users WHERE is_admin=1"):
            db.notify(a["id"],
                      "Extinction impossible : la commande a été refusée "
                      "(vérifiez le fichier sudoers de l'utilisateur nas). "
                      "L'annonce d'extinction a été annulée.", kind="error")


def shutdown_for_night(reason="fin de fenetre de travail"):
    """Schedule 7h wake if tasks are waiting, then power off."""
    if _waiting_tasks() > 0:
        schedule_wake(app_settings.get_int("window_start", 7), 0)
    _do_poweroff(reason)


def shutdown_now(reason="arret demande"):
    _do_poweroff(reason)


def _tick():
    """Watchdog loop body, runs every ~20 s."""
    now = time.time()
    lt = time.localtime(now)
    hour = lt.tm_hour + lt.tm_min / 60.0
    w_start = app_settings.get_float("window_start", 7)
    w_end = app_settings.get_float("window_end", 18)
    inactivity = app_settings.get_int("inactivity_minutes", 30) * 60
    last_activity = float(app_settings.get("last_activity", 0) or 0)
    idle = now - last_activity if last_activity else 0

    running = db.q1(
        "SELECT COUNT(*) AS n FROM tasks WHERE status='running'"
    )["n"]
    # les tâches « hors file » (quota utilisateur dépassé) ne retiennent pas
    # le PC allumé : elles attendent une action de l'utilisateur
    pending = db.q1(
        "SELECT COUNT(*) AS n FROM tasks WHERE status='pending' "
        "AND message != 'Libérez de l''espace pour continuer'"
    )["n"]
    paused = db.q1(
        "SELECT COUNT(*) AS n FROM tasks WHERE status='paused'"
    )["n"]
    # travail utilisateur EN VOL hors file des taches : lecture d'une video,
    # transfert de fichiers en cours... autant de raisons de garder le PC allume
    # + delai de grace apres le dernier morceau recu (10 min) : couvre un
    # transfert qui marque un arret (reseau lent, onglet en arriere-plan)
    busy = active_holds() > 0 or now < float(app_settings.get("transfer_until", 0) or 0)

    # Graceful shutdown requested by the ESP32 (or admin): finish ACTIVE work
    # only. Seules les taches EN COURS retiennent l'arret ; les taches en
    # attente/en pause ne bloquent plus (un reveil est programme pour qu'elles
    # reprennent au prochain boot), et les taches finies/annulees n'ont jamais
    # du compter.
    if app_settings.get("esp_shutdown_request") == "1":
        # « extinction apres la fin du travail en cours » : les TRANSFERTS et
        # LECTURES en vol comptent aussi (avant, seul running comptait — un
        # import en cours etait coupe). Par securite, au-dela de 30 min
        # d'attente on execute quand meme la demande (elle peut dater).
        req_ts = float(app_settings.get("esp_shutdown_ts", 0) or 0)
        if running == 0 and (not busy or (req_ts and now - req_ts > 1800)):
            app_settings.set("esp_shutdown_request", 0)
            app_settings.set("esp_shutdown_ts", 0)
            if pending > 0 or paused > 0:
                schedule_wake(w_start, 0)
            _do_poweroff("arret gracieux demande (ESP32/admin)")
        return

    # maintenance (admin, test, mise à jour) : AUCUNE extinction automatique
    # — l'admin garde la main (avant, l'inactivité de 30 min éteignait le PC
    # en pleine maintenance, et la veille anti-crash le rallumait ensuite !)
    if app_settings.get("maintenance") == "1" or app_settings.get("esp_update") == "1":
        return

    # toutes les 10 min : réconcilie le réveil programmé sur l'ESP32 avec la
    # file réelle (annule le réveil 7h si plus aucune tâche n'attend — avant,
    # une fois armé, il réveillait le PC TOUS LES JOURS pour toujours)
    prev_sync = float(app_settings.get("wake_sync_ts", 0) or 0)
    if now - prev_sync > 600:
        app_settings.set("wake_sync_ts", now)
        try:
            _sync_wake_schedule(w_start, first=(prev_sync == 0))
        except Exception:
            pass

    outside = hour >= w_end or hour < w_start
    if outside:
        if running > 0:
            taskrunner.pause_all()
            return
        if busy:
            return   # lecture video / transfert en cours : JAMAIS d'extinction automatique
        # Rule: no user activity for the last 30 min before window end
        # -> power off as soon as tasks are paused. Generic inactivity rule too.
        window_end_ts = time.mktime(
            (lt.tm_year, lt.tm_mon, lt.tm_mday, int(w_end), int((w_end % 1) * 60), 0, 0, 0, -1)
        )
        idle_30min_before_end = last_activity and last_activity <= window_end_ts - 1800
        if idle_30min_before_end or idle >= inactivity:
            shutdown_for_night()
    else:
        if running == 0 and not busy and idle >= inactivity:
            if pending == 0:
                shutdown_for_night("inactivite")
            else:
                # file en attente mais RIEN ne tourne : si aucune tâche n'a
                # démarré depuis 2 h, la file est bloquée (import hors file
                # oublié, tâche qui ne peut pas partir…) — elle ne justifie
                # pas de laisser le PC allumé toute la journée. On éteint :
                # les tâches réelles reprennent au prochain réveil 7h.
                last_start = db.q1("SELECT MAX(started) AS m FROM tasks")["m"] or 0
                if now - int(last_start) >= 7200:
                    shutdown_for_night(
                        "inactivite (file en attente mais rien demarre depuis 2 h)")


def watchdog_loop():
    import traceback
    while True:
        time.sleep(20)
        try:
            _tick()
        except Exception:
            traceback.print_exc()
