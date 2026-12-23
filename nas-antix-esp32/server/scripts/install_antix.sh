#!/bin/bash
# ============================================================================
#  Installateur du NAS "à la demande" — tour antiX 32 bits
#
#  À lancer EN ROOT sur la tour (avec bash, pas sh) :
#      sudo bash install_antix.sh
#  (lancé avec « sh », le script se relance tout seul sous bash)
#
#  Options :
#      --data-root CHEMIN     racine des données (défaut : /media/Donnees/NAS)
#      --admin-pass PASS      mot de passe admin UNIQUE (interface NAS + ESP32)
#      --esp-ip IP            IP statique de l'ESP32 (optionnel ; sinon
#                             automatique via mDNS : http://nas-power.local)
#      --with-libreoffice     installe aussi LibreOffice (documents -> PDF)
#      --no-libreoffice       ne même pas demander
#      --uninstall            désinstalle le service (les données sont gardées)
#
#  Le script est idempotent : on peut le relancer sans perdre la config
#  existante (/etc/nas-server/config.json) ni les données.
# ============================================================================
# antiX : « sh » pointe vers dash, qui refuse « set -o pipefail » →
# on se relance sous bash AVANT toute autre instruction
if [ -z "${BASH_VERSION:-}" ]; then
  echo "[i] lancé avec sh/dash : relance sous bash…"
  exec bash "$0" "$@"
fi
set -euo pipefail

NAS_USER="nas"
APP_DIR="/opt/nas-server"
ETC_DIR="/etc/nas-server"
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"     # .../server
DATA_ROOT="${NAS_DATA_ROOT:-/media/Donnees/NAS}"
WITH_LIBREOFFICE="ask"
ADMIN_PASS="${ADMIN_PASS:-}"
ADMIN_PASS_EXPLICIT="${ADMIN_PASS_EXPLICIT:-0}"
ESP_IP="${ESP_IP:-}"   # vide = automatique (mDNS nas-power.local, recommandé)

while [ $# -gt 0 ]; do
  case "$1" in
    --data-root) DATA_ROOT="$2"; shift 2 ;;
    --data-root=*) DATA_ROOT="${1#*=}"; shift ;;
    --admin-pass) ADMIN_PASS="$2"; ADMIN_PASS_EXPLICIT=1; shift 2 ;;
    --admin-pass=*) ADMIN_PASS="${1#*=}"; ADMIN_PASS_EXPLICIT=1; shift ;;
    --esp-ip) ESP_IP="$2"; shift 2 ;;
    --esp-ip=*) ESP_IP="${1#*=}"; shift ;;
    --with-libreoffice) WITH_LIBREOFFICE="yes"; shift ;;
    --no-libreoffice) WITH_LIBREOFFICE="no"; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "Option inconnue : $1" >&2; exit 1 ;;
  esac
done

step() { printf '\n\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mErreur :\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "à lancer en root : sudo bash $0 $*"
[ -d "$SRC_DIR/nas_server" ] || die "code source introuvable ($SRC_DIR/nas_server) — lancez le script depuis le dépôt cloné."

# ---------------------------------------------------------------- désinstall
if [ "${UNINSTALL:-0}" = "1" ]; then
  step "Désinstallation (les données de $DATA_ROOT sont conservées)"
  if [ -x /etc/init.d/nas-server ]; then
    /etc/init.d/nas-server stop || true
    update-rc.d -f nas-server remove || true
    rm -f /etc/init.d/nas-server
  fi
  systemctl disable --now nas-server 2>/dev/null || true
  rm -f /etc/systemd/system/nas-server.service
  rm -f /etc/sudoers.d/nas-poweroff
  rm -f /etc/avahi/services/nas-server.service
  rm -f /etc/cron.d/nas-watchdog
  echo "Service arrêté et supprimé."
  echo "Pour tout supprimer y compris les données : rm -rf '$APP_DIR' '$ETC_DIR' '$DATA_ROOT'"
  exit 0
fi

# ---------------------------------------------------------------- préambule
step "Vérifications"
ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
echo "  architecture : $ARCH"
case "$ARCH" in
  i386|i686|amd64) ;;
  *) warn "architecture inhabituelle ($ARCH) : le code fonctionne quand même, ffmpeg doit être présent." ;;
