#!/usr/bin/env python3
"""
Naval Combat — ação em tempo real (pygame)

Você comanda um navio de guerra e enfrenta inimigos em três domínios:
  MAR  : lanchas-canhoneiras que cercam e atiram
  TERRA: torres de artilharia costeira nas ilhas
  AR   : caças (metralham) e bombardeiros (largam bombas)

Controles
  W / S        acelera / ré           A / D   leme
  Mouse        mira
  Botão esq.   canhões principais (artilharia: acerta mar e terra)
  Botão dir. / ESPAÇO   metralhadoras antiaéreas (boas contra aviões)
  P pausa   R reinicia (após game over)   ESC sai
"""

from __future__ import annotations
import math
import random
import sys
from dataclasses import dataclass, field
from typing import List

import pygame
from pygame.math import Vector2 as V

W, H = 1100, 700
WORLD_W, WORLD_H = 2800, 2000
FPS = 60

COL = {
    "water": (22, 76, 120),
    "water_light": (34, 100, 150),
    "shallow": (44, 128, 160),
    "sand": (214, 196, 140),
    "grass": (62, 128, 68),
    "hull": (110, 122, 134),
    "hull_dark": (70, 80, 92),
    "deck": (150, 158, 166),
    "enemy_hull": (150, 70, 66),
    "enemy_dark": (100, 44, 44),
    "text": (236, 244, 250),
    "muted": (150, 170, 184),
    "hp": (92, 200, 110),
    "hp_bad": (226, 84, 76),
    "warn": (255, 200, 60),
}


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def angle_diff(a: float, b: float) -> float:
    """Menor diferença angular assinada b - a, em (-pi, pi]."""
    d = (b - a + math.pi) % (2 * math.pi) - math.pi
    return d


def turn_toward(cur: float, target: float, max_step: float) -> float:
    return cur + clamp(angle_diff(cur, target), -max_step, max_step)


# ---------------------------------------------------------------------------
# Mundo (ilhas)
# ---------------------------------------------------------------------------
class World:
    def __init__(self, rng: random.Random):
        self.circles: List[tuple[V, float]] = []
        self.island_centers: List[V] = []
        center = V(WORLD_W / 2, WORLD_H / 2)
        tries = 0
        while len(self.island_centers) < 8 and tries < 200:
            tries += 1
            c = V(rng.randint(260, WORLD_W - 260), rng.randint(260, WORLD_H - 260))
            if c.distance_to(center) < 420:
                continue
            if any(c.distance_to(o) < 420 for o in self.island_centers):
                continue
            self.island_centers.append(c)
            for _ in range(rng.randint(4, 6)):
                off = V(rng.uniform(-90, 90), rng.uniform(-70, 70))
                self.circles.append((c + off, rng.uniform(55, 100)))
        self.surface = self._render()

    def is_land(self, p: V, pad: float = 0) -> bool:
        return any(p.distance_to(c) < r + pad for c, r in self.circles)

    def push_out(self, pos: V, radius: float) -> bool:
        """Empurra `pos` para fora da terra. Retorna True se houve colisão."""
        hit = False
        for c, r in self.circles:
            d = pos - c
            dist = d.length()
            if dist < r + radius:
                hit = True
                if dist < 1e-3:
                    d = V(1, 0)
                    dist = 1
                pos.update(c + d / dist * (r + radius))
        return hit

    def random_land_point(self, rng: random.Random) -> V:
        c, r = rng.choice(self.circles)
        a = rng.uniform(0, math.tau)
        return c + V(math.cos(a), math.sin(a)) * rng.uniform(0, r * 0.55)

    def _render(self) -> pygame.Surface:
        surf = pygame.Surface((WORLD_W, WORLD_H), pygame.SRCALPHA)
        for c, r in self.circles:
            pygame.draw.circle(surf, (*COL["shallow"], 120), c, r + 34)
        for c, r in self.circles:
            pygame.draw.circle(surf, COL["sand"], c, r + 8)
        for c, r in self.circles:
            pygame.draw.circle(surf, COL["grass"], c, r - 8)
        rng = random.Random(7)
        for c, r in self.circles:  # manchas de vegetação
            for _ in range(6):
                a = rng.uniform(0, math.tau)
                p = c + V(math.cos(a), math.sin(a)) * rng.uniform(0, r * 0.6)
                pygame.draw.circle(surf, (48, 106, 56), p, rng.randint(8, 20))
        return surf


