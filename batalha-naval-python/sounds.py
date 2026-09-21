"""
Efeitos sonoros procedurais para Batalha Naval (pygame + numpy).

Gera WAV em memória — não precisa de arquivos externos.
Se o áudio não estiver disponível, as chamadas são silenciosas (no-op).
"""

from __future__ import annotations
import struct
import io
from typing import Dict, Optional

import numpy as np

try:
    import pygame
    HAS_PYGAME = True
except ImportError:
    HAS_PYGAME = False

SAMPLE_RATE = 22050
_enabled = True
_initialized = False
_sounds: Dict[str, "pygame.mixer.Sound"] = {}


def _tone(freq: float, duration: float, volume: float = 0.4, wave: str = "sine") -> np.ndarray:
    n = int(SAMPLE_RATE * duration)
    t = np.linspace(0, duration, n, endpoint=False)
    if wave == "square":
        sig = np.sign(np.sin(2 * np.pi * freq * t))
    elif wave == "noise":
        sig = np.random.uniform(-1, 1, n)
    else:
        sig = np.sin(2 * np.pi * freq * t)
    # Envelope ADSR simples (ataque + decay)
    attack = max(1, int(0.02 * SAMPLE_RATE))
    release = max(1, int(0.05 * SAMPLE_RATE))
    env = np.ones(n)
    env[:attack] = np.linspace(0, 1, attack)
    if release < n:
        env[-release:] = np.linspace(1, 0, release)
    return (sig * env * volume).astype(np.float32)


def _mix(*parts: np.ndarray) -> np.ndarray:
    """Concatena trechos de áudio."""
    return np.concatenate(parts)


def _to_sound(mono: np.ndarray):
    """Converte array float32 mono em pygame.mixer.Sound."""
    # Clip e converte para int16 estéreo
    mono = np.clip(mono, -1.0, 1.0)
    stereo = np.column_stack([mono, mono])
    pcm = (stereo * 32767).astype(np.int16)
    return pygame.sndarray.make_sound(pcm)


def _build_library():
    """Gera todos os efeitos."""
    global _sounds

    # Tiro / splash (miss)
    miss = _mix(
        _tone(400, 0.04, 0.3, "sine"),
        _tone(200, 0.08, 0.25, "noise") * 0.5,
    )
    # Suaviza o noise
    n = _tone(0, 0.12, 0.0)  # placeholder size
    noise = np.random.uniform(-1, 1, int(SAMPLE_RATE * 0.1)).astype(np.float32)
    env = np.linspace(0.35, 0, len(noise))
    miss = _mix(_tone(350, 0.03, 0.25), noise * env)

    # Hit / explosão metálica
    hit = _mix(
        _tone(180, 0.06, 0.5, "square"),
        _tone(90, 0.12, 0.4, "sine"),
        np.random.uniform(-1, 1, int(SAMPLE_RATE * 0.08)).astype(np.float32)
        * np.linspace(0.5, 0, int(SAMPLE_RATE * 0.08)),
    )

    # Sunk — explosão maior + tom grave
    sunk_noise = np.random.uniform(-1, 1, int(SAMPLE_RATE * 0.25)).astype(np.float32)
    sunk_noise *= np.linspace(0.7, 0, len(sunk_noise))
    sunk = _mix(
        _tone(120, 0.1, 0.55, "square"),
        _tone(60, 0.2, 0.45, "sine"),
        sunk_noise,
        _tone(40, 0.15, 0.3, "sine"),
    )

    # Place unit
    place = _mix(
        _tone(520, 0.05, 0.3),
        _tone(680, 0.06, 0.25),
    )

    # Ready / start combat
    ready = _mix(
        _tone(440, 0.08, 0.3),
        _tone(554, 0.08, 0.3),
        _tone(659, 0.12, 0.35),
    )

    # Victory fanfare simples
    victory = _mix(
        _tone(523, 0.12, 0.35),  # C
        _tone(659, 0.12, 0.35),  # E
        _tone(784, 0.12, 0.35),  # G
        _tone(1046, 0.25, 0.4),  # C
    )

    # Defeat
    defeat = _mix(
        _tone(300, 0.15, 0.35),
        _tone(250, 0.15, 0.3),
        _tone(180, 0.3, 0.35),
    )

    # Click UI
    click = _tone(800, 0.03, 0.2)

    # AI turn
    ai_turn = _mix(
        _tone(300, 0.06, 0.25),
        _tone(250, 0.08, 0.2),
    )

    # Your turn
    your_turn = _mix(
        _tone(500, 0.05, 0.25),
        _tone(650, 0.08, 0.3),
    )

    # Reveal
    reveal = _mix(
        _tone(900, 0.04, 0.2),
        _tone(1200, 0.06, 0.2),
    )

    raw = {
        "miss": miss,
        "hit": hit,
        "sunk": sunk,
        "place": place,
        "ready": ready,
        "victory": victory,
        "defeat": defeat,
        "click": click,
        "ai_turn": ai_turn,
        "your_turn": your_turn,
        "reveal": reveal,
    }

    for name, arr in raw.items():
        try:
            _sounds[name] = _to_sound(arr)
        except Exception as e:
            print(f"[sounds] falha ao criar '{name}': {e}")


def init(enabled: bool = True) -> bool:
    """Inicializa o mixer e gera os sons. Retorna True se OK."""
    global _enabled, _initialized
    _enabled = enabled
    if not enabled or not HAS_PYGAME:
        return False
    if _initialized:
        return True
    try:
        pygame.mixer.pre_init(SAMPLE_RATE, -16, 2, 512)
        pygame.mixer.init()
        _build_library()
        _initialized = True
        print(f"[sounds] OK — {len(_sounds)} efeitos carregados")
        return True
    except Exception as e:
        print(f"[sounds] áudio indisponível: {e}")
        _enabled = False
        return False


def set_enabled(value: bool):
    global _enabled
    _enabled = value


def is_enabled() -> bool:
    return _enabled and _initialized


def play(name: str, volume: float = 1.0):
    """Toca um efeito pelo nome. Silencioso se áudio off."""
    if not _enabled or not _initialized:
        return
    snd = _sounds.get(name)
    if snd is None:
        return
    try:
        snd.set_volume(max(0.0, min(1.0, volume)))
        snd.play()
    except Exception:
        pass
