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
- **Naviguer** : arborescence + fil d'Ariane, recherche instantanée (Entrée).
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
pouvez annuler une tâche en attente ou en cours.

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
- **Réglages** : délai d'inactivité avant extinction, fenêtre de travail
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
