# Mistral-public

Dépôt personnel : fichiers et projets issus de mes conversations avec Mistral IA.

## Contenu

- `beep-snake/` — BEEP SNAKE, un jeu de serpent dans le terminal (couleurs ANSI + haut-parleur interne via `beep`)
- `nas-antix-esp32/` — NAS « cloud » sur vieille tour antiX 32 bits, avec réveil/extinction automatiques pilotés par un ESP32-S3 (relais sur le bouton power), quotas, galerie média et tâches ffmpeg
- `sterkverb/` — STERK!VERB
- `Download.py` — Téléchargeur multi-sources yt-dlp (voir section ci-dessous)

## Download.py — Téléchargeur multi-sources yt-dlp

Script qui analyse une page contenant des tableaux JavaScript de liens vidéo
(epsAS, sibnet, vidmoly, ...), détecte les numéros d'épisodes puis les
télécharge avec yt-dlp en essayant chaque source dans l'ordre jusqu'à réussite.

### Prérequis

```bash
pip install requests yt-dlp
```

Pour l'interface graphique : tkinter (inclus avec Python sur Windows ;
sur Linux : `sudo apt install python3-tk`).

### Utilisation

Interface graphique (par défaut quand tkinter est disponible) :

```bash
python Download.py
```

Mode console interactif (interface graphique désactivée) :

```bash
python Download.py --cli
```

Mode console non interactif :

```bash
python Download.py --cli --url "https://..." --dest "épisodes" --episodes "225,227-369"
```

Analyser un fichier local (code source JS/HTML copié depuis le navigateur,
« view-source: », ...) au lieu d'une URL :

```bash
python Download.py --cli --fichier page.js
```

En interface graphique, le champ lien accepte aussi un fichier et le bouton
« Fichier… » ouvre un sélecteur.

Options :

| Option | Description |
|---|---|
| `--cli`, `--no-gui` | Désactive l'interface graphique, force le mode console |
| `--gui` | Force l'interface graphique (retour au mode console si tkinter manque) |
| `--url`, `--dest`, `--episodes` | Pré-remplit le mode console |
| `--episodes all` | Télécharge tous les épisodes disponibles (« tout »/« tous » acceptés ; marche aussi en GUI) |
| `--fichier`, `--file` | Analyse un fichier local (.js/.html/.txt) au lieu d'une URL |
| `--debut`, `--fin` | Numéros de premier/dernier épisode quand la numérotation doit être précisée |
| `--max-retries N` | Limite le nombre de tentatives par épisode (défaut : illimité, avec 10 min d'attente entre chaque) |

En mode graphique : graphique de la vitesse sur les 60 dernières secondes
(présent à droite, infobulle au survol), barre de progression de la vidéo en
cours avec taille finale et ETA, et barre globale des épisodes terminés.

### Appel depuis un autre script

Avec `--cli` : si tous les paramètres nécessaires sont fournis, le script
démarre immédiatement, sans aucune question. Code retour : 0 si tout a
réussi, 1 si au moins un épisode a échoué.

Sans `--cli` (si tkinter est disponible) : la fenêtre s'ouvre avec les
champs déjà remplis depuis les paramètres (fichier/url, dossier, épisodes,
début, fin) et l'analyse de la source est lancée automatiquement — un clic
sur « Télécharger » suffit ensuite.

```bash
# Fichier fourni, dossier fourni, tous les épisodes (numérotation auto via epsAS)
python Download.py --cli --fichier page.js --dest /chemin/épisodes --episodes all

# Numérotation à préciser : épisode de départ fourni
python Download.py --cli --fichier page.js --dest /chemin/épisodes --debut 100 --episodes all

# Numérotation début/fin fournie
python Download.py --cli --url "https://..." --dest /chemin/épisodes --debut 225 --fin 369
```

Depuis Python :

```python
import subprocess

proc = subprocess.run([
    "python", "Download.py", "--cli",
    "--fichier", "page.js",
    "--dest", "/chemin/épisodes",
    "--debut", "100",
    "--episodes", "all",
    "--max-retries", "3",
])
if proc.returncode != 0:
    print("Au moins un épisode a échoué")
```

### Corrections par rapport à la version d'origine

- Plage de fin corrigée : « début 225, fin 369 » donnait `range(225, 594)` au lieu de `225..369`.
- Priorité sibnet réellement détectée (l'ancien code prenait la dernière liste quand sibnet était absent).
- Gestion des erreurs réseau (timeout, User-Agent, encodage de la page) et des sélections invalides.
- Détection de yt-dlp (PATH ou `python -m yt_dlp`) avec message clair s'il est absent.
- Retry infini transformé en option `--max-retries`, avec bouton « Arrêter » en mode graphique.
- Encodage UTF-8 forcé dans la console Windows (accents).
