#!/usr/bin/env python3
"""
Batalha Naval Desktop — Navios + Aeronaves
Pygame + Rede + IA (Heurística / Double DQN + PER)

Melhorias:
- Fase de posicionamento manual
- Tela de fim de jogo + reinício
- Níveis de dificuldade
- Fluxo polido vs IA
"""

from __future__ import annotations
import os
import sys
import socket
import threading
import queue
from typing import Optional, List, Tuple, Dict

import pygame
from pygame import Rect

from game_logic import Game, PlayerState, Unit, BOARD_SIZE, UNIT_DEFS
from network import GameServer, GameClient, DEFAULT_PORT
from ai import BattleshipAI
try:
    from rl_ai import RLBattleshipAI, train_self_play, MODEL_PATH
    RL_AVAILABLE = True
except ImportError:  # torch/numpy ausentes: IA RL indisponível
    RLBattleshipAI = train_self_play = None
    MODEL_PATH = os.path.join(os.path.dirname(__file__), "dqn_battleship.pt")
    RL_AVAILABLE = False
import sounds

# ============== CONSTANTES VISUAIS ==============
CELL = 36
MARGIN = 36
BOARD_PIXELS = BOARD_SIZE * CELL
PANEL_W = 300
WIN_W = MARGIN * 3 + BOARD_PIXELS * 2 + PANEL_W
WIN_H = 620

COLORS = {
    "bg": (11, 26, 42),
    "panel": (19, 47, 76),
    "cell": (26, 58, 92),
    "cell_hover": (35, 75, 115),
    "grid": (10, 21, 32),
    "ship": (84, 110, 122),
    "aircraft": (126, 87, 194),
    "fighter": (171, 71, 188),
    "text": (227, 242, 253),
    "muted": (144, 164, 174),
    "accent": (0, 188, 212),
    "hit": (239, 83, 80),
    "miss": (69, 90, 100),
    "sunk": (183, 28, 28),
    "wreck": (55, 71, 79),
    "valid": (105, 240, 174),
    "invalid": (244, 67, 54),
    "selected": (255, 235, 59),
    "button": (30, 136, 229),
    "button_hover": (21, 101, 192),
    "danger": (244, 67, 54),
    "success": (76, 175, 80),
    "preview_ok": (76, 175, 80),
    "preview_bad": (244, 67, 54),
    "reveal_yes": (0, 131, 143),
    "reveal_no": (33, 66, 100),
}

FLEET_ORDER = [
    "porta_avioes", "encouracado", "cruzador", "submarino", "destroier",
    "bombardeiro", "bombardeiro", "caca", "caca", "recon",
]

pygame.init()
sounds.init()  # efeitos procedurais (silencioso se sem áudio)
pygame.display.set_caption("Batalha Naval — Navios & Aeronaves")
screen = pygame.display.set_mode((WIN_W, WIN_H))
clock = pygame.time.Clock()
font = pygame.font.SysFont("Segoe UI", 18)
font_sm = pygame.font.SysFont("Segoe UI", 14)
font_lg = pygame.font.SysFont("Segoe UI", 24, bold=True)
font_title = pygame.font.SysFont("Segoe UI", 32, bold=True)