# ---------------------------------------------------------------------------
# Efeitos visuais
# ---------------------------------------------------------------------------
@dataclass
class Fx:
    kind: str  # boom | splash | smoke | wake | flash
    pos: V
    life: float
    size: float = 30
    t: float = 0.0

    def update(self, dt: float) -> bool:
        self.t += dt
        if self.kind == "smoke":
            self.pos.y -= 18 * dt
        return self.t >= self.life

    def draw(self, surf: pygame.Surface, cam: V):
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
            r = self.size * (1 - k)
            pygame.draw.circle(surf, (255, 236, 160), p, max(1, r))


# ---------------------------------------------------------------------------
# Projéteis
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


class Shell:
    """Projétil de artilharia: voa em arco até o ponto mirado."""

    def __init__(self, start: V, target: V, speed=430):
        self.start = V(start)
        self.target = V(target)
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


# ---------------------------------------------------------------------------
# Desenho de formas
# ---------------------------------------------------------------------------
def rot_pts(pts, angle, origin: V):
    return [origin + V(x, y).rotate_rad(angle) for x, y in pts]


def draw_ship(surf, pos: V, angle, length, width, hull, dark, deck):
    L, Wd = length / 2, width / 2
    pts = [(L, 0), (L * 0.5, Wd), (-L, Wd * 0.9), (-L, -Wd * 0.9), (L * 0.5, -Wd)]
    pygame.draw.polygon(surf, dark, rot_pts(pts, angle, pos))
    inner = [(x * 0.86, y * 0.7) for x, y in pts]
    pygame.draw.polygon(surf, hull, rot_pts(inner, angle, pos))
    bridge = rot_pts([(-L * 0.25, -Wd * 0.4), (L * 0.05, -Wd * 0.4),
                      (L * 0.05, Wd * 0.4), (-L * 0.25, Wd * 0.4)], angle, pos)
    pygame.draw.polygon(surf, deck, bridge)


def draw_turret(surf, pos: V, aim_angle, barrels=2, length=22, color=(40, 46, 54)):
    pygame.draw.circle(surf, color, pos, 8)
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


class Player:
    RADIUS = 20
    MAX_RANGE = 560
    MAX_HP = 120

    def __init__(self, pos: V):
        self.pos = V(pos)
        self.heading = -math.pi / 2
        self.speed = 0.0
        self.hp = float(self.MAX_HP)
        self.main_cd = 0.0
        self.aa_cd = 0.0
        self.aim_angle = self.heading
        self.wake_t = 0.0
        self.hurt_t = 0.0

    def update(self, g: "Game", dt: float, inp: Input):
        fwd = V(math.cos(self.heading), math.sin(self.heading))
        if inp.throttle > 0:
            self.speed += 95 * dt
        elif inp.throttle < 0:
            self.speed -= 95 * dt
        else:
            self.speed -= clamp(self.speed, -1, 1) * 40 * dt * (1 if abs(self.speed) > 2 else 0)
            if abs(self.speed) < 2:
                self.speed = 0
        self.speed = clamp(self.speed, -60, 150)
        steer = clamp(abs(self.speed) / 60, 0.3, 1) * (1 if self.speed >= 0 else -1)
        self.heading += inp.turn * 1.5 * steer * dt
        self.pos += fwd * self.speed * dt
        self.pos.x = clamp(self.pos.x, 30, WORLD_W - 30)
        self.pos.y = clamp(self.pos.y, 30, WORLD_H - 30)
        if g.world.push_out(self.pos, self.RADIUS):
            self.speed *= 0.6

        to_aim = inp.aim - self.pos
        if to_aim.length_squared() > 1:
            self.aim_angle = math.atan2(to_aim.y, to_aim.x)

        self.main_cd -= dt
        self.aa_cd -= dt
        self.hurt_t = max(0, self.hurt_t - dt)

        if inp.main and self.main_cd <= 0:
            self.main_cd = 1.0
            dist = clamp(to_aim.length(), 90, self.MAX_RANGE)
            d = V(math.cos(self.aim_angle), math.sin(self.aim_angle))
            g.shells.append(Shell(self.pos + d * 26, self.pos + d * dist))
            g.fx.append(Fx("flash", self.pos + d * 30, 0.12, 14))
            g.fx.append(Fx("smoke", self.pos + d * 30, 0.7, 10))

        if inp.aa and self.aa_cd <= 0:
            self.aa_cd = 0.07
            a = self.aim_angle + g.rng.uniform(-0.05, 0.05)
            d = V(math.cos(a), math.sin(a))
            g.bullets.append(Bullet(self.pos + d * 20, d * 760 + fwd * self.speed * 0.3,
                                    7, True, life=0.75, radius=3))

        self.wake_t -= dt
        if abs(self.speed) > 25 and self.wake_t <= 0:
            self.wake_t = 0.07
            g.fx.append(Fx("wake", self.pos - fwd * 26, 0.9, 7))

    def hurt(self, dmg: float, g: "Game", at: V):
        self.hp -= dmg
        self.hurt_t = 0.25
        g.fx.append(Fx("boom", at, 0.35, 16))

    def draw(self, surf, cam):
        p = self.pos - cam
        draw_ship(surf, p, self.heading, 84, 26, COL["hull"], COL["hull_dark"], COL["deck"])
        # torres principais (proa e popa) e AA
        fwd = V(math.cos(self.heading), math.sin(self.heading))
        draw_turret(surf, p + fwd * 24, self.aim_angle, 2, 24)
        draw_turret(surf, p - fwd * 22, self.aim_angle, 2, 24)
        pygame.draw.circle(surf, (30, 36, 44), p + fwd * 2, 4)
        if self.hurt_t > 0:
            pygame.draw.circle(surf, (255, 90, 80), p, 30, 2)


