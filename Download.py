#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Téléchargeur multi-sources yt-dlp.

Analyse une page HTML contenant des tableaux JavaScript de liens vidéo
(epsAS, sibnet, vidmoly, ...), détecte les numéros d'épisodes puis
télécharge chaque épisode avec yt-dlp en essayant les sources dans
l'ordre jusqu'à réussite.

Deux modes :
  - Interface graphique (tkinter), active par défaut si tkinter est
    disponible. Désactivable avec --cli ou --no-gui.
  - Mode console interactif, identique à la version d'origine.

Prérequis :
    pip install requests yt-dlp
"""

from __future__ import annotations

import argparse
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:
    tk = None

VIDMOLY_REPLACEMENTS = {
    "vidmoly.to": "vidmoly.biz",
}

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

RETRY_WAIT_SECONDS = 600

SPEED_WINDOW_SECONDS = 60

UNIT_TO_BYTES = {"B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3}

# ex : [download]  45.2% of   12.34MiB at    2.35MiB/s ETA 00:03
YTDLP_PROGRESS_RE = re.compile(
    r"\[download\]\s+(?P<pct>[\d.]+)%\s+of\s+~?\s*(?P<size>[\d.]+)(?P<size_unit>KiB|MiB|GiB|B)"
    r"(?:\s+at\s+(?P<speed>[\d.]+)(?P<speed_unit>KiB|MiB|GiB|B)/s)?"
    r"(?:\s+ETA\s+(?P<eta>[\d:]+))?"
)


# ---------- UTILITAIRES ----------

def enable_utf8_output():
    """Évite les crashs d'accents dans la console Windows."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def fix_vidmoly_domains(link_lists):
    for name, links in link_lists.items():
        for old, new in VIDMOLY_REPLACEMENTS.items():
            link_lists[name] = [url.replace(old, new) for url in links]


def parse_episode_selection(text, universe=None):
    """
    "390"
    "256-362"
    "225,227-369"
    "all" (tous les épisodes disponibles, voir universe)
    -> list[int] triée
    """
    if not text or not text.strip():
        return []

    if text.strip().lower() in ("all", "tout", "tous"):
        if universe is None:
            raise ValueError(
                "« all » nécessite de connaître les épisodes disponibles.")
        return sorted(set(universe))

    episodes = set()
    parts = re.sub(r"\s+", "", text).split(",")

    for part in parts:
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                a, b = b, a
            episodes.update(range(a, b + 1))
        elif part.isdigit():
            episodes.add(int(part))
        else:
            raise ValueError(f"Sélection invalide : {part!r}")

    return sorted(episodes)


def extract_js_arrays(html):
    """
    Extrait tous les tableaux JS du type :
    var name = [ ... ];
    Retourne dict[name] = list[str]
    """
    arrays = {}

    pattern = re.compile(r"var\s+(\w+)\s*=\s*\[(.*?)\];", re.DOTALL)

    for name, content in pattern.findall(html):
        values = re.findall(r"""['"](.*?)['"]""", content)
        if values:
            arrays[name] = values

    return arrays


def extract_episode_numbers(epsAS):
    """
    Extrait les numéros depuis les URLs de epsAS
    ex : One_Piece_390_VF.mp4 -> 390
    """
    numbers = []

    for url in epsAS:
        m = re.search(r"_([0-9]{1,4})_", url)
        if not m:
            raise ValueError(f"Numéro introuvable dans {url}")
        numbers.append(int(m.group(1)))

    return numbers


def fetch_html(page_url, timeout=20):
    """Télécharge la page avec User-Agent, timeout et gestion d'erreurs."""
    if requests is None:
        raise RuntimeError(
            "Le module 'requests' est manquant. Installe-le avec : pip install requests"
        )

    page_url = page_url.strip()
    if page_url.startswith("view-source:"):
        page_url = page_url[len("view-source:"):].strip()

    session = requests.Session()
    session.headers.update({"User-Agent": DEFAULT_USER_AGENT})

    response = session.get(page_url, timeout=timeout)
    response.raise_for_status()

    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding or "utf-8"

    return response.text


def load_source(source, timeout=20):
    """
    Charge le contenu à analyser depuis une URL (http/https)
    ou depuis un fichier local (.js, .html, .txt, ...).
    """
    source = source.strip()
    if source.startswith("view-source:"):
        source = source[len("view-source:"):].strip()

    if re.match(r"^https?://", source, re.IGNORECASE):
        return fetch_html(source, timeout)

    path = Path(source).expanduser()
    if not path.is_file():
        raise ValueError(
            f"Source introuvable : {source!r} "
            "(attendu : lien http(s):// ou chemin de fichier existant)"
        )

    return path.read_text(encoding="utf-8", errors="replace")


# ---------- ANALYSE DE PAGE ----------

class PageAnalysis:
    """Résultat de l'analyse d'une page."""

    def __init__(self, link_lists, ordered_lists,
                 episode_numbers=None, numbering_mode="auto",
                 episode_count=None):
        self.link_lists = link_lists
        self.ordered_lists = ordered_lists
        self.episode_numbers = episode_numbers
        self.numbering_mode = numbering_mode
        self.episode_count = episode_count


