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
- **Télécharger** : fichier par fichier ou tout un dossier en `.zip`.
- **Supprimer** : tout part à la **corbeille** (onglet dédié) — restauration en
  un clic, suppression définitive ou vidage complet. La corbeille compte dans
  votre quota tant qu'elle n'est pas vidée.
- **Partager** : génère un lien direct valable X heures (0 = illimité).

## Galerie

Onglet avec trois classements : 📷 Photos, 🎬 Vidéos, 🎵 Audio. Les photos et
vidéos ont des vignettes générées automatiquement ; clic = lecture intégrée
(les vidéos lisent par streaming, on peut avancer/reculer sans tout charger).

## Transformer un fichier (tâches)

Bouton « ⚙️ Transformer » sur un média :

- **Vidéo** : conversion de conteneur/codec (mp4, mkv, webm, avi, mov… ou
  extraction mp3/m4a/wav/ogg/flac), réduction de définition (largeur cible),
  fps, codec vidéo/audio, CRF ou bitrate, bitrate audio. Options :
  « remplacer l'original » et « ne garder le nouveau que s'il est plus petit »
  (dans ce cas vous recevez une notification à la prochaine connexion).
- **Audio** : mp3, wav, ogg, flac, m4a, opus + bitrate.
- **Photo** : jpg, png, webp, bmp, gif, tiff + redimensionnement + qualité.

Les tâches s'exécutent **entre 7 h et 18 h** (réglable par l'admin) avec une
barre de progression. Hors fenêtre, elles sont **mises en pause** puis
reprises le lendemain : si le PC est éteint, l'ESP32 le rallume à 7 h. Vous
pouvez annuler une tâche en attente ou en cours.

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
