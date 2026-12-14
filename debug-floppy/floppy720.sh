#!/bin/bash
# ============================================================================
#  floppy720.sh — formater et utiliser les disquettes 720 Ko (MF2-DD)
#  sur la tour antiX 32 bits.
#
#  IMPORTANT : les disquettes de la boîte « Verbatim MF2-DD » font 720 Ko
#  (double densité). Le BIOS déclare le lecteur en 1.44 Mo ; sans forcer la
#  géométrie, le noyau sonde en 1.44, n'y arrive pas sur du média DD et rend
#  la main (« not a valid block device »). Ce script force donc 720 Ko en
#  permanent (setfdprm -p) et stabilise le signal « disquette changée »
#  (floppycontrol --broken_dcl) avant chaque opération.
#
#  Usage (en root, avec bash — relance auto sous bash sinon) :
#      sudo bash floppy720.sh new       disquette neuve : formatage + FAT
#      sudo bash floppy720.sh format    re-formatage bas niveau (efface tout)
#      sudo bash floppy720.sh mount     monter sur /media/floppy-debug
#      sudo bash floppy720.sh umount    démonter avant le bouton d'éjection
#      sudo bash floppy720.sh status    état du lecteur / de la disquette
#
#  Toutes les commandes refont la préparation : l'ordre n'a pas d'importance.
# ============================================================================
if [ -z "${BASH_VERSION:-}" ]; then
  echo "[i] lancé avec sh/dash : relance sous bash…"
  exec bash "$0" "$@"
fi
set -uo pipefail

step() { printf '\n\033[1;36m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ok]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mErreur :\033[0m %s\n' "$*" >&2; exit 1; }

DEV="/dev/fd0"
MP="/media/floppy-debug"

if [ "$(id -u)" -ne 0 ]; then
  if command -v sudo >/dev/null 2>&1; then
    exec sudo bash "$0" "$@"
  else
    die "à lancer en root : su -c 'bash $0 $*'"
  fi
fi

usage() {
  cat <<'USAGE'
Usage : sudo bash floppy720.sh <commande>

  new       disquette neuve : formatage bas niveau 720 Ko + système de fichiers FAT
  format    re-formatage bas niveau 720 Ko (efface tout)
  mount     monter la disquette sur /media/floppy-debug
  umount    démonter proprement (avant le bouton d'éjection)
  status    état du lecteur et de la disquette
USAGE
  exit 0
}

[ $# -ge 1 ] || usage
ACTION="$1"; shift

prep() {
  step "Préparation : géométrie 720 Ko forcée + signal « disquette changée » stabilisé"
  command -v setfdprm >/dev/null 2>&1 || die "fdutils absent : apt install fdutils"
  setfdprm -p "$DEV" 720/720 || die "setfdprm a échoué"
  floppycontrol --broken_dcl || die "floppycontrol a échoué"
  [ -e "$DEV" ] || die "$DEV absent — lancez d'abord debug_floppy.sh"
  local SZ
  SZ="$(lsblk -b -n -o SIZE "$DEV" 2>/dev/null | tr -d ' ')"
  [ "$SZ" = "737280" ] && ok "720 Ko bien reconnus (737280 octets)" \
                          || warn "taille vue par le noyau : ${SZ:-?} octets (737280 attendu)"
}

do_format() {
  mountpoint -q "$MP" 2>/dev/null && die "disquette montée sur $MP : démontez d'abord (floppy720.sh umount)"
  prep
  step "Formatage bas niveau 720 Ko : 160 pistes (~2-3 minutes)"
  command -v python3 >/dev/null 2>&1 || die "python3 absent : apt install python3"
  python3 - <<'PYEOF' || die "des pistes n'ont pas été formatées — relancez, ou lancez verdict_floppy.py pour le diagnostic"
import fcntl,struct,os,sys
_IO=lambda t,n:(t<<8)|n
_IOW=lambda t,n,s:(1<<30)|(s<<16)|(t<<8)|n
fd=os.open('/dev/fd0',os.O_WRONLY|os.O_NDELAY)
fcntl.ioctl(fd,_IO(2,0x47))
ok=fail=0
for h in (0,1):
    for t in range(80):
        try:
            fcntl.ioctl(fd,_IOW(2,0x48,12),struct.pack('3I',0,h,t));ok+=1
        except OSError as e:
            fail+=1;print(f'ECHEC tete {h} piste {t:2d} : errno {e.errno}',flush=True)
try:fcntl.ioctl(fd,_IO(2,0x49))
except OSError:pass
print(f'=== {ok} pistes formatees, {fail} en echec ===')
sys.exit(0 if fail==0 and ok==160 else 1)
PYEOF
  ok "formatage bas niveau terminé (160/160 pistes)"
}

do_fs() {
  step "Création du système de fichiers FAT 720 Ko"
  if command -v mkfs.vfat >/dev/null 2>&1; then
    mkfs.vfat "$DEV" || die "mkfs.vfat a échoué"
  elif command -v mkfs.fat >/dev/null 2>&1; then
    mkfs.fat "$DEV" || die "mkfs.fat a échoué"
  else
    die "mkfs.vfat introuvable : apt install dosfstools"
  fi
  ok "système de fichiers créé — passez à : floppy720.sh mount"
}

do_mount() {
  prep
  mkdir -p "$MP" 2>/dev/null || die "impossible de créer $MP"
  if mountpoint -q "$MP"; then
    warn "déjà montée sur $MP"
    exit 0
  fi
  mount "$DEV" "$MP" || die "montage échoué — la disquette est-elle formatée (floppy720.sh new) ?"
  ok "montée sur $MP :"
  ls -la "$MP"
  echo
  echo "Pour l'éjecter : sudo bash $0 umount (puis bouton d'éjection)"
}

do_umount() {
  if mountpoint -q "$MP" 2>/dev/null; then
    umount "$MP" || die "démontage échoué (un fichier est encore ouvert ?)"
    sync
    sleep 2
    ok "démontée — attendez que le voyant s'éteigne avant le bouton d'éjection"
  else
    warn "rien de monté sur $MP"
  fi
}

do_status() {
  prep
  echo "--- taille vue par le noyau ---"
  lsblk -b "$DEV" 2>/dev/null
  echo "--- montage ---"
  mount | grep -i floppy || echo "(non montée)"
  if [ -e /sys/class/block/fd0/size ]; then
    echo "--- secteurs déclarés : $(cat /sys/class/block/fd0/size) (1600 = 720 Ko / 2880 = 1.44 Mo) ---"
  fi
}

case "$ACTION" in
  new)    do_format; do_fs ;;
  format) do_format ;;
  mount)  do_mount ;;
  umount) do_umount ;;
  status) do_status ;;
  -h|--help|help) usage ;;
  *) warn "commande inconnue : $ACTION"; usage ;;
esac