def order_lists(link_lists):
    """Liste prioritaire = première liste contenant un lien sibnet."""
    if not link_lists:
        raise ValueError(
            "Aucune liste de liens de téléchargement trouvée "
            "(seul epsAS a été détecté).")
    priority_name = next(
        (name for name, lst in link_lists.items()
         if any("sibnet" in url.lower() for url in lst)),
        None,
    )
    if priority_name is None:
        priority_name = next(iter(link_lists))

    return [priority_name] + [n for n in link_lists if n != priority_name]


def analyse_page(html):
    """Construit une PageAnalysis à partir du HTML de la page."""
    arrays = {name: lst for name, lst in extract_js_arrays(html).items() if lst}

    if "epsAS" in arrays:
        link_lists = {name: lst for name, lst in arrays.items() if name != "epsAS"}
        fix_vidmoly_domains(link_lists)
        return PageAnalysis(
            link_lists=link_lists,
            ordered_lists=order_lists(link_lists),
            episode_numbers=extract_episode_numbers(arrays["epsAS"]),
            numbering_mode="auto",
        )

    if not arrays:
        raise ValueError("Aucun tableau de liens détecté dans la page.")

    link_lists = dict(arrays)
    fix_vidmoly_domains(link_lists)

    lengths = {len(lst) for lst in link_lists.values()}
    if len(lengths) == 1:
        numbering_mode, episode_count = "count", lengths.pop()
    else:
        numbering_mode, episode_count = "range", None

    return PageAnalysis(
        link_lists=link_lists,
        ordered_lists=order_lists(link_lists),
        numbering_mode=numbering_mode,
        episode_count=episode_count,
    )


def resolve_episode_numbers(analysis, first=None, last=None):
    """Calcule la liste des numéros d'épisodes selon le mode de numérotation."""
    if analysis.numbering_mode == "auto":
        return list(analysis.episode_numbers)

    if analysis.numbering_mode == "count":
        if first is None:
            raise ValueError("Numéro de début requis.")
        return list(range(first, first + analysis.episode_count))

    if first is None or last is None:
        raise ValueError("Numéros de début et de fin requis.")
    if first > last:
        first, last = last, first
    return list(range(first, last + 1))


# ---------- TÉLÉCHARGEMENT ----------

def find_ytdlp():
    """Trouve yt-dlp : exécutable dans le PATH, sinon `python -m yt_dlp`."""
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]

    try:
        subprocess.run(
            [sys.executable, "-m", "yt_dlp", "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return [sys.executable, "-m", "yt_dlp"]
    except (OSError, subprocess.CalledProcessError):
        return None


def parse_ytdlp_progress(line):
    """
    Extrait la progression d'une ligne yt-dlp.
    Retourne dict(pct, speed, eta) (speed/eta peuvent être None) ou None.
    """
    m = YTDLP_PROGRESS_RE.search(line)
    if not m:
        return None

    speed = size = eta = None
    if m.group("speed"):
        speed = float(m.group("speed")) * UNIT_TO_BYTES[m.group("speed_unit")]
    if m.group("eta") and m.group("eta").lower() != "unknown":
        eta = 0
        for part in m.group("eta").split(":"):
            eta = eta * 60 + int(part)
    size = float(m.group("size")) * UNIT_TO_BYTES[m.group("size_unit")]

    return {
        "pct": float(m.group("pct")),
        "size": size,
        "speed": speed,
        "eta": eta,
    }


def fmt_speed(bytes_per_s, decimals=2):
    if bytes_per_s is None:
        return "?"
    value = float(bytes_per_s)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.{decimals}f} {unit}/s"
        value /= 1024
    return f"{value:.{decimals}f} GiB/s"


def fmt_size(num_bytes):
    if num_bytes is None:
        return "?"
    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} GiB"


def fmt_eta(seconds):
    if seconds is None:
        return "ETA ?"
    seconds = int(seconds)
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"ETA {hours:d}:{minutes:02d}:{sec:02d}"
    return f"ETA {minutes:02d}:{sec:02d}"


def speed_at(samples, t_cursor):
    """
    Vitesse à l'instant t_cursor : interpolée entre les deux échantillons
    qui l'encadrent, ou échantillon le plus proche si t_cursor est hors
    de la plage couverte. Retourne (instant retenu, vitesse) ou (None, None).
    """
    if not samples:
        return None, None
    if t_cursor >= samples[-1][0]:
        return samples[-1]
    if t_cursor <= samples[0][0]:
        return samples[0]
    for (t0, s0), (t1, s1) in zip(samples, samples[1:]):
        if t0 <= t_cursor <= t1:
            if t1 == t0:
                return t1, s1
            f = (t_cursor - t0) / (t1 - t0)
            return t_cursor, s0 + (s1 - s0) * f
    return samples[-1]


