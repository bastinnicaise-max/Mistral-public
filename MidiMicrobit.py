#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MIDI -> micro:bit  (cœur + version en ligne de commande)
=========================================================

Ce fichier contient :
  - la lecture / analyse du MIDI
  - la répartition des notes sur les micro:bit (mélodie) et des frappes
    de percussion sur les micro:bit batterie
  - le protocole série
  - une interface en ligne de commande

L'interface graphique (MidiMicrobit_gui.py) importe ce fichier :
garde les deux dans le même dossier.

Types de micro:bit (détectés avec la réponse au PING) :
  PONG      -> micro:bit "mélodie"     (programme MIDI.hex)
  BATTERIE  -> micro:bit "batterie"    (programme percu.hex)

Flash : le script peut copier MIDI.hex ou percu.hex sur les micro:bit
(lecteur USB "MICROBIT"). Place les .hex dans le même dossier que le script.
Les musiques (.mid) du dossier courant sont listées automatiquement.

Usage CLI :
    python3 MidiMicrobit.py
    python3 MidiMicrobit.py musique.mid
    python3 MidiMicrobit.py musique.mid COM3 COM4 COM5     (ports explicites)

Dépendances : pip install mido pyserial
"""

import getpass
import hashlib
import io
import os
import re
import shutil
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path



# ============================================================
# DÉPENDANCES : installation automatique au premier lancement
# ============================================================

REQUIRED_PACKAGES = (("mido", "mido"), ("serial", "pyserial"))      # (module, paquet pip)


def ensure_dependencies():
    """
    Installe avec pip les modules qui manquent (mido, pyserial), puis continue.
    Si l'installation est impossible, explique quoi faire et quitte.
    """

    import importlib
    import importlib.util
    import subprocess

    missing = [pip for mod, pip in REQUIRED_PACKAGES if importlib.util.find_spec(mod) is None]

    if not missing:
        return

    print(f"Modules manquants : {', '.join(missing)}. Installation automatique…", flush=True)

    base = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *missing]
    attempts = [base, base + ["--user"], base + ["--break-system-packages"],
                base + ["--user", "--break-system-packages"]]
    error = ""

    for cmd in attempts:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError) as e:
            error = str(e)
            continue

        if result.returncode == 0:
            importlib.invalidate_caches()

            if all(importlib.util.find_spec(mod) is not None for mod, _ in REQUIRED_PACKAGES):
                print("Installation terminée.", flush=True)
                return

        error = (result.stderr or result.stdout or "").strip().splitlines()[-1:] or [""]
        error = error[0]

    print(f"Installation automatique impossible ({error}).\n"
          f"Installe-les à la main :  {sys.executable} -m pip install {' '.join(missing)}",
          file=sys.stderr)
    sys.exit(1)


ensure_dependencies()

import mido
from mido.midifiles import midifiles as midi_files
import serial
import serial.tools.list_ports


# ============================================================
# CONFIGURATION
# ============================================================

BAUDRATE = 115200

# Taille d'une ligne de données envoyée au micro:bit (en caractères HEX).
# Volontairement petite pour ne pas saturer le buffer de réception.
BLOCK_CHARS = 18

# Mode radio (carte "hub", voir MidiHub_microbit.ts) : le hub distribue la musique aux autres
# cartes. Blocs de données envoyés au hub : multiple de 15 (= octets de données par paquet radio,
# PKT_DATA des .ts), donc 5 paquets par bloc. 75 octets = 150 caractères HEX par ligne série.
RADIO_BLOCK_BYTES = 75
HUB_START_DELAY_MS = 1500     # délai entre la commande de départ et le début de la musique
HUB_SCAN_TIMEOUT = 40.0       # durée maximale d'un appel général (s)

ACK_TIMEOUT = 2.0
MAX_RETRIES = 8

# Identifiant USB des micro:bit (DAPLink / ARM mbed).
MICROBIT_VID = 0x0D28

# Canal MIDI 10 (index 9) = batterie / percussions.
PERCUSSION_CHANNEL = 9

# Durée (ms) d'un son de batterie : pendant ce délai, un micro:bit batterie
# est considéré "occupé" après une frappe. Les frappes qui tombent dans cette
# fenêtre sont en concurrence : on garde la plus importante, les autres vont
# sur une autre carte batterie (s'il y en a une de libre) ou sont abandonnées.
# Réglable dans l'interface graphique ; mets la durée réelle de ton playDrum().
DRUM_BUSY_MS = 60

# Capacité d'un micro:bit : nombre d'octets de partition par carte.
#
# Un micro:bit n'a que quelques Ko de mémoire libre. Le programme MakeCode
# stocke la partition dans un Buffer de cette taille (MAX_SONG_BYTES dans les
# fichiers .ts : GARDE LES DEUX VALEURS IDENTIQUES).
#   - une note mélodique coûte 5 octets, +3 octets si elle est précédée d'un silence
#   - une frappe de batterie coûte 3 octets, +3 octets si elle est précédée d'un délai
# Avec 10 000 octets : environ 1 250 notes (avec silences) à 2 000 notes (collées).
# Si tu constates que tes cartes acceptent plus (ou moins), change cette valeur
# ET celle des deux .ts, puis reflashe.
MAX_BYTES_PER_BOARD = 10000

# Flash : dès que la copie d'un .hex est finie, on envoie des PING (sans attendre un
# délai fixe). On s'arrête dès que toutes les cartes répondent, ou après ce délai.
FLASH_PING_TIMEOUT = 10.0     # secondes : au-delà, message d'erreur si personne ne répond
FLASH_PING_INTERVAL = 0.4     # pause entre deux tours de PING
FLASH_PING_WAIT = 0.7         # attente de la réponse à chaque PING

# Familles d'instruments General MIDI (programme // 8), pour l'affichage.
GM_FAMILIES = [
    "Piano", "Percussions mélodiques", "Orgue", "Guitare", "Basse",
    "Cordes", "Ensemble", "Cuivres", "Anches", "Flûtes",
    "Synthé lead", "Synthé pad", "Effets synthé", "Instruments du monde",
    "Percussions", "Bruitages",
]


# ============================================================
# AFFICHAGE (console)
# ============================================================

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

if os.name == "nt":
    os.system("chcp 65001 >nul")  # console en UTF-8 (symboles █ ✔ ♪ …)

if USE_COLOR and os.name == "nt":
    os.system("")  # active les séquences ANSI sous Windows 10+


def paint(text, code):
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else str(text)


def bold(t):
    return paint(t, "1")


def dim(t):
    return paint(t, "2")


def green(t):
    return paint(t, "32")


def yellow(t):
    return paint(t, "33")


def red(t):
    return paint(t, "31")


def cyan(t):
    return paint(t, "36")


def say_ok(msg):
    print(f"  {green('✔')} {msg}")


def say_warn(msg):
    print(f"  {yellow('!')} {msg}")


def say_fail(msg):
    print(f"  {red('✘')} {msg}")


def say_info(msg):
    print(f"  {cyan('•')} {msg}")


def title(text):
    line = "─" * (len(text) + 4)
    print()
    print(cyan(f"┌{line}┐"))
    print(cyan("│") + f"  {bold(text)}  " + cyan("│"))
    print(cyan(f"└{line}┘"))


def section(text):
    print()
    print(bold(text))
    print(dim("─" * len(text)))


def fmt_time(seconds):
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}:{secs:02d}"


def fmt_size(n_bytes):
    if n_bytes < 1024:
        return f"{n_bytes} o"
    return f"{n_bytes / 1024:.1f} Ko"


def make_bar(fraction, width):
    fraction = max(0.0, min(1.0, fraction))
    filled = int(round(fraction * width))
    return "█" * filled + "░" * (width - filled)


def ask_yes_no(question, default=True):
    suffix = "[O/n]" if default else "[o/N]"

    while True:
        answer = input(f"  {question} {suffix} ").strip().lower()

        if not answer:
            return default
        if answer in ("o", "oui", "y", "yes"):
            return True
        if answer in ("n", "non", "no"):
            return False


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def natural_key(text):
    return [int(p) if p.isdigit() else p.lower()
            for p in re.split(r"(\d+)", text)]


# ============================================================
# DÉTECTION DES PORTS MICRO:BIT
# ============================================================

def find_microbits():
    """Retourne la liste triée des ports série qui ressemblent à un micro:bit."""

    found = []

    for p in serial.tools.list_ports.comports():
        text = " ".join([
            p.device or "",
            p.description or "",
            p.manufacturer or "",
            p.product or "",
        ]).lower()

        if (
            p.vid == MICROBIT_VID
            or any(k in text for k in ("micro:bit", "microbit", "mbed", "daplink"))
        ):
            found.append(p.device)

    devices = set(found)
    result = []

    for d in sorted(found, key=natural_key):
        # macOS : /dev/tty.xxx et /dev/cu.xxx désignent le même port.
        if d.startswith("/dev/tty.") and d.replace("/dev/tty.", "/dev/cu.", 1) in devices:
            continue

        if d not in result:
            result.append(d)

    return result


# ============================================================
# ANALYSE DU MIDI
# ============================================================

@dataclass
class MidiInfo:
    path: Path
    duration: float                      # secondes
    notes: list = field(default_factory=list)   # notes mélodiques
    hits: list = field(default_factory=list)    # frappes de percussion
    channels: dict = field(default_factory=dict)  # canal -> {"count", "label"}


def _collect_events(mid):
    """
    Convertit toutes les pistes en événements absolus en secondes :

        (temps, "on" | "off", note, velocity, canal)

    Les changements de tempo sont pris en compte. Retourne aussi les
    programmes (instruments) et noms de piste par canal.
    """

    ticks_per_beat = mid.ticks_per_beat

    # (tick, priorité, type, valeur1, valeur2, canal)
    # Priorité : tempo (0), off (1), on (2) : à un même tick, une note
    # est terminée avant que la suivante ne commence.
    raw = []
    programs = {}
    track_names = {}

    for track in mid.tracks:
        tick = 0
        current_name = None

        for msg in track:
            tick += msg.time

            if msg.type == "track_name":
                current_name = msg.name.strip() or None

            elif msg.type == "set_tempo":
                raw.append((tick, 0, "tempo", msg.tempo, 0, 0))

            elif msg.type == "program_change":
                programs.setdefault(msg.channel, msg.program)

            elif msg.type in ("note_on", "note_off"):
                channel = msg.channel

                if msg.type == "note_on" and msg.velocity > 0:
                    raw.append((tick, 2, "on", msg.note, msg.velocity, channel))
                    track_names.setdefault(channel, current_name)
                else:
                    raw.append((tick, 1, "off", msg.note, 0, channel))

    raw.sort(key=lambda e: (e[0], e[1]))

    events = []

    current_tick = 0
    current_time = 0.0
    tempo = 500000  # 120 BPM par défaut

    for tick, _prio, typ, a, b, channel in raw:

        current_time += (tick - current_tick) * tempo / 1_000_000 / ticks_per_beat
        current_tick = tick

        if typ == "tempo":
            tempo = a
        else:
            events.append((current_time, typ, a, b, channel))

    return events, programs, track_names


def build_notes(events):
    """Notes mélodiques (hors percussion) : {start, end, note, velocity, channel}."""

    notes = []
    active = {}

    def close(key, end):
        old = active.pop(key)

        if end > old["start"]:
            notes.append({
                "start": old["start"], "end": end, "note": key[1],
                "velocity": old["velocity"], "channel": key[0],
            })

    for t, typ, note, velocity, channel in events:

        if channel == PERCUSSION_CHANNEL:
            continue

        key = (channel, note)

        if typ == "on":
            if key in active:
                close(key, t)
            active[key] = {"start": t, "velocity": velocity}

        elif key in active:
            close(key, t)

    # Notes jamais terminées : fin du morceau.
    final_time = max((n["end"] for n in notes), default=0)

    for key in list(active):
        close(key, final_time)

    notes.sort(key=lambda n: (n["start"], n["note"]))

    return notes


def build_drum_hits(events):
    """Frappes de percussion : {time, note, velocity}. La durée n'a pas de sens."""

    hits = [
        {"time": t, "note": note, "velocity": velocity}
        for t, typ, note, velocity, channel in events
        if channel == PERCUSSION_CHANNEL and typ == "on"
    ]

    hits.sort(key=lambda h: h["time"])

    return hits


