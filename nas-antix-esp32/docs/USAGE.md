# Guide d'utilisation

## Se connecter au NAS

1. Ouvrez `http://IP-DE-L-ESP32/` (page du contrôleur d'alimentation).
2. Si le PC est **éteint** : un bouton « Allumer le PC » vous propose de le
   démarrer (~1 min). La page suit l'état en direct et vous redirige
   automatiquement dès que le serveur est prêt.
3. Si le PC est **allumé** : redirection immédiate vers la page de connexion du
   NAS (`http://IP-DU-PC:8000`), pseudo + mot de passe.

## Espace fichiers (cloud)

- **Ajouter** : bouton « Ajouter des fichiers » (upload par morceaux de 4 Mo :
  les gros fichiers passent sans limite du serveur web).
  Les fichiers arrivent **dans le dossier affiché** : ouvrez d'abord le dossier
  (bouton « Ouvrir » ou fil d'Ariane), puis cliquez sur « Ajouter des fichiers ».
  Le dock d'importation affiche la destination de chaque fichier (« vers 📁 … ») ;
  elle est figée au moment du clic même si vous changez de dossier pendant le
  transfert. Le dossier courant est mémorisé : un rechargement de la page ne
  vous ramène plus à la racine.
- **Naviguer** : arborescence + fil d'Ariane, recherche instantanée (Entrée).
  Les **dossiers affichent leur taille réelle** (tout leur contenu, sous-dossiers
  inclus). Valeur recalculée en arrière-plan et mise en cache 2 min (10 min au-delà
  de 1 Go) pour ne pas ralentir la navigation.
- **Télécharger** : fichier par fichier, **plusieurs fichiers à la fois**
  (cases à cocher → « Télécharger la sélection » en `.zip`) ou tout un dossier
  en `.zip`. La sélection peut aussi partir à la corbeille d'un coup.
- **Supprimer** : tout part à la **corbeille** (onglet dédié) — restauration en
  un clic, suppression définitive ou vidage complet. La corbeille compte dans
  votre quota tant qu'elle n'est pas vidée.
- **Partager** : génère un lien direct valable X heures (0 = illimité).

## Aperçus intégrés (bouton « Voir »)

- 🖼️ **Images** : jpg, png, webp, bmp, gif, tiff…
- 🎬 **Vidéos** : mp4, mkv, webm… (streaming, avance/retour instantanés)
- 🎵 **Audio** : mp3, flac, ogg, wav, m4a…
- 📕 **PDF** : rendu directement dans le navigateur
- 📄 **Texte et code** : txt, md, csv, json, xml, log, srt, py, js, c, sh…
  (aperçu des 200 premiers Ko)
- Les .doc/.docx/.odt/.xls/.ppt se convertissent en PDF (voir ci-dessous).

## Tableau de bord des tâches (file d'attente ffmpeg)

L'onglet Tâches montre, pour chaque conversion :

- son **statut** (en attente / en cours / en pause / terminée / échec) ;
- sa **position** dans la file (les tâches tournent dans l'ordre global du
  serveur, première arrivée première servie) ;
- le **temps restant estimé** : pour la tâche en cours, calculé en direct à
  partir de la vitesse ffmpeg réellement mesurée ; pour les tâches en attente,
  à partir de la durée (ffprobe) de chaque fichier devant elles, divisée par
  cette même vitesse mesurée. L'estimation se raffine au fil de l'eau.
- la **progression** en pourcentage.

Hors fenêtre de travail (la nuit), les tâches sont en pause : le compteur
reprendra à 7 h avec l'allumage automatique du PC par l'ESP32.

## Galerie

Onglet avec trois classements : 📷 Photos, 🎬 Vidéos, 🎵 Audio. Les photos et
vidéos ont des vignettes générées automatiquement ; clic = lecture intégrée
(les vidéos lisent par streaming, on peut avancer/reculer sans tout charger).

## Transformer un fichier (tâches)

Bouton « ⚙️ Transformer » sur un média :

- **Vidéo** : conversion de conteneur/codec (mp4, mkv, webm, avi, mov… ou
  extraction mp3/m4a/wav/ogg/flac), **coupure d'un extrait** (début/fin, avec
  ou sans réencodage), réduction de définition (largeur cible), fps, codec
  vidéo/audio, CRF ou bitrate, bitrate audio. Options : « remplacer
  l'original » et « ne garder le nouveau que s'il est plus petit » (dans ce
  cas vous recevez une notification à la prochaine connexion).
- **Audio** : mp3, wav, ogg, flac, m4a, opus + bitrate.
- **Photo** : jpg, png, webp, bmp, gif, tiff + redimensionnement + qualité.
- **Documents** : .doc/.docx/.odt/.rtf/.xls/.xlsx/.ods/.ppt/.pptx/.odp → **PDF**
  via LibreOffice (si installé sur le serveur ; sinon l'option est masquée et
  la doc d'installation indique la commande à passer).

**Seuls les formats que le ffmpeg installé sait réellement encoder sont
proposés** : le serveur sonne les encodeurs disponibles au démarrage
(H.264/H.265/VP9/AV1 présents sur antiX 23 ; pas de H.266 → option absente).

Les tâches s'exécutent **entre 7 h et 18 h** (réglable par l'admin) avec une
barre de progression. Hors fenêtre, elles sont **mises en pause** puis
reprises le lendemain : si le PC est éteint, l'ESP32 le rallume à 7 h. Vous
pouvez annuler une tâche en attente ou en cours. Le tableau de bord affiche
aussi l'**heure de fin prévue** (calculée en tenant compte de la pause
nocturne) et les messages d'attente (quota dépassé, disque plein…).