def run_ytdlp(cmd_base, url, dest_path, episode_number,
              on_output=None, on_progress=None, stop_event=None):
    filename = f"{episode_number:04d}.mp4"

    cmd = cmd_base + [
        "--merge-output-format", "mp4",
        "--no-warnings",
        "-o", str(dest_path / filename),
        url,
    ]

    if on_output is None and on_progress is None:
        proc = subprocess.run(cmd)
        return proc.returncode == 0

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        if on_output is not None:
            on_output(f"[!] Impossible de lancer yt-dlp : {exc}")
        return False

    for line in proc.stdout:
        line = line.rstrip("\n")
        if on_output is not None:
            on_output(line)
        if on_progress is not None:
            prog = parse_ytdlp_progress(line)
            if prog is not None:
                prog["episode"] = episode_number
                on_progress(prog)
        if stop_event is not None and stop_event.is_set():
            proc.kill()
            if on_output is not None:
                on_output("[!] yt-dlp arrêté.")
            break
    proc.wait()

    return proc.returncode == 0


def wait_or_stop(seconds, stop_event=None):
    """Attend `seconds` secondes, interrompu par stop_event si fourni."""
    if stop_event is None:
        time.sleep(seconds)
        return True
    return not stop_event.wait(seconds)


def download_episodes(analysis, episode_numbers, wanted, dest_path, cmd_base,
                      log=print, stop_event=None, max_retries=None,
                      on_episode_start=None, on_progress=None,
                      on_episode_done=None):
    """
    Télécharge les épisodes voulus en essayant chaque source dans l'ordre.
    Retourne une liste de tuples (épisode, succès).
    """
    dest_path.mkdir(parents=True, exist_ok=True)
    results = []

    for ep in wanted:
        if stop_event is not None and stop_event.is_set():
            log("[!] Téléchargement interrompu.")
            break

        if ep not in episode_numbers:
            log(f"[!] Épisode {ep} indisponible, ignoré")
            continue

        idx = episode_numbers.index(ep)
        log(f"\n=== Épisode {ep} (index {idx}) ===")
        if on_episode_start is not None:
            on_episode_start(ep, idx)

        attempts = 0
        while True:
            success = False

            for list_name in analysis.ordered_lists:
                if stop_event is not None and stop_event.is_set():
                    break

                links = analysis.link_lists[list_name]
                if idx >= len(links):
                    continue

                url = links[idx]
                log(f"Essai avec la liste {list_name}")
                log(f"Lien : {url}")

                if run_ytdlp(cmd_base, url, dest_path, ep, on_output=log,
                             on_progress=on_progress, stop_event=stop_event):
                    log(f"[OK] Épisode {ep} téléchargé")
                    success = True
                    break

                log(f"[ÉCHEC] avec {list_name}")

            if success:
                results.append((ep, True))
                if on_episode_done is not None:
                    on_episode_done(ep, True)
                break

            attempts += 1
            if max_retries is not None and attempts >= max_retries:
                log(f"[!] Épisode {ep} : abandon après {attempts} tentative(s)")
                results.append((ep, False))
                if on_episode_done is not None:
                    on_episode_done(ep, False)
                break

            if stop_event is not None and stop_event.is_set():
                log(f"[!] Épisode {ep} : arrêt demandé, épisode incomplet.")
                results.append((ep, False))
                if on_episode_done is not None:
                    on_episode_done(ep, False)
                break

            log("Tous les liens ont échoué.")
            log(f"Attente de {RETRY_WAIT_SECONDS // 60} minutes "
                f"avant nouvelle tentative (essai {attempts + 1})...\n")

            if not wait_or_stop(RETRY_WAIT_SECONDS, stop_event):
                log(f"[!] Épisode {ep} : arrêt demandé, épisode incomplet.")
                results.append((ep, False))
                if on_episode_done is not None:
                    on_episode_done(ep, False)
                break

    return results


def resolve_dest_path(raw, script_dir):
    """Résout le dossier de destination (absolu ou relatif au script)."""
    path = Path(raw.strip() or "épisodes").expanduser()
    if not path.is_absolute():
        path = script_dir / path
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------- INTERFACE GRAPHIQUE (optionnelle) ----------

def gui_disponible():
    return tk is not None


