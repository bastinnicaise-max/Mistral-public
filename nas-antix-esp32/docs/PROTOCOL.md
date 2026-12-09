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
IDLE ── impulsion 600 ms ──► WAIT (10 min)  ── PC up ──► PC_ON
              ▲                    │ délai dépassé
              │                    ▼
              │             2e impulsion ─► WAIT (5 min) ── PC up ──► PC_ON
              │                                    │ délai dépassé
              │                                    ▼
              └──────────── réessai ◄── MAINTIEN 6 s ──► ERREUR affichée
```

## Sécurité

- Le maintien 6 s (arrêt forcé) n'est déclenché que par :
  - l'échec des deux tentatives de démarrage (PC bloqué en cours de boot), ou
  - l'admin, depuis la page ESP32 (mot de passe) ou la page Admin du NAS.
- Le relais n'est **jamais** actionné quand le PC est détecté allumé, sauf arrêt
  forcé explicite ci-dessus : une simple impulsion pendant que le PC tourne
  l'éteindrait (comportement du bouton physique).
