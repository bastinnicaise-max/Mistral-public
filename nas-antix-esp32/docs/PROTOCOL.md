# Protocole PC ⇄ ESP32

Toutes les requêtes de l'ESP32 vers le PC portent l'en-tête `X-ESP-Token`
(valeur partagée, réglée côté PC dans *Admin → Réglages* et côté ESP32 dans
`config.h` / portail).

## PC → endpoints appelés par l'ESP32

### `GET /esp32/ping` (toutes les 5 s)
```json
{"ok": true, "time": 1700000000, "tasks_running": 1, "tasks_waiting": 2,
 "tasks_paused_flag": false}
```
Réponse < 2,5 s attendue ; sinon le PC est considéré éteint/hors ligne.
Ce ping **ne compte pas** comme activité utilisateur.

### `POST /esp32/shutdown[?force=1]`
- Sans `force` : **arrêt gracieux** — le serveur pose le drapeau
  `esp_shutdown_request`, termine les tâches actives (les met en pause si hors
  fenêtre), programme le réveil 7 h s'il reste des tâches, puis éteint le PC.
- `?force=1` : extinction immédiate.

### `GET /esp32/wake_schedule`
```json
{"wake_hour": 7, "tasks_waiting": 2}
```

## ESP32 → endpoints appelés par le PC

### `POST /esp32/register` (jeton requis)
```json
{"ip": "192.168.1.77"}
```
L'ESP32 annonce son adresse au démarrage et à chaque changement d'IP (DHCP) :
le serveur met à jour son réglage `esp32_url` tout seul. L'ESP32 est aussi
joignable en mDNS sous **`nas-power.local`** (le serveur résout via avahi si
besoin).

### `POST /api/wake` (jeton requis)
```json
{"enabled": true, "hour": 7, "minute": 0}
```
Enregistré dans la NVS : survit aux redémarrages. À l'heure dite, si le PC est
éteint, l'ESP32 lance la séquence de démarrage (impulsion relais).

### `GET /api/ping` (jeton requis) → `{"ok": true}`
Test de vie inverse.

### `POST /api/provision` (jeton requis — jeton d'usine accepté une fois)
```json
{"pcurl": "http://192.168.1.60:8000", "token": "<nouveau jeton>", "adminpass": "<mot de passe admin>"}
```
Appairage automatique : au démarrage du serveur (puis toutes les minutes jusqu'au
succès), le PC pousse son URL, le jeton partagé et le mot de passe admin vers
l'ESP32 à son IP statique. Une carte neuve (jeton d'usine
`change-moi-jeton-secret`) accepte ce premier envoi ; ensuite seul le vrai jeton
fonctionne. Tout est persisté en NVS.

## Découverte du serveur NAS par l'ESP32 (mDNS, sens inverse)

Le PC publie un service mDNS **`_nas-server._tcp`** (fichier statique
`/etc/avahi/services/nas-server.service` posé par l'installateur, avec le port
du serveur). Après connexion au WiFi, puis toutes les 60 s tant que le PC est
injoignable, l'ESP32 interroge ce service et enregistre lui-même
`http://<ip-du-pc>:<port>` comme `pcurl` en NVS.

Ainsi **aucune adresse à connaître, dans aucun des deux sens** :

