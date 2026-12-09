# NAS antiX + ESP32 — serveur local à réveil automatique

Transforme une vieille tour (CPU 32 bits, antiX) en **NAS « cloud » familial**
avec gestion fine de l'alimentation : le PC est **éteint** quand personne ne
s'en sert (il est bruyant) et **rallumé à la demande** par un ESP32-S3 via un
relais branché sur le bouton power.

## Fonctionnalités

**Serveur web (antiX 32 bits, Python/Flask + ffmpeg)**
- Page de connexion (pseudo/mot de passe), sessions persistantes
- Espace « cloud » par utilisateur : upload par morceaux (gros fichiers OK),
  dossiers, renommage, déplacement, téléchargement, zip de dossier
- **Corbeille** avec restauration et vidage (l'emplacement d'origine est retenu)
- **Galerie** Photos / Vidéos / Audio avec vignettes automatiques et lecture
  en streaming (avance/retour instantanés)
- **Quota par compte** défini par l'admin, modifiable à chaud ; en cas de
  réduction sous l'usage réel, le restant passe en **négatif** : l'utilisateur
  peut tout consulter et supprimer, mais plus rien ajouter
- **Tâches de transformation** : conversion (mp4→mp3, mkv→mp4, jpg→png, mp3→wav…),
  coupure de vidéos, compression avec choix du codec/bitrate/CRF/résolution/fps ;
  option « remplacer l'original » et « garder l'original si le résultat est plus
  grand » (notification à la prochaine connexion) ; documents Office → PDF via
  LibreOffice (optionnel)
- **Formats proposés = formats réellement possibles** : les encodeurs du ffmpeg
  installé sont sondés au démarrage (H.264, H.265, VP9, AV1 sur antiX 23 ; un
  format impossible comme H.266 n'est jamais affiché)
- **File d'attente avec tableau de bord** : position de chaque tâche, temps
  restant estimé (vitesse ffmpeg mesurée en direct + durées ffprobe),
  progression, annulation
- **Reprise après redémarrage** : la partie déjà encodée d'une vidéo est
  conservée, le reste est réencodé à partir de l'offset exact puis les deux
  parties sont assemblées sans perte supplémentaire
- **Aperçus intégrés** : images, vidéos (streaming), audio, **PDF** (rendu
  navigateur), **texte/code** (txt, md, csv, json, srt, py…)
- **Téléchargement multiple** : sélection de fichiers/dossiers → zip
- Les tâches tournent **de 7 h à 18 h** : hors fenêtre, pause automatique et
  reprise le lendemain (rallumage programmé à 7 h si des tâches attendent) ;
  après un redémarrage, les tâches interrompues repartent seules
- **Extinction automatique** après 30 min d'inactivité (les tâches en cours
  retardent l'extinction jusqu'à leur fin) ; arrêt gracieux demandable par
  l'ESP32 ; arrêt forcé réservé à l'admin
- Liens de partage temporaires, notifications, journal d'activité, page admin
  complète (comptes, quotas, réglages, alimentation, tâches)
- **Téléchargements yt-dlp** : collez une liste de liens, chaque vidéo est
  téléchargée dans votre espace (qualité au choix, reprise automatique après
  coupure/redémarrage via les fichiers `.part`), avec compression optionnelle
  enchaînée après chaque téléchargement ; un téléchargement et une conversion
  tournent en parallèle, et les téléchargements suivants attendent la fin des
  compressions demandées
- **Quota intelligent** : si un téléchargement/zip/conversion fait dépasser
  l'allocation, le fichier passe quand même et le restant devient négatif ; les
  nouvelles opérations qui grossissent affichent « Libérez de l'espace pour
  continuer » jusqu'à retour à la normale (tâches toujours annulables). Si c'est
  le **disque** qui est presque plein (marge réglable), plus aucune opération
  n'est lancée
- **Suggestions d'espace** : corbeille à vider / purge à venir (30 jours),
  fichiers inutilisés depuis X jours, doublons détectés, fichiers les plus gros,
  vidéos à compresser — avec actions en un clic
- **Favoris ⭐, marqueurs colorés, zip en tâche** (en file d'attente, annulable,
  compte dans le quota) et **météo sur la page de connexion** (Open-Meteo,
  cachée 30 min côté serveur)

**ESP32-S3 (relais sur le bouton power)**
- Surveille le PC toutes les **5 s** ; page web d'accueil : PC éteint →
  « Allumer le PC ? » (confirmation, puis redirection automatique quand c'est
  prêt) ; PC allumé → redirection immédiate vers le NAS
- Séquence de démarrage robuste : impulsion → 10 min → 2ᵉ impulsion → 5 min →
  arrêt forcé 6 s (PC bloqué) → message d'erreur, réessayable
- Demande d'**arrêt propre** au PC (il finit ses tâches puis s'éteint)
- **Réveil programmé à 7 h** (horloge NTP + mémorisation NVS) quand des tâches
  sont en attente au moment de l'extinction
- Portail de configuration sans reflash (point d'accès `NAS-Power` si le WiFi échoue)

## Arborescence

```
nas-antix-esp32/
├── esp32/            firmware PlatformIO (ESP32-S3-DevKitC-1 N16R8)
├── server/           serveur Flask + interface web
│   ├── nas_server/   application (API, tâches, alimentation, web UI)
│   ├── scripts/      install_antix.sh
│   ├── init.d/       script de démarrage antiX (sysVinit)
│   └── systemd/      unité systemd (au cas où)
└── docs/             câblage, installation, protocole, utilisation
```

## Démarrage rapide

1. **Câblage** : [docs/WIRING.md](docs/WIRING.md) — relais 5 V sur GPIO 5,
   contact sec en parallèle du bouton power (contact **NO**).
2. **Serveur** : [docs/INSTALL.md](docs/INSTALL.md) —
   `sudo bash server/scripts/install_antix.sh` puis éditer
   `/etc/nas-server/config.json`.
3. **ESP32** : [docs/INSTALL.md](docs/INSTALL.md#étape-2--flasher-lesp32-s3) —
   régler `esp32/include/config.h` puis `pio run -t upload`.
4. **Utilisation** : [docs/USAGE.md](docs/USAGE.md) —
   tout passe par la page de l'ESP32, qui sert de portail.

Détails du dialogue PC ⇄ ESP32 : [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Matériel

| Élément | Rôle |
|---|---|
| Tour antiX 32 bits | le serveur NAS (bruyant → éteint la plupart du temps) |
| Disque SATA monté sur `/media/Donnees` | stockage des données |
| ESP32-S3-DevKitC-1 (N16R8) | cerveau de l'alimentation, page web portail |
| Module relais 5 V (contact sec) | simule l'appui sur le bouton power |

## Limites connues

- Prévu pour le LAN (pas de HTTPS intégré) ; pour l'accès externe, utiliser un
  VPN (WireGuard/Tailscale).
- antiX utilisant sysVinit, c'est un script init.d qui gère le service (unité
  systemd fournie aussi).
- Les tâches interrompues par un redémarrage reprennent **du début** (ffmpeg ne
  sait pas reprendre un encodage à mi-chemin de façon fiable) — l'utilisateur
  en est notifié.
- 32 bits : l'encodage vidéo lourd (x265) est volontairement absent ; x264,
  VP9, mpeg4 et l'audio passent très bien sur ce type de machine.
