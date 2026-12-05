#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Daemon de la tour (antiX) pour la telecommande micro:bit.

Parle en USB au micro:bit "TOUR" (115200 bauds), qui le relie par radio
au micro:bit "TELECOMMANDE" branche au PC.

Protocole (lignes terminees par \n) :
  micro:bit -> daemon : "@BOOT?" (sonde de demarrage) ou commandes du PC
  daemon  -> micro:bit : "@ALIVE", "@TIME|AAAA-MM-JJ|HH:MM:SS", "@BYE",
                         "@STATS|cpu|ram|t1|t2|uptime" (affichage LCD)
  commandes du PC (relayed par le micro:bit) :
    PING                      -> OK|PONG
    INFO                      -> OK|INFO|hostname|cwd
    LIST|chemin               -> DAT|nom|f|size  ... puis OK|LIST|nb
    READ|chemin|offset|taille -> OK|READ|<base64>   (base64 vide = fin)
    WRITE|chemin|offset|b64   -> OK|WRITE
    DELETE|chemin             -> OK|DELETE
    MKDIR|chemin              -> OK|MKDIR
    REN|ancien|nouveau        -> OK|REN
    EXEC|commande             -> DAT|ligne ... puis OK|EXEC|<code retour>
    HALT                      -> OK|HALT puis tentative d'arret propre
  toute erreur : ERR|OP|message

