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
| `↑↓` | naviguer (menu, éditeur) |
| `ENTRÉE` | valider / remplir une colonne |
| `TAB` | colonne vide suivante |
| `RETOUR` | effacer |
| `ÉCHAP` | annuler / retour |
| `M` | musique on/off |

## Règles

- 10 verbes par partie, 5 colonnes : INFINITIEF, VERLEDEN IK, VERLEDEN WIJ,
  VOLTOOID DW., FRANÇAIS — une seule est remplie, à toi de compléter le reste.
- 100 pts par colonne juste, +150 si le verbe est parfait,
  combo jusqu'à ×3 en enchaînant les verbes parfaits,
  bonus temps et bonus verbes parfaits en fin de partie.
- Meilleur score sauvegardé (`sterkverb_record.json`).

## Éditeur de verbes

`GÉRER LES VERBES` depuis l'accueil : `A` ajouter, `ENTRÉE` modifier,
`S` supprimer. Sauvegarde automatique dans `sterkverb_verbes.json`
(50 verbes fournis par défaut).