def describe_channel(channel, programs, track_names):
    if channel == PERCUSSION_CHANNEL:
        return "Canal 10 · Batterie / percussions"

    family = GM_FAMILIES[programs[channel] // 8] if channel in programs else "Instrument"
    name = track_names.get(channel)

    label = f"Canal {channel + 1} · {family}"

    if name:
        label += f" ({name})"

    return label


def _read_track_tolerant(infile):
    """Lit une piste bornée et indique si `end_of_track` est trouvé."""

    track = midi_files.MidiTrack()
    name, size = midi_files.read_chunk_header(infile)

    if name != b"MTrk":
        raise OSError("no MTrk header at start of track")

    end = infile.tell() + size
    last_status = None
    pending_delta = 0

    while infile.tell() < end:
        try:
            delta = midi_files.read_variable_int(infile) + pending_delta
            pending_delta = 0
            status = midi_files.read_byte(infile)

            if status < 0x80:
                if last_status is None:
                    pending_delta += delta
                    continue
                peek_data = [status]
                status = last_status
            else:
                peek_data = []

                if status != 0xFF and status in midi_files.SPEC_BY_STATUS:
                    last_status = status

            if status == 0xFF:
                msg = midi_files.read_meta_message(infile, delta)
            elif status in (0xF0, 0xF7):
                msg = midi_files.read_sysex(infile, delta, True)
            elif status not in midi_files.SPEC_BY_STATUS:
                last_status = None
                pending_delta += delta
                continue
            else:
                msg = midi_files.read_message(infile, status, peek_data, delta, True)

            track.append(msg)

            if msg.type == "end_of_track":
                return track, True

        except (EOFError, OSError, ValueError):
            return track, False

    return track, False


def _read_midi_recover(path):
    """Relit un MIDI en tolérant les statuts inconnus, comme TiMidity."""

    data = Path(path).read_bytes()
    infile = io.BytesIO(data)
    fmt, track_count, ticks_per_beat = midi_files.read_file_header(infile)
    mid = mido.MidiFile()
    mid.type = fmt
    mid.ticks_per_beat = ticks_per_beat
    partial_tracks = []

    for _ in range(track_count):
        header_pos = infile.tell()
        name, size = midi_files.read_chunk_header(infile)

        if name != b"MTrk":
            raise OSError("no MTrk header at start of track")

        end = infile.tell() + size
        track, complete = _read_track_tolerant(io.BytesIO(data[header_pos:end]))

        if complete:
            mid.tracks.append(track)
        elif track:
            partial_tracks.append(track)

        infile.seek(end)

    if not mid.tracks:
        mid.tracks = partial_tracks

    if not mid.tracks:
        raise OSError("no readable MIDI track")

    return mid


def _read_midi(path):
    """Lit un MIDI en corrigeant les données et statuts invalides si nécessaire."""

    try:
        return mido.MidiFile(str(path))
    except OSError as error:
        if "undefined status byte" in str(error):
            return _read_midi_recover(path)

        if "data byte must be in range 0..127" not in str(error):
            raise

        try:
            return mido.MidiFile(str(path), clip=True)
        except OSError as clipped_error:
            if "undefined status byte" not in str(clipped_error):
                raise
            return _read_midi_recover(path)


def analyze_midi(path):
    """Lit un fichier MIDI et retourne un MidiInfo."""

    mid = _read_midi(path)

    try:
        duration = mid.length
    except Exception:
        duration = 0.0

    events, programs, track_names = _collect_events(mid)

    notes = build_notes(events)
    hits = build_drum_hits(events)

    channels = {}

    for n in notes:
        channels.setdefault(n["channel"], {"count": 0})["count"] += 1

    if hits:
        channels[PERCUSSION_CHANNEL] = {"count": len(hits)}

    for ch, data in channels.items():
        data["label"] = describe_channel(ch, programs, track_names)

    return MidiInfo(Path(path), duration, notes, hits, dict(sorted(channels.items())))


# ============================================================
# RÉPARTITION SUR LES MICRO:BIT
# ============================================================

def _chunks(n_ms):
    """Nombre d'octets-blocs u16 nécessaires pour coder n_ms (65535 ms max par bloc)."""
    return (n_ms + 65534) // 65535


def note_cost(wait_ms, duration_ms):
    """Octets pris par une note mélodique (silence précédent compris)."""
    return 5 * max(1, _chunks(duration_ms)) + (3 * _chunks(wait_ms) if wait_ms > 0 else 0)


def hit_cost(wait_ms):
    """Octets pris par une frappe de batterie (délai précédent compris)."""
    return 3 + (3 * _chunks(wait_ms) if wait_ms > 0 else 0)


def assign_voices(notes, n_voices, max_bytes=None):
    """
    Répartit les notes sur n_voices micro:bit mélodie, dans la limite de
    capacité (max_bytes octets par carte).

    Chaque micro:bit est monophonique : il ne reçoit jamais deux notes
    simultanées. On cherche la polyphonie maximale :
      - si toutes les voix sont occupées, la nouvelle note est abandonnée ;
      - quand une carte est pleine, elle sort du jeu : la polyphonie baisse
        (3 -> 2 -> 1) mais la musique continue sur les cartes qui ont de la place ;
      - quand toutes les cartes sont pleines, la musique est COUPÉE : on garde
        tout le début.

    Retourne (notes par voix, stats) avec
      stats = {"poly": notes abandonnées (polyphonie),
               "cut": notes perdues (cartes pleines),
               "cut_at": instant (s) où la musique a été coupée, ou None}
    """

    max_bytes = MAX_BYTES_PER_BOARD if max_bytes is None else max_bytes

    voices = [[] for _ in range(n_voices)]
    cursor = [0] * n_voices          # ms : fin de la dernière note de la voix
    used = [0] * n_voices            # octets déjà utilisés
    closed = [False] * n_voices      # carte pleine
    stats = {"poly": 0, "cut": 0, "cut_at": None}

    # Les notes longues et fortes sont prioritaires à début égal.
    ordered = sorted(
        notes,
        key=lambda n: (n["start"], -(n["end"] - n["start"]), -n["velocity"]),
    )

    for index, note in enumerate(ordered):

        if all(closed):
            stats["cut"] += len(ordered) - index
            break

        s = int(round(note["start"] * 1000))
        e = int(round(note["end"] * 1000))
        d = max(1, e - s)

        free = [i for i in range(n_voices) if not closed[i] and cursor[i] <= s]

        if not free:
            stats["poly"] += 1
            continue

        fit = []

        for i in free:
            cost = note_cost(s - cursor[i], d)

            if used[i] + cost + 1 <= max_bytes:    # +1 : octet de fin 0xFF
                fit.append((i, cost))

        if not fit:
            # Les voix disponibles sont pleines : elles sortent du jeu.
            for i in free:
                closed[i] = True

            stats["cut"] += 1

            if stats["cut_at"] is None:
                stats["cut_at"] = note["start"]

            continue

        # Voix la moins remplie (équilibre la mémoire), puis la plus au repos.
        i, cost = min(fit, key=lambda ic: (used[ic[0]], cursor[ic[0]]))

        voices[i].append(note)
        used[i] += cost
        cursor[i] = s + d

    return voices, stats


# Familles de percussions General MIDI, de la plus importante à la moins
# importante (c'est l'ordre de priorité quand deux frappes se concurrencent).
DRUM_FAMILIES = [
    ("grosse caisse", (35, 36)),
    ("caisse claire", (37, 38, 40)),
    ("toms", (41, 43, 45, 47, 48, 50)),
    ("charley", (42, 44, 46)),
    ("cymbales", (49, 51, 52, 53, 55, 57, 59)),
]


def drum_priority(note):
    """Plus petit = plus important (gardé en priorité si plusieurs frappes se concurrencent)."""

    for rank, (_name, notes) in enumerate(DRUM_FAMILIES):
        if note in notes:
            return rank

    return len(DRUM_FAMILIES)


def drum_family(note):
    for name, notes in DRUM_FAMILIES:
        if note in notes:
            return name

    return "autres percussions"


def assign_drum_hits(hits, n_boards, busy_ms=None, max_bytes=None):
    """
    Répartit les frappes de percussion sur n_boards micro:bit batterie.

    Principes :
      - TOUT est concentré sur la première carte batterie. Les suivantes ne
        servent qu'en cas de polyphonie (frappes simultanées) ou quand la
        première est pleine.
      - Une carte est "occupée" busy_ms après une frappe.
      - Les frappes qui tombent dans la même fenêtre de busy_ms (même si elles
        sont décalées de quelques ms, comme dans un MIDI "humanisé") sont en
        concurrence : elles sont servies par ordre d'importance
        (grosse caisse > caisse claire > toms > charley > cymbales), puis par
        vélocité. Celles qui n'ont pas de carte libre sont abandonnées.
      - Capacité : max_bytes octets par carte. Une carte pleine sort du jeu ;
        quand toutes sont pleines la musique est coupée.

    Retourne (frappes par carte, frappes abandonnées, stats)
    avec stats = {"cut": frappes perdues faute de place, "cut_at": instant (s) ou None}
    """

    busy = (DRUM_BUSY_MS if busy_ms is None else busy_ms) / 1000
    max_bytes = MAX_BYTES_PER_BOARD if max_bytes is None else max_bytes

    voices = [[] for _ in range(n_boards)]
    free_at = [-1.0] * n_boards
    cursor = [0] * n_boards          # ms : instant de la dernière frappe
    used = [0] * n_boards
    closed = [False] * n_boards
    dropped = []
    stats = {"cut": 0, "cut_at": None}

    ordered = sorted(hits, key=lambda h: h["time"])

    i = 0

    while i < len(ordered):

        if all(closed):
            stats["cut"] += len(ordered) - i
            break

        # Groupe de frappes en concurrence : depuis la première, pendant busy.
        start = ordered[i]["time"]
        j = i + 1

        while j < len(ordered) and ordered[j]["time"] < start + busy - 0.000001:
            j += 1

        group = sorted(
            ordered[i:j],
            key=lambda h: (drum_priority(h["note"]), -h["velocity"], h["time"]),
        )

        for hit in group:

            t = int(round(hit["time"] * 1000))

            board = None
            full = False

            # Première carte libre, dans l'ordre : la 1re est toujours préférée.
            for b in range(n_boards):

                if closed[b] or free_at[b] > hit["time"] + 0.00001:
                    continue

                if used[b] + hit_cost(max(0, t - cursor[b])) + 1 <= max_bytes:
                    board = b
                    break

                closed[b] = True      # pleine : sort du jeu
                full = True

            if board is None:
                if full or all(closed):
                    stats["cut"] += 1

                    if stats["cut_at"] is None:
                        stats["cut_at"] = hit["time"]
                else:
                    dropped.append(hit)

                continue

            voices[board].append(hit)
            used[board] += hit_cost(max(0, t - cursor[board]))
            cursor[board] = max(cursor[board], t)
            free_at[board] = hit["time"] + busy

        i = j

    for voice in voices:
        voice.sort(key=lambda h: h["time"])

    return voices, dropped, stats


# ============================================================
# ENCODAGE
# ============================================================

def _append_wait(data, wait):
    while wait > 0:
        chunk = min(wait, 65535)
        data.append(0x00)
        data += struct.pack("<H", chunk)
        wait -= chunk


def encode_voice(notes):
    """
    Format binaire (little-endian) :

        WAIT : 0x00, durée u16 (ms)
        NOTE : 0x01, note u8, velocity u8, durée u16 (ms)
        HIT  : 0x02, note u8, velocity u8          (batterie, instantané)
        END  : 0xFF

    Le WAIT est le silence entre la FIN d'une note et le DÉBUT de la suivante.

    Tout le calcul se fait sur une timeline entière en millisecondes, pour
    que les arrondis ne s'accumulent pas (sinon les cartes dériveraient).

    Retourne (octets, instant de fin en ms).
    """

    data = bytearray()
    cursor = 0  # ms

    for n in notes:

        start_ms = max(cursor, int(round(n["start"] * 1000)))
        end_ms = int(round(n["end"] * 1000))
        duration = max(1, end_ms - start_ms)

        _append_wait(data, start_ms - cursor)

        remaining = duration

        while remaining > 0:
            chunk = min(remaining, 65535)
            data.append(0x01)
            data.append(clamp(n["note"], 0, 127))
            data.append(clamp(n["velocity"], 1, 127))
            data += struct.pack("<H", chunk)
            remaining -= chunk

        cursor = start_ms + duration

    data.append(0xFF)

    return bytes(data), cursor


def encode_drum_voice(hits):
    """
    Frappes de batterie : un WAIT (écart depuis la frappe précédente)
    puis un HIT instantané. Le micro:bit batterie utilise une horloge
    virtuelle : chaque frappe est jouée à son instant exact, même si le
    son précédent a pris du temps.

    Retourne (octets, instant de la dernière frappe en ms).
    """

    data = bytearray()
    cursor = 0  # ms

    for h in hits:

        t = max(cursor, int(round(h["time"] * 1000)))

        _append_wait(data, t - cursor)

        data.append(0x02)
        data.append(clamp(h["note"], 0, 127))
        data.append(clamp(h["velocity"], 1, 127))

        cursor = t

    data.append(0xFF)

    return bytes(data), cursor


def make_music_id(encoded_parts):
    """
    Identifiant (8 caractères HEX) commun à toutes les cartes qui ont reçu
    une partie du même morceau. Calculé sur l'ensemble des parties.
    """

    h = hashlib.sha1()

    for data in encoded_parts:
        h.update(struct.pack("<I", len(data)))
        h.update(data)

    return h.hexdigest()[:8].upper()


def make_blocks(data):
    encoded = data.hex().upper()

    return [
        encoded[i:i + BLOCK_CHARS]
        for i in range(0, len(encoded), BLOCK_CHARS)
    ]


# ============================================================
# PLAN D'ENVOI
# ============================================================

@dataclass
class PlanEntry:
    board: object          # Microbit
    kind: str              # "melody" | "drums"
    data: bytes
    count: int             # nombre de notes ou de frappes
    end_ms: int


@dataclass
class Plan:
    entries: list
    music_id: str
    total_ms: int
    dropped_notes: int = 0
    dropped_hits: int = 0
    warnings: list = field(default_factory=list)
    total_events: int = 0       # notes + frappes demandées
    cut_at: float = None        # instant (s) où la musique est coupée (cartes pleines)

    @property
    def placed_events(self):
        return sum(e.count for e in self.entries)

    @property
    def coverage(self):
        """Part (0..1) des notes et frappes demandées qui sont réellement placées."""
        return self.placed_events / self.total_events if self.total_events else 1.0


def make_plan(info, boards, channels=None, transpose=0, drum_busy_ms=None, max_bytes=None):
    """
    Prépare l'envoi : répartit les notes sur les cartes mélodie et les
    frappes sur les cartes batterie, dans la limite de capacité de chaque carte.

    channels  : ensemble de canaux MIDI à jouer (None = tous)
    transpose : décalage en demi-tons appliqué aux notes mélodiques
    drum_busy_ms : durée d'un son de batterie (None = DRUM_BUSY_MS)
    max_bytes : capacité par carte (None = MAX_BYTES_PER_BOARD)

    Lève ValueError si rien n'est jouable.
    """

    if not boards:
        raise ValueError("Aucun micro:bit sélectionné.")

    max_bytes = MAX_BYTES_PER_BOARD if max_bytes is None else max_bytes

    melody_boards = [b for b in boards if b.role != "drums"]
    drum_boards = [b for b in boards if b.role == "drums"]

    selected = set(info.channels) if channels is None else set(channels)

    warnings = []

    notes = []

    for n in info.notes:
        if n["channel"] in selected:
            m = dict(n)
            m["note"] = clamp(n["note"] + transpose, 0, 127)
            notes.append(m)

    hits = list(info.hits) if PERCUSSION_CHANNEL in selected else []

    cut_times = []
    cut_notes = 0

    # ---------------- mélodie ----------------

    if melody_boards:
        voices, mstats = assign_voices(notes, len(melody_boards), max_bytes)
        dropped_notes = mstats["poly"] + mstats["cut"]
        cut_notes += mstats["cut"]

        if mstats["cut_at"] is not None:
            cut_times.append(mstats["cut_at"])

        if mstats["poly"]:
            warnings.append(
                f"{mstats['poly']} note(s) abandonnée(s) : polyphonie supérieure "
                f"au nombre de cartes mélodie ({len(melody_boards)}).")
    else:
        voices, dropped_notes = [], 0

        if notes:
            warnings.append(f"Aucune carte mélodie : {len(notes)} notes ignorées.")

    # ---------------- batterie ----------------

    if drum_boards:
        drum_voices, dropped_list, dstats = assign_drum_hits(
            hits, len(drum_boards), drum_busy_ms, max_bytes)
        dropped_hits = len(dropped_list) + dstats["cut"]
        cut_notes += dstats["cut"]

        if dstats["cut_at"] is not None:
            cut_times.append(dstats["cut_at"])
    else:
        drum_voices, dropped_list, dropped_hits = [], [], 0

        if hits:
            warnings.append(
                f"Aucune carte batterie : {len(hits)} frappes de percussion ignorées."
            )

    if dropped_list:
        counts = {}

        for h in dropped_list:
            name = drum_family(h["note"])
            counts[name] = counts.get(name, 0) + 1

        detail = ", ".join(f"{name} {n}" for name, n in
                           sorted(counts.items(), key=lambda kv: -kv[1]))

        if len(drum_boards) == 1:
            reason = ("frappes simultanées : une seule carte batterie, "
                      "la plus importante est gardée")
        else:
            reason = "toutes les cartes batterie étaient occupées"

        warnings.append(f"{len(dropped_list)} frappe(s) de batterie abandonnée(s) "
                        f"({detail}) : {reason}.")

    cut_at = min(cut_times) if cut_times else None

    if cut_at is not None:
        warnings.append(
            f"Musique COUPÉE à {fmt_time(cut_at)} : les cartes ont atteint leur limite "
            f"({max_bytes} octets chacune, {cut_notes} note(s)/frappe(s) en moins). "
            "Tout le début est conservé.")

    if len(melody_boards) == 1 and notes:
        warnings.append("Une seule carte mélodie : seule une mélodie monophonique sera jouée.")

    # ---------------- encodage dans l'ordre des cartes ----------------

    entries = []
    mi = di = 0
    total_ms = 0

    for b in boards:
        if b.role == "drums":
            part = drum_voices[di] if di < len(drum_voices) else []
            data, end = encode_drum_voice(part)
            kind = "drums"
            di += 1
        else:
            part = voices[mi] if mi < len(voices) else []
            data, end = encode_voice(part)
            kind = "melody"
            mi += 1

        entries.append(PlanEntry(b, kind, data, len(part), end))
        total_ms = max(total_ms, end)

    if sum(e.count for e in entries) == 0:
        raise ValueError("Rien à jouer avec cette sélection de cartes et de canaux.")

    music_id = make_music_id([e.data for e in entries])

    return Plan(entries, music_id, total_ms, dropped_notes, dropped_hits, warnings,
                total_events=len(notes) + len(hits), cut_at=cut_at)


# ============================================================
# COMMUNICATION AVEC UN MICRO:BIT
# ============================================================

class Microbit:

    def __init__(self, port, index):
        self.port = port
        self.index = index
        self.role = "melody"        # "melody" | "drums"
        self.ser = None
        self.last_error = None

    @property
    def label(self):
        return f"MB{self.index + 1}"

    @property
    def role_text(self):
        return {"drums": "batterie", "hub": "hub radio"}.get(self.role, "mélodie")

    # ---------------- bas niveau ----------------

    def send_line(self, text):
        self.ser.write((text + "\n").encode("ascii"))
        self.ser.flush()

    def wait_line(self, predicate, timeout):
        """
        Lit des lignes jusqu'à en trouver une qui satisfait predicate.
        Retourne cette ligne, une ligne "ERR ..." si le micro:bit signale
        une erreur, ou None en cas de timeout.
        """

        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:

            raw = self.ser.readline()

            if not raw:
                continue

            line = raw.decode("ascii", errors="ignore").strip()

            if not line or line.startswith("READY_"):
                continue

            if predicate(line):
                return line

            if line.startswith("ERR"):
                self.last_error = line
                return line

        return None

    def command(self, text, expected="OK", timeout=ACK_TIMEOUT):
        self.ser.reset_input_buffer()
        self.send_line(text)

        return self.wait_line(lambda l: l == expected, timeout) == expected

    # ---------------- connexion ----------------

    def connect(self, attempts=4, ping_wait=1.5):
        """
        Ouvre le port et envoie PING : PONG = mélodie, BATTERIE = batterie, HUB = carte relais radio.
        attempts / ping_wait : nombre de PING et attente de la réponse à chacun.
        """

        try:
            self.ser = serial.Serial(
                port=self.port,
                baudrate=BAUDRATE,
                timeout=1,
                write_timeout=2,
            )
        except (serial.SerialException, OSError) as e:
            raise RuntimeError(f"ouverture impossible : {e}")

        self.ser.reset_input_buffer()

        for _ in range(attempts):
            try:
                self.send_line("PING")
            except (serial.SerialException, OSError) as e:
                self.close()
                raise RuntimeError(f"écriture impossible : {e}")

            answer = self.wait_line(lambda l: l in ("PONG", "BATTERIE", "HUB"), ping_wait)

            if answer in ("PONG", "BATTERIE", "HUB"):
                self.role = {"BATTERIE": "drums", "HUB": "hub"}.get(answer, "melody")
                return

        self.close()
        raise RuntimeError("pas de réponse au PING (programme flashé ?)")

    def close(self):
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    # ---------------- musique ----------------

    def send_data(self, data, music_id, total_ms, progress=None):
        """Envoie une partition complète. progress(fait, total) est rappelé à chaque bloc."""

        blocks = make_blocks(data)

        if not self.command("CLEAR"):
            raise RuntimeError("CLEAR échoué")

        if len(data) > MAX_BYTES_PER_BOARD:
            raise RuntimeError(
                f"partition trop grande ({len(data)} octets, limite {MAX_BYTES_PER_BOARD})")

        # La carte réserve exactement len(data) octets : on lui annonce la taille.
        self.last_error = None

        if not self.command(f"ID:{music_id}:{total_ms}:{len(data)}"):
            if self.last_error and "FULL" in self.last_error:
                raise RuntimeError(
                    "la partition est trop grande pour la mémoire de la carte "
                    "(vérifie que MAX_SONG_BYTES du .ts = MAX_BYTES_PER_BOARD du script)")
            raise RuntimeError("envoi de l'identifiant échoué (programme MakeCode à jour ?)")

        for i, block in enumerate(blocks):

            packet = f"D{i:04X}:{block}"
            ack = f"A{i:04X}"
            success = False

            for _ in range(MAX_RETRIES):

                self.ser.reset_input_buffer()
                self.send_line(packet)

                if self.wait_line(lambda l: l == ack, ACK_TIMEOUT) == ack:
                    success = True
                    break

            if not success:
                detail = f" ({self.last_error})" if self.last_error else ""
                raise RuntimeError(f"échec du bloc {i}{detail}")

            if progress:
                progress(i + 1, len(blocks))

        if not self.command("END", timeout=5.0):
            raise RuntimeError("END échoué")

    def info(self):
        """
        Retourne :
          None                                  si pas de réponse
          {"empty": True}                       si aucune musique
          {"empty": False, "id": ..., "ms": ...}
        """

        self.ser.reset_input_buffer()
        self.send_line("INFO")

        line = self.wait_line(lambda l: l.startswith("INFO:"), ACK_TIMEOUT)

        if not line or not line.startswith("INFO:"):
            return None

        parts = line.split(":")

        if len(parts) >= 2 and parts[1] == "EMPTY":
            return {"empty": True}

        try:
            return {"empty": False, "id": parts[1], "ms": int(parts[2])}
        except (IndexError, ValueError):
            return None

    def preview(self, note, velocity, ms):
        """
        Joue UNE note tout de suite sur la carte (aperçu de l'éditeur), sans attendre
        de réponse. Sur une carte batterie, c'est playDrum(note, velocity) qui est appelé.
        """

        if self.ser is None:
            return

        try:
            self.send_line(f"PLAY:{int(note)}:{int(velocity)}:{int(ms)}")
        except (serial.SerialException, OSError):
            pass

    def ready(self):
        return self.command("READY", expected="READY")

    def start(self):
        self.send_line("START")

    def stop(self):
        try:
            self.command("STOP", timeout=1.0)
        except Exception:
            pass


# ============================================================
# MODE RADIO : un micro:bit "hub" branché au PC distribue la musique aux autres
# ============================================================
#
# Dès qu'une carte flashée avec le programme hub est branchée, les autres cartes
# (alimentées n'importe comment, pas besoin d'USB) sont atteintes par radio : le PC
# n'est plus limité par ses ports USB. Les RadioBoard ci-dessous ont la même interface
# que Microbit (info, send_data, ready, preview, stop...), donc tout le reste du
# programme (CLI, interface, éditeur) fonctionne sans changement.

ACTIVE_HUB = None


class HubLink:
    """Conversation avec le hub (un seul échange à la fois : la radio est partagée)."""

    def __init__(self, mb):
        self.mb = mb                     # Microbit (port série ouvert) dont le rôle est "hub"
        self.port = mb.port
        self.lock = threading.RLock()
        self.nodes = {}                  # numéro -> "M" (mélodie) ou "B" (batterie)
        self.version = 0                 # +1 à chaque changement de la liste des cartes
        self._boards = {}

    # ---------------- bas niveau ----------------

    def _parse_nodes(self, line):
        """NODES:total:mélodie:batterie:1M,2B,3M"""

        parts = line.split(":", 4)
        nodes = {}

        if len(parts) == 5 and parts[4]:
            for token in parts[4].split(","):
                token = token.strip()

                if len(token) >= 2 and token[:-1].isdigit() and token[-1] in "MB":
                    nodes[int(token[:-1])] = token[-1]

        if nodes != self.nodes:
            self.nodes = nodes
            self.version += 1

    def _read_until(self, predicate, timeout):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            raw = self.mb.ser.readline()

            if not raw:
                continue

            line = raw.decode("ascii", errors="ignore").strip()

            if not line or line.startswith("READY_"):
                continue

            if line.startswith("NODES:"):
                self._parse_nodes(line)

            if predicate(line):
                return line

        return None

    def request(self, text, predicate, timeout):
        """Envoie une ligne au hub et attend la réponse. None si le délai est dépassé."""

        with self.lock:
            if self.mb.ser is None:
                raise RuntimeError("le hub n'est plus connecté")

            try:
                self.mb.ser.reset_input_buffer()
                self.mb.send_line(text)
                return self._read_until(predicate, timeout)
            except (serial.SerialException, OSError) as e:
                raise RuntimeError(f"communication avec le hub impossible : {e}")

    def send_nowait(self, text):
        with self.lock:
            if self.mb.ser is None:
                return

            try:
                self.mb.send_line(text)
            except (serial.SerialException, OSError):
                pass

    # ---------------- cartes ----------------

    def refresh(self):
        """Demande la liste des cartes présentes. Retourne True si elle a changé."""

        before = self.version
        self.request("NODES", lambda l: l.startswith("NODES:"), 3.0)

        return self.version != before

    def scan(self, expected=None, timeout=HUB_SCAN_TIMEOUT, log=None):
        """
        Appel général : chaque carte répond après un délai aléatoire et reçoit un numéro.
        Recommence tant qu'il manque des cartes (expected) et qu'il reste du temps.
        """

        deadline = time.monotonic() + timeout

        while True:
            self.request("SCAN", lambda l: l == "OK", max(5.0, deadline - time.monotonic()))
            self.refresh()

            if expected is None or len(self.nodes) >= expected or time.monotonic() >= deadline:
                return self.nodes

            if log:
                log("info", f"{len(self.nodes)} carte(s) sur {expected} par radio, nouvel appel…")

    def boards(self):
        """RadioBoard des cartes présentes (les objets sont conservés d'un appel à l'autre)."""

        out = []

        for i, addr in enumerate(sorted(self.nodes)):
            board = self._boards.get(addr)

            if board is None:
                board = self._boards[addr] = RadioBoard(self, addr, i)

            board.role = "drums" if self.nodes[addr] == "B" else "melody"
            board.index = i
            out.append(board)

        for addr in list(self._boards):
            if addr not in self.nodes:
                del self._boards[addr]

        return out

    def stop_all(self):
        self.request("STOPALL", lambda l: l == "OK", 3.0)

    def close(self):
        self.mb.close()


class RadioBoard:
    """Une carte atteinte par radio via le hub. Même interface que Microbit."""

    last_error = None

    def __init__(self, hub, addr, index):
        self.hub = hub
        self.addr = addr
        self.index = index
        self.role = "melody"
        self.music_id = None
        self.ser = None

    @property
    def port(self):
        return f"radio n°{self.addr} (hub {self.hub.port})"

    @property
    def label(self):
        return f"MB{self.index + 1}"

    @property
    def role_text(self):
        return "batterie" if self.role == "drums" else "mélodie"

    def connect(self, *a, **k):
        pass

    def close(self):
        pass

    # ---------------- échanges ----------------

    def _cmd(self, text, timeout=5.0):
        """Commande pour cette carte. Retourne le texte de la réponse (sans le préfixe @N:)."""

        tag = f"@{self.addr}:"
        line = self.hub.request(f"{tag}{text}", lambda l: l.startswith(tag), timeout)

        return line[len(tag):] if line else None

    def _expect(self, text, expected, what, timeout=5.0):
        self.last_error = None

        for _ in range(3):
            answer = self._cmd(text, timeout)

            if answer == expected:
                return

            if answer and answer.startswith("ERR") and "LINK" not in answer:
                self.last_error = answer
                break

        raise RuntimeError(f"{what} échoué" + (f" ({self.last_error})" if self.last_error else
                                               " (pas de réponse radio)"))

    def send_data(self, data, music_id, total_ms, progress=None):
        """Même rôle que Microbit.send_data, par radio : blocs de 75 octets vérifiés par le hub."""

        mid = str(music_id).upper()

        if not re.fullmatch(r"[0-9A-F]{8}", mid):
            raise RuntimeError(f"identifiant de musique invalide : {music_id}")

        if len(data) > MAX_BYTES_PER_BOARD:
            raise RuntimeError(
                f"partition trop grande ({len(data)} octets, limite {MAX_BYTES_PER_BOARD})")

        self._expect("CLEAR", "OK", "CLEAR")

        self.last_error = None

        try:
            self._expect(f"ID:{mid}:{total_ms}:{len(data)}", "OK", "envoi de l'identifiant")
        except RuntimeError:
            if self.last_error and "FULL" in self.last_error:
                raise RuntimeError(
                    "la partition est trop grande pour la mémoire de la carte "
                    "(MAX_SONG_BYTES du .ts = MAX_BYTES_PER_BOARD du script)")
            raise

        offsets = list(range(0, len(data), RADIO_BLOCK_BYTES))

        for n, off in enumerate(offsets):
            block = data[off:off + RADIO_BLOCK_BYTES].hex().upper()
            ack = f"A{off:04X}"

            for _ in range(MAX_RETRIES):
                answer = self._cmd(f"W{off:04X}:{block}", 20.0)

                if answer == ack:
                    break
            else:
                raise RuntimeError(f"échec du bloc {n} (radio : la carte ne confirme pas)")

            if progress:
                progress(n + 1, len(offsets))

        self._expect("END", "OK", "END", 8.0)

        self.music_id = mid

    def info(self):
        """Comme Microbit.info : None / {"empty": True} / {"empty": False, "id", "ms"}."""

        answer = self._cmd("INFO", 5.0)

        if not answer or not answer.startswith("INFO:"):
            return None

        parts = answer.split(":")

        if len(parts) >= 2 and parts[1] == "EMPTY":
            self.music_id = None
            return {"empty": True}

        try:
            self.music_id = parts[1]
            return {"empty": False, "id": parts[1], "ms": int(parts[2])}
        except (IndexError, ValueError):
            return None

    def ready(self):
        return self._cmd("READY", 5.0) == "READY"

    def preview(self, note, velocity, ms):
        self.hub.send_nowait(f"@{self.addr}:PLAY:{int(note)}:{int(velocity)}:{int(ms)}")

    def start(self):
        hub_start([self])

    def stop(self):
        try:
            self._cmd("STOP", 3.0)
        except Exception:
            pass


def hub_start(group):
    """
    Départ SYNCHRONISÉ de cartes radio. Le hub diffuse "démarre dans T ms" plusieurs fois
    (une perte de paquet ne décale rien) puis vérifie carte par carte. Retourne l'instant
    (perf_counter) du début de la musique. Lève RuntimeError si une carte n'a pas pu
    prendre le départ (elle reste silencieuse, mieux qu'une carte décalée).
    """

    hub = group[0].hub

    ids = {mb.music_id for mb in group}

    if None in ids or len(ids) != 1:
        for mb in group:
            mb.info()

        ids = {mb.music_id for mb in group}

    if None in ids or len(ids) != 1:
        raise RuntimeError("les cartes n'ont pas toutes la même musique.")

    music_id = ids.pop()

    for mb in group:
        if not mb.ready():
            raise RuntimeError(f"{mb.label} n'est pas prête.")

    addrs = ",".join(str(mb.addr) for mb in group)
    sent = time.perf_counter()

    line = hub.request(
        f"GO:{music_id}:{HUB_START_DELAY_MS}:{addrs}:0",
        lambda l: l.startswith("GO:") or l.startswith("ERR"),
        HUB_START_DELAY_MS / 1000 + 10.0)

    if not line or not line.startswith("GO:"):
        raise RuntimeError("le hub n'a pas confirmé le départ.")

    try:
        _, armed, total = line.split(":")
        armed, total = int(armed), int(total)
    except ValueError:
        raise RuntimeError(f"réponse du hub incompréhensible : {line}")

    t0 = sent + HUB_START_DELAY_MS / 1000

    if armed < total:
        raise RuntimeError(
            f"{total - armed} carte(s) sur {total} n'ont pas pris le départ (radio) : "
            "elles restent silencieuses pour ne pas être décalées. Rapproche-les du hub, "
            "puis relance.")

    return t0


def stop_group(group):
    """Arrête les cartes (une seule diffusion pour toutes si elles sont en radio)."""

    radio = [mb for mb in group if isinstance(mb, RadioBoard)]

    if radio:
        try:
            radio[0].hub.stop_all()
        except RuntimeError:
            pass

    for mb in group:
        if not isinstance(mb, RadioBoard):
            mb.stop()


def use_hub(boards, log=None, rescan=True, expected=None):
    """
    Si l'une des cartes branchées est un hub, bascule en mode radio : retourne les cartes
    atteintes par le hub (les autres cartes USB sont fermées : le hub les voit par radio).
    Sinon retourne `boards` tel quel. Retourne (cartes, hub ou None).
    """

    global ACTIVE_HUB

    log = log or (lambda level, msg: None)

    hubs = [mb for mb in boards if mb.role == "hub"]

    if not hubs:
        return boards

    mb = hubs[0]

    for other in boards:
        if other is not mb:
            other.close()

    if len(hubs) > 1:
        log("warn", f"{len(hubs)} hubs branchés : seul {mb.port} est utilisé.")

    ACTIVE_HUB = hub = HubLink(mb)

    log("info", f"Hub radio sur {mb.port} : recherche des cartes par radio…")

    try:
        hub.refresh()

        if rescan or not hub.nodes:
            hub.scan(expected=expected, timeout=HUB_SCAN_TIMEOUT if not hub.nodes else 12.0,
                     log=log)

    except RuntimeError as e:
        log("fail", f"Hub : {e}")
        return []

    result = hub.boards()

    if not result:
        log("warn", "Hub trouvé, mais aucune carte ne répond par radio (allumées ? "
                    "même groupe radio ? programme MIDI/percu à jour ?).")

    for b in result:
        log("ok", f"{b.label}  {b.port}  ({b.role_text})")

    return result


def close_hub():
    global ACTIVE_HUB

    if ACTIVE_HUB is not None:
        ACTIVE_HUB.close()
        ACTIVE_HUB = None


# ============================================================
# FLASH DES MICRO:BIT (copie d'un .hex sur le lecteur MICROBIT)
# ============================================================

def hex_role_guess(path):
    """Devine le rôle d'un .hex d'après son nom : 'mélodie', 'batterie', 'relais' (hub) ou ''."""

    name = Path(path).name.lower()

    if any(k in name for k in ("hub", "relais", "relay")):
        return "relais"

    if any(k in name for k in ("percu", "batter", "drum")):
        return "batterie"

    if any(k in name for k in ("midi", "melod", "mélod")):
        return "mélodie"

    return ""


def find_microbit_drives():
    """
    Retourne les lecteurs USB de micro:bit (volume nommé MICROBIT, MICROBIT 1…).
    Un micro:bit en mode MAINTENANCE n'est pas listé.
    """

    drives = []

    try:
        if os.name == "nt":
            import ctypes
            import string

            kernel32 = ctypes.windll.kernel32

            # Évite les fenêtres "insérez un disque" pour les lecteurs vides.
            previous_mode = kernel32.SetErrorMode(1)  # SEM_FAILCRITICALERRORS

            bitmask = kernel32.GetLogicalDrives()

            for i, letter in enumerate(string.ascii_uppercase):
                if not bitmask & (1 << i):
                    continue

                root = f"{letter}:\\"
                label = ctypes.create_unicode_buffer(261)

                if kernel32.GetVolumeInformationW(
                        root, label, 261, None, None, None, None, 0):
                    if label.value.upper().startswith("MICROBIT"):
                        drives.append(Path(root))

            kernel32.SetErrorMode(previous_mode)

        else:
            if sys.platform == "darwin":
                bases = [Path("/Volumes")]
            else:
                user = os.environ.get("USER") or getpass.getuser()
                bases = [Path("/media") / user, Path("/run/media") / user,
                         Path("/media"), Path("/mnt")]

            for base in bases:
                if not base.is_dir():
                    continue

                for p in sorted(base.iterdir(), key=lambda q: natural_key(q.name)):
                    if p.name.upper().startswith("MICROBIT") and p not in drives:
                        drives.append(p)

    except Exception:
        pass

    return drives


def drive_label(drive):
    """Nom lisible d'un lecteur. Sous Windows Path('E:\\').name est vide : on affiche E:\\."""

    drive = Path(drive)

    return drive.name or str(drive)


def drive_unique_id(drive):
    """Lit l'identifiant unique de la carte dans DETAILS.TXT (ou None)."""

    try:
        for line in (Path(drive) / "DETAILS.TXT").read_text(
                encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith("unique id"):
                return line.split(":", 1)[1].strip().upper()
    except OSError:
        pass

    return None


def port_for_drive(drive):
    """
    Retrouve le port série correspondant à un lecteur MICROBIT grâce au
    numéro de série USB. Retourne None si on ne sait pas (au mieux).
    """

    uid = drive_unique_id(drive)

    if not uid:
        return None

    for p in serial.tools.list_ports.comports():
        sn = (getattr(p, "serial_number", None) or "").upper()

        if sn and (sn == uid or (len(sn) >= 8 and len(uid) >= 8
                                 and (uid.startswith(sn) or sn.startswith(uid)))):
            return p.device

    return None


def flash_hex(drive, hex_path):
    """
    Copie un .hex sur le lecteur d'un micro:bit. La carte redémarre toute
    seule dès qu'elle a tout reçu. Lève RuntimeError en cas d'échec.
    """

    drive = Path(drive)
    hex_path = Path(hex_path)

    if not drive.exists():
        raise RuntimeError(f"le lecteur {drive} n'est plus accessible")

    if not hex_path.is_file():
        raise RuntimeError(f"fichier introuvable : {hex_path}")

    target = drive / hex_path.name

    try:
        with open(hex_path, "rb") as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()

            try:
                os.fsync(dst.fileno())
            except OSError:
                pass

    except OSError as e:
        # La carte redémarre dès qu'elle a tout reçu : le lecteur peut
        # disparaître pendant la fin de la copie, ce n'est pas une erreur.
        if drive.exists():
            raise RuntimeError(f"copie impossible : {e}")


def hub_flash_problem(jobs, hub_port=None):
    """
    Un seul hub à la fois : texte d'erreur si les travaux de flash donnent le programme
    hub à plusieurs cartes, ou à une carte alors qu'un hub est déjà branché (une autre
    carte que lui). None si tout va bien. Re-flasher le hub lui-même reste possible.
    """

    hub_jobs = [(d, h) for d, h in jobs if hex_role_guess(h) == "relais"]

    if not hub_jobs:
        return None

    if len(hub_jobs) > 1:
        return "Un seul micro:bit doit recevoir le programme hub."

    if hub_port is None and ACTIVE_HUB is not None:
        hub_port = ACTIVE_HUB.port

    if hub_port is not None and port_for_drive(hub_jobs[0][0]) != hub_port:
        return (f"Un hub est déjà branché ({hub_port}) : toutes les autres cartes "
                "passent par lui, inutile d'en flasher un deuxième.")

    return None


def flash_expectations(jobs):
    """
    À appeler AVANT de flasher : retourne {port série: rôle attendu après le flash}
    pour les cartes dont on sait relier le lecteur à un port (et dont le .hex est
    reconnu : MIDI -> mélodie, percu -> batterie, hub -> relais).
    """

    wanted = {}

    for drive, hex_path in jobs:
        role = {"mélodie": "melody", "batterie": "drums", "relais": "hub"}.get(hex_role_guess(hex_path))
        port = port_for_drive(drive)

        if role and port:
            wanted[port] = role

    return wanted


def flash_many(jobs, log=None):
    """
    jobs : liste de (lecteur, fichier .hex).
    Copie chaque .hex sur sa carte. N'attend PAS le redémarrage : enchaîne avec
    wait_for_boards(), qui envoie des PING dès la fin de la copie.
    Retourne la liste des messages d'erreur (vide si tout est OK).
    """

    log = log or (lambda level, msg: None)

    errors = []

    for drive, hex_path in jobs:
        try:
            flash_hex(drive, hex_path)
            log("ok", f"{drive_label(drive)} ← {Path(hex_path).name}")

        except RuntimeError as e:
            log("fail", f"{drive_label(drive)} : {e}")
            errors.append(f"{drive_label(drive)} : {e}")

    return errors


def wait_for_boards(expected, manual_ports=None, wanted_roles=None, timeout=None, log=None,
                    expected_nodes=None):
    """
    Après un flash : envoie des PING aux ports série dès maintenant (pas de délai
    fixe) et se connecte aux cartes au fur et à mesure qu'elles répondent.

    Arrêt dès que `expected` cartes ont répondu, ou après `timeout` secondes
    (FLASH_PING_TIMEOUT). wanted_roles ({port: rôle}, voir flash_expectations)
    évite d'être trompé par l'ANCIEN programme qui répond encore juste avant de
    redémarrer : une réponse avec le mauvais rôle est ignorée.

    expected_nodes : nombre de cartes attendues PAR RADIO si un hub répond (ou None).

    Retourne la liste des cartes connectées (triée par port). Si personne ne
    répond, un message "fail" est envoyé à log ; s'il en manque, un "warn".
    """

    log = log or (lambda level, msg: None)
    timeout = FLASH_PING_TIMEOUT if timeout is None else timeout
    wanted_roles = wanted_roles or {}

    log("info", f"Recherche des micro:bit (jusqu'à {timeout:g} s)…")

    deadline = time.monotonic() + timeout
    found = {}
    mismatched = {}          # port -> rôle trouvé (différent de celui attendu)

    while True:

        for port in (manual_ports or find_microbits()):

            if port in found:
                continue

            mb = Microbit(port, len(found))

            try:
                mb.connect(attempts=1, ping_wait=FLASH_PING_WAIT)
            except RuntimeError:
                continue                       # pas encore redémarrée : on réessaie

            want = wanted_roles.get(port)

            if want is not None and mb.role != want:
                mismatched[port] = (mb.role, want)
                mb.close()                     # c'est peut-être encore l'ancien programme
                continue

            found[port] = mb

        if len(found) >= expected or time.monotonic() >= deadline:
            break

        time.sleep(FLASH_PING_INTERVAL)

    # Une carte qui répond toujours avec un autre rôle que prévu n'est pas perdue :
    # on la garde, avec un avertissement (flash raté, ou .hex différent de ce qu'on croit).
    names = {"melody": "mélodie", "drums": "batterie", "hub": "hub radio"}

    for port, (role, want) in mismatched.items():

        if port in found:
            continue

        mb = Microbit(port, len(found))

        try:
            mb.connect(attempts=2, ping_wait=1.0)
        except RuntimeError:
            continue

        found[port] = mb
        log("warn", f"{port} répond comme une carte {names[mb.role]} alors qu'on attendait "
                    f"une carte {names[want]} : le flash a-t-il bien fonctionné ?")

    boards = sorted(found.values(), key=lambda b: natural_key(b.port))

    for i, mb in enumerate(boards):
        mb.index = i
        log("ok", f"{mb.label}  {mb.port}  ({mb.role_text})")

    # Un hub vient d'être flashé / est branché : les autres cartes sont atteintes par radio.
    # Elles redémarrent encore peut-être : le hub les repère au fur et à mesure.
    if any(b.role == "hub" for b in boards):
        boards = use_hub(boards, log, expected=expected_nodes)
        return boards

    if not boards:
        log("fail", f"Aucun micro:bit ne répond {timeout:g} s après le flash. "
                    "Vérifie le câble USB, débranche puis rebranche la carte, "
                    "ou réessaie le flash.")
    elif len(boards) < expected:
        log("warn", f"{len(boards)} micro:bit sur {expected} répondent après le flash.")

    return boards


# ============================================================
# RÔLES DES CARTES : PROPOSER DE RE-FLASHER (mélodie <-> batterie)
# ============================================================

class VirtualBoard:
    """Carte fictive, pour simuler une répartition avant de flasher quoi que ce soit."""

    def __init__(self, role, label="?"):
        self.role = role
        self.label = label
        self.port = None


@dataclass
class RoleProposal:
    changes: list              # [(carte, nouveau rôle)]
    coverage_before: float
    coverage_after: float
    roles_after: list          # rôle de chaque carte sélectionnée, dans l'ordre

    def describe(self):
        names = {"melody": "mélodie", "drums": "batterie"}

        lines = [
            f"{b.label} : {names[b.role]} → {names[new]}" for b, new in self.changes
        ]

        return (
            "Cette musique passera mieux avec une autre répartition des cartes :\n"
            + "\n".join("  " + l for l in lines)
            + f"\n\nPart de la musique jouée : {self.coverage_before * 100:.0f} % → "
              f"{self.coverage_after * 100:.0f} %"
        )


def evaluate_roles(info, roles, channels=None, transpose=0, drum_busy_ms=None):
    """Part (0..1) de la musique jouée avec cette liste de rôles (cartes fictives)."""

    try:
        plan = make_plan(info, [VirtualBoard(r) for r in roles],
                         channels, transpose, drum_busy_ms)
    except ValueError:
        return 0.0

    return plan.coverage


def suggest_roles(info, boards, channels=None, transpose=0, drum_busy_ms=None,
                  min_gain=0.01):
    """
    Cherche s'il vaut mieux changer le rôle de certaines cartes (mélodie ou
    batterie) pour mieux jouer cette musique. Les cartes ne changent pas de
    nombre : on teste toutes les répartitions m mélodie + (N-m) batterie.

    Retourne un RoleProposal, ou None si la répartition actuelle est la bonne.
    Fonctionne pour n'importe quel nombre de cartes :
      - libérer une carte mélodie inutile pour compléter la batterie ;
      - transformer des cartes batterie en mélodie quand la musique n'a pas
        (ou presque pas) de percussion.
    """

    n = len(boards)

    if n < 2:
        return None

    try:
        current = make_plan(info, boards, channels, transpose, drum_busy_ms)
    except ValueError:
        return None

    current_m = sum(1 for b in boards if b.role != "drums")

    best = None

    for m in range(n + 1):
        roles = ["melody"] * m + ["drums"] * (n - m)
        coverage = round(evaluate_roles(info, roles, channels, transpose, drum_busy_ms), 6)

        # Meilleure couverture ; à égalité, le moins de cartes à re-flasher.
        key = (coverage, -abs(m - current_m))

        if best is None or key > best[0]:
            best = (key, m, coverage)

    _key, best_m, best_coverage = best

    if best_m == current_m or best_coverage < current.coverage + min_gain:
        return None

    usage = {id(e.board): e.count for e in current.entries}

    if best_m < current_m:
        pool = sorted((b for b in boards if b.role != "drums"), key=lambda b: usage[id(b)])
        changes = [(b, "drums") for b in pool[:current_m - best_m]]
    else:
        pool = sorted((b for b in boards if b.role == "drums"), key=lambda b: usage[id(b)])
        changes = [(b, "melody") for b in pool[:best_m - current_m]]

    new_roles = {id(b): r for b, r in changes}

    return RoleProposal(
        changes=changes,
        coverage_before=current.coverage,
        coverage_after=best_coverage,
        roles_after=[new_roles.get(id(b), b.role) for b in boards],
    )


def boards_needed(info, channels=None, transpose=0, drum_busy_ms=None,
                  max_each=16, max_bytes=None):
    """
    Combien de micro:bit faudrait-il pour jouer TOUTE la musique (aucune note
    ni frappe perdue : ni polyphonie, ni capacité) ?

    Retourne {"melody": m, "drums": d, "total": m + d}. Une valeur vaut None si
    même max_each cartes de ce type ne suffisent pas (total vaut alors None).
    """

    selected = set(info.channels) if channels is None else set(channels)

    notes = []

    for n in info.notes:
        if n["channel"] in selected:
            m = dict(n)
            m["note"] = clamp(n["note"] + transpose, 0, 127)
            notes.append(m)

    hits = list(info.hits) if PERCUSSION_CHANNEL in selected else []

    melody = 0
    drums = 0

    if notes:
        melody = None

        for k in range(1, max_each + 1):
            _voices, st = assign_voices(notes, k, max_bytes)

            if st["poly"] == 0 and st["cut"] == 0:
                melody = k
                break

    if hits:
        drums = None

        for k in range(1, max_each + 1):
            _voices, dropped, st = assign_drum_hits(hits, k, drum_busy_ms, max_bytes)

            if not dropped and st["cut"] == 0:
                drums = k
                break

    total = None if melody is None or drums is None else melody + drums

    return {"melody": melody, "drums": drums, "total": total}


def roles_for_needs(boards, need_melody, need_drums):
    """
    Pour l'éditeur : il faut need_melody cartes mélodie et need_drums cartes
    batterie. Retourne la liste [(carte, nouveau rôle)] à re-flasher, [] si
    tout va bien. Lève ValueError s'il n'y a pas assez de cartes en tout.
    """

    melody = [b for b in boards if b.role != "drums"]
    drums = [b for b in boards if b.role == "drums"]

    if need_melody + need_drums > len(boards):
        raise ValueError(
            f"Il faut {need_melody + need_drums} cartes ({need_melody} mélodie + "
            f"{need_drums} batterie), mais {len(boards)} seulement sont sélectionnées.")

    if len(melody) < need_melody:
        return [(b, "melody") for b in drums[-(need_melody - len(melody)):]]

    if len(drums) < need_drums:
        return [(b, "drums") for b in melody[-(need_drums - len(drums)):]]

    return []


def drive_for_board(board, drives=None):
    """Lecteur MICROBIT correspondant à une carte connectée (au mieux), ou None."""

    if not board.port:
        return None

    for d in (find_microbit_drives() if drives is None else drives):
        if port_for_drive(d) == board.port:
            return d

    return None


def build_role_flash_jobs(changes):
    """
    Transforme des changements de rôle en travaux de flash.
    Retourne (jobs, problèmes) : jobs = [(lecteur, .hex)], problèmes = textes
    expliquant ce qui empêche de flasher automatiquement.
    """

    hexes = find_hex_files()

    hex_for = {
        "melody": next((h for h in hexes if hex_role_guess(h) == "mélodie"), None),
        "drums": next((h for h in hexes if hex_role_guess(h) == "batterie"), None),
    }

    drives = find_microbit_drives()

    jobs = []
    problems = []

    for board, role in changes:

        hex_file = hex_for[role]

        if hex_file is None:
            wanted = "MIDI.hex" if role == "melody" else "percu.hex"
            problems.append(f"{wanted} introuvable (place-le dans le dossier du script)")
            continue

        drive = drive_for_board(board, drives)

        if drive is None:
            problems.append(
                f"{board.label} ({board.port}) : lecteur MICROBIT non identifié "
                "(utilise le bouton de flash manuel)")
            continue

        jobs.append((drive, hex_file))

    return jobs, sorted(set(problems))


# ============================================================
# FONCTIONS PARTAGÉES (CLI et interface graphique)
# ============================================================

# ============================================================
# LISTES TKINTER (Listbox) : pas de saut au clic
# ============================================================

def rebuild_listbox(lb, items, selected=()):
    """
    Remplit une Listbox SANS la faire sauter : la position de défilement est
    conservée (l'ancien code la remettait en haut ou la faisait défiler vers
    l'élément choisi). L'élément sélectionné n'est ramené dans la vue que s'il
    en est sorti.
    """

    try:
        top = lb.nearest(0)
    except Exception:
        top = 0

    lb.delete(0, "end")

    for item in items:
        lb.insert("end", item)

    chosen = [i for i in selected if 0 <= i < len(items)]

    for i in chosen:
        lb.selection_set(i)

    if chosen:
        lb.activate(chosen[0])      # les flèches du clavier repartent de la ligne choisie

    lb.yview(max(0, min(top, len(items) - 1)))

    if chosen:
        try:
            first, last = lb.nearest(0), lb.nearest(lb.winfo_height() - 1)
        except Exception:
            first, last = 0, len(items)

        if not first <= chosen[0] <= last:
            lb.see(chosen[0])


def bind_list_select(lb, callback, single=True):
    """
    Appelle callback() quand la sélection d'une Listbox change, mais APRÈS le
    relâchement du bouton de la souris. Pendant le clic, la liste ne bouge donc
    plus (avant : elle était rechargée sous le curseur, ce qui sélectionnait
    l'élément d'en dessous et la faisait défiler).

    single=True : en plus, le glisser-déposer ne change plus la sélection et la
    liste ne défile plus toute seule quand la souris sort du cadre.
    """

    state = {"down": False, "pending": False}

    def press(_e):
        state["down"] = True

    def release(_e):
        state["down"] = False

        if state["pending"]:
            state["pending"] = False
            lb.after_idle(callback)

    def select(_e):
        if state["down"]:
            state["pending"] = True
        else:
            lb.after_idle(callback)

    lb.bind("<ButtonPress-1>", press, add="+")
    lb.bind("<ButtonRelease-1>", release, add="+")
    lb.bind("<<ListboxSelect>>", select)

    if single:
        lb.bind("<B1-Motion>", lambda e: "break")
        lb.bind("<B1-Leave>", lambda e: "break")


def close_all(boards):
    for mb in boards:
        mb.close()

    close_hub()     # le port série du hub (s'il y en a un) doit aussi être libéré


def connect_boards(manual_ports=None, log=None):
    """
    Détecte et connecte les micro:bit. Retourne la liste des cartes qui
    répondent. log(niveau, message) reçoit les messages de progression
    (niveau : "info" | "ok" | "warn" | "fail").
    """

    log = log or (lambda level, msg: None)

    ports = manual_ports or find_microbits()

    if not ports:
        log("fail", "Aucun micro:bit détecté.")
        return []

    log("info", f"{len(ports)} port(s) trouvé(s), test de communication...")

    boards = []

    for port in ports:
        mb = Microbit(port, len(boards))

        try:
            mb.connect()
        except RuntimeError as e:
            log("warn", f"{port} : {e}")
            continue

        boards.append(mb)

        if mb.role != "hub":
            log("ok", f"{mb.label}  {port}  ({mb.role_text})")
        else:
            log("ok", f"{port}  (hub radio)")

    # Un hub est branché : on passe en mode radio.
    return use_hub(boards, log)


def send_plan(plan, on_progress=None):
    """
    Envoie le plan à toutes les cartes EN PARALLÈLE (bloquant).

    on_progress(index_entrée, fraction) est rappelé pendant l'envoi.
    Retourne une liste d'erreurs (None si la carte est OK).
    """

    n = len(plan.entries)
    errors = [None] * n

    def worker(i):
        entry = plan.entries[i]

        def progress(done, total):
            if on_progress:
                on_progress(i, done / total if total else 1.0)

        try:
            entry.board.send_data(entry.data, plan.music_id, plan.total_ms, progress)

            if on_progress:
                on_progress(i, 1.0)

        except (RuntimeError, serial.SerialException, OSError) as e:
            errors[i] = str(e)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True)
               for i in range(n)]

    for t in threads:
        t.start()

    for t in threads:
        t.join()

    return errors


