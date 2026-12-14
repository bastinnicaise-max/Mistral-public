#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
════════════════════════════════════════════════════════════════════════
  8-BIT MUSIC MAKER — édition 100 % terminal, 100 % clavier
════════════════════════════════════════════════════════════════════════

  Version terminal de l'éditeur du projet Scratch « 8-Bit Music Maker » :
  même grille (24 lignes x 32 colonnes par page, 1 colonne = 1/4 de temps,
  2 mesures 4/4), mêmes 5 formes de son combinables (pulse 12,5 / 25 / 50 %,
  triangle, bruit), mêmes codes (ancien format et format compact 1 ligne),
  et tes vrais sons .wav pour jouer.

  Lancement :
      python3 music_tui.py
      python3 music_tui.py --pak sounds.pak
      python3 music_tui.py --sounds "~/Téléchargements/Sons musique scratch backup"
      python3 music_tui.py --open chanson_compact.txt
      python3 music_tui.py --silent            # édition sans audio

  Audio : aucun module à installer. Le mix 8 bits est envoyé à pacat
  (PulseAudio), sinon aplay (ALSA, avec un petit tampon pour éviter le délai
  de démarrage), sinon play (SoX), sinon ffplay. Si un lecteur meurt
  (périphérique occupé…) le suivant prend le relais, et une nouvelle tentative
  a lieu toutes les 3 s — le message d'état le signale. --audio aplay force un
  lecteur. Sans aucun des quatre, le programme tourne en mode muet (tout le
  reste marche).

  Il cherche les sons dans cet ordre : --pak, sounds.pak à côté du script,
  puis --sounds (dossier de .wav, compressés à la volée en 8 bits).
  Pour la disquette DD : fabrique sounds.pak avec pack_sounds.py.

  Touches :
      ←↓↑→ (ou h j k l)  déplacer le curseur        1-5  choisir la forme
      ENTRÉE             poser/retirer la forme     x    effacer la forme
      X (majuscule)      vider la cellule           ESPACE  lecture / stop
      , et . (ou PgUp/PgDn)  page précédente/suivante
      + / -              ajouter / supprimer une page
      b  BPM (100-400)   L  boucle    r  passages (lecture et export WAV)
      v  écouter la ligne courante   n  écoute auto au déplacement
      o  navigateur de fichiers compatibles : codes .txt, .mid, sons .pak
         (↑↓ choisir, ENTRÉE ouvrir, d changer de dossier, t taper un chemin)
      s  enregistrer le code compact   S  enregistrer l'ancien format
      e  exporter en WAV   c  voir / copier le code compact (y = copier)
      ?  aide    q  quitter

  Fenêtre : 80 x 30 minimum. Python 3 uniquement, aucune librairie
  externe (mido optionnel, uniquement pour ouvrir des .mid).
"""
import argparse
import array
import curses
import os
import subprocess
import sys
import threading
import time
import wave
import zlib

import sb3_music_codec as C
import pack_sounds as PK

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SOUNDS = '~/Téléchargements/Sons musique scratch backup'
DEFAULT_SR = 11025
SCRATCH_VOLUME = 0.5
CHANNELS = C.CHANNELS
PULSE_CHAR = ('░', '▒', '▓')
TRI_CHAR = '≈'
NOI_CHAR = '≡'
BOTH_CHAR = '✕'
NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
BLACK = (1, 3, 6, 8, 10)

P_PA12, P_PA25, P_PA50, P_TRI, P_NOI, P_DIM, P_HEAD, P_ERR, P_OK, P_INFO, P_CUR = range(1, 12)


def note_name(m):
    return NAMES[m % 12] + str(m // 12 - 1)


# ═════════════════════════════════════════════════ sons ═══════════════════
def load_pak(path):
    """-> (dict 'p12-1' -> array('b') signé, taux) ou None."""
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as f:
        head = f.read(13)
    if head[:7] != b'SB3PAK1':
        return None
    sr = int.from_bytes(head[7:11], 'little')
    samples = {}
    with open(path, 'rb') as f:
        f.seek(13)
        while True:
            kb = f.read(1)
            if not kb:
                break
            key = f.read(kb[0]).decode('utf-8')
            n = int.from_bytes(f.read(4), 'little')
            samples[key] = array.array('b', zlib.decompress(f.read(n)))
    return samples, sr


def load_loose(folder, sr):
    """Dossier de .wav -> dict signé. Silencieux si le dossier n'existe pas."""
    folder = os.path.expanduser(os.path.expandvars(folder.strip().strip('"').strip("'")))
    if not os.path.isdir(folder):
        return {}, sr, []
    found, warn = {}, []
    for fn in sorted(os.listdir(folder)):
        m = C.SAMPLE_RE.match(fn)
        if not m:
            continue
        pre, k = m.group(1).lower(), int(m.group(2))
        for ch, pres in C.SAMPLE_PREFIX.items():
            if pre in pres and (ch, k) not in found:
                found[(ch, k)] = os.path.join(folder, fn)
    samples = {}
    for ch, k in [(c, n) for c in CHANNELS for n in range(1, 25 if c != 'noise' else 17)]:
        key = '%s-%d' % (ch, k)
        if (ch, k) in found:
            try:
                d, r = PK.read_wav(found[(ch, k)])
            except Exception as e:
                warn.append('%s illisible (%s)' % (key, e))
                continue
            samples[key] = array.array('b', PK.to_u8(PK.resample(d, r, sr)))
        elif ch == 'tri':
            samples[key] = array.array('b', PK.to_u8(PK.synth_triangle(48 + k - 1, sr)))
        else:
            samples[key] = array.array('b', [0])
    return samples, sr, warn