def run_gui(cmd_base, args=None):
    class TelechargeurApp:
        def __init__(self, root, args=None):
            self.root = root
            root.title("Téléchargeur multi-sources yt-dlp")
            root.geometry("800x680")
            root.minsize(640, 520)

            self.messages = queue.Queue()
            self.stop_event = threading.Event()
            self.analysis = None
            self.script_dir = Path(__file__).resolve().parent
            self.speed_samples = []   # [(monotonic, octets/s)] sur 60 s
            self.progress_seen = False
            self.mouse_pos = None     # (x, y) sur le graphique de vitesse

            self._build_widgets()
            self._apply_cli_args(args)
            root.protocol("WM_DELETE_WINDOW", self.on_close)
            root.after(100, self._poll_messages)

        def _apply_cli_args(self, args):
            """Pré-remplit les champs avec les paramètres de la ligne de
            commande, puis lance l'analyse si une source est fournie."""
            if args is None:
                return
            if getattr(args, "fichier", None):
                self.url_var.set(args.fichier)
            elif getattr(args, "url", None):
                self.url_var.set(args.url)
            if getattr(args, "dest", None):
                self.dest_var.set(args.dest)
            if getattr(args, "episodes", None):
                self.sel_var.set(args.episodes)
            if getattr(args, "debut", None) is not None:
                self.first_var.set(str(args.debut))
            if getattr(args, "fin", None) is not None:
                self.last_var.set(str(args.fin))
            if self.url_var.get().strip():
                self.on_analyse()

        # ----- construction de l'interface -----

        def _build_widgets(self):
            main = ttk.Frame(self.root, padding=10)
            main.pack(fill="both", expand=True)
            main.columnconfigure(0, weight=1)
            main.rowconfigure(11, weight=1)

            ttk.Label(main, text="Lien de la page ou fichier local (.js/.html) :").grid(
                row=0, column=0, sticky="w")
            url_row = ttk.Frame(main)
            url_row.grid(row=1, column=0, sticky="ew", pady=(0, 6))
            url_row.columnconfigure(0, weight=1)
            self.url_var = tk.StringVar()
            ttk.Entry(url_row, textvariable=self.url_var).grid(row=0, column=0, sticky="ew")
            ttk.Button(url_row, text="Fichier…", command=self.choose_source_file).grid(
                row=0, column=1, padx=(6, 0))

            ttk.Label(main, text="Dossier de destination :").grid(row=2, column=0, sticky="w")
            dest_row = ttk.Frame(main)
            dest_row.grid(row=3, column=0, sticky="ew", pady=(0, 6))
            dest_row.columnconfigure(0, weight=1)
            self.dest_var = tk.StringVar(value="épisodes")
            ttk.Entry(dest_row, textvariable=self.dest_var).grid(row=0, column=0, sticky="ew")
            ttk.Button(dest_row, text="Parcourir…", command=self.choose_dest).grid(
                row=0, column=1, padx=(6, 0))

            self.btn_analyse = ttk.Button(main, text="Analyser la page",
                                          command=self.on_analyse)
            self.btn_analyse.grid(row=4, column=0, sticky="w", pady=(2, 6))

            self.info_var = tk.StringVar(
                value="Renseigne le lien (ou choisis un fichier .js/.html) "
                      "puis clique sur « Analyser la page ».")
            ttk.Label(main, textvariable=self.info_var, wraplength=760,
                      foreground="#555555").grid(row=5, column=0, sticky="w", pady=(0, 6))

            num_frame = ttk.LabelFrame(main, text="Numérotation (si nécessaire)", padding=6)
            num_frame.grid(row=6, column=0, sticky="ew", pady=(0, 6))
            ttk.Label(num_frame, text="Premier épisode :").grid(row=0, column=0, sticky="w")
            self.first_var = tk.StringVar()
            self.first_entry = ttk.Entry(num_frame, textvariable=self.first_var,
                                         width=8, state="disabled")
            self.first_entry.grid(row=0, column=1, padx=(4, 16))
            ttk.Label(num_frame, text="Dernier épisode :").grid(row=0, column=2, sticky="w")
            self.last_var = tk.StringVar()
            self.last_entry = ttk.Entry(num_frame, textvariable=self.last_var,
                                        width=8, state="disabled")
            self.last_entry.grid(row=0, column=3, padx=(4, 0))
            self.range_var = tk.StringVar()
            ttk.Label(num_frame, textvariable=self.range_var, foreground="#555555").grid(
                row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))
            self.first_var.trace_add("write", lambda *_: self._update_range_label())
            self.last_var.trace_add("write", lambda *_: self._update_range_label())

            ttk.Label(main, text="Épisodes à télécharger (ex : 225, 227-369 ou 'all') :").grid(
                row=7, column=0, sticky="w")
            self.sel_var = tk.StringVar()
            ttk.Entry(main, textvariable=self.sel_var).grid(
                row=8, column=0, sticky="ew", pady=(0, 8))

            btns = ttk.Frame(main)
            btns.grid(row=9, column=0, sticky="w")
            self.btn_download = ttk.Button(btns, text="Télécharger",
                                           command=self.on_download)
            self.btn_download.pack(side="left")
            self.btn_stop = ttk.Button(btns, text="Arrêter", command=self.on_stop,
                                       state="disabled")
            self.btn_stop.pack(side="left", padx=8)

            # ----- progression -----
            prog_frame = ttk.LabelFrame(main, text="Progression", padding=6)
            prog_frame.grid(row=10, column=0, sticky="ew", pady=(8, 0))
            prog_frame.columnconfigure(0, weight=1)

            self.current_var = tk.StringVar(value="Aucun téléchargement en cours.")
            ttk.Label(prog_frame, textvariable=self.current_var).grid(
                row=0, column=0, sticky="w")
            self.bar_current = ttk.Progressbar(prog_frame, maximum=100)
            self.bar_current.grid(row=1, column=0, sticky="ew", pady=(3, 6))

            self.speed_canvas = tk.Canvas(prog_frame, height=110,
                                          background="#1e1e1e",
                                          highlightthickness=0,
                                          cursor="crosshair")
            self.speed_canvas.grid(row=2, column=0, sticky="ew")
            self.speed_canvas.bind("<Motion>", self._on_speed_hover)
            self.speed_canvas.bind("<Leave>", self._on_speed_leave)
            ttk.Label(prog_frame, text="Vitesse (60 dernières secondes)",
                      foreground="#555555").grid(row=3, column=0, sticky="w")

            self.overall_var = tk.StringVar(value="Épisodes terminés : 0/0")
            ttk.Label(prog_frame, textvariable=self.overall_var).grid(
                row=4, column=0, sticky="w", pady=(6, 0))
            self.bar_overall = ttk.Progressbar(prog_frame, maximum=100)
            self.bar_overall.grid(row=5, column=0, sticky="ew", pady=(3, 0))

            log_frame = ttk.LabelFrame(main, text="Journal", padding=4)
            log_frame.grid(row=11, column=0, sticky="nsew", pady=(8, 0))
            log_frame.columnconfigure(0, weight=1)
            log_frame.rowconfigure(0, weight=1)
            self.log_text = tk.Text(log_frame, height=16, state="disabled",
                                    wrap="word")
            self.log_text.grid(row=0, column=0, sticky="nsew")
            scrollbar = ttk.Scrollbar(log_frame, command=self.log_text.yview)
            scrollbar.grid(row=0, column=1, sticky="ns")
            self.log_text.configure(yscrollcommand=scrollbar.set)

        # ----- journal et actions thread-safe -----

        def log(self, message):
            self.messages.put(("log", str(message)))

        def _call(self, fn):
            self.messages.put(("call", fn))

        def _poll_messages(self):
            try:
                while True:
                    kind, payload = self.messages.get_nowait()
                    if kind == "log":
                        self.log_text.configure(state="normal")
                        self.log_text.insert("end", payload + "\n")
                        self.log_text.see("end")
                        self.log_text.configure(state="disabled")
                    elif kind == "call":
                        payload()
                    elif kind == "progress":
                        self._handle_progress(payload)
                    elif kind == "episode_done":
                        self._handle_episode_done(payload)
            except queue.Empty:
                pass
            # Redessin systématique : la courbe défile, vieillit et laisse
            # place à « En attente de données… » quand il n'y a plus rien.
            self._draw_speed_chart()
            self.root.after(100, self._poll_messages)

        def set_busy(self, busy):
            def do():
                state = "disabled" if busy else "normal"
                self.btn_analyse.configure(state=state)
                self.btn_download.configure(state=state)
            self._call(do)

        def set_downloading(self, downloading):
            def do():
                if downloading:
                    self.btn_analyse.configure(state="disabled")
                    self.btn_download.configure(state="disabled")
                    self.btn_stop.configure(state="normal")
                else:
                    self.btn_analyse.configure(state="normal")
                    self.btn_download.configure(state="normal")
                    self.btn_stop.configure(state="disabled")
            self._call(do)

        # ----- progression -----

        def _reset_progress(self, total):
            def do():
                self.speed_samples = []
                self.progress_seen = False
                self.current_var.set("Aucun téléchargement en cours.")
                self.bar_current["value"] = 0
                self.overall_var.set(f"Épisodes terminés : 0/{total}")
                self.bar_overall["value"] = 0
                self._draw_speed_chart()
            self._call(do)

        def _handle_progress(self, prog):
            self.progress_seen = True
            speed = prog.get("speed")
            if speed is not None:
                self.speed_samples.append((time.monotonic(), speed))
            self.bar_current["value"] = prog["pct"]
            self.current_var.set(
                f"Épisode {prog['episode']} : {prog['pct']:.1f} % "
                f"de {fmt_size(prog.get('size'))} — "
                f"{fmt_speed(speed)} — {fmt_eta(prog.get('eta'))}")

        def _handle_episode_done(self, data):
            ep, ok, done, total = data
            self.overall_var.set(f"Épisodes terminés : {done}/{total}")
            if total > 0:
                self.bar_overall["value"] = done / total * 100
            if not ok:
                self.log(f"[!] Épisode {ep} non terminé.")

        def _on_speed_hover(self, event):
            self.mouse_pos = (event.x, event.y)
            self._draw_speed_chart()

        def _on_speed_leave(self, _event):
            self.mouse_pos = None
            self._draw_speed_chart()

        def _draw_speed_tooltip(self, canvas, w, now, samples,
                                pad_l, pad_r, pad_t, pad_b):
            """Affiche la vitesse à l'endroit pointé par la souris."""
            if self.mouse_pos is None:
                return
            mx, my = self.mouse_pos
            chart_w = w - pad_l - pad_r
            if not (pad_l <= mx <= pad_l + chart_w):
                return

            if not samples:
                texte = "Aucune donnée de vitesse"
            else:
                # Position temporelle du curseur dans la fenêtre de 60 s.
                # Sens de la courbe : le présent à droite, le passé à gauche,
                # donc l'âge décroît quand la souris va vers la droite.
                # L'âge affiché dépend uniquement de la position de la souris,
                # donc il reste stable au lieu de sauter entre deux points.
                frac = (mx - pad_l) / chart_w
                age_cursor = (1.0 - frac) * SPEED_WINDOW_SECONDS
                t_cursor = now - age_cursor
                t, s = speed_at(samples, t_cursor)
                age = max(0.0, now - t)
                texte = f"{fmt_speed(s)} — il y a {age:.0f} s"

            item = canvas.create_text(0, 0, text=texte, anchor="nw",
                                      fill="#dddddd",
                                      font=("TkDefaultFont", 8))
            bx, by, bx2, by2 = canvas.bbox(item)
            tw, th = bx2 - bx, by2 - by
            x = mx + 10
            if x + tw + 6 > w:
                x = mx - tw - 16
            y = my - th - 14
            if y < 2:
                y = my + 14
            canvas.delete(item)
            canvas.create_rectangle(x, y, x + tw + 8, y + th + 6,
                                    fill="#333333", outline="#666666")
            canvas.create_text(x + 4, y + 3, text=texte, anchor="nw",
                               fill="#dddddd", font=("TkDefaultFont", 8))

        def _draw_speed_chart(self):
            canvas = self.speed_canvas
            canvas.delete("all")
            w = canvas.winfo_width()
            h = canvas.winfo_height()
            if w < 40 or h < 40:
                return

            now = time.monotonic()
            cutoff = now - SPEED_WINDOW_SECONDS
            self.speed_samples = [(t, s) for t, s in self.speed_samples
                                  if t >= cutoff]

            pad_l, pad_r, pad_t, pad_b = 52, 12, 12, 20
            chart_w = w - pad_l - pad_r
            chart_h = h - pad_t - pad_b

            samples = self.speed_samples
            if len(samples) < 2:
                canvas.create_text(
                    pad_l + chart_w / 2, pad_t + chart_h / 2,
                    text="En attente de données de vitesse…",
                    fill="#888888", font=("TkDefaultFont", 9))
                self._draw_speed_tooltip(canvas, w, now, samples,
                                         pad_l, pad_r, pad_t, pad_b)
                return

            max_speed = max(s for _, s in samples) or 1.0

            points = []
            for t, s in samples:
                x = pad_l + (1 - (now - t) / SPEED_WINDOW_SECONDS) * chart_w
                y = pad_t + chart_h - (s / max_speed) * chart_h
                points.extend((x, y))

            baseline = pad_t + chart_h
            first_x = points[0]
            last_x = points[-2]
            canvas.create_polygon(
                [first_x, baseline] + points + [last_x, baseline],
                fill="#204060", outline="")
            canvas.create_line(
                points, fill="#4fc3f7", width=2, smooth=True)

            canvas.create_line(pad_l, baseline, pad_l + chart_w, baseline,
                               fill="#555555")
            # Max de l'axe : dessiné dans le graphique (et non à gauche du
            # tracé) pour ne jamais dépasser du canvas, arrondi à 1 décimale.
            canvas.create_text(pad_l + 6, pad_t + 2, anchor="w",
                               text=fmt_speed(max_speed, decimals=1),
                               fill="#aaaaaa", font=("TkDefaultFont", 8))
            canvas.create_text(pad_l - 6, baseline, anchor="e",
                               text="60 s", fill="#888888",
                               font=("TkDefaultFont", 8))
            canvas.create_text(pad_l + chart_w, baseline + 10, anchor="e",
                               text="0", fill="#888888",
                               font=("TkDefaultFont", 8))

            self._draw_speed_tooltip(canvas, w, now, samples,
                                     pad_l, pad_r, pad_t, pad_b)

        # ----- interactions -----

        def choose_dest(self):
            path = filedialog.askdirectory(initialdir=str(self.script_dir))
            if path:
                self.dest_var.set(path)

        def choose_source_file(self):
            path = filedialog.askopenfilename(
                initialdir=str(self.script_dir),
                filetypes=[
                    ("Fichiers JS / HTML", "*.js *.html *.htm *.txt"),
                    ("Tous les fichiers", "*.*"),
                ],
            )
            if path:
                self.url_var.set(path)

        def on_analyse(self):
            source = self.url_var.get().strip()
            if not source:
                messagebox.showwarning("Source manquante",
                                       "Renseigne d'abord le lien ou le fichier à analyser.")
                return
            self.set_busy(True)
            self.info_var.set("Analyse de la page en cours…")
            threading.Thread(target=self._analyse_worker, args=(source,),
                             daemon=True).start()

        def _analyse_worker(self, source):
            try:
                html = load_source(source)
                analysis = analyse_page(html)
            except Exception as exc:
                self.log(f"[ERREUR] Analyse impossible : {exc}")
                self._call(lambda: self.info_var.set(
                    "Analyse impossible, vérifie le lien ou le fichier."))
                self.set_busy(False)
                return

            self.analysis = analysis
            self.log(f"Liste prioritaire : {analysis.ordered_lists[0]}")
            autres = analysis.ordered_lists[1:]
            self.log(f"Autres listes : {', '.join(autres) if autres else 'aucune'}")

            if analysis.numbering_mode == "auto":
                nums = analysis.episode_numbers
                self.log(f"Épisodes détectés ({len(nums)}) : "
                         f"{', '.join(str(n) for n in nums)}")

                def update():
                    self.info_var.set(
                        f"Analyse terminée : {len(nums)} épisode(s) détecté(s).")
                    self.first_var.set(str(min(nums)) if nums else "")
                    self.last_var.set(str(max(nums)) if nums else "")
                    self.first_entry.configure(state="disabled")
                    self.last_entry.configure(state="disabled")
                    self._update_range_label()
                    self.set_busy(False)
            elif analysis.numbering_mode == "count":
                self.log(f"{analysis.episode_count} épisode(s) trouvés dans les listes.")

                def update():
                    self.info_var.set(
                        f"{analysis.episode_count} épisode(s) trouvés : "
                        "indique le numéro du premier épisode.")
                    self.first_entry.configure(state="normal")
                    self.last_entry.configure(state="disabled")
                    self._update_range_label()
                    self.set_busy(False)
            else:
                def update():
                    self.info_var.set(
                        "Numérotation à préciser : indique les numéros "
                        "du premier et du dernier épisode.")
                    self.first_entry.configure(state="normal")
                    self.last_entry.configure(state="normal")
                    self._update_range_label()
                    self.set_busy(False)

            self._call(update)

        def _int_or_none(self, text):
            text = text.strip()
            return int(text) if text else None

        def _update_range_label(self, *_):
            analysis = self.analysis
            if analysis is None:
                self.range_var.set("")
                return

            if analysis.numbering_mode == "auto":
                nums = analysis.episode_numbers
                if nums:
                    self.range_var.set(
                        f"Épisodes disponibles : {min(nums)} à {max(nums)} "
                        f"({len(nums)} épisodes)")
                else:
                    self.range_var.set("")
                return

            if analysis.numbering_mode == "count":
                first = self._int_or_none(self.first_var.get())
                if first is None:
                    self.range_var.set(
                        f"{analysis.episode_count} épisode(s) trouvés : "
                        "tape le numéro du premier épisode pour voir la plage.")
                else:
                    self.range_var.set(
                        f"Épisodes disponibles : {first} à "
                        f"{first + analysis.episode_count - 1} "
                        f"({analysis.episode_count} épisodes)")
                return

            first = self._int_or_none(self.first_var.get())
            last = self._int_or_none(self.last_var.get())
            if first is None or last is None:
                self.range_var.set(
                    "Tape les numéros du premier et du dernier épisode "
                    "pour voir la plage.")
            elif first > last:
                self.range_var.set(
                    f"[!] Premier épisode ({first}) supérieur "
                    f"au dernier ({last}).")
            else:
                self.range_var.set(
                    f"Épisodes disponibles : {first} à {last} "
                    f"({last - first + 1} épisodes)")

        def resolve_dest(self):
            raw = self.dest_var.get().strip() or "épisodes"
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = self.script_dir / path
            return path

        def on_download(self):
            analysis = self.analysis
            if analysis is None:
                messagebox.showwarning(
                    "Analyse manquante", "Analyse d'abord la page.")
                return

            try:
                first = (self._int_or_none(self.first_var.get())
                         if str(self.first_entry.cget("state")) == "normal" else None)
                last = (self._int_or_none(self.last_var.get())
                        if str(self.last_entry.cget("state")) == "normal" else None)
                episode_numbers = resolve_episode_numbers(analysis, first, last)
                wanted = parse_episode_selection(self.sel_var.get(),
                                                 universe=episode_numbers)
                if not wanted:
                    raise ValueError("Aucun épisode sélectionné.")
            except ValueError as exc:
                messagebox.showerror("Sélection invalide", str(exc))
                return

            self.log(f"\nÉpisodes sélectionnés : {wanted}")
            disponibles = [ep for ep in wanted if ep in episode_numbers]
            self._reset_progress(len(disponibles))
            self.stop_event.clear()
            self.set_downloading(True)

            threading.Thread(
                target=self._download_worker,
                args=(analysis, episode_numbers, wanted, self.resolve_dest()),
                daemon=True,
            ).start()

        def _download_worker(self, analysis, episode_numbers, wanted, dest_path):
            state = {"done": 0,
                     "total": len([ep for ep in wanted
                                   if ep in episode_numbers])}

            def on_episode_start(ep, idx):
                def do():
                    self.current_var.set(f"Épisode {ep} : démarrage…")
                    self.bar_current["value"] = 0
                    # Nouvel épisode : le graphique repart de zéro
                    self.speed_samples = []
                self._call(do)

            def on_progress(prog):
                self.messages.put(("progress", prog))

            def on_episode_done(ep, ok):
                state["done"] += 1
                self.messages.put(("episode_done",
                                   (ep, ok, state["done"], state["total"])))

            try:
                results = download_episodes(
                    analysis, episode_numbers, wanted, dest_path, cmd_base,
                    log=self.log, stop_event=self.stop_event,
                    on_episode_start=on_episode_start,
                    on_progress=on_progress,
                    on_episode_done=on_episode_done,
                )
                echecs = [ep for ep, ok in results if not ok]
                if echecs:
                    self.log(f"\n[!] Épisodes en échec : "
                             f"{', '.join(str(e) for e in echecs)}")
            except Exception as exc:
                self.log(f"[ERREUR] Téléchargement interrompu : {exc}")
            finally:
                self.log("\n=== Terminé ===")
                self.set_downloading(False)

        def on_stop(self):
            self.stop_event.set()
            self.log("[!] Arrêt demandé, attente de la fin du téléchargement en cours…")

        def on_close(self):
            self.stop_event.set()
            self.root.destroy()

    root = tk.Tk()
    TelechargeurApp(root, args)
    root.mainloop()


