# STERK!VERB

Révise tes verbes irréguliers néerlandais, 100% terminal, 100% clavier,
sons 100% haut-parleur interne (`beep`).

## Lancement

```bash
python3 sterkverb.py
```

Python 3 uniquement, aucune librairie externe (tour 32 bits OK).

## Son

```bash
sudo apt install beep
sudo modprobe pcspkr
```

Sans `beep`, le jeu fonctionne quand même avec un simple bip système de secours.
Sur certaines tours, lancer avec `sudo` (ou donner les droits sur le pcspkr)
est nécessaire pour entendre les bips.

## Touches

| Touche | Action |
|---|---|
| `←→` | choisir une colonne (en jeu) |
| `↑↓` | naviguer (menu, éditeur) — `↓` va au bouton FINI |
| `ENTRÉE` | valider / remplir une colonne |
| `TAB` | colonne vide suivante |
| `RETOUR` | effacer |
| `ÉCHAP` | annuler / retour |
| `M` | musique on/off |

Les touches de ces barres d'aide **s'allument** brièvement quand tu les
enfonce, et changer de sélection dans les menus déclenche une petite
animation de focus (flash + éclats + balayage).

## Règles

- 10 verbes par partie, 5 colonnes : INFINITIEF, VERLEDEN IK, VERLEDEN WIJ,
  VOLTOOID DW., FRANÇAIS — une seule est remplie, à toi de compléter le reste
  (les colonnes vides sont tolérées : ENTRÉE deux fois sur FINI pour valider).
- 100 pts par colonne juste, +150 si le verbe est parfait,
  combo jusqu'à ×3 en enchaînant les verbes parfaits,
  bonus temps et bonus verbes parfaits en fin de partie.
- Presque juste, ça compte : une lettre fausse rapporte 30 pts sur la
  colonne (marque `≈` dorée), deux lettres inversées 20 pts, deux lettres
  fausses 10 pts — au-delà, rien.
- Bonus temps étalé : il descend en ligne droite de 1500 à 0 sur les
  8 premières minutes de partie (plus besoin de courir pour en avoir).
- Meilleur score et points cumulés sauvegardés (`sterkverb_record.json`).

## Réponses multiples et notes

- Dans l'éditeur, sépare les réponses acceptées par des virgules :
  `geslagen, geslagen` — toute variante est acceptée (`/` marche aussi).
- Le champ `NOTE (fac.)` ajoute une description courte qui n'apparaît que
  quand le français est la case révélée (pour distinguer `kunnen` capacité
  de `mogen` permission) et au comptage des scores.
- Un mot (ou une note) trop long pour la case défile au lieu d'être coupé.

## Statistiques

Le menu d'accueil a une entrée `✦ STATS` : grade et points cumulés, record,
nombre de parties, précision globale, mots vus / maîtrisés (avec barre de
progression), et le top 10 des mots les plus difficiles et des plus faciles,
triés par taux de réussite. `ÉCHAP` ou `ENTRÉE` pour revenir.

## Musique

Trois pistes au PC-speaker : calme sur l'accueil, concentrée dans l'éditeur,
énergique en jeu. Le changement de piste se fait à la frontière d'une mesure :
la boucle ne se coupe jamais en plein phrase.

## Grades

Tes points s'accumulent de partie en partie : Novice, Apprenti, Compagnon,
Chevalier, Vétéran, Maître, Mage, Légende. Le grade actuel s'affiche sur
l'accueil, et une montée de grade est fêtée en fin de partie.

## Mode difficile

`MODE : DIFFICILE` dans le menu. Le jeu pioche en priorité (aléatoirement)
les 10 mots sur lesquels tu as eu le plus de fautes dans toutes tes parties.
Un mot difficile rapporte le double de points ; réponds juste 3 fois de suite
pour le maîtriser : bonus +150 et il quitte la liste des difficiles.
Le mode normal ne retire aucun mot.