esac
if [ ! -d "$(dirname "$DATA_ROOT")" ]; then
  warn "le dossier parent $(dirname "$DATA_ROOT") n'existe pas encore."
  warn "si le disque /media/Donnees n'est pas monté, montez-le d'abord (ou relancez avec --data-root)."
fi

step "1/9 Paquets nécessaires (antiX / Debian, 32 bits OK)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-flask ffmpeg sudo curl \
  avahi-daemon avahi-utils libnss-mdns >/dev/null
echo "  python3, flask, ffmpeg, sudo, curl, avahi (mDNS) : OK"

if command -v yt-dlp >/dev/null 2>&1; then
  echo "  yt-dlp : $(yt-dlp --version 2>/dev/null || echo présent)"
else
  if apt-get install -y -qq yt-dlp >/dev/null 2>&1 && command -v yt-dlp >/dev/null 2>&1; then
    echo "  yt-dlp : OK (paquet Debian)"
  elif apt-get install -y -qq python3-pip >/dev/null 2>&1 \
      && python3 -m pip install --break-system-packages -q yt-dlp 2>/dev/null \
      && command -v yt-dlp >/dev/null 2>&1; then
    echo "  yt-dlp : OK (pip)"
  else
    warn "yt-dlp non installé : les téléchargements de liens seront désactivés."
    warn "installez-le plus tard : sudo apt install yt-dlp  (ou pip3 install yt-dlp)"
  fi
fi

if [ "$WITH_LIBREOFFICE" = "ask" ]; then
  printf "  Installer LibreOffice pour la conversion de documents (.doc/.odt/.xls -> PDF) ? [o/N] "
  read -r REP
  [ "${REP:-n}" = "o" ] && WITH_LIBREOFFICE="yes" || WITH_LIBREOFFICE="no"
fi
if [ "$WITH_LIBREOFFICE" = "yes" ]; then
  apt-get install -y -qq libreoffice-writer libreoffice-calc libreoffice-impress >/dev/null
  echo "  LibreOffice : OK (les .doc/.docx/.odt/.rtf/.xls/.ppt deviennent convertibles)"
else
  echo "  LibreOffice ignoré : l'option de conversion de documents sera masquée dans l'interface."
fi

step "2/9 Utilisateur de service « $NAS_USER »"
if ! id -u "$NAS_USER" >/dev/null 2>&1; then
  adduser --disabled-password --gecos "NAS Server" "$NAS_USER"
fi
echo "  OK"

step "3/9 Disque de données : $DATA_ROOT"
mkdir -p "$DATA_ROOT"
chown -R "$NAS_USER:$NAS_USER" "$DATA_ROOT"
echo "  OK (users/, trash/, thumbs/, tmp/, logs/ y seront créés au premier lancement)"

step "4/9 Code de l'application -> $APP_DIR"
mkdir -p "$APP_DIR" "$ETC_DIR"
rm -rf "$APP_DIR/nas_server"
cp -r "$SRC_DIR/nas_server" "$APP_DIR/"
rm -rf "$APP_DIR/nas_server/__pycache__"
chown -R root:root "$APP_DIR"
chmod -R a+rX "$APP_DIR"
# le serveur tourne depuis /opt : la clé USB / le dépôt peuvent être retirés
python3 -m compileall -q "$APP_DIR/nas_server" \
  || die "copie invalide dans $APP_DIR — vérifiez l'espace disque et relancez."
echo "  OK (copié depuis $SRC_DIR — le dépôt sur clé USB n'est plus nécessaire au fonctionnement)"

