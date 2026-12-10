# Installation complète — NAS antiX + ESP32

## Aperçu de l'architecture

```
                     WiFi
  Navigateur ──────────────► ESP32-S3 (http://IP-ESP32/)
     │                          │  vérifie le PC toutes les 5 s
     │ redirigé vers le NAS     │  relais → bouton power
     ▼                          ▼
  Serveur Flask (port 8000) ◄───┘  (ping /ping, /shutdown, /wake)
     │
     ├── /media/Donnees/NAS/users/<pseudo>/     (fichiers)
     ├── /media/Donnees/NAS/trash/<pseudo>/     (corbeille)
     ├── /media/Donnees/NAS/thumbs|tmp|logs/    (caches)
     └── SQLite : comptes, quotas, tâches, réglages
```

## Étape 1 — Préparer le disque et antiX (sur la tour)

1. antiX installé (32 bits), le disque SATA monté sur `/media/Donnees`
   (automatique au boot : vérifiez `/etc/fstab`, option `defaults` + `nofail`).
2. Réseau : donnez au PC une **IP fixe** (bail DHCP statique dans la box, ou IP
   statique dans antiX). Exemple utilisé ici : `192.168.1.60`.
3. Installez le serveur (un seul script) :

```bash
cd nas-antix-esp32/server
sudo bash scripts/install_antix.sh --with-libreoffice
```

Le script est **idempotent** (relançable sans perte) et s'occupe de tout :

- installe `python3-flask`, `ffmpeg`, `sudo`, `curl`, `yt-dlp` (téléchargements
  de liens YouTube & co ; et LibreOffice avec `--with-libreoffice`, sinon il le
  propose en cours d'installation) ;
- crée l'utilisateur de service `nas` et lui donne le droit d'éteindre le PC
  (`/etc/sudoers.d/nas-poweroff`) ;
- copie l'application dans `/opt/nas-server`, crée l'arborescence sur
  `/media/Donnees/NAS` (adaptable avec `--data-root CHEMIN`) ;
- **génère `/etc/nas-server/config.json`** avec une clé secrète aléatoire et un
  **jeton ESP32 aléatoire** — affichés à la fin du script (notez-les !) ;
- **un seul mot de passe admin partout** : le même sert pour l'interface NAS et
  pour l'arrêt forcé de l'ESP32. Vous pouvez l'imposer avec
  `--admin-pass VOTREPASS`, sinon il est généré aléatoirement ;
- **adresse ESP32 automatique** : l'ESP32 se connecte en DHCP et se fait
  connaître sous le nom **`nas-power.local`** (mDNS) — vous n'avez **aucune IP à
  connaître** (ni celle de la box, ni une IP libre). Elle annonce aussi son IP
  au serveur, qui met ses réglages à jour tout seul. Option `--esp-ip IP`
  disponible si vous préférez une IP fixe ;
- installe le démarrage automatique sysVinit (`/etc/init.d/nas-server`) et
  lance le serveur.

> Sans LibreOffice, l'option de conversion de documents est simplement masquée
> dans l'interface ; sans yt-dlp, c'est la boîte de liens (téléchargements) qui
> est désactivée. Tout le reste (ffmpeg) fonctionne pareil.
> Désinstallation propre : `sudo bash scripts/install_antix.sh --uninstall`
> (les données sont conservées).

4. (Optionnel) La configuration générée reste modifiable à la main :

```bash
sudo nano /etc/nas-server/config.json
sudo /etc/init.d/nas-server restart
```

5. Vérifiez :

```bash
sudo /etc/init.d/nas-server start
curl http://localhost:8000/esp32/status      # -> {"ok":true,...}
```

L'interface est alors sur `http://192.168.1.60:8000/` — connectez-vous avec le
compte admin. L'adresse de l'ESP32, le jeton et le mot de passe admin ESP32 se
règlent dans la page **Admin → Réglages** (bouton « Synchroniser l'ESP32 » pour
pousser la configuration vers la carte).

> **Provisionnement automatique** : au démarrage, le serveur envoie tout seul à
> l'ESP32 (via `nas-power.local`) son URL, le jeton partagé et le mot de passe
> admin. Une carte d'usine (jeton `change-moi-jeton-secret`) est acceptée une
> fois pour ce premier appairage. En retour, l'ESP32 annonce son adresse au
> serveur (`/esp32/register`) : si son IP DHCP change, les réglages suivent
> tout seuls. Vous n'avez donc **rien à saisir côté ESP32** à part le WiFi.
>
> **Découverte dans l'autre sens aussi** : l'installateur publie un service
> mDNS `_nas-server._tcp` (`/etc/avahi/services/nas-server.service`). L'ESP32
> découvre lui-même l'adresse du NAS après sa connexion WiFi, et la recherche
> à nouveau toutes les 60 s s'il ne répond plus (par exemple IP changée par
> la box). Aucune adresse à connaître, dans aucun des deux sens.

