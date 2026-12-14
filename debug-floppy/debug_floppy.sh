#!/bin/bash
# ============================================================================
#  debug_floppy.sh — diagnostic du lecteur de disquettes (tour antiX 32 bits)
#
#  À lancer EN ROOT sur la tour (avec bash, pas sh) :
#      sudo bash debug_floppy.sh
#  (lancé avec « sh », le script se relance tout seul sous bash)
#
#  Le script est en LECTURE SEULE sur la disquette : il ne formate rien,
#  n'écrit rien dessus et ne touche pas au NAS (pas d'extinction, pas de
#  redémarrage). Il teste le module noyau, les nœuds /dev/fd*, lit la
#  disquette en brut, tente des montages en lecture seule avec plusieurs
#  systèmes de fichiers, et tente aussi mtools / fdutils s'ils sont installés.
#
#  TOUT ce qui s'affiche est enregistré dans un fichier-rapport dans le
#  home de root, par exemple :
#      /root/floppy-debug-report-20260213-154500.txt
#  Le chemin exact est rappelé à la fin : envoyez ce fichier ici tel quel.
# ============================================================================
# antiX : « sh » pointe vers dash, qui refuse « set -o pipefail » →
# on se relance sous bash AVANT toute autre instruction
if [ -z "${BASH_VERSION:-}" ]; then
  echo "[i] lancé avec sh/dash : relance sous bash…"
  exec bash "$0" "$@"
fi
set -uo pipefail

step() { printf '\n\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ok]\033[0m %s\n' "$*"; }
note() { printf '[i] %s\n' "$*"; }

REPORT="${REPORT:-$HOME/floppy-debug-report-$(date +%Y%m%d-%H%M%S).txt}"

# --- rapatriement des droits root -------------------------------------------
if [ "$(id -u)" -ne 0 ]; then
  if command -v sudo >/dev/null 2>&1; then
    exec sudo REPORT="$REPORT" -p 'Mot de passe pour le diagnostic disquette : ' bash "$0" "$@"
  else
    warn "pas root et pas de sudo : beaucoup de tests vont échouer."
    warn "relancez plutôt avec : su -c 'bash $0'"
  fi
fi

mkdir -p "$(dirname "$REPORT")" 2>/dev/null
exec > >(tee "$REPORT") 2>&1

ERR_ALL=""        # toutes les erreurs capturées, pour l'analyse finale
DMESG_AVANT=""
TMPDIR_FLOPPY="$(mktemp -d /tmp/floppy-debug.XXXXXX)"
MP=""             # point de montage temporaire créé
trap 'rm -rf "$TMPDIR_FLOPPY"; [ -n "$MP" ] && mountpoint -q "$MP" 2>/dev/null && umount "$MP" 2>/dev/null' EXIT

echo "==================================================================="
echo " Diagnostic lecteur de disquettes — $(date '+%d/%m/%Y %H:%M:%S')"
echo " Rapport complet : $REPORT"
echo "==================================================================="

# ----------------------------------------------------------------------------
step "1/8 · Système"
echo "--- uname ---"
uname -a
echo "--- distribution ---"
cat /etc/antix-version 2>/dev/null || cat /etc/os-release 2>/dev/null || echo "(inconnue)"
echo "--- processeur / architecture ---"
uname -m
echo "--- contrôleur de disquette vu par le noyau (avant tout test) ---"
DMESG_AVANT="$(dmesg 2>/dev/null | grep -iE 'floppy|\bfd[0-9]\b|end_request|blk_update|I/O error' || true)"
if [ -n "$DMESG_AVANT" ]; then
  echo "$DMESG_AVANT"
else
  note "aucune ligne dmesg liée au floppy AVANT les tests"
fi

# ----------------------------------------------------------------------------
step "2/8 · Module noyau « floppy »"
if lsmod | grep -q '^floppy '; then
  ok "module floppy chargé"
else
  warn "module floppy NON chargé — tentative de chargement…"
  if modprobe -v floppy 2>&1; then
    ok "modprobe floppy : réussi"
  else
    warn "modprobe floppy : ÉCHEC (voir ci-dessus) — noyau sans support floppy ?"
  fi
  ERR_ALL="$ERR_ALL