step "5/9 Configuration : $ETC_DIR/config.json"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
ESP_TOKEN=""
GEN="$(ADMIN_PASS="$ADMIN_PASS" ESP_IP="$ESP_IP" NAS_IP="${IP:-}" NAS_DATA_ROOT="$DATA_ROOT" python3 <<'PY'
import json, secrets, os
path = "/etc/nas-server/config.json"
fresh = not os.path.exists(path)
if fresh:
    cfg = {
        "host": "0.0.0.0",
        "port": 8000,
        "data_root": os.environ["NAS_DATA_ROOT"],
        "secret_key": secrets.token_hex(32),
        "esp32_token": secrets.token_hex(16),
        "bootstrap_admin": {
            "username": "admin",
            "password": os.environ["ADMIN_PASS"] or secrets.token_urlsafe(9),
        },
        "ffmpeg_path": "ffmpeg",
        "ffprobe_path": "ffprobe",
        "session_days": 30,
        "default_quota_gb": 10,
    }
else:
    with open(path) as f:
        cfg = json.load(f)
if os.environ["ADMIN_PASS"]:
    cfg.setdefault("bootstrap_admin", {"username": "admin"})["password"] = os.environ["ADMIN_PASS"]
nas_ip = os.environ["NAS_IP"]
port = cfg.get("port", 8000)
if nas_ip:
    cfg["public_url"] = "http://%s:%s" % (nas_ip, port)
with open(path, "w") as f:
    json.dump(cfg, f, indent=4)
print(cfg["bootstrap_admin"]["password"])
print(cfg.get("esp32_token", ""))
print("fresh" if fresh else "kept")
PY
)"
ADMIN_PASS="$(printf '%s\n' "$GEN" | sed -n 1p)"
ESP_TOKEN="$(printf '%s\n' "$GEN" | sed -n 2p)"
CFG_STATE="$(printf '%s\n' "$GEN" | sed -n 3p)"
[ "$CFG_STATE" = "fresh" ] && echo "  config générée (clé secrète + jeton ESP32 aléatoires)." \
                        || echo "  config existante conservée, URL publique mise à jour."
chmod 640 "$ETC_DIR/config.json"
chown root:"$NAS_USER" "$ETC_DIR/config.json"

step "6/9 Mot de passe du compte de service + sudoers"
PW_STATE="$(passwd -S "$NAS_USER" 2>/dev/null | awk '{print $2}')"
if [ "$PW_STATE" = "P" ]; then
  echo "  le compte Linux « $NAS_USER » possède déjà un mot de passe : INCHANGÉ."
else
  echo "nas:$ADMIN_PASS" | chpasswd || die "impossible de définir le mot de passe de $NAS_USER"
  echo "  le compte Linux « $NAS_USER » a reçu le MÊME mot de passe que l'admin :"
  echo "  quand sudo demande « Mot de passe de $NAS_USER » (terminal admin),"
  echo "  tapez le mot de passe admin de l'interface NAS."
  echo "  (il ne sera jamais écrasé par une réinstallation tant qu'il existe déjà.)"
fi
install -m 440 "$SRC_DIR/sudoers.d-nas-poweroff" /etc/sudoers.d/nas-poweroff
visudo -c >/dev/null && echo "  sudoers valide."

cat > "$APP_DIR/do-update.sh" <<'EOF'
#!/bin/bash
# ============================================================================
#  Mise à jour logicielle du NAS — appelé UNIQUEMENT via :
#      sudo -n /opt/nas-server/do-update.sh <dossier_extrait_du_zip>
#  (whitelist sudoers : le serveur ne peut rien lancer d'autre en root)
# ============================================================================
set -euo pipefail
STAGE="${1:-}"
case "$STAGE" in
  ""|"-") echo "usage: do-update.sh <dossier_extrait>" >&2; exit 2 ;;
esac
[ -d "$STAGE" ] || { echo "dossier introuvable : $STAGE" >&2; exit 2; }
APP_SRC="$STAGE/server"
[ -f "$APP_SRC/nas_server/app.py" ] || { echo "zip invalide : nas_server/app.py manquant" >&2; exit 3; }
[ -f "$APP_SRC/scripts/install_antix.sh" ] || { echo "zip invalide : scripts/install_antix.sh manquant" >&2; exit 3; }
python3 -m compileall -q "$APP_SRC/nas_server" >/dev/null \
  || { echo "zip invalide : code Python non compilable" >&2; exit 4; }
