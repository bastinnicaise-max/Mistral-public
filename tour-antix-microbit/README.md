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
  (`@BOOT?` toutes les 2 s, en permanence tant que le daemon ne répond pas,
  y compris pendant le boot) jusqu'à ce que le daemon réponde `@ALIVE` ;
  perte de communication = état **inconnu** affiché (`PC ?`), pas un état
  erroné
- **Écran LCD I2C 16×2** sur la tour :
  - Accueil : `PC allumé` / `PC éteint` / `En cours d'allumage`, heure,
    CPU %, RAM %, qualité de la connexion radio, prochaine tâche
  - **Options rapides** (boutons) : voir les tâches programmées, allumer le
    PC, éteindre le PC (avec confirmation), infos supplémentaires
    (températures, uptime, détails radio)
  - Rétroéclairage éteint automatiquement après **5 min** ; un appui sur un
    bouton ou le logo le rallume
- **Mise à l'heure autonome** : au démarrage de la micro:bit (après un
  reflash, un changement de piles...), si le PC est éteint elle l'allume
  uniquement pour recevoir l'heure ; si une tâche est prévue dans les
  5 minutes elle le laisse allumé et l'exécute, sinon elle l'éteint à nouveau
- **Tâches planifiées** : « allume-toi ce jour à cette heure et lance cette
  commande ». C'est la micro:bit de la tour qui exécute la planification,
  même si le PC est éteint (il faut que la micro:bit reste alimentée
  sur piles, voir le guide de câblage ; et si l'autre micro:bit est
  injoignable, elle n'allume pas le PC et affiche
  « Allumez le PC avant micro:bit »)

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
| (Python/tkinter) |  série   |TELECOMMANDE| 2.4GHz |   TOUR    |  série | (Python)    |
+------------------+          +-----------+         +-----+-----+        +-------------+
                                                              | relais P1
                                                        bouton power de la tour
                                                              + LCD I2C 16x2
```

La radio micro:bit est en 2,4 GHz. Chaque message est **fragmenté, numéroté et
accompagné d'un accusé de réception** avec retransmissions : les pertes radio
sont donc corrigées, et la **vitesse d'envoi est adaptative** — les petites
pauses entre fragments et l'attente d'accusé se resserrent quand la liaison est
bonne, et s'élargissent dès que des pertes apparaissent (la qualité obtenue est
affichée sur le LCD et dans les infos supplémentaires). Le débit reste modeste
(comptez quelques centaines d'octets par seconde) : parfait pour des commandes,
du terminal et des petits fichiers ; évitez de transférer des fichiers de
plusieurs Mo.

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
| `DELAI_ECRAN` | `300000` ms | Extinction du rétroéclairage du LCD |
| `FRAG_PAUSE_MIN/MAX`, `ATTENTE_ACK_MIN/MAX` | 4/40, 100/700 ms | Bornes de la vitesse radio adaptative |

## 2. Installer le daemon sur la tour (antiX)

```bash
sudo apt install python3 python3-serial
sudo adduser $USER dialout        # puis déconnexion/reconnexion
mkdir -p ~/tour
# copier tour/daemon.py dans ~/tour/ puis :
python3 ~/tour/daemon.py          # essai manuel
```

Le daemon détecte tout seul le port du micro:bit (`/dev/ttyACM*`,
`/dev/ttyUSB*`), signale sa vie (`@ALIVE`), synchronise l'horloge de la
micro:bit et lui envoie toutes les 15 s les **statistiques système** (CPU,
RAM, températures, uptime) pour l'affichage LCD. Journal : `~/tour_daemon.log`.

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

### Écran de la micro:bit de la tour

- **Accueil** (alterne toutes les 5 s quand le PC est allumé) :
  - `PC allume 18:23` + `CPU:23% RAM:54%`
  - `PC allume 18:23` + qualité radio / prochaine tâche
  - PC éteint : `PC eteint` + heure + prochaine tâche
  - démarrage en cours : `En cours` / `d'allumage...`
  - perte de communication (daemon muet, sans extinction connue) :
    `PC ?` + heure — la micro:bit continue alors de solliciter l'USB
    toutes les 2 s jusqu'à retrouver le lien