def best_group(boards, infos):
    """
    À partir des réponses INFO, retourne (id, cartes, durée_ms) du plus gros
    groupe de cartes ayant la même musique, ou None si aucune n'a de musique.
    """

    groups = {}
    durations = {}

    for mb, inf in zip(boards, infos):
        if inf and not inf["empty"]:
            groups.setdefault(inf["id"], []).append(mb)
            durations[inf["id"]] = inf["ms"]

    if not groups:
        return None

    best = max(groups, key=lambda k: len(groups[k]))

    return best, groups[best], durations[best]


def start_group(group):
    """
    Vérifie que les cartes sont prêtes puis les démarre.
    Retourne l'instant (perf_counter) du départ. Lève RuntimeError sinon.
    """

    if group and all(isinstance(mb, RadioBoard) for mb in group):
        return hub_start(group)

    for mb in group:
        if not mb.ready():
            raise RuntimeError(f"{mb.label} n'est pas prêt.")

    time.sleep(0.2)

    t0 = time.perf_counter()

    for mb in group:
        mb.start()

    return t0


# ============================================================
# VERSION LIGNE DE COMMANDE
# ============================================================

def cli_log(level, msg):
    {"ok": say_ok, "warn": say_warn, "fail": say_fail}.get(level, say_info)(msg)