Usage : python3 daemon.py [/dev/ttyACM0]
"""

import base64
import glob
import os
import shutil
import subprocess
import sys
import threading
import time

try:
    import serial
except ImportError:
    print("Module pyserial manquant. Installez-le avec :")
    print("  sudo apt install python3-serial   (ou: pip3 install pyserial)")
    sys.exit(1)

BAUDS = 115200
CHUNK = 128              # octets par transfert READ/WRITE
LIM_LIGNES_EXEC = 400    # nb max de lignes renvoyees par EXEC
LIM_LONGUEUR = 240       # longueur max d'une ligne de sortie EXEC
SILENCE_MAX = 25         # silence USB (s) -> reouverture du port
FICHIER_LOG = os.path.expanduser("~/tour_daemon.log")

verrou_serial = threading.Lock()
cwd_courant = os.path.expanduser("~")
arret_demande = threading.Event()


def journaliser(msg):
    ligne = time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg
    print(ligne, flush=True)
    try:
        with open(FICHIER_LOG, "a", encoding="utf-8", errors="replace") as f:
            f.write(ligne + "\n")
    except OSError:
        pass


def envoyer(ser, ligne):
    with verrou_serial:
        try:
            ser.write((ligne + "\n").encode("utf-8", errors="replace"))
            ser.flush()
        except Exception as e:
            journaliser("Erreur ecriture serie : %s" % e)


def trouver_port():
    """Cherche le port serie du micro:bit (repond @ALIVE a une sollicitation)."""
    candidats = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
    if not candidats:
        return None
    if len(candidats) == 1:
        return candidats[0]
    for p in candidats:
        try:
            s = serial.Serial(p, BAUDS, timeout=1)
        except Exception:
            continue
        donnee = b""
        t0 = time.time()
        while time.time() - t0 < 5 and not donnee:
            morceau = s.read(64)
            if morceau:
                donnee += morceau
        s.close()
        if donnee:
            return p
    return candidats[0]


def echapper(s):
    return str(s).replace("|", "/").replace("\n", " ").replace("\r", " ")


def op_list(ser, chemin):
    chemin = os.path.expanduser(chemin)
    entrees = sorted(os.listdir(chemin), key=str.lower)
    nb = 0
    for nom in entrees:
        complet = os.path.join(chemin, nom)
        if os.path.isdir(complet):
            envoyer(ser, "DAT|%s|d|0" % echapper(nom))
            nb += 1
        else:
            try:
                taille = os.path.getsize(complet)
            except OSError:
                taille = 0
            envoyer(ser, "DAT|%s|f|%d" % (echapper(nom), taille))
            nb += 1
    envoyer(ser, "OK|LIST|%d" % nb)


def op_read(ser, chemin, offset, taille):
    chemin = os.path.expanduser(chemin)
    with open(chemin, "rb") as f:
        f.seek(offset)
        data = f.read(taille)
    envoyer(ser, "OK|READ|" + base64.b64encode(data).decode("ascii"))


def op_write(ser, chemin, offset, b64):
    chemin = os.path.expanduser(chemin)
    data = base64.b64decode(b64)
    if offset == 0:
        with open(chemin, "wb") as f:
            f.write(data)
    else:
        with open(chemin, "r+b") as f:
            f.seek(offset)
            f.write(data)
    envoyer(ser, "OK|WRITE")


def op_exec(ser, cmd):
    global cwd_courant
    cmd = cmd.strip()
    if not cmd:
        envoyer(ser, "OK|EXEC|0")
        return
    if cmd == "cd" or (cmd.startswith("cd ") and not any(c in cmd for c in "&;|")):
        cible = cmd[2:].strip() or "~"
        cible = os.path.expanduser(cible)
        if not os.path.isabs(cible):
            cible = os.path.join(cwd_courant, cible)
        try:
            os.chdir(cible)
            cwd_courant = os.getcwd()
            envoyer(ser, "OK|EXEC|0")
        except Exception as e:
            envoyer(ser, "ERR|EXEC|%s" % echapper(e))
        return
    try:
        p = subprocess.Popen(
            cmd, shell=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=cwd_courant, text=True, errors="replace",
        )
        n = 0
        for l in p.stdout:
            n += 1
            if n > LIM_LIGNES_EXEC:
                envoyer(ser, "DAT|... sortie tronquee ...")
                break
            envoyer(ser, "DAT|" + l.rstrip()[:LIM_LONGUEUR])
        rc = p.wait(timeout=120)
        envoyer(ser, "OK|EXEC|%d" % rc)
    except subprocess.TimeoutExpired:
        p.kill()
        envoyer(ser, "ERR|EXEC|delai depasse (120 s)")
    except Exception as e:
        envoyer(ser, "ERR|EXEC|%s" % echapper(e))


def op_halt(ser):
    envoyer(ser, "OK|HALT")
    envoyer(ser, "@BYE")
    threading.Thread(target=eteindre, daemon=True).start()


def eteindre():
    journaliser("Arret propre demande depuis le PC")
    time.sleep(1)
    for cmd in (["sudo", "-n", "poweroff"], ["poweroff"], ["sudo", "-n", "shutdown", "-h", "now"]):
        try:
            rc = subprocess.call(cmd)
            if rc == 0:
                return
        except Exception:
            pass
    journaliser("Arret impossible : droits insuffisants (voir GUIDE-AUTOSTART-ANTIX.md)")


def traiter(ser, ligne):
    global cwd_courant
    if ligne.startswith("@"):
        if ligne == "@BOOT?":
            # Sonde de demarrage de la micro:bit : reponse immediate pour
            # lui confirmer que le PC (et le lien USB) est operationnel.
            envoyer(ser, "@ALIVE")
            envoyer(ser, "@TIME|%s|%s" % (
                time.strftime("%Y-%m-%d"), time.strftime("%H:%M:%S")))
        return
    parts = ligne.split("|")
    op = parts[0]
    try:
        if op == "PING":
            envoyer(ser, "OK|PONG")
        elif op == "INFO":
            envoyer(ser, "OK|INFO|%s|%s" % (echapper(os.uname().nodename), cwd_courant))
        elif op == "LIST" and len(parts) >= 2:
            op_list(ser, "|".join(parts[1:]))
        elif op == "READ" and len(parts) >= 4:
            op_read(ser, "|".join(parts[1:-2]), int(parts[-2]), int(parts[-1]))
        elif op == "WRITE" and len(parts) >= 4:
            op_write(ser, "|".join(parts[1:-2]), int(parts[-2]), parts[-1])
        elif op == "DELETE" and len(parts) >= 2:
            cible = os.path.expanduser("|".join(parts[1:]))
            if os.path.isdir(cible) and not os.path.islink(cible):
                shutil.rmtree(cible)
            else:
                os.remove(cible)
            envoyer(ser, "OK|DELETE")
        elif op == "MKDIR" and len(parts) >= 2:
            os.makedirs(os.path.expanduser("|".join(parts[1:])), exist_ok=True)
            envoyer(ser, "OK|MKDIR")
        elif op == "REN" and len(parts) >= 3:
            ancien = "|".join(parts[1:-1])
            ancien = os.path.expanduser(ancien)
            nouveau = os.path.expanduser(ligne.split("|")[-1])
            os.rename(ancien, nouveau)
            envoyer(ser, "OK|REN")
        elif op == "EXEC":
            op_exec(ser, "|".join(parts[1:]))
        elif op == "HALT":
            op_halt(ser)
        else:
            envoyer(ser, "ERR|%s|commande inconnue" % op)
    except FileNotFoundError as e:
        envoyer(ser, "ERR|%s|fichier introuvable : %s" % (op, echapper(e)))
    except PermissionError:
        envoyer(ser, "ERR|%s|permission refusee" % op)
    except Exception as e:
        envoyer(ser, "ERR|%s|%s" % (op, echapper(e)))


def lire_stats():
    """Renvoie une ligne @STATS|cpu|ram|t1|t2|uptime_minutes pour le LCD."""
    cpu = ram = up_min = 0
    temps = []
    try:
        with open("/proc/uptime") as f:
            up_min = int(float(f.read().split()[0]) // 60)
    except Exception:
        pass
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for l in f:
                if ":" in l:
                    k, v = l.split(":", 1)
                    mem[k] = int(v.strip().split()[0])
        total = mem.get("MemTotal", 0)
        dispo = mem.get("MemAvailable", mem.get("MemFree", 0))
        if total > 0:
            ram = int(round(100.0 * (total - dispo) / total))
    except Exception:
        pass
    try:
        with open("/proc/stat") as f:
            l1 = f.readline()
        time.sleep(0.2)
        with open("/proc/stat") as f:
            l2 = f.readline()
        v1 = [int(x) for x in l1.split()[1:8]]
        v2 = [int(x) for x in l2.split()[1:8]]
        d = [b - a for a, b in zip(v1, v2)]
        tot = sum(d)
        if tot > 0:
            cpu = int(round(100.0 * (tot - d[3] - d[4]) / tot))
    except Exception:
        pass
    try:
        zones = sorted(glob.glob("/sys/class/thermal/thermal_zone*/temp"))
        for z in zones[:2]:
            try:
                with open(z) as f:
                    temps.append(float(f.read().strip()) / 1000.0)
            except Exception:
                pass
    except Exception:
        pass
    while len(temps) < 2:
        temps.append(0.0)
    return "@STATS|%d|%d|%.1f|%.1f|%d" % (cpu, ram, temps[0], temps[1], up_min)


def batteur_de_coeur(ser):
    """Signale la vie du daemon au micro:bit (fin de demarrage, heure,
    statistiques systeme pour le LCD)."""
    debut = time.time()
    while not arret_demande.is_set():
        try:
            if time.time() - debut < 30:
                envoyer(ser, "@ALIVE")
                envoyer(ser, "@TIME|%s|%s" % (
                    time.strftime("%Y-%m-%d"), time.strftime("%H:%M:%S")))
                time.sleep(2)
            else:
                envoyer(ser, "@TIME|%s|%s" % (
                    time.strftime("%Y-%m-%d"), time.strftime("%H:%M:%S")))
                envoyer(ser, lire_stats())
                time.sleep(15)
        except Exception:
            return


def boucle(ser):
    t = threading.Thread(target=batteur_de_coeur, args=(ser,), daemon=True)
    t.start()
    journaliser("Daemon demarre sur la tour, en attente du micro:bit...")
    dernier = time.time()
    try:
        while not arret_demande.is_set():
            brut = ser.readline()
            if not brut:
                # La micro:bit se fait re-initialiser pendant la danse USB :
                # son port serie disparait puis reapparait, et le descripteur
                # ouvert devient inutilisable. Un silence trop long signe ce
                # cas : on referme le port, main() le re-ouvrira tout seul.
                if time.time() - dernier > SILENCE_MAX:
                    journaliser("Silence USB > %d s : reouverture du port serie." % SILENCE_MAX)
                    break
                continue
            dernier = time.time()
            ligne = brut.decode("utf-8", errors="replace").strip()
            if ligne:
                journaliser("<< " + ligne[:120])
                traiter(ser, ligne)
    except Exception as e:
        journaliser("Liaison serie perdue : %s" % e)
    finally:
        arret_demande.set()
        try:
            ser.close()
        except Exception:
            pass


def main():
    port_impose = sys.argv[1] if len(sys.argv) > 1 else None
    # Le port /dev/ttyACM* n'existe que si la micro:bit est enumeree par
    # le PC. Or un port USB d'un PC qui vient de s'allumer ne presente la
    # micro:bit qu'apres sa re-initialisation : on n'abandonne JAMAIS,
    # on reessaie la detection toutes les 5 s.
    while True:
        port = port_impose or trouver_port()
        if not port:
            journaliser("Pas de micro:bit detectee (/dev/ttyACM*, /dev/ttyUSB*) ; nouvel essai dans 5 s...")
            time.sleep(5)
            continue
        journaliser("Port serie utilise : %s" % port)
        try:
            ser = serial.Serial(port, BAUDS, timeout=1)
        except Exception as e:
            journaliser("Impossible d'ouvrir %s : %s" % (port, e))
            time.sleep(5)
            if not port_impose:
                port = None
            continue
        arret_demande.clear()
        boucle(ser)
        time.sleep(3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
