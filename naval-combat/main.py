#!/usr/bin/env python3
"""
Naval Combat — ação em tempo real (pygame)

Comande um navio de guerra e enfrente inimigos no MAR (canhoneiras e chefes),
na TERRA (torres costeiras) e no AR (caças e bombardeiros).

Menu
  ← / →  ou mouse   escolhe o navio       ENTER / clique   começa
  M                 liga/desliga o som    ESC              sai

Em jogo
  W / S         acelera / ré              A / D   leme
  Mouse         mira
  Botão esq.    canhões principais (artilharia: acerta mar e terra)
  Botão dir. / ESPAÇO   metralhadoras antiaéreas (boas contra aviões)
  E / Q         torpedo (só atinge alvos no mar, inclusive submarinos)
  Entre ondas   escolha 1 de 3 melhorias (teclas 1-2-3 ou clique)
  P pausa   M som   N música   R recomeça (game over)   ESC volta ao menu
Menu: ↑/↓ dificuldade   TAB modo   S loja permanente   C conquistas
Modos: Ondas • Comboio (escolte os cargueiros) • Porto (destrua os depósitos) • Sobrevivência (4 min)
Submarino: segure F ou Shift para mergulhar (imune a tiros; só torpedos e minas ferem)
Controle (gamepad): sticks movem/miram, A/RT canhões, B/RB antiaéreas, X/LB torpedo, Y mergulha, Start pausa
"""

from __future__ import annotations
import json
import math
import os
import random
import sys
from dataclasses import dataclass, field
from typing import List, Optional

import pygame
from pygame.math import Vector2 as V

import sounds

W, H = 1100, 700
WORLD_W, WORLD_H = 2200, 1600
FPS = 60
_BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
SAVE_PATH = os.path.join(_BASE, "highscore.json")

COL = {
    "water": (22, 76, 120),
    "water_light": (34, 100, 150),
    "shallow": (44, 128, 160),
    "sand": (214, 196, 140),
    "grass": (62, 128, 68),
    "text": (236, 244, 250),
    "muted": (150, 170, 184),
    "panel": (16, 34, 52),
    "panel_hi": (30, 62, 92),
    "hp": (92, 200, 110),
    "hp_bad": (226, 84, 76),
    "warn": (255, 200, 60),
    "enemy_hull": (150, 70, 66),
    "enemy_dark": (100, 44, 44),
}


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def angle_diff(a: float, b: float) -> float:
    """Diferença angular assinada b - a, em (-pi, pi]."""
    return (b - a + math.pi) % (2 * math.pi) - math.pi


def turn_toward(cur: float, target: float, max_step: float) -> float:
    return cur + clamp(angle_diff(cur, target), -max_step, max_step)


# ---------------------------------------------------------------------------
# Salvamento: recorde, moedas e melhorias permanentes
# ---------------------------------------------------------------------------
META = [
    ("hull", "Casco reforçado", "+10% de casco por nível"),
    ("gun", "Artilharia", "-8% de recarga por nível"),
    ("engine", "Motores", "+8% de velocidade por nível"),
    ("ammo", "Munição", "+8% de dano por nível"),
]
META_MAX = 5
DIFFS = [("Fácil", 0.8, 0.7), ("Normal", 1.0, 1.0), ("Difícil", 1.25, 1.3)]  # nome, vida inimiga, dano recebido


def meta_cost(level: int) -> int:
    return 60 * (level + 1)


