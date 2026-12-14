#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
════════════════════════════════════════════════════════════════════════
  8-BIT MUSIC MAKER — Fabrique « sounds.pak » pour la version terminal
════════════════════════════════════════════════════════════════════════

  Compresse ton dossier de sons Scratch (s0-1.wav … noise1.wav) en un
  unique fichier « sounds.pak » : mono 8 bits, taux réduit, deflate.
  Les « silent*.wav » sont ignorés automatiquement (et les échantillons
  entièrement vides aussi). C'est ce .pak qu'il faut mettre sur la
  disquette avec music_tui.py.

  Lancement :
      python3 pack_sounds.py "~/Téléchargements/Sons musique scratch backup"
      python3 pack_sounds.py "<dossier>" -o sounds.pak --rate 11025
      python3 pack_sounds.py "<dossier>" --rate 8000      # si ça déborde

  Python 3 uniquement, aucune librairie externe.
"""
import argparse
import array
import math
import os
import re
import sys
import wave
import zlib

SAMPLE_RE = re.compile(r'^(s[0-3]|tri|noise)[-_ ]?(\d+)\.wav$', re.I)
SAMPLE_PREFIX = {'p12': ('s0',), 'p25': ('s1',), 'p50': ('s2', 's3'),
                 'tri': ('tri',), 'noise': ('noise',)}
NEED = ([('p12', k) for k in range(1, 25)] + [('p25', k) for k in range(1, 25)] +
        [('p50', k) for k in range(1, 25)] + [('tri', k) for k in range(1, 25)] +
        [('noise', k) for k in range(1, 17)])
FLOPPY = 720 * 1024


def read_wav(path):
    """-> (liste d'échantillons flottants -1..1 mono, taux)."""
    with wave.open(path, 'rb') as w:
        n, ch, sw, sr = w.getnframes(), w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(n)
    if sw == 1:
        d = [(v - 128) / 128.0 for v in raw]
    elif sw == 2:
        a = array.array('h')
        a.frombytes(raw)
        if sys.byteorder == 'big':
            a.byteswap()
        d = [v / 32768.0 for v in a]
    elif sw == 3:
        b = array.array('B')
        b.frombytes(raw)
        d = []
        for i in range(0, len(b) - 2, 3):
            v = b[i] | (b[i + 1] << 8) | (b[i + 2] << 16)
            if v >= 8388608:
                v -= 16777216
            d.append(v / 8388608.0)
    elif sw == 4:
        a = array.array('i')
        a.frombytes(raw)
        if sys.byteorder == 'big':
            a.byteswap()
        d = [v / 2147483648.0 for v in a]
    else:
        raise ValueError('largeur d échantillon inconnue : %d octets' % sw)
    if ch > 1:
        d = [sum(d[i:i + ch]) / ch for i in range(0, len(d) - ch + 1, ch)]
    return d, sr


def resample(d, sr_in, sr_out):
    if sr_in == sr_out or not d:
        return d
    n_out = int(round(len(d) * sr_out / sr_in))
    if n_out < 1:
        return d
    step = (len(d) - 1) / max(1, n_out - 1)
    out = []
    for i in range(n_out):
        x = i * step
        j = int(x)
        f = x - j
        if j + 1 < len(d):
            out.append(d[j] * (1 - f) + d[j + 1] * f)
        else:
            out.append(d[j])
    return out


def trim_silence(d, thresh=0.004, pad_ms=30, sr=11025):
    """Coupe le silence de fin (garde pad_ms de queue). Rien au début : les
    sons du projet commencent à zéro par convention."""
    n = len(d)
    while n > 0 and abs(d[n - 1]) < thresh:
        n -= 1
    if n == 0:
        return []
    return d[:min(len(d), n + int(sr * pad_ms / 1000))]


def to_u8(d):
    return bytes(max(0, min(255, int(round(v * 127)) + 128)) for v in d)


def synth_triangle(midi, sr, dur=0.112):
    """Repli si les fichiers triX.wav manquent (comme le codec)."""
    f = 440.0 * 2 ** ((midi - 69) / 12)
    out = []
    for i in range(int(sr * dur)):
        t = i / sr
        v = 2 / math.pi * math.asin(math.sin(2 * math.pi * f * t)) * math.exp(-t * 6)
        out.append(v)
    return out


def write_pak(path, sr, samples):
    with open(path, 'wb') as f:
        f.write(b'SB3PAK1')
        f.write(sr.to_bytes(4, 'little'))
        f.write(len(samples).to_bytes(2, 'little'))
        for key in sorted(samples):
            data = zlib.compress(samples[key], 9)
            kb = key.encode('utf-8')
            f.write(bytes([len(kb)]))
            f.write(kb)
            f.write(len(data).to_bytes(4, 'little'))
            f.write(data)


def main():
    ap = argparse.ArgumentParser(description='Compresser les sons du projet en sounds.pak')
    ap.add_argument('dossier')
    ap.add_argument('-o', '--out', default=None, help='fichier .pak à écrire (défaut : sounds.pak ici)')
    ap.add_argument('--rate', type=int, default=11025, help='taux d échantillonnage du pak (défaut 11025)')
    ap.add_argument('--no-trim', action='store_true', help='ne pas couper le silence de fin')
    args = ap.parse_args()
    folder = os.path.expanduser(os.path.expandvars(args.dossier))
    if not os.path.isdir(folder):
        sys.exit('Dossier introuvable : %s' % folder)

    found = {}
    ignored = []
    for fn in sorted(os.listdir(folder)):
        m = SAMPLE_RE.match(fn)
        if not m:
            if fn.lower().startswith('silent'):
                ignored.append(fn)
            continue
        pre, k = m.group(1).lower(), int(m.group(2))
        for ch, pres in SAMPLE_PREFIX.items():
            if pre in pres and (ch, k) not in found:
                found[(ch, k)] = os.path.join(folder, fn)

    if not found:
        sys.exit('Aucun fichier s0-1.wav / s1-1.wav / s2-1.wav / tri1.wav / noise1.wav trouvé.')

    samples, empty, synth = {}, [], []
    for ch, k in NEED:
        key = '%s-%d' % (ch, k)
        if (ch, k) in found:
            d, sr = read_wav(found[(ch, k)])
            d = resample(d, sr, args.rate)
            if not args.no_trim:
                d = trim_silence(d, sr=args.rate)
            if not d or max(abs(v) for v in d) < 0.004:
                empty.append(key)
                continue
            samples[key] = to_u8(d)
        elif ch == 'tri':
            samples[key] = to_u8(resample(synth_triangle(48 + k - 1, args.rate), args.rate, args.rate))
            synth.append(key)
        else:
            samples[key] = b'\x80'
            empty.append(key)

    out = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sounds.pak')
    write_pak(out, args.rate, samples)
    size = os.path.getsize(out)

    missing = [ '%s-%d' % n for n in NEED if '%s-%d' % n not in samples and '%s-%d' % n not in synth ]
    print('pak écrit : %s (%d échantillons, %d Hz)' % (out, len(samples), args.rate))
    for msg, lst in (('vides/silencieux remplacés par du silence', empty),
                     ('triangles synthétisés (fichiers manquants)', synth),
                     ('réellement manquants', missing)):
        if lst:
            print('  %s : %s%s' % (msg, ', '.join(lst[:10]), ' …' if len(lst) > 10 else ''))
    if ignored:
        print('  silent*.wav ignorés : %d fichier(s)' % len(ignored))
    print('taille du pak : %d octets (%.1f Ko)' % (size, size / 1024))
    prog = os.path.getsize(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'music_tui.py')) \
         + os.path.getsize(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sb3_music_codec.py'))
    total = size + prog
    print('pak + programmes : %d octets — disquette DD (720 Ko) : %s'
          % (total, 'OK, il reste %d octets' % (FLOPPY - total) if total <= FLOPPY
             else 'TROP GRAND de %d octets — réessaie avec --rate 8000 (ou 6000)' % (total - FLOPPY)))


if __name__ == '__main__':
    main()