## Étape 2 — Câbler l'ESP32

Suivez [WIRING.md](WIRING.md) : relais sur GPIO 5, contact sec en parallèle du
bouton power. PC éteint pendant le branchement.

## Étape 3 — Flasher l'ESP32-S3

La mise à jour courante se fait **par OTA depuis la tour** (voir « Mise à jour
du logiciel NAS ») : la CI GitHub compile le firmware à chaque push et le zip
du dépôt contient `esp32/firmware.bin` — la carte se met à jour toute seule
par WiFi.

Le tout premier flash (pour installer le firmware avec le support OTA) se fait
depuis un ordinateur 64 bits avec [PlatformIO](https://platformio.org/) (VS
Code ou CLI) :

```bash
cd nas-antix-esp32/esp32
pio run -t upload && pio device monitor
```

Rien à modifier dans `include/config.h` : l'IP du NAS et le jeton sont envoyés
automatiquement par le serveur (provisionnement), et l'adresse de l'ESP32 est
automatique (DHCP + mDNS `nas-power.local`). Pas besoin de connaître l'adresse
de la box ni de choisir une IP libre.

> Pas d'IDE ? `pio ci src/main.cpp` ou l'extension Arduino IDE 2 avec l'URL de
> carte ESP32 fonctionnent aussi. Le portail intégré permet de corriger
> WiFi/IP/mot de passe admin sans reflasher : si le WiFi échoue, l'ESP32 ouvre
> un point d'accès **NAS-Power** (mot de passe `config1234`) avec un formulaire
> (SSID, mot de passe WiFi, IP statique, passerelle, masque, mot de passe
> admin). L'URL du NAS et le jeton n'y figurent pas : le serveur les pousse
> tout seul.

## Étape 4 — Vérifier la chaîne complète

1. Sur la page de l'ESP32 (`http://IP-ESP32/`) : « ⚫ Le PC est éteint ».
2. Cliquez **Allumer le PC** → le relais claque, la tour démarre, la page passe
   à « 🟢 » en 1-2 min, puis le bouton **Ouvrir le NAS** redirige vers le
   serveur web.
3. Dans **Admin → Alimentation**, testez `📡 Tester l'ESP32`.
4. **Admin → Tâches** : envoyez un fichier, demandez une conversion, observez la
   progression.