# ---------------------------------------------------------------------------
# Inimigos
# ---------------------------------------------------------------------------
class Enemy:
    layer = "sea"
    radius = 16
    max_hp = 50
    score = 100

    def __init__(self, pos: V):
        self.pos = V(pos)
        self.hp = float(self.max_hp)
        self.heading = 0.0

    def update(self, g: "Game", dt: float):  # pragma: no cover
        raise NotImplementedError

    def draw(self, surf, cam):  # pragma: no cover
        raise NotImplementedError

    def health_bar(self, surf, cam, y_off=26):
        if self.hp >= self.max_hp:
            return
        p = self.pos - cam
        w = 34
        pygame.draw.rect(surf, (30, 30, 30), (p.x - w / 2, p.y - y_off, w, 4))
        pygame.draw.rect(surf, COL["hp_bad"], (p.x - w / 2, p.y - y_off, w * self.hp / self.max_hp, 4))


class Gunboat(Enemy):
    layer = "sea"
    radius = 18
    max_hp = 60
    score = 120

    def __init__(self, pos):
        super().__init__(pos)
        self.cd = random.uniform(0.5, 2.0)
        self.orbit = random.choice((-1, 1))

    def update(self, g, dt):
        to = g.player.pos - self.pos
        d = to.length()
        base = math.atan2(to.y, to.x)
        if d > 380:
            want = base
        elif d < 240:
            want = base + math.pi
        else:
            want = base + self.orbit * math.pi / 2
        self.heading = turn_toward(self.heading, want, 1.4 * dt)
        self.pos += V(math.cos(self.heading), math.sin(self.heading)) * 75 * dt
        g.world.push_out(self.pos, self.radius)
        self.cd -= dt
        if d < 480 and self.cd <= 0:
            self.cd = 2.2
            a = base + random.uniform(-0.07, 0.07)
            vel = V(math.cos(a), math.sin(a)) * 250
            g.bullets.append(Bullet(self.pos + vel.normalize() * 20, vel, 9, False, life=2.0, radius=4))
            g.fx.append(Fx("flash", self.pos + vel.normalize() * 22, 0.1, 10))

    def draw(self, surf, cam):
        p = self.pos - cam
        draw_ship(surf, p, self.heading, 56, 20, COL["enemy_hull"], COL["enemy_dark"], (176, 110, 104))
        to = None
        draw_turret(surf, p, self.heading, 1, 16, (60, 30, 30))
        self.health_bar(surf, cam)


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
        to = g.player.pos - self.pos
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
                # mira com antecipação simples
                lead = g.player.pos + V(math.cos(g.player.heading), math.sin(g.player.heading)) * g.player.speed * (d / 320)
                dirv = (lead - self.pos)
                a = math.atan2(dirv.y, dirv.x) + random.uniform(-0.06, 0.06)
                vel = V(math.cos(a), math.sin(a)) * 320
                g.bullets.append(Bullet(self.pos + vel.normalize() * 22, vel, 10, False, life=2.2, radius=4))
                g.fx.append(Fx("flash", self.pos + vel.normalize() * 24, 0.1, 10))

    def draw(self, surf, cam):
        p = self.pos - cam
        pygame.draw.circle(surf, (92, 88, 78), p, 20)
        pygame.draw.circle(surf, (120, 116, 104), p, 16)
        draw_turret(surf, p, self.aim, 2, 26, (52, 48, 44))
        self.health_bar(surf, cam, 30)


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
        to = g.player.pos - self.pos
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
        to = g.player.pos - self.pos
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