def cli_connect(manual_ports):
    section("Détection des micro:bit")

    boards = connect_boards(manual_ports, cli_log)

    print()

    if boards:
        melody = sum(1 for b in boards if b.role != "drums")
        say_ok(bold(f"{len(boards)} micro:bit prêt(s)")
               + f"  ({melody} mélodie, {len(boards) - melody} batterie)")
    else:
        say_fail("Aucun micro:bit ne répond.")
        say_info("Ports série présents :")

        for p in serial.tools.list_ports.comports():
            print(f"      {p.device} - {p.description}")

    return boards


def script_dir():
    return Path(__file__).resolve().parent


def search_folders():
    """Dossiers où l'on cherche les .mid et les .hex : dossier courant, puis celui du script."""

    folders = []

    for f in (Path.cwd().resolve(), script_dir()):
        if f not in folders:
            folders.append(f)

    return folders


def _list_files(extensions):
    found = []
    seen = set()

    for folder in search_folders():
        try:
            entries = sorted(folder.iterdir(), key=lambda p: natural_key(p.name))
        except OSError:
            continue

        for p in entries:
            if p.is_file() and p.suffix.lower() in extensions and p.resolve() not in seen:
                seen.add(p.resolve())
                found.append(p)

    return found


def list_midi_files():
    """Les .mid / .midi du dossier courant (et du dossier du script)."""
    return _list_files((".mid", ".midi"))


