#!/bin/bash
# ============================================================================
#  Installateur du NAS "à la demande" — tour antiX 32 bits
#
#  À lancer EN ROOT sur la tour :
#      sudo bash install_antix.sh
#
#  Options :
#      --data-root CHEMIN     racine des données (défaut : /media/Donnees/NAS)
#      --with-libreoffice     installe aussi LibreOffice (documents -> PDF)
#      --no-libreoffice       ne même pas demander
#      --uninstall            désinstalle le service (les données sont gardées)
#
#  Le script est idempotent : on peut le relancer sans perdre la config
#  existante (/etc/nas-server/config.json) ni les données.
# ============================================================================
set -euo pipefail

NAS_USER="nas"
APP_DIR="/opt/nas-server"
ETC_DIR="/etc/nas-server"
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"     # .../server
DATA_ROOT="${NAS_DATA_ROOT:-/media/Donnees/NAS}"
WITH_LIBREOFFICE="ask"

while [ $# -gt 0 ]; do
  case "$1" in
    --data-root) DATA_ROOT="$2"; shift 2 ;;
    --data-root=*) DATA_ROOT="${1#*=}"; shift ;;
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

step "1/8 Paquets nécessaires (antiX / Debian, 32 bits OK)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-flask ffmpeg sudo curl >/dev/null
echo "  python3, flask, ffmpeg, sudo, curl : OK"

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

step "2/8 Utilisateur de service « $NAS_USER »"
if ! id -u "$NAS_USER" >/dev/null 2>&1; then
  adduser --disabled-password --gecos "NAS Server" "$NAS_USER"
fi
echo "  OK"

step "3/8 Disque de données : $DATA_ROOT"
mkdir -p "$DATA_ROOT"
chown -R "$NAS_USER:$NAS_USER" "$DATA_ROOT"
echo "  OK (users/, trash/, thumbs/, tmp/, logs/ y seront créés au premier lancement)"

step "4/8 Code de l'application -> $APP_DIR"
mkdir -p "$APP_DIR" "$ETC_DIR"
rm -rf "$APP_DIR/nas_server"
cp -r "$SRC_DIR/nas_server" "$APP_DIR/"
rm -rf "$APP_DIR/nas_server/__pycache__"
chown -R root:root "$APP_DIR"
chmod -R a+rX "$APP_DIR"
echo "  OK"

step "5/8 Configuration : $ETC_DIR/config.json"
ADMIN_PASS=""
ESP_TOKEN=""
if [ -f "$ETC_DIR/config.json" ]; then
  echo "  config existante conservée."
else
  GEN="$(NAS_DATA_ROOT="$DATA_ROOT" python3 <<'PY'
import json, secrets, os
cfg = {
    "host": "0.0.0.0",
    "port": 8000,
    "data_root": os.environ["NAS_DATA_ROOT"],
    "secret_key": secrets.token_hex(32),
    "esp32_token": secrets.token_hex(16),
    "bootstrap_admin": {"username": "admin", "password": secrets.token_urlsafe(9)},
    "ffmpeg_path": "ffmpeg",
    "ffprobe_path": "ffprobe",
    "session_days": 30,
    "default_quota_gb": 10,
}
with open("/etc/nas-server/config.json", "w") as f:
    json.dump(cfg, f, indent=4)
print(cfg["bootstrap_admin"]["password"])
print(cfg["esp32_token"])
PY
)"
  ADMIN_PASS="$(printf '%s\n' "$GEN" | sed -n 1p)"
  ESP_TOKEN="$(printf '%s\n' "$GEN" | sed -n 2p)"
  chmod 640 "$ETC_DIR/config.json"
  chown root:"$NAS_USER" "$ETC_DIR/config.json"
  echo "  config générée (clé secrète + jeton ESP32 aléatoires)."
fi

step "6/8 Droit d'extinction sans mot de passe (sudoers)"
install -m 440 "$SRC_DIR/sudoers.d-nas-poweroff" /etc/sudoers.d/nas-poweroff
visudo -c >/dev/null && echo "  sudoers valide."

step "7/8 Démarrage automatique au boot"
install -m 755 "$SRC_DIR/init.d/nas-server" /etc/init.d/nas-server
update-rc.d nas-server defaults >/dev/null
if [ -d /run/systemd/system ]; then
  install -m 644 "$SRC_DIR/systemd/nas-server.service" /etc/systemd/system/
  systemctl daemon-reload 2>/dev/null || true
  echo "  (systemd détecté : unité installée aussi ; sysVinit reste la méthode principale sur antiX)"
fi
echo "  OK"

step "8/8 Premier lancement"
/etc/init.d/nas-server restart || /etc/init.d/nas-server start
sleep 3
if /etc/init.d/nas-server status >/dev/null 2>&1; then
  echo "  serveur démarré ✓"
else
  warn "le serveur n'a pas répondu — regardez /var/log/nas-server.log"
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
PORT="$(python3 -c 'import json;print(json.load(open("/etc/nas-server/config.json"))["port"])' 2>/dev/null || echo 8000)"

echo
echo "============================================================================"
echo " Installation terminée"
echo
echo "  Interface NAS   : http://${IP:-IP-DU-PC}:${PORT}/"
[ -n "$ADMIN_PASS" ] && echo "  Compte admin    : admin / $ADMIN_PASS   <-- notez-le, il n'est plus affiché"
[ -n "$ESP_TOKEN" ] && echo "  Jeton ESP32     : $ESP_TOKEN"
echo
echo "  À faire sur l'ESP32 (portail « NAS-Power » ou esp32/include/config.h) :"
echo "    - URL du NAS    : http://${IP:-IP-DU-PC}:${PORT}"
[ -n "$ESP_TOKEN" ] && echo "    - Jeton partagé : $ESP_TOKEN (identique côté serveur)"
echo
echo "  Commandes utiles :"
echo "    sudo /etc/init.d/nas-server {start|stop|restart|status}"
echo "    tail -f /var/log/nas-server.log"
echo "    curl http://localhost:${PORT}/esp32/status"
echo
echo "  Données : $DATA_ROOT   Config : $ETC_DIR/config.json"
echo "  Changez le mot de passe admin depuis l'interface à la première connexion."
echo "============================================================================"
