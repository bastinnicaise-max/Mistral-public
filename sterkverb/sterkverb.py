#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
════════════════════════════════════════════════════════════════════════
  STERK!VERB — Révise tes verbes irréguliers néerlandais, en terminal !
════════════════════════════════════════════════════════════════════════

  100% clavier · 100% terminal · sons 100% PC-speaker (commande `beep`)

  Lancement :   python3 sterkverb.py

  Son : installe le programme `beep` (Debian/Ubuntu : sudo apt install beep,
  puis sudo modprobe pcspkr). Sans `beep` le jeu marche quand même, avec
  un simple "bip système" de secours. Sur certaines tours il faut lancer
  avec sudo (ou donner les droits sur le pcspkr) pour entendre les bips.

  Touches :  ←→↑↓  naviguer      ENTRÉE valider      RETOUR effacer
             ÉCHAP annuler/retour      M musique on/off      TAB colonne suivante

  Python 3 uniquement, aucune librairie externe. Tour 32 bits OK.
"""

import json
import math
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import termios
import threading
import time
import tty

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "sterkverb_verbes.json")
BEST_FILE = os.path.join(BASE_DIR, "sterkverb_record.json")

VERBS_PER_GAME = 10
PTS_FIELD = 100
PTS_PERFECT = 150
PARTIAL_NEAR = 0.3
PARTIAL_SWAP = 0.2
PARTIAL_MIN = 0.1
TIME_BONUS_MAX = 1500
TIME_BONUS_SPAN = 480.0
END_BONUS_PERFECT = 50
MASTER_STREAK = 3
HARD_MULT = 2
MASTERY_BONUS = 150

GRADES = [(0, "Novice"), (1000, "Apprenti"), (2500, "Compagnon"), (6000, "Chevalier"),
          (12000, "Vétéran"), (25000, "Maître"), (50000, "Mage"), (100000, "Légende")]

ESC = "\x1b"
RST = ESC + "[0m"
BOLD = ESC + "[1m"
DIM = ESC + "[2m"
HIDE_CUR = ESC + "[?25l"
SHOW_CUR = ESC + "[?25h"
ALT_ON = ESC + "[?1049h" + ESC + "[2J"
ALT_OFF = ESC + "[?1049l" + ESC + "[2J"


def F(n):
    return ESC + "[38;5;%dm" % n


def B(n):
    return ESC + "[48;5;%dm" % n


def AT(r, c):
    return ESC + "[%d;%dH" % (r + 1, c + 1)


RAINBOW = [196, 208, 226, 118, 46, 51, 39, 33, 21, 129, 201, 213]
GOLD = 220
GREEN = 46
RED = 196
CYAN = 51
PINK = 213
WHITE = 231
GREY = 240

DEFAULT_VERBS = [
    ["geven", "gaf", "gaven", "gegeven", "donner"],
    ["nemen", "nam", "namen", "genomen", "prendre"],
    ["komen", "kwam", "kwamen", "gekomen", "venir"],
    ["gaan", "ging", "gingen", "gegaan", "aller"],
    ["staan", "stond", "stonden", "gestaan", "être debout"],
    ["zien", "zag", "zagen", "gezien", "voir"],
    ["doen", "deed", "deden", "gedaan", "faire"],
    ["blijven", "bleef", "bleven", "gebleven", "rester"],
    ["schrijven", "schreef", "schreven", "geschreven", "écrire"],
    ["spreken", "sprak", "spraken", "gesproken", "parler"],
    ["eten", "at", "aten", "gegeten", "manger"],
    ["drinken", "dronk", "dronken", "gedronken", "boire"],
    ["lopen", "liep", "liepen", "gelopen", "marcher"],
    ["slapen", "sliep", "sliepen", "geslapen", "dormir"],
    ["lezen", "las", "lazen", "gelezen", "lire"],
    ["vinden", "vond", "vonden", "gevonden", "trouver"],
    ["beginnen", "begon", "begonnen", "begonnen", "commencer"],
    ["krijgen", "kreeg", "kregen", "gekregen", "obtenir"],
    ["denken", "dacht", "dachten", "gedacht", "penser"],
    ["brengen", "bracht", "brachten", "gebracht", "apporter"],
    ["kopen", "kocht", "kochten", "gekocht", "acheter"],
    ["zeggen", "zei", "zeiden", "gezegd", "dire"],
    ["weten", "wist", "wisten", "geweten", "savoir", "connaissance (≠ kennen)"],
    ["hebben", "had", "hadden", "gehad", "avoir"],
    ["zijn", "was", "waren", "geweest", "être"],
    ["kunnen", "kon", "konden", "gekund", "pouvoir", "capacité"],
    ["moeten", "moest", "moesten", "gemoeten", "devoir"],
    ["mogen", "mocht", "mochten", "gemogen", "pouvoir", "permission"],
    ["willen", "wilde", "wilden", "gewild", "vouloir"],
    ["vergeten", "vergat", "vergaten", "vergeten", "oublier"],
    ["helpen", "hielp", "hielpen", "geholpen", "aider"],
    ["stelen", "stal", "stalen", "gestolen", "voler", "dérober (≠ vliegen)"],
    ["winnen", "won", "wonnen", "gewonnen", "gagner"],
    ["zwemmen", "zwom", "zwommen", "gezwommen", "nager"],
    ["springen", "sprong", "sprongen", "gesprongen", "sauter"],
    ["zingen", "zong", "zongen", "gezongen", "chanter"],
    ["vechten", "vocht", "vochten", "gevochten", "se battre"],
    ["verliezen", "verloor", "verloren", "verloren", "perdre"],
    ["kiezen", "koos", "kozen", "gekozen", "choisir"],
    ["hangen", "hing", "hingen", "gehangen", "pendre"],
    ["vangen", "ving", "vingen", "gevangen", "attraper"],
    ["werpen", "wierp", "wierpen", "geworpen", "jeter"],
    ["binden", "bond", "bonden", "gebonden", "attacher"],
    ["zitten", "zat", "zaten", "gezeten", "être assis"],
    ["vallen", "viel", "vielen", "gevallen", "tomber"],
    ["dragen", "droeg", "droegen", "gedragen", "porter"],
    ["roepen", "riep", "riepen", "geroepen", "crier"],
    ["sterven", "stierf", "stierven", "gestorven", "mourir"],
    ["trekken", "trok", "trokken", "getrokken", "tirer"],
    ["begrijpen", "begreep", "begrepen", "begrepen", "comprendre"],
]

COL_LABELS = ["INFINITIEF", "VERLEDEN IK", "VERLEDEN WIJ", "VOLTOOID DW.", "FRANÇAIS"]
FORM_LABELS = COL_LABELS + ["NOTE (fac.)"]

ENCOURAGEMENTS = ["TOP !", "GÉNIAL !", "PERFECT !", "BIEN JOUÉ !", "GOED ZO !", "STARK !", "FORMIDABLE !"]

W, H = 100, 32
_rng = random.Random(7)
STARS = [(_rng.randrange(0, 40), _rng.randrange(0, 110), _rng.random() * 6) for _ in range(110)]


# ──────────────────────────────────────────────────────────────────────
# Sortie écran : repaint complet (grille de cellules) — zéro résidu
# ──────────────────────────────────────────────────────────────────────

def term_size():
    global W, H
    W, H = shutil.get_terminal_size((100, 32))


GRID = None
_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")


def frame_begin(keep=False):
    """Nouvelle frame : grille vide, ou copie de la frame précédente (overlays)."""
    global GRID
    if keep and GRID is not None:
        GRID = [row[:] for row in GRID]
    else:
        GRID = [[[" ", ""] for _ in range(W)] for _ in range(H)]


def put(r, c, s):
    if GRID is None or not (0 <= r < H) or c >= W or not s:
        return
    row = GRID[r]
    style = ""
    i = 0
    n = len(s)
    cc = c
    while i < n:
        ch = s[i]
        if ch == ESC:
            m = _CSI_RE.match(s, i)
            if m:
                code = m.group(0)
                if code == RST:
                    style = ""
                else:
                    style += code
                i = m.end()
                continue
            i += 1
            continue
        if 0 <= cc < W:
            row[cc] = (ch, style)
        cc += 1
        i += 1


def ctext(r, s, style=""):
    put(r, max(0, (W - len(s)) // 2), style + s + RST)


def flush():
    if GRID is None:
        return
    parts = []
    for r in range(H):
        row = GRID[r]
        parts.append(AT(r, 0))
        style = None
        for ch, st in row:
            if st != style:
                parts.append(st if st else (RST if style else ""))
                style = st
            parts.append(ch)
        if style:
            parts.append(RST)
    sys.stdout.write("".join(parts))
    sys.stdout.flush()


def clip(s, n):
    if n <= 0:
        return ""
    return s if len(s) <= n else s[: n - 1] + "…"


def marquee(txt, width, t, speed=5.0):
    txt = (txt or "").strip()
    if len(txt) <= width:
        return txt.center(width)
    pad = txt + " · "
    n = len(pad)
    off = int(t * speed) % n
    return (pad + pad)[off:off + width]


def shine_draw(r, c, text, base_style, t, speed=4.0, win=4):
    text = clip(text, max(4, W - c - 2))
    put(r, c, base_style + text + RST)
    n = len(text) + win + 6
    head = int((t * speed) % n) - win
    for k in range(win):
        p = head + k
        if 0 <= p < len(text):
            put(r, c + p, (F(226) if k == win - 1 else F(231)) + BOLD + text[p] + RST)


def center_x(s):
    return max(0, (W - len(s)) // 2)


def box(r, c, h, w, style="", title=None, tstyle=None, fill=None):
    put(r, c, style + "╔" + "═" * (w - 2) + "╗" + RST)
    put(r + h - 1, c, style + "╚" + "═" * (w - 2) + "╝" + RST)
    for i in range(1, h - 1):
        if fill:
            put(r + i, c + 1, fill + " " * (w - 2) + RST)
        put(r + i, c, style + "║" + RST)
        put(r + i, c + w - 1, style + "║" + RST)
    if title:
        ts = style if tstyle is None else tstyle
        tt = clip(" " + title + " ", w - 2)
        put(r, c + (w - len(tt)) // 2, ts + tt + RST)


def hint_bar(r, text, style=""):
    now = time.time()
    parts = re.split(r"(↑↓|←→|ENTRÉE|ÉCHAP|RETOUR|TAB|\b[ASMO]\b)", text)
    c = max(0, (W - len(text)) // 2)
    for p in parts:
        if not p:
            continue
        if KEY_GLOW.get(p, 0) > now:
            put(r, c, B(236) + F(226) + BOLD + p + RST)
        else:
            put(r, c, style + F(GREY) + p + RST)
        c += len(p)


def fmt_time(sec):
    return "%d:%02d" % (int(sec) // 60, int(sec) % 60)


# ──────────────────────────────────────────────────────────────────────
# Clavier (thread lecture + parsing des séquences)
# ──────────────────────────────────────────────────────────────────────

KEYS = None


class Keys:
    def __init__(self):
        self.q = queue.Queue()
        self.buf = b""
        self._old = None

    def start(self):
        self._old = termios.tcgetattr(0)
        tty.setraw(0)
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        if self._old is not None:
            try:
                termios.tcsetattr(0, termios.TCSADRAIN, self._old)
            except Exception:
                pass

    def _loop(self):
        while True:
            try:
                data = os.read(0, 512)
            except OSError:
                return
            if not data:
                return
            self.buf += data
            while True:
                tok, self.buf = self._parse(self.buf)
                if tok is None:
                    break
                if tok:
                    self.q.put(tok)

    @staticmethod
    def _parse(buf):
        if not buf:
            return None, buf
        b0 = buf[0]
        if b0 == 27:
            if len(buf) >= 3 and buf[1] == 91 and 65 <= buf[2] <= 68:
                return {65: "UP", 66: "DOWN", 67: "RIGHT", 68: "LEFT"}[buf[2]], buf[3:]
            if len(buf) >= 4 and buf[1] == 91 and buf[2] == 51 and buf[3] == 126:
                return "BS", buf[4:]
            return "ESC", buf[1:]
        if b0 in (3, 4):
            return "QUIT", buf[1:]
        if b0 in (13, 10):
            return "ENTER", buf[1:]
        if b0 in (8, 127):
            return "BS", buf[1:]
        if b0 == 9:
            return "TAB", buf[1:]
        if b0 < 32:
            return "", buf[1:]
        if b0 < 0x80:
            return ("CHAR", chr(b0)), buf[1:]
        n = 2 if b0 < 0xE0 else 3 if b0 < 0xF0 else 4
        if len(buf) < n:
            return None, buf
        try:
            ch = buf[:n].decode("utf-8")
        except UnicodeDecodeError:
            return "", buf[n:]
        return ("CHAR", ch), buf[n:]


def get_key(timeout=0.0):
    try:
        if timeout:
            k = KEYS.q.get(timeout=timeout)
        else:
            k = KEYS.q.get_nowait()
    except queue.Empty:
        return None
    _glow_key(k)
    return k


KEY_GLOW = {}
GLOW_MS = 0.45


def _glow_key(k):
    tok = {"UP": "↑↓", "DOWN": "↑↓", "LEFT": "←→", "RIGHT": "←→",
           "ENTER": "ENTRÉE", "ESC": "ÉCHAP", "TAB": "TAB",
           "BS": "RETOUR"}.get(k)
    if tok is None and isinstance(k, tuple) and k[0] == "CHAR":
        tok = k[1].upper()
    if tok:
        KEY_GLOW[tok] = time.time() + GLOW_MS


# ──────────────────────────────────────────────────────────────────────
# Son : effets + musique, 100% PC-speaker via `beep`
# ──────────────────────────────────────────────────────────────────────

# Musique : pouls régulier (~145 BPM) — la basse marque les temps 1 et 3,
# la mélodie remplit les croches : un métronome que l'oreille peut suivre.
# Trois pistes : "game" (énergique), "menu" (calme), "editor" (concentré).
# Chaque piste se termine sur la note qui ouvre la suivante : boucle sans accroc.

def _build_track(bars, note, gap):
    out = []
    for bar in bars:
        ev = []
        for half in bar:
            for f in half:
                ev.append((f, note))
                ev.append((0, gap))
        out.append(ev)
    return out

_GAME_BARS = [
    ((220, 659, 523, 659), (220, 880, 784, 659)),
    ((220, 659, 523, 659), (220, 587, 523, 587)),
    ((175, 523, 440, 523), (175, 698, 659, 523)),
    ((196, 494, 587, 784), (196, 880, 784, 659)),
    ((220, 659, 523, 659), (220, 880, 1047, 880)),
    ((175, 698, 659, 698), (175, 523, 587, 659)),
    ((196, 587, 494, 587), (196, 784, 659, 587)),
    ((220, 440, 523, 659), (220, 784, 587, 659)),
]
_MENU_BARS = [
    ((262, 523, 659, 784), (262, 784, 659, 523)),
    ((220, 440, 523, 659), (220, 659, 523, 440)),
    ((175, 349, 440, 523), (175, 523, 440, 349)),
    ((196, 392, 494, 587), (196, 587, 494, 392)),
]
_EDITOR_BARS = [
    ((220, 440, 0, 523), (220, 0, 440, 0)),
    ((175, 349, 0, 440), (175, 0, 349, 0)),
    ((196, 392, 0, 494), (196, 0, 587, 0)),
    ((220, 440, 523, 659), (220, 659, 523, 440)),
]
TRACKS = {
    "game": _build_track(_GAME_BARS, 150, 50),
    "menu": _build_track(_MENU_BARS, 220, 80),
    "editor": _build_track(_EDITOR_BARS, 170, 110),
}


def build_notes(name, **kw):
    if name == "move":
        return [(660, 25, 0)]
    if name == "nav":
        return [(520, 25, 0)]
    if name == "select":
        return [(523, 45, 0), (784, 75, 20)]
    if name == "back":
        return [(392, 50, 0), (294, 75, 20)]
    if name == "tick":
        return [(1350 + random.randint(-250, 250), 13, 0)]
    if name == "del":
        return [(700, 15, 0)]
    if name == "commit":
        return [(659, 35, 0), (880, 35, 0), (1047, 65, 15)]
    if name == "ok":
        return [(523, 70, 0), (659, 70, 0), (784, 70, 0), (1047, 150, 30)]
    if name == "err":
        return [(233, 130, 0), (175, 220, 30)]
    if name == "perfect":
        return [(659, 90, 0), (784, 90, 0), (988, 90, 0), (1319, 100, 0), (1047, 100, 20), (1319, 260, 50)]
    if name == "riser":
        return [(f, 30, 15) for f in range(180, 1500, 55)]
    if name == "explosion":
        return [(60, 320, 0), (90, 180, 50), (600, 20, 0), (450, 20, 25), (330, 20, 25),
                (230, 22, 25), (150, 26, 30), (95, 70, 30)]
    if name == "whoosh":
        return [(f, 12, 5) for f in range(350, 950, 75)]
    if name == "fanfare":
        return [(523, 110, 0), (523, 110, 30), (523, 110, 30), (659, 180, 0), (784, 180, 0), (1047, 340, 60)]
    if name == "record":
        return [(784, 90, 0), (988, 90, 0), (1175, 90, 0), (1568, 90, 0), (1319, 90, 20), (1568, 420, 60)]
    if name == "sad":
        return [(392, 150, 0), (349, 150, 30), (311, 150, 30), (262, 380, 40)]
    if name == "combo":
        s = int(kw.get("streak", 1))
        f = 600 + min(s, 10) * 60
        return [(f, 40, 0), (int(f * 1.25), 75, 20)]
    if name == "pop":
        return [(900, 22, 0), (1250, 22, 0)]
    if name == "good":
        return [(659, 55, 0), (988, 100, 20)]
    if name == "filled":
        return [(440, 55, 0), (440, 55, 45)]
    return []


class Speaker:
    def __init__(self):
        self.have_beep = shutil.which("beep") is not None
        self.works = False
        self.hint = ""
        self.music_on = False
        self.fx = queue.Queue()
        self.track = "menu"
        self.next_track = None
        self._bi = 0
        self._ei = 0
        self._last = {}
        if self.have_beep:
            try:
                rc = subprocess.run(["beep", "-f", "880", "-l", "40"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
                self.works = (rc == 0)
            except Exception:
                self.works = False
        if not self.works:
            self.hint = ("♪ son désactivé : commande 'beep' absente ou interdite "
                         "(sudo apt install beep · sudo modprobe pcspkr)")
        threading.Thread(target=self._loop, daemon=True).start()

    def sfx(self, name, **kw):
        if not self.have_beep:
            if name in ("ok", "err", "perfect", "record", "explosion"):
                self._bel()
            return
        now = time.time()
        if name in ("tick", "del", "move", "nav") and now - self._last.get(name, 0) < 0.045:
            return
        self._last[name] = now
        notes = build_notes(name, **kw)
        if notes and self.fx.qsize() < 8:
            self.fx.put((name, notes))

    def toggle_music(self):
        self.music_on = not self.music_on
        if self.music_on:
            self.sfx("select")
        return self.music_on

    def set_track(self, name):
        if name in TRACKS and name != self.next_track:
            self.next_track = name

    def _bel(self):
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:
            pass

    def _run(self, notes):
        args = ["beep"]
        first = True
        for f, l, d in notes:
            if f <= 0:
                continue
            if not first:
                args += ["-n"]
            first = False
            args += ["-f", str(int(f)), "-l", str(int(l))]
            if d:
                args += ["-D", str(int(d))]
        try:
            subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            self.works = False

    def _loop(self):
        while True:
            try:
                name, notes = self.fx.get(timeout=0.03)
                if self.works:
                    self._run(notes)
                continue
            except queue.Empty:
                pass
            if self.music_on and self.works:
                self._music_note()
            else:
                time.sleep(0.02)

    def _music_note(self):
        if self.next_track is not None and self._ei == 0:
            self.track = self.next_track
            self.next_track = None
            self._bi = 0
        bars = TRACKS.get(self.track) or TRACKS["menu"]
        bar = bars[self._bi % len(bars)]
        f, ms = bar[self._ei]
        self._ei += 1
        if self._ei >= len(bar):
            self._ei = 0
            self._bi += 1
        if f > 0:
            self._run([(f, min(ms, 280), 0)])
        else:
            time.sleep(ms / 1000.0)
        time.sleep(0.004)


SND = None


def sfx(name, **kw):
    if SND is not None:
        SND.sfx(name, **kw)


# ──────────────────────────────────────────────────────────────────────
# Données
# ──────────────────────────────────────────────────────────────────────

def load_verbs():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list) and data and all(
                    isinstance(v, list) and len(v) in (5, 6) for v in data):
                return [list(v) + [""] * (6 - len(v)) for v in data]
        except Exception:
            pass
    save_verbs([list(v) + [""] * (6 - len(v)) for v in DEFAULT_VERBS])
    return [list(v) + [""] * (6 - len(v)) for v in DEFAULT_VERBS]


def save_verbs(verbs):
    with open(DATA_FILE, "w", encoding="utf-8") as fh:
        json.dump(sorted(verbs, key=lambda v: v[0].lower()), fh, ensure_ascii=False, indent=1)


def load_stats():
    st = {"best": 0, "games": 0, "total": 0, "hard_mode": False, "verbstats": {}}
    if os.path.exists(BEST_FILE):
        try:
            with open(BEST_FILE, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                st["best"] = int(d.get("best", 0))
                st["games"] = int(d.get("games", 0))
                st["total"] = int(d.get("total", 0))
                st["hard_mode"] = bool(d.get("hard_mode", False))
                vs = d.get("verbstats")
                if isinstance(vs, dict):
                    for k, v in vs.items():
                        if isinstance(v, dict):
                            st["verbstats"][k] = {"f": int(v.get("f", 0)),
                                                  "o": int(v.get("o", 0)),
                                                  "s": int(v.get("s", 0))}
        except Exception:
            pass
    return st


def save_stats(stats):
    with open(BEST_FILE, "w", encoding="utf-8") as fh:
        json.dump(stats, fh)


def norm(s):
    return " ".join((s or "").split()).casefold()


def match_answer(mine, expected):
    m = norm(mine)
    if not m:
        return False
    alts = [norm(a) for a in re.split(r"[,;/]", expected or "") if a.strip()]
    return m in alts


def _lev(a, b, cap=3):
    if abs(len(a) - len(b)) >= cap:
        return cap
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (a[i - 1] != b[j - 1]))
        if min(cur) >= cap:
            return cap
        prev = cur
    return prev[len(b)]


def answer_level(mine, expected):
    m = norm(mine)
    if not m:
        return 0.0
    alts = [norm(a) for a in re.split(r"[,;/]", expected or "") if a.strip()]
    if m in alts:
        return 1.0
    d = min((_lev(m, a) for a in alts), default=3)
    if d >= 3:
        return 0.0
    if d == 1:
        return PARTIAL_NEAR
    if d == 2 and any(len(a) == len(m) and sorted(a) == sorted(m) for a in alts):
        return PARTIAL_SWAP
    return PARTIAL_MIN


def grade_for(total):
    name = GRADES[0][1]
    for th, nm in GRADES:
        if total >= th:
            name = nm
    return name


def is_hard(inf, stats):
    st = stats.get("verbstats", {}).get(inf)
    return bool(st and st["f"] > 0 and st["s"] < MASTER_STREAK)


def combo_mult(streak):
    return 1.0 + 0.25 * min(streak, 8)


def compute_points(levels, streak):
    base = int(sum(levels) * PTS_FIELD)
    perfect = all(lv >= 1.0 for lv in levels)
    mult = combo_mult(streak)
    pts = int((base + (PTS_PERFECT if perfect else 0)) * mult)
    return pts, perfect, mult


# ──────────────────────────────────────────────────────────────────────
# Effets visuels : particules, popups, wipe, banner
# ──────────────────────────────────────────────────────────────────────

class Sparks:
    def __init__(self):
        self.ps = []

    def burst(self, r, c, n=16, spread=1.8, colors=None):
        for _ in range(n):
            a = random.uniform(0, 2 * math.pi)
            sp = random.uniform(0.4, spread)
            self.ps.append([float(r), float(c), math.sin(a) * sp * 0.55, math.cos(a) * sp * 2.2,
                            random.choice("✦✧*·+✳"), random.uniform(0.45, 1.1),
                            random.choice(colors or RAINBOW)])

    def rain(self, r, c):
        self.ps.append([float(r), float(c), random.uniform(1.5, 3.0), random.uniform(-0.6, 0.6),
                        random.choice("·*✦"), random.uniform(0.6, 1.3), random.choice(RAINBOW)])

    def step(self, dt):
        keep = []
        for p in self.ps:
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            p[5] -= dt
            if p[5] > 0 and 0 <= p[0] < H and 0 <= p[1] < W:
                keep.append(p)
        self.ps = keep

    def draw(self):
        for p in self.ps:
            put(int(p[0]), int(p[1]), F(p[6]) + p[4] + RST)


FONT = {
    "S": ["█████", "█    ", "█████", "    █", "█████"],
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    "E": ["█████", "█    ", "████ ", "█    ", "█████"],
    "R": ["████ ", "█   █", "████ ", "█  █ ", "█   █"],
    "K": ["█   █", "█  █ ", "███  ", "█  █ ", "█   █"],
    "V": ["█   █", "█   █", "█   █", " █ █ ", "  █  "],
    "B": ["████ ", "█   █", "████ ", "█   █", "████ "],
    "!": ["█", "█", "█", " ", "█"],
    " ": ["  ", "  ", "  ", "  ", "  "],
}


def render_word(word):
    rows = ["", "", "", "", ""]
    for ch in word:
        glyph = FONT.get(ch, FONT[" "])
        for i in range(5):
            rows[i] += glyph[i] + " "
    return [r.rstrip() for r in rows]


def draw_banner(t, r0, single=False):
    words = ["STERK"] if single else ["STERK", "VERB!"]
    for wi, word in enumerate(words):
        rows = render_word(word)
        wtot = len(rows[0])
        x0 = (W - wtot) // 2
        base = r0 + wi * 7
        for i in range(5):
            put(base + i + 1, x0 + 1, F(238) + rows[i] + RST)
        x = x0
        for ci, ch in enumerate(word):
            glyph = FONT.get(ch, FONT[" "])
            gw = len(glyph[0])
            dy = int(round(math.sin(t * 3.0 + ci * 0.7 + wi * 1.3)))
            col = RAINBOW[(int(t * 9.0) + ci + wi * 3) % len(RAINBOW)]
            for i in range(5):
                put(base + i + dy, x, F(col) + BOLD + glyph[i] + RST)
            x += gw + 1


def draw_stars(t):
    for r, c, ph in STARS:
        rr, cc = r % max(1, H - 3), c % max(1, W)
        if int(t * 2.0 + ph) % 3 == 0:
            put(rr, cc, F(238) + "·" + RST)
        else:
            put(rr, cc, F(236) + "·" + RST)


def wipe():
    sfx("whoosh")
    for x in range(W):
        col = RAINBOW[(x // 4) % len(RAINBOW)]
        for r in range(H):
            sys.stdout.write(AT(r, x) + F(col) + "█" + RST)
        sys.stdout.flush()
        time.sleep(0.0015)
    for x in range(W):
        for r in range(H):
            sys.stdout.write(AT(r, x) + " ")
        sys.stdout.flush()
        time.sleep(0.0005)
    sys.stdout.write(ESC + "[2J" + AT(0, 0))
    sys.stdout.flush()


# ──────────────────────────────────────────────────────────────────────
# Écran d'accueil
# ──────────────────────────────────────────────────────────────────────

def screen_home(stats, nverbs):
    if SND:
        SND.set_track("menu")
    sel = 0
    sparks = Sparks()
    focus_t = 0.0
    t0 = time.time()
    last_auto = 0.0
    while True:
        term_size()
        t = time.time() - t0
        small = H < 30
        frame_begin()
        draw_stars(t)
        draw_banner(t, 2, single=small)
        if not small:
            ctext(16, "★  l e s   v e r b e s   i r r é g u l i e r s   n é e r l a n d a i s  ★",
                  F(CYAN) + BOLD)

        if t - last_auto > 2.2:
            last_auto = t
            sparks.rain(random.randrange(0, max(1, H - 4)), random.randrange(0, max(1, W)))

        items = ["▶  JOUER", "✎  GÉRER LES VERBES",
                 "MODE : DIFFICILE ★" if stats.get("hard_mode") else "MODE : NORMAL",
                 "✦  STATS", "✖  QUITTER"]
        acts = ["play", "edit", "mode", "stats", "exit"]
        bw, bh = 34, len(items) * 2 + 3
        bx = center_x(" " * bw)
        by = 10 if small else 19
        by = min(by, max(1, H - bh - 3))
        pulse = RAINBOW[int(t * 4) % len(RAINBOW)]
        box(by, bx, bh, bw, F(pulse) + BOLD, " MENU ")
        for i, it in enumerate(items):
            r = by + 2 + i * 2
            if i == sel:
                arrow = "▸" if int(t * 4) % 2 else "›"
                age = time.time() - focus_t
                if age < 0.12:
                    bgc, fg = 231, F(236)
                else:
                    bgc, fg = (236 if int(t * 6) % 2 else 237), F(WHITE)
                put(r, bx + 1, F(pulse) + "║" + RST)
                put(r, bx + 2, B(bgc) + fg + BOLD + " %s %-24s" % (arrow, clip(it, 24)) + RST)
                if 0 <= age < 0.5:
                    uw = 28
                    put(r + 1, bx + 2, F(240) + "╌" * uw + RST)
                    j = int((age / 0.5) * uw)
                    if 0 <= j < uw:
                        put(r + 1, bx + 2 + j, F(226) + BOLD + "─" + RST)
            else:
                put(r, bx + 2, F(250) + "   %-24s" % clip(it, 24) + RST)

        sparks.step(1 / 20)
        sparks.draw()
        grad = grade_for(stats.get("total", 0))
        mus = ("ON " + ("♫" if int(t * 2) % 2 else "♪")) if (SND and SND.music_on) else "off"
        bl = " GRADE : %s · ★ %d · %d parties · %d verbes · MUSIQUE : %s " % (
            grad, stats["best"], stats["games"], nverbs, mus)
        bstyle = F(GOLD) + BOLD if stats["best"] else F(GREY)
        blc = max(0, (W - len(bl)) // 2)
        put(H - 3, blc, bstyle + clip(bl, W - 2) + RST)
        if len(bl) <= W - 2:
            shine_draw(H - 3, blc + 9, grad, "", t)
            if int(t * 3) % 2:
                put(H - 3, blc + 9 + len(grad) + 3, F(226) + BOLD + "★" + RST)
        hint_bar(H - 2, "↑↓ choisir · ENTRÉE valider · M musique")
        if SND and not SND.works:
            ctext(H - 1, clip(SND.hint, W - 2), F(88))
        flush()

        action = None
        while True:
            k = get_key(0.03)
            if k is None:
                break
            if k == "UP":
                sel = (sel - 1) % len(items)
                focus_t = time.time()
                sparks.burst(by + 2 + sel * 2, bx + 16, 12, 0.9, [CYAN, WHITE, GOLD])
                sfx("move")
            elif k == "DOWN":
                sel = (sel + 1) % len(items)
                focus_t = time.time()
                sparks.burst(by + 2 + sel * 2, bx + 16, 12, 0.9, [CYAN, WHITE, GOLD])
                sfx("move")
            elif k == "ENTER":
                sfx("select")
                if acts[sel] == "mode":
                    stats["hard_mode"] = not stats.get("hard_mode", False)
                    save_stats(stats)
                    sfx("whoosh")
                else:
                    action = acts[sel]
            elif k == "QUIT":
                action = "exit"
            elif isinstance(k, tuple) and k[0] == "CHAR" and k[1] in "mM":
                SND.toggle_music()
            if action:
                break
        if action:
            return action


# ──────────────────────────────────────────────────────────────────────
# Jeu : un verbe
# ──────────────────────────────────────────────────────────────────────

def geom_cols():
    cw = max(13, min(17, (W - 8) // 5 - 1))
    gap = 1
    total = 5 * cw + 4 * gap
    x0 = (W - total) // 2
    return cw, gap, x0


def quit_confirm():
    t0 = time.time()
    while True:
        term_size()
        t = time.time() - t0
        frame_begin(keep=True)
        bw, bh = 46, 5
        bx, by = center_x(" " * bw), H // 2 - 2
        pulse = [RED, WHITE][int(t * 5) % 2]
        box(by, bx, bh, bw, F(pulse) + BOLD, " QUITTER LA PARTIE ? ", tstyle=F(WHITE) + BOLD, fill=B(236))
        put(by + 2, bx + 3, F(WHITE) + "  (O) quitter      (N) continuer  " + RST)
        flush()
        k = get_key(0.05)
        if k in (("CHAR", "o"), ("CHAR", "O"), "ENTER"):
            sfx("back")
            return True
        if k in ("ESC", ("CHAR", "n"), ("CHAR", "N"), "QUIT"):
            sfx("nav")
            return False


def verb_round(verb, idx, total_n, score, streak, game_t0, hard=False):
    reveal = random.randrange(5)
    fills = [None] * 5
    fills[reveal] = verb[reveal]
    sel = next(i for i in range(5) if i != reveal)
    mode = "nav"
    text = ""
    offs = [3.0] * 5
    flash = [0.0] * 5
    flying = None
    sparks = Sparks()
    popups = Popups()
    shake_until = 0.0
    fini_armed = False
    last_col = sel
    t0 = time.time()

    def finish():
        levels = [answer_level(fills[i] or "", verb[i]) for i in range(5)]
        return levels, fills, reveal

    while True:
        term_size()
        now = time.time()
        t = now - t0
        dt = 1 / 20
        frame_begin()
        draw_stars(t)

        jr = random.randint(-1, 1) if now < shake_until else 0
        jc = random.randint(-1, 1) if now < shake_until else 0

        cw, gap, x0 = geom_cols()
        ch = 8 if H < 28 else 9
        cols_top = 4 + jr
        FINI_row = cols_top + ch + 2
        bar_w = max(34, cw + 20)
        bar_top = min(FINI_row + 4, H - 7)
        bar_x = center_x(" " * bar_w)

        hud = " VERBE %d/%d " % (idx + 1, total_n)
        put(1, 2, B(236) + F(CYAN) + BOLD + hud + RST)
        if hard:
            put(1, 2 + len(hud), B(52) + F(226) + BOLD + " ★ DIFFICILE " + RST)
        sc = " SCORE : %d " % score
        put(1, center_x(sc), B(236) + F(GOLD) + BOLD + sc + RST)
        if streak > 0:
            combo_s = " COMBO ×%.2f " % combo_mult(streak)
            put(1, W - len(combo_s) - 2, B(52) + F(226) + BOLD + combo_s + RST)
        el = "⏱ " + fmt_time(now - game_t0)
        put(2, W - len(el) - 2, F(GREY) + el + RST)

        for i in range(5):
            target = -2 if (i == sel and mode == "nav") else 0
            offs[i] += (target - offs[i]) * 0.30
            ox = x0 + i * (cw + gap)
            oy = int(round(cols_top + offs[i]))
            selected = (i == sel and mode == "nav")
            if selected:
                bcol = [RAINBOW[int(t * 8) % len(RAINBOW)], WHITE,
                        RAINBOW[(int(t * 8) + 5) % len(RAINBOW)]][int(t * 6) % 3]
                bstyle = F(bcol) + BOLD
            else:
                bstyle = F(245)
            box(oy, ox + jc, ch, cw, bstyle, clip(COL_LABELS[i], cw - 4), tstyle=F(250))
            val = fills[i]
            vr = oy + ch // 2
            vw = cw - 4
            if flying and flying["col"] == i and flying["p"] < 1.0:
                put(vr, ox + jc + 2, F(245) + "·" * vw + RST)
            elif val is None:
                put(vr, ox + jc + 2, F(240) + "·" * vw + RST)
            else:
                vstyle = F(WHITE) + BOLD
                if now < flash[i]:
                    vstyle = B(231) + F(236) + BOLD
                put(vr, ox + jc + 2, vstyle + marquee(val, vw, t) + RST)
            if i == 4 and len(verb) > 5 and verb[5] and reveal == 4:
                put(vr + 2, ox + jc + 2, F(240) + marquee(verb[5], vw, t) + RST)

        fw, fh = 16, 3
        fx = center_x(" " * fw)
        fini_sel = (sel == 5 and mode == "nav")
        if fini_sel:
            fcol = [GREEN, WHITE, GOLD][int(t * 6) % 3]
            fstyle = F(fcol) + BOLD
            if int(t * 5) % 2:
                fx += random.randint(-1, 1)
        else:
            fstyle = F(GREEN)
        box(FINI_row, fx, fh, fw, fstyle)
        put(FINI_row + 1, fx + 2, fstyle + " ✔ FINI ! ".center(fw - 4) + RST)

        if mode == "input":
            pulse = RAINBOW[int(t * 6) % len(RAINBOW)]
            box(bar_top, bar_x + jc, 5, bar_w, F(pulse) + BOLD, " TAPE LE MOT ",
                tstyle=F(WHITE) + BOLD, fill=B(236))
            caret = "█" if int(t * 3) % 2 else " "
            line = "> " + text + caret
            put(bar_top + 2, bar_x + 2 + jc, F(WHITE) + BOLD + clip(line, bar_w - 4) + RST)
            hint_bar(bar_top + 5, "ENTRÉE valider · RETOUR effacer · ÉCHAP annuler")
        else:
            hint_bar(H - 2, "←→ choisir · ENTRÉE remplir · TAB suivant · ÉCHAP quitter · M musique")

        if flying:
            flying["p"] += dt * 6.0
            p = min(1.0, flying["p"])
            tgt_r = cols_top + ch // 2 + (-2 if flying["col"] == sel else 0)
            tgt_c = x0 + flying["col"] * (cw + gap) + 2
            src_r = bar_top + 2
            src_c = bar_x + 4
            fr = int(src_r + (tgt_r - src_r) * p)
            fc = int(src_c + (tgt_c - src_c) * p)
            put(fr, fc, F(WHITE) + BOLD + clip(flying["text"], cw - 4) + RST)
            if random.random() < 0.7:
                sparks.rain(fr, fc + len(flying["text"]))
            if p >= 1.0:
                flash[flying["col"]] = time.time() + 0.35
                sparks.burst(tgt_r, tgt_c + 4, 12, 1.2)
                flying = None

        if random.random() < 0.05:
            sparks.rain(random.randrange(0, max(1, cols_top)), random.randrange(0, max(1, W)))
        sparks.step(dt)
        sparks.draw()
        popups.step()
        popups.draw()
        flush()

        stop = False
        result = None
        while True:
            k = get_key(0.04)
            if k is None:
                break
            if mode == "nav":
                if k == "LEFT":
                    sel = (sel - 1) % 6
                    fini_armed = False
                    if sel != 5:
                        last_col = sel
                    sfx("nav")
                elif k == "RIGHT":
                    sel = (sel + 1) % 6
                    fini_armed = False
                    if sel != 5:
                        last_col = sel
                    sfx("nav")
                elif k == "TAB":
                    nxt = next((i for i in list(range(sel + 1, 5)) + list(range(0, sel))
                                if fills[i] is None and i != reveal), sel)
                    if nxt != sel:
                        sel = nxt
                        last_col = sel
                        fini_armed = False
                        sfx("nav")
                elif k == "DOWN":
                    if sel != 5:
                        last_col = sel
                        sel = 5
                        fini_armed = False
                        sfx("nav")
                    else:
                        sfx("tick")
                elif k == "UP":
                    if sel == 5:
                        sel = last_col
                        fini_armed = False
                        sfx("nav")
                    else:
                        sfx("tick")
                elif k == "ENTER":
                    if sel == 5:
                        empties = sum(1 for v in fills if v is None)
                        if empties == 0 or fini_armed:
                            sfx("select")
                            result = finish()
                            stop = True
                            break
                        fini_armed = True
                        sfx("back")
                        popups.add("%d vide%s — ENTRÉE encore pour valider" % (
                            empties, "s" if empties > 1 else ""), FINI_row - 1, W // 2, 208, 1.8)
                    elif fills[sel] is not None:
                        sfx("filled")
                        if sel == reveal:
                            popups.add("déjà rempli !", cols_top - 1, x0 + sel * (cw + gap) + cw // 2, GREY, 0.8)
                        else:
                            mode = "input"
                            text = fills[sel]
                    else:
                        mode = "input"
                        text = ""
                        sfx("select")
                elif k == "ESC":
                    sfx("back")
                    if quit_confirm():
                        result = (None, None, None)
                        stop = True
                        break
                elif k == "QUIT":
                    result = (None, None, None)
                    stop = True
                    break
                elif isinstance(k, tuple) and k[0] == "CHAR" and k[1] in "mM":
                    SND.toggle_music()
            elif mode == "input":
                if flying is not None:
                    continue
                if k == "ESC":
                    mode = "nav"
                    sfx("back")
                elif k == "ENTER":
                    if text.strip():
                        fills[sel] = text.strip()
                        flying = {"col": sel, "text": text.strip(), "p": 0.0}
                        mode = "nav"
                        sfx("commit")
                    else:
                        sfx("err")
                        shake_until = time.time() + 0.3
                elif k == "BS":
                    if text:
                        text = text[:-1]
                        sfx("del")
                elif isinstance(k, tuple) and k[0] == "CHAR":
                    if len(text) < cw + 6:
                        text += k[1]
                        sfx("tick")
                elif k == "QUIT":
                    result = (None, None, None)
                    stop = True
                    break
        if stop:
            return result


class Popups:
    def __init__(self):
        self.items = []

    def add(self, text, r, c, color=WHITE, life=1.0):
        self.items.append([text, r, c, time.time(), life, color])

    def step(self):
        now = time.time()
        self.items = [p for p in self.items if now - p[3] < p[4]]

    def draw(self):
        now = time.time()
        for text, r, c, born, life, color in self.items:
            age = now - born
            rr = int(r - age * 2.5)
            style = F(color) + BOLD
            if age > life * 0.6 and int(age * 8) % 2:
                style = DIM + F(color)
            put(rr, int(c) - len(text) // 2, style + text + RST)


# ──────────────────────────────────────────────────────────────────────
# Correction d'un verbe (typewriter)
# ──────────────────────────────────────────────────────────────────────

def verb_result_screen(verb, fills, levels, points, perfect, mult,
                       streak, idx, total_n, score, hard=False, mastered=False):
    sparks = Sparks()
    t0 = time.time()
    budget = 0.0
    last_done = -1
    skip = False

    lines = []
    for i in range(5):
        lv = levels[i]
        ok = lv >= 1.0
        partial = 0.0 < lv < 1.0
        mine = fills[i] if fills[i] else "—"
        mark = "✔" if ok else ("≈" if partial else "✗")
        corr = "" if ok else "→ " + verb[i]
        lines.append((COL_LABELS[i], mine, mark, corr, ok, partial))
    if len(verb) > 5 and verb[5]:
        lines.append(("NOTE", verb[5], "", "", True, False))
    lens = []
    for label, mine, mark, corr, ok, partial in lines:
        full = label + " " + mine + "  " + mark + (("  " + corr) if corr else "")
        lens.append(len(full))
    total_chars = sum(lens)

    shown_pts = 0
    points_shown = False
    encour = random.choice(ENCOURAGEMENTS) if perfect else ""
    while True:
        term_size()
        now = time.time()
        frame_begin()
        draw_stars(now - t0)

        bx = center_x(" " * 64)
        box(1, bx, H - 5, 64, F(CYAN) + BOLD,
            " VERBE %d/%d — CORRECTION " % (idx + 1, total_n), tstyle=F(WHITE) + BOLD)

        vis = int(budget)
        budget += 2.2
        if vis < total_chars and vis % 3 == 0:
            sfx("tick")

        r = 3
        remaining = vis
        for li, (label, mine, mark, corr, ok, partial) in enumerate(lines):
            full = label + " " + mine + "  " + mark + (("  " + corr) if corr else "")
            L = max(0, min(remaining, len(full)))
            o1 = len(label) + 1
            o2 = o1 + len(mine)
            o3 = o2 + 2
            o4 = o3 + len(mark)
            o5 = o4 + 2
            put(r, bx + 5, F(245) + full[:min(L, o1)] + RST)
            if L > o1:
                put(r, bx + 5 + o1, (F(GREEN) if ok else F(WHITE)) + BOLD + full[o1:min(L, o2)] + RST)
            if L > o3:
                mstyle = F(GREEN) if ok else (F(226) if partial else F(RED))
                put(r, bx + 5 + o3, mstyle + BOLD + full[o3:min(L, o4)] + RST)
            if corr and L > o5:
                cstyle = F(GREEN) + BOLD
                if int(now * 5) % 2:
                    cstyle = F(226) + BOLD
                put(r, bx + 5 + o5, cstyle + full[o5:L] + RST)
            if L >= len(full) and li > last_done:
                last_done = li
                if not skip:
                    sfx("good" if ok else "err")
            remaining -= len(full)
            r += 1

        if vis >= total_chars:
            if not points_shown:
                points_shown = True
                if mastered:
                    sfx("record")
                if perfect:
                    sfx("perfect")
                    sparks.burst(H // 2, W // 2, 30, 2.2, [GOLD, 226, WHITE])
                else:
                    sfx("pop")
            shown_pts = min(points, shown_pts + max(1, points // 20))
            rr = r + 1
            put(rr, bx + 5, F(WHITE) + BOLD + "POINTS  : +%d" % shown_pts + RST)
            if mult > 1:
                put(rr + 1, bx + 5, F(208) + BOLD + "COMBO   : ×%.2f  (série de %d verbes parfaits)" % (mult, streak) + RST)
                rr += 1
            if hard:
                put(rr + 1, bx + 5, F(226) + BOLD + "★ MOT DIFFICILE : points ×2" + RST)
                rr += 1
            if mastered:
                if int(now * 4) % 2:
                    put(rr + 1, bx + 5, F(GREEN) + BOLD + "MAÎTRISÉ ! +%d — quitte les mots difficiles" % MASTERY_BONUS + RST)
                rr += 1
            if perfect:
                if int(now * 4) % 2:
                    put(rr + 1, bx + 5, F(GOLD) + BOLD + "VERBE PARFAIT ! +150   " + encour + RST)
                else:
                    put(rr + 1, bx + 5, F(GOLD) + BOLD + " " * (len(encour) + 20) + RST)
            shine_draw(rr + 2, bx + 5, "SCORE TOTAL : %d" % score, F(GOLD) + BOLD, now - t0, speed=6.0)
            ctext(H - 4, "─── ENTRÉE pour continuer ───", F(CYAN) if int(now * 3) % 2 else F(240))

        sparks.step(1 / 20)
        sparks.draw()
        flush()

        done = False
        while True:
            k = get_key(0.05)
            if k is None:
                break
            if k == "ENTER":
                if vis >= total_chars:
                    sfx("select")
                    done = True
                    break
                budget = float(total_chars)
                skip = True
                if not perfect and any(not ok for _, _, _, _, ok, _ in lines):
                    sfx("err")
                else:
                    sfx("pop")
            if k == "QUIT":
                raise SystemExit(0)
        if done:
            return


# ──────────────────────────────────────────────────────────────────────
# Fin de partie
# ──────────────────────────────────────────────────────────────────────

def game_end_screen(score, elapsed, perfects, n_verb, stats):
    time_bonus = max(0, int(TIME_BONUS_MAX * (1.0 - elapsed / TIME_BONUS_SPAN)))
    perfect_bonus = perfects * END_BONUS_PERFECT
    final = score + time_bonus + perfect_bonus
    new_record = final > stats["best"]
    old_total = int(stats.get("total", 0))
    new_total = old_total + final
    grade_before = grade_for(old_total)
    grade_after = grade_for(new_total)
    grade_up = grade_after != grade_before
    sparks = Sparks()
    sfx("riser")
    t0 = time.time()
    riser_end = t0 + 1.1
    shown = 0
    stage = 0
    stage_t = t0
    fanfared = False
    grade_faned = False
    while True:
        term_size()
        now = time.time()
        t = now - t0
        frame_begin()
        draw_stars(t)

        if now >= riser_end and stage == 0:
            stage = 1
            sfx("explosion")
            sparks.burst(H // 2 - 2, W // 2, 34, 2.8)

        bx = center_x(" " * 60)
        box(2, bx, H - 5, 60, F(GOLD) + BOLD, " FIN DE LA PARTIE ", tstyle=F(WHITE) + BOLD)
        put(4, bx + 2, F(CYAN) + BOLD + "%d verbes · temps %s" % (n_verb, fmt_time(elapsed)) + RST)

        if stage == 1:
            shown = min(score, shown + max(1, score // 25))
            if shown % max(1, score // 50) < 2:
                sfx("tick")
            put(6, bx + 6, F(WHITE) + BOLD + "SCORE VERBES      : %d" % shown + RST)
            if shown >= score:
                stage = 2
                stage_t = now
                sfx("pop")
        else:
            put(6, bx + 6, F(WHITE) + BOLD + "SCORE VERBES      : %d" % score + RST)
        if stage == 2:
            stage = 3
            stage_t = now
            sfx("pop")
        if stage >= 3:
            if stage == 3 and now - stage_t > 0.35:
                stage = 4
                sfx("pop")
            put(7, bx + 6, F(CYAN) + BOLD + "BONUS TEMPS       : +%d" % time_bonus + RST)
        if stage >= 4:
            if stage == 4 and now - stage_t > 0.35:
                stage = 5
                sfx("pop")
            put(8, bx + 6, F(CYAN) + BOLD + "VERBES PARFAITS   : %d × %d = +%d" % (perfects, END_BONUS_PERFECT, perfect_bonus) + RST)
        if stage >= 5:
            big = "SCORE FINAL : %d" % final
            shine_draw(10, center_x(big), big, F(GOLD) + BOLD, t, speed=5.0)
            if int(t * 3) % 2:
                put(10, center_x(big) - 3, F(226) + "★" + RST)
                put(10, center_x(big) + len(big) + 1, F(226) + "★" + RST)
            if new_record:
                if int(t * 4) % 2:
                    ctext(12, "★  ★  NOUVEAU RECORD !  ★  ★", F(GOLD) + BOLD)
                if not fanfared:
                    fanfared = True
                    sfx("record")
                    for _ in range(5):
                        sparks.burst(random.randrange(4, max(5, H - 6)),
                                     random.randrange(10, max(11, W - 10)), 18, 2.4,
                                     [GOLD, 226, WHITE, PINK])
            else:
                ctext(12, "record à battre : %d" % stats["best"], F(GREY))
            gtxt = "GRADE : %s · %d pts cumulés" % (grade_after, new_total)
            gc = max(0, (W - len(gtxt)) // 2)
            put(13, gc, F(PINK) + BOLD + gtxt + RST)
            shine_draw(13, gc + 8, grade_after, "", t)
            if grade_up:
                if int(t * 4) % 2:
                    ctext(14, "★ NOUVEAU GRADE : %s ! ★" % grade_after, F(226) + BOLD)
                if not grade_faned:
                    grade_faned = True
                    sfx("record")
                    for _ in range(4):
                        sparks.burst(random.randrange(4, max(5, H - 6)),
                                     random.randrange(10, max(11, W - 10)), 16, 2.4,
                                     [PINK, 226, WHITE, GOLD])

        sparks.step(1 / 20)
        sparks.draw()
        if stage >= 5:
            ctext(H - 7, "─── ENTRÉE pour revenir au menu ───", F(CYAN) if int(t * 3) % 2 else F(240))
        flush()

        done = False
        while True:
            k = get_key(0.05)
            if k is None:
                break
            if k == "ENTER" and stage >= 5:
                sfx("select")
                done = True
                break
            if k == "QUIT":
                raise SystemExit(0)
        if done:
            return new_record, final


# ──────────────────────────────────────────────────────────────────────
# Boucle de jeu complète
# ──────────────────────────────────────────────────────────────────────

def pick_order(verbs, n, stats=None):
    order_idx = []
    pool = list(range(len(verbs)))
    if stats is not None and stats.get("hard_mode"):
        hard_idx = [i for i in pool if is_hard(verbs[i][0], stats)]
        random.shuffle(hard_idx)
        order_idx = hard_idx[:n]
        pool = [i for i in pool if i not in order_idx]
    while len(order_idx) < n:
        if not pool:
            pool = list(range(len(verbs)))
        random.shuffle(pool)
        take = pool[: min(len(pool), n - len(order_idx))]
        order_idx.extend(take)
        pool = []
    return [verbs[i] for i in order_idx]


def play_game(verbs, stats):
    if not verbs:
        frame_begin()
        ctext(H // 2, "Aucun verbe ! Ajoute-en dans l'éditeur.", F(RED))
        flush()
        time.sleep(1.5)
        return
    if SND:
        SND.set_track("game")
    order = pick_order(verbs, VERBS_PER_GAME, stats)
    score = 0
    streak = 0
    perfects = 0
    game_t0 = time.time()
    for idx, verb in enumerate(order):
        correctness, fills, reveal = verb_round(verb, idx, len(order), score, streak,
                                                game_t0, hard=is_hard(verb[0], stats))
        if correctness is None:
            save_stats(stats)
            return
        lv4 = [correctness[i] for i in range(5) if i != reveal]
        pts, perfect, mult = compute_points(lv4, streak)
        was_hard = is_hard(verb[0], stats)
        earned = pts * HARD_MULT if was_hard else pts
        st = stats.setdefault("verbstats", {}).setdefault(
            verb[0], {"f": 0, "o": 0, "s": 0})
        if perfect:
            st["o"] += 1
            st["s"] += 1
        else:
            st["f"] += 1
            st["s"] = 0
        mastered = was_hard and st["s"] >= MASTER_STREAK
        if mastered:
            earned += MASTERY_BONUS
        score += earned
        if perfect:
            perfects += 1
            streak += 1
        else:
            streak = 0
        verb_result_screen(verb, fills, correctness, earned, perfect, mult, streak,
                           idx, len(order), score, hard=was_hard, mastered=mastered)
        wipe()
    elapsed = time.time() - game_t0
    new_record, final = game_end_screen(score, elapsed, perfects, len(order), stats)
    stats["games"] += 1
    stats["total"] = int(stats.get("total", 0)) + final
    if new_record:
        stats["best"] = final
    save_stats(stats)


# ──────────────────────────────────────────────────────────────────────
# Éditeur : liste
# ──────────────────────────────────────────────────────────────────────

def screen_editor(verbs, stats):
    if SND:
        SND.set_track("editor")
    sel = 0
    off_f = 0.0
    saved_msg_until = 0.0
    sparks = Sparks()
    focus_t = 0.0
    t0 = time.time()
    while True:
        term_size()
        rows = max(6, H - 16)
        t = time.time() - t0
        frame_begin()
        draw_stars(t)

        n = len(verbs)
        if n:
            sel = max(0, min(sel, n - 1))
        target_off = min(max(0, sel - rows + 1), max(0, n - rows))
        if off_f < target_off:
            off_f = min(target_off, off_f + max(0.35, (target_off - off_f) * 0.3))
        elif off_f > target_off:
            off_f = max(target_off, off_f - max(0.35, (off_f - target_off) * 0.3))
        off = int(round(off_f))

        pulse = RAINBOW[int(t * 4) % len(RAINBOW)]
        bx = center_x(" " * 62)
        title = " GÉRER LES VERBES (%d) — A ajouter · ENTRÉE modifier · S supprimer " % n
        box(2, bx, rows + 4, 62, F(pulse) + BOLD, clip(title, 58), tstyle=F(WHITE) + BOLD)

        for j in range(rows):
            i = off + j
            if i >= n:
                break
            v = verbs[i]
            r = 4 + j
            fr = v[4] + (" · " + v[5] if len(v) > 5 and v[5] else "")
            rowtxt = " %-13s %s " % (clip(v[0], 13), clip(fr, 36))
            if i == sel:
                age = time.time() - focus_t
                if age < 0.12:
                    bgc, fg = 231, F(236)
                else:
                    bgc, fg = (236 if int(t * 6) % 2 else 237), F(WHITE)
                put(r, bx + 2, B(bgc) + fg + BOLD + clip("▸" + rowtxt, 56) + RST)
                if 0 <= age < 0.5:
                    put(r, bx, F(226) + BOLD + "»" + RST)
                    put(r, bx + 61, F(226) + BOLD + "«" + RST)
            else:
                put(r, bx + 2, F(250) + clip(" " + rowtxt, 56) + RST)

        hint_bar(2 + rows + 5, "↑↓ naviguer (défilement animé) · M musique")
        if time.time() < saved_msg_until and int(t * 6) % 2:
            ctext(2 + rows + 6, "✔ ENREGISTRÉ !", F(GREEN) + BOLD)
        sparks.step(1 / 20)
        sparks.draw()
        flush()

        action = None
        while True:
            k = get_key(0.04)
            if k is None:
                break
            if k == "UP" and sel > 0:
                sel -= 1
                focus_t = time.time()
                sparks.burst(4 + (sel - off), bx + 20, 10, 0.9, [CYAN, WHITE])
                sfx("nav")
            elif k == "DOWN" and sel < n - 1:
                sel += 1
                focus_t = time.time()
                sparks.burst(4 + (sel - off), bx + 20, 10, 0.9, [CYAN, WHITE])
                sfx("nav")
            elif k == "ENTER" and n:
                sfx("select")
                res = screen_form(list(verbs[sel]))
                if res is not None:
                    verbs[sel] = res
                    save_verbs(verbs)
                    saved_msg_until = time.time() + 1.2
                    sfx("ok")
                    sparks.burst(4 + (sel - off), bx + 20, 14, 1.4, [GREEN, WHITE])
            elif isinstance(k, tuple) and k[0] == "CHAR" and k[1] in "aA":
                sfx("select")
                res = screen_form([""] * 5)
                if res is not None:
                    verbs.append(res)
                    save_verbs(verbs)
                    sel = len(verbs) - 1
                    saved_msg_until = time.time() + 1.2
                    sfx("ok")
            elif isinstance(k, tuple) and k[0] == "CHAR" and k[1] in "sS" and n:
                sfx("nav")
                if confirm_delete(verbs[sel][0]):
                    sfx("explosion")
                    sparks.burst(4 + (sel - off), bx + 20, 20, 1.8, [RED, 208, WHITE])
                    del verbs[sel]
                    save_verbs(verbs)
                    sel = max(0, min(sel, len(verbs) - 1))
            elif isinstance(k, tuple) and k[0] == "CHAR" and k[1] in "mM":
                SND.toggle_music()
            elif k in ("ESC", "QUIT"):
                sfx("back")
                action = "back"
            if action:
                break
        if action:
            return


def confirm_delete(word):
    t0 = time.time()
    while True:
        term_size()
        t = time.time() - t0
        frame_begin(keep=True)
        bw, bh = 46, 5
        bx, by = center_x(" " * bw), H // 2 - 2
        pulse = [RED, WHITE][int(t * 5) % 2]
        box(by, bx, bh, bw, F(pulse) + BOLD, " SUPPRIMER ? ", tstyle=F(WHITE) + BOLD, fill=B(236))
        put(by + 2, bx + 2, F(WHITE) + clip("  Supprimer « %s » ?  (O/N) " % word, bw - 4) + RST)
        flush()
        k = get_key(0.05)
        if k in (("CHAR", "o"), ("CHAR", "O"), "ENTER"):
            return True
        if k in (("CHAR", "n"), ("CHAR", "N"), "ESC", "QUIT"):
            sfx("back")
            return False


# ──────────────────────────────────────────────────────────────────────
# Statistiques
# ──────────────────────────────────────────────────────────────────────

def screen_stats(stats, verbs):
    sparks = Sparks()
    t0 = time.time()
    vs = stats.get("verbstats", {})

    def cst(inf):
        return vs.get(inf) or {"f": 0, "o": 0, "s": 0}

    tot_o = sum(cst(v[0])["o"] for v in verbs)
    tot_f = sum(cst(v[0])["f"] for v in verbs)
    seen = [v for v in verbs if cst(v[0])["f"] + cst(v[0])["o"] > 0]
    mastered = sum(1 for v in verbs if cst(v[0])["s"] >= MASTER_STREAK)
    encours = sum(1 for v in verbs if is_hard(v[0], stats))
    prec = 100 * tot_o // max(1, tot_o + tot_f)
    pct_m = 100 * mastered // max(1, len(verbs))

    def hard_key(v):
        st = cst(v[0])
        a = st["f"] + st["o"]
        return (-st["f"] / a, -a)

    def easy_key(v):
        st = cst(v[0])
        a = st["f"] + st["o"]
        return (-st["o"] / a, -a)

    hard_list = sorted(seen, key=hard_key)[:10]
    easy_list = sorted(seen, key=easy_key)[:10]

    while True:
        term_size()
        t = time.time() - t0
        frame_begin()
        draw_stars(t)

        bw = 68
        bh = H - 4
        bx = center_x(" " * bw)
        pulse = RAINBOW[int(t * 4) % len(RAINBOW)]
        box(1, bx, bh, bw, F(pulse) + BOLD, " STATISTIQUES ", tstyle=F(WHITE) + BOLD)

        topn = max(3, min(10, (H - 14) // 2))
        barw = 14
        filln = mastered * barw // max(1, len(verbs))
        mbar = "█" * filln + "░" * (barw - filln)

        info = [
            ("GRADE", grade_for(stats.get("total", 0))),
            ("CUMUL", "%d pts" % stats.get("total", 0)),
            ("RECORD", str(stats.get("best", 0))),
            ("PARTIES", str(stats.get("games", 0))),
            ("PRÉCISION", "%d%%  (%d/%d)" % (prec, tot_o, tot_o + tot_f)),
            ("MOTS VUS", "%d/%d" % (len(seen), len(verbs))),
            ("MAÎTRISÉS", "%d/%d  %d%%" % (mastered, len(verbs), pct_m)),
            ("", mbar),
            ("EN COURS", str(encours)),
            ("JAMAIS VUS", str(len(verbs) - len(seen))),
        ]
        for i, (k, val) in enumerate(info):
            r = 3 + i
            if r > bh - 2:
                break
            if k:
                put(r, bx + 2, F(245) + "%-10s" % k + RST)
                put(r, bx + 13, F(GOLD) + BOLD + clip(val, 16) + RST)
            else:
                put(r, bx + 13, F(GREEN) + BOLD + clip(mbar, 16) + RST)

        def word_line(n, v, st):
            a = st["f"] + st["o"]
            pct = 100 * st["o"] // a
            mark = "✗" if st["f"] >= st["o"] else "✔"
            return "%2d. %-11s %3d%%  %s%d ✔%d" % (n, clip(v[0], 11), pct, mark, st["f"], st["o"])

        put(3, bx + 33, F(226) + BOLD + "PLUS DIFFICILES" + RST)
        if hard_list:
            for i, v in enumerate(hard_list[:topn]):
                st = cst(v[0])
                col = F(RED) if i < 3 else F(250)
                put(4 + i, bx + 33, col + word_line(i + 1, v, st) + RST)
        else:
            put(4, bx + 33, F(240) + "aucun mot vu" + RST)
        r2 = 4 + topn + 1
        put(r2, bx + 33, F(CYAN) + BOLD + "PLUS FACILES" + RST)
        if easy_list:
            for i, v in enumerate(easy_list[:topn]):
                st = cst(v[0])
                put(r2 + 1 + i, bx + 33, F(GREEN) + word_line(i + 1, v, st) + RST)
        else:
            put(r2 + 1, bx + 33, F(240) + "aucun mot vu" + RST)

        sparks.rain(random.randrange(0, max(1, H)), 1) if random.random() < 0.04 else None
        sparks.step(1 / 20)
        sparks.draw()
        hint_bar(H - 2, "ENTRÉE / ÉCHAP retour")
        flush()

        k = get_key(0.05)
        if k in ("ESC", "ENTER", "QUIT"):
            sfx("back")
            return


# ──────────────────────────────────────────────────────────────────────
# Éditeur : formulaire 5 champs
# ──────────────────────────────────────────────────────────────────────

def screen_form(initial):
    if SND:
        SND.set_track("editor")
    values = list(initial) + [""] * (6 - len(initial))
    sel = 0
    sparks = Sparks()
    t0 = time.time()
    shake_until = 0.0
    is_new = not values[0]
    while True:
        term_size()
        t = time.time() - t0
        frame_begin()
        draw_stars(t)

        jr = random.randint(-1, 1) if time.time() < shake_until else 0
        pulse = RAINBOW[int(t * 4) % len(RAINBOW)]
        bw, bh = 66, 12
        bx = center_x(" " * bw)
        by = max(1, H // 2 - bh // 2 - 1) + jr
        box(by, bx, bh, bw, F(pulse) + BOLD,
            " NOUVEAU VERBE " if is_new else " MODIFIER LE VERBE ",
            tstyle=F(WHITE) + BOLD, fill=B(236))

        for i in range(6):
            r = by + 2 + i
            lab = "%-13s" % FORM_LABELS[i]
            val = values[i]
            if i == sel:
                bcol = [WHITE, RAINBOW[int(t * 8) % len(RAINBOW)]][int(t * 4) % 2]
                caret = "█" if int(t * 3) % 2 else " "
                put(r, bx + 2, F(bcol) + BOLD + lab + RST)
                put(r, bx + 16, B(238) + F(WHITE) + BOLD + clip(val, 40) + caret + RST)
            else:
                put(r, bx + 2, F(245) + lab + RST)
                put(r, bx + 16, F(252) + clip(val or "·", 41) + RST)

        ctext(by + bh, "réponses multiples : a, b · ENTRÉE suivant · ↑↓ champ · ÉCHAP annuler",
              F(GREY))
        sparks.step(1 / 20)
        sparks.draw()
        flush()

        result = None
        stop = False
        while True:
            k = get_key(0.04)
            if k is None:
                break
            if k == "ESC":
                sfx("back")
                result = None
                stop = True
                break
            elif k == "QUIT":
                raise SystemExit(0)
            elif k == "UP":
                sel = (sel - 1) % 6
                sfx("nav")
            elif k == "DOWN":
                sel = (sel + 1) % 6
                sfx("nav")
            elif k == "ENTER":
                if sel < 5:
                    sel += 1
                    sfx("nav")
                else:
                    if all(values[i].strip() for i in range(5)):
                        sfx("ok")
                        sparks.burst(by + 3, W // 2, 22, 2.0, [GREEN, GOLD, WHITE])
                        result = [v.strip() for v in values]
                        stop = True
                        break
                    sfx("err")
                    shake_until = time.time() + 0.35
            elif k == "BS":
                values[sel] = values[sel][:-1]
                sfx("del")
            elif isinstance(k, tuple) and k[0] == "CHAR":
                if len(values[sel]) < 40:
                    values[sel] += k[1]
                    sfx("tick")
        if stop:
            return result


# ──────────────────────────────────────────────────────────────────────
# Goodbye & auto-test
# ──────────────────────────────────────────────────────────────────────

def goodbye():
    sparks = Sparks()
    sfx("fanfare")
    t0 = time.time()
    while time.time() - t0 < 1.4:
        term_size()
        frame_begin()
        t = time.time() - t0
        msg = " TOT ZIENS ! À bientôt, champion des verbes ! "
        ctext(H // 2, msg, F(RAINBOW[int(t * 8) % len(RAINBOW)]) + BOLD)
        if random.random() < 0.5:
            sparks.burst(random.randrange(0, max(1, H)), random.randrange(0, max(1, W)), 8, 2.0)
        sparks.step(1 / 20)
        sparks.draw()
        flush()
        time.sleep(0.05)


def selftest():
    for word in ["STERK", "VERB!"]:
        assert all(ch in FONT for ch in word), "font incomplète"
    verbs = load_verbs()
    assert len(verbs) >= 10 and all(len(v) == 6 for v in verbs), "données par défaut"
    assert match_answer("gaf", "geven") is False, "match faux"
    assert match_answer("  GAF ", "geven, gaf ; dragan") is True, "alternatives"
    assert match_answer("gaf", "geven/gaf") is True, "alternatives /"
    assert match_answer("", "x") is False, "vide"
    assert grade_for(0) == "Novice" and grade_for(999999) == "Légende", "grades"
    assert grade_for(50000) == "Mage" and grade_for(6000) == "Chevalier", "grades 2"
    stats = {"verbstats": {"geven": {"f": 2, "o": 0, "s": 0},
                           "zijn": {"f": 1, "o": 5, "s": 3},
                           "eten": {"f": 0, "o": 1, "s": 0}}}
    assert is_hard("geven", stats) and not is_hard("zijn", stats), "mots difficiles"
    assert not is_hard("eten", stats) and not is_hard("inconnu", stats), "difficiles 2"
    hs = dict(stats, hard_mode=True)
    order = pick_order(verbs, 10, hs)
    assert any(v[0] == "geven" for v in order), "ordre difficile"
    pts, perfect, mult = compute_points([1.0] * 4, 2)
    assert perfect and pts == int((4 * PTS_FIELD + PTS_PERFECT) * mult), "score"
    pts2, perfect2, _ = compute_points([1.0, 1.0, 0.0, 0.0], 0)
    assert not perfect2 and pts2 == 2 * PTS_FIELD, "score 2"
    assert answer_level("gaf", "geven, gaf") == 1.0, "niveau exact"
    assert answer_level("gaft", "gaf") == PARTIAL_NEAR, "1 lettre fausse"
    assert answer_level("gfa", "gaf") == PARTIAL_SWAP, "2 lettres inversees"
    assert answer_level("wzf", "gaf") == PARTIAL_MIN, "2 lettres fausses"
    assert answer_level("totalementautre", "gaf") == 0.0, "rien au-dela"
    assert answer_level("", "gaf") == 0.0, "vide -> 0"
    tb300 = max(0, int(TIME_BONUS_MAX * (1.0 - 300 / TIME_BONUS_SPAN)))
    assert 0 < tb300 < TIME_BONUS_MAX, "bonus temps etale"
    for name in ["move", "nav", "select", "back", "tick", "del", "commit", "ok", "err",
                 "perfect", "riser", "explosion", "whoosh", "fanfare", "record", "sad",
                 "combo", "pop", "good", "filled"]:
        notes = build_notes(name, streak=3)
        assert notes and all(f > 0 and l > 0 for f, l, _ in notes), "effet " + name
    for tname in ["game", "menu", "editor"]:
        bars = TRACKS[tname]
        assert bars and all(bar and all(f >= 0 and l > 0 for f, l in bar)
                            for bar in bars), "piste " + tname
    mq = marquee("unmotbeaucouptropLongpourlafenetre", 8, 0.0)
    assert len(mq) == 8 and mq != marquee("unmotbeaucouptropLongpourlafenetre", 8, 1.0), "marquee"
    assert marquee("court", 8, 5.0) == "court".center(8), "marquee court"
    save_verbs(verbs)
    assert load_verbs() == sorted(verbs, key=lambda v: v[0].lower()), "round-trip json"
    order = pick_order(verbs, 10)
    assert len(order) == 10 and all(len(v) == 6 for v in order), "ordre de jeu"
    print("SELFTEST OK — %d verbes, 4/4 avec combo ×1.5 = %d pts" % (len(verbs), pts))
    return 0


# ──────────────────────────────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────────────────────────────

def main():
    global KEYS, SND
    if "--selftest" in sys.argv:
        return selftest()
    if not sys.stdin.isatty():
        print("STERK!VERB doit être lancé dans un terminal interactif.")
        return 1
    term_size()
    sys.stdout.write(ALT_ON + HIDE_CUR)
    sys.stdout.flush()
    SND = Speaker()
    KEYS = Keys()
    KEYS.start()
    verbs = load_verbs()
    stats = load_stats()
    try:
        while True:
            action = screen_home(stats, len(verbs))
            if action == "exit":
                goodbye()
                return 0
            elif action == "play":
                wipe()
                play_game(verbs, stats)
                wipe()
            elif action == "edit":
                wipe()
                screen_editor(verbs, stats)
                wipe()
            elif action == "stats":
                wipe()
                screen_stats(stats, verbs)
                wipe()
    finally:
        try:
            sys.stdout.write(SHOW_CUR + ALT_OFF + RST)
            sys.stdout.flush()
        except Exception:
            pass
        KEYS.stop()
        if SND and SND.hint:
            print(SND.hint)


if __name__ == "__main__":
    sys.exit(main() or 0)