# ---------- MODE CONSOLE ----------

def run_cli(args, cmd_base):
    print("=== Téléchargeur multi-sources yt-dlp ===\n")

    script_dir = Path(__file__).resolve().parent

    dest = args.dest or input("Dossier de destination (relatif au script ou absolu) : ")
    try:
        dest_path = resolve_dest_path(dest, script_dir)
    except OSError as exc:
        sys.exit(f"Dossier de destination invalide : {exc}")

    source = args.fichier or args.url or input(
        "Lien de la page ou fichier local (.js/.html) : ").strip()
    if not source:
        sys.exit("Aucune source fournie.")

    print("\nChargement de la source...")
    try:
        html = load_source(source)
    except (requests.RequestException, ValueError) as exc:
        sys.exit(f"Impossible de récupérer la source : {exc}")
    except RuntimeError as exc:
        sys.exit(str(exc))

    try:
        analysis = analyse_page(html)
    except ValueError as exc:
        sys.exit(str(exc))

    print(f"\nListe prioritaire : {analysis.ordered_lists[0]}")
    autres = analysis.ordered_lists[1:]
    print(f"Autres listes : {', '.join(autres) if autres else 'aucune'}")

    try:
        if analysis.numbering_mode == "auto":
            episode_numbers = analysis.episode_numbers
        elif analysis.numbering_mode == "count":
            if args.debut is not None:
                first = args.debut
            else:
                print(f"\n{analysis.episode_count} épisode(s) trouvés dans les listes.")
                first = int(input("Numéro de début : "))
            episode_numbers = resolve_episode_numbers(analysis, first=first)
            print(f"Numérotation : {first} à {episode_numbers[-1]} "
                  f"({len(episode_numbers)} épisodes)")
        else:
            if args.debut is not None and args.fin is not None:
                first, last = args.debut, args.fin
            else:
                first = int(input("Numéro de début : "))
                last = int(input("Numéro de fin : "))
            episode_numbers = resolve_episode_numbers(analysis, first=first, last=last)
            print(f"Numérotation : {first} à {last} "
                  f"({len(episode_numbers)} épisodes)")
    except ValueError as exc:
        sys.exit(f"Numérotation invalide : {exc}")

    print(f"\nÉpisodes disponibles : {min(episode_numbers)} à {max(episode_numbers)} "
          f"({len(episode_numbers)} épisodes)")
    print("Détail :", ", ".join(str(n) for n in episode_numbers))
    selection = args.episodes or input("\nQuels épisodes télécharger ? ('all' = tout) ")
    try:
        wanted = parse_episode_selection(selection, universe=episode_numbers)
    except ValueError as exc:
        sys.exit(f"Sélection invalide : {exc}")
    if not wanted:
        sys.exit("Aucun épisode sélectionné.")

    print("\nÉpisodes sélectionnés :", wanted)

    results = []
    try:
        results = download_episodes(
            analysis, episode_numbers, wanted, dest_path, cmd_base,
            max_retries=args.max_retries,
        )
        echecs = [ep for ep, ok in results if not ok]
        if echecs:
            print(f"\n[!] Épisodes en échec : {', '.join(str(e) for e in echecs)}")
    except KeyboardInterrupt:
        print("\n[!] Interruption par l'utilisateur.")

    print("\n=== Terminé ===")
    return results


