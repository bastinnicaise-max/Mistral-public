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
3. Installez le serveur :

```bash
cd nas-antix-esp32/server
sudo bash scripts/install_antix.sh
```

Le script installe python3-flask + ffmpeg, crée l'utilisateur de service `nas`,
lui donne le droit d'éteindre le PC (`sudoers`), copie l'application dans
`/opt/nas-server` et enregistre le démarrage automatique (sysVinit, natif antiX).

> **Optionnel — documents Office** : pour convertir .doc/.docx/.odt/.xls/.ppt
> en PDF, ajoutez `sudo apt install libreoffice-writer libreoffice-calc
> libreoffice-impress`. Sans LibreOffice, l'option est simplement masquée dans
> l'interface ; tout le reste (ffmpeg) fonctionne pareil.

4. Éditez la configuration :

```bash
sudo nano /etc/nas-server/config.json
```

```json
{
    "host": "0.0.0.0",
    "port": 8000,
    "data_root": "/media/Donnees/NAS",
    "bootstrap_admin": {"username": "admin", "password": "VOTRE-MOT-DE-PASSE"},
    "session_days": 30,
    "default_quota_gb": 10
}
```

5. Démarrez et vérifiez :

```bash
sudo /etc/init.d/nas-server start
curl http://localhost:8000/esp32/status      # -> {"ok":true,...}
```

L'interface est alors sur `http://192.168.1.60:8000/` — connectez-vous avec le
compte admin. L'adresse de l'ESP32 et le jeton partagé se règlent dans la page
**Admin → Réglages**.

## Étape 2 — Câbler l'ESP32

Suivez [WIRING.md](WIRING.md) : relais sur GPIO 5, contact sec en parallèle du
bouton power. PC éteint pendant le branchement.

## Étape 3 — Flasher l'ESP32-S3

Avec [PlatformIO](https://platformio.org/) (VS Code ou CLI) :

```bash
cd nas-antix-esp32/esp32
# option A : modifier include/config.h (WiFi, IP du NAS, jeton) puis :
pio run -t upload && pio device monitor
```

Le jeton (`DEFAULT_PC_TOKEN`) doit être **identique** à `esp32_token` dans la
page Admin du serveur.

> Pas d'IDE ? `pio ci src/main.cpp` ou l'extension Arduino IDE 2 avec l'URL de
> carte ESP32 fonctionnent aussi. Le portail intégré permet de corriger
> WiFi/URL/jeton sans reflasher : si le WiFi échoue, l'ESP32 ouvre un point
> d'accès **NAS-Power** (mot de passe `config1234`) avec un formulaire.

## Étape 4 — Vérifier la chaîne complète

1. Sur la page de l'ESP32 (`http://IP-ESP32/`) : « ⚫ Le PC est éteint ».
2. Cliquez **Allumer le PC** → le relais claque, la tour démarre, la page passe
   à « 🟢 » en 1-2 min, puis le bouton **Ouvrir le NAS** redirige vers le
   serveur web.
3. Dans **Admin → Alimentation**, testez `📡 Tester l'ESP32`.
4. **Admin → Tâches** : envoyez un fichier, demandez une conversion, observez la
   progression.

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

## Dépannage

- **L'ESP32 ne voit jamais le PC** : vérifiez `esp32_token` (identique des deux
  côtés), l'URL `http://IP:8000`, et `curl http://IP:8000/esp32/status` depuis
  un autre PC du réseau.
- **Le PC démarre en boucle** : relais branché sur le contact **NC** au lieu de
  **NO** — voir WIRING.md.
- **Le serveur ne démarre pas au boot** : `sudo /etc/init.d/nas-server status`,
  logs dans `/var/log/nas-server.log`.
- **Tâches « échec ffmpeg »** : le log exact est dans
  `/media/Donnees/NAS/logs/task_<id>.log`.
- **Heure fausse sur l'ESP32** : le NTP se cale après la connexion WiFi
  (fuseau Europe/Paris intégré).
