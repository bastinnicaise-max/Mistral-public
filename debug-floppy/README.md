# debug-floppy — diagnostic du lecteur de disquettes (tour antiX 32 bits)

La tour antiX refuse de monter les disquettes (`mount` renvoie vers `dmesg`).
Ce script fait tout le diagnostic d'un coup et écrit un rapport complet dans
un fichier, à renvoyer dans la conversation.

## Utilisation

Sur la tour, avec une disquette à l'intérieur :

```bash
sudo bash debug_floppy.sh
```

(le script se relance tout seul sous bash s'il est lancé avec `sh`)

## Ce qu'il fait — 100 % lecture seule

1. **Système** — version d'antiX, noyau, architecture, lignes `dmesg` floppies *avant* test
2. **Module noyau** — `lsmod`, `modprobe floppy`, `/proc/devices`, paramètres du module
3. **Nœuds `/dev/fd*`** — existence, recréation de `/dev/fd0` si disparu, `udevadm info`
4. **Contrôleur** — IRQ 6 dans `/proc/interrupts`, ports `0x03f0-0x03f7` dans `/proc/ioports`, `/sys/block/fd*`
5. **Lecture brute** — `dd` du premier secteur puis de 2 pistes sur chaque `/dev/fd[0-3]`, affichage hexadécimal et `file -s`
6. **fdutils** — `floppycontrol`/`setfdprm`, y compris réessai en géométrie 720 Ko (disquette DD dans lecteur HD)
7. **Montages** — essais en lecture seule avec `auto`, `vfat`, `msdos`, `ext2`, `minix` ; c'est là que les erreurs de `dmesg` apparaissent
8. **mtools** — `mdir -i /dev/fd0 ::` (lecture sans montage)

Le script ne formate rien, n'écrit jamais sur la disquette et ne touche pas au
NAS (pas d'extinction ni de redémarrage). Les montages d'essai sont faits en
`-o ro` puis démontés.

## Le verdict final : `verdict_floppy.py`

Quand le diagnostic initial reste bloqué (lecteur vu mais tout échoue), ce
script Python parle au contrôleur de disquette **en commandes brutes** et rend
un verdict clair :

```bash
sudo setfdprm -p /dev/fd0 1440/1440 && sudo floppycontrol --broken_dcl && sudo python3 verdict_floppy.py
```

1. **ST3** (`SENSE DRIVE STATUS`) : le lecteur voit-il une disquette (RDY) ? croit-il qu'elle est protégée en écriture (WP) ? le capteur piste 0 répond-il (T0) ?
2. **Recalibrage + seek piste 79** : la mécanique parcourt-elle tout le disque (PCN) ?
3. **READ ID** sur 4 emplacements : y a-t-il des marques formatées sur le média, et sinon pourquoi exactement (« missing address mark » = disquette vierge, « no data »…)
4. **Test d'écriture** : formatage de la piste 0 en 1440 Ko **puis en 720 Ko** (un lecteur/modèle DD-only explique 100 % d'échecs en HD)
5. **Communication** : compteur d'interruptions IRQ6 avant/après, commandes brutes acceptées/refusées
6. **Verdict** : opérationnel en 1.44, opérationnel en 720 seul, protection en écriture bloquante, mécanique OK mais écriture HS, ou lecteur muet

Rapport aussi enregistré dans `/root/floppy-verdict-report.txt`.

## Le rapport

Tout ce qui s'affiche est enregistré dans :

```
/root/floppy-debug-report-AAAAMMJJ-HHMMSS.txt
```

Le chemin exact est rappelé à la fin. Envoyez ce fichier tel quel dans la
conversation : il contient les erreurs `dmesg`, les codes d'échec de chaque
montage et une analyse finale avec des pistes (BIOS, câble, têtes sales,
disquette 720 Ko, lecteur HS…).

## Pour aller plus loin (optionnel)

```bash
apt install fdutils mtools
```

puis relancer le script : les sections 6 et 8 deviennent actives.