def find_hex_files():
    """Les .hex du dossier courant (et du dossier du script)."""
    return _list_files((".hex",))


def choose_midi(preset=None):

    if preset:
        p = Path(preset).expanduser()

        if p.is_file():
            return p

        say_warn(f"Fichier introuvable : {preset}")

    files = list_midi_files()

    section("Choix du fichier MIDI")

    for i, f in enumerate(files, 1):
        print(f"  {bold(str(i) + ')')} {f.name}  {dim(str(f.parent))}")

    if not files:
        say_info("Aucun .mid trouvé dans le dossier courant.")

    print(dim("  Tape un numéro, ou colle / glisse un chemin (vide = annuler)"))

    answer = input("  > ").strip().strip('"').strip("'").replace("\\ ", " ")

    if not answer:
        return None

    if answer.isdigit() and 1 <= int(answer) <= len(files):
        return files[int(answer) - 1]

    p = Path(answer).expanduser()

    if p.is_file():
        return p

    say_fail(f"Fichier introuvable : {answer}")
    return None


def cli_load_music(boards, midi_path, allow_suggest=True, manual_ports=None):
    section("Analyse du MIDI")

    try:
        info = analyze_midi(midi_path)
    except Exception as e:
        say_fail(f"Lecture du MIDI impossible : {e}")
        return False

    say_info(f"Fichier : {info.path.name}   Durée : {fmt_time(info.duration)}")
    say_info(f"{len(info.notes)} notes mélodiques, {len(info.hits)} frappes de percussion")

    try:
        plan = make_plan(info, boards)
    except ValueError as e:
        say_fail(str(e))
        return False

    # ---------------- faut-il changer le rôle de certaines cartes ? ----------------

    if allow_suggest:
        proposal = suggest_roles(info, boards)

        if proposal:
            section("Répartition des cartes")
            print("  " + proposal.describe().replace("\n", "\n  "))
            print()
            print(f"  {bold('1)')} Flasher ces cartes, puis charger")
            print(f"  {bold('2)')} Charger tel quel")
            print(f"  {bold('3)')} Annuler")

            answer = input("  > ").strip()

            if answer == "3":
                return False

            if answer in ("", "1"):
                jobs, problems = build_role_flash_jobs(proposal.changes)

                if problems:
                    for pr in problems:
                        say_warn(pr)
                    say_info("Flash automatique impossible : je charge tel quel.")

                else:
                    expected = len(boards)
                    wanted = flash_expectations(jobs)
                    close_all(boards)
                    flash_many(jobs, cli_log)
                    return ("retry", wait_for_boards(expected, manual_ports, wanted, log=cli_log))

    section("Répartition")

    print(dim(f"  Carte   Type       Éléments   Données (max {MAX_BYTES_PER_BOARD} o)   Fin"))

    for e in plan.entries:
        unit = "frappes" if e.kind == "drums" else "notes"
        print(
            f"  {e.board.label:<6}  {e.board.role_text:<9}  {e.count:5d} {unit:<7} "
            f"{len(e.data):>8} o ({len(e.data) * 100 // MAX_BYTES_PER_BOARD:2d} %)"
            f"   {fmt_time(e.end_ms / 1000)}"
        )

    print()
    say_info(f"Identifiant de la musique : {bold(plan.music_id)}   "
             f"Durée totale : {bold(fmt_time(plan.total_ms / 1000))}")

    for w in plan.warnings:
        say_warn(w)

    # ---------------- envoi en parallèle ----------------

    section("Envoi")

    n = len(plan.entries)
    progress = [0.0] * n
    lock = threading.Lock()
    result = {}

    def on_progress(i, fraction):
        with lock:
            progress[i] = fraction

    def run():
        result["errors"] = send_plan(plan, on_progress)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()

    def render():
        columns = shutil.get_terminal_size((100, 20)).columns
        per_board = max(16, (columns - 2) // n)
        bar_width = max(5, min(24, per_board - 11))

        parts = []

        with lock:
            for i, e in enumerate(plan.entries):
                colour = green if progress[i] >= 1.0 else cyan
                parts.append(
                    f"{e.board.label} {colour(make_bar(progress[i], bar_width))} "
                    f"{int(progress[i] * 100):3d}%"
                )

        print("\r  " + "  ".join(parts), end="", flush=True)

    try:
        while thread.is_alive():
            render()
            time.sleep(0.2)

    except KeyboardInterrupt:
        print()
        say_warn("Envoi interrompu.")
        return False

    render()
    print()
    print()

    errors = result.get("errors", [])
    failed = False

    for e, err in zip(plan.entries, errors):
        if err:
            say_fail(f"{e.board.label} : {err}")
            failed = True

    if failed:
        return False

    # ---------------- vérification ----------------

    section("Vérification")

    all_good = True

    for e in plan.entries:
        inf = e.board.info()

        if inf and not inf["empty"] and inf["id"] == plan.music_id:
            say_ok(f"{e.board.label} : musique {inf['id']} enregistrée")
        else:
            say_fail(f"{e.board.label} : la carte ne confirme pas la musique")
            all_good = False

    if not all_good:
        return False

    print()
    say_ok(bold(f"Les {n} micro:bit ont la même musique."))
    say_info("Tu peux la lancer sans PC avec le bouton A ou B d'un micro:bit.")

    return True


def cli_play_current(boards):
    section("Musique actuellement dans les micro:bit")

    infos = [mb.info() for mb in boards]

    for mb, inf in zip(boards, infos):
        head = f"  {mb.label} ({mb.role_text})"

        if inf is None:
            print(f"{head}  {red('ne répond pas')}")
        elif inf["empty"]:
            print(f"{head}  {yellow('aucune musique')}")
        else:
            print(f"{head}  musique {bold(inf['id'])}   "
                  f"durée {fmt_time(inf['ms'] / 1000)}")

    print()

    found = best_group(boards, infos)

    if not found:
        say_fail("Aucune carte n'a de musique. Utilise « Charger une musique ».")
        return False

    best_id, group, total_ms = found

    if len(group) == len(boards):
        say_ok(bold(f"Les {len(boards)} micro:bit ont la même musique ({best_id})."))

    else:
        say_warn(f"Les micro:bit n'ont pas tous la même musique : "
                 f"{len(group)} sur {len(boards)} ont la musique {best_id}.")

        if not ask_yes_no(f"Jouer seulement avec {', '.join(m.label for m in group)} ?",
                          default=False):
            return False

    try:
        t0 = start_group(group)
    except RuntimeError as e:
        say_fail(str(e))
        return False

    total = total_ms / 1000

    print()
    say_ok(f"Lecture lancée sur {len(group)} micro:bit "
           f"{dim('(Ctrl+C pour arrêter)')}")
    print()

    try:
        while True:
            elapsed = max(0.0, time.perf_counter() - t0)
            frac = elapsed / total if total > 0 else 1.0

            columns = shutil.get_terminal_size((100, 20)).columns
            bar_width = max(10, min(40, columns - 30))

            print(
                f"\r  ▶ {cyan(make_bar(frac, bar_width))} "
                f"{fmt_time(min(elapsed, total))} / {fmt_time(total)}   ",
                end="", flush=True,
            )

            if elapsed >= total + 0.5:
                break

            time.sleep(0.25)

        print()
        print()
        say_ok("Terminé.")

    except KeyboardInterrupt:
        print()
        print()
        say_warn("Arrêt demandé...")

        stop_group(group)

    return True


def cli_flash(previous=0, manual_ports=None, hub_port=None):
    """
    Menu de flash en console. Retourne la liste des cartes qui répondent après le
    flash, ou None si rien n'a été flashé.
    """

    section("Flasher des micro:bit")

    drives = find_microbit_drives()
    hexes = find_hex_files()

    if not drives:
        say_fail("Aucun lecteur MICROBIT détecté.")
        say_info("Branche les micro:bit en USB (pas en mode MAINTENANCE).")
        return None

    if not hexes:
        say_fail("Aucun fichier .hex trouvé.")
        say_info("Place MIDI.hex et percu.hex dans : "
                 + ", ".join(str(f) for f in search_folders()))
        return None

    print()
    for i, h in enumerate(hexes, 1):
        guess = hex_role_guess(h)
        print(f"  {bold(str(i) + ')')} {h.name}" + (dim(f"   ({guess})") if guess else ""))

    print()
    print(dim("  Pour chaque micro:bit : numéro du programme, ou Entrée pour ne pas le flasher."))
    print()

    jobs = []

    for d in drives:
        port = port_for_drive(d)
        where = f"port {port}" if port else "port inconnu"

        while True:
            answer = input(f"  {drive_label(d)} ({where}) > ").strip()

            if not answer:
                break

            if answer.isdigit() and 1 <= int(answer) <= len(hexes):
                jobs.append((d, hexes[int(answer) - 1]))
                break

            say_warn("Numéro non valide.")

    if not jobs:
        say_info("Rien à flasher.")
        return None

    print()
    for d, h in jobs:
        say_info(f"{drive_label(d)}  ←  {h.name}")

    problem = hub_flash_problem(jobs, hub_port)

    if problem:
        say_fail(problem)
        return None

    if not ask_yes_no("Copier ces programmes ?", default=True):
        return None

    wanted = flash_expectations(jobs)
    errors = flash_many(jobs, cli_log)

    print()

    if errors:
        say_warn(f"{len(errors)} erreur(s) pendant le flash.")

    if len(errors) == len(jobs):
        return None

    say_ok(bold("Copie terminée."))

    was_radio = hub_port is not None

    return wait_for_boards(len(jobs) + 1 if was_radio else max(previous, len(jobs)),
                           manual_ports, wanted, log=cli_log,
                           expected_nodes=previous if was_radio else None)


def show_menu(boards):
    section("Menu")

    if boards:
        names = "  ".join(f"{mb.label}" for mb in boards)
        say_info(f"{bold(str(len(boards)))} micro:bit connecté(s) : {names}")
        print()
        print(f"  {bold('1)')} Charger une musique dans les micro:bit")
        print(f"  {bold('2)')} Jouer la musique actuellement dans les micro:bit")
    else:
        say_warn("Aucun micro:bit connecté.")
        print()

    print(f"  {bold('f)')} Flasher MIDI.hex / percu.hex dans des micro:bit")
    print(f"  {bold('r)')} Rechercher à nouveau les micro:bit")
    print(f"  {bold('q)')} Quitter")
    print()


def parse_args(args):
    midi_file = None
    ports = []

    for a in args:
        if a.lower().endswith((".mid", ".midi")):
            midi_file = a
        else:
            ports.append(a)

    return midi_file, ports


def main():
    midi_arg, manual_ports = parse_args(sys.argv[1:])

    title("MIDI → micro:bit")

    boards = cli_connect(manual_ports or None)

    try:
        while True:
            show_menu(boards)

            choice = input("  > ").strip().lower()

            if choice in ("q", "quit", "exit"):
                break

            elif choice == "r":
                close_all(boards)
                boards = cli_connect(manual_ports or None)

            elif choice == "f":
                previous = len(boards)
                hub_port = ACTIVE_HUB.port if ACTIVE_HUB is not None else None
                close_all(boards)
                boards = []
                flashed = cli_flash(previous, manual_ports or None, hub_port)
                boards = flashed if flashed is not None else cli_connect(manual_ports or None)

            elif choice == "1" and boards:
                path = choose_midi(midi_arg)
                midi_arg = None

                if path is None:
                    continue

                result = cli_load_music(boards, path, manual_ports=manual_ports or None)

                if isinstance(result, tuple):          # cartes re-flashées : on repart d'elles
                    boards = result[1]

                    if not boards:
                        continue

                    result = cli_load_music(boards, path, allow_suggest=False,
                                            manual_ports=manual_ports or None)

                if result:
                    print()
                    if ask_yes_no("Lancer la lecture maintenant ?", default=True):
                        cli_play_current(boards)

            elif choice == "2" and boards:
                cli_play_current(boards)

            else:
                say_warn("Choix non valide.")

    except (KeyboardInterrupt, EOFError):
        print()

    finally:
        close_all(boards)

    print()
    say_info("Au revoir.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