## Télécharger des vidéos (boîte de liens yt-dlp)

Onglet « ⬇️ Liens » : collez une ou plusieurs URLs (une par ligne), choisissez
la qualité (best / ≤1080p / ≤720p / ≤480p / audio seul mp3) et un dossier de
destination (par défaut `Téléchargements`). Chaque lien devient une tâche :

- la progression s'affiche en direct, **un téléchargement et une conversion
  peuvent tourner en parallèle** ;
- **reprise automatique** : après une coupure ou un redémarrage du PC, le
  téléchargement reprend là où il s'était arrêté (fichier `.part` conservé) ;
- en cas d'échec, le lien reste dans la boîte avec l'erreur : bouton
  « ↻ Relancer » pour reprendre au même endroit ;
- les liens téléchargés sont grisés/barrés et peuvent être retirés de la liste ;
- option **« Compresser chaque vidéo après son téléchargement »** : une tâche
  de compression est enchaînée automatiquement (format, largeur, CRF au
  choix) — le fichier téléchargé n'est remplacé **que si le résultat est plus
  petit** ; les téléchargements suivants attendent la fin des compressions de
  votre compte.

## Quota négatif et disque plein

- Un téléchargement, un zip ou une conversion peut faire dépasser votre
  allocation : le fichier passe quand même et votre restant devient
  **négatif** (comme quand l'admin réduit le quota). Vous pouvez tout consulter
  et supprimer ; les nouvelles opérations qui grossissent **sortent de la
  file** (badge « 🚫 hors file », message « Libérez de l'espace pour
  continuer ») : elles n'occupent plus de position et les autres tâches
  continuent normalement. Elles reprennent dès que vous repassez au positif
  (par exemple après une compression qui remplace un gros fichier). Toute
  tâche reste **annulable**.
- Si c'est le **disque physique** qui est presque plein (marge réglable par
  l'admin, 500 Mo par défaut), c'est différent : là, **toutes** les tâches
  attendent (même celles qui remplacent l'original, car l'encodage écrit un
  fichier temporaire complet), quel que soit le quota des comptes.

## Mise à jour des modules (admin)

Page Admin, carte ⚙️ Tâches : le bouton **« ⬆️ Mettre à jour yt-dlp »** lance
une **tâche prioritaire** — elle passe devant toute la file (et s'exécute même
hors fenêtre de travail), sans interrompre le téléchargement/encodage en cours
plus longtemps que nécessaire. La version avant/après est affichée dans le
message de la tâche et notifiée. Si le serveur tourne depuis avant cette
version, relancez une fois l'installateur pour accorder le droit sudo de mise
à jour (`sudo bash install_antix.sh`, sans risque).

## Suggestions pour libérer de l'espace

En haut de l'onglet Fichiers, le panneau « 💡 Suggestions » analyse votre
espace (bouton « Analyser », résultat mis en cache 30 min) et vous propose :

- 🗑️ la taille de votre **corbeille** (qui compte dans votre quota) avec vidage
  en un clic, et l'avertissement des fichiers qui seront **purgés
  automatiquement après 30 jours** (réglable) ;
- 🕰️ vos fichiers **non ouverts depuis plus de 90 jours** (l'ouverture est
  mémorisée quand vous les consultez ou les téléchargez) ;
- 👯 les **doublons potentiels** (même taille + même empreinte) — gardez-en un,
  supprimez les autres ;
- 📉 si vous approchez de la limite : vos **fichiers les plus volumineux** ;
- 🎞️ les **vidéos à compresser** avec le gain estimé, lançables d'un clic.

## Petits plus

- **Favoris** ⭐ : étoilez un fichier (bouton ☆ dans la liste) puis retrouvez-les
  dans l'onglet ⭐ Favoris (ouverture/téléchargement direct).
- **Marqueurs colorés** 🔴🟠🟢🔵 : petit sélecteur à côté de chaque fichier pour
  le repérer visuellement (le point de couleur s'affiche devant le nom).
- **Zip en tâche** : « 🗜️ Dossier (.zip) » et « Télécharger la sélection »
  créent maintenant une **tâche de la file** (progression, annulation, ETA)
  qui dépose l'archive dans votre espace — elle compte dans votre quota.
- **Corbeille** : les fichiers s'y visionnent et s'y téléchargent normalement
  (boutons Voir / ⬇️), la purge automatique (30 jours) est indiquée ligne par
  ligne, et leur taille compte dans votre quota jusqu'au vidage.
- **Météo** : la page de connexion affiche la météo du lieu configuré par
  l'admin (Open-Meteo, sans clé API ; interrogé au maximum toutes les 30 min,
  côté serveur).

**Reprise après interruption** : une mise en pause nocturne ne perd rien
(le processus est gelé puis relancé). Après un **redémarrage** du PC, la partie
déjà encodée d'une vidéo est conservée : le reste est réencodé à partir de
l'endroit exact où ffmpeg s'était arrêté, puis les deux parties sont
assemblées sans perte supplémentaire (copie de flux). Vous êtes notifié
(« reprise à X % »). Si l'assemblage échoue, la tâche recommence du début et
vous en êtes informé.

## Quota

- Votre espace restant s'affiche en haut à droite.
- Espace restant **négatif** (réduction de quota par l'admin) : tout marche
  sauf les ajouts ; supprimez ou videz la corbeille pour repasser au positif.

## Notifications

Cloche 🔔 en haut : résultat des tâches (succès, échec + raison, « original
conservé car plus grand »), reprises après redémarrage, etc.

## Page administrateur

- **Comptes** : création, suppression, changement de mot de passe, statut
  admin, et surtout le **quota en Go** — modifiable à tout moment, même en le
  descendant sous l'usage actuel.
- **Réglages** : délai d'inactivité avant extinction (les onglets cachés des
  navigateurs ne comptent plus comme de l'activité — uniquement les pages
  visibles et vos vraies actions), fenêtre de travail
  (7 h–18 h par défaut), URL et jeton de l'ESP32.
- **Alimentation** : arrêt propre (termine les tâches), arrêt immédiat, arrêt
  forcé via l'ESP32 (PC bloqué), programmation/annulation du réveil 7 h, test
  de joignabilité de l'ESP32.
- **Tâches** : pause/reprise globale de la file, vue de toutes les tâches de
  tous les utilisateurs.
- **Journal** : connexions, uploads, suppressions, modifications de comptes…

## Conseils

- Gardez le PC branché sur Ethernet : plus fiable que le WiFi pour un NAS.
- L'interface est pensée pour le LAN (pas de HTTPS intégré) ; pour un accès
  depuis l'extérieur, préférez un VPN type WireGuard/Tailscale plutôt que
  d'exposer le port 8000.
- Les vignettes et les zips temporaires sont nettoyés automatiquement ; le
  dossier `logs/` peut être purgé de temps en temps.
