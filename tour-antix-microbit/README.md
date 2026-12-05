# Tour antiX télécommandée par micro:bit

Pilotez votre **tour antiX** à distance depuis un PC **Windows** ou **Linux Mint**
à l'aide de **deux micro:bit V2** communiquant par radio :

- **Explorateur de fichiers** de la tour (lister, télécharger, envoyer, créer,
  renommer, supprimer)
- **Terminal à distance** (les `cd` sont mémorisés sur la tour)
- **Allumage à distance** : un relais branché sur la micro:bit de la tour
  appuie sur le bouton power (impulsion d'1 seconde)
- **Extinction forcée** : le relais maintient le bouton 6 secondes
- **Détection de fin de démarrage** : la micro:bit de la tour sollicite l'USB
  (`@BOOT?` toutes les 2 s) jusqu'à ce que le daemon réponde `@ALIVE`
- **Écran LCD I2C 16×2** sur la tour : état, heure, prochaine tâche
- **Tâches planifiées** : « allume-toi ce jour à cette heure et lance cette
  commande ». C'est la micro:bit de la tour qui exécute la planification,
  même si le PC est éteint (il faut que la micro:bit reste alimentée,
  voir le guide de câblage)

## Contenu du dossier

| Fichier | Rôle |
|---|---|
| `makecode/tour_main.ts` | Programme MakeCode de la **micro:bit de la tour** (à coller dans MakeCode) |
| `makecode/telecommande_main.ts` | Programme MakeCode de la **micro:bit télécommande** (côté PC) |
| `tour/daemon.py` | Daemon Python à installer **sur la tour antiX** |
| `pc/controleur_tour.py` | Interface graphique à installer **sur le PC** (Windows / Mint) |
| `GUIDE-CABLAGE.md` | Câblage relais + LCD + alimentation de la micro:bit |
| `GUIDE-AUTOSTART-ANTIX.md` | Démarrage automatique du daemon sur antiX |

## Architecture

```
 PC Windows/Mint                         Tour antiX
+------------------+   USB    +-----------+  radio  +-----------+  USB   +-------------+
| controleur_tour  |----------| micro:bit |~~~~~~~~~| micro:bit |--------| daemon.py   |
| (Python/tkinter) |  série   |TELECOMMANDE| 433 MHz?|   TOUR    |  série | (Python)    |
+------------------+          +-----------+ 2.4GHz  +-----+-----+        +-------------+
                                                              | relais P1
                                                        bouton power de la tour
                                                              + LCD I2C 16x2
```

La radio micro:bit est en 2,4 GHz. Chaque message est **fragmenté, numéroté et
accompagné d'un accusé de réception** avec retransmissions : les pertes radio
sont donc corrigées, mais le débit reste modeste (comptez quelques centaines
d'octets par seconde). Parfait pour des commandes, du terminal et des petits
fichiers ; évitez de transférer des fichiers de plusieurs Mo.

## 1. Préparer les micro:bits (MakeCode)

Pour **chacun** des deux programmes : ouvrez
[makecode.microbit.org](https://makecode.microbit.org), créez un **nouveau
projet micro:bit V2**, affichez la vue **JavaScript**, et collez-y le contenu
du fichier `.ts` correspondant :

- **micro:bit de la tour** : `makecode/tour_main.ts`
  - Avant de coller, ajoutez l'extension LCD : menu *Extensions* (avancé),
    collez `https://github.com/makecode-extensions/i2cLCD1602` puis validez.
  - Téléchargez le `.hex` et flashez la micro:bit branchée en USB.
- **micro:bit télécommande** : `makecode/telecommande_main.ts`
  - Aucune extension nécessaire.

Les deux micro:bits utilisent le **groupe radio 7** (modifiable par la
variable `GROUPE_RADIO` en tête des deux fichiers : mettez la même valeur
partout, et changez-en si un voisin utilise le même matériel).

Réglages utiles en tête de `tour_main.ts` :

| Variable | Défaut | Rôle |
|---|---|---|
| `PIN_RELAIS` | `P1` | Broche du relais |
| `RELAIS_INVERSE` | `false` | Mettre `true` si votre module relais est à logique inversée |
| `TPS_ALLUMAGE` | `1000` ms | Impulsion pour allumer |
| `TPS_FORCAGE` | `6000` ms | Appui maintenu pour forcer l'extinction |
| `NB_TACHES` | `10` | Nombre de tâches planifiées mémorisées |

Sur la micro:bit de la tour : bouton **A** = test allumage, bouton **B** =
test extinction forcée. Sur la micro:bit télécommande : bouton **A** =
demande d'état.

## 2. Installer le daemon sur la tour (antiX)

```bash
sudo apt install python3 python3-serial
sudo adduser $USER dialout        # puis déconnexion/reconnexion
mkdir -p ~/tour
# copier tour/daemon.py dans ~/tour/ puis :
python3 ~/tour/daemon.py          # essai manuel
```

Le daemon détecte tout seul le port du micro:bit (`/dev/ttyACM*`,
`/dev/ttyUSB*`), signale sa vie (`@ALIVE`) et synchro­nise l'horloge de la
micro:bit. Journal : `~/tour_daemon.log`.

Pour qu'il se lance **tout seul au démarrage**, suivez
[GUIDE-AUTOSTART-ANTIX.md](GUIDE-AUTOSTART-ANTIX.md).

> ⚠️ Le daemon exécute les commandes reçues par radio (`EXEC`) avec les droits
> de votre utilisateur : c'est un outil pour votre réseau personnel, pas un
> service à exposer sur Internet.

## 3. Installer le contrôleur sur le PC (Windows ou Mint)

```bash
pip install pyserial
python pc/controleur_tour.py
```

- Choisissez le **port** du micro:bit télécommande (`COM3` sous Windows,
  `/dev/ttyACM0` sous Mint — ajoutez votre utilisateur au groupe `dialout`
  sous Linux) puis **Connexion**.
- Les onglets : **Fichiers** (explorateur distant + local), **Terminal**,
  **Alimentation** (état rafraîchi toutes les 5 s, allumage, extinction
  forcée, arrêt propre), **Tâches** (planification).
- Les tâches sont enregistrées dans `pc/taches.json` et poussées dans la
  micro:bit de la tour à chaque connexion (et via le bouton *Envoyer les
  tâches à la micro:bit*).

## 4. Utilisation

- **Allumer** : bouton *Allumer* → impulsion 1 s sur le bouton power. La
  micro:bit détecte automatiquement la fin du démarrage (elle « sonde »
  l'USB jusqu'à ce que le daemon réponde) et le LCD passe à `Tour:ON`.
- **Forcer l'extinction** : appui simulé de 6 s (perte de données possible).
- **Arrêt propre** : commande logicielle envoyée au daemon (voir le guide
  d'autostart pour les droits `sudo poweroff` éventuels).
- **Tâches planifiées** : la micro:bit de la tour compare l'heure (synchronisée
  par le daemon ou par le PC) à la liste des tâches ; à l'échéance elle appuie
  sur power si nécessaire, attend la fin du démarrage, puis envoie la commande.
- **Terminal** : `cd` est mémorisé côté tour ; les commandes doivent rester
  « bavardes » (une commande muette de plus de 8 s est considérée perdue).

## Limites connues

- Débit radio faible (~0,2–0,5 Ko/s) : transferts de petits fichiers.
- Noms de fichiers contenant `|` sont altérés (séparateur du protocole) ;
  les commandes de tâches ne doivent pas contenir `|`.
- L'horloge interne de la micro:bit dérive légèrement et `runningTime()`
  déborde au bout de ~24 jours : l'heure est resynchronisée automatiquement
  dès que le daemon (toutes les 15 s) ou le PC est joignable. Si la tour est
  restée éteinte très longtemps, resynchronisez en connectant le PC.
- Le LCD est optionnel ; sans lui le reste fonctionne (en cas de souci,
  retirez les lignes `I2C_LCD1602...` du programme).