DATA_ROOT="$(python3 -c 'import json;print(json.load(open("/etc/nas-server/config.json"))["data_root"])')"
echo "[do-update] installation depuis $STAGE (LibreOffice inclus)"
# Mode mise a jour : on n'arrete PAS le serveur (le code de /opt est remplace,
# l'ancien processus continue de tourner) ; c'est le serveur qui lancera
# lui-meme un « sudo reboot » quand l'installation sera terminee.
export NAS_UPDATE_MODE=1
exec bash "$APP_SRC/scripts/install_antix.sh" --with-libreoffice --data-root "$DATA_ROOT"
EOF
chmod 755 "$APP_DIR/do-update.sh"
chown root:root "$APP_DIR/do-update.sh"

step "7/9 Démarrage automatique au boot"
install -m 755 "$SRC_DIR/init.d/nas-server" /etc/init.d/nas-server
update-rc.d nas-server defaults >/dev/null
# hook d'extinction MANUELLE (rc0.d/rc6.d, avant sendsigs et la coupure du
# réseau) : prévient l'ESP32 pour que la veille anti-crash ne rallume PAS le
# PC après un arrêt manuel (bouton, interface graphique, sudo poweroff/reboot)
install -m 755 "$SRC_DIR/scripts/manual-off.py" "$APP_DIR/manual-off.py"
install -m 755 "$SRC_DIR/init.d/nas-manual-off" /etc/init.d/nas-manual-off
update-rc.d -f nas-manual-off remove >/dev/null 2>&1 || true
update-rc.d nas-manual-off stop 19 0 6 . >/dev/null
ls -l /etc/rc0.d/ | grep -q nas-manual-off || ln -sf /etc/init.d/nas-manual-off /etc/rc0.d/S19nas-manual-off
ls -l /etc/rc6.d/ | grep -q nas-manual-off || ln -sf /etc/init.d/nas-manual-off /etc/rc6.d/S19nas-manual-off
# gardien anti-figeage : si le processus du serveur meurt (y compris après
# s'être tué lui-même en détectant qu'il ne répondait plus), le cron le
# relance une minute plus tard. N'intervient jamais après un arrêt volontaire.
install -m 644 "$SRC_DIR/scripts/nas-watchdog.cron" /etc/cron.d/nas-watchdog
if [ -d /run/systemd/system ]; then
  install -m 644 "$SRC_DIR/systemd/nas-server.service" /etc/systemd/system/
  systemctl daemon-reload 2>/dev/null || true
  echo "  (systemd détecté : unité installée aussi ; sysVinit reste la méthode principale sur antiX)"
fi
echo "  OK"

step "8/9 Premier lancement"
if [ "${NAS_UPDATE_MODE:-0}" = "1" ]; then
  echo "  mise à jour : le serveur n'est PAS arrêté ; l'ordinateur redémarrera"
  echo "  (sudo reboot) quand l'installation sera terminée."
else
  /etc/init.d/nas-server restart || /etc/init.d/nas-server start
  sleep 3
  if /etc/init.d/nas-server status >/dev/null 2>&1; then
    echo "  serveur démarré ✓"
  else
    warn "le serveur n'a pas répondu — regardez /var/log/nas-server.log"
  fi
fi

step "9/9 ESP32 : mot de passe unique + adresse + provisionnement"
PORT="$(python3 -c 'import json;print(json.load(open("/etc/nas-server/config.json"))["port"])' 2>/dev/null || echo 8000)"
mkdir -p /etc/avahi/services
cat > /etc/avahi/services/nas-server.service <<EOF
<?xml version="1.0" standalone='no'?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
  <name replace-wildcards="yes">NAS Server on %h</name>
  <service>
    <type>_nas-server._tcp</type>
    <port>$PORT</port>
  </service>