def _read_save() -> dict:
    data = {"score": 0, "wave": 0, "coins": 0, "meta": {k: 0 for k, _, _ in META}, "ach": []}
    try:
        with open(SAVE_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        data["score"] = int(raw.get("score", 0))
        data["wave"] = int(raw.get("wave", 0))
        data["coins"] = int(raw.get("coins", 0))
        for k, _, _ in META:
            data["meta"][k] = clamp(int(raw.get("meta", {}).get(k, 0)), 0, META_MAX)
        valid = {k for k, _, _ in ACHS}
        data["ach"] = [a for a in raw.get("ach", []) if a in valid]
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return data


def _write_save(data: dict) -> bool:
    try:
        with open(SAVE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return True
    except OSError:
        return False


def load_highscore() -> dict:
    d = _read_save()
    return {"score": d["score"], "wave": d["wave"]}


def save_highscore(score: int, wave: int) -> bool:
    """Grava se bateu o recorde. Retorna True se gravou."""
    d = _read_save()
    if score <= d["score"]:
        return False
    d["score"], d["wave"] = score, wave
    return _write_save(d)


def add_coins(n: int):
    if n <= 0:
        return
    d = _read_save()
    d["coins"] += n
    _write_save(d)


def unlock_ach(key: str) -> bool:
    """Registra uma conquista. True se era nova."""
    if key not in {k for k, _, _ in ACHS}:
        return False
    d = _read_save()
    if key in d["ach"]:
        return False
    d["ach"].append(key)
    _write_save(d)
    return True


def buy_meta(key: str) -> bool:
    """Compra um nível da melhoria permanente. False se sem moedas ou no máximo."""
    d = _read_save()
    lvl = d["meta"].get(key)
    if lvl is None or lvl >= META_MAX or d["coins"] < meta_cost(lvl):
        return False
    d["coins"] -= meta_cost(lvl)
    d["meta"][key] = lvl + 1
    return _write_save(d)


# ---------------------------------------------------------------------------
# Navios jogáveis
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ShipSpec:
    name: str
    desc: str
    hp: int
    max_speed: float
    accel: float
    turn: float
    reload: float
    salvo: int
    spread: float
    length: int
    width: int
    turrets: tuple
    hull: tuple
    dark: tuple
    deck: tuple
    torp: float = 6.0
    carrier: bool = False
    sub: bool = False


SHIPS = [
    ShipSpec("Destróier", "Rápido e ágil, casco frágil.",
             hp=110, max_speed=190, accel=140, turn=1.9, reload=0.75, salvo=1, spread=0,
             length=68, width=20, turrets=(0.3, -0.25),
             hull=(96, 130, 158), dark=(56, 82, 104), deck=(140, 168, 190)),
    ShipSpec("Cruzador", "Equilibrado. Salva de 2.",
             hp=130, max_speed=150, accel=95, turn=1.5, reload=1.0, salvo=2, spread=26,
             length=86, width=26, turrets=(0.32, -0.28),
             hull=(110, 122, 134), dark=(70, 80, 92), deck=(150, 158, 166)),
    ShipSpec("Encouraçado", "Lento e blindado. Salva de 3.",
             hp=210, max_speed=105, accel=60, turn=1.0, reload=1.3, salvo=3, spread=38,
             length=108, width=32, turrets=(0.34, 0.14, -0.3),
             hull=(112, 106, 98), dark=(70, 64, 58), deck=(158, 150, 138)),
    ShipSpec("Torpedeira", "Veloz. Torpedo a cada 2,5 s.",
             hp=95, max_speed=215, accel=150, turn=2.2, reload=0.9, salvo=1, spread=0,
             length=58, width=16, turrets=(0.2,),
             hull=(150, 122, 92), dark=(104, 82, 60), deck=(190, 164, 128), torp=2.5),
    ShipSpec("Porta-aviões", "Lança 2 caças aliados.",
             hp=190, max_speed=100, accel=65, turn=1.15, reload=1.4, salvo=1, spread=0,
             length=124, width=36, turrets=(0.36,),
             hull=(96, 110, 100), dark=(58, 70, 62), deck=(150, 160, 150), carrier=True),
    ShipSpec("Submarino", "Mergulha (F): imune a tiros.",
             hp=115, max_speed=125, accel=90, turn=1.6, reload=1.5, salvo=1, spread=0,
             length=72, width=17, turrets=(0.2,),
             hull=(70, 84, 78), dark=(40, 52, 48), deck=(96, 112, 104), torp=2.0, sub=True),
]

MODES = [("waves", "Ondas"), ("convoy", "Comboio"), ("port", "Porto"), ("survival", "Sobrevivência")]
MODE_HELP = {
    "waves": "Ondas infinitas de inimigos com melhorias entre elas.",
    "convoy": "Escolte os cargueiros até o outro lado do mapa.",
    "port": "Destrua todos os depósitos do porto inimigo.",
    "survival": "Sobreviva por 4 minutos contra ataques constantes.",
}

ACHS = [
    ("first", "Primeiro sangue", "Destrua um inimigo"),
    ("sub", "Caçador de submarinos", "Afunde um submarino"),
    ("boss", "Matador de chefes", "Derrote um chefe"),
    ("clean", "Intocável", "Termine uma onda sem sofrer dano"),
    ("ace", "Ás dos céus", "Derrube 10 aviões numa partida"),
    ("minesw", "Limpa-minas", "Destrua 8 minas numa partida"),
    ("w8", "Veterano", "Chegue à onda 8"),
    ("night", "Olhos de coruja", "Derrote 5 inimigos à noite"),
    ("convoy", "Escolta perfeita", "Vença o modo Comboio"),
    ("port", "Destruidor de portos", "Vença o modo Porto"),
    ("survive", "Sobrevivente", "Vença o modo Sobrevivência"),
    ("rich", "Investidor", "Compre 5 melhorias na loja"),
]


# ---------------------------------------------------------------------------
# Melhorias
# ---------------------------------------------------------------------------
UPGRADES = [
    ("reload", "Recarga rápida", "Canhões recarregam 15% mais rápido."),
    ("damage", "Munição pesada", "+25% de dano e área de explosão maior."),
    ("range", "Alcance estendido", "+70 de alcance dos canhões."),
    ("aa", "AA turbinada", "Antiaéreas 25% mais rápidas e fortes."),
    ("hull", "Casco reforçado", "+35 de casco máximo e reparo de 35."),
    ("engine", "Motores potentes", "+15% de velocidade e aceleração."),
    ("repair", "Reparos de emergência", "Recupera 70 de casco."),
    ("salvo", "Canhão extra", "+1 projétil por salva (máx. 5)."),
    ("armor", "Blindagem", "Recebe 12% menos dano."),
    ("torp", "Torpedos melhorados", "Torpedo recarrega 25% mais rápido e causa +30% de dano."),
]


# ---------------------------------------------------------------------------
# Mundo (ilhas)
# ---------------------------------------------------------------------------
class World:
    def __init__(self, rng: random.Random):
        self.circles: List[tuple] = []
        self.island_centers: List[V] = []
        center = V(WORLD_W / 2, WORLD_H / 2)
        tries = 0
        while len(self.island_centers) < 8 and tries < 300:
            tries += 1
            c = V(rng.randint(260, WORLD_W - 260), rng.randint(260, WORLD_H - 260))
            if c.distance_to(center) < 380:
                continue
            if any(c.distance_to(o) < 380 for o in self.island_centers):
                continue
            self.island_centers.append(c)
            for _ in range(rng.randint(4, 6)):
                off = V(rng.uniform(-90, 90), rng.uniform(-70, 70))
                self.circles.append((c + off, rng.uniform(55, 100)))
        self.surface = self._render(rng)

    def is_land(self, p: V, pad: float = 0) -> bool:
        return any(p.distance_to(c) < r + pad for c, r in self.circles)

    def push_out(self, pos: V, radius: float) -> bool:
        """Empurra `pos` para fora da terra. True se houve colisão."""
        hit = False
        for c, r in self.circles:
            d = pos - c
            dist = d.length()
            if dist < r + radius:
                hit = True
                if dist < 1e-3:
                    d, dist = V(1, 0), 1
                pos.update(c + d / dist * (r + radius))
        return hit

    def clear_lane(self) -> int:
        """Faixa horizontal (y) com menos ilhas, para a rota do comboio."""
        best, best_pen = 400, 1e9
        for y in range(160, WORLD_H - 160, 40):
            pen = sum(1 for c, r in self.circles if abs(c.y - y) < r + 70)
            if pen < best_pen:
                best, best_pen = y, pen
        return best

    def points_near(self, center: V, n: int, rng: random.Random, min_sep: float = 46) -> List[V]:
        cand = [(c, r) for c, r in self.circles if c.distance_to(center) < 170] or self.circles
        pts: List[V] = []
        for _ in range(500):
            if len(pts) >= n:
                break
            c, r = rng.choice(cand)
            a = rng.uniform(0, math.tau)
            p = c + V(math.cos(a), math.sin(a)) * rng.uniform(0, r * 0.55)
            if all(p.distance_to(q) > min_sep for q in pts):
                pts.append(p)
        return pts

    def random_land_point(self, rng: random.Random) -> V:
        c, r = rng.choice(self.circles)
        a = rng.uniform(0, math.tau)
        return c + V(math.cos(a), math.sin(a)) * rng.uniform(0, r * 0.5)

    def _render(self, rng: random.Random) -> pygame.Surface:
        surf = pygame.Surface((WORLD_W, WORLD_H), pygame.SRCALPHA)
        for c, r in self.circles:
            pygame.draw.circle(surf, (*COL["shallow"], 110), c, r + 36)
        for c, r in self.circles:
            pygame.draw.circle(surf, (235, 248, 255, 90), c, r + 17)
        for c, r in self.circles:
            pygame.draw.circle(surf, COL["sand"], c, r + 8)
        for c, r in self.circles:
            pygame.draw.circle(surf, COL["grass"], c, r - 8)
        for c, r in self.circles:
            for _ in range(7):  # moitas de vegetação
                a = rng.uniform(0, math.tau)
                p = c + V(math.cos(a), math.sin(a)) * rng.uniform(0, r * 0.65)
                pygame.draw.circle(surf, (48, 106, 56), p, rng.randint(8, 20))
            for _ in range(3):  # palmeiras
                a = rng.uniform(0, math.tau)
                p = c + V(math.cos(a), math.sin(a)) * rng.uniform(r * 0.3, r * 0.7)
                for k in range(7):
                    ang = k * math.tau / 7 + rng.uniform(-0.2, 0.2)
                    pygame.draw.line(surf, (34, 92, 44), p, p + V(math.cos(ang), math.sin(ang)) * 13, 3)
                pygame.draw.circle(surf, (110, 76, 40), p, 3)
            for _ in range(4):  # rochas na praia
                a = rng.uniform(0, math.tau)
                p = c + V(math.cos(a), math.sin(a)) * (r + 2)
                pygame.draw.circle(surf, (110, 110, 112), p, rng.randint(3, 6))
        return surf


def make_vignette() -> pygame.Surface:
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    for i in range(40):
        a = int(70 * (1 - i / 40) ** 2)
        pygame.draw.rect(s, (0, 8, 20, a), s.get_rect().inflate(-i * 6, -i * 6), 6)
    return s


def draw_water(screen: pygame.Surface, cam: V, t: float):
    screen.fill(COL["water"])
    gx0 = int(cam.x // 64) * 64
    gy0 = int(cam.y // 44) * 44
    for gx in range(gx0, int(cam.x) + W + 64, 64):
        for gy in range(gy0, int(cam.y) + H + 44, 44):
            ox = math.sin(t * 0.9 + gy * 0.05 + gx * 0.02) * 6
            row = (gy // 44) % 2
            x = gx + (32 if row else 0) + ox - cam.x
            y = gy - cam.y
            pygame.draw.line(screen, COL["water_light"], (x, y), (x + 14, y), 2)


# ---------------------------------------------------------------------------
# Efeitos visuais
# ---------------------------------------------------------------------------
_pop_font: Optional[pygame.font.Font] = None


@dataclass
class Fx:
    kind: str  # boom | splash | smoke | wake | flash | text
    pos: V
    life: float
    size: float = 30
    t: float = 0.0
    label: str = ""

    def update(self, dt: float) -> bool:
        self.t += dt
        if self.kind == "smoke":
            self.pos.y -= 18 * dt
        elif self.kind == "text":
            self.pos.y -= 32 * dt
        return self.t >= self.life

    def draw(self, surf: pygame.Surface, cam: V):
        global _pop_font
        k = self.t / self.life
        p = self.pos - cam
        if not (-100 < p.x < W + 100 and -100 < p.y < H + 100):
            return
        if self.kind == "boom":
            r = self.size * (0.35 + 0.9 * k)
            s = pygame.Surface((int(r * 2) + 2, int(r * 2) + 2), pygame.SRCALPHA)
            a = int(255 * (1 - k))
            pygame.draw.circle(s, (255, 140, 40, a), (r + 1, r + 1), r)
            pygame.draw.circle(s, (255, 226, 120, a), (r + 1, r + 1), r * 0.55)
            surf.blit(s, (p.x - r - 1, p.y - r - 1))
        elif self.kind == "splash":
            r = self.size * (0.3 + k)
            s = pygame.Surface((int(r * 2) + 4, int(r * 2) + 4), pygame.SRCALPHA)
            pygame.draw.circle(s, (230, 245, 255, int(200 * (1 - k))), (r + 2, r + 2), r, 3)
            pygame.draw.circle(s, (230, 245, 255, int(90 * (1 - k))), (r + 2, r + 2), r * 0.55, 2)
            surf.blit(s, (p.x - r - 2, p.y - r - 2))
        elif self.kind == "smoke":
            r = self.size * (0.5 + k)
            s = pygame.Surface((int(r * 2) + 2, int(r * 2) + 2), pygame.SRCALPHA)
            pygame.draw.circle(s, (60, 60, 64, int(150 * (1 - k))), (r + 1, r + 1), r)
            surf.blit(s, (p.x - r - 1, p.y - r - 1))
        elif self.kind == "wake":
            r = self.size * (0.6 + k)
            s = pygame.Surface((int(r * 2) + 2, int(r * 2) + 2), pygame.SRCALPHA)
            pygame.draw.circle(s, (220, 240, 255, int(90 * (1 - k))), (r + 1, r + 1), r)
            surf.blit(s, (p.x - r - 1, p.y - r - 1))
        elif self.kind == "flash":
            pygame.draw.circle(surf, (255, 236, 160), p, max(1, self.size * (1 - k)))
        elif self.kind == "text":
            if _pop_font is None:
                _pop_font = pygame.font.SysFont("Segoe UI", 18, bold=True)
            img = _pop_font.render(self.label, True, COL["warn"])
            img.set_alpha(int(255 * (1 - k * k)))
            surf.blit(img, img.get_rect(center=p))


# ---------------------------------------------------------------------------
# Projéteis e itens
# ---------------------------------------------------------------------------
class Bullet:
    def __init__(self, pos, vel, dmg, friendly, life=1.2, radius=3):
        self.pos = V(pos)
        self.vel = V(vel)
        self.dmg = dmg
        self.friendly = friendly
        self.life = life
        self.radius = radius

    def update(self, dt) -> bool:
        self.pos += self.vel * dt
        self.life -= dt
        return self.life <= 0


class Torpedo(Bullet):
    """Viaja pela água em linha reta e some ao tocar a terra."""
    ground = True

    def __init__(self, pos, vel, dmg, friendly):
        super().__init__(pos, vel, dmg, friendly, life=3.4, radius=6)


class Shell:
    """Artilharia: voa em arco até o ponto mirado."""

    def __init__(self, start: V, target: V, dmg: float, blast: float, speed=430):
        self.start = V(start)
        self.target = V(target)
        self.dmg = dmg
        self.blast = blast
        self.dur = max(0.35, self.start.distance_to(self.target) / speed)
        self.t = 0.0

    def update(self, dt) -> bool:
        self.t += dt
        return self.t >= self.dur

    @property
    def pos(self) -> V:
        return self.start.lerp(self.target, min(1, self.t / self.dur))

    @property
    def height(self) -> float:
        return math.sin(math.pi * min(1, self.t / self.dur))


class Bomb:
    def __init__(self, pos):
        self.pos = V(pos)
        self.t = 0.0
        self.dur = 0.8

    def update(self, dt) -> bool:
        self.t += dt
        return self.t >= self.dur


class Crate:
    """Caixa de reparo que flutua no mar."""

    def __init__(self, pos):
        self.pos = V(pos)
        self.life = 18.0
        self.t = 0.0

    def update(self, dt) -> bool:
        self.t += dt
        self.life -= dt
        return self.life <= 0


# ---------------------------------------------------------------------------
# Desenho de formas
# ---------------------------------------------------------------------------
def rot_pts(pts, angle, origin: V):
    return [origin + V(x, y).rotate_rad(angle) for x, y in pts]


def draw_ship(surf, pos: V, angle, length, width, hull, dark, deck, speed=0.0):
    L, Wd = length / 2, width / 2
    fwd = V(math.cos(angle), math.sin(angle))
    if abs(speed) > 30:  # espuma na proa
        sgn = 1 if speed > 0 else -1
        bow = pos + fwd * L * sgn
        for s in (-1, 1):
            n = V(-fwd.y, fwd.x) * s
            pygame.draw.line(surf, (225, 240, 250), bow, bow - fwd * 16 * sgn + n * 9, 2)
    pts = [(L, 0), (L * 0.5, Wd), (-L, Wd * 0.9), (-L, -Wd * 0.9), (L * 0.5, -Wd)]
    pygame.draw.polygon(surf, dark, rot_pts(pts, angle, pos))
    inner = [(x * 0.88, y * 0.72) for x, y in pts]
    pygame.draw.polygon(surf, hull, rot_pts(inner, angle, pos))
    for i in range(-3, 3):  # tábuas do convés
        x = i * L / 3.2
        pygame.draw.line(surf, deck, pos + V(x, -Wd * 0.55).rotate_rad(angle),
                         pos + V(x, Wd * 0.55).rotate_rad(angle), 1)
    bridge = rot_pts([(-L * 0.22, -Wd * 0.42), (L * 0.06, -Wd * 0.42),
                      (L * 0.06, Wd * 0.42), (-L * 0.22, Wd * 0.42)], angle, pos)
    pygame.draw.polygon(surf, deck, bridge)
    pygame.draw.polygon(surf, dark, bridge, 1)
    pygame.draw.circle(surf, dark, pos + fwd * (-L * 0.08), max(3, Wd * 0.28))  # chaminé


def draw_turret(surf, pos: V, aim_angle, barrels=2, length=22, color=(40, 46, 54)):
    pygame.draw.circle(surf, color, pos, 8)
    pygame.draw.circle(surf, (90, 98, 108), pos, 5)
    d = V(math.cos(aim_angle), math.sin(aim_angle))
    n = V(-d.y, d.x)
    for i in range(barrels):
        off = (i - (barrels - 1) / 2) * 4
        pygame.draw.line(surf, color, pos + n * off, pos + n * off + d * length, 3)


def draw_plane(surf, pos: V, angle, scale=1.0, color=(190, 60, 56), bomber=False):
    s = scale
    if bomber:
        body = [(26, 0), (-22, 6), (-26, 0), (-22, -6)]
        wings = [(4, 0), (-8, 34), (-14, 34), (-8, 0), (-14, -34), (-8, -34)]
        tail = [(-20, 0), (-28, 12), (-30, 12), (-26, 0), (-30, -12), (-28, -12)]
    else:
        body = [(22, 0), (-16, 4), (-20, 0), (-16, -4)]
        wings = [(2, 0), (-8, 24), (-12, 24), (-8, 0), (-12, -24), (-8, -24)]
        tail = [(-14, 0), (-20, 8), (-22, 8), (-19, 0), (-22, -8), (-20, -8)]
    for shape, c in ((wings, color), (tail, color), (body, (214, 216, 220))):
        pygame.draw.polygon(surf, c, rot_pts([(x * s, y * s) for x, y in shape], angle, pos))
    if len(color) == 3:  # não é sombra: cabine e hélice
        pygame.draw.circle(surf, (70, 90, 110), pos + V(10 * s, 0).rotate_rad(angle), 3)
        pygame.draw.line(surf, (230, 230, 230), pos + V(24 * s, -6).rotate_rad(angle),
                         pos + V(24 * s, 6).rotate_rad(angle), 2)


# ---------------------------------------------------------------------------
# Jogador
# ---------------------------------------------------------------------------
@dataclass
class Input:
    throttle: float = 0.0
    turn: float = 0.0
    aim: V = field(default_factory=lambda: V(0, 0))
    main: bool = False
    aa: bool = False
    special: bool = False
    dive: bool = False


class Player:
    RADIUS = 20

    def __init__(self, pos: V, spec: ShipSpec, meta: Optional[dict] = None):
        meta = meta or {}
        self.spec = spec
        self.pos = V(pos)
        self.heading = -math.pi / 2
        self.speed = 0.0
        self.max_hp = float(spec.hp) * (1 + 0.10 * meta.get("hull", 0))
        self.hp = self.max_hp
        self.max_speed = spec.max_speed * (1 + 0.08 * meta.get("engine", 0))
        self.accel = spec.accel * (1 + 0.08 * meta.get("engine", 0))
        self.reload = spec.reload * (0.92 ** meta.get("gun", 0))
        self.salvo = spec.salvo
        self.torp_max = float(spec.torp)
        self.wing_t = 1.0
        self.submerged = False
        self.battery_max = 8.0
        self.battery = self.battery_max
        self.dive_lock = False
        self.torp_dmg = 110.0
        self.torp_cd = 0.0
        self.dmg = 1.0 + 0.08 * meta.get("ammo", 0)
        self.blast = 64.0
        self.range = 560.0
        self.aa_delay = 0.07
        self.aa_dmg = 7.0
        self.armor = 1.0
        self.main_cd = 0.0
        self.aa_cd = 0.0
        self.aim_angle = self.heading
        self.wake_t = 0.0
        self.hurt_t = 0.0
        self.aa_toggle = 0

    def apply_upgrade(self, key: str):
        if key == "reload":
            self.reload *= 0.85
        elif key == "damage":
            self.dmg *= 1.25
            self.blast += 8
        elif key == "range":
            self.range += 70
        elif key == "aa":
            self.aa_delay *= 0.8
            self.aa_dmg *= 1.25
        elif key == "hull":
            self.max_hp += 35
            self.hp = min(self.max_hp, self.hp + 35)
        elif key == "engine":
            self.max_speed *= 1.15
            self.accel *= 1.15
        elif key == "repair":
            self.hp = min(self.max_hp, self.hp + 70)
        elif key == "salvo":
            self.salvo = min(5, self.salvo + 1)
        elif key == "armor":
            self.armor = max(0.5, self.armor * 0.88)
        elif key == "torp":
            self.torp_max *= 0.75
            self.torp_dmg *= 1.3

    def update(self, g: "Game", dt: float, inp: Input):
        fwd = V(math.cos(self.heading), math.sin(self.heading))
        if inp.throttle > 0:
            self.speed += self.accel * dt
        elif inp.throttle < 0:
            self.speed -= self.accel * dt
        elif abs(self.speed) > 2:
            self.speed -= math.copysign(45 * dt, self.speed)
        else:
            self.speed = 0
        cap = self.max_speed * (0.9 if g.weather == "storm" else 1.0)
        self.speed = clamp(self.speed, -cap * 0.4, cap)
        steer = clamp(abs(self.speed) / 60, 0.3, 1) * (1 if self.speed >= 0 else -1)
        self.heading += inp.turn * self.spec.turn * steer * dt
        self.pos += fwd * self.speed * dt
        self.pos.x = clamp(self.pos.x, 30, WORLD_W - 30)
        self.pos.y = clamp(self.pos.y, 30, WORLD_H - 30)
        if g.world.push_out(self.pos, self.RADIUS):
            self.speed *= 0.6

        to_aim = inp.aim - self.pos
        if to_aim.length_squared() > 1:
            self.aim_angle = math.atan2(to_aim.y, to_aim.x)

        if self.spec.sub:
            if inp.dive and self.battery > 0 and not self.dive_lock:
                if not self.submerged:
                    g.fx.append(Fx("splash", self.pos, 0.6, 26))
                    g.sfx("splash", self.pos, 0.6)
                self.submerged = True
                self.battery = max(0.0, self.battery - dt)
                if self.battery <= 0:
                    self.dive_lock = True  # bateria zerada: precisa recarregar na superfície
            else:
                if self.submerged:
                    g.fx.append(Fx("splash", self.pos, 0.6, 26))
                self.submerged = False
                self.battery = min(self.battery_max, self.battery + dt * 1.2)
                if self.dive_lock and self.battery >= 2.5:
                    self.dive_lock = False
            if self.submerged:
                self.speed = clamp(self.speed, -self.max_speed * 0.3, self.max_speed * 0.75)
        can_shoot = not self.submerged

        self.main_cd -= dt
        self.aa_cd -= dt
        self.torp_cd -= dt
        self.hurt_t = max(0, self.hurt_t - dt)
        d = V(math.cos(self.aim_angle), math.sin(self.aim_angle))
        n = V(-d.y, d.x)

        if inp.special and self.torp_cd <= 0:
            self.torp_cd = self.torp_max
            g.bullets.append(Torpedo(self.pos + d * 30, d * 300, self.torp_dmg, True))
            g.fx.append(Fx("splash", self.pos + d * 30, 0.5, 14))
            sounds.play("splash", 0.7)

        if inp.main and self.main_cd <= 0 and can_shoot:
            self.main_cd = self.reload
            dist = clamp(to_aim.length(), 90, self.range)
            j = 6 * (3 if g.weather == "storm" else 1)  # mar agitado espalha os tiros
            for i in range(self.salvo):
                off = (i - (self.salvo - 1) / 2) * self.spec.spread
                tgt = self.pos + d * dist + n * off + V(g.rng.uniform(-j, j), g.rng.uniform(-j, j))
                g.shells.append(Shell(self.pos + d * 26, tgt, 48 * self.dmg, self.blast))
            g.fx.append(Fx("flash", self.pos + d * 32, 0.12, 16))
            g.fx.append(Fx("smoke", self.pos + d * 32, 0.7, 12))
            g.shake = max(g.shake, 3 + self.salvo)
            sounds.play("cannon", 0.75)

        if inp.aa and self.aa_cd <= 0 and can_shoot:
            self.aa_cd = self.aa_delay
            a = self.aim_angle + g.rng.uniform(-0.05, 0.05)
            v = V(math.cos(a), math.sin(a))
            g.bullets.append(Bullet(self.pos + v * 20, v * 760 + fwd * self.speed * 0.3,
                                    self.aa_dmg, True, life=0.75, radius=3))
            self.aa_toggle ^= 1
            if self.aa_toggle:
                sounds.play("aa", 0.3)

        self.wake_t -= dt
        if abs(self.speed) > 25 and self.wake_t <= 0:
            self.wake_t = 0.07
            g.fx.append(Fx("wake", self.pos - fwd * self.spec.length * 0.32, 0.9, 7))

        if self.spec.carrier:  # repõe os caças aliados
            g.allies = [w for w in g.allies if w.hp > 0]
            if len(g.allies) < 2:
                self.wing_t -= dt
                if self.wing_t <= 0:
                    g.allies.append(Wingman(self.pos + fwd * 30))
                    self.wing_t = 8.0
                    sounds.play("select", 0.5)

    def hurt(self, dmg: float, g: "Game", at: V):
        self.hp -= dmg * self.armor * g.diff[2]
        g.wave_hit = True
        self.hurt_t = 0.25
        g.shake = max(g.shake, 7)
        g.fx.append(Fx("boom", at, 0.35, 16))
        sounds.play("hit", 0.7)

    def draw(self, surf, cam):
        p = self.pos - cam
        sp = self.spec
        if self.submerged:  # quase invisível: só a silhueta e o periscópio
            draw_ship(surf, p, self.heading, sp.length, sp.width, (34, 92, 128), (28, 78, 112), (36, 96, 132))
            fwd = V(math.cos(self.heading), math.sin(self.heading))
            pygame.draw.circle(surf, (210, 235, 248), p + fwd * 10, 3)
            pygame.draw.circle(surf, (210, 235, 248), p + fwd * 10, 8, 1)
            return
        draw_ship(surf, p, self.heading, sp.length, sp.width, sp.hull, sp.dark, sp.deck, self.speed)
        fwd = V(math.cos(self.heading), math.sin(self.heading))
        for frac in sp.turrets:
            draw_turret(surf, p + fwd * sp.length * frac, self.aim_angle, 2 if sp.salvo > 1 else 1,
                        22 + sp.width * 0.15)
        if sp.carrier:
            a = V(math.cos(self.heading), math.sin(self.heading))
            n = V(-a.y, a.x)
            pygame.draw.line(surf, (235, 235, 210), p - a * sp.length * 0.4 + n * 5, p + a * sp.length * 0.1 + n * 5, 2)
            pygame.draw.line(surf, (235, 235, 210), p - a * sp.length * 0.4 - n * 5, p + a * sp.length * 0.1 - n * 5, 2)
        if self.hurt_t > 0:
            pygame.draw.circle(surf, (255, 90, 80), p, sp.length * 0.4, 2)


# ---------------------------------------------------------------------------
# Inimigos
# ---------------------------------------------------------------------------
class Enemy:
    layer = "sea"
    radius = 16
    max_hp = 50
    score = 100
    ephemeral = False  # não conta para encerrar a onda (ex.: minas)

    def __init__(self, pos: V):
        self.pos = V(pos)
        self.hp = float(self.max_hp)
        self.heading = 0.0

    def scale_hp(self, k: float):
        self.max_hp = self.max_hp * k
        self.hp = self.max_hp

    def update(self, g: "Game", dt: float):  # pragma: no cover
        raise NotImplementedError

    def draw(self, surf, cam):  # pragma: no cover
        raise NotImplementedError

    def health_bar(self, surf, cam, y_off=26, w=34):
        if self.hp >= self.max_hp:
            return
        p = self.pos - cam
        pygame.draw.rect(surf, (30, 30, 30), (p.x - w / 2, p.y - y_off, w, 4))
        pygame.draw.rect(surf, COL["hp_bad"], (p.x - w / 2, p.y - y_off, w * max(0, self.hp) / self.max_hp, 4))


class Gunboat(Enemy):
    layer = "sea"
    radius = 18
    max_hp = 60
    score = 120
    SPEED = 75
    FIRE_CD = 2.2
    RANGE = 480
    SHOTS = 1
    BULLET_DMG = 9
    LENGTH, WIDTH = 56, 20

    def __init__(self, pos):
        super().__init__(pos)
        self.cd = random.uniform(0.5, 2.0)
        self.orbit = random.choice((-1, 1))

    def update(self, g, dt):
        tgt = g.nearest_target(self.pos)
        to = tgt.pos - self.pos
        d = to.length()
        base = math.atan2(to.y, to.x)
        if d > 380:
            want = base
        elif d < 240:
            want = base + math.pi
        else:
            want = base + self.orbit * math.pi / 2
        self.heading = turn_toward(self.heading, want, 1.4 * dt)
        self.pos += V(math.cos(self.heading), math.sin(self.heading)) * self.SPEED * dt
        g.world.push_out(self.pos, self.radius)
        self.cd -= dt
        if d < self.RANGE and self.cd <= 0:
            self.cd = self.FIRE_CD
            for i in range(self.SHOTS):
                a = base + (i - (self.SHOTS - 1) / 2) * 0.16 + random.uniform(-0.05, 0.05)
                vel = V(math.cos(a), math.sin(a)) * 250
                g.bullets.append(Bullet(self.pos + vel.normalize() * 22, vel, self.BULLET_DMG, False,
                                        life=2.0, radius=4))
            g.fx.append(Fx("flash", self.pos + V(math.cos(base), math.sin(base)) * 24, 0.1, 10))
            g.sfx("cannon", self.pos, 0.4)

    def draw(self, surf, cam):
        p = self.pos - cam
        draw_ship(surf, p, self.heading, self.LENGTH, self.WIDTH, COL["enemy_hull"], COL["enemy_dark"],
                  (176, 110, 104), self.SPEED)
        draw_turret(surf, p, self.heading, 1, 16, (60, 30, 30))
        self.health_bar(surf, cam)


class Boss(Gunboat):
    """Encouraçado inimigo: aparece a cada 5 ondas."""
    radius = 32
    max_hp = 480
    score = 1200
    SPEED = 55
    FIRE_CD = 2.0
    RANGE = 620
    SHOTS = 3
    BULLET_DMG = 11
    LENGTH, WIDTH = 118, 36

    def draw(self, surf, cam):
        p = self.pos - cam
        draw_ship(surf, p, self.heading, self.LENGTH, self.WIDTH, (128, 58, 58), (84, 36, 36),
                  (176, 110, 104), self.SPEED)
        fwd = V(math.cos(self.heading), math.sin(self.heading))
        for frac in (0.32, 0.12, -0.3):
            draw_turret(surf, p + fwd * self.LENGTH * frac, self.heading, 2, 26, (60, 30, 30))
        self.health_bar(surf, cam, 44, 70)


class Submarine(Enemy):
    """Mergulha (imune a canhões e antiaéreas), emerge para lançar torpedos."""
    layer = "sea"
    radius = 16
    max_hp = 70
    score = 180

    def __init__(self, pos):
        super().__init__(pos)
        self.submerged = True
        self.timer = random.uniform(2.0, 5.0)
        self.fired = False
        self.orbit = random.choice((-1, 1))

    def update(self, g, dt):
        tgt = g.nearest_target(self.pos)
        to = tgt.pos - self.pos
        d = to.length()
        base = math.atan2(to.y, to.x)
        self.timer -= dt
        if self.submerged:
            want = base if d > 320 else base + self.orbit * math.pi / 2
            speed = 80
            if self.timer <= 0:
                self.submerged, self.timer, self.fired = False, 4.0, False
                g.fx.append(Fx("splash", self.pos, 0.6, 26))
                g.sfx("splash", self.pos, 0.6)
        else:
            want = base + self.orbit * math.pi / 2
            speed = 35
            if not self.fired and self.timer < 3.2:
                self.fired = True
                vel = V(math.cos(base), math.sin(base)) * 190
                g.bullets.append(Torpedo(self.pos + vel.normalize() * 20, vel, 18, False))
                g.sfx("splash", self.pos, 0.6)
            if self.timer <= 0:
                self.submerged, self.timer = True, 5.0
        self.heading = turn_toward(self.heading, want, 1.2 * dt)
        self.pos += V(math.cos(self.heading), math.sin(self.heading)) * speed * dt
        g.world.push_out(self.pos, self.radius)

    def draw(self, surf, cam):
        p = self.pos - cam
        fwd = V(math.cos(self.heading), math.sin(self.heading))
        if self.submerged:
            draw_ship(surf, p, self.heading, 54, 14, (28, 84, 120), (24, 72, 106), (30, 86, 122))
            pygame.draw.circle(surf, (200, 230, 245), p + fwd * 10, 2)  # periscópio
        else:
            draw_ship(surf, p, self.heading, 54, 15, (60, 84, 70), (36, 56, 46), (80, 104, 90), 30)
            pygame.draw.circle(surf, (36, 56, 46), p, 7)
            self.health_bar(surf, cam, 22)


class Mine(Enemy):
    """Mina flutuante: explode ao contato, morre com um tiro ou explosão."""
    layer = "sea"
    radius = 12
    max_hp = 15
    score = 40
    ephemeral = True

    def __init__(self, pos):
        super().__init__(pos)
        self.t = random.uniform(0, 6)

    def update(self, g, dt):
        self.t += dt
        if self.hp > 0:
            if self.pos.distance_to(g.player.pos) < 30:
                self.score = 0
                g.player.hurt(30, g, self.pos)
                self.hp = 0
            else:
                for c in g.convoy:
                    if c.hp > 0 and self.pos.distance_to(c.pos) < c.radius + 10:
                        self.score = 0
                        c.hurt(30, g, self.pos)
                        self.hp = 0
                        break

    def draw(self, surf, cam):
        p = self.pos - cam + V(0, math.sin(self.t * 2) * 2)
        for k in range(8):
            a = k * math.tau / 8
            pygame.draw.line(surf, (40, 40, 46), p, p + V(math.cos(a), math.sin(a)) * 14, 3)
        pygame.draw.circle(surf, (58, 58, 66), p, 10)
        blink = int(self.t * 2) % 2 == 0
        pygame.draw.circle(surf, (230, 70, 60) if blink else (110, 40, 40), p, 3)


class Turret(Enemy):
    layer = "land"
    radius = 18
    max_hp = 90
    score = 150

    def __init__(self, pos):
        super().__init__(pos)
        self.cd = random.uniform(1.0, 3.0)
        self.aim = 0.0
        self.burst = 0
        self.burst_t = 0.0

    def update(self, g, dt):
        tgt = g.nearest_target(self.pos)
        to = tgt.pos - self.pos
        d = to.length()
        self.aim = math.atan2(to.y, to.x)
        self.cd -= dt
        if d < 640 and self.cd <= 0 and self.burst == 0:
            self.burst = 2
            self.cd = 2.6
        if self.burst > 0:
            self.burst_t -= dt
            if self.burst_t <= 0:
                self.burst -= 1
                self.burst_t = 0.25
                pl = tgt
                lead = pl.pos + V(math.cos(pl.heading), math.sin(pl.heading)) * pl.speed * (d / 320)
                dirv = lead - self.pos
                a = math.atan2(dirv.y, dirv.x) + random.uniform(-0.06, 0.06)
                vel = V(math.cos(a), math.sin(a)) * 320
                g.bullets.append(Bullet(self.pos + vel.normalize() * 22, vel, 10, False, life=2.2, radius=4))
                g.fx.append(Fx("flash", self.pos + vel.normalize() * 24, 0.1, 10))
                g.sfx("cannon", self.pos, 0.45)

    def draw(self, surf, cam):
        p = self.pos - cam
        pygame.draw.circle(surf, (78, 74, 66), p, 22)
        pygame.draw.circle(surf, (110, 106, 96), p, 19)
        pygame.draw.circle(surf, (92, 88, 78), p, 15)
        draw_turret(surf, p, self.aim, 2, 26, (52, 48, 44))
        self.health_bar(surf, cam, 32)


class Fighter(Enemy):
    layer = "air"
    radius = 16
    max_hp = 36
    score = 130
    SPEED = 290

    def __init__(self, pos):
        super().__init__(pos)
        self.state = "attack"
        self.timer = 0.0
        self.shots = 0
        self.shot_t = 0.0
        self.cd = random.uniform(0.5, 2.0)

    def update(self, g, dt):
        tgt = g.nearest_target(self.pos)
        to = tgt.pos - self.pos
        d = to.length()
        base = math.atan2(to.y, to.x)
        self.cd -= dt
        if self.state == "attack":
            self.heading = turn_toward(self.heading, base, 2.3 * dt)
            aligned = abs(angle_diff(self.heading, base)) < 0.14
            if aligned and d < 460 and self.cd <= 0 and self.shots == 0:
                self.shots = 4
            if self.shots > 0:
                self.shot_t -= dt
                if self.shot_t <= 0:
                    self.shots -= 1
                    self.shot_t = 0.08
                    v = V(math.cos(self.heading), math.sin(self.heading))
                    g.bullets.append(Bullet(self.pos + v * 22, v * 560, 5, False, life=1.0, radius=3))
                    if self.shots == 0:
                        self.cd = 2.6
            if d < 130:
                self.state = "egress"
                self.timer = 1.4
                self.shots = 0
        else:
            self.timer -= dt
            if self.timer <= 0:
                self.state = "attack"
        self.pos += V(math.cos(self.heading), math.sin(self.heading)) * self.SPEED * dt
        _keep_air_in_bounds(self, dt)

    def draw(self, surf, cam):
        draw_plane(surf, self.pos - cam, self.heading, 1.0, (198, 66, 60))
        self.health_bar(surf, cam, 30)


class Bomber(Enemy):
    layer = "air"
    radius = 22
    max_hp = 80
    score = 200
    SPEED = 165

    def __init__(self, pos):
        super().__init__(pos)
        self.bomb_cd = 0.0

    def update(self, g, dt):
        tgt = g.nearest_target(self.pos)
        to = tgt.pos - self.pos
        d = to.length()
        base = math.atan2(to.y, to.x)
        self.heading = turn_toward(self.heading, base, 0.9 * dt)
        self.pos += V(math.cos(self.heading), math.sin(self.heading)) * self.SPEED * dt
        self.bomb_cd -= dt
        if d < 55 and self.bomb_cd <= 0:
            self.bomb_cd = 0.4
            g.bombs.append(Bomb(self.pos))
        _keep_air_in_bounds(self, dt)

    def draw(self, surf, cam):
        draw_plane(surf, self.pos - cam, self.heading, 1.0, (120, 128, 90), bomber=True)
        self.health_bar(surf, cam, 40)


class Depot(Enemy):
    """Depósito do porto inimigo (objetivo do modo Porto). Não ataca."""
    layer = "land"
    radius = 20
    max_hp = 160
    score = 250

    def update(self, g, dt):
        pass

    def draw(self, surf, cam):
        p = self.pos - cam
        pygame.draw.rect(surf, (96, 88, 76), (p.x - 20, p.y - 15, 40, 30), border_radius=3)
        pygame.draw.rect(surf, (150, 138, 118), (p.x - 17, p.y - 12, 34, 24), border_radius=2)
        pygame.draw.rect(surf, (176, 70, 60), (p.x - 17, p.y - 12, 34, 7))
        pygame.draw.circle(surf, (120, 124, 130), p + V(12, 4), 6)
        self.health_bar(surf, cam, 26, 40)


class Cargo:
    """Cargueiro aliado do modo Comboio."""
    radius = 22
    LENGTH, WIDTH = 74, 24

    def __init__(self, pos: V, speed: float = 32):
        self.pos = V(pos)
        self.max_hp = 130.0
        self.hp = self.max_hp
        self.speed = speed
        self.heading = 0.0

    def update(self, g, dt):
        if self.hp <= 0:
            return
        self.pos.x += self.speed * dt
        g.world.push_out(self.pos, self.radius)

    def hurt(self, dmg: float, g, at: V):
        self.hp -= dmg * g.diff[2]
        g.fx.append(Fx("boom", at, 0.35, 16))
        if self.hp <= 0:
            g.fx.append(Fx("boom", self.pos, 0.8, 50))
            g.fx.append(Fx("smoke", self.pos, 1.6, 28))
            g.sfx("boom", self.pos, 0.9)

    def draw(self, surf, cam):
        if self.hp <= 0:
            return
        p = self.pos - cam
        draw_ship(surf, p, self.heading, self.LENGTH, self.WIDTH, (176, 170, 130), (120, 116, 86),
                  (206, 200, 164), self.speed)
        for k in (-14, 4, 20):
            pygame.draw.rect(surf, (140, 90, 60), (p.x + k - 6, p.y - 6, 12, 12))
        w = 46
        pygame.draw.rect(surf, (30, 30, 30), (p.x - w / 2, p.y - 26, w, 5))
        pygame.draw.rect(surf, COL["hp"], (p.x - w / 2, p.y - 26, w * max(0, self.hp) / self.max_hp, 5))


class Wingman:
    """Caça aliado lançado pelo porta-aviões."""
    radius = 14

    def __init__(self, pos: V):
        self.pos = V(pos)
        self.heading = -math.pi / 2
        self.hp = 30.0
        self.cd = random.uniform(0.2, 1.5)
        self.burst = 0
        self.shot_t = 0.0

    def update(self, g, dt):
        best, bd = None, 900.0
        for e in g.enemies:
            if e.ephemeral or getattr(e, "submerged", False):
                continue
            d = e.pos.distance_to(self.pos) * (0.6 if e.layer == "air" else 1.0)
            if d < bd:
                best, bd = e, d
        if best is None:
            to = g.player.pos - self.pos
            want = math.atan2(to.y, to.x) + (math.pi / 2 if to.length() < 140 else 0)
            speed = 200
        else:
            to = best.pos - self.pos
            want = math.atan2(to.y, to.x)
            speed = 250
        self.heading = turn_toward(self.heading, want, 2.6 * dt)
        self.pos += V(math.cos(self.heading), math.sin(self.heading)) * speed * dt
        self.cd -= dt
        if best is not None and self.cd <= 0 and self.burst == 0 \
                and abs(angle_diff(self.heading, want)) < 0.15 and to.length() < 380:
            self.burst = 5
        if self.burst > 0:
            self.shot_t -= dt
            if self.shot_t <= 0:
                self.burst -= 1
                self.shot_t = 0.07
                v = V(math.cos(self.heading), math.sin(self.heading))
                g.bullets.append(Bullet(self.pos + v * 16, v * 620, 6, True, life=0.7, radius=3))
                if self.burst == 0:
                    self.cd = 1.8
        _keep_air_in_bounds(self, dt)

    def draw(self, surf, cam):
        draw_plane(surf, self.pos - cam, self.heading, 0.8, (80, 140, 220))


def _keep_air_in_bounds(e, dt: float):
    m = 250
    if not (-m < e.pos.x < WORLD_W + m and -m < e.pos.y < WORLD_H + m):
        to = V(WORLD_W / 2, WORLD_H / 2) - e.pos
        e.heading = turn_toward(e.heading, math.atan2(to.y, to.x), 3 * dt)


# ---------------------------------------------------------------------------
# Jogo
# ---------------------------------------------------------------------------
class Game:
    def __init__(self, spec: ShipSpec = SHIPS[1], seed=None, diff: int = 1, mode: str = "waves"):
        self.rng = random.Random(seed)
        self.spec = spec
        self.diff = DIFFS[diff]
        self.mode = mode
        self.vignette = None
        self._light = None
        self.reset(spec, diff, mode)

    def reset(self, spec: Optional[ShipSpec] = None, diff: Optional[int] = None, mode: Optional[str] = None):
        if spec:
            self.spec = spec
        if diff is not None:
            self.diff = DIFFS[diff]
        if mode is not None:
            self.mode = mode
        self.world = World(self.rng)
        self.player = Player(V(WORLD_W / 2, WORLD_H / 2), self.spec, _read_save()["meta"])
        self.banked = False
        self.coins_earned = 0
        self.enemies: List[Enemy] = []
        self.bullets: List[Bullet] = []
        self.shells: List[Shell] = []
        self.bombs: List[Bomb] = []
        self.crates: List[Crate] = []
        self.fx: List[Fx] = []
        self.wave = 0
        self.score = 0
        self.kills = {"sea": 0, "land": 0, "air": 0}
        self.state = "playing"  # playing | upgrade | gameover
        self.banner_t = 0.0
        self.between_t = 1.5
        self.time = 0.0
        self.shake = 0.0
        self.cam = V(0, 0)
        self.choices: List[tuple] = []
        self.new_record = False
        self.picked = False  # melhoria da onda atual já escolhida
        self.over_msg = "NAVIO AFUNDADO"
        self.convoy: List[Cargo] = []
        self.allies: List[Wingman] = []
        self.weather = "clear"
        self.flash = 0.0
        self.toasts: List[list] = []
        self.wave_hit = False
        self.air_kills = 0
        self.mines_killed = 0
        self.night_kills = 0
        self.mode_t = 0.0
        self.group_t = 6.0
        self.up_t = 0.0
        self.aim_world = V(WORLD_W / 2, WORLD_H / 2 - 200)
        self._setup_mode()

    # ----- modos de jogo -----
    def _setup_mode(self):
        rng = self.rng
        if self.mode == "waves":
            return
        self.between_t = 0
        self.weather = rng.choice(["clear", "clear", "storm", "night"])
        if self.mode == "convoy":
            y = self.world.clear_lane()
            for i in range(3):
                self.convoy.append(Cargo(V(120 - i * 90, y + (i - 1) * 46)))
            self.player.pos = V(260, y + 130)
            for _ in range(4):
                self.enemies.append(Turret(self.world.random_land_point(rng)))
        elif self.mode == "port":
            center = self.world.island_centers[0]
            for p in self.world.points_near(center, 6, rng):
                self.enemies.append(Depot(p))
            for p in self.world.points_near(center, 5, rng, 60):
                self.enemies.append(Turret(p))
            self.player.pos = V(WORLD_W / 2, WORLD_H / 2)
        elif self.mode == "survival":
            for _ in range(4):
                self.enemies.append(Turret(self.world.random_land_point(rng)))
        k = self.diff[1]
        for e in self.enemies:
            e.scale_hp(k)

    def spawn_group(self, level: int):
        """Grupo de ataque para os modos sem ondas."""
        if sum(1 for e in self.enemies if not e.ephemeral and e.layer != "land") > 14:
            return
        new: List[Enemy] = []
        for _ in range(min(1 + level // 2, 4)):
            new.append(Gunboat(self._sea_spawn()))
        for _ in range(min(1 + level // 2, 3)):
            new.append(Fighter(self._air_spawn()))
        if level >= 2:
            new.append(Bomber(self._air_spawn()))
        if level >= 3:
            new.append(Submarine(self._sea_spawn()))
        k = (1 + 0.07 * (level - 1)) * self.diff[1]
        for e in new:
            e.scale_hp(k)
        self.enemies.extend(new)
        sounds.play("wave", 0.6)

    def nearest_target(self, pos: V):
        """Alvo mais próximo entre o jogador e os cargueiros (jogador tem leve prioridade)."""
        best = self.player
        bd = pos.distance_to(self.player.pos) * 0.85
        for c in self.convoy:
            if c.hp > 0:
                d = pos.distance_to(c.pos)
                if d < bd:
                    best, bd = c, d
        return best

    def objective_text(self) -> str:
        if self.mode == "waves":
            return f"Onda {self.wave}"
        if self.mode == "survival":
            left = max(0, 240 - int(self.mode_t))
            return f"Sobreviva  {left // 60}:{left % 60:02d}"
        if self.mode == "convoy":
            alive = [c for c in self.convoy if c.hp > 0]
            front = max((c.pos.x for c in alive), default=0)
            return f"Comboio {len(alive)}/{len(self.convoy)}  •  faltam {max(0, int(WORLD_W - 120 - front))} m"
        depots = sum(1 for e in self.enemies if isinstance(e, Depot))
        return f"Depósitos restantes: {depots}"

    def _mode_update(self, dt: float):
        self.mode_t += dt
        self.wave = 1 + int(self.mode_t // 45)
        self.group_t -= dt
        if self.group_t <= 0:
            self.group_t = {"survival": 18, "convoy": 14, "port": 24}[self.mode]
            self.spawn_group(self.wave)
        self.up_t += dt
        if self.up_t >= 50:
            self.up_t = 0
            self.roll_choices()
            self.state = "upgrade"
            sounds.play("select", 0.7)
            return
        if self.mode == "survival" and self.mode_t >= 240:
            self.win("survive")
        elif self.mode == "convoy":
            if not any(c.hp > 0 for c in self.convoy):
                self.lose("COMBOIO DESTRUÍDO")
            elif any(c.hp > 0 and c.pos.x >= WORLD_W - 120 for c in self.convoy):
                self.win("convoy")
        elif self.mode == "port" and not any(isinstance(e, Depot) for e in self.enemies):
            self.win("port")

    def lose(self, msg: str):
        self.over_msg = msg
        self.state = "gameover"
        self.fx.append(Fx("boom", self.player.pos, 0.9, 70))
        self.shake = 14
        self.new_record = self.score > load_highscore()["score"]
        self.bank()
        sounds.play("boom")
        sounds.play("defeat", 0.8)

    def win(self, ach: str):
        self.state = "victory"
        self.score += 1000
        self.new_record = self.score > load_highscore()["score"]
        self.unlock(ach)
        self.bank()
        sounds.play("start", 0.9)
        sounds.play("upgrade", 0.8)

    # ----- conquistas -----
    def unlock(self, key: str):
        if unlock_ach(key):
            title = next(t for k, t, _ in ACHS if k == key)
            self.toasts.append([f"Conquista: {title}", 4.0])
            sounds.play("upgrade", 0.6)

    def _on_kill(self, e):
        if sum(self.kills.values()) == 1:
            self.unlock("first")
        if isinstance(e, Submarine):
            self.unlock("sub")
        if isinstance(e, Boss):
            self.unlock("boss")
        if e.layer == "air":
            self.air_kills += 1
            if self.air_kills >= 10:
                self.unlock("ace")
        if isinstance(e, Mine) and e.score > 0:
            self.mines_killed += 1
            if self.mines_killed >= 8:
                self.unlock("minesw")
        if self.weather == "night":
            self.night_kills += 1
            if self.night_kills >= 5:
                self.unlock("night")

    def bank(self):
        """Converte pontos em moedas (1 a cada 10) uma única vez por partida."""
        if self.banked:
            return
        self.banked = True
        self.coins_earned = self.score // 10
        add_coins(self.coins_earned)
        save_highscore(self.score, self.wave)

    def wave_clear(self) -> bool:
        return all(e.ephemeral for e in self.enemies)

    def sfx(self, name: str, pos: V, vol: float = 1.0):
        """Toca um som com atenuação pela distância ao jogador."""
        d = pos.distance_to(self.player.pos)
        sounds.play(name, vol * clamp(1 - d / 1100, 0.12, 1))

    # ----- ondas -----
    def spawn_wave(self):
        self.wave += 1
        n = self.wave
        self.wave_hit = False
        self.weather = "clear" if n == 1 else self.rng.choices(["clear", "storm", "night"], [5, 2.5, 2.5])[0]
        if n >= 8:
            self.unlock("w8")
        k = (1 + 0.07 * (n - 1)) * self.diff[1]  # inimigos ficam mais resistentes
        new: List[Enemy] = []
        for _ in range(min(2 + n, 8)):
            new.append(Turret(self.world.random_land_point(self.rng)))
        for _ in range(min(1 + (n + 1) // 2, 5)):
            new.append(Gunboat(self._sea_spawn()))
        for _ in range(min(1 + n // 2, 4)):
            new.append(Fighter(self._air_spawn()))
        for _ in range(min(n // 2, 3)):
            new.append(Bomber(self._air_spawn()))
        for _ in range(min((n - 1) // 2, 3)):
            new.append(Submarine(self._sea_spawn()))
        if n >= 2:
            for _ in range(min(1 + n, 8)):
                new.append(Mine(self._sea_spawn()))
        if n % 5 == 0:
            new.append(Boss(self._sea_spawn()))
        for e in new:
            e.scale_hp(k)
        self.enemies.extend(new)
        self.banner_t = 2.5
        sounds.play("wave", 0.8)

    def _sea_spawn(self) -> V:
        for _ in range(200):
            p = V(self.rng.randint(80, WORLD_W - 80), self.rng.randint(80, WORLD_H - 80))
            if p.distance_to(self.player.pos) > 600 and not self.world.is_land(p, 60):
                return p
        return V(100, 100)

    def _air_spawn(self) -> V:
        side = self.rng.choice("NSEW")
        if side == "N":
            return V(self.rng.randint(0, WORLD_W), -150)
        if side == "S":
            return V(self.rng.randint(0, WORLD_W), WORLD_H + 150)
        if side == "W":
            return V(-150, self.rng.randint(0, WORLD_H))
        return V(WORLD_W + 150, self.rng.randint(0, WORLD_H))

    # ----- melhorias -----
    def roll_choices(self):
        self.choices = self.rng.sample(UPGRADES, 3)

    def pick_upgrade(self, i: int):
        if self.state != "upgrade" or not (0 <= i < len(self.choices)):
            return
        self.player.apply_upgrade(self.choices[i][0])
        self.player.hp = min(self.player.max_hp, self.player.hp + 20)
        self.state = "playing"
        self.picked = True
        self.between_t = 1.2
        sounds.play("upgrade", 0.8)

    def upgrade_rects(self):
        cw, ch, gap = 300, 210, 24
        x0 = W // 2 - (3 * cw + 2 * gap) // 2
        return [pygame.Rect(x0 + i * (cw + gap), H // 2 - ch // 2 + 20, cw, ch) for i in range(3)]

    # ----- atualização -----
    def update(self, dt: float, inp: Input):
        self.time += dt
        for t in self.toasts:
            t[1] -= dt
        self.toasts = [t for t in self.toasts if t[1] > 0]
        self.flash = max(0.0, self.flash - dt)
        if self.state == "playing":
            self.aim_world = inp.aim
        if self.weather == "storm" and self.state == "playing" and self.rng.random() < dt * 0.12:
            self.flash = 0.25
            sounds.play("boom", 0.2)
        self.fx = [f for f in self.fx if not f.update(dt)]
        self.banner_t = max(0, self.banner_t - dt)
        self.shake = max(0, self.shake - 22 * dt)
        if self.state != "playing":
            return

        pl = self.player
        pl.update(self, dt, inp)
        for e in self.enemies:
            e.update(self, dt)
        for c in self.convoy:
            c.update(self, dt)
        for w in self.allies:
            w.update(self, dt)
        self._update_projectiles(dt)
        self._resolve_deaths()
        self._damage_smoke(dt)

        if pl.hp <= 0:
            pl.hp = 0
            self.lose("NAVIO AFUNDADO")
            return

        if self.mode != "waves":
            self._mode_update(dt)
            return

        if self.wave_clear():
            self.between_t -= dt
            if self.between_t <= 0:
                self.enemies.clear()  # remove minas restantes
                if self.wave > 0 and not self.picked:
                    if not self.wave_hit:
                        self.unlock("clean")
                    self.roll_choices()
                    self.state = "upgrade"
                    sounds.play("select", 0.7)
                else:
                    self.picked = False
                    self.spawn_wave()
                    self.between_t = 1.5

    def _damage_smoke(self, dt: float):
        """Navios e alvos muito danificados soltam fumaça e fogo."""
        things = [(self.player.pos, self.player.hp / self.player.max_hp, 16)]
        things += [(e.pos, e.hp / e.max_hp, e.radius) for e in self.enemies
                   if not isinstance(e, Mine) and e.max_hp > 0]
        for pos, frac, rad in things:
            if frac >= 0.5:
                continue
            if self.rng.random() < dt * (3 if frac > 0.25 else 8):
                off = V(self.rng.uniform(-rad, rad), self.rng.uniform(-rad, rad)) * 0.6
                self.fx.append(Fx("smoke", pos + off, 1.0, 9))
                if frac <= 0.25:
                    self.fx.append(Fx("flash", pos + off, 0.18, 6))

    def _update_projectiles(self, dt: float):
        pl = self.player
        alive = []
        for s in self.shells:
            if s.update(dt):
                self._shell_lands(s)
            else:
                alive.append(s)
        self.shells = alive

        alive = []
        for b in self.bombs:
            if b.update(dt):
                self.fx.append(Fx("boom", b.pos, 0.5, 42))
                self.sfx("boom", b.pos, 0.6)
                if b.pos.distance_to(pl.pos) < 55 and not pl.submerged:
                    pl.hurt(28, self, b.pos)
                for c in self.convoy:
                    if c.hp > 0 and b.pos.distance_to(c.pos) < 55:
                        c.hurt(28, self, b.pos)
            else:
                alive.append(b)
        self.bombs = alive

        alive = []
        for b in self.bullets:
            if b.update(dt):
                continue
            if getattr(b, "ground", False) and self.world.is_land(b.pos):
                self.fx.append(Fx("splash", b.pos, 0.4, 16))
                continue
            if b.friendly:
                torp = isinstance(b, Torpedo)
                hit = False
                for e in self.enemies:
                    if b.pos.distance_to(e.pos) < e.radius + b.radius:
                        if torp:
                            if e.layer != "sea":
                                continue
                            e.hp -= b.dmg
                        else:
                            if getattr(e, "submerged", False):
                                continue
                            e.hp -= b.dmg if e.layer == "air" else b.dmg * 0.25
                        self.fx.append(Fx("boom" if torp else "flash", b.pos, 0.4 if torp else 0.1,
                                          30 if torp else 8))
                        if torp:
                            self.sfx("boom", b.pos, 0.6)
                        hit = True
                        break
                if hit:
                    continue
            else:
                if b.pos.distance_to(pl.pos) < Player.RADIUS + b.radius \
                        and not (pl.submerged and not isinstance(b, Torpedo)):
                    pl.hurt(b.dmg, self, b.pos)
                    continue
                hit_other = False
                for c in self.convoy:
                    if c.hp > 0 and b.pos.distance_to(c.pos) < c.radius + b.radius:
                        c.hurt(b.dmg, self, b.pos)
                        hit_other = True
                        break
                if not hit_other:
                    for w in self.allies:
                        if b.pos.distance_to(w.pos) < w.radius + b.radius:
                            w.hp -= b.dmg
                            self.fx.append(Fx("flash", b.pos, 0.1, 8))
                            hit_other = True
                            break
                if hit_other:
                    continue
            alive.append(b)
        self.bullets = alive

        alive = []
        for c in self.crates:
            if c.update(dt):
                continue
            if c.pos.distance_to(pl.pos) < 34:
                pl.hp = min(pl.max_hp, pl.hp + 22)
                self.fx.append(Fx("text", c.pos, 0.9, label="+22"))
                sounds.play("pickup", 0.8)
                continue
            alive.append(c)
        self.crates = alive

    def _shell_lands(self, s: Shell):
        pos = s.target
        land = self.world.is_land(pos)
        self.fx.append(Fx("boom" if land else "splash", pos, 0.6, s.blast if land else s.blast * 0.75))
        if land:
            self.fx.append(Fx("smoke", pos, 1.4, 22))
        self.sfx("boom" if land else "splash", pos, 0.7 if land else 0.5)
        for e in self.enemies:
            if e.layer == "air" or getattr(e, "submerged", False):
                continue
            d = pos.distance_to(e.pos)
            if d < s.blast + e.radius * 0.5:
                e.hp -= s.dmg if d < s.blast * 0.6 else s.dmg * 0.65

    def _resolve_deaths(self):
        keep = []
        for e in self.enemies:
            if e.hp > 0:
                keep.append(e)
                continue
            self.score += e.score
            self.kills[e.layer] += 1
            self._on_kill(e)
            big = 60 if isinstance(e, Boss) else (44 if e.layer != "air" else 34)
            self.fx.append(Fx("boom", e.pos, 0.7, big))
            self.fx.append(Fx("smoke", e.pos, 1.6, 26))
            self.fx.append(Fx("text", e.pos + V(0, -14), 1.0, label=f"+{e.score}"))
            self.sfx("boom", e.pos, 0.9)
            self.shake = max(self.shake, clamp(9 - e.pos.distance_to(self.player.pos) / 90, 0, 9))
            if e.layer != "land" and not isinstance(e, Mine) and not self.world.is_land(e.pos) \
                    and (isinstance(e, Boss) or self.rng.random() < 0.22):
                self.crates.append(Crate(e.pos))
        self.enemies = keep

    # ----- desenho -----
    def update_camera(self):
        self.cam = V(clamp(self.player.pos.x - W / 2, 0, WORLD_W - W),
                     clamp(self.player.pos.y - H / 2, 0, WORLD_H - H))

    def draw(self, screen: pygame.Surface, fonts):
        self.update_camera()
        cam = self.cam
        if self.shake > 0.3:
            cam = cam + V(self.rng.uniform(-1, 1), self.rng.uniform(-1, 1)) * self.shake
        if self.vignette is None:
            self.vignette = make_vignette()

        draw_water(screen, cam, self.time)
        screen.blit(self.world.surface, (0, 0), pygame.Rect(int(cam.x), int(cam.y), W, H))

        for f in self.fx:
            if f.kind == "wake":
                f.draw(screen, cam)
        for c in self.crates:
            p = c.pos - cam + V(0, math.sin(c.t * 3) * 3)
            if c.life > 4 or int(c.t * 6) % 2 == 0:
                pygame.draw.rect(screen, (240, 240, 240), (p.x - 11, p.y - 11, 22, 22), border_radius=4)
                pygame.draw.rect(screen, (60, 180, 90), (p.x - 3, p.y - 8, 6, 16))
                pygame.draw.rect(screen, (60, 180, 90), (p.x - 8, p.y - 3, 16, 6))
        for e in self.enemies:
            if e.layer == "land" and self._visible(e):
                e.draw(screen, cam)
        for c in self.convoy:
            c.draw(screen, cam)
        for e in self.enemies:
            if e.layer == "sea" and self._visible(e):
                e.draw(screen, cam)
        if self.state != "gameover":
            self.player.draw(screen, cam)

        shadow = pygame.Surface((W, H), pygame.SRCALPHA)
        for e in self.enemies:
            if e.layer == "air":
                draw_plane(shadow, e.pos - cam + V(14, 18), e.heading, 1.0, (0, 0, 0, 70),
                           bomber=isinstance(e, Bomber))
        for b in self.bombs:
            pygame.draw.circle(shadow, (0, 0, 0, 90), b.pos - cam, 5)
        for s in self.shells:
            pygame.draw.circle(shadow, (0, 0, 0, 90), s.pos - cam, 4)
        screen.blit(shadow, (0, 0))

        for b in self.bombs:
            k = b.t / b.dur
            pygame.draw.circle(screen, (30, 30, 30), b.pos - cam - V(0, 60 * (1 - k)), 5)
            pygame.draw.circle(screen, COL["warn"], b.pos - cam, 6 + 30 * k, 1)
        for s in self.shells:
            pygame.draw.circle(screen, (250, 240, 200), s.pos - cam - V(0, 46 * s.height), 3 + 3 * s.height)
        for b in self.bullets:
            if isinstance(b, Torpedo):
                tail = b.pos - b.vel.normalize() * 16
                pygame.draw.line(screen, (230, 240, 250), tail - cam, b.pos - cam, 5)
                pygame.draw.line(screen, (255, 90, 70) if not b.friendly else (250, 210, 80),
                                 b.pos - b.vel.normalize() * 4 - cam, b.pos - cam, 5)
                pygame.draw.circle(screen, (200, 230, 245), tail - cam, 3, 1)
                continue
            col = (255, 232, 130) if b.friendly else (255, 120, 90)
            tail = b.pos - b.vel.normalize() * (8 if b.friendly else 6)
            pygame.draw.line(screen, col, tail - cam, b.pos - cam, 2 if b.friendly else 3)
        for e in self.enemies:
            if e.layer == "air" and self._visible(e):
                e.draw(screen, cam)
        for w in self.allies:
            w.draw(screen, cam)
        for f in self.fx:
            if f.kind != "wake":
                f.draw(screen, cam)

        self._draw_weather(screen, cam)
        screen.blit(self.vignette, (0, 0))
        self._draw_hud(screen, fonts, cam)
        if self.state == "upgrade":
            self._draw_upgrade(screen, fonts)

    def _visible(self, e) -> bool:
        """À noite só se vê o que está perto do navio."""
        return self.weather != "night" or e.pos.distance_to(self.player.pos) < 520

    def _draw_weather(self, screen, cam):
        if self.weather == "storm":
            tint = pygame.Surface((W, H), pygame.SRCALPHA)
            tint.fill((10, 20, 40, 70))
            screen.blit(tint, (0, 0))
            t = self.time
            for i in range(120):
                x = (i * 97 + t * 140) % W
                y = (i * 53 + t * 700) % H
                pygame.draw.line(screen, (170, 195, 225), (x, y), (x - 6, y + 16), 1)
            if self.flash > 0:
                fl = pygame.Surface((W, H), pygame.SRCALPHA)
                fl.fill((255, 255, 255, int(140 * self.flash / 0.25)))
                screen.blit(fl, (0, 0))
        elif self.weather == "night":
            R = 440
            if self._light is None:
                self._light = pygame.Surface((R * 2, R * 2), pygame.SRCALPHA)
                for r in range(R, 0, -6):
                    a = int(215 * (1 - r / R) ** 0.6)
                    pygame.draw.circle(self._light, (0, 0, 0, a), (R, R), r)
            dark = pygame.Surface((W, H), pygame.SRCALPHA)
            dark.fill((0, 4, 18, 215))
            pp = self.player.pos - cam
            dark.blit(self._light, (pp.x - R, pp.y - R), special_flags=pygame.BLEND_RGBA_SUB)
            screen.blit(dark, (0, 0))

    def _draw_hud(self, screen, fonts, cam):
        f, fs, fl = fonts
        pl = self.player
        pygame.draw.rect(screen, (20, 24, 30), (16, 16, 260, 20), border_radius=5)
        frac = clamp(pl.hp / pl.max_hp, 0, 1)
        pygame.draw.rect(screen, COL["hp"] if frac > 0.35 else COL["hp_bad"],
                         (18, 18, 256 * frac, 16), border_radius=4)
        screen.blit(fs.render(f"Casco {int(pl.hp)}/{int(pl.max_hp)}", True, COL["text"]), (24, 18))
        rc = clamp(1 - pl.main_cd / pl.reload, 0, 1)
        pygame.draw.rect(screen, (20, 24, 30), (16, 42, 260, 10), border_radius=4)
        pygame.draw.rect(screen, COL["warn"] if rc >= 1 else COL["muted"], (18, 44, 256 * rc, 6), border_radius=3)
        screen.blit(fs.render("Canhões", True, COL["muted"]), (282, 38))
        tc = clamp(1 - pl.torp_cd / pl.torp_max, 0, 1)
        pygame.draw.rect(screen, (20, 24, 30), (16, 56, 260, 10), border_radius=4)
        pygame.draw.rect(screen, (120, 200, 255) if tc >= 1 else COL["muted"], (18, 58, 256 * tc, 6), border_radius=3)
        screen.blit(fs.render("Torpedo (E)", True, COL["muted"]), (282, 52))
        if pl.spec.sub:
            bf = clamp(pl.battery / pl.battery_max, 0, 1)
            pygame.draw.rect(screen, (20, 24, 30), (16, 70, 260, 10), border_radius=4)
            pygame.draw.rect(screen, (240, 120, 90) if pl.dive_lock else (130, 220, 160),
                             (18, 72, 256 * bf, 6), border_radius=3)
            screen.blit(fs.render("Bateria (F)" + ("  RECARREGANDO" if pl.dive_lock else ""), True, COL["muted"]),
                        (282, 66))
        screen.blit(fs.render(f"{pl.spec.name}  •  salva x{pl.salvo}  •  {self.diff[0]}", True, COL["muted"]),
                    (18, 86))

        ot = f.render(self.objective_text(), True, COL["text"])
        screen.blit(ot, ot.get_rect(midtop=(W // 2, 14)))
        if self.weather != "clear":
            wl = fs.render("TEMPESTADE" if self.weather == "storm" else "NOITE", True, COL["warn"])
            screen.blit(wl, wl.get_rect(midtop=(W // 2, 44)))
        for i, (txt, tleft) in enumerate(self.toasts):
            img = f.render(txt, True, COL["warn"])
            box = img.get_rect(midtop=(W // 2, 78 + i * 34)).inflate(24, 8)
            pygame.draw.rect(screen, COL["panel"], box, border_radius=8)
            pygame.draw.rect(screen, COL["warn"], box, 1, border_radius=8)
            screen.blit(img, img.get_rect(center=box.center))
        sc = f.render(f"Pontos {self.score}", True, COL["text"])
        screen.blit(sc, (W - sc.get_width() - 16, 14))
        k = self.kills
        screen.blit(fs.render(f"Mar {k['sea']}   Terra {k['land']}   Ar {k['air']}", True, COL["muted"]),
                    (W - 210, 44))
        if sounds.is_muted():
            screen.blit(fs.render("MUDO (M)", True, COL["warn"]), (W - 80, 64))

        pp = pl.pos - cam
        pygame.draw.circle(screen, (255, 255, 255), pp, pl.range, 1)
        dist = self.aim_world - self.cam - pp
        if dist.length() > pl.range and dist.length() > 0:
            dist = dist.normalize() * pl.range
        tgt = pp + dist
        pygame.draw.circle(screen, COL["warn"], tgt, max(10, pl.blast * 0.45), 2)
        pygame.draw.line(screen, COL["warn"], tgt - V(20, 0), tgt + V(20, 0), 1)
        pygame.draw.line(screen, COL["warn"], tgt - V(0, 20), tgt + V(0, 20), 1)

        self._draw_minimap(screen)

        if self.banner_t > 0 and self.state == "playing" and self.mode == "waves":
            txt = f"ONDA {self.wave}" + ("  —  CHEFE!" if self.wave % 5 == 0 else "")
            if self.weather != "clear":
                txt += "  •  " + ("TEMPESTADE" if self.weather == "storm" else "NOITE")
            if self.mode != "waves":
                txt = dict(MODES)[self.mode].upper()
            t = fl.render(txt, True, COL["warn"])
            screen.blit(t, t.get_rect(center=(W // 2, 130)))
        if self.state in ("gameover", "victory"):
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((0, 0, 0, 150))
            screen.blit(ov, (0, 0))
            won = self.state == "victory"
            t = fl.render("VITÓRIA!" if won else self.over_msg, True, COL["hp"] if won else COL["hp_bad"])
            screen.blit(t, t.get_rect(center=(W // 2, H // 2 - 50)))
            s = f.render(f"Onda {self.wave}   Pontos {self.score}", True, COL["text"])
            screen.blit(s, s.get_rect(center=(W // 2, H // 2 + 6)))
            y = H // 2 + 40
            if self.new_record:
                r = f.render("NOVO RECORDE!", True, COL["warn"])
                screen.blit(r, r.get_rect(center=(W // 2, y)))
                y += 32
            c = f.render(f"+{self.coins_earned} moedas para a loja", True, COL["hp"])
            screen.blit(c, c.get_rect(center=(W // 2, y)))
            hint = fs.render("R recomeçar   •   ESC menu", True, COL["muted"])
            screen.blit(hint, hint.get_rect(center=(W // 2, y + 38)))

    def _draw_upgrade(self, screen, fonts):
        f, fs, fl = fonts
        ov = pygame.Surface((W, H), pygame.SRCALPHA)
        ov.fill((0, 10, 24, 170))
        screen.blit(ov, (0, 0))
        t = fl.render(f"ONDA {self.wave} CONCLUÍDA", True, COL["warn"])
        screen.blit(t, t.get_rect(center=(W // 2, 120)))
        s = f.render("Escolha uma melhoria (1 / 2 / 3)", True, COL["text"])
        screen.blit(s, s.get_rect(center=(W // 2, 172)))
        mouse = pygame.mouse.get_pos()
        for i, (r, (key, title, desc)) in enumerate(zip(self.upgrade_rects(), self.choices)):
            hot = r.collidepoint(mouse)
            pygame.draw.rect(screen, COL["panel_hi"] if hot else COL["panel"], r, border_radius=12)
            pygame.draw.rect(screen, COL["warn"] if hot else COL["muted"], r, 2, border_radius=12)
            n = fl.render(str(i + 1), True, COL["warn"])
            screen.blit(n, (r.x + 16, r.y + 8))
            tt = f.render(title, True, COL["text"])
            screen.blit(tt, (r.x + 16, r.y + 74))
            _wrap(screen, fs, desc, COL["muted"], r.x + 16, r.y + 112, r.w - 32)

    def _draw_minimap(self, screen):
        mw, mh = 190, int(190 * WORLD_H / WORLD_W)
        x0, y0 = W - mw - 16, H - mh - 16
        sx, sy = mw / WORLD_W, mh / WORLD_H
        pygame.draw.rect(screen, (12, 40, 64), (x0, y0, mw, mh))
        for c, r in self.world.circles:
            pygame.draw.circle(screen, COL["grass"], (x0 + c.x * sx, y0 + c.y * sy), max(2, r * sx))
        for c in self.crates:
            pygame.draw.circle(screen, (90, 230, 120), (x0 + c.pos.x * sx, y0 + c.pos.y * sy), 2)
        for c in self.convoy:
            if c.hp > 0:
                pygame.draw.circle(screen, (110, 200, 255), (x0 + c.pos.x * sx, y0 + c.pos.y * sy), 3, 1)
        for e in self.enemies:
            col = {"sea": (240, 90, 80), "land": (240, 160, 60), "air": (250, 230, 90)}[e.layer]
            size = 4 if isinstance(e, Boss) else (1 if isinstance(e, Mine) else 2)
            pygame.draw.circle(screen, col, (x0 + e.pos.x * sx, y0 + e.pos.y * sy), size)
        pygame.draw.circle(screen, (120, 220, 255), (x0 + self.player.pos.x * sx, y0 + self.player.pos.y * sy), 3)
        pygame.draw.rect(screen, (180, 200, 214), (x0, y0, mw, mh), 1)
        pygame.draw.rect(screen, (255, 255, 255),
                         (x0 + self.cam.x * sx, y0 + self.cam.y * sy, W * sx, H * sy), 1)


def _wrap(screen, font, text, color, x, y, width):
    line = ""
    for word in text.split():
        test = (line + " " + word).strip()
        if font.size(test)[0] > width and line:
            screen.blit(font.render(line, True, color), (x, y))
            y += font.get_linesize() + 2
            line = word
        else:
            line = test
    if line:
        screen.blit(font.render(line, True, color), (x, y))


# ---------------------------------------------------------------------------
# Aplicação (menu + jogo)
# ---------------------------------------------------------------------------
class App:
    def __init__(self):
        pygame.init()
        pygame.display.set_caption("Naval Combat — Mar, Terra e Ar")
        self.screen = pygame.display.set_mode((W, H))
        self.clock = pygame.time.Clock()
        self.fonts = (pygame.font.SysFont("Segoe UI", 22, bold=True),
                      pygame.font.SysFont("Segoe UI", 14),
                      pygame.font.SysFont("Segoe UI", 44, bold=True))
        self.title_font = pygame.font.SysFont("Segoe UI", 72, bold=True)
        self.small_font = pygame.font.SysFont("Segoe UI", 12)
        sounds.init()
        sounds.start_music()
        self.state = "menu"  # menu | shop | ach | game
        self.sel = 1
        self.diff = 1
        self.mode = 0
        self.game: Optional[Game] = None
        self.paused = False
        self.t = 0.0
        self.pad = None
        self.init_pad()
        self.refresh_save()
        self.shop_msg = ""

    # ----- controle (gamepad) -----
    def init_pad(self):
        try:
            pygame.joystick.init()
            if pygame.joystick.get_count() > 0:
                self.pad = pygame.joystick.Joystick(0)
                self.pad.init()
        except pygame.error:
            self.pad = None

    def _axis(self, i: int) -> float:
        try:
            v = self.pad.get_axis(i) if i < self.pad.get_numaxes() else 0.0
        except pygame.error:
            return 0.0
        return v if abs(v) > 0.22 else 0.0

    def _button(self, i: int) -> bool:
        try:
            return bool(i < self.pad.get_numbuttons() and self.pad.get_button(i))
        except pygame.error:
            return False

    def _trigger(self, i: int) -> bool:
        try:
            return bool(i < self.pad.get_numaxes() and self.pad.get_axis(i) > 0.3)
        except pygame.error:
            return False

    def gather_input(self, g: Game) -> Input:
        keys = pygame.key.get_pressed()
        mouse = pygame.mouse.get_pressed()
        playing = g.state == "playing"
        inp = Input(
            throttle=(keys[pygame.K_w] or keys[pygame.K_UP]) - (keys[pygame.K_s] or keys[pygame.K_DOWN]),
            turn=(keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT]),
            aim=V(pygame.mouse.get_pos()) + g.cam,
            main=mouse[0] and playing,
            aa=(mouse[2] or keys[pygame.K_SPACE]) and playing,
            special=(keys[pygame.K_e] or keys[pygame.K_q]) and playing,
            dive=(keys[pygame.K_f] or keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT]) and playing,
        )
        if self.pad:
            ly, lx = self._axis(1), self._axis(0)
            if ly:
                inp.throttle = -ly
            if lx:
                inp.turn = lx
            rx, ry = self._axis(2), self._axis(3)
            if math.hypot(rx, ry) > 0.35:
                inp.aim = g.player.pos + V(rx, ry).normalize() * 420
            inp.main = inp.main or (playing and (self._button(0) or self._trigger(5)))
            inp.aa = inp.aa or (playing and (self._button(1) or self._button(5)))
            inp.special = inp.special or (playing and (self._button(2) or self._button(4)))
            inp.dive = inp.dive or (playing and self._button(3))
        return inp

    def _pad_to_key(self, ev) -> Optional[int]:
        """Traduz botões do controle em teclas equivalentes, conforme a tela."""
        if ev.type == pygame.JOYHATMOTION:
            x, y = ev.value
            if self.state == "menu":
                return {(-1, 0): pygame.K_LEFT, (1, 0): pygame.K_RIGHT,
                        (0, 1): pygame.K_UP, (0, -1): pygame.K_DOWN}.get((x, y))
            return None
        if ev.type != pygame.JOYBUTTONDOWN:
            return None
        b = ev.button
        if self.state == "menu":
            return {0: pygame.K_RETURN, 7: pygame.K_RETURN, 4: pygame.K_LEFT, 5: pygame.K_RIGHT,
                    3: pygame.K_TAB, 2: pygame.K_s, 6: pygame.K_c}.get(b)
        if self.state == "shop":
            return {1: pygame.K_ESCAPE, 0: pygame.K_1, 2: pygame.K_2, 3: pygame.K_3, 4: pygame.K_4}.get(b)
        if self.state == "ach":
            return pygame.K_ESCAPE if b == 1 else None
        g = self.game
        if g is None:
            return None
        if g.state == "upgrade":
            return {0: pygame.K_1, 1: pygame.K_2, 2: pygame.K_3}.get(b)
        if g.state in ("gameover", "victory"):
            return {0: pygame.K_r, 1: pygame.K_ESCAPE}.get(b)
        return {7: pygame.K_p, 6: pygame.K_ESCAPE}.get(b)

    # ----- estado e retângulos -----
    def refresh_save(self):
        self.save = _read_save()
        self.high = {"score": self.save["score"], "wave": self.save["wave"]}

    def diff_rects(self):
        return [pygame.Rect(W // 2 - 190 + i * 130, 552, 120, 32) for i in range(3)]

    def mode_rects(self):
        return [pygame.Rect(W // 2 - 330 + i * 170, 592, 160, 30) for i in range(len(MODES))]

    def shop_button(self):
        return pygame.Rect(W - 236, 18, 216, 38)

    def ach_button(self):
        return pygame.Rect(20, 18, 216, 38)

    def shop_rects(self):
        return [pygame.Rect(W // 2 - 340, 200 + i * 92, 680, 80) for i in range(len(META))]

    def card_rects(self):
        n = len(SHIPS)
        gap = 12
        cw = (W - 40 - gap * (n - 1)) // n
        return [pygame.Rect(20 + i * (cw + gap), 236, cw, 300) for i in range(n)]

    def start_game(self):
        spec = SHIPS[self.sel]
        mode = MODES[self.mode][0]
        if self.game is None:
            self.game = Game(spec, diff=self.diff, mode=mode)
        else:
            self.game.reset(spec, self.diff, mode)
        self.state = "game"
        self.paused = False
        sounds.play("start", 0.8)

    def leave_game(self):
        if self.game:
            self.game.bank()
        self.refresh_save()
        self.state = "menu"

    # ----- desenho: menu -----
    def draw_menu(self):
        s = self.screen
        draw_water(s, V(self.t * 25, self.t * 12), self.t)
        title = self.title_font.render("NAVAL COMBAT", True, COL["text"])
        shadow = self.title_font.render("NAVAL COMBAT", True, (8, 24, 40))
        s.blit(shadow, shadow.get_rect(center=(W // 2 + 3, 98 + 3)))
        s.blit(title, title.get_rect(center=(W // 2, 98)))
        sub = self.fonts[0].render("Domine o mar, a terra e o ar", True, COL["warn"])
        s.blit(sub, sub.get_rect(center=(W // 2, 156)))
        pick = self.fonts[1].render("Escolha seu navio  (← → ou mouse, ENTER para zarpar)", True, COL["muted"])
        s.blit(pick, pick.get_rect(center=(W // 2, 216)))

        mouse = pygame.mouse.get_pos()
        for i, (r, sp) in enumerate(zip(self.card_rects(), SHIPS)):
            chosen = i == self.sel
            hot = r.collidepoint(mouse)
            pygame.draw.rect(s, COL["panel_hi"] if (chosen or hot) else COL["panel"], r, border_radius=14)
            pygame.draw.rect(s, COL["warn"] if chosen else COL["muted"], r, 3 if chosen else 1, border_radius=14)
            ang = -math.pi / 2 + math.sin(self.t * 1.2 + i) * 0.08
            k = min(1.3, 128 / sp.length)
            c = V(r.centerx, r.y + 88)
            draw_ship(s, c, ang, sp.length * k, sp.width * k, sp.hull, sp.dark, sp.deck)
            fwd = V(math.cos(ang), math.sin(ang))
            for frac in sp.turrets:
                draw_turret(s, c + fwd * sp.length * k * frac, ang, 2 if sp.salvo > 1 else 1, 18)
            name = self.fonts[0].render(sp.name, True, COL["text"])
            s.blit(name, name.get_rect(center=(r.centerx, r.y + 170)))
            _wrap(s, self.fonts[1], sp.desc, COL["muted"], r.x + 14, r.y + 192, r.w - 28)
            bw = r.w - 106
            self._stat_bar(s, "Casco", sp.hp / 210, r.x + 14, r.y + 236, bw)
            self._stat_bar(s, "Velocidade", sp.max_speed / 215, r.x + 14, r.y + 256, bw)
            self._stat_bar(s, "Poder de fogo", sp.salvo * 48 / sp.reload / 130, r.x + 14, r.y + 276, bw)

        s.blit(self.fonts[1].render("Dificuldade (↑ ↓):", True, COL["muted"]), (W // 2 - 340, 560))
        for i, (r, d) in enumerate(zip(self.diff_rects(), DIFFS)):
            self._chip(s, r, d[0], i == self.diff)
        s.blit(self.fonts[1].render("Modo (TAB):", True, COL["muted"]), (24, 598))
        for i, (r, (_, label)) in enumerate(zip(self.mode_rects(), MODES)):
            self._chip(s, r, label, i == self.mode)
        help_txt = self.fonts[1].render(MODE_HELP[MODES[self.mode][0]], True, COL["muted"])
        s.blit(help_txt, help_txt.get_rect(center=(W // 2, 640)))

        hs = self.fonts[0].render(f"Recorde: {self.high['score']} pontos  (onda {self.high['wave']})",
                                  True, COL["text"])
        s.blit(hs, hs.get_rect(center=(W // 2, 664)))
        pad_txt = "  •  controle detectado" if self.pad else ""
        info = self.fonts[1].render("WASD navega  •  mouse mira  •  esq. canhões  •  dir./Espaço antiaéreas  •  "
                                    "E torpedo  •  M som  •  N música" + pad_txt, True, COL["muted"])
        s.blit(info, info.get_rect(center=(W // 2, 688)))

        for b, label in ((self.shop_button(), f"Loja (S)  •  {self.save['coins']} moedas"),
                         (self.ach_button(), f"Conquistas (C)  •  {len(self.save['ach'])}/{len(ACHS)}")):
            hot = b.collidepoint(mouse)
            pygame.draw.rect(s, COL["panel_hi"] if hot else COL["panel"], b, border_radius=10)
            pygame.draw.rect(s, COL["warn"], b, 2, border_radius=10)
            img = self.fonts[1].render(label, True, COL["text"])
            s.blit(img, img.get_rect(center=b.center))
        if sounds.is_muted():
            s.blit(self.fonts[1].render("MUDO", True, COL["warn"]), (W - 60, 66))

    def _chip(self, s, r, label, on):
        pygame.draw.rect(s, COL["panel_hi"] if on else COL["panel"], r, border_radius=8)
        pygame.draw.rect(s, COL["warn"] if on else COL["muted"], r, 2 if on else 1, border_radius=8)
        lab = self.fonts[1].render(label, True, COL["text"])
        s.blit(lab, lab.get_rect(center=r.center))

    def _stat_bar(self, s, label, frac, x, y, w=96):
        s.blit(self.small_font.render(label, True, COL["muted"]), (x, y - 2))
        pygame.draw.rect(s, (12, 24, 36), (x + 82, y, w, 8), border_radius=4)
        pygame.draw.rect(s, COL["hp"], (x + 82, y, w * clamp(frac, 0.05, 1), 8), border_radius=4)

    # ----- desenho: loja e conquistas -----
    def draw_shop(self):
        s = self.screen
        draw_water(s, V(self.t * 25, self.t * 12), self.t)
        t = self.fonts[2].render("LOJA PERMANENTE", True, COL["warn"])
        s.blit(t, t.get_rect(center=(W // 2, 80)))
        c = self.fonts[0].render(f"Moedas: {self.save['coins']}", True, COL["text"])
        s.blit(c, c.get_rect(center=(W // 2, 140)))
        sub = self.fonts[1].render("Ganhe 1 moeda a cada 10 pontos. As melhorias valem para todas as partidas.",
                                   True, COL["muted"])
        s.blit(sub, sub.get_rect(center=(W // 2, 172)))
        for i, (r, (key, title, desc)) in enumerate(zip(self.shop_rects(), META)):
            lvl = self.save["meta"][key]
            maxed = lvl >= META_MAX
            cost = meta_cost(lvl)
            can = not maxed and self.save["coins"] >= cost
            hot = r.collidepoint(pygame.mouse.get_pos())
            pygame.draw.rect(s, COL["panel_hi"] if hot and can else COL["panel"], r, border_radius=12)
            pygame.draw.rect(s, COL["hp"] if can else COL["muted"], r, 2, border_radius=12)
            n = self.fonts[2].render(str(i + 1), True, COL["warn"])
            s.blit(n, (r.x + 18, r.y + 12))
            s.blit(self.fonts[0].render(title, True, COL["text"]), (r.x + 70, r.y + 12))
            s.blit(self.fonts[1].render(desc, True, COL["muted"]), (r.x + 70, r.y + 46))
            for k in range(META_MAX):
                col = COL["hp"] if k < lvl else (12, 24, 36)
                pygame.draw.rect(s, col, (r.x + 380 + k * 30, r.y + 18, 24, 12), border_radius=3)
            label = "MÁXIMO" if maxed else f"{cost} moedas"
            s.blit(self.fonts[0].render(label, True, COL["warn"] if can or maxed else COL["hp_bad"]),
                   (r.x + 380, r.y + 44))
        if self.shop_msg:
            m = self.fonts[1].render(self.shop_msg, True, COL["warn"])
            s.blit(m, m.get_rect(center=(W // 2, 590)))
        back = self.fonts[1].render("1-4 ou clique compra   •   ESC volta", True, COL["muted"])
        s.blit(back, back.get_rect(center=(W // 2, 640)))

    def draw_ach(self):
        s = self.screen
        draw_water(s, V(self.t * 25, self.t * 12), self.t)
        t = self.fonts[2].render("CONQUISTAS", True, COL["warn"])
        s.blit(t, t.get_rect(center=(W // 2, 80)))
        got = set(self.save["ach"])
        c = self.fonts[0].render(f"{len(got)} de {len(ACHS)} desbloqueadas", True, COL["text"])
        s.blit(c, c.get_rect(center=(W // 2, 130)))
        for i, (key, title, desc) in enumerate(ACHS):
            col, row = divmod(i, 6)
            r = pygame.Rect(90 + col * 480, 175 + row * 78, 450, 68)
            ok = key in got
            pygame.draw.rect(s, COL["panel_hi"] if ok else COL["panel"], r, border_radius=10)
            pygame.draw.rect(s, COL["warn"] if ok else COL["muted"], r, 2 if ok else 1, border_radius=10)
            pygame.draw.circle(s, COL["warn"] if ok else (40, 56, 72), (r.x + 34, r.centery), 16)
            if ok:
                pygame.draw.lines(s, (20, 30, 40), False, [(r.x + 26, r.centery), (r.x + 32, r.centery + 7),
                                                            (r.x + 43, r.centery - 8)], 3)
            s.blit(self.fonts[0].render(title, True, COL["text"] if ok else COL["muted"]), (r.x + 66, r.y + 10))
            s.blit(self.fonts[1].render(desc, True, COL["muted"]), (r.x + 66, r.y + 40))
        back = self.fonts[1].render("ESC volta", True, COL["muted"])
        s.blit(back, back.get_rect(center=(W // 2, 660)))

    def buy(self, i: int):
        key = META[i][0]
        if buy_meta(key):
            self.shop_msg = f"Comprado: {META[i][1]}!"
            sounds.play("upgrade", 0.8)
        else:
            self.shop_msg = "Moedas insuficientes ou nível máximo."
            sounds.play("click")
        self.refresh_save()
        if sum(self.save["meta"].values()) >= 5 and unlock_ach("rich"):
            self.shop_msg += "   Conquista: Investidor!"
            self.refresh_save()

    # ----- eventos -----
    def handle_events(self):
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                self.quit()
            if ev.type == pygame.JOYDEVICEADDED and self.pad is None:
                self.init_pad()
            key = self._pad_to_key(ev)
            if key is not None:
                ev = pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode="")
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_m:
                sounds.toggle_mute()
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_n:
                sounds.toggle_music()
            if self.state == "menu":
                self._menu_event(ev)
            elif self.state == "shop":
                self._shop_event(ev)
            elif self.state == "ach":
                if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
                    self.state = "menu"
            else:
                self._game_event(ev)

    def _open(self, state: str):
        self.refresh_save()
        self.shop_msg = ""
        self.state = state

    def _shop_event(self, ev):
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                self.state = "menu"
            elif pygame.K_1 <= ev.key <= pygame.K_4:
                self.buy(ev.key - pygame.K_1)
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            for i, r in enumerate(self.shop_rects()):
                if r.collidepoint(ev.pos):
                    self.buy(i)

    def _menu_event(self, ev):
        n = len(SHIPS)
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                self.quit()
            elif ev.key in (pygame.K_LEFT, pygame.K_a):
                self.sel = (self.sel - 1) % n
                sounds.play("click")
            elif ev.key in (pygame.K_RIGHT, pygame.K_d):
                self.sel = (self.sel + 1) % n
                sounds.play("click")
            elif ev.key in (pygame.K_RETURN, pygame.K_SPACE):
                self.start_game()
            elif ev.key == pygame.K_UP:
                self.diff = (self.diff - 1) % 3
                sounds.play("click")
            elif ev.key == pygame.K_DOWN:
                self.diff = (self.diff + 1) % 3
                sounds.play("click")
            elif ev.key == pygame.K_TAB:
                self.mode = (self.mode + 1) % len(MODES)
                sounds.play("click")
            elif ev.key == pygame.K_s:
                self._open("shop")
            elif ev.key == pygame.K_c:
                self._open("ach")
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            if self.shop_button().collidepoint(ev.pos):
                self._open("shop")
                return
            if self.ach_button().collidepoint(ev.pos):
                self._open("ach")
                return
            for i, r in enumerate(self.diff_rects()):
                if r.collidepoint(ev.pos):
                    self.diff = i
                    sounds.play("click")
            for i, r in enumerate(self.mode_rects()):
                if r.collidepoint(ev.pos):
                    self.mode = i
                    sounds.play("click")
            for i, r in enumerate(self.card_rects()):
                if r.collidepoint(ev.pos):
                    if self.sel == i:
                        self.start_game()
                    else:
                        self.sel = i
                        sounds.play("click")

    def _game_event(self, ev):
        g = self.game
        if ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_ESCAPE:
                self.leave_game()
            elif ev.key == pygame.K_p and g.state == "playing":
                self.paused = not self.paused
            elif ev.key == pygame.K_r and g.state in ("gameover", "victory"):
                g.reset(SHIPS[self.sel], self.diff, MODES[self.mode][0])
                sounds.play("start", 0.8)
            elif g.state == "upgrade" and ev.key in (pygame.K_1, pygame.K_2, pygame.K_3):
                g.pick_upgrade(ev.key - pygame.K_1)
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and g.state == "upgrade":
            for i, r in enumerate(g.upgrade_rects()):
                if r.collidepoint(ev.pos):
                    g.pick_upgrade(i)

    def quit(self):
        if self.game:
            self.game.bank()
        pygame.quit()
        sys.exit()

    # ----- loop -----
    def run(self):
        while True:
            dt = min(self.clock.tick(FPS) / 1000, 0.05)
            self.t += dt
            self.handle_events()
            if self.state == "menu":
                self.draw_menu()
            elif self.state == "shop":
                self.draw_shop()
            elif self.state == "ach":
                self.draw_ach()
            else:
                g = self.game
                if not self.paused:
                    g.update(dt, self.gather_input(g))
                g.draw(self.screen, self.fonts)
                if self.paused:
                    t = self.fonts[2].render("PAUSADO", True, COL["text"])
                    self.screen.blit(t, t.get_rect(center=(W // 2, H // 2)))
            pygame.display.flip()


def main():
    App().run()


if __name__ == "__main__":
    main()