def load_samples(args):
    """-> (samples dict|None, taux, message d'état)."""
    pak = args.pak or os.path.join(BASE_DIR, 'sounds.pak')
    loaded = load_pak(pak)
    if loaded:
        samples, sr = loaded
        return samples, sr, 'sons : %s (%d échantillons, %d Hz)' % (os.path.basename(pak), len(samples), sr)
    d = args.sounds or DEFAULT_SOUNDS
    samples, sr, warn = load_loose(d, DEFAULT_SR)
    if not samples:
        return None, DEFAULT_SR, 'sons : aucun (utilise --pak ou --sounds) — mode muet'
    n = sum(1 for v in samples.values() if len(v) > 2)
    msg = 'sons : %d/112 trouvés dans %s' % (n, os.path.basename(os.path.normpath(d)))
    if warn:
        msg += ' — ' + '; '.join(warn[:3])
    return samples, sr, msg


# ═════════════════════════════════════ fichiers compatibles ═══════════════
def sniff_file(path):
    """-> None | 'dir' | 'pak' | 'mid' | 'compact' | 'code' (ancien format)."""
    if os.path.isdir(path):
        return 'dir'
    base = os.path.basename(path)
    ext = base.rsplit('.', 1)[-1].lower() if '.' in base else ''
    try:
        if ext == 'pak':
            with open(path, 'rb') as f:
                return 'pak' if f.read(7) == b'SB3PAK1' else None
        if ext in ('mid', 'midi'):
            with open(path, 'rb') as f:
                return 'mid' if f.read(4) == b'MThd' else None
        if ext == 'txt':
            if os.path.getsize(path) > 2 * 1024 * 1024:
                return None
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                data = f.read()
            ok, bpm, loop, pages = C.verify(data.split('\n'))
            if not pages:
                return None
            return 'compact' if data.lstrip().startswith(C.COMPACT_MARKER) else 'code'
    except OSError:
        return None
    return None


KIND_LABEL = {'dir': 'dossier', 'pak': 'sons .pak', 'mid': 'MIDI',
              'compact': 'code compact', 'code': 'code ancien'}


def scan_dir(folder):
    """-> [(nom, type, taille, mtime)] : dossiers d'abord, puis fichiers
    compatibles par date décroissante."""
    rows = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith('.'):
                    continue
                try:
                    kind = sniff_file(e.path)
                    if not kind:
                        continue
                    st = e.stat()
                    rows.append((e.name, kind, st.st_size, st.st_mtime))
                except OSError:
                    continue
    except OSError:
        pass
    dirs = sorted((r for r in rows if r[1] == 'dir'), key=lambda r: r[0].lower())
    files = sorted((r for r in rows if r[1] != 'dir'), key=lambda r: -r[3])
    return dirs + files


