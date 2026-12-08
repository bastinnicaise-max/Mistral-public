#!/bin/bash
# ============================================================
#  Installation du serveur NAS sur antiX (32 bits)
#  À lancer EN ROOT sur la tour :  sudo bash install_antix.sh
# ============================================================
set -e

NAS_USER="nas"
APP_DIR="/opt/nas-server"
ETC_DIR="/etc/nas-server"
DATA_ROOT="${NAS_DATA_ROOT:-/media/Donnees/NAS}"

echo "=== 1. Paquets nécessaires (antiX/Debian, 32 bits OK) ==="
apt-get update
apt-get install -y python3 python3-flask ffmpeg sudo cron
# Optionnel — documents Office -> PDF (l'interface masque l'option si absent) :
# apt-get install -y libreoffice-writer libreoffice-calc libreoffice-impress

echo "=== 2. Utilisateur de service '$NAS_USER' ==="
id -u "$NAS_USER" &>/dev/null || adduser --disabled-password --gecos "NAS Server" "$NAS_USER"

echo "=== 3. Droits d'extinction sans mot de passe ==="
install -m 440 "$(dirname "$0")/../sudoers.d-nas-poweroff" /etc/sudoers.d/nas-poweroff
visudo -c

echo "=== 4. Arborescence sur le disque de données ==="
mkdir -p "$DATA_ROOT" "$APP_DIR" "$ETC_DIR"
chown -R "$NAS_USER:$NAS_USER" "$DATA_ROOT"

echo "=== 5. Code de l'application ==="
cp -r "$(dirname "$0")"/../nas_server "$APP_DIR/"
chown -R "$NAS_USER:$NAS_USER" "$APP_DIR"

if [ ! -f "$ETC_DIR/config.json" ]; then
  cp "$(dirname "$0")/../config.example.json" "$ETC_DIR/config.json"
  echo ">>> ÉDITEZ $ETC_DIR/config.json (mot de passe admin, jeton ESP32) avant le premier lancement réel."
fi

echo "=== 6. Démarrage automatique ==="
install -m 755 "$(dirname "$0")/../init.d/nas-server" /etc/init.d/nas-server
update-rc.d nas-server defaults
# antiX utilise sysVinit : le script init.d suffit. Unité systemd fournie au cas où :
cp "$(dirname "$0")/../systemd/nas-server.service" /etc/systemd/system/ 2>/dev/null || true

echo ""
echo "============================================================"
echo " Installation terminée."
echo " 1) Éditez :  $ETC_DIR/config.json"
echo " 2) Testez :  sudo /etc/init.d/nas-server start"
echo "              curl http://localhost:8000/esp32/status"
echo " 3) L'interface :  http://IP-DU-PC:8000/"
echo " Données : $DATA_ROOT  (users/, trash/, thumbs/, tmp/, logs/)"
echo "============================================================"