class Button:
    def __init__(self, rect: Rect, text: str, color=None, active=True):
        self.rect = rect
        self.text = text
        self.color = color or COLORS["button"]
        self.active = active
        self.hovered = False

    def draw(self, surf):
        col = COLORS["button_hover"] if self.hovered and self.active else self.color
        if not self.active:
            col = tuple(max(0, c // 2) for c in col)
        pygame.draw.rect(surf, col, self.rect, border_radius=8)
        label = font_sm.render(self.text, True, COLORS["text"])
        surf.blit(label, label.get_rect(center=self.rect.center))

    def handle(self, event) -> bool:
        if not self.active:
            self.hovered = False
            return False
        if event.type == pygame.MOUSEMOTION:
            self.hovered = self.rect.collidepoint(event.pos)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.rect.collidepoint(event.pos):
                return True
        return False


class App:
    def __init__(self):
        self.state = "menu"  # menu | placement | game | gameover | lobby
        self.game = Game()
        self.my_id: Optional[str] = None
        self.is_host = False
        self.vs_ai = False
        self.difficulty = "normal"  # easy | normal | hard
        self.ai: Optional[BattleshipAI] = None
        self.ai_thinking = False
        self.ai_delay = 0
        self.server: Optional[GameServer] = None
        self.client: Optional[GameClient] = None
        # Rede: mensagens do cliente vão para a fila e são processadas na thread principal
        self.inbox: "queue.Queue[dict]" = queue.Queue()
        self.srv_game: Optional[Game] = None      # estado autoritativo (só no host)
        self.srv_lock = threading.Lock()
        self.placement_sent = False
        self.menu_notice = ""
        self.logs: List[str] = []
        self.selected_fighter: Optional[str] = None
        self.valid_moves: List[Tuple[int, int]] = []
        self.attack_mode = "shot"
        self.hover_cell: Optional[Tuple[int, int]] = None
        self.own_origin = (MARGIN, MARGIN + 28)
        self.enemy_origin = (MARGIN * 2 + BOARD_PIXELS, MARGIN + 28)
        self.floating: List[dict] = []
        self.shake_timer = 0

        # Posicionamento
        self.place_queue: List[str] = []
        self.place_horizontal = True
        self.place_preview: List[Tuple[int, int]] = []
        self.place_valid = False

        # Menu
        cx = WIN_W // 2
        self.btn_easy = Button(Rect(cx - 200, 170, 120, 40), "Fácil")
        self.btn_normal = Button(Rect(cx - 60, 170, 120, 40), "Normal")
        self.btn_hard = Button(Rect(cx + 80, 170, 120, 40), "Difícil")
        self.btn_vs_ai = Button(Rect(cx - 130, 230, 260, 44), "Jogar vs IA")
        self.btn_train = Button(Rect(cx - 130, 285, 260, 40), "Treinar IA (RL)")
        self.btn_host = Button(Rect(cx - 130, 335, 260, 40), "Criar Sala (Host)")
        self.btn_join = Button(Rect(cx - 130, 385, 260, 40), "Entrar em Sala")
        self.btn_quit = Button(Rect(cx - 130, 435, 260, 40), "Sair", COLORS["danger"])
        self.training = False
        self.train_status = ""
        self.ip_input = "127.0.0.1"
        self.input_active = False

        # Jogo / placement
        self.btn_end_turn = Button(Rect(WIN_W - PANEL_W + 16, WIN_H - 70, PANEL_W - 32, 40), "Encerrar Turno")
        self.btn_rotate = Button(Rect(WIN_W - PANEL_W + 16, 200, PANEL_W - 32, 36), "Girar (R)")
        self.btn_auto_place = Button(Rect(WIN_W - PANEL_W + 16, 245, PANEL_W - 32, 36), "Auto-posicionar")
        self.btn_clear = Button(Rect(WIN_W - PANEL_W + 16, 290, PANEL_W - 32, 36), "Limpar frota")
        self.btn_ready = Button(Rect(WIN_W - PANEL_W + 16, 340, PANEL_W - 32, 40), "Pronto!", COLORS["success"])
        self.btn_restart = Button(Rect(cx - 100, WIN_H // 2 + 40, 200, 48), "Jogar de novo")
        self.btn_menu = Button(Rect(cx - 100, WIN_H // 2 + 100, 200, 44), "Menu principal")
        self.mode_buttons = {
            "shot": Button(Rect(WIN_W - PANEL_W + 16, 200, PANEL_W - 32, 34), "Tiro Normal"),
            "bomb_2x2": Button(Rect(WIN_W - PANEL_W + 16, 242, PANEL_W - 32, 34), "Bombardeio 2x2"),
            "reveal": Button(Rect(WIN_W - PANEL_W + 16, 284, PANEL_W - 32, 34), "Reconhecimento"),
        }

    # ---------- util ----------
    def log(self, msg: str):
        self.logs.insert(0, msg)
        self.logs = self.logs[:14]
        print(msg)

    def local_ip(self) -> str:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except OSError:
            return "127.0.0.1"

    # ---------- menu actions ----------
    def start_vs_ai(self):
        self.menu_notice = ""
        self.vs_ai = True
        self.is_host = True
        self.my_id = "player"
        self.game = Game()
        self.game.host_id = "player"
        self.game.guest_id = "ai"
        self.game.players["player"] = PlayerState(player_id="player")
        self.game.players["ai"] = PlayerState(player_id="ai")
        self.game.phase = "placement"
        self.ai_thinking = False
        self.selected_fighter = None
        self.valid_moves = []
        self.floating.clear()
        self.logs.clear()
        self.attack_mode = "shot"

        if self.difficulty == "hard" and RL_AVAILABLE:
            self.ai = RLBattleshipAI(player_id="ai")
            self.log("IA: Double DQN + PER (Difícil)")
        else:
            if self.difficulty == "hard":
                self.log("torch ausente: Difícil usa a IA heurística")
            self.ai = BattleshipAI(player_id="ai", difficulty=self.difficulty)
            self.log(f"IA: Heurística ({self.difficulty})")

        self.place_queue = list(FLEET_ORDER)
        self.place_horizontal = True
        self.state = "placement"
        self.log("Posicione sua frota. [R] gira. Clique no tabuleiro.")

    def start_host(self):
        self.menu_notice = ""
        self.vs_ai = False
        self.is_host = True
        self.srv_game = Game()
        self.server = GameServer(port=DEFAULT_PORT)
        self.server.on_connect = self._on_player_connect
        self.server.on_message = self._on_server_message
        self.server.on_disconnect = self._on_player_disconnect
        try:
            self.server.start()
        except OSError as e:
            self.server = None
            self.srv_game = None
            self.log(f"Não foi possível criar a sala: {e}")
            return
        self._new_client()
        self.client.connect("127.0.0.1", DEFAULT_PORT)
        self.state = "lobby"
        self.log(f"Sala na porta {DEFAULT_PORT}. IP: {self.local_ip()}")

    def start_join(self):
        self.vs_ai = False
        self.is_host = False
        self._new_client()
        if self.client.connect(self.ip_input, DEFAULT_PORT):
            self.state = "lobby"
            self.log(f"Conectado a {self.ip_input}")
        else:
            self.log("Falha ao conectar.")

    def _new_client(self):
        self.game = Game()
        self.my_id = None
        self.placement_sent = False
        self.client = GameClient()
        self.client.on_message = self.inbox.put
        self.client.on_disconnect = lambda: self.inbox.put({"type": "_disconnected"})

    def start_training(self):
        if self.training:
            return
        if not RL_AVAILABLE:
            self.log("Instale torch e numpy para treinar (pip install torch numpy)")
            return
        self.training = True
        self.train_status = "Treinando RL..."

        def _run():
            try:
                train_self_play(episodes=150, save_every=30, verbose=True)
                self.train_status = "Treino concluído!"
            except Exception as e:
                self.train_status = f"Erro: {e}"
            finally:
                self.training = False

        threading.Thread(target=_run, daemon=True).start()
        self.log("Treino RL em background...")

    def back_to_menu(self):
        if self.client:
            self.client.disconnect()
            self.client = None
        if self.server:
            self.server.stop()
            self.server = None
        self.srv_game = None
        self.vs_ai = False
        self.ai = None
        self.ai_thinking = False
        self.selected_fighter = None
        self.valid_moves = []
        self.placement_sent = False
        while not self.inbox.empty():
            self.inbox.get_nowait()
        self.state = "menu"
        self.logs.clear()
        self.floating.clear()

    def restart_game(self):
        if self.vs_ai:
            self.start_vs_ai()
        else:
            self.back_to_menu()

    # ---------- placement ----------
    def _preview_positions(self, row: int, col: int) -> List[Tuple[int, int]]:
        if not self.place_queue:
            return []
        utype = self.place_queue[0]
        size = UNIT_DEFS[utype]["size"]
        cells = []
        for i in range(size):
            r = row if self.place_horizontal else row + i
            c = col + i if self.place_horizontal else col
            cells.append((r, c))
        return cells

    def _preview_ok(self, cells: List[Tuple[int, int]]) -> bool:
        me = self.game.players.get(self.my_id)
        if not me or not cells:
            return False
        for r, c in cells:
            if not (0 <= r < BOARD_SIZE and 0 <= c < BOARD_SIZE):
                return False
            if me.board[r][c] is not None:
                return False
        return True

    def try_place_at(self, row: int, col: int):
        if not self.place_queue:
            return
        cells = self._preview_positions(row, col)
        if not self._preview_ok(cells):
            self.log("Posição inválida")
            return
        utype = self.place_queue[0]
        result = self.game.place_unit(self.my_id, utype, cells)
        if result.get("success"):
            self.place_queue.pop(0)
            name = UNIT_DEFS[utype]["name"]
            self.log(f"Posicionado: {name}")
            sounds.play("place")
            if not self.place_queue:
                self.log("Frota completa! Clique em Pronto.")
        else:
            self.log(result.get("message", "Erro ao posicionar"))

    def auto_place(self):
        """Reposiciona a frota inteira de forma aleatória."""
        self.game.clear_units(self.my_id)
        BattleshipAI(self.my_id).place_units(self.game)
        self.place_queue = self.game.remaining_to_place(self.my_id)
        self.log("Frota auto-posicionada." if not self.place_queue else "Não coube tudo, tente de novo.")
        sounds.play("place")

    def finish_placement(self):
        if self.place_queue:
            self.log("Ainda faltam unidades!")
            return
        if not self.game.fleet_complete(self.my_id):
            self.log("Frota incompleta.")
            return

        if self.vs_ai:
            self.ai.place_units(self.game)
            self.game.phase = "combat"
            self.game.current_turn = self.my_id
            self.state = "game"
            self.log("Combate iniciado! Você começa.")
            sounds.play("ready")
        else:
            if self.client and not self.placement_sent:
                me = self.game.players[self.my_id]
                self.client.send({"type": "place", "units": [
                    {"type": u.type, "positions": u.positions} for u in me.units]})
                self.placement_sent = True
                self.log("Aguardando oponente (rede)...")

    # ---------- combate vs IA ----------
    def _local_attack(self, row: int, col: int):
        val = self.game.validate_attack(self.my_id, self.attack_mode, row, col)
        if not val.get("valid"):
            self.log(val.get("reason", "Ataque inválido"))
            return
        result = self.game.execute_attack(self.my_id, val)
        self._show_attack_feedback(result, is_mine=True)
        if self.game.phase == "finished":
            self.state = "gameover"
            sounds.play("victory" if self.game.winner == self.my_id else "defeat")

    def _player_end_turn(self):
        me = self.game.players.get(self.my_id)
        if not me:
            return
        if not self.game.end_turn(self.my_id).get("success"):
            return
        self.selected_fighter = None
        self.valid_moves = []
        self.log("Turno da IA...")
        sounds.play("ai_turn")
        self.ai_thinking = True
        # Delay maior no fácil (parece mais humana), menor no difícil
        self.ai_delay = {"easy": 55, "normal": 40, "hard": 25}.get(self.difficulty, 40)

    def _process_ai_turn(self):
        if not self.ai_thinking:
            return
        self.ai_delay -= 1
        if self.ai_delay > 0:
            return
        if not self.ai:
            self.ai_thinking = False
            return

        # Easy: às vezes erra de propósito (epsilon extra na escolha)
        events = self.ai.take_turn(self.game)
        for ev in events:
            if ev["type"] == "move":
                self.log("IA moveu um caça")
            elif ev["type"] == "attack":
                self._show_attack_feedback(ev, is_mine=False)
            elif ev["type"] == "end_turn":
                self.log("Seu turno!")
                sounds.play("your_turn")

        self.ai_thinking = False
        if self.game.phase == "finished":
            self.state = "gameover"
            sounds.play("victory" if self.game.winner == self.my_id else "defeat")

    def _show_attack_feedback(self, result: dict, is_mine: bool):
        me = self.game.players.get(self.my_id)
        if not me:
            return
        # Som prioritário: sunk > hit > reveal > miss
        kinds = {r["result"] for r in result.get("results", [])}
        if "sunk" in kinds:
            sounds.play("sunk")
        elif "hit" in kinds:
            sounds.play("hit")
        elif "revealed" in kinds:
            sounds.play("reveal")
        elif "miss" in kinds:
            sounds.play("miss")

        who = "IA" if self.vs_ai else "Oponente"
        for r in result.get("results", []):
            row, col, res = r["row"], r["col"], r["result"]
            if is_mine:
                label = {"miss": "MISS", "hit": "HIT!", "sunk": "SUNK!", "revealed": "?"}.get(res, "")
                self.floating.append({
                    "text": label, "row": row, "col": col, "timer": 55,
                    "board": "enemy", "color": COLORS.get(res, COLORS["text"])
                })
                if res == "miss":
                    self.log(f"Água ({row},{col})")
                elif res == "hit":
                    self.log(f"Acerto ({row},{col})!")
                elif res == "sunk":
                    self.log(f"Afundou em ({row},{col})!")
            else:
                if res in ("hit", "sunk"):
                    cell = me.board[row][col]
                    if cell and res == "sunk":
                        cell["sunk"] = True
                    self.shake_timer = 18
                    self.floating.append({
                        "text": "HIT!" if res == "hit" else "SUNK!",
                        "row": row, "col": col, "timer": 55,
                        "board": "own", "color": COLORS["hit"]
                    })
                    self.log(f"{who} {'acertou' if res == 'hit' else 'AFUNDOU'} seu {r.get('type', '?')}!")
                elif res == "miss":
                    self.log(f"{who} errou ({row},{col})")
        for s in result.get("newly_sunk", []):
            name = s.get("name", s.get("type", "?"))
            self.log(f"{'Você afundou' if is_mine else who + ' afundou seu'} {name}!")

    # ---------- rede: lado servidor (host) ----------
    # Roda nas threads de rede; só toca em self.srv_game (protegido por srv_lock)
    def _on_player_connect(self, player_id: str):
        with self.srv_lock:
            g = self.srv_game
            if not g:
                return
            g.players[player_id] = PlayerState(player_id=player_id)
            if g.host_id is None:
                g.host_id = player_id
                role = "host"
            else:
                g.guest_id = player_id
                role = "guest"
            both = g.guest_id is not None
            host_id, guest_id = g.host_id, g.guest_id
        self.server.send_to(player_id, {"type": "welcome", "player_id": player_id, "role": role})
        if both:
            with self.srv_lock:
                g.phase = "placement"
            self.server.broadcast({"type": "both_connected", "host_id": host_id, "guest_id": guest_id})

    def _on_player_disconnect(self, player_id: str):
        self.server.broadcast({"type": "opponent_left"}, exclude=player_id)

    def _srv_error(self, player_id: str, text: str):
        self.server.send_to(player_id, {"type": "error", "message": text})

    def _on_server_message(self, player_id: str, msg: dict):
        t = msg.get("type")
        with self.srv_lock:
            g = self.srv_game
            if not g or player_id not in g.players:
                return
            if t == "place":
                self._srv_place(g, player_id, msg)
            elif t == "move_fighter":
                result = g.move_fighter(player_id, msg.get("unit_id"), int(msg.get("row", -1)), int(msg.get("col", -1)))
                self.server.send_to(player_id, {"type": "move_result", **result})
            elif t == "attack":
                self._srv_attack(g, player_id, msg)
            elif t == "end_turn":
                result = g.end_turn(player_id)
                if result.get("success"):
                    self.server.broadcast({"type": "turn_changed", "current_turn": result["current_turn"]})
                else:
                    self._srv_error(player_id, result.get("message", "Erro"))

    def _srv_place(self, g: Game, player_id: str, msg: dict):
        if g.phase != "placement":
            return self._srv_error(player_id, "Não está na fase de posicionamento")
        g.clear_units(player_id)
        for u in msg.get("units", []):
            r = g.place_unit(player_id, u.get("type"), [tuple(p) for p in u.get("positions", [])])
            if not r.get("success"):
                g.clear_units(player_id)
                return self._srv_error(player_id, f"Frota inválida: {r.get('message')}")
        if len(g.players[player_id].units) != len(FLEET_ORDER) or not g.fleet_complete(player_id):
            g.clear_units(player_id)
            return self._srv_error(player_id, "Frota incompleta")
        g.players[player_id].ready = True
        self.server.send_to(player_id, {"type": "placed"})
        if g.guest_id and all(p.ready for p in g.players.values()) and len(g.players) == 2:
            g.phase = "combat"
            g.current_turn = g.host_id
            self.server.broadcast({"type": "start", "current_turn": g.current_turn})

    def _srv_attack(self, g: Game, player_id: str, msg: dict):
        val = g.validate_attack(player_id, msg.get("attack_type"), int(msg.get("row", -1)), int(msg.get("col", -1)))
        if not val.get("valid"):
            return self._srv_error(player_id, val.get("reason", "Ataque inválido"))
        result = g.execute_attack(player_id, val)
        self.server.send_to(player_id, {"type": "attack_result", **result})
        other = g.guest_id if player_id == g.host_id else g.host_id
        if result["attack_type"] == "reveal":
            self.server.send_to(other, {"type": "under_attack", "attack_type": "reveal", "results": [],
                                        "newly_sunk": [], "winner": None})
        else:
            self.server.send_to(other, {"type": "under_attack", **result})
        if result.get("winner"):
            self.server.broadcast({"type": "game_over", "winner": result["winner"]})

    # ---------- rede: lado cliente (thread principal, via inbox) ----------
    def _drain_inbox(self):
        while True:
            try:
                msg = self.inbox.get_nowait()
            except queue.Empty:
                return
            self._on_client_message(msg)

    def _on_client_message(self, msg: dict):
        t = msg.get("type")
        me = self.game.players.get(self.my_id) if self.my_id else None
        if t == "welcome":
            self.my_id = msg["player_id"]
            self.game.players[self.my_id] = PlayerState(player_id=self.my_id)
            self.log(f"Você é {msg['role']}")
        elif t == "both_connected":
            self.game.host_id = msg["host_id"]
            self.game.guest_id = msg["guest_id"]
            self.game.phase = "placement"
            self.place_queue = list(FLEET_ORDER)
            self.state = "placement"
            self.log("Posicione sua frota!")
        elif t == "start":
            self.game.phase = "combat"
            self.game.current_turn = msg["current_turn"]
            self.state = "game"
            self.log("Combate iniciado! " + ("Você começa." if self.game.current_turn == self.my_id else "Oponente começa."))
            sounds.play("ready")
        elif t == "move_result":
            if msg.get("success") and me:
                unit_id = msg["unit_id"]
                self.game.move_fighter(self.my_id, unit_id, *msg["to"])
                self.log(msg.get("message", "Movido"))
                self.selected_fighter = None
                self.valid_moves = []
            else:
                self.log(msg.get("message", "Erro"))
        elif t == "attack_result":
            self.game.apply_attack_result(self.my_id, msg)
            self._show_attack_feedback(msg, is_mine=True)
        elif t == "under_attack":
            self.game.apply_incoming_result(self.my_id, msg)
            self._show_attack_feedback(msg, is_mine=False)
        elif t == "turn_changed":
            self.game.current_turn = msg["current_turn"]
            mine = self.game.current_turn == self.my_id
            if mine and me:
                me.fighters_moved.clear()
                me.has_attacked = False
            self.selected_fighter = None
            self.valid_moves = []
            self.log("Seu turno!" if mine else "Turno do oponente")
            if mine:
                sounds.play("your_turn")
        elif t == "game_over":
            self.game.winner = msg["winner"]
            self.game.phase = "finished"
            self.state = "gameover"
            sounds.play("victory" if msg["winner"] == self.my_id else "defeat")
        elif t == "opponent_left":
            if self.state != "gameover":
                self.back_to_menu()
                self.menu_notice = "O oponente desconectou."
        elif t == "_disconnected":
            if self.state not in ("menu", "gameover"):
                self.back_to_menu()
                self.menu_notice = "Conexão perdida."
        elif t == "error":
            self.log(msg.get("message", "Erro"))
            if msg.get("message") == "Sala cheia":
                self.back_to_menu()
                self.menu_notice = "Sala cheia."

    # ---------- input ----------
    def handle_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.quit()
                return

            # Tecla M: liga/desliga som
            typing = self.state == "menu" and self.input_active
            if event.type == pygame.KEYDOWN and event.key == pygame.K_m and not typing:
                new_state = not sounds.is_enabled()
                sounds.set_enabled(new_state)
                self.log("Som ligado (M)" if new_state else "Som desligado (M)")

            if self.state == "menu":
                for diff, btn in [("easy", self.btn_easy), ("normal", self.btn_normal), ("hard", self.btn_hard)]:
                    if btn.handle(event):
                        self.difficulty = diff
                        self.log(f"Dificuldade: {diff}")
                if self.btn_vs_ai.handle(event):
                    self.start_vs_ai()
                if self.btn_train.handle(event):
                    self.start_training()
                if self.btn_host.handle(event):
                    self.start_host()
                if self.btn_join.handle(event):
                    self.input_active = True
                if self.btn_quit.handle(event):
                    self.quit()
                if event.type == pygame.KEYDOWN and self.input_active:
                    if event.key == pygame.K_RETURN:
                        self.input_active = False
                        self.start_join()
                    elif event.key == pygame.K_BACKSPACE:
                        self.ip_input = self.ip_input[:-1]
                    elif event.unicode.isprintable() and len(self.ip_input) < 20:
                        self.ip_input += event.unicode

            elif self.state == "lobby":
                if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                    self.back_to_menu()

            elif self.state == "placement":
                if self.placement_sent:
                    continue
                if event.type == pygame.KEYDOWN and event.key == pygame.K_r:
                    self.place_horizontal = not self.place_horizontal
                if self.btn_rotate.handle(event):
                    self.place_horizontal = not self.place_horizontal
                if self.btn_auto_place.handle(event):
                    self.auto_place()
                if self.btn_clear.handle(event):
                    self.game.clear_units(self.my_id)
                    self.place_queue = list(FLEET_ORDER)
                    self.log("Frota limpa.")
                if self.btn_ready.handle(event) and self.btn_ready.active:
                    self.finish_placement()
                if event.type == pygame.MOUSEMOTION:
                    cell = self._pos_to_cell(event.pos, self.own_origin)
                    if cell:
                        self.place_preview = self._preview_positions(*cell)
                        self.place_valid = self._preview_ok(self.place_preview)
                    else:
                        self.place_preview = []
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    cell = self._pos_to_cell(event.pos, self.own_origin)
                    if cell:
                        self.try_place_at(*cell)

            elif self.state == "game":
                if self.vs_ai and self.ai_thinking:
                    continue
                if event.type == pygame.MOUSEMOTION:
                    self.hover_cell = self._pos_to_cell(event.pos, self.enemy_origin)
                for mode, btn in self.mode_buttons.items():
                    if btn.handle(event):
                        self.attack_mode = mode
                        self.log(f"Modo: {btn.text}")
                if self.btn_end_turn.handle(event):
                    if self.vs_ai:
                        self._player_end_turn()
                    elif self.client:
                        self.client.send({"type": "end_turn"})
                if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    self._handle_click(event.pos)

            elif self.state == "gameover":
                if self.btn_restart.handle(event):
                    self.restart_game()
                if self.btn_menu.handle(event):
                    self.back_to_menu()

    def _handle_click(self, pos):
        if self.game.current_turn != self.my_id:
            return
        cell = self._pos_to_cell(pos, self.own_origin)
        me = self.game.players.get(self.my_id)
        if cell and me:
            row, col = cell
            content = me.board[row][col]
            if content and content.get("type") == "caca" and not content.get("sunk"):
                self.selected_fighter = content["unit_id"]
                self.valid_moves = self.game.get_valid_moves(self.my_id, self.selected_fighter)
                return
            if self.selected_fighter and (row, col) in self.valid_moves:
                if self.vs_ai:
                    result = self.game.move_fighter(self.my_id, self.selected_fighter, row, col)
                    self.log(result.get("message", ""))
                    self.selected_fighter = None
                    self.valid_moves = []
                elif self.client:
                    self.client.send({"type": "move_fighter", "unit_id": self.selected_fighter, "row": row, "col": col})
                return

        cell = self._pos_to_cell(pos, self.enemy_origin)
        if cell:
            row, col = cell
            if self.vs_ai:
                self._local_attack(row, col)
            elif self.client:
                if self.attack_mode == "shot" and me and me.shots[row][col] is not None:
                    self.log("Já atacou esta célula")
                    return
                self.client.send({"type": "attack", "attack_type": self.attack_mode, "row": row, "col": col})

    def _pos_to_cell(self, pos, origin) -> Optional[Tuple[int, int]]:
        ox, oy = origin
        x, y = pos
        if ox <= x < ox + BOARD_PIXELS and oy <= y < oy + BOARD_PIXELS:
            return ((y - oy) // CELL, (x - ox) // CELL)
        return None

    # ---------- draw ----------
    def draw(self):
        screen.fill(COLORS["bg"])
        if self.state == "menu":
            self._draw_menu()
        elif self.state == "lobby":
            self._draw_lobby()
        elif self.state == "placement":
            self._draw_placement()
        elif self.state == "game":
            self._draw_game()
        elif self.state == "gameover":
            self._draw_game()
            self._draw_gameover()
        pygame.display.flip()

    def _draw_menu(self):
        t = font_title.render("Batalha Naval", True, COLORS["text"])
        screen.blit(t, t.get_rect(center=(WIN_W // 2, 70)))
        s = font.render("Navios + Aeronaves  •  Desktop", True, COLORS["muted"])
        screen.blit(s, s.get_rect(center=(WIN_W // 2, 115)))
        d = font_sm.render("Dificuldade:", True, COLORS["muted"])
        screen.blit(d, (WIN_W // 2 - 200, 148))
        for diff, btn in [("easy", self.btn_easy), ("normal", self.btn_normal), ("hard", self.btn_hard)]:
            btn.color = COLORS["accent"] if self.difficulty == diff else COLORS["button"]
            btn.draw(screen)
        self.btn_vs_ai.draw(screen)
        self.btn_train.draw(screen)
        self.btn_host.draw(screen)
        self.btn_join.draw(screen)
        self.btn_quit.draw(screen)
        model = "Modelo RL: OK" if os.path.exists(MODEL_PATH) else "Modelo RL: não treinado"
        screen.blit(font_sm.render(model, True, COLORS["accent"] if os.path.exists(MODEL_PATH) else COLORS["muted"]),
                    (WIN_W // 2 - 80, 490))
        if self.train_status:
            screen.blit(font_sm.render(self.train_status, True, COLORS["success"]), (WIN_W // 2 - 80, 512))
        if self.menu_notice:
            n = font_sm.render(self.menu_notice, True, COLORS["danger"])
            screen.blit(n, n.get_rect(center=(WIN_W // 2, 575)))
        if self.input_active or self.ip_input != "127.0.0.1":
            screen.blit(font.render(f"IP: {self.ip_input}{'|' if self.input_active else ''}", True, COLORS["accent"]),
                        (WIN_W // 2 - 80, 540))

    def _draw_lobby(self):
        t = font_lg.render("Aguardando oponente...", True, COLORS["text"])
        screen.blit(t, t.get_rect(center=(WIN_W // 2, WIN_H // 2 - 20)))
        if self.is_host:
            info = font.render(f"IP: {self.local_ip()}  Porta: {DEFAULT_PORT}", True, COLORS["muted"])
            screen.blit(info, info.get_rect(center=(WIN_W // 2, WIN_H // 2 + 20)))
        esc = font_sm.render("ESC para cancelar", True, COLORS["muted"])
        screen.blit(esc, esc.get_rect(center=(WIN_W // 2, WIN_H // 2 + 60)))

    def _draw_placement(self):
        me = self.game.players.get(self.my_id)
        screen.blit(font.render("Posicione sua frota", True, COLORS["text"]), (self.own_origin[0], 8))
        self._draw_board(self.own_origin[0], self.own_origin[1], me, is_own=True, show_preview=True)
        # Painel
        pygame.draw.rect(screen, COLORS["panel"], Rect(WIN_W - PANEL_W, 0, PANEL_W, WIN_H))
        y = 20
        screen.blit(font.render("Próxima unidade:", True, COLORS["muted"]), (WIN_W - PANEL_W + 16, y))
        if self.place_queue:
            ut = self.place_queue[0]
            name = UNIT_DEFS[ut]["name"]
            size = UNIT_DEFS[ut]["size"]
            screen.blit(font_lg.render(f"{name} ({size})", True, COLORS["accent"]), (WIN_W - PANEL_W + 16, y + 28))
            orient = "Horizontal" if self.place_horizontal else "Vertical"
            screen.blit(font_sm.render(f"Orientação: {orient}", True, COLORS["text"]), (WIN_W - PANEL_W + 16, y + 60))
        else:
            screen.blit(font_lg.render("Frota completa!", True, COLORS["success"]), (WIN_W - PANEL_W + 16, y + 28))
        self.btn_rotate.draw(screen)
        self.btn_auto_place.draw(screen)
        self.btn_clear.draw(screen)
        self.btn_ready.active = len(self.place_queue) == 0 and not self.placement_sent
        self.btn_ready.text = "Aguardando oponente..." if self.placement_sent else "Pronto!"
        self.btn_ready.draw(screen)
        # Lista restante
        screen.blit(font_sm.render("Restante:", True, COLORS["muted"]), (WIN_W - PANEL_W + 16, 400))
        yy = 422
        for ut in self.place_queue[:8]:
            screen.blit(font_sm.render(f"• {UNIT_DEFS[ut]['name']}", True, COLORS["text"]), (WIN_W - PANEL_W + 20, yy))
            yy += 18
        self._draw_log_panel(480)

    def _draw_game(self):
        me = self.game.players.get(self.my_id)
        screen.blit(font.render("Seu Tabuleiro", True, COLORS["text"]), (self.own_origin[0], 8))
        screen.blit(font.render("Tabuleiro Inimigo", True, COLORS["text"]), (self.enemy_origin[0], 8))
        ox = (4 if self.shake_timer % 4 < 2 else -4) if self.shake_timer > 0 else 0
        self._draw_board(self.own_origin[0] + ox, self.own_origin[1], me, is_own=True)
        self._draw_board(self.enemy_origin[0], self.enemy_origin[1], me, is_own=False)
        if self.shake_timer > 0:
            self.shake_timer -= 1

        pygame.draw.rect(screen, COLORS["panel"], Rect(WIN_W - PANEL_W, 0, PANEL_W, WIN_H))
        turn = "SEU TURNO" if self.game.current_turn == self.my_id else ("IA pensando..." if self.ai_thinking else "Turno oponente")
        col = COLORS["accent"] if self.game.current_turn == self.my_id else COLORS["muted"]
        screen.blit(font_lg.render(turn, True, col), (WIN_W - PANEL_W + 16, 16))
        screen.blit(font_sm.render(f"Modo: {self.attack_mode}", True, COLORS["muted"]), (WIN_W - PANEL_W + 16, 55))
        screen.blit(font_sm.render("Ataque:", True, COLORS["muted"]), (WIN_W - PANEL_W + 16, 170))
        for mode, btn in self.mode_buttons.items():
            btn.color = COLORS["accent"] if mode == self.attack_mode else COLORS["button"]
            btn.draw(screen)
        self.btn_end_turn.active = (
            self.game.phase == "combat"
            and self.game.current_turn == self.my_id
            and not self.ai_thinking
        )
        self.btn_end_turn.draw(screen)
        self._draw_log_panel(340)
        self._draw_floating()

    def _draw_gameover(self):
        overlay = pygame.Surface((WIN_W, WIN_H), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 160))
        screen.blit(overlay, (0, 0))
        won = self.game.winner == self.my_id
        msg = "VOCÊ VENCEU!" if won else "VOCÊ PERDEU"
        col = COLORS["success"] if won else COLORS["danger"]
        t = font_title.render(msg, True, col)
        screen.blit(t, t.get_rect(center=(WIN_W // 2, WIN_H // 2 - 30)))
        self.btn_restart.draw(screen)
        self.btn_menu.draw(screen)

    def _draw_log_panel(self, y0: int):
        screen.blit(font_sm.render("Log:", True, COLORS["muted"]), (WIN_W - PANEL_W + 16, y0))
        y = y0 + 22
        for line in self.logs[:10]:
            screen.blit(font_sm.render(line[:38], True, COLORS["muted"]), (WIN_W - PANEL_W + 16, y))
            y += 18

    def _draw_board(self, ox, oy, me: Optional[PlayerState], is_own: bool, show_preview: bool = False):
        pygame.draw.rect(screen, COLORS["grid"], (ox - 2, oy - 2, BOARD_PIXELS + 4, BOARD_PIXELS + 4))
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                rect = Rect(ox + c * CELL, oy + r * CELL, CELL - 1, CELL - 1)
                color = COLORS["cell"]
                content = me.board[r][c] if me and is_own else None
                shot = me.shots[r][c] if me and not is_own else None

                if is_own and content:
                    if content.get("sunk"):
                        color = COLORS["wreck"]
                    elif content["type"] == "caca":
                        color = COLORS["fighter"]
                    elif content["type"] in ("bombardeiro", "recon"):
                        color = COLORS["aircraft"]
                    else:
                        color = COLORS["ship"]
                elif not is_own and me and not shot and (r, c) in me.reveals:
                    color = COLORS["reveal_yes"] if me.reveals[(r, c)].get("has_unit") else COLORS["reveal_no"]
                elif not is_own and shot:
                    color = {
                        "miss": COLORS["miss"], "hit": COLORS["hit"],
                        "sunk": COLORS["sunk"], "revealed": COLORS["accent"],
                    }.get(shot["result"], COLORS["cell"])

                if is_own and (r, c) in self.valid_moves:
                    color = COLORS["valid"]
                if not is_own and self.hover_cell and self.attack_mode == "bomb_2x2":
                    hr, hc = self.hover_cell
                    if hr <= r < hr + 2 and hc <= c < hc + 2:
                        color = COLORS["hit"]

                # Preview de posicionamento
                if show_preview and (r, c) in self.place_preview:
                    color = COLORS["preview_ok"] if self.place_valid else COLORS["preview_bad"]

                if is_own and content and content.get("unit_id") == self.selected_fighter:
                    pygame.draw.rect(screen, COLORS["selected"], rect.inflate(3, 3), border_radius=4)

                pygame.draw.rect(screen, color, rect, border_radius=3)

                if is_own and content and not content.get("sunk"):
                    icon = {"caca": "A", "bombardeiro": "B", "recon": "R"}.get(content["type"], "■" if UNIT_DEFS.get(content["type"], {}).get("type") == "ship" else "")
                    if icon:
                        t = font_sm.render(icon, True, COLORS["text"])
                        screen.blit(t, t.get_rect(center=rect.center))
                elif not is_own and me and not shot and (r, c) in me.reveals:
                    info = me.reveals[(r, c)]
                    sym = "~"
                    if info.get("has_unit"):
                        sym = {"caca": "A", "bombardeiro": "B", "recon": "R"}.get(info.get("type"), "S")
                    t = font_sm.render(sym, True, COLORS["text"])
                    screen.blit(t, t.get_rect(center=rect.center))
                elif not is_own and shot:
                    sym = {"miss": "·", "hit": "X", "sunk": "#", "revealed": "?"}.get(shot["result"], "")
                    t = font_sm.render(sym, True, COLORS["text"])
                    screen.blit(t, t.get_rect(center=rect.center))

    def _draw_floating(self):
        remain = []
        for f in self.floating:
            f["timer"] -= 1
            if f["timer"] <= 0:
                continue
            origin = self.own_origin if f["board"] == "own" else self.enemy_origin
            x = origin[0] + f["col"] * CELL + CELL // 2
            y = origin[1] + f["row"] * CELL + CELL // 2 - (50 - f["timer"])
            txt = font.render(f["text"], True, f["color"])
            screen.blit(txt, txt.get_rect(center=(x, y)))
            remain.append(f)
        self.floating = remain

    def quit(self):
        if self.client:
            self.client.disconnect()
        if self.server:
            self.server.stop()
        pygame.quit()
        sys.exit()

    def run(self):
        while True:
            self.handle_events()
            self._drain_inbox()
            if self.vs_ai and self.state == "game":
                self._process_ai_turn()
            self.draw()
            clock.tick(60)


if __name__ == "__main__":
    App().run()
