# Guide : lancer le daemon automatiquement au démarrage d'antiX

Objectif : dès que la tour démarre, `daemon.py` doit se lancer tout seul,
sans connexion, pour que la micro:bit détecte la fin du démarrage
(`@BOOT?` → `@ALIVE`) et que le PC puisse la piloter.

antiX n'utilise pas systemd mais **sysVinit** (ou runit) ; plusieurs méthodes
fonctionnent. Choisissez **une** des méthodes ci-dessous.

---

## Méthode 1 (recommandée) : autostart de session antiX

C'est le mécanisme propre à antiX (`desktop-session`). Le daemon démarre dès
l'ouverture de votre session graphique.

1. Copiez le daemon dans un endroit définitif :

```bash
mkdir -p ~/tour
cp daemon.py ~/tour/          # depuis le dossier du dépôt
chmod +x ~/tour/daemon.py
```

2. Éditez le fichier `~/.desktop-session/startup` (créez-le s'il n'existe pas) :

```bash
nano ~/.desktop-session/startup
```

3. Ajoutez à la fin (adaptez `votreuser` ou utilisez `$HOME`) :

```bash
# Daemon telecommande micro:bit de la tour
(sleep 8 && python3 $HOME/tour/daemon.py >> /tmp/tour_daemon.log 2>&1) &
```

Le `sleep 8` laisse le temps au bureau de finir de se charger. La redirection
garde une trace ; le daemon écrit aussi dans `~/tour_daemon.log`.

4. Testez : `python3 ~/tour/daemon.py` doit rester lancé et répondre à la
   micro:bit. Puis redémarrez la tour : au bout de ~30 s le LCD doit passer
   à `Tour:ON` et l'état sur le PC aussi.

> Variante : l'outil `add-start` d'antiX ajoute des entrées de démarrage via
> une interface ; il écrit dans les fichiers `~/.desktop-session/` ou du
> gestionnaire de fenêtres.

## Méthode 2 : au boot, avant même la connexion (init.d / sysVinit)

Utile si la tour démarre parfois sans ouvrir de session graphique.

1. Créez le script de service :

```bash
sudo nano /etc/init.d/tourdaemon
```

avec ce contenu (adaptez `UTILISATEUR`) :

```sh
#!/bin/sh
### BEGIN INIT INFO
# Provides:          tourdaemon
# Required-Start:    $remote_fs $syslog
# Required-Stop:     $remote_fs $syslog
# Default-Start:     2 3 4 5
# Default-Stop:      0 1 6
# Short-Description: Daemon telecommande micro:bit de la tour
### END INIT INFO

UTILISATEUR="votreuser"
DAEMON="/home/votreuser/tour/daemon.py"
LOG="/tmp/tour_daemon.log"

case "$1" in
  start)
    echo "Lancement du daemon tour..."
    start-stop-daemon --start --background --make-pidfile \
      --pidfile /var/run/tourdaemon.pid --chuid "$UTILISATEUR" \
      --startas /usr/bin/python3 -- "$DAEMON" >> "$LOG" 2>&1
    ;;
  stop)
    echo "Arret du daemon tour..."
    start-stop-daemon --stop --pidfile /var/run/tourdaemon.pid
    ;;
  restart)
    "$0" stop
    sleep 2
    "$0" start
    ;;
  *)
    echo "Usage : $0 {start|stop|restart}"
    exit 1
    ;;
esac
```

2. Activez-le :

```bash
sudo chmod +x /etc/init.d/tourdaemon
sudo update-rc.d tourdaemon defaults
```

3. Test immédiat sans redémarrer : `sudo /etc/init.d/tourdaemon start`.

> Si votre antiX utilise **runit** (rare), la méthode 1 reste la plus simple.

## Méthode 3 : /etc/rc.local (boot, tout utilisateur confondu)

Si `/etc/rc.local` existe (sinon préférez la méthode 2) :

```bash
sudo nano /etc/rc.local
```

Ajoutez **avant** `exit 0` :

```sh
su - votreuser -c "nohup python3 /home/votreuser/tour/daemon.py >> /tmp/tour_daemon.log 2>&1 &"
```

---

## Option : arrêt propre depuis le PC

Le bouton « Arrêt propre » du contrôleur fait exécuter `poweroff` au daemon.
Par défaut, seul root peut éteindre la machine. Pour autoriser votre
utilisateur (remplacez `votreuser`) :

```bash
sudo visudo -f /etc/sudoers.d/tour
```

Contenu :

```
votreuser ALL=(ALL) NOPASSWD: /sbin/poweroff, /sbin/shutdown, /usr/sbin/poweroff
```

Sans cela, l'« arrêt propre » échoue (message dans le journal) ; l'extinction
**forcée** par le relais fonctionne en toutes circonstances.

## Option : autoriser le port série (droits)

Si le daemon n'arrive pas à ouvrir `/dev/ttyACM0` :

```bash
sudo adduser votreuser dialout
```

puis déconnexion/reconnexion (ou redémarrage pour la méthode 2).

## Vérifications après redémarrage

1. `ls /dev/ttyACM*` : la micro:bit est bien vue.
2. `tail -f ~/tour_daemon.log` (ou `/tmp/tour_daemon.log`) : vous devez voir
   les lignes `<< @BOOT?` toutes les 2 s (la micro:bit sonde) puis le daemon
   répond `@ALIVE` → le LCD affiche `Tour:ON`.
3. Depuis le PC : onglet **Alimentation** → état `ALLUMEE`.