5. **Terminal admin** : `💻 Ouvrir le terminal` donne un vrai bash sur la tour
   (un `sudo` y demande le mot de passe normalement). Le bouton `🧩 Mettre à
   jour le système` y lance `sudo apt-get update && sudo apt-get upgrade -y`.
   Le mot de passe demandé (« Mot de passe de nas ») est celui du compte Linux
   du serveur : l'installateur l'aligne sur le mot de passe admin de
   l'interface. Si vous changez le mot de passe admin dans l'interface,
   relancez l'installateur (ou `echo "nas:NOUVEAU" | sudo chpasswd`) pour
   réaligner. L'installateur ne modifie jamais un mot de passe Linux déjà
   existant sur le compte « nas » : il ne le pose que la première fois.
   L'affichage est nettoyé (barres de progression d'apt sur une seule ligne)
   et une fenêtre miroir en lecture seule peut s'ouvrir sur l'écran du PC
   (si un terminal graphique est installé et une session X active) ; elle se
   ferme avec le terminal web, sauf commande en cours (60 s d'attente, 1 h max).
6. **🧪 Test complet** : vérifie communication ESP32, ffmpeg, disque, base,
   puis **redémarre réellement le NAS via le relais** (~2 min
   d'indisponibilité). Il attend que la file de tâches soit vide avant de
   redémarrer ; les tâches en cours ne sont jamais tuées.
7. **🔄 Mise à jour du logiciel NAS** : envoyez le zip du dépôt (GitHub →
   Code → Download ZIP) ou laissez le serveur le télécharger depuis GitHub.
   Le serveur dézippe, supprime le zip, vérifie le code, lance
   l'installation (LibreOffice inclus, sans arrêter le serveur), **redémarre
   l'ordinateur tout seul** (`sudo reboot`, ~2-5 min), puis met à
   jour l'ESP32 **tout seul par OTA** (WiFi) : le firmware compilé par la CI
   GitHub est inclus dans le zip (`esp32/firmware.bin`). Aucun câble ni
   PlatformIO sur la tour. Si le zip ne contient pas encore de firmware
   compilé, l'OTA est sautée sans bloquer la mise à jour.

## Comportements automatiques

| Situation | Comportement |
|---|---|
| Aucune activité pendant 30 min (réglable) et aucune tâche | Extinction propre |
| Tâche en cours à l'heure d'inactivité | Le serveur attend la fin, puis s'éteint |
| 18 h (fin de fenêtre) | Tâches mises en pause ; si aucune activité depuis 17 h 30, extinction immédiate |
| Tâches en attente au moment de l'extinction | L'ESP32 est programmé pour rallumer le PC à 7 h |
| Redémarrage du serveur | Les tâches interrompues repartent automatiquement (notification à l'utilisateur) |
| PC ne démarre pas | Nouvel appui après 10 min, puis 5 min, puis forçage 6 s et erreur affichée |
| Quota dépassé | Restant affiché en négatif ; lectures/suppressions OK, ajouts bloqués |
| Tâche terminée vue dans la liste | Supprimée de la liste 1 h après que son utilisateur l'a consultée |
| Tâche terminée jamais vue | Supprimée 48 h après sa fin (timeout, la liste ne s'engorge pas) |

## Dépannage

- **L'ESP32 ne voit jamais le PC** : vérifiez `esp32_token` (identique des deux
  côtés), l'URL `http://IP:8000`, et `curl http://IP:8000/esp32/status` depuis
  un autre PC du réseau.
- **Le PC démarre en boucle** : relais branché sur le contact **NC** au lieu de
  **NO** — voir WIRING.md.
- **Le serveur ne démarre pas au boot** : `sudo /etc/init.d/nas-server status`,
  logs dans `/var/log/nas-server.log`. Le service démarre **avant la session**
  (même en connexion automatique sans mot de passe) et attend le disque de
  données : si `/media/Donnees` est monté tard (par la session), le serveur
  retente toutes les 10 s et démarre dès que le disque est là.
- **« Illegal option -o pipefail »** : vous avez lancé le script avec `sh`.
  Relancez avec `sudo bash install_antix.sh` (ou laissez faire : le script se
  relance maintenant tout seul sous bash).
- **Tâches « échec ffmpeg »** : le log exact est dans
  `/media/Donnees/NAS/logs/task_<id>.log`.
- **L'AP « NAS-Power » n'apparaît pas** :
  1. au **premier boot**, l'AP démarre immédiatement et la LED clignote
     **lentement** (~1 fois/s) en mode portail ; pendant l'essai WiFi (SSID déjà
     configuré), la LED clignote **vite** pendant 20 s — l'AP n'arrive qu'après ;
  2. vérifiez que vous cherchez un réseau **2,4 GHz** (l'ESP32 ne fait pas de
     5 GHz) ;
  3. **débranchez le relais et rebranchez l'ESP32 seul** : un module relais 5 V
     mal alimenté peut faire décrocher l'USB (reset « brownout » au moment où
     la radio démarre) — la carte redémarre en boucle et l'AP n'apparaît jamais.
     Dans ce cas, alimentez via un autre port/périphérique USB ou un chargeur
     5 V ≥ 1 A ;
  4. si le portail a déjà servi : un mauvais SSID sauvegardé ramène au portail
     20 s après chaque boot (LED rapide puis AP).
- **Après « Enregistré », l'AP NAS-Power disparaît** : c'est **normal** — l'ESP32
  quitte son propre AP pour rejoindre votre box (écriture vérifiée dans la
  mémoire, message avec le SSID enregistré). Il devient alors joignable sur son
  adresse (http://nas-power.local, ou son IP). **S'il revient en mode portail**,
  c'est que la connexion au WiFi a échoué : la page du portail affiche
  désormais **pourquoi** :
  - « le réseau est pourtant bien détecté » → **mot de passe erroné**, ou box
    en WPA3 seul / WEP (mettre la box en WPA2 ou WPA2/WPA3 mixte) ;
  - « réseau INVISIBLE » → hors de portée, ou réseau **5 GHz seul** (l'ESP32
    ne voit que le 2,4 GHz).
  La liste des réseaux détectés est affichée dans le champ SSID pour éviter
  les fautes de frappe.
- **Déconnecté du portail pendant la saisie** (le téléphone repart vers son
  propre WiFi) : corrigé côté firmware — la liste des réseaux est capturée
  une seule fois à l'ouverture du portail, sans balayage pendant que vous
  tapez. Si cela arrive encore, désactivez sur le téléphone le « retour
  automatique » aux réseaux mobiles/données pendant la configuration.
- **La page du portail affiche d'anciennes valeurs** : cache du navigateur —
  le portail envoie maintenant `Cache-Control: no-store` ; rechargez la page.
- **Heure fausse sur l'ESP32** : le NTP se cale après la connexion WiFi
  (fuseau Europe/Paris intégré).
