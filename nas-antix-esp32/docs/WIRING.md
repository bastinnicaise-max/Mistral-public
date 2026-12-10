# Câblage — ESP32-S3 + relais + bouton power du PC

## Principe

Le relais agit comme un **contact sec** (interrupteur) branché **en parallèle** sur le
bouton d'allumage de la tour. Quand l'ESP32 l'active, c'est exactement comme si
quelqu'un appuyait sur le bouton : le PC démarre. Le bouton physique continue de
fonctionner normalement.

```
   Carte mère (header panneau avant, F_PANEL)
   ┌───────────────────────────┐
   │  PWR_BTN+ ────┬────────── │
   │               │  (relais) │        Module relais 5 V
   │  PWR_BTN− ────┼────────── │        ┌──────────────┐
   └───────────────┼───────────┘        │  COM ────────┼── vers PWR_BTN+
                   │                    │  NO  ────────┼── vers PWR_BTN−
                   └── COM/NO du relais │  VCC ────────┼── ESP32 5V (VIN)
                                        │  GND ────────┼── ESP32 GND
                                        │  IN  ────────┼── ESP32 GPIO 5
                                        └──────────────┘
```

## Branches une par une

| Relais (module 5 V) | Vers quoi | Remarque |
|---|---|---|
| **VCC** | ESP32 **5V** (pin `VIN`/`5V`) | La bobine du relais est alimentée par l'USB. Un module avec optocoupleur/transistor est recommandé (c'est le cas des modules bleus classiques à 2-3 €). |
| **GND** | ESP32 **GND** | Masse commune ESP32/relais. |
| **IN** | ESP32 **GPIO 5** | Configurable dans `esp32/include/config.h` (`RELAY_PIN`). Ajoutez une **résistance 10 kΩ entre IN et GND** (voir « Pourquoi le pull-down »). |
| **COM** | Une des 2 broches **PWR_BTN** du header F_PANEL de la carte mère | Aucune polarité : le contact sec ne dépend pas du sens. |
| **NO** (Normally Open) | L'autre broche **PWR_BTN** | Utiliser **NO**, pas NC ! (NC maintiendrait le bouton « appuyé » en permanence.) |

Le fil du bouton power d'origine peut rester branché sur le header : le bouton et le
relais sont simplement en parallèle.

## Pins de l'ESP32-S3-DevKitC-1 à éviter

| GPIO | Raison |
|---|---|
| 0, 3, 45, 46 | Pins de strapping (boot) |
| 19, 20 | USB |
| 26–32 | Flash SPI |
| 35, 36, 37 | **Réservés par la PSRAM octale du N16R8** — ne jamais s'en servir |
| 43, 44 | UART0 (console série) |

**GPIO 5** est libre et sûr. La LED RGB intégrée (GPIO 48) sert d'indicateur :
allumée = PC détecté en ligne.

## Points d'attention

1. **Relais à contact sec obligatoire** : le module doit être du type « 1 canal
   5 V avec sortie relais électromécanique » (bornes COM/NO/NC visibles). Un
   simple module à transistor sans relais ne peut pas simuler le bouton.
2. **Contact NO + pull-down** : le firmware pilote le module en logique
   **active haut** (`RELAY_ACTIVE_LOW 0` dans `config.h`) : au repos, IN est à
   LOW, le relais est relâché, le contact NO est ouvert — aucun appui. Si le
   PC démarre dès que l'ESP32 est alimenté, vérifiez la résistance 10 kΩ
   IN↔GND et que vous êtes bien sur NO (pas NC).

## Pourquoi le pull-down (10 kΩ entre IN et GND)

Pendant un flash USB, une mise à jour du firmware, ou simplement entre le
moment où la carte s'alimente et le début du programme, GPIO 5 est **en
haute impédance** (broche flottante). Sans pull-down, elle peut flotter vers
HIGH : le relais s'enclencherait et "appuierait" sur le bouton power au pire
moment (pendant le flash ou au boot). La résistance tire IN vers LOW en
permanence quand la broche n'est pas pilotée : le relais reste relâché. Le
contact NO garantit en plus qu'un relâchement = circuit ouvert = aucun appui :
la sécurité est doublée.
3. **Durée d'appui** : impulsion de 600 ms pour allumer (`PRESS_MS`), 6 s
   maintenues pour l'arrêt forcé (`HOLD_MS`). Réglables dans `config.h`.
4. Éteindre le PC **manuellement** reste possible avec le bouton d'origine ou
   depuis l'interface (arrêt propre = le serveur termine ses tâches puis
   s'éteint tout seul ; le relais n'appuie jamais quand le PC tourne, sauf arrêt
   forcé explicite par l'admin).
5. Isolation : le relais sépare électriquement l'ESP32 de la carte mère —
   aucun risque pour cette dernière, même en cas d'erreur de câblage sur la
   partie VCC/GND/IN.