- **Options rapides** — navigation :
  - **A** = suivant (item de menu suivant, page d'infos suivante)
  - **B** = retour (accueil)
  - **A + B en même temps** = valider (le combo est reconnu comme un seul
    appui, fenêtre de 250 ms : fini les sélections déclenchées par erreur
    quand on appuyait A puis B)
  - depuis l'accueil, **A** (ou B, ou A+B) ouvre le menu :
  1. *Fermer* — retour à l'accueil
  2. *Voir les tâches* — nombre de tâches en attente + la première (10 s)
  3. *Allumer le PC* — danse USB complète (voir plus bas)
  4. *Éteindre le PC* — appui de 6 s, **demande une confirmation**
     (« Confirmer : A+B » pendant 6 s)
  5. *Infos supp.* — CPU/RAM/uptime, températures, qualité de connexion
     radio et nombre de paquets reçus (A = page suivante, B = retour)
- Le **logo touché** (ou n'importe quel bouton) rallume le rétroéclairage,
  qui s'éteint tout seul après 5 min. Le menu se referme tout seul après
  30 s (20 s pour les infos).
- Une seule boucle du programme accède au LCD et elle ne réécrit que les
  caractères qui changent (ré-écriture complète seulement après un
  `LcdInit`) : plus d'écran figé par des écritures concurrentes.
- Les textes du LCD sont sans accents (jeu de caractères de l'écran).

### Le problème USB et la « danse USB » (important)

Un port USB d'un PC **éteint** ne fournit **que du courant** : la micro:bit
s'allume mais ne se présente pas sur le bus (`lsblk` ne montre aucun `ttyACM`
ni `ttyUSB`). Et quand on allume le PC ensuite, la micro:bit **reste
invisible** : elle ne se présente pas toute seule, il faut la
**ré-initialiser** pour que l'USB s'énumère.

D'où la « danse USB » automatique :

1. Au démarrage (ou avant une tâche, ou un allumage), si le daemon ne répond
   pas, la micro:bit tente d'abord de joindre **l'autre micro:bit par radio**.
2. **Radio injoignable** → elle ne fait rien et affiche
   `Allumez le PC avant micro:bit` (les tâches planifiées suivent la même
   règle : rien ne se lance sans l'autre micro:bit).
3. **Radio OK** → elle lui confie son intention (la **mémoire**, valable
   15 min) : `S` = synchronisation de l'heure, `A` = allumage manuel,
   `T|cmd` = exécuter une tâche. Puis elle allume le PC (impulsion 1 s).
4. Elle attend la fin du boot (35 s). Si le daemon répond, c'est fini.
5. Sinon : elle interroge la mémoire par radio. Si la mémoire confirme
   qu'elle était en train de booter, elle **ne rallume pas le PC** : elle se
   ré-initialise (`control.reset`) après 5 s, et après chaque reset elle
   retrouve son rôle grâce à la mémoire — jusqu'à ce que l'USB s'énumère
   et que le daemon réponde. Ensuite elle finit ce qu'elle avait mémorisé
   (synchro + arrêt du PC, ou exécution de la tâche).

Le daemon (`daemon.py`) suit le mouvement : il réessaie la détection du port
toutes les 5 s (le port n'existe pas tant que la micro:bit n'est pas
énumérée) et rouvre le port série après plus de 25 s de silence (une
ré-initialisation de la micro:bit rend l'ancien descripteur inutilisable).

### Mise à l'heure au démarrage de la micro:bit

Au démarrage de la micro:bit de la tour (reflash, changement de piles,
coupure d'alimentation...) :

1. **PC déjà allumé** → elle n'y touche pas.
2. **PC éteint, télécommande joignable** → danse USB ci-dessus (allumage
   uniquement pour se synchroniser : le daemon envoie l'heure dès son
   démarrage).
3. **PC éteint, télécommande injoignable** → message
   `Allumez le PC avant micro:bit`, rien d'autre.
4. Une fois l'heure reçue :
   - une **tâche est prévue dans les 5 minutes** → le PC reste allumé et la
     tâche est exécutée à l'heure prévue ;
   - **sinon** → arrêt propre (`HALT`) ; si `poweroff` n'est pas autorisé
     (sudoers, voir GUIDE-AUTOSTART-ANTIX.md), la micro:bit force
     l'extinction au bout de 90 s.

Le LCD affiche `Allumage du PC`, `Reinitialisation` / `micro:bit USB`
(pendant la danse), `SYNCHRO OK`, puis `TACHE:...` le cas échéant.

### Depuis le PC

- **Allumer / éteindre depuis le PC** : boutons de l'onglet *Alimentation*.
  La micro:bit détecte automatiquement la fin du démarrage (elle « sonde »
  l'USB jusqu'à ce que le daemon réponde) et le LCD passe à `PC allume`.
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
