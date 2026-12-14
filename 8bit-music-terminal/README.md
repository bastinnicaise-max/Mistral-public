# 8-BIT MUSIC MAKER — terminal

Version **100 % terminal et clavier** de l'éditeur du projet Scratch « 8-Bit Music Maker ».
Même grille que le projet (24 lignes × 32 colonnes par page, 1 colonne = 1/4 de temps, 2 mesures
4/4 par page), mêmes 5 formes de son combinables (pulse 12,5 / 25 / 50 %, triangle, bruit),
mêmes codes (ancien format et format compact 1 ligne) — et **tes vrais sons** pour jouer.

Fichiers :

- `music_tui.py` — l'éditeur terminal (Python 3, aucune librairie externe)
- `pack_sounds.py` — compresse ton dossier de sons en `sounds.pak` (pour la disquette)
- `sb3_music_codec.py` — le codec (ouvrir/enregistrer/convertir les codes, MIDI ↔ code)

## Lancer

```bash
python3 music_tui.py                                 # sounds.pak à côté du script s'il existe
python3 music_tui.py --pak sounds.pak
python3 music_tui.py --sounds "~/Téléchargements/Sons musique scratch backup"
python3 music_tui.py --open chanson_compact.txt      # charger un code directement
python3 music_tui.py --silent                        # édition sans audio
```

Audio : le mix 8 bits est envoyé à `pacat` (PulseAudio), sinon `aplay` (ALSA — avec un
petit tampon imposé, sinon ALSA attend ~500 ms avant de jouer et les premières notes
sortent en retard), sinon `play` (SoX), sinon `ffplay`. Si un lecteur meurt (périphérique
occupé…), le suivant prend le relais et une nouvelle tentative a lieu toutes les 3 s —
le message d'état le signale. `--audio aplay` force un lecteur. Sans aucun des quatre,
mode muet (tout le reste marche).
Les `.wav` du dossier sont lus directement (8 ou 16 bits, mono ou stéréo, tout taux) ;
pas besoin de les convertir, sauf pour la disquette.

Fenêtre : **80 × 30 minimum**.

## Touches

| Touche | Action |
| --- | --- |
| `←↓↑→` (ou `h j k l`) | déplacer le curseur |
| `1`-`5` | forme : pulse 12,5 % / 25 % / 50 % / triangle / bruit |
| `ENTRÉE` | poser ou retirer la forme sur la cellule |
| `x` / `X` | effacer la forme / vider la cellule |
| `ESPACE` | lecture / stop (le curseur lumineux suit la colonne) |
| `,` `.` ou `PgUp`/`PgDn` | page précédente / suivante |
| `+` / `-` | ajouter / supprimer une page |
| `b` | BPM (100-400) |
| `L` | boucle (le bit du code) |
| `r` | passages (lecture et export WAV, comme « Passages » dans l'interface web) |
| `v` / `n` | écouter la ligne / écoute auto au déplacement du curseur |
| `o` | navigateur de fichiers compatibles du dossier courant : codes `.txt` (compact/ancien), `.mid`, sons `.pak` — `↑↓` choisir, `ENTRÉE` ouvrir (un `.pak` sélectionné change les sons à chaud), `d` changer de dossier, `t` taper un chemin, `ÉCHAP` annuler |
| `s` / `S` | enregistrer le code compact / l'ancien format |
| `e` | exporter en WAV (volume 50 % comme Scratch, rejeu d'un son = coupe) |
| `c` | voir le code compact — `y` le copier (presse-papiers du terminal, OSC 52) |
| `?` | aide · `q` quitter |

Affichage d'une cellule : `░ ▒ ▓` = pulse 12,5 / 25 / 50 % · `≈` = triangle (une octave plus bas)
· `≡` = bruit (lignes 8 à 23 seulement, comme dans le projet) · `✕` = triangle + bruit.

## La disquette DD (720 Ko)

1. Compresse tes sons une bonne fois pour toutes :
   ```bash
   python3 pack_sounds.py "~/Téléchargements/Sons musique scratch backup"
   ```
   → `sounds.pak` : mono 8 bits, 11025 Hz, deflate. Les `silent*.wav` et les échantillons
   vides sont ignorés. Le script affiche la taille totale et le verdict « disquette DD ».
2. Copie sur la disquette : `music_tui.py`, `pack_sounds.py`, `sb3_music_codec.py`
   et `sounds.pak`. Il reste de la marge ; si ça déborde, relance avec `--rate 8000`.

Sur la machine de la disquette, il faut juste Python 3 (et `aplay`, `pacat` ou `play`
pour entendre quelque chose).

## Le format de code

C'est celui du projet Scratch, inchangé — un code fait dans l'interface web se charge ici
et inversement. La ligne compacte (`~...`) fait 20 à 50 fois moins que l'ancien format et
passe dans le sélecteur de fichiers de Scratch. `sb3_music_codec.py` reste utilisable seul :

```bash
python3 sb3_music_codec.py check chanson_compact.txt
python3 sb3_music_codec.py code2midi chanson_compact.txt -o chanson.mid   # mido requis
python3 sb3_music_codec.py render chanson_compact.txt -o chanson.mp3 --sounds "<dossier>"
```
