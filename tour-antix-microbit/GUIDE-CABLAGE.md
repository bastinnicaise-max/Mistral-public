# Guide de câblage de la micro:bit « TOUR »

## Matériel

- 1 micro:bit V2 (celle de la tour)
- 1 module relais 1 canal compatible **3,3 V** (optocouplé, déclenchement
  « low level » ou « high level » selon le modèle — voir plus bas)
- 1 écran **LCD 1602 avec interface I2C** (backpack PCF8574)
- 1 pack pile 2×AAA officiel micro:bit **ou** un chargeur USB dédié
  (voir « Alimentation », important pour les tâches planifiées)
- Du fil, et l'accès aux broches du connecteur du bouton power de la carte mère

## 1. Relais → bouton power de la tour

Le relais **remplace votre doigt** : il court-circuite momentanément les deux
broches du connecteur « PWR BTN » de la carte mère (celui du bouton du panneau
avant), **exactement comme un appui sur le bouton**.

```
Carte mère (connecteur panneau avant)        micro:bit
 ┌─────────────┐
 │ PWR BTN + ──┼──── COM  ──┐
 │ PWR BTN − ──┼──── NO   ──┤   module relais
 └─────────────┘            │        │ IN ─────── P1 (broche 15)
                            │        │ VCC ───── 3V3 (ou 5V si le module l'exige)
                            │        │ GND ───── GND
```

- **NO/COM** (contact sec) : à brancher **en parallèle** sur les deux broches
  du bouton power (peu importe le sens, c'est un simple contact).
- **IN** : `P1` du micro:bit (le programme utilise `PIN_RELAIS = P1`).
  Les boutons de la micro:bit servent au menu LCD (A = ouvrir/suivant,
  B = valider) : pour tester le relais, ouvrez le menu avec A et choisissez
  « Allumer le PC » ou « Eteindre le PC » (confirmation demandée).
- **VCC/GND** du module relais : alimentés par la micro:bit. Si votre module
  n'est pas assez sensible en 3,3 V, alimentez-le en 5 V (broche USB d'un
  hub, ou sortie 5 V d'un chargeur) **en gardant la masse commune (GND) avec
  la micro:bit**, et laissez `IN` piloté par `P1` (ajoutez un transistor
  NPN 2N2222 + résistance 1 kΩ si le module exige un vrai niveau 5 V).
- Si votre module est à **logique inversée** (le relais colle quand `IN` est
  à 0) : passez `RELAIS_INVERSE = true` en tête de `tour_main.ts`.

⚠️ **Testez avec le bouton A de la micro:bit** (impulsion 1 s) : le relais
doit « cliquer » et la tour s'allumer. Bouton B = appui de 6 s (extinction
forcée). Vérifiez d'abord que rien d'important ne tourne.

⚠️ Ne branchez **jamais** le 5 V ou le 3,3 V sur les broches NO/COM : ce sont
un simple interrupteur, aucune alimentation ne doit y passer.

## 2. LCD I2C 16×2

```
LCD I2C (PCF8574)      micro:bit
VCC ─────────────────  3V3 (ou 5V selon l'écran, la plupart acceptent 5 V)
GND ─────────────────  GND
SDA ─────────────────  broche 20 (SDA)
SCL ─────────────────  broche 19 (SCL)
```

Adresse : le programme utilise `I2C_LCD1602.LcdInit(0)` = **détection
automatique** (39 pour PCF8574, 63 pour PCF8574A). Affichage :

- **Accueil** : état du PC (`PC allume`, `PC eteint`, `En cours` /
  `d'allumage...`), heure, puis en alternance CPU % / RAM % et qualité radio
  / prochaine tâche (les stats viennent du daemon toutes les 15 s).
- **Options rapides** (bouton A) : voir les tâches, allumer / éteindre le PC
  (avec confirmation), infos supplémentaires (températures, uptime,
  connexion radio).
- **Rétroéclairage** : éteint après 5 min, rallumé par un appui sur A, B ou
  le logo (capacitif, sous la carte).

## 3. Alimentation de la micro:bit de la tour — IMPORTANT

Le programme de planification doit tourner **même quand la tour est éteinte**.
Or un port USB d'une tour éteinte n'est pas toujours alimenté (certains
chipsets gardent le +5 V veille, d'autres non).

**Solution fiable** : branchez le câble USB (données + alimentation) à la
tour **et** un pack pile 2×AAA sur la prise JST de la micro:bit. La micro:bit
vit alors sur les piles quand la tour est éteinte, et continue de :

- garder l'heure (synchronisée par le daemon ou par le PC),
- déclencher les tâches planifiées (allumage + commande),
- répondre à la radio (allumage/extinction à distance).

Le pack pile officiel (2×AAA) est recommandé. Changez les piles de temps en
temps : avec des piles neuves, la micro:bit tient plusieurs jours.

> Alternative : alimenter la micro:bit par un simple chargeur USB mural à la
> place des piles. Elle restera allumée en permanence (et le LCD aussi).

## 4. Récapitulatif des broches micro:bit V2

| Fonction | Broche | Connecteur edge |
|---|---|---|
| Relais (bouton power) | P1 | 15 |
| LCD SDA | P20/SDA | 20 |
| LCD SCL | P19/SCL | 19 |
| 3,3 V | 3V3 | 1 (coin) |
| Masse | GND | 2 et 21 |
| Alimentation USB | — | prise USB micro-B (données + 5 V) |
| Pack pile | — | prise JST blanche |

## 5. Dépannage

| Symptôme | Piste |
|---|---|
| Le relais colle en permanence | Module à logique inversée → `RELAIS_INVERSE = true` |
| L'allumage ne fait rien | Mauvaises broches NO/COM ; testez en court-circuitant les deux broches du connecteur avec un tournevis, ou via le menu (A → Allumer le PC) |
| LCD vide | Réglage du potentiomètre de contraste à l'arrière du module ; vérifiez SDA/SCL |
| LCD illisible en 3,3 V | Alimentez l'écran en 5 V (GND commun) |
| La micro:bit de la tour s'éteint quand la tour est éteinte | Pas de piles / pas de chargeur → see section 3 |
| Caractères bizarres sur une ligne | L'écran n'a pas été initialisé (son 5 V est arrivé après le démarrage de la micro:bit, ou micro-coupure). Appuyez sur un bouton : le programme ré-initialise l'écran (aussi toutes les 60 s automatiquement, et 1 s après chaque impulsion du relais). Si ça revient souvent : alimentez l'écran en 5 V stable (masse commune), raccourcissez les fils SDA/SCL, vérifiez le potentiomètre de contraste |
| Le LCD plante quand le relais colle | L'appel de courant de la bobine du relais creuse l'alimentation. Le programme ré-initialise l'écran 1 s après le relâchement du relais ; pour supprimer le problème à la source, alimentez la bobine du relais en 5 V (masse commune) et/ou ajoutez un condensateur 100–470 µF entre VCC et GND de l'écran |
| « RADIO PERDU » sur le LCD | Rapprochez les micro:bits, éloignez-les du Wi-Fi/USB3, vérifiez le même `GROUPE_RADIO` |