# ---------- PROGRAMME PRINCIPAL ----------

def main():
    enable_utf8_output()

    parser = argparse.ArgumentParser(
        description="Téléchargeur multi-sources yt-dlp "
                    "(interface graphique par défaut, --cli pour le mode console).")
    parser.add_argument("--cli", "--no-gui", dest="cli", action="store_true",
                        help="force le mode console (désactive l'interface graphique)")
    parser.add_argument("--gui", action="store_true",
                        help="force l'interface graphique (tkinter)")
    parser.add_argument("--dest", help="dossier de destination (mode console)")
    parser.add_argument("--url", help="lien de la page (mode console)")
    parser.add_argument("--fichier", "--file", dest="fichier",
                        help="fichier local .js/.html à analyser à la place de l'URL "
                             "(mode console)")
    parser.add_argument("--episodes", help="sélection d'épisodes, ex : 225,227-369 "
                                           "ou 'all' pour tout prendre (mode console)")
    parser.add_argument("--debut", "--first", dest="debut", type=int,
                        help="numéro du premier épisode quand la numérotation doit "
                             "être précisée (mode console)")
    parser.add_argument("--fin", "--last", dest="fin", type=int,
                        help="numéro du dernier épisode pour la numérotation "
                             "début/fin (mode console)")
    parser.add_argument("--max-retries", type=int, default=None,
                        help="nombre maximum de tentatives par épisode "
                             "(défaut : illimité, comme la version d'origine)")
    args = parser.parse_args()

    cmd_base = find_ytdlp()
    if cmd_base is None:
        sys.exit("yt-dlp est introuvable. Installe-le avec : pip install yt-dlp")

    if args.gui and not gui_disponible():
        print("[!] tkinter indisponible : basculement en mode console.")
        args.gui = False

    if not args.cli and gui_disponible():
        # La GUI s'ouvre avec les champs pré-remplis par les paramètres
        # (fichier/url, dossier, épisodes, début, fin) et analyse la source.
        run_gui(cmd_base, args)
        return

    if requests is None:
        sys.exit("Le module 'requests' est manquant. "
                 "Installe-le avec : pip install requests")

    results = run_cli(args, cmd_base)
    if any(not ok for _, ok in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