- ESP32 → PC : découverte `_nas-server._tcp` (si le PC change d'IP en DHCP,
  l'ESP32 la retrouve seul) ;
- PC → ESP32 : nom `nas-power.local` résolu par avahi, mis à jour par
  l'annonce `/esp32/register` de l'ESP32 ;
- en secours : provisionnement (URL + jeton + mot de passe admin) poussé par
  le PC.

## Séquence de démarrage (machine à états ESP32)

```
IDLE ── impulsion 600 ms ──► ATTENTE (durée apprise) ── PC up ──► PC_ON (+ apprentissage)
             ▲                    │ délai dépassé → « Échec, essai 1/2 »
             │                    ▼
             │             2e impulsion ──► ATTENTE (durée apprise) ── PC up ──► PC_ON
             │                                    │ délai dépassé
             │                                    ▼
             └─────────────── réessai ◄──── MAINTIEN 6 s ──► ERREUR affichée
```

### Apprentissage du temps de démarrage

À chaque allumage déclenché par l'ESP32 (bouton de la page, réveil programmé,
redémarrage du « test complet »), la durée réelle entre l'appui relais et la
détection du serveur est mesurée et retenue en NVS (clés `bt0`…`bt2`, `btN` :
les 3 derniers démarrages). L'attente avant un éventuel rappui vaut
**moyenne des 3 derniers + 1 minute de marge**, bornée à 3-30 min ; sans
aucun historique, l'ancienne valeur de référence (10 min) + 1 minute.

Pendant l'attente, `/api/status` expose `boot_s` (écoulé), `boot_total`
(attente retenue) et `boot_try` (1 ou 2) : la page d'accueil affiche le chrono
**MM:SS / MM:SS** en direct. Au premier dépassement, l'ESP32 rappuie et la
page montre « Échec, essai 1/2 » ; au second, comportement historique :
maintien 6 s (arrêt forcé) puis erreur affichée.

## Redémarrage commandé par le serveur (`POST /api/boot_delay`)

La tâche admin **« test complet »** (et tout futur redémarrage commandé) suit ce
protocole pour ne jamais couper le serveur avant d'avoir organisé son propre
retour :

1. Le serveur vérifie que la file de tâches est vide (les tâches en cours
   terminent d'abord ; les nouvelles sont bloquées par le drapeau
   `reboot_pending`).
2. Le serveur arme l'ESP32 : `POST /api/boot_delay` avec en-têtes habituels et
   JSON `{"delay": secondes}` (5 à 3600). L'ESP32 répond `"ok":true`.
3. Le serveur s'éteint proprement (systemd/poweroff) — **sans jamais appuyer
   sur le relais lui-même**.
4. Après `delay` secondes, l'ESP32 constate que le PC est éteint et fait une
   impulsion de 600 ms sur le relais : le PC redémarre.
5. Le serveur, au démarrage, voit la tâche selftest en phase « reboot », refait
   ses vérifications (communication ESP32, ffmpeg, disque, base) et conclut la
   tâche. Si l'ESP32 n'a jamais rallumé le PC, la tâche est marquée échouée au
   prochain démarrage manuel.

L'impulsion n'est déclenchée que si le PC est détecté éteint (jamais quand il
est allumé) et l'armement expire tout seul après 2 min si le PC était encore
allumé.

## Tâche prioritaire « selftest » (test complet)

`POST /api/admin/selftest` crée une tâche `kind="selftest"`, priorité 100 :
elle passe devant toute la file (comme « update ») et hors fenêtre horaire.
Déroulé : vérifications locales (ffmpeg, yt-dlp, disque, base, corbeille) →
communication ESP32 (ping + provisionnement de secours si besoin) → attente
file vide → armement `/api/boot_delay` (45 s) → extinction propre →
redémarrage par le relais → vérifications post-reboot → tâche terminée.
Annulable à tout moment depuis le tableau de bord.

## Mise à jour logicielle par zip (admin)

L'admin envoie le zip du dépôt (GitHub → Code → Download ZIP) via
`POST /api/admin/sysupdate/upload`, ou laisse le serveur le télécharger via
`POST /api/admin/sysupdate/fetch` (URL github.com/codeload.github.com, par
défaut la branche main). Statut : `GET /api/admin/sysupdate/status`.

La tâche prioritaire `kind="sysupdate"` (priority 99) est **prioritaire sur
tout** : dès qu'une est en file, aucune nouvelle tâche (téléchargement,
encodage…) ne démarre, et elle part dès que les tâches **en cours** sont
terminées (le reboot ne doit en tuer aucune) — même hors fenêtre horaire.
Deux sysupdate ne peuvent jamais tourner en parallèle, et pendant l'attente
la tâche affiche « Prioritaire : démarrage dès la fin des tâches en
cours… ».