modprobe floppy"
fi
sleep 1
echo "--- lsmod ---"
lsmod | grep -i floppy || note "module floppy absent de lsmod"
echo "--- /proc/devices (major 2 = floppy) ---"
grep -w 'fd' /proc/devices || warn "pas de gestionnaire « fd » dans /proc/devices"
echo "--- paramètres du module ---"
ls /sys/module/floppy/parameters 2>/dev/null && cat /sys/module/floppy/parameters/* 2>/dev/null || note "pas de /sys/module/floppy (module absent ?)"
echo "--- /sys/block ---"
ls /sys/block 2>/dev/null

# ----------------------------------------------------------------------------
step "3/8 · Nœuds de périphérique /dev/fd*"
echo "--- /dev/fd[0-3] ---"
ls -l /dev/fd[0-3] 2>/dev/null || warn "aucun /dev/fd[0-3] existant"
if [ ! -e /dev/fd0 ]; then
  note "/dev/fd0 absent : attente d'udev puis nouvelle vérification…"
  if command -v udevadm >/dev/null 2>&1; then udevadm settle 2>/dev/null; fi
  sleep 2
  ls -l /dev/fd[0-3] 2>/dev/null
fi
if [ ! -e /dev/fd0 ] && grep -q ' 2 fd' /proc/devices 2>/dev/null; then
  note "création manuelle de /dev/fd0 (major 2, minor 0)…"
  mknod /dev/fd0 b 2 0 2>&1 && chmod 660 /dev/fd0 2>/dev/null
  ls -l /dev/fd0
  ERR_ALL="$ERR_ALL
/dev/fd0 recréé à la main"
fi
if command -v udevadm >/dev/null 2>&1 && [ -e /dev/fd0 ]; then
  echo "--- udevadm info /dev/fd0 ---"
  udevadm info --query=all --name=/dev/fd0 2>&1 || true
fi
for f in /sys/class/block/fd0/*; do
  [ -e "$f" ] || continue
  case "$(basename "$f")" in
    size|dev|ro) printf '%s = %s\n' "$(basename "$f")" "$(cat "$f" 2>/dev/null)" ;;
  esac
done

# ----------------------------------------------------------------------------
step "4/8 · Contrôleur : interruptions et ports d'E/S"
echo "--- /proc/interrupts (floppy = IRQ 6) ---"
grep -i -E 'floppy|xt-pic|^ *6:' /proc/interrupts || warn "aucune ligne IRQ 6/floppy dans /proc/interrupts"
echo "--- /proc/ioports (floppy = 0x03f0-0x03f7) ---"
grep -i -E 'floppy|03f[0-7]' /proc/ioports || warn "pas de ports 0x03f0-0x03f7 dans /proc/ioports (contrôleur invisible !)"
echo "--- /sys/block/fd* ---"
ls -ld /sys/block/fd* 2>/dev/null || warn "aucun /sys/block/fd* : le noyau ne voit AUCUN lecteur"

# ----------------------------------------------------------------------------
step "5/8 · Lecture brute de la disquette (aucune écriture)"
TESTED_ANY=0
for DEV in /dev/fd0 /dev/fd1 /dev/fd2 /dev/fd3; do
  [ -e "$DEV" ] || continue
  TESTED_ANY=1
  note "--- test de $DEV ---"
  echo "· premier secteur (512 octets) :"
  if timeout 60 dd "if=$DEV" of="$TMPDIR_FLOPPY/secteur0.bin" bs=512 count=1 2>"$TMPDIR_FLOPPY/dd1.err"; then
    ok "$DEV : lecture du premier secteur réussie"
    echo "  64 premiers octets de la disquette :"
    od -A x -t x1z "$TMPDIR_FLOPPY/secteur0.bin" | head -5 | sed 's/^/    /'
    if command -v file >/dev/null 2>&1; then
      echo "  file -s : $(file -s "$TMPDIR_FLOPPY/secteur0.bin" 2>&1)"
    fi
    echo "· 36 secteurs suivants (2 pistes) :"
    if timeout 120 dd "if=$DEV" of=/dev/null bs=512 count=36 skip=1 2>&1; then
      ok "$DEV : lecture de 2 pistes réussie"
    else
      warn "$DEV : échec au-delà du premier secteur (disquette abîmée ?)"
      ERR_ALL="$ERR_ALL
$DEV lecture pistes"
    fi
  else
    warn "$DEV : ÉCHEC de lecture brute :"
    cat "$TMPDIR_FLOPPY/dd1.err" | sed 's/^/    /'
    ERR_ALL="$ERR_ALL
$(cat "$TMPDIR_FLOPPY/dd1.err")"
  fi
done
[ "$TESTED_ANY" -eq 1 ] || warn "aucun nœud /dev/fd[0-3] à tester — voir sections 2/3/4 ci-dessus"

# ----------------------------------------------------------------------------
step "6/8 · fdutils (setfdprm / floppycontrol), si installés"
if command -v setfdprm >/dev/null 2>&1 && [ -e /dev/fd0 ]; then
  echo "--- floppycontrol /dev/fd0 (réglages actuels) ---"
  floppycontrol /dev/fd0 2>&1 | head -20 || true
  echo "--- setfdprm -p /dev/fd0 ---"
  setfdprm -p /dev/fd0 2>&1 || true
  note "réessai de lecture en forçant la géométrie 1440 Ko…"
  if timeout 60 dd if=/dev/fd0 of=/dev/null bs=512 count=1 2>&1; then
    ok "lecture OK en géométrie 1440"
  else
    note "réessai en forçant la géométrie 720 Ko (disquette DD dans lecteur HD)…"
    setfdprm /dev/fd0 720/720 2>&1 || true
    if timeout 60 dd if=/dev/fd0 of=/dev/null bs=512 count=1 2>&1; then
      ok "lecture OK en géométrie 720 — la disquette est une 720 Ko (DD) !"
      ERR_ALL="$ERR_ALL
disquette 720 Ko"
    else
      note "échec aussi en 720 Ko"
    fi
    setfdprm -c /dev/fd0 2>/dev/null || true
  fi
else
  note "fdutils non installé — test ignoré (apt install fdutils pour aller plus loin)"
fi

# ----------------------------------------------------------------------------
step "7/8 · Tentatives de montage (lecture seule) — c'est ici que dmesg parle"
if [ -e /dev/fd0 ]; then
  for M in /media/floppy-debug /mnt/floppy-debug; do
    if mkdir -p "$M" 2>/dev/null; then MP="$M"; break; fi
  done
  if [ -z "$MP" ]; then
    warn "impossible de créer un point de montage temporaire"
  else
    note "point de montage : $MP"
    for FS in auto vfat msdos ext2 minix; do
      echo "· mount -o ro -t $FS /dev/fd0 $MP :"
      if timeout 60 mount -o ro -t "$FS" /dev/fd0 "$MP" 2>"$TMPDIR_FLOPPY/m.err"; then
        ok "montage réussi en $FS !"
        mount | grep fd0
        echo "--- contenu ---"
        ls -la "$MP" 2>&1 | head -40
        df -T "$MP" 2>/dev/null
        umount "$MP" 2>/dev/null
        ERR_ALL="$ERR_ALL
montage $FS réussi"
        break
      else
        warn "échec en $FS :"
        cat "$TMPDIR_FLOPPY/m.err" | sed 's/^/    /'
        ERR_ALL="$ERR_ALL
$(cat "$TMPDIR_FLOPPY/m.err")"
        mountpoint -q "$MP" 2>/dev/null && umount "$MP" 2>/dev/null
      fi
    done
    echo "· montage via /etc/fstab (mount /dev/fd0), si une entrée existe :"
    grep -i floppy /etc/fstab 2>/dev/null || note "aucune ligne floppy dans /etc/fstab"
  fi
else
  warn "/dev/fd0 n'existe pas : montage impossible, voir sections 2 à 4"
fi

# ----------------------------------------------------------------------------
step "8/8 · mtools (lecture SANS montage), si installés"
if command -v mdir >/dev/null 2>&1; then
  if timeout 60 mdir -i /dev/fd0 :: 2>&1; then
    ok "mdir a lu la disquette sans montage"
  else
    warn "mdir : échec"
    ERR_ALL="$ERR_ALL
mdir échec"
  fi
else
  note "mtools non installé — test ignoré (apt install mtools)"
fi

# ----------------------------------------------------------------------------
step "dmesg APRÈS les tests — les erreurs demandées par mount"
echo "$DMESG_AVANT" > "$TMPDIR_FLOPPY/avant.txt"
DMESG_APRES="$(dmesg 2>/dev/null | grep -iE 'floppy|\bfd[0-9]\b|end_request|blk_update|I/O error' || true)"
echo "$DMESG_APRES"
echo "--- nouvelles lignes apparues pendant le diagnostic ---"
if [ -n "$DMESG_APRES" ]; then
  comm -13 <(sort -u "$TMPDIR_FLOPPY/avant.txt") <(echo "$DMESG_APRES" | sort -u) || true
fi

# ----------------------------------------------------------------------------
step "Analyse automatique — pistes selon les erreurs relevées"
FOUND=0
advice() { FOUND=$((FOUND+1)); printf '\033[1;35m[piste %s]\033[0m %s\n' "$1" "$2"; }
ALL="$ERR_ALL
$DMESG_APRES"

if echo "$ALL" | grep -qiE "could not read boot sector|can't read superblock|unable to read superblock|read_super_block"; then
  advice 7 "les commandes passent et les lectures sont bien tentées, mais aucun secteur ne se décode : si la disquette est NEUVE, elle n'est très probablement pas formatée — une disquette non formatée donne exactement ces erreurs, et aucun montage n'est possible dessus. Formatez-la : « superformat /dev/fd0 » (fdutils, ~1 min 30) ou sur une autre machine, puis réessayez le montage. Si une disquette déjà formatée donne les mêmes erreurs : têtes sales (disquette de nettoyage) ou disquette HS."
fi

if echo "$ALL" | grep -qi "no floppy controllers\|pas de contrôleur"; then
  advice 1 "le noyau ne trouve pas de contrôleur : vérifiez dans le BIOS (F2/Suppr au démarrage) que « Onboard/Floppy Disk Controller » est sur Enabled et le lecteur sur 1.44M/3.5\" ; côté matériel, vérifiez la nappe (le fil rouge côté alimentation) et les deux prises."
fi
if echo "$ALL" | grep -qiE "drive not ready|no disk|absent or changed|door open|insert disk"; then
  advice 2 "le lecteur ne détecte pas de disquette : disquette mal enfoncée, verrou/porte du lecteur, disquette morte, capteur de porte encrassé, ou lecteur HS. Réessayez avec une autre disquette, ouvrez/fermez la porte une fois, et vérifiez que le voyant s'allume brièvement au test."
fi
if echo "$ALL" | grep -qiE "error 10|Aucun périphérique ou adresse|not a valid block device"; then
  advice 2 "le lecteur déclare « pas de disquette » (open renvoie ENXIO) alors que le contrôleur et le lecteur sont bien détectés : signal media-change bloqué ou lecteur muet. Dans l'ordre : (1) réessayez avec une autre disquette connue en bon état, bien enfoncée, porte bien fermée ; (2) observez le voyant du lecteur pendant un essai de montage — allumé en FIXE = nappe à l'envers ou prise sur le mauvais connecteur (le connecteur après le pli de la nappe = lecteur B:), retournez ou décalez la prise ; voyant qui clignote = le lecteur reçoit les commandes mais ne lit pas ; voyant jamais allumé = nappe/alimentation/lecteur HS ; (3) têtes sales → disquette de nettoyage ; (4) apt install fdutils puis relancez ce script pour floppycontrol."
fi
if echo "$ALL" | grep -qiE "probe failed|disk removed during i/o"; then
  advice 6 "le lecteur reçoit les commandes mais ne termine JAMAIS un déplacement de tête (« probe failed » répétés) ou prétend que la disquette disparaît (« disk removed during i/o ») alors qu'elle est dedans : moteur grippé ou non alimenté, nappe mal enfoncée (broche tordue), ou lecteur HS. Dans l'ordre : (1) vérifiez le connecteur d'alimentation 4 broches du lecteur, bien enfoncé ; (2) écoutez pendant un essai de montage — le moteur doit ronronner et la tête bouger ; silence total = alimentation/moteur/lecteur HS ; (3) réenfoncez la nappe des deux côtés, inspectez les broches tordues, essayez l'autre connecteur de la nappe (en gardant l'orientation qui fait clignoter le voyant) ; (4) lecteur très ancien jamais utilisé : le mécanisme peut être grippé — lecteur démonté, faire bouger doucement la tête le long de la barre de guidage ; (5) si le moteur tourne mais échec quand même : lecteur HS, remplacer (ou lecteur floppy USB sur cette antiX)."
fi
if echo "$ALL" | grep -qiE "I/O error|media error|end_request|blk_update"; then
  advice 3 "erreurs d'E/S en lecture : têtes sales (nettoyage avec disquette de nettoyage), disquette abîmée ou démagnétisée, ou mauvais format (720 Ko lue comme 1.44 Mo). Essayez une autre disquette fraîchement formatée sur une autre machine."
fi
if echo "$ALL" | grep -qiE "wrong cylinder|geometry|unknown partition table|invalid media|track 0"; then
  advice 4 "problème de géométrie : disquette 720 Ko (DD) dans un lecteur configuré 1.44 Mo, ou type de lecteur mal réglé dans le BIOS. La section 6 (setfdprm 720) a peut-être déjà réussi — regardez plus haut."
fi
if echo "$ALL" | grep -qi "montage.*réussi"; then
  advice 5 "un montage a réussi pendant le test : la disquette et le lecteur fonctionnent, le problème vient de la commande/du point de montage utilisé d'habitude."
fi
if [ "$FOUND" -eq 0 ]; then
  if [ -z "$DMESG_APRES" ]; then
    advice 9 "aucune erreur dmesg du tout : le module floppy n'est pas chargé ou le contrôleur est désactivé dans le BIOS. Regardez les sections 2, 3 et 4 du rapport ci-dessus."
  else
    advice 9 "des erreurs sont présentes mais non reconnues par l'analyse automatique : envoyez ce rapport tel quel à Mistral."
  fi
fi

echo
echo "==================================================================="
echo " FIN — rapport complet enregistré dans :"
echo "   $REPORT"
echo " Envoyez ce fichier tel quel dans la conversation Mistral."
echo "==================================================================="