</service-group>
EOF
chmod 644 /etc/avahi/services/nas-server.service
systemctl restart avahi-daemon 2>/dev/null || service avahi-daemon restart 2>/dev/null || true
echo "  service mDNS « _nas-server._tcp » publié sur le port $PORT : l'ESP32 découvre l'adresse du NAS tout seul, sans jamais la connaître."
ESP_CFG="$(EXPLICIT="$ADMIN_PASS_EXPLICIT" FRESH="$CFG_STATE" ADMIN_PASS="$ADMIN_PASS" ESP_TOKEN="$ESP_TOKEN" ESP_IP="$ESP_IP" NAS_IP="${IP:-}" PORT="$PORT" python3 <<'PY'
import sys, os, json
sys.path.insert(0, "/opt/nas-server")
try:
    from nas_server import config, db
    from nas_server import settings as st
    config.load()
    db.init(os.path.join(config.get("data_root"), "nas.db"))
    ap = os.environ["ADMIN_PASS"]
    tok = os.environ["ESP_TOKEN"]
    esp_ip = os.environ["ESP_IP"]
    if tok and not st.get("esp32_token"):
        st.set("esp32_token", tok)
    if not st.get("esp32_url"):
        st.set("esp32_url", ("http://%s" % esp_ip) if esp_ip else "http://nas-power.local")
    fresh_pass = os.environ.get("EXPLICIT") == "1" or os.environ.get("FRESH") == "fresh"
    if ap and fresh_pass:
        st.set("esp32_admin_pass", ap)
        row = db.q1("SELECT id FROM users WHERE username=?", ((config.get("bootstrap_admin") or {}).get("username", "admin"),))
        if row:
            db.ex("UPDATE users SET pass_hash=? WHERE id=?", (db.hash_password(ap), row["id"]))
    print("OK")
except Exception as e:
    print("WARN:%s" % e)
PY
)"
case "$ESP_CFG" in
  OK) echo "  réglages ESP32 écrits (mot de passe admin unique, adresse $([ -n "$ESP_IP" ] && echo "$ESP_IP" || echo "nas-power.local (auto)"))." ;;
  *)  warn "réglages ESP32 non écrits ($ESP_CFG) — à faire dans l'interface admin." ;;
esac

echo
echo "============================================================================"
echo " Installation terminée — 4 étapes et c'est prêt"
echo
echo "  MOT DE PASSE ADMIN UNIQUE : admin / $ADMIN_PASS"
echo "  -> il sert à la fois pour l'interface NAS et pour l'arrêt forcé ESP32."
echo "  -> il sert AUSSI de mot de passe Linux du compte « nas » : quand le"
echo "     terminal admin demande « Mot de passe de nas », tapez celui-ci."
echo "     Notez-le : il ne sera plus affiché."
echo "     (déjà changé dans l'interface ? relancez avec --admin-pass pour réaligner)"
echo
echo "  ÉTAPE 1 — Adresse de l'ESP32 : http://nas-power.local (automatique,$([ -n "$ESP_IP" ] && echo " statique $ESP_IP" || echo " rien à connaître"))"
echo "           et l'adresse du NAS : http://${IP:-IP-DU-PC}:${PORT}/"
echo
echo "  ÉTAPE 2 — Flashez l'ESP32 (depuis un autre PC, dossier du dépôt) :"
echo "           cd nas-antix-esp32/esp32 && pio run -t upload"
echo
echo "  ÉTAPE 3 — Au premier démarrage, l'ESP32 ouvre un WiFi « NAS-Power »"
echo "           (mot de passe : config1234). Connectez-vous, ouvrez"
echo "           http://192.168.4.1 (ou http://nas-power.local), choisissez"
echo "           votre box dans la liste, mot de passe, Enregistrez."
echo "           L'ESP32 redémarre et rejoint votre box."
echo "           Rien d'autre à saisir : IP (automatique), URL, jeton et"
echo "           mot de passe sont échangés tout seuls avec le PC."
echo ""
echo "  ÉTAPE 4 — Vérification : interface admin → bouton « Synchroniser"
echo "           l'ESP32 », ou attendez 1 min : le serveur le fait seul"
echo "           au démarrage et retente chaque minute tant que besoin."
echo
echo "  Commandes utiles :"
echo "    sudo /etc/init.d/nas-server {start|stop|restart|status}"
echo "    tail -f /var/log/nas-server.log"
echo "    curl http://localhost:${PORT}/esp32/status"
echo
echo "  Données : $DATA_ROOT   Config : $ETC_DIR/config.json"
echo "============================================================================"