def _keep_air_in_bounds(e: Enemy, dt: float):
    m = 250
    if not (-m < e.pos.x < WORLD_W + m and -m < e.pos.y < WORLD_H + m):
        to = V(WORLD_W / 2, WORLD_H / 2) - e.pos
        e.heading = turn_toward(e.heading, math.atan2(to.y, to.x), 3 * dt)


# ---------------------------------------------------------------------------
# Jogo
# ---------------------------------------------------------------------------
class Game:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.reset()

    def reset(self):
        self.world = World(self.rng)
        self.player = Player(V(WORLD_W / 2, WORLD_H / 2))
        self.enemies: List[Enemy] = []
        self.bullets: List[Bullet] = []
        self.shells: List[Shell] = []
        self.bombs: List[Bomb] = []
        self.fx: List[Fx] = []
        self.wave = 0
        self.score = 0
        self.kills = {"sea": 0, "land": 0, "air": 0}
        self.state = "playing"  # playing | gameover
        self.banner_t = 0.0
        self.between_t = 1.5
        self.time = 0.0
        self.cam = V(0, 0)

    # ----- ondas -----
    def spawn_wave(self):
        self.wave += 1
        n = self.wave
        for _ in range(min(3 + n, 10)):
            p = self.world.random_land_point(self.rng)
            self.enemies.append(Turret(p))
        for _ in range(min(1 + n, 6)):
            self.enemies.append(Gunboat(self._sea_spawn()))
        for _ in range(min(1 + n // 1, 5)):
            self.enemies.append(Fighter(self._air_spawn()))
        for _ in range(min(n // 2, 3)):
            self.enemies.append(Bomber(self._air_spawn()))
        self.banner_t = 2.5

    def _sea_spawn(self) -> V:
        for _ in range(200):
            p = V(self.rng.randint(80, WORLD_W - 80), self.rng.randint(80, WORLD_H - 80))
            if p.distance_to(self.player.pos) > 800 and not self.world.is_land(p, 60):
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

    # ----- atualização -----
    def update(self, dt: float, inp: Input):
        self.time += dt
        self.fx = [f for f in self.fx if not f.update(dt)]
        self.banner_t = max(0, self.banner_t - dt)
        if self.state != "playing":
            return

        pl = self.player
        pl.update(self, dt, inp)
        for e in self.enemies:
            e.update(self, dt)
        self._update_projectiles(dt)
        self._resolve_deaths()

        if pl.hp <= 0:
            pl.hp = 0
            self.state = "gameover"
            self.fx.append(Fx("boom", pl.pos, 0.9, 70))
            return

        if not self.enemies:
            self.between_t -= dt
            if self.between_t <= 0:
                if self.wave > 0:
                    pl.hp = min(pl.MAX_HP, pl.hp + 30)  # reparos entre ondas
                self.spawn_wave()
                self.between_t = 2.0

    def _update_projectiles(self, dt: float):
        pl = self.player
        alive = []
        for s in self.shells:
            if s.update(dt):
                self._shell_lands(s.target)
            else:
                alive.append(s)
        self.shells = alive

        alive = []
        for b in self.bombs:
            if b.update(dt):
                self.fx.append(Fx("boom", b.pos, 0.5, 42))
                if b.pos.distance_to(pl.pos) < 55:
                    pl.hurt(28, self, b.pos)
            else:
                alive.append(b)
        self.bombs = alive

        alive = []
        for b in self.bullets:
            if b.update(dt):
                continue
            if b.friendly:
                hit = False
                for e in self.enemies:
                    if b.pos.distance_to(e.pos) < e.radius + b.radius:
                        e.hp -= b.dmg if e.layer == "air" else b.dmg * 0.25
                        self.fx.append(Fx("flash", b.pos, 0.1, 8))
                        hit = True
                        break
                if hit:
                    continue
            else:
                if b.pos.distance_to(pl.pos) < Player.RADIUS + b.radius:
                    pl.hurt(b.dmg, self, b.pos)
                    continue
            alive.append(b)
        self.bullets = alive

    def _shell_lands(self, pos: V):
        land = self.world.is_land(pos)
        self.fx.append(Fx("boom" if land else "splash", pos, 0.6, 62 if land else 46))
        if land:
            self.fx.append(Fx("smoke", pos, 1.4, 22))
        for e in self.enemies:
            if e.layer != "air" and pos.distance_to(e.pos) < 64 + e.radius * 0.5:
                e.hp -= 48 if pos.distance_to(e.pos) < 40 else 30

    def _resolve_deaths(self):
        keep = []
        for e in self.enemies:
            if e.hp > 0:
                keep.append(e)
                continue
            self.score += e.score
            self.kills[e.layer] += 1
            big = 44 if e.layer != "air" else 34
            self.fx.append(Fx("boom", e.pos, 0.7, big))
            self.fx.append(Fx("smoke", e.pos, 1.6, 26))
        self.enemies = keep

    # ----- desenho -----
    def update_camera(self):
        self.cam = V(clamp(self.player.pos.x - W / 2, 0, WORLD_W - W),
                     clamp(self.player.pos.y - H / 2, 0, WORLD_H - H))

    def draw(self, screen: pygame.Surface, fonts):
        self.update_camera()
        cam = self.cam
        self._draw_water(screen, cam)
        screen.blit(self.world.surface, (0, 0), pygame.Rect(cam.x, cam.y, W, H))

        for f in self.fx:
            if f.kind == "wake":
                f.draw(screen, cam)
        for e in self.enemies:
            if e.layer == "land":
                e.draw(screen, cam)
        for e in self.enemies:
            if e.layer == "sea":
                e.draw(screen, cam)
        if self.state == "playing":
            self.player.draw(screen, cam)

        # sombras dos aviões e projéteis de artilharia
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
            col = (255, 232, 130) if b.friendly else (255, 120, 90)
            tail = b.pos - b.vel.normalize() * (8 if b.friendly else 6)
            pygame.draw.line(screen, col, tail - cam, b.pos - cam, 2 if b.friendly else 3)
        for e in self.enemies:
            if e.layer == "air":
                e.draw(screen, cam)
        for f in self.fx:
            if f.kind != "wake":
                f.draw(screen, cam)

        self._draw_hud(screen, fonts)

    def _draw_water(self, screen, cam):
        screen.fill(COL["water"])
        t = self.time
        gx0 = int(cam.x // 64) * 64
        gy0 = int(cam.y // 44) * 44
        for gx in range(gx0, int(cam.x) + W + 64, 64):
            for gy in range(gy0, int(cam.y) + H + 44, 44):
                ox = math.sin(t * 0.9 + gy * 0.05 + gx * 0.02) * 6
                row = (gy // 44) % 2
                x = gx + (32 if row else 0) + ox - cam.x
                y = gy - cam.y
                pygame.draw.line(screen, COL["water_light"], (x, y), (x + 14, y), 2)

    def _draw_hud(self, screen, fonts):
        f, fs, fl = fonts
        pl = self.player
        # vida
        pygame.draw.rect(screen, (20, 24, 30), (16, 16, 260, 20), border_radius=5)
        frac = pl.hp / Player.MAX_HP
        pygame.draw.rect(screen, COL["hp"] if frac > 0.35 else COL["hp_bad"],
                         (18, 18, 256 * frac, 16), border_radius=4)
        screen.blit(fs.render(f"Casco {int(pl.hp)}/{Player.MAX_HP}", True, COL["text"]), (24, 18))
        # recarga dos canhões
        rc = clamp(1 - pl.main_cd / 1.0, 0, 1)
        pygame.draw.rect(screen, (20, 24, 30), (16, 42, 260, 10), border_radius=4)
        pygame.draw.rect(screen, COL["warn"] if rc >= 1 else COL["muted"], (18, 44, 256 * rc, 6), border_radius=3)
        screen.blit(fs.render("Canhões", True, COL["muted"]), (282, 38))

        screen.blit(f.render(f"Onda {self.wave}", True, COL["text"]), (W // 2 - 40, 14))
        sc = f.render(f"Pontos {self.score}", True, COL["text"])
        screen.blit(sc, (W - sc.get_width() - 16, 14))
        k = self.kills
        screen.blit(fs.render(f"Mar {k['sea']}   Terra {k['land']}   Ar {k['air']}", True, COL["muted"]),
                    (W - 210, 44))

        # alcance e mira
        mouse = pygame.mouse.get_pos()
        pp = pl.pos - self.cam
        pygame.draw.circle(screen, (255, 255, 255), pp, Player.MAX_RANGE, 1)
        dist = V(mouse) - pp
        if dist.length() > Player.MAX_RANGE:
            dist = dist.normalize() * Player.MAX_RANGE
        tgt = pp + dist
        pygame.draw.circle(screen, COL["warn"], tgt, 14, 2)
        pygame.draw.line(screen, COL["warn"], tgt - V(20, 0), tgt + V(20, 0), 1)
        pygame.draw.line(screen, COL["warn"], tgt - V(0, 20), tgt + V(0, 20), 1)

        self._draw_minimap(screen)

        if self.banner_t > 0 and self.state == "playing":
            t = fl.render(f"ONDA {self.wave}", True, COL["warn"])
            screen.blit(t, t.get_rect(center=(W // 2, 130)))
        if self.state == "gameover":
            ov = pygame.Surface((W, H), pygame.SRCALPHA)
            ov.fill((0, 0, 0, 150))
            screen.blit(ov, (0, 0))
            t = fl.render("NAVIO AFUNDADO", True, COL["hp_bad"])
            screen.blit(t, t.get_rect(center=(W // 2, H // 2 - 30)))
            s = f.render(f"Onda {self.wave}   Pontos {self.score}   —   R para recomeçar", True, COL["text"])
            screen.blit(s, s.get_rect(center=(W // 2, H // 2 + 20)))

    def _draw_minimap(self, screen):
        mw, mh = 190, int(190 * WORLD_H / WORLD_W)
        x0, y0 = W - mw - 16, H - mh - 16
        sx, sy = mw / WORLD_W, mh / WORLD_H
        pygame.draw.rect(screen, (12, 40, 64), (x0, y0, mw, mh))
        for c, r in self.world.circles:
            pygame.draw.circle(screen, COL["grass"], (x0 + c.x * sx, y0 + c.y * sy), max(2, r * sx))
        for e in self.enemies:
            col = {"sea": (240, 90, 80), "land": (240, 160, 60), "air": (250, 230, 90)}[e.layer]
            pygame.draw.circle(screen, col, (x0 + e.pos.x * sx, y0 + e.pos.y * sy), 2)
        pygame.draw.circle(screen, (120, 220, 255), (x0 + self.player.pos.x * sx, y0 + self.player.pos.y * sy), 3)
        pygame.draw.rect(screen, (180, 200, 214), (x0, y0, mw, mh), 1)
        pygame.draw.rect(screen, (255, 255, 255),
                         (x0 + self.cam.x * sx, y0 + self.cam.y * sy, W * sx, H * sy), 1)


# ---------------------------------------------------------------------------
# Loop principal
# ---------------------------------------------------------------------------
def main():
    pygame.init()
    pygame.display.set_caption("Naval Combat — Mar, Terra e Ar")
    screen = pygame.display.set_mode((W, H))
    clock = pygame.time.Clock()
    fonts = (pygame.font.SysFont("Segoe UI", 22, bold=True),
             pygame.font.SysFont("Segoe UI", 14),
             pygame.font.SysFont("Segoe UI", 44, bold=True))
    game = Game()
    paused = False

    while True:
        dt = min(clock.tick(FPS) / 1000, 0.05)
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT or (ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE):
                pygame.quit()
                sys.exit()
            if ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_p:
                    paused = not paused
                if ev.key == pygame.K_r and game.state == "gameover":
                    game.reset()

        keys = pygame.key.get_pressed()
        mouse = pygame.mouse.get_pressed()
        inp = Input(
            throttle=(keys[pygame.K_w] or keys[pygame.K_UP]) - (keys[pygame.K_s] or keys[pygame.K_DOWN]),
            turn=(keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT]),
            aim=V(pygame.mouse.get_pos()) + game.cam,
            main=mouse[0],
            aa=mouse[2] or keys[pygame.K_SPACE],
        )
        if not paused:
            game.update(dt, inp)
        game.draw(screen, fonts)
        if paused:
            t = fonts[2].render("PAUSADO", True, COL["text"])
            screen.blit(t, t.get_rect(center=(W // 2, H // 2)))
        pygame.display.flip()


if __name__ == "__main__":
    main()
