"""
Sons e música procedurais para o Naval Combat (pygame + numpy).

Tudo é gerado em memória, sem arquivos externos. Se não houver áudio ou numpy,
todas as funções viram no-op e o jogo continua funcionando em silêncio.
"""

from __future__ import annotations
from typing import Dict

try:
    import numpy as np
    import pygame
    HAS_DEPS = True
except ImportError:  # pragma: no cover
    HAS_DEPS = False

SR = 22050
_sounds: Dict[str, "pygame.mixer.Sound"] = {}
_music = None
_music_channel = None
_ready = False
_muted = False
_music_off = False
MUSIC_VOL = 0.28


# ---------- utilidades de síntese ----------
def _t(dur):
    return np.linspace(0, dur, int(SR * dur), endpoint=False)


def _noise(dur):
    return np.random.uniform(-1, 1, int(SR * dur))


def _lowpass(x, k):
    return np.convolve(x, np.ones(k) / k, mode="same")


def _decay(n, tau):
    return np.exp(-np.arange(n) / (SR * tau))


def _sweep(f0, f1, dur):
    t = _t(dur)
    f = np.linspace(f0, f1, len(t))
    return np.sin(2 * np.pi * np.cumsum(f) / SR)


def _tone(freq, dur, wave="sine"):
    t = _t(dur)
    if wave == "square":
        return np.sign(np.sin(2 * np.pi * freq * t)) * 0.6
    if wave == "saw":
        return 2 * ((freq * t) % 1) - 1
    return np.sin(2 * np.pi * freq * t)


def _fade(x, attack=0.005, release=0.03):
    n = len(x)
    a, r = max(1, int(SR * attack)), max(1, int(SR * release))
    env = np.ones(n)
    env[:a] = np.linspace(0, 1, a)
    if r < n:
        env[-r:] = np.linspace(1, 0, r)
    return x * env


def _snd(x, vol=1.0):
    x = np.clip(x * vol, -1, 1)
    pcm = (np.column_stack([x, x]) * 32767).astype(np.int16)
    return pygame.sndarray.make_sound(pcm)


# ---------- efeitos ----------
def _build_effects():
    fx = {}

    n = _noise(0.55)
    body = _lowpass(n, 40) * 3 * _decay(len(n), 0.12)
    fx["cannon"] = body * 0.8 + _sweep(110, 38, 0.55) * _decay(len(n), 0.16) * 0.9

    n = _noise(0.07)
    fx["aa"] = _fade(_lowpass(n, 3) * _decay(len(n), 0.02) * 0.7
                     + _tone(900, 0.07) * _decay(len(n), 0.015) * 0.3, 0.001, 0.01)

    n = _noise(0.9)
    fx["boom"] = (_lowpass(n, 60) * 4 * _decay(len(n), 0.22)
                  + _sweep(80, 28, 0.9) * _decay(len(n), 0.25)) * 0.9

    n = _noise(0.45)
    fx["splash"] = (n - _lowpass(n, 8)) * 0.5 * _decay(len(n), 0.1) * np.hanning(len(n)) ** 0.3

    t = _t(0.35)
    clang = sum(np.sin(2 * np.pi * f * t) * a for f, a in ((310, 1), (487, 0.7), (733, 0.5), (1211, 0.3)))
    fx["hit"] = clang * _decay(len(t), 0.07) * 0.35 + _noise(0.35) * _decay(len(t), 0.02) * 0.4

    horn = _tone(110, 0.9, "saw") * 0.4 + _tone(165, 0.9, "saw") * 0.3 + _tone(220, 0.9) * 0.25
    fx["wave"] = _fade(horn, 0.08, 0.35) * 0.7

    notes = [392, 494, 587, 784]
    fx["upgrade"] = np.concatenate([_fade(_tone(f, 0.09, "square"), 0.004, 0.03) * 0.35 for f in notes])
    fx["pickup"] = np.concatenate([_fade(_tone(f, 0.07), 0.003, 0.02) * 0.5 for f in (660, 990)])
    fx["click"] = _fade(_tone(760, 0.04, "square"), 0.001, 0.02) * 0.3
    fx["select"] = np.concatenate([_fade(_tone(f, 0.06), 0.003, 0.02) * 0.4 for f in (520, 780)])
    fx["defeat"] = np.concatenate([_fade(_tone(f, 0.22, "saw"), 0.01, 0.08) * 0.3
                                   for f in (330, 262, 196, 131)])
    fx["start"] = np.concatenate([_fade(_tone(f, 0.1, "square"), 0.004, 0.04) * 0.3
                                  for f in (262, 330, 392, 523)])
    return fx