### Affichage de la file (positions)

`queue_view()` calcule les positions par couloir (téléchargement / encodage)
dans le même ordre que le dispatch réel (`priority DESC, id`) : la place 1
est celle d'une tâche **en cours** du couloir ; sans tâche en cours dans le
couloir, la première tâche en attente est **1ʳᵉ** (l'ancien calcul
« compteur + 1 » affichait « 2ᵉ » pour la seule tâche de la file). L'ETA
d'une mise à jour système en attente = fin de la tâche en cours la plus
longue (+ ~6 min d'installation/redémarrage pour les tâches qui la suivent).
La page tâches affiche « 1ᵉʳ (prochain) » pour une place 1 en attente, et
« ▶️ en cours » seulement pour une tâche réellement en cours.
Déroulé, dans cet ordre :
télécharge si besoin → dézippe dans tmp → **supprime le zip** → vérifie la
structure (server/nas_server, scripts/install_antix.sh, esp32/) et compile le
code Python → **1) mise à jour de l'ESP32 par OTA** (avant toute
modification du serveur, tant que le serveur tourne encore) : la tour envoie
`esp32/firmware.bin` (compilé par la CI GitHub à chaque push et committé dans
le dépôt, donc présent dans le zip) en multipart sur `POST /api/ota` de la
carte (jeton obligatoire, refusée pendant une séquence de démarrage) ; la
carte écrit le slot inactif, vérifie le CRC et redémarre toute seule, la tour
attend le retour du ping (~1 min) → **2) état « Mise à jour »** poussé à
l'ESP32 (`POST /api/update`, voir Mode maintenance) + maintenance + drapeau
d'extinction → **3) installation** en root via `sudo -n
/opt/nas-server/do-update.sh <dossier>` (whitelist sudoers ; le script valide
puis exécute l'installateur complet avec `--with-libreoffice`, **sans arrêter
le serveur**) → **4) l'ordinateur redémarre tout seul** (`sudo reboot`,
whitelist sudoers) → au boot, le nouveau code se lance et le worker conclut
la tâche (sortie de l'état « Mise à jour » et de la maintenance, nettoyage,
notification). Annulable tant que l'installation n'a pas commencé. Grâce au
pull-down du relais (voir WIRING.md), le redémarrage de l'ESP32 pendant
l'OTA ne presse jamais le bouton power du PC. Si le zip ne contient pas
encore de `firmware.bin` (CI pas passée), l'OTA est sautée sans bloquer la
mise à jour.

## Mode maintenance

Réglage `maintenance` (settings) + endpoint ESP32 `POST /api/maintenance`
(`{"enabled": true/false}`, jeton obligatoire). Activé :
- par l'admin (Admin → 🛠️ Maintenance, `GET/POST /api/admin/maintenance`),
- automatiquement par le serveur AVANT un test complet ou un redémarrage de
  mise à jour (et désactivé après la conclusion de la tâche).

La page ESP32 affiche alors « 🛠️ Maintenance en cours — réessayez plus tard »
(bouton grisé, `/api/boot` répond 503) : personne ne peut rallumer le PC
pendant l'opération. `/api/status` expose `maintenance`.

### État « Mise à jour » (firmware récent)

`POST /api/update` (`{"on": true/false}`, jeton obligatoire) pose un état
dédié, affiché « ⏳ Mise à jour du NAS en cours — veuillez patienter » (bouton
grisé, `/api/boot` répond 503 avec `error: "updating"`). `/api/status` expose
`updating`. Garde-fou : l'état retombe tout seul au bout de 30 min si le
serveur plantait avant de le retirer (une installation dure ~2-5 min). Le
serveur pousse cet état via `powerctl.set_update_mode()` ; avec un vieux
firmware (pas de `/api/update`), il retombe automatiquement sur la
maintenance.

Double fiabilisation (l'état survit à tout pendant l'installation) :
- **persistance NVS côté carte** : `POST /api/update {"on": true}` écrit
  aussi `updUntil` (epoch Unix + 30 min) dans la NVS. Si la carte redémarre
  (coupure, reset) pendant l'installation, l'état est restauré au boot
  (dès que le NTP est à l'heure) et `/api/boot` reste bloqué ; il expire
  tout seul après 30 min et la NVS est nettoyée. Si l'horloge n'est pas
  encore à l'heure, l'état reste en RAM seule (mieux que rien) ;
- **ré-affirmation côté serveur** : pendant toute l'installation, un thread
  re-pousse `/api/update {"on": true}` et `/api/maintenance {"enabled":
  true}` toutes les 30 s tant que l'état est actif. Une carte revenue tard
  (redémarrée, WiFi coupé un instant) est donc ré-armée au lieu de rester
  en « PC éteint ». Le thread s'arrête dès la fin de la mise à jour
  (sommeil découpé : aucun push traînant ne remet la maintenance après
  coup) et meurt avec le processus au redémarrage.

Si le zip ne contient pas de `firmware.bin` (OTA sautée), les cartes en
ancien firmware affichent le fallback « Maintenance en cours » — elles
recevront le nouveau firmware à la prochaine mise à jour zip.

## Redirection des navigateurs à l'extinction

Le navigateur sonde `GET /api/hb` (heartbeat adaptatif : 3 s en temps normal,
1 s dès le premier échec) :
`{"ok", "maintenance", "shutdown", "esp_url", "server_time"}`.
- extinction annoncée (`poweroff_sent` rafraîchi à chaque demande : arrêt
  admin, test complet, `sudo reboot` d'une mise à jour) → bandeau « Le NAS
  s'éteint… » puis redirection vers `esp_url` (la page de l'ESP32) après 3 s ;
- serveur mort sans avertissement (arrêt manuel du PC, coupure) → 2 échecs
  (~4-5 s) → même redirection ;
- `esp_url` est **toujours une IP** (`powerctl.esp_url_clients()`), car tous
  les clients ne savent pas résoudre le mDNS « .local » (Android, Windows
  sans Bonjour) : sinon la redirection atterrissait sur « impossible de se
  connecter à cette adresse ». Priorité à l'IP source des pings de la carte
  (`/esp32/ping` enregistre `request.remote_addr` toutes les 5 s — aucune
  résolution nécessaire, avahi/nss-mdns peuvent être absents du serveur) ;
  sinon une URL déjà en IP, sinon la résolution serveur, sinon la dernière
  IP connue, le nom mDNS n'arrive qu'en tout dernier recours ;
- sur la page ESP32 : « Mise à jour » ou « Maintenance en cours » pendant une
  opération, sinon « ⚫ Le PC est éteint » avec le bouton d'allumage normal
  (jamais de redirection automatique vers le PC quand il est éteint) ;
- **boucle de redirection supprimée** : pendant une extinction, le serveur du
  PC répond encore quelques secondes au ping de l'ESP32 — la page le
  considérait « allumé » et renvoyait les gens vers lui, qui repartaient vers
  l'ESP32, etc. Désormais le ping transporte `"poweroff":true` (annonce
  fraîche) et la page ESP32 **ne redirige JAMAIS** tant que c'est actif :
  elle affiche « 🔵 Le PC s'éteint… veuillez patienter » et se met à jour
  toute seule (sonde 2 s). `/api/boot` refuse aussi l'allumage dans cet état
  (503 `error: "poweroff"`) : un appui relais maintenant ÉTEINDRAIT le PC ;
- **annonce annulée si l'extinction échoue** : `_do_poweroff` essaie une
  cascade de chemins complets (même cause que le reboot manquant) ; si tout
  est refusé (sudoers), `poweroff_sent` est remis à zéro, l'échec est notifié
  aux admins — plus de page ESP32 bloquée 10 min sur « s'éteint » pendant
  que le PC tourne toujours ;
- **cool-down après extinction** : quand l'ESP32 détecte que le PC vient de
  s'éteindre (il répondait, il ne répond plus), l'allumage est bloqué 60 s
  tout au plus (`/api/boot` → 503 `error: "cooldown"`) et la page affiche
  « 🔵 Le PC s'éteint… veuillez patienter » puis le compte à rebours — pas de
  nouvel appui pendant que le PC finit de s'arrêter. Le démarrage différé
  armé par le serveur (`/api/boot_delay`, test complet) n'est pas concerné.

## Extinction automatique : jamais pendant une activité

L'extinction automatique (inactivité, fin de fenêtre) est suspendue tant que
**n'importe quoi** est en cours côté serveur :
- une **tâche** (ffmpeg, téléchargement yt-dlp, zip…) — `running`/`pending` ;
- un **travail utilisateur « en vol »** (compteur interne `powerctl`), qui
  couvre exactement ce que le PC ne peut pas voir : la **lecture d'une vidéo
  via le site** (`/api/raw`, `/api/trash/raw`, liens partagés — le navigateur
  garde la connexion ouverte pendant toute la lecture, « sans bouger la
  souris »), un **transfert en cours** (morceau d'upload en écriture,
  téléchargement/zip en cours d'envoi). Le compteur est libéré à la fermeture
  de la réponse, même si le client déconnecte brutalement (garanti par la
  spécification WSGI).

Par ailleurs, toute page ouverte sur le site compte comme activité (le
heartbeat `/api/hb` rafraîchit l'inactivité), ainsi que le streaming et les
téléchargements (`touch_activity` au début de chaque requête). Chaque morceau
d'upload pose aussi un **délai de grâce de 10 min** (`transfer_until`) : un
transfert qui marque un arrêt (réseau lent, onglet en arrière-plan) garde le
PC allumé.

Les demandes d'extinction **explicites** (bouton admin « Éteindre », bouton
physique de l'ESP32) attendent désormais aussi la fin des transferts et
lectures en vol — et au-delà de 30 min d'attente elles s'exécutent quand même.
Tant qu'une extinction programmée attend, **une bannière bleue est visible par
tous** (« Extinction du NAS programmée… ») avec un bouton **Annuler** réservé
à l'admin ; une notification est envoyée à tout le monde au moment de la
demande, et **chaque extinction effective est notifiée aux admins avec sa
raison exacte** (inactivité, fin de fenêtre, demande ESP32/admin, test
complet…). Une personne connectée ou en train de regarder/transférer ne peut
donc jamais voir le PC s'éteindre sous elle sans avertissement préalable.

## Veille anti-crash (rallumage automatique)

Si le PC tombe **sans raison** (crash, coupure, extinction sauvage), l'ESP32
le détecte (il répondait au ping, il ne répond plus), attend **4 min**, puis le
rallume via le relais — **3 tentatives maximum** (3 min d'écart entre essais,
le temps de booter et constater l'échec), puis il abandonne pour cet
incident. Conditions TOUTES requises :
- fenêtre de travail uniquement (7h–18h, la même que le serveur, reçue dans
  le ping `/esp32/ping` via `win_start`/`win_end`) ;
- maintenance et mise à jour désactivées (dernier état poussé par le
  serveur) ;
- extinction **non volontaire** : le ping annonce `poweroff: true` pendant
  10 min après tout arrêt demandé par le serveur (admin, fin de fenêtre,
  test complet, mise à jour) → jamais de rallumage dans ce cas ;
  s'y ajoutent `POST /api/manual_off` (jeton) — appelé par le hook d'arrêt
  `/etc/rc0.d`/`/etc/rc6.d` du serveur (`nas-manual-off`, avant la coupure
  du réseau) lors d'une extinction/reboot **manuel** (bouton, interface
  graphique, `sudo poweroff`/`sudo reboot`) — et l'arrêt forcé admin
  (`/api/force_off` arme lui-même le drapeau). **Et surtout : le serveur
  pousse désormais `/api/manual_off` DIRECTEMENT à l'ESP32 avant d'exécuter
  toute extinction** (`_do_poweroff`) : le ping de 5 s était trop lent —
  systemd tue le serveur en 1–2 s après `poweroff`, la carte ne voyait jamais
  l'annonce et la veille anti-crash rallumait le PC juste après une extinction
  automatique (inactivité / fin de fenêtre). Sans ces annonces, chaque
  extinction manuelle faisait rallumer le PC 90 s plus tard ;
- aucun démarrage déjà en cours ou armé (`/api/boot_delay` du test complet).

**Deux garde-fous contre l'appui sur un PC EN MARCHE** (sur ce câblage, un
appui pendant que le PC tourne l'ÉTEINT) :
1. **Test TCP avant chaque appui** : l'ESP32 tente une simple connexion au
   port du serveur. Le noyau Linux l'accepte même si l'application est
   figée — si la connexion aboutit, le PC est **nécessairement allumé** et
   l'appui est refusé (cas « serveur figé, PC vivant » : le serveur se
   relance tout seul, voir Gardien anti-figeage).
2. **Annonce d'auto-redémarrage** : quand le selfcheck du serveur détecte
   son propre figeage, il prévient l'ESP32 (`POST /api/restarting`, jeton)
   AVANT de se tuer : la carte suspend la veille anti-crash 5 min — le
   temps que le cron relance le service (~2 min). Le délai initial de la
   veille est passé de 90 s à 4 min pour couvrir cette fenêtre.

En maintenance, **aucun allumage ni arrêt automatique n'importe où** :
- côté ESP32 : veille anti-crash et réveil programmé (7h) suspendus ;
- côté serveur : pas d'extinction pour inactivité ni en fin de fenêtre
  (seules les demandes explicites admin/ESP32 passent) ;
- la maintenance est ré-affirmée à l'ESP32 toutes les 30 s tant qu'elle est
  active (l'état de la carte est en RAM : il survit à un reboot de la carte).

Dès que le PC revient, les compteurs sont remis à zéro. En dehors de la
fenêtre, le watchdog est suspendu (sans perdre l'incident en cours : si le
PC a crashé à 17h58, il sera retenté à 7h). La reprise des tâches après
redémarrage est déjà assurée par le serveur (`recover_after_boot` : vidéos
reprises part1+concat, téléchargements .part, zips depuis le début,
conclusion des tâches de test/mise à jour).

**Réveil 7 h : programmé ET annulé automatiquement.** Le serveur réconcilie
le réveil de la carte avec la file réelle toutes les 10 min :
- des tâches réellement en attente → réveil 7 h armé/ré-affirmé ;
- plus aucune tâche (finies, annulées) → **réveil annulé** — avant, une fois
  armé, il réveillait le PC TOUS LES JOURS à 7 h pour toujours ;
- les imports bloqués faute d'espace (quota) ne comptent pas comme des
  tâches à traiter et ne déclenchent/entretiennent donc jamais de réveil.

**Extinction pour inactivité : fiable.** Les heartbeats des navigateurs ne
comptent comme activité que si la page est VISIBLE (un onglet caché —
téléphone en poche, onglet oublié — ne bloque plus l'extinction). Et une
file de tâches en attente qui n'a rien démarré depuis 2 h n'empêche plus
l'extinction : elle est considérée bloquée, le PC s'éteint et les tâches
reprendront au prochain réveil 7 h.

## Gardien anti-figeage (le PC est allumé mais le serveur ne répond plus)

Un processus peut rester vivant tout en ne répondant plus (saturation mémoire
pendant de gros transferts sur une machine 32 bits, thread bloqué…). Dans ce
cas `service nas-server status` disait « tourne » (le pid existe) alors que
les sites étaient morts, et rien ne reprenait jamais.

Trois couches de protection (installées par `install_antix.sh`) :

1. **Auto-surveillance** (`selfcheck_loop` dans `app.py`) : une vraie requête
   HTTP locale vers `/esp32/status` toutes les 30 s (grâce de 2 min au
   démarrage). Après **3 échecs consécutifs (~90 s)**, le serveur écrit dans
   `/var/log/nas-server.log` la pile de TOUS les threads + la mémoire
   (VmRSS/VmSize/Threads) — c'est le diagnostic de la cause — puis se tue
   (`os._exit(1)`).
2. **Relance par cron** (`/etc/cron.d/nas-watchdog`) : chaque minute, si le
   pidfile existe encore mais que le processus est mort, le service est
   relancé. Un arrêt volontaire (`service nas-server stop`) retire le pidfile
   et n'est donc jamais contredit.
3. **Status honnête** (`service nas-server status`) : ne se contente plus du
   pid ; il teste la vraie requête locale. Réponses possibles : « tourne et
   répond », « le processus existe MAIS NE RÉPOND PAS ! » (exit 2), « arrêté ».

Les logs du serveur arrivent désormais réellement dans
`/var/log/nas-server.log` (option `--output` de start-stop-daemon — avant,
ils étaient perdus). **Au prochain figeage, transmettre la section
`[selfcheck]` du log : elle contient la cause exacte.**

## Anti-asphyxie : le serveur ne doit plus figer sous charge (gros imports)

Un figeage « vivant mais muet » pendant les imports de gros fichiers a
plusieurs causes mécaniques, toutes corrigées :

1. **Threads non bornés** : le serveur embarqué crée un thread par requête,
   sans limite. Quand la machine rame, chaque client qui réessaie ajoute un
   thread → la mémoire et la file s'emballent → tout se fige. Désormais un
   **nombre maximal de requêtes traitées en parallèle** est imposé
   (`max_concurrent`, 12 par défaut) ; au-delà, réponse 503 immédiate (le
   navigateur réessaie) au lieu d'empiler. Les sondes `/esp32/*` et `/api/hb`
   sont exemptées : un ping raté ne doit jamais faire croire à l'ESP32 que
   le PC est tombé.
2. **Pile des threads** : sur 32 bits, 8 Mo virtuels par thread saturent
   l'espace d'adressage (~3 Go) bien avant la RAM. Réduite à 512 Ko/thread.
3. **ffmpeg à pleine puissance** : les tâches (ffmpeg, yt-dlp, LibreOffice)
   tournent désormais en **priorité basse** (nice 15) et l'encodage vidéo
   est borné à 2 threads — le serveur web garde la main pendant un encodage.
4. **Vignettes** (`/api/thumb`) : ffmpeg synchrone dans la requête passe à
   1 thread, priorité basse, timeout 25 s (au lieu de 120 s à pleine
   priorité pour chaque vignette manquante d'une grille de médias).
5. **Verrou de base à durée bornée** : si un thread restait coincé pendant
   une écriture, l'acquisition illimitée du verrou SQLite figeait TOUS les
   autres threads pour toujours. Désormais échec après 15 s (requête en
   erreur, serveur vivant) au lieu de blocage éternel.
6. **Écriture du délai de grâce transfert** throttée (1 fois / 30 s au lieu
   d'un commit SQLite par morceau de 4 Mo).
7. **Résolution mDNS jamais parallèle** : le heartbeat (`/api/hb`) donnait
   l'URL ESP32 aux navigateurs ; si la carte était injoignable > 15 min,
   CHAQUE heartbeat déclenchait sa propre résolution `nas-power.local`
   bloquante (5-20 s) — et les threads hb s'accumulaient sans limite → site
   entier figé. Désormais : cache mémoire 60 s + verrou (une seule
   résolution à la fois, résultat partagé) + pas de nouvelle tentative
   pendant 60 s après un échec.
8. **Côté navigateurs** : les requêtes normales réessaient automatiquement
   (4 essais, 1,5 s d'écart) sur un 503 — la saturation devient invisible ;
   les morceaux d'upload passent de 4 Mo à 1 Mo (moins de travail par
   requête sur une machine 32 bits).

**Les vérifications d'activité ne sont JAMAIS bloquées** : `/api/hb`,
`/api/me` et `/esp32/*` sont exemptées du plafond (sondes légères), le
heartbeat enregistre l'activité (`touch_activity`) même quand tout le reste
est en 503, et l'ESP32 n'est jamais trompé par la saturation.

Combiné au gardien anti-figeage (auto-surveillance + auto-redémarrage +
cron), le serveur : rame moins (3/4), résiste mieux (1/2/5), et se récupère
seul au pire (selfcheck).

## Test complet (résultats)

La tâche `selftest` (priorité 100) lance une large batterie : ffmpeg/ffprobe/
yt-dlp (versions), disque (marge + écriture/lecture/suppression réelles), base
SQLite (integrity_check), serveur web local, mDNS `nas-power.local`,
`do-update.sh`, annonce avahi, communication ESP32 (ping + provision de
secours) — puis redémarre via le relais et re-vérifie tout, avec la durée
réelle du redémarrage. Résultat stocké dans `selftest_last`
(`{ts, phase: pre|final, ok, boot_s, checks:[{name, ok, note, critical}]}`),
affiché dans l'Admin (🧪 Dernier test complet, `GET /api/admin/selftest/last`).
Seuls les tests critiques (disque, écriture, base, ESP32) bloquent le
redémarrage ; les autres sont informatifs.

## Terminal admin (PTY)

Endpoints (admin uniquement) : `POST /api/admin/terminal/open`,
`GET /api/admin/terminal/read?id=&offset=`, `POST /api/admin/terminal/write`
(`{"id", "data"}`), `POST /api/admin/terminal/close`. Bash réel via PTY :
un `sudo` y demande le mot de passe normalement. 2 sessions max, purge après
15 min d'inactivité.

### Affichage propre (ANSI / retours chariot)

Le serveur retire les séquences d'échappement ANSI (couleurs, positionnement
curseur, bracketed paste `[?2004h/l`, titres OSC…) avant de les envoyer au
navigateur, et convertit `\r\n` en `\n`. Les `\r` seuls (barres de progression
d'apt : « Reading package lists... 45% ») sont conservés et appliqués par un
mini-émulateur côté navigateur : un `\r` réécrit la ligne courante au lieu
d'ajouter une nouvelle ligne. Résultat : sortie d'apt lisible, une seule
ligne par progression.

### Miroir sur l'écran du PC

À l'ouverture d'un terminal web, le serveur tente d'ouvrir une fenêtre de
terminal graphique sur l'écran physique du PC (session X du même utilisateur,
`DISPLAY=:0`) qui affiche exactement le même contenu que le terminal web
(lecture seule). Technique : FIFO `/tmp/nas-term-<pid>.fifo` + `xterm -e cat
fifo` (premier terminal graphique disponible parmi xterm, lxterminal,
roxterm, xfce4-terminal, sakura, st, urxvt, terminator, konsole,
mate-terminal, gnome-terminal). La fenêtre se ferme d'elle-même à la
fermeture du terminal web (EOF sur le FIFO). Si aucun terminal graphique
n'est installé ou pas de session X, le miroir est simplement absent (aucune
erreur).

### Fermeture différée (commande en cours)

À la fermeture du terminal web (bouton ou fermeture de la page, via
`sendBeacon`), si une commande est en cours (sortie de moins de 3 s), la
session et la fenêtre miroir restent en vie : elles se ferment 60 s après la
dernière sortie, avec un timeout absolu d'une heure. Sinon la fermeture est
immédiate.

## Sécurité

- Le maintien 6 s (arrêt forcé) n'est déclenché que par :
  - l'échec des deux tentatives de démarrage (PC bloqué en cours de boot), ou
  - l'admin, depuis la page ESP32 (mot de passe) ou la page Admin du NAS.
- Le relais n'est **jamais** actionné quand le PC est détecté allumé, sauf arrêt
  forcé explicite ci-dessus : une simple impulsion pendant que le PC tourne
  l'éteindrait (comportement du bouton physique).