def human_size(n):
    return '%d Ko' % (n // 1024) if n >= 1024 else '%d o' % n


# ═══════════════════════════════════════════ audio temps réel ═════════════
# Lecteurs essayés dans cet ordre. Pour aplay on impose un petit tampon :
# par défaut ALSA attend que son tampon (~500 ms) soit plein avant de
# commencer à jouer — c'est ce qui fait « 5 notes d'avance » au démarrage.
BACKEND_CMDS = (
    ('pacat', lambda sr: ['pacat', '--raw', '--format=u8', '--rate=%d' % sr, '--channels=1', '--latency-msec=40', '-']),
    ('aplay', lambda sr: ['aplay', '-q', '-f', 'U8', '-c', '1', '-r', str(sr), '-t', 'raw',
                          '--buffer-size=1024', '--period-size=256', '-']),
    ('play', lambda sr: ['play', '-q', '-t', 'u8', '-c', '1', '-r', str(sr), '-']),
    ('ffplay', lambda sr: ['ffplay', '-nodisp', '-loglevel', 'quiet', '-fflags', 'nobuffer',
                           '-probesize', '32', '-analyzeduration', '0', '-f', 'u8',
                           '-ar', str(sr), '-ac', '1', '-i', '-']),
)
# Ce qu'on écrit d'un coup au démarrage d'un flux, pour remplir tout de suite
# le seuil de démarrage du lecteur (0 si le lecteur démarre sans seuil).
BACKEND_PREROLL = {'aplay': 1102, 'play': 441, 'ffplay': 441, 'pacat': 0}


class AudioBackend:
    """Envoie le flux 8 bits au premier lecteur disponible. Si un lecteur meurt
    (périphérique occupé, session Pulse qui change…), on passe au suivant, et
    reset() permet de tout réessayer plus tard."""

    def __init__(self, sr, only=None):
        self.sr = sr
        self.only = only
        self.proc = None
        self.name = None
        self.i = 0
        self._spawn()

    def cmds(self):
        return [b for b in BACKEND_CMDS if not self.only or b[0] == self.only]

    def available(self):
        return self.proc is not None or self.i < len(self.cmds())

    def reset(self):
        self.i = 0

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            self.proc = None

    def _spawn(self):
        import subprocess as sp
        cmds = self.cmds()
        while self.i < len(cmds):
            name, make = cmds[self.i]
            self.i += 1
            try:
                p = sp.Popen(make(self.sr), stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            except OSError:
                continue
            time.sleep(0.25)                      # le laisser ouvrir le périphérique
            if p.poll() is None:
                self.proc, self.name = p, name
                return True
            try:
                p.stdin.close()
            except Exception:
                pass
            p.wait()
        self.proc, self.name = None, None
        return False

    def write(self, data):
        while True:
            if self.proc is None and not self._spawn():
                return False
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
                return True
            except (BrokenPipeError, OSError, ValueError):
                self.close()


class Mixer:
    """Mixeur 8 bits : rejouer un son le coupe et le relance (comme Scratch).
    L'écriture est cadencée par une horloge de flux : on ne met jamais plus de
    données dans le lecteur qu'il n'en consomme, sinon la latence s'accumule."""

    def __init__(self, samples, sr, only=None):
        self.samples = samples or {}
        self.sr = sr
        self.only = only
        self.out = AudioBackend(sr, only)
        self.lock = threading.Lock()
        self.live = {}
        self.events = []
        self.ev_i = 0
        self.playing = False
        self.streaming = False
        self.stream_t0 = 0.0
        self.stream_pos = 0
        self.error = None
        self.last_try = 0.0
        threading.Thread(target=self._run, daemon=True).start()

    def available(self):
        return self.out.available()

    def set_samples(self, samples, sr):
        """Change de sons à chaud (pak chargé dans le navigateur)."""
        self.stop()
        with self.lock:
            self.samples = samples
            self.sr = sr
            self.streaming = False
        self.out.close()
        self.out = AudioBackend(sr, self.only)

    def trigger(self, key):
        sig = self.samples.get(key)
        if not sig or len(sig) < 2:
            return
        with self.lock:
            self.live[key] = [sig, 0]

    def play_events(self, events):
        with self.lock:
            self.live = {}
            self.events = sorted(events)
            self.ev_i = 0
            self.playing = True
            self.streaming = False

    def stop(self):
        with self.lock:
            self.live = {}
            self.events = []
            self.ev_i = 0
            self.playing = False

    def _mix(self, n):
        acc = [0] * n
        done = []
        for key, st in self.live.items():
            sig, pos = st
            m = min(len(sig) - pos, n)
            for i in range(m):
                acc[i] += sig[pos + i]
            if pos + m >= len(sig):
                done.append(key)
            else:
                st[1] = pos + m
        for key in done:
            del self.live[key]
        half = int(128 * SCRATCH_VOLUME)
        return bytes(128 + max(-half, min(half, v)) for v in acc)

    def _run(self):
        blk = self.sr // 20
        while True:
            time.sleep(0.004)
            now = time.time()
            with self.lock:
                if not self.playing and not self.live:
                    self.streaming = False
                    continue
                if not self.streaming:
                    self.streaming = True
                    self.stream_t0 = now
                    self.stream_pos = 0
                    n = BACKEND_PREROLL.get(self.out.name, 441)
                    if n < 16:
                        continue
                else:
                    allowed = int((now - self.stream_t0) * self.sr)
                    n = min(allowed - self.stream_pos, blk)
                    if n < 16:
                        continue
                if self.playing:
                    while self.ev_i < len(self.events) and self.events[self.ev_i][0] * self.sr <= self.stream_pos + n:
                        key = self.events[self.ev_i][1]
                        self.ev_i += 1
                        sig = self.samples.get(key)
                        if sig and len(sig) > 1:
                            self.live[key] = [sig, 0]
                data = self._mix(n)
                self.stream_pos += n
            if self.out.proc is None:
                if now - self.last_try >= 3:
                    self.last_try = now
                    self.out.reset()
                    if self.out._spawn():
                        self.error = None
                    else:
                        self.error = 'aucun lecteur audio (aplay, pacat, play, ffplay) — nouvelle tentative dans 3 s'
            elif not self.out.write(data):
                self.error = 'audio coupé — nouvelle tentative dans 3 s'


# ═══════════════════════════════════════════ rendu WAV (export) ═══════════
def render_song(bpm, pages, samples, sr, repeats=1):
    """Port du rendu du codec, en Python pur : une colonne = 1/4 de temps,
    rejouer un même son le coupe et le relance."""
    col_s = 0.25 * 60.0 / bpm
    plan = {}
    n_col = 0
    for _ in range(max(1, repeats)):
        for pg in pages:
            for row in range(C.ROWS):
                for col in range(C.COLS):
                    code = pg[row * C.COLS + col]
                    if not code:
                        continue
                    start = int(round((n_col + col) * col_s * sr))
                    mask = C.CODE2MASK[code]
                    for b, ch in enumerate(CHANNELS):
                        if mask[b] == '1' and not (ch == 'noise' and row < 8):
                            plan.setdefault((ch, 24 - row), []).append(start)
            n_col += C.COLS
    longest = max((len(v) for v in samples.values()), default=0)
    total = int(round(n_col * col_s * sr)) + longest + sr // 4
    out = [0] * total
    for key, starts in plan.items():
        sig = samples.get(key)
        if not sig or len(sig) < 2:
            continue
        starts = sorted(set(starts))
        for i, s in enumerate(starts):
            length = len(sig) if i + 1 == len(starts) else min(len(sig), starts[i + 1] - s)
            if s + length > total:
                length = total - s
            for j in range(max(0, length)):
                out[s + j] += sig[j]
    peak = max((abs(v) for v in out), default=0)
    factor = 128.0
    if peak * factor > 32000:
        factor = 32000.0 / peak
    pcm = array.array('h', (max(-32767, min(32767, int(v * factor))) for v in out))
    if sys.byteorder == 'big':
        pcm.byteswap()
    return pcm.tobytes(), n_col * col_s


def write_wav(path, pcm, sr):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)


# ═══════════════════════════════════════════════════ l'éditeur ════════════
X0, Y0 = 5, 3


class App:
    def __init__(self, screen, args):
        self.screen = screen
        self.args = args
        self.samples, self.sr, self.snd_msg = load_samples(args)
        self.mixer = Mixer({} if args.silent else self.samples, self.sr, only=args.audio)
        if args.silent:
            self.snd_msg = 'sons : coupés (--silent)'
        self.bpm, self.loop = 150, 0
        self.pages = [[0] * C.PAGE_CELLS]
        self.page = 0
        self.cursor = [12, 0]
        self.brush = 0
        self.audition = False
        self.repeats = 1
        self.playing = False
        self.nodelay_on = False
        self.msg = ('o : fichiers (codes, .mid, .pak) — ? : aide', P_INFO)
        self.path = 'chanson'
        self._compact = None
        self._pagestrs = None
        self.setup_colors()
        if args.open:
            self.open_file(args.open)

    def setup_colors(self):
        self.color = False
        try:
            curses.start_color()
        except curses.error:
            return
        self.color = True
        bg = -1
        try:
            curses.use_default_colors()
        except curses.error:
            bg = curses.COLOR_BLACK
        for pair, fg in ((P_PA12, curses.COLOR_CYAN), (P_PA25, curses.COLOR_MAGENTA),
                         (P_PA50, curses.COLOR_RED), (P_TRI, curses.COLOR_YELLOW),
                         (P_NOI, curses.COLOR_GREEN), (P_DIM, curses.COLOR_BLACK),
                         (P_HEAD, curses.COLOR_CYAN), (P_ERR, curses.COLOR_RED),
                         (P_OK, curses.COLOR_GREEN), (P_INFO, curses.COLOR_YELLOW),
                         (P_CUR, curses.COLOR_WHITE)):
            try:
                curses.init_pair(pair, fg, bg)
            except curses.error:
                pass

    def cp(self, pair):
        return curses.color_pair(pair) if self.color else 0

    def readkey(self):
        """getch avec repli : décode les flèches même si le terminfo ne les
        connaît qu'en mode application (xterm envoie \\x1b[A..D en mode normal)."""
        ch = self.screen.getch()
        if ch != 27:
            return ch
        if not self.nodelay_on:
            self.screen.nodelay(True)
        try:
            c2 = self.screen.getch()
            if c2 in (ord('O'), ord('[')):
                c3 = self.screen.getch()
                return {ord('A'): curses.KEY_UP, ord('H'): curses.KEY_UP,
                        ord('B'): curses.KEY_DOWN, ord('F'): curses.KEY_END,
                        ord('C'): curses.KEY_RIGHT, ord('D'): curses.KEY_LEFT,
                        }.get(c3, None)
            if c2 == -1:
                return 27
            return None
        finally:
            if not self.nodelay_on:
                self.screen.nodelay(False)

    # ---------- état ----------
    def grid(self):
        return self.pages[self.page]

    def touch(self):
        self._compact = None
        self._pagestrs = None

    def page_strings(self):
        if self._pagestrs is None:
            self._pagestrs = [C.grid_to_page(p) for p in self.pages]
        return self._pagestrs

    def compact(self):
        if self._compact is None:
            self._compact = C.compact_encode(self.bpm, self.loop, self.page_strings())
        return self._compact

    def old_len(self):
        return len('\n'.join(C.build_code(self.bpm, self.loop, self.page_strings()))) + 1

    def set_song(self, ok, bpm, loop, pages):
        self.bpm, self.loop = bpm, loop
        self.pages = [[int(v) for v in C.page_to_grid(p)] for p in pages]
        self.page = 0
        self.cursor = [12, 0]
        self.touch()
        if self.mixer.playing:
            self.stop()

    # ---------- notes ----------
    def note_key(self, ch, row):
        if ch == 'noise' and row < 8:
            return None
        return '%s-%d' % (ch, 24 - row)

    def play_note(self, ch, row):
        key = self.note_key(ch, row)
        if key:
            self.mixer.trigger(key)

    def play_scale(self):
        if not self.mixer.available() or self.args.silent:
            return
        ch = CHANNELS[self.brush]
        for i, row in enumerate((23, 16, 11)):
            threading.Timer(0.02 + i * 0.16, self.play_note, args=(ch, row)).start()

    # ---------- dessin ----------
    def cell(self, code):
        """-> (caractère gauche, caractère droite, couleur gauche, couleur droite)."""
        mask = C.CODE2MASK[code]
        parts = []
        for b in range(3):
            if mask[b] == '1':
                parts.append((PULSE_CHAR[b], (P_PA12, P_PA25, P_PA50)[b]))
        tri, noi = mask[3] == '1', mask[4] == '1'
        if tri and noi:
            parts.append((BOTH_CHAR, P_NOI))
        elif tri:
            parts.append((TRI_CHAR, P_TRI))
        elif noi:
            parts.append((NOI_CHAR, P_NOI))
        if not parts:
            return None
        if len(parts) > 2:
            parts = [parts[0], (BOTH_CHAR, P_NOI)]
        if len(parts) == 1:
            return parts[0][0], ' ', parts[0][1], P_DIM
        return parts[0][0], parts[1][0], parts[0][1], parts[1][1]

    def draw(self, playcol=-1):
        s = self.screen
        h, w = s.getmaxyx()
        s.erase()
        w -= 1
        # barre de titre
        title = ' 8-BIT MUSIC MAKER · terminal '
        snd = self.snd_msg
        s.addstr(0, 0, title, self.cp(P_HEAD) | curses.A_BOLD)
        s.addstr(0, min(w - len(snd), len(title) + 2), snd,
                 self.cp(P_OK if self.samples else P_ERR))
        # pinceaux
        seg, x = ' Forme : ', 0
        s.addstr(1, 0, seg, curses.A_BOLD)
        x = len(seg)
        for i, (car, name) in enumerate((('░', '12,5 %'), ('▒', '25 %'), ('▓', '50 %'),
                                         (TRI_CHAR, 'Triangle'), (NOI_CHAR, 'Bruit'))):
            pair = (P_PA12, P_PA25, P_PA50, P_TRI, P_NOI)[i]
            seg = '%d %s %s   ' % (i + 1, car, name)
            attr = self.cp(pair) | (curses.A_REVERSE if i == self.brush else curses.A_DIM)
            try:
                s.addstr(1, x, seg, attr)
            except curses.error:
                pass
            x += len(seg)
        # numéros de temps
        for c in range(0, C.COLS, 4):
            num = str(self.page * 8 + c // 4 + 1)
            try:
                s.addstr(Y0 - 1, X0 + c * 2, num, curses.A_DIM)
            except curses.error:
                pass
        # grille
        g = self.grid()
        cr, cc = self.cursor
        for r in range(C.ROWS):
            m = 83 - r
            y = Y0 + r
            if y >= h:
                break
            dimrow = r < 8
            label = note_name(m).ljust(3)
            attr = curses.A_DIM if (m % 12 in BLACK or dimrow) else curses.A_NORMAL
            try:
                s.addstr(y, 0, label + ' ', attr)
            except curses.error:
                pass
            for c in range(C.COLS):
                x = X0 + c * 2
                if x + 1 >= w:
                    break
                code = g[r * C.COLS + c]
                if code:
                    cell = self.cell(code)
                    if cell:
                        lch, rch, lp, rp = cell
                        try:
                            s.addstr(y, x, lch, self.cp(lp))
                            s.addstr(y, x + 1, rch, self.cp(rp))
                        except curses.error:
                            pass
                else:
                    lch, rch = ' ', ' '
                    if c % 4 == 0:
                        lch = '│'
                        try:
                            s.addstr(y, x, '│', curses.A_DIM)
                        except curses.error:
                            pass
                if (r, c) == (cr, cc):
                    try:
                        s.addstr(y, x, lch, curses.A_REVERSE | curses.A_BOLD)
                        s.addstr(y, x + 1, rch, curses.A_REVERSE | curses.A_BOLD)
                    except curses.error:
                        pass
                elif c == playcol:
                    try:
                        s.addstr(y, x, lch, curses.A_REVERSE)
                        s.addstr(y, x + 1, rch, curses.A_REVERSE)
                    except curses.error:
                        pass
        # barres du bas
        dur = self.page_count() * C.COLS * 0.25 * 60.0 / self.bpm * self.repeats
        info = ' BPM %d   boucle %s   passages %d   page %d/%d   morceau %s   code %d car.' % (
            self.bpm, 'oui' if self.loop else 'non', self.repeats, self.page + 1,
            self.page_count(), self.fmt(dur), len(self.compact()))
        y = Y0 + C.ROWS
        if y < h:
            s.addstr(y, 0, info[:w], curses.A_BOLD)
        y += 1
        if y < h:
            hint = ' ←↓↑→ déplacer  ENTRÉE poser  x effacer  ESPACE lecture  1-5 forme  b BPM  L boucle' \
                   '  , . page  +/- page  v écouter  o fichiers  s sauver  e WAV  c code  ? aide  q quitter'
            s.addstr(y, 0, hint[:w], curses.A_DIM)
        y += 1
        if y < h:
            text, pair = self.msg
            s.addstr(y, 0, ' ' + text[:w - 1], self.cp(pair))
        s.refresh()

    @staticmethod
    def fmt(t):
        t = max(0, t)
        return '%d:%02d' % (int(t) // 60, int(t) % 60)

    def page_count(self):
        return len(self.pages)

    def say(self, text, pair=P_INFO):
        self.msg = (text, pair)

    # ---------- actions ----------
    def place(self):
        r, c = self.cursor
        i = r * C.COLS + c
        g = self.grid()
        mask = list(C.CODE2MASK[g[i]])
        if self.brush == 4 and r < 8:
            self.say('le bruit existe seulement de C4 à D#5 (lignes 8 à 23)', P_ERR)
            return
        b = self.brush
        if mask[b] == '1':
            mask[b] = '0'
            placed = False
        else:
            if b < 3:
                for j in range(3):
                    mask[j] = '0'
            mask[b] = '1'
            placed = True
        code = C.NOTEINFO.index(''.join(mask))
        g[i] = code
        self.touch()
        if placed:
            self.play_note(CHANNELS[b], r)

    def erase(self):
        r, c = self.cursor
        i = r * C.COLS + c
        mask = list(C.CODE2MASK[self.grid()[i]])
        mask[self.brush] = '0'
        self.grid()[i] = C.NOTEINFO.index(''.join(mask))
        self.touch()

    def clear_cell(self):
        r, c = self.cursor
        self.grid()[r * C.COLS + c] = 0
        self.touch()

    def move(self, dr, dc):
        r, c = self.cursor
        self.cursor = [max(0, min(C.ROWS - 1, r + dr)), max(0, min(C.COLS - 1, c + dc))]
        if self.audition and (dr or dc):
            self.play_note(CHANNELS[self.brush], self.cursor[0])

    def set_page(self, p):
        self.page = max(0, min(self.page_count() - 1, p))
        self.cursor[1] = min(self.cursor[1], C.COLS - 1)

    def add_page(self):
        if self.page_count() >= C.MAX_PAGES:
            self.say('99 pages maximum', P_ERR)
            return
        self.pages.insert(self.page + 1, [0] * C.PAGE_CELLS)
        self.set_page(self.page + 1)
        self.touch()

    def del_page(self):
        if self.page_count() <= 1:
            self.pages[0] = [0] * C.PAGE_CELLS
        else:
            self.pages.pop(self.page)
            self.set_page(self.page)
        self.touch()

    def build_events(self):
        col_s = 0.25 * 60.0 / self.bpm
        events = []
        n = 0
        for _ in range(self.repeats):
            for pg in self.pages:
                for row in range(C.ROWS):
                    for col in range(C.COLS):
                        code = pg[row * C.COLS + col]
                        if not code:
                            continue
                        mask = C.CODE2MASK[code]
                        for b, ch in enumerate(CHANNELS):
                            if mask[b] == '1' and not (ch == 'noise' and row < 8):
                                events.append(((n + col) * col_s, '%s-%d' % (ch, 24 - row)))
                n += C.COLS
        return events, n * col_s

    def play(self):
        if self.playing:
            self.stop()
            return
        events, dur = self.build_events()
        self.mixer.play_events(events)
        self.playing = True
        t0 = time.time()
        self.nodelay_on = True
        self.screen.nodelay(True)
        col_s = 0.25 * 60.0 / self.bpm
        try:
            while self.playing:
                t = time.time() - t0
                if t > dur + 0.3:
                    break
                col = t / col_s
                pg, pc = int(col // C.COLS) % self.page_count(), int(col % C.COLS)
                if pg != self.page:
                    self.page = pg
                self.say('lecture %s / %s — ESPACE pour arrêter' % (self.fmt(min(t, dur)), self.fmt(dur)), P_OK)
                self.draw(pc)
                ch = self.readkey()
                if ch in (ord(' '), 27, ord('q')):
                    break
                curses.napms(30)
        finally:
            self.stop()

    def stop(self):
        self.mixer.stop()
        self.playing = False
        self.nodelay_on = False
        self.screen.nodelay(False)
        self.say('o : fichiers (codes, .mid, .pak) — ? : aide')
        self.draw()

    # ---------- fichiers ----------
    def prompt(self, label, default=''):
        s = self.screen
        h, w = s.getmaxyx()
        y = Y0 + C.ROWS + 2
        if y >= h - 1:
            y = h - 2
        text = default
        s.addstr(y, 0, (' ' + label + text)[:w - 1], curses.A_REVERSE)
        s.clrtoeol()
        s.refresh()
        curses.curs_set(1)
        try:
            while True:
                ch = self.readkey()
                if ch in (10, 13):
                    return text
                if ch == 27:
                    return None
                if ch in (curses.KEY_BACKSPACE, curses.KEY_DC, 127, 8):
                    text = text[:-1]
                elif ch == curses.KEY_RESIZE:
                    return None
                elif 32 <= ch < 127:
                    text += chr(ch)
                s.addstr(y, 0, (' ' + label + text)[:w - 1], curses.A_REVERSE)
                s.clrtoeol()
                s.refresh()
        finally:
            curses.curs_set(0)

    def expand(self, path):
        return os.path.expanduser(os.path.expandvars(path.strip().strip('"').strip("'")))

    def open_file(self, path):
        path = self.expand(path)
        try:
            if path.lower().endswith(('.mid', '.midi')):
                try:
                    import mido  # noqa: F401
                except ImportError:
                    self.say('MIDI : installe mido (pip install mido) pour ouvrir des .mid', P_ERR)
                    return
                code = C.midi2code(path, verbose=False)
                ok, bpm, loop, pages = C.verify(code)
            else:
                with open(path, 'r', encoding='utf-8', errors='replace') as f:
                    ok, bpm, loop, pages = C.verify(f.read().split('\n'))
        except OSError as e:
            self.say('lecture impossible : %s' % e, P_ERR)
            return
        if not pages:
            self.say('code invalide (BPM / boucle / checksum / pages introuvables)', P_ERR)
            return
        self.set_song(ok, bpm, loop, pages)
        self.path = os.path.basename(os.path.splitext(path)[0]) or 'chanson'
        self.say('%s · %d page(s) · BPM %d · checksum %s' % (
            os.path.basename(path), len(pages), bpm, 'OK' if ok else 'INCORRECT (chargé quand même)'),
            P_OK if ok else P_ERR)

    def do_open(self):
        self.browse()

    def load_pak_file(self, path):
        loaded = load_pak(path)
        if not loaded:
            self.say('pak illisible : %s' % os.path.basename(path), P_ERR)
            return
        samples, sr = loaded
        self.mixer.stop()
        self.mixer.set_samples(samples, sr)
        self.samples, self.sr = samples, sr
        self.snd_msg = 'sons : %s (%d échantillons, %d Hz)' % (os.path.basename(path), len(samples), sr)
        self.say('%s chargé : %d échantillons à %d Hz' % (os.path.basename(path), len(samples), sr), P_OK)

    def browse(self):
        """Navigateur des fichiers compatibles du dossier courant :
        codes .txt (compact ou ancien), .mid, et .pak de sons."""
        folder = getattr(self, 'browse_dir', None) or os.getcwd()
        sel = top = 0
        while True:
            rows = [('..', 'dir', 0, 0)] + scan_dir(folder)
            h, w = self.screen.getmaxyx()
            wh, ww = min(h - 4, 26), min(w - 6, 88)
            if wh < 8 or ww < 40:
                self.say('fenêtre trop petite pour le navigateur', P_ERR)
                return
            win = curses.newwin(wh, ww, 1, (w - ww) // 2)
            win.box()
            show = folder
            if len(show) > ww - 12:
                show = '…' + show[-(ww - 14):]
            win.addstr(0, 2, ' ouvrir — %s ' % show, curses.A_BOLD)
            visible = wh - 3
            sel = max(0, min(len(rows) - 1, sel))
            top = max(0, min(sel, max(0, len(rows) - visible)))
            top = min(top, sel)
            if not rows:
                win.addstr(1, 2, '(aucun fichier compatible ici)', curses.A_DIM)
            for i in range(visible):
                idx = top + i
                if idx >= len(rows):
                    break
                name, kind, size, _ = rows[idx]
                label = name + ('/' if kind == 'dir' else '')
                pad = ' ' * max(1, ww - 6 - len(label))
                line = ' %s%s[%s%s]' % (label[:ww - 22], pad, KIND_LABEL[kind],
                                        ', ' + human_size(size) if kind != 'dir' else '')
                attr = curses.A_REVERSE if idx == sel else (curses.A_DIM if kind == 'dir' else curses.A_NORMAL)
                try:
                    win.addstr(i + 1, 1, line[:ww - 2], attr)
                except curses.error:
                    pass
            foot = ' ↑↓ choisir · ENTRÉE ouvrir · d dossier · t chemin · a rafraîchir · ÉCHAP annuler'
            try:
                win.addstr(wh - 2, 1, foot[:ww - 2], curses.A_DIM)
            except curses.error:
                pass
            win.refresh()
            ch = self.readkey()
            if ch in (27, ord('q')):
                return
            if ch in (curses.KEY_UP, ord('k')):
                sel -= 1
            elif ch in (curses.KEY_DOWN, ord('j')):
                sel += 1
            elif ch in (curses.KEY_PPAGE,):
                sel -= visible
            elif ch in (curses.KEY_NPAGE,):
                sel += visible
            elif ch == curses.KEY_RESIZE:
                continue
            elif ch in (10, 13):
                if not rows:
                    continue
                name, kind, size, _ = rows[sel]
                path = os.path.join(folder, name)
                if kind == 'dir':
                    if name == '..':
                        folder = os.path.dirname(folder) or '/'
                    else:
                        folder = path
                    sel = top = 0
                elif kind == 'pak':
                    self.load_pak_file(path)
                    self.browse_dir = folder
                    return
                else:
                    self.browse_dir = folder
                    self.open_file(path)
                    return
            elif ch == ord('d'):
                p = self.prompt('dossier : ', folder)
                if p:
                    p = self.expand(p)
                    if os.path.isdir(p):
                        folder, sel, top = p, 0, 0
                    else:
                        self.say('dossier introuvable : %s' % p, P_ERR)
            elif ch == ord('t'):
                p = self.prompt('ouvrir : ', '')
                if p:
                    self.browse_dir = folder
                    self.open_file(p)
                    return
            elif ch == ord('a'):
                continue

    def save(self, compact=True):
        name = ('%s_compact.txt' if compact else '%s_code.txt') % self.path
        p = self.prompt('enregistrer : ', name)
        if not p:
            return
        p = self.expand(p)
        try:
            if compact:
                text = self.compact() + '\n'
            else:
                text = '\n'.join(C.build_code(self.bpm, self.loop, self.page_strings())) + '\n'
            with open(p, 'w', newline='\n') as f:
                f.write(text)
        except OSError as e:
            self.say('écriture impossible : %s' % e, P_ERR)
            return
        self.say('écrit : %s (%d caractères) · checksum OK' % (os.path.basename(p), len(text) - 1), P_OK)

    def export_wav(self):
        if not self.samples:
            self.say('export WAV : aucun son chargé (--pak ou --sounds)', P_ERR)
            return
        p = self.prompt('exporter WAV : ', self.path + '.wav')
        if not p:
            return
        p = self.expand(p)
        self.say('rendu WAV en cours…')
        self.draw()
        try:
            pcm, dur = render_song(self.bpm, self.pages, self.samples, self.sr, self.repeats)
            write_wav(p, pcm, self.sr)
        except OSError as e:
            self.say('écriture impossible : %s' % e, P_ERR)
            return
        self.say('écrit : %s (%s)' % (os.path.basename(p), self.fmt(dur)), P_OK)

    # ---------- popups ----------
    def show_code(self):
        code = self.compact()
        h, w = self.screen.getmaxyx()
        wh = min(h - 2, 12)
        ww = min(w - 4, 80)
        win = curses.newwin(wh, ww, (h - wh) // 2, (w - ww) // 2)
        win.box()
        win.addstr(0, 2, ' code compact · %d caractères (ancien format : %d) · y : copier · autre touche : fermer '
                   % (len(code), self.old_len()), curses.A_BOLD)
        body = [code[i:i + ww - 4] for i in range(0, len(code), ww - 4)]
        for i, line in enumerate(body[:wh - 2]):
            win.addstr(i + 1, 2, line)
        win.refresh()
        ch = self.readkey()
        if ch == ord('y'):
            try:
                import base64
                seq = '\033]52;c;%s\07' % base64.b64encode(code.encode()).decode()
                sys.stdout.write(seq)
                sys.stdout.flush()
                self.say('code copié dans le presse-papiers (OSC 52)', P_OK)
            except Exception:
                self.say('copie impossible dans ce terminal', P_ERR)

    def show_help(self):
        lines = [
            '←↓↑→ ou h j k l   déplacer le curseur        1-5  forme (pulse/triangle/bruit)',
            'ENTRÉE            poser ou retirer la forme   x    effacer la forme',
            'X (majuscule)     vider la cellule            ESPACE  lecture / stop',
            ', et . ou PgUp/PgDn  page précédente / suivante',
            '+ / -             ajouter / supprimer une page',
            'b  BPM (100-400)      L  boucle (bit du code)     r  passages (lecture, WAV)',
            'v  écouter la ligne     n  écoute auto au déplacement',
            'o  navigateur de fichiers : codes .txt, .mid, sons .pak',
            's  enregistrer le code compact    S  enregistrer l ancien format',
            'e  exporter en WAV (tes sons, comme Scratch : volume 50, rejeu = coupe)',
            'c  voir le code compact   y  le copier (presse-papiers du terminal)',
            '?  cette aide      q  quitter   (h j k l = déplacer le curseur)',
            '',
            'Grille identique au projet Scratch : 24 lignes x 32 colonnes, 1 colonne =',
            '1/4 de temps. Triangle : une octave plus bas. Bruit : lignes 8 à 23.',
            '░ ▒ ▓ = pulse 12,5 / 25 / 50 %   ≈ = triangle   ≡ = bruit   ✕ = tri+bruit',
        ]
        h, w = self.screen.getmaxyx()
        wh = min(h - 2, len(lines) + 2)
        ww = min(w - 4, 84)
        win = curses.newwin(wh, ww, (h - wh) // 2, (w - ww) // 2)
        win.box()
        win.addstr(0, 2, ' aide · une touche pour fermer ', curses.A_BOLD)
        for i, line in enumerate(lines[:wh - 2]):
            win.addstr(i + 1, 2, line[:ww - 4])
        win.refresh()
        self.readkey()

    def set_bpm(self):
        p = self.prompt('BPM (100-400) : ', str(self.bpm))
        if p:
            try:
                v = int(p.strip())
            except ValueError:
                self.say('BPM invalide', P_ERR)
                return
            self.bpm = max(100, min(400, v))
            self.touch()

    # ---------- boucle ----------
    def run(self):
        s = self.screen
        s.keypad(True)
        try:
            curses.putp(curses.tigetstr('smkx') or b'')
        except curses.error:
            pass
        curses.curs_set(0)
        s.nodelay(False)
        if s.getmaxyx()[0] < Y0 + C.ROWS + 3 or s.getmaxyx()[1] < 78:
            s.addstr(0, 0, 'Fenêtre trop petite : 80 x 30 minimum (grille 24 x 32). Agrandis-la et relance.')
            s.getch()
            return
        self.draw()
        while True:
            ch = self.readkey()
            if ch == curses.KEY_RESIZE:
                self.draw()
                continue
            if self.mixer.error:
                self.say(self.mixer.error, P_ERR)
                self.mixer.error = None
            if ch in (curses.KEY_UP, ord('k')):
                self.move(-1, 0)
            elif ch in (curses.KEY_DOWN, ord('j')):
                self.move(1, 0)
            elif ch in (curses.KEY_LEFT, ord('h')):
                self.move(0, -1)
            elif ch in (curses.KEY_RIGHT, ord('l')):
                self.move(0, 1)
            elif ord('1') <= ch <= ord('5'):
                self.brush = ch - ord('1')
                self.play_scale()
            elif ch in (10, 13):
                self.place()
            elif ch in (ord('x'), curses.KEY_DC, curses.KEY_BACKSPACE, 127):
                self.erase()
            elif ch == ord('X'):
                self.clear_cell()
            elif ch == ord(' '):
                self.play()
            elif ch in (ord(','), curses.KEY_PPAGE):
                self.set_page(self.page - 1)
            elif ch in (ord('.'), curses.KEY_NPAGE):
                self.set_page(self.page + 1)
            elif ch in (ord('+'), ord('=')):
                self.add_page()
            elif ch in (ord('-'), ord('_')):
                self.del_page()
            elif ch == ord('b'):
                self.set_bpm()
            elif ch == ord('L'):
                self.loop = 1 - self.loop
                self.touch()
                self.say('boucle %s' % ('activée' if self.loop else 'désactivée'))
            elif ch == ord('r'):
                p = self.prompt('passages (1-20) : ', str(self.repeats))
                if p and p.strip().isdigit():
                    self.repeats = max(1, min(20, int(p.strip())))
            elif ch == ord('v'):
                self.play_note(CHANNELS[self.brush], self.cursor[0])
            elif ch == ord('n'):
                self.audition = not self.audition
                self.say('écoute auto %s' % ('activée' if self.audition else 'désactivée'))
            elif ch == ord('o'):
                self.do_open()
            elif ch == ord('s'):
                self.save(compact=True)
            elif ch == ord('S'):
                self.save(compact=False)
            elif ch == ord('e'):
                self.export_wav()
            elif ch == ord('c'):
                self.show_code()
            elif ch in (ord('?'), curses.KEY_F1):
                self.show_help()
            elif ch in (ord('q'), ord('Q')):
                return
            else:
                continue
            self.draw()


def main():
    ap = argparse.ArgumentParser(description='8-Bit Music Maker — édition terminal')
    ap.add_argument('--pak', default=None, help='fichier sounds.pak (défaut : à côté du script)')
    ap.add_argument('--sounds', default=None, help='dossier de .wav si pas de pak')
    ap.add_argument('--open', default=None, metavar='FICHIER', help='charger un code .txt ou un .mid')
    ap.add_argument('--silent', action='store_true', help='pas d audio (édition seule)')
    ap.add_argument('--audio', default=None, choices=['aplay', 'pacat', 'play', 'ffplay'],
                    help='forcer le lecteur audio (sinon détection automatique)')
    args = ap.parse_args()
    os.environ.setdefault('ESCDELAY', '25')
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        curses.wrapper(lambda s: App(s, args).run())
    except curses.error as e:
        sys.exit('terminal incapable de lancer curses : %s' % e)


if __name__ == '__main__':
    main()