def _build_music():
    """Loop de ~14 s em Lá menor: baixo, arpejo, bumbo e chimbal."""
    bpm = 104
    beat = 60 / bpm
    bars = 8
    total = int(SR * beat * 4 * bars)
    out = np.zeros(total)

    def put(sig, start_beat, vol):
        s = int(start_beat * beat * SR)
        e = min(total, s + len(sig))
        out[s:e] += sig[: e - s] * vol

    bass_roots = [110.0, 87.31, 130.81, 98.0]  # A2 F2 C3 G2
    arps = {110.0: (220, 261.6, 329.6), 87.31: (174.6, 220, 261.6),
            130.81: (261.6, 329.6, 392), 98.0: (196, 246.9, 293.7)}
    for bar in range(bars):
        root = bass_roots[bar % 4]
        for b in range(4):
            start = bar * 4 + b
            # baixo
            if b in (0, 2):
                put(_fade(_tone(root, beat * 1.9, "saw"), 0.01, 0.15) * _decay(int(SR * beat * 1.9), 0.9), start, 0.20)
            # arpejo (colcheias)
            for h in range(2):
                f = arps[root][(b * 2 + h) % 3]
                put(_fade(_tone(f, beat * 0.5), 0.004, 0.06) * _decay(int(SR * beat * 0.5), 0.25), start + h * 0.5, 0.09)
            # bumbo
            if b in (0, 2):
                k = _sweep(120, 45, 0.18) * _decay(int(SR * 0.18), 0.06)
                put(k, start, 0.55)
            # chimbal / caixa
            hat = _noise(0.05)
            hat = (hat - _lowpass(hat, 6)) * _decay(len(hat), 0.012)
            put(hat, start + 0.5, 0.28)
            if b in (1, 3):
                sn = _lowpass(_noise(0.14), 3) * _decay(int(SR * 0.14), 0.04)
                put(sn, start, 0.32)
    peak = np.max(np.abs(out)) or 1
    return out / peak * 0.8


# ---------- API ----------
def init() -> bool:
    global _ready, _music
    if not HAS_DEPS:
        print("[sounds] numpy/pygame ausente: jogo sem áudio")
        return False
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.pre_init(SR, -16, 2, 512)
            pygame.mixer.init()
        pygame.mixer.set_num_channels(24)
        for name, arr in _build_effects().items():
            _sounds[name] = _snd(arr)
        _music = _snd(_build_music())
        _ready = True
        return True
    except Exception as e:  # sem dispositivo de áudio
        print(f"[sounds] áudio indisponível: {e}")
        _ready = False
        return False


def play(name: str, volume: float = 1.0):
    if not _ready or _muted:
        return
    s = _sounds.get(name)
    if s:
        try:
            s.set_volume(max(0.0, min(1.0, volume)))
            s.play()
        except Exception:
            pass


def start_music():
    global _music_channel
    if not _ready or _music is None:
        return
    try:
        _music.set_volume(0 if (_muted or _music_off) else MUSIC_VOL)
        if _music_channel is None or not _music_channel.get_busy():
            _music_channel = _music.play(loops=-1)
    except Exception:
        pass


def toggle_mute() -> bool:
    global _muted
    _muted = not _muted
    _apply_music_volume()
    return _muted


def toggle_music() -> bool:
    """Liga/desliga só a música (efeitos continuam). Retorna True se desligada."""
    global _music_off
    _music_off = not _music_off
    _apply_music_volume()
    return _music_off


def _apply_music_volume():
    if _music is not None:
        try:
            _music.set_volume(0 if (_muted or _music_off) else MUSIC_VOL)
        except Exception:
            pass


def is_muted() -> bool:
    return _muted
