"""
Lógica pura do jogo Batalha Naval (navios + aeronaves).
Independente de UI e de rede.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Set
import random

BOARD_SIZE = 12

# Tipos de unidade
UNIT_DEFS = {
    "porta_avioes": {"name": "Porta-Aviões", "size": 5, "type": "ship", "max": 1},
    "encouracado":  {"name": "Encouraçado",  "size": 4, "type": "ship", "max": 1},
    "cruzador":     {"name": "Cruzador",     "size": 3, "type": "ship", "max": 1},
    "submarino":    {"name": "Submarino",    "size": 3, "type": "ship", "max": 1},
    "destroier":    {"name": "Destróier",    "size": 2, "type": "ship", "max": 1},
    "bombardeiro":  {"name": "Bombardeiro",  "size": 1, "type": "aircraft", "max": 2, "special": "bomb_2x2"},
    "caca":         {"name": "Caça",         "size": 1, "type": "aircraft", "max": 2, "special": "move"},
    "recon":        {"name": "Reconhecimento", "size": 1, "type": "aircraft", "max": 1, "special": "reveal"},
}


@dataclass
class Unit:
    unit_id: str
    type: str
    size: int
    positions: List[Tuple[int, int]]  # (row, col)
    hits: int = 0

    @property
    def is_sunk(self) -> bool:
        return self.hits >= self.size

    @property
    def name(self) -> str:
        return UNIT_DEFS.get(self.type, {}).get("name", self.type)


@dataclass
class PlayerState:
    player_id: str
    board: List[List[Optional[dict]]] = field(default_factory=lambda: [[None]*BOARD_SIZE for _ in range(BOARD_SIZE)])
    shots: List[List[Optional[dict]]] = field(default_factory=lambda: [[None]*BOARD_SIZE for _ in range(BOARD_SIZE)])
    # Informação obtida por reconhecimento (não consome a célula para tiros)
    reveals: Dict[Tuple[int, int], dict] = field(default_factory=dict)
    units: List[Unit] = field(default_factory=list)
    fighters_moved: Set[str] = field(default_factory=set)
    has_attacked: bool = False
    ready: bool = False


class Game:
    def __init__(self):
        self.players: Dict[str, PlayerState] = {}
        self.phase: str = "waiting"          # waiting | placement | combat | finished
        self.current_turn: Optional[str] = None
        self.winner: Optional[str] = None
        self.host_id: Optional[str] = None
        self.guest_id: Optional[str] = None

    # ---------- Utilidades ----------
    def is_valid(self, row: int, col: int) -> bool:
        return 0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE

    def get_adjacent(self, row: int, col: int) -> List[Tuple[int, int]]:
        dirs = [(-1, 0), (1, 0), (0, -1), (0, 1)]
        return [(row+dr, col+dc) for dr, dc in dirs if self.is_valid(row+dr, col+dc)]

    def find_unit(self, player: PlayerState, unit_id: str) -> Optional[Unit]:
        for u in player.units:
            if u.unit_id == unit_id:
                return u
        return None

    def cell_empty(self, board, row, col) -> bool:
        return board[row][col] is None

    # ---------- Validação de colisão (movimento de caça) ----------
    def validate_collision(self, player: PlayerState, target_row: int, target_col: int, moving_unit_id: str) -> Tuple[bool, str]:
        if not self.is_valid(target_row, target_col):
            return False, "Posição fora do tabuleiro"

        cell = player.board[target_row][target_col]
        if cell is None:
            return True, ""
        if cell.get("unit_id") == moving_unit_id:
            return True, ""
        return False, f"Célula ocupada por {cell.get('type', 'unidade')}"

    # ---------- Movimento de Caça ----------
    def move_fighter(self, player_id: str, unit_id: str, target_row: int, target_col: int) -> dict:
        if self.phase != "combat":
            return {"success": False, "message": "Só é possível mover na fase de combate"}
        if self.current_turn != player_id:
            return {"success": False, "message": "Não é o seu turno"}

        player = self.players.get(player_id)
        if not player:
            return {"success": False, "message": "Jogador não encontrado"}

        if unit_id in player.fighters_moved:
            return {"success": False, "message": "Este caça já se moveu neste turno"}

        unit = self.find_unit(player, unit_id)
        if not unit:
            return {"success": False, "message": "Unidade não encontrada"}
        if unit.type != "caca":
            return {"success": False, "message": "Apenas caças podem se mover"}
        if unit.is_sunk:
            return {"success": False, "message": "Este caça já foi abatido"}

        from_row, from_col = unit.positions[0]
        dist = abs(target_row - from_row) + abs(target_col - from_col)
        if dist != 1:
            return {"success": False, "message": "Caças só podem se mover 1 casa ortogonal"}

        ok, reason = self.validate_collision(player, target_row, target_col, unit_id)
        if not ok:
            return {"success": False, "message": reason}

        # Executa movimento
        player.board[from_row][from_col] = None
        player.board[target_row][target_col] = {
            "unit_id": unit.unit_id,
            "type": unit.type,
            "owner": player_id
        }
        unit.positions = [(target_row, target_col)]
        player.fighters_moved.add(unit_id)

        return {
            "success": True,
            "message": f"Caça movido de ({from_row},{from_col}) para ({target_row},{target_col})",
            "from": (from_row, from_col),
            "to": (target_row, target_col),
            "unit_id": unit_id
        }

    def get_valid_moves(self, player_id: str, unit_id: str) -> List[Tuple[int, int]]:
        player = self.players.get(player_id)
        if not player:
            return []
        unit = self.find_unit(player, unit_id)
        if not unit or unit.type != "caca" or unit.is_sunk:
            return []
        if unit_id in player.fighters_moved:
            return []

        from_row, from_col = unit.positions[0]
        valid = []
        for r, c in self.get_adjacent(from_row, from_col):
            ok, _ = self.validate_collision(player, r, c, unit_id)
            if ok:
                valid.append((r, c))
        return valid

    # ---------- Validação de ataque ----------
    def validate_attack(self, player_id: str, attack_type: str, target_row: int, target_col: int) -> dict:
        if self.phase != "combat":
            return {"valid": False, "reason": "Só é possível atacar na fase de combate"}
        if self.current_turn != player_id:
            return {"valid": False, "reason": "Não é o seu turno"}

        player = self.players.get(player_id)
        if not player:
            return {"valid": False, "reason": "Jogador não encontrado"}
        if player.has_attacked:
            return {"valid": False, "reason": "Você já atacou neste turno"}

        if attack_type == "shot":
            return self._validate_normal_shot(player, target_row, target_col)
        if attack_type == "bomb_2x2":
            return self._validate_bomb(player, target_row, target_col)
        if attack_type == "reveal":
            return self._validate_reveal(player, target_row, target_col)
        return {"valid": False, "reason": "Tipo de ataque inválido"}

    def _validate_normal_shot(self, player: PlayerState, row: int, col: int) -> dict:
        if not self.is_valid(row, col):
            return {"valid": False, "reason": "Posição fora do tabuleiro"}
        if player.shots[row][col] is not None:
            return {"valid": False, "reason": "Você já atirou nesta célula"}
        return {"valid": True, "attack_type": "shot", "cells": [(row, col)]}

    def _validate_bomb(self, player: PlayerState, start_row: int, start_col: int) -> dict:
        has_bomber = any(u.type == "bombardeiro" and not u.is_sunk for u in player.units)
        if not has_bomber:
            return {"valid": False, "reason": "Você não possui Bombardeiro vivo"}

        cells = []
        for dr in range(2):
            for dc in range(2):
                r, c = start_row + dr, start_col + dc
                if not self.is_valid(r, c):
                    return {"valid": False, "reason": "Área do bombardeio sai do tabuleiro"}
                if player.shots[r][c] is not None:
                    return {"valid": False, "reason": f"Célula ({r},{c}) já foi atacada"}
                cells.append((r, c))
        return {"valid": True, "attack_type": "bomb_2x2", "cells": cells}

    def _validate_reveal(self, player: PlayerState, row: int, col: int) -> dict:
        has_recon = any(u.type == "recon" and not u.is_sunk for u in player.units)
        if not has_recon:
            return {"valid": False, "reason": "Você não possui Reconhecimento vivo"}
        if not self.is_valid(row, col):
            return {"valid": False, "reason": "Posição fora do tabuleiro"}

        adjacent = self.get_adjacent(row, col)
        random.shuffle(adjacent)
        cells = [(row, col)] + adjacent[:2]
        return {"valid": True, "attack_type": "reveal", "cells": cells}

    # ---------- Execução de ataque + afundamento ----------
    def execute_attack(self, attacker_id: str, validation: dict) -> dict:
        attacker = self.players[attacker_id]
        defender_id = self.guest_id if attacker_id == self.host_id else self.host_id
        defender = self.players.get(defender_id)
        if not defender:
            return {"success": False, "message": "Defensor não encontrado"}

        results = []
        units_hit: Dict[str, Unit] = {}

        for row, col in validation["cells"]:
            if validation["attack_type"] == "reveal":
                content = defender.board[row][col]
                revealed = {"has_unit": content is not None}
                if content:
                    revealed["type"] = content["type"]
                    revealed["unit_id"] = content["unit_id"]
                attacker.reveals[(row, col)] = revealed
                results.append({"row": row, "col": col, "result": "revealed", **revealed})
                continue

            content = defender.board[row][col]
            if not content:
                attacker.shots[row][col] = {"result": "miss"}
                results.append({"row": row, "col": col, "result": "miss"})
                continue

            unit = self.find_unit(defender, content["unit_id"])
            if not unit or unit.is_sunk:
                attacker.shots[row][col] = {"result": "miss"}
                results.append({"row": row, "col": col, "result": "miss"})
                continue

            unit.hits += 1
            units_hit[unit.unit_id] = unit
            attacker.shots[row][col] = {"result": "hit", "unit_id": unit.unit_id, "type": unit.type}
            results.append({
                "row": row, "col": col, "result": "hit",
                "unit_id": unit.unit_id, "type": unit.type,
                "hits": unit.hits, "size": unit.size
            })

        # Pós-processamento de afundamento
        newly_sunk = []
        for unit in units_hit.values():
            if unit.is_sunk:
                newly_sunk.append({"unit_id": unit.unit_id, "type": unit.type, "name": unit.name})
                for r, c in unit.positions:
                    if defender.board[r][c]:
                        defender.board[r][c]["sunk"] = True
                for res in results:
                    if res.get("unit_id") == unit.unit_id and res["result"] == "hit":
                        res["result"] = "sunk"
                # Todos os acertos anteriores nesta unidade também viram 'sunk'
                for row in attacker.shots:
                    for shot in row:
                        if shot and shot.get("unit_id") == unit.unit_id:
                            shot["result"] = "sunk"

        attacker.has_attacked = True

        # Condição de vitória
        defender_alive = any(not u.is_sunk for u in defender.units)
        if not defender_alive:
            self.phase = "finished"
            self.winner = attacker_id

        return {
            "success": True,
            "attack_type": validation["attack_type"],
            "results": results,
            "newly_sunk": newly_sunk,
            "winner": self.winner
        }

    # ---------- Aplicação de resultados no lado cliente (rede) ----------
    def apply_attack_result(self, player_id: str, result: dict) -> None:
        """Atualiza shots/reveals do atacante a partir de um resultado recebido."""
        player = self.players.get(player_id)
        if not player:
            return
        for r in result.get("results", []):
            row, col, res = r["row"], r["col"], r["result"]
            if res == "revealed":
                player.reveals[(row, col)] = {k: v for k, v in r.items()
                                              if k in ("has_unit", "type", "unit_id")}
            else:
                player.shots[row][col] = {k: v for k, v in r.items()
                                          if k in ("result", "unit_id", "type")}
        for s in result.get("newly_sunk", []):
            for row in player.shots:
                for shot in row:
                    if shot and shot.get("unit_id") == s["unit_id"]:
                        shot["result"] = "sunk"

    def apply_incoming_result(self, player_id: str, result: dict) -> None:
        """Atualiza a própria frota a partir de um ataque sofrido (rede)."""
        player = self.players.get(player_id)
        if not player:
            return
        for r in result.get("results", []):
            if r["result"] in ("hit", "sunk") and r.get("unit_id"):
                unit = self.find_unit(player, r["unit_id"])
                if unit:
                    unit.hits = min(unit.size, unit.hits + 1)
        for s in result.get("newly_sunk", []):
            unit = self.find_unit(player, s["unit_id"])
            if unit:
                unit.hits = unit.size
                for r, c in unit.positions:
                    if player.board[r][c]:
                        player.board[r][c]["sunk"] = True

    def end_turn(self, player_id: str) -> dict:
        if self.phase != "combat" or self.current_turn != player_id:
            return {"success": False, "message": "Não é possível passar o turno agora"}

        next_id = self.guest_id if player_id == self.host_id else self.host_id
        self.current_turn = next_id

        # Reseta flags do próximo jogador
        nxt = self.players.get(next_id)
        if nxt:
            nxt.fighters_moved.clear()
            nxt.has_attacked = False

        return {"success": True, "current_turn": next_id}

    # ---------- Posicionamento (helper) ----------
    def place_unit(self, player_id: str, unit_type: str, positions: List[Tuple[int, int]]) -> dict:
        player = self.players.get(player_id)
        if not player:
            return {"success": False, "message": "Jogador não encontrado"}
        if self.phase not in ("placement", "waiting"):
            return {"success": False, "message": "Não está na fase de posicionamento"}

        defn = UNIT_DEFS.get(unit_type)
        if not defn:
            return {"success": False, "message": "Tipo de unidade inválido"}
        if len(positions) != defn["size"]:
            return {"success": False, "message": f"Tamanho incorreto (esperado {defn['size']})"}

        positions = [(int(r), int(c)) for r, c in positions]
        for r, c in positions:
            if not self.is_valid(r, c) or not self.cell_empty(player.board, r, c):
                return {"success": False, "message": "Posição inválida ou ocupada"}
        if len(set(positions)) != len(positions) or not self._is_straight_line(positions):
            return {"success": False, "message": "Unidade deve ocupar células contíguas em linha reta"}
        if sum(1 for u in player.units if u.type == unit_type) >= defn["max"]:
            return {"success": False, "message": "Limite deste tipo de unidade atingido"}

        unit_id = f"{unit_type}-{len(player.units)+1}"
        unit = Unit(unit_id=unit_id, type=unit_type, size=defn["size"], positions=list(positions))
        player.units.append(unit)
        for r, c in positions:
            player.board[r][c] = {"unit_id": unit_id, "type": unit_type, "owner": player_id}

        return {"success": True, "unit_id": unit_id}

    @staticmethod
    def _is_straight_line(positions: List[Tuple[int, int]]) -> bool:
        if len(positions) <= 1:
            return True
        rows = {r for r, _ in positions}
        cols = {c for _, c in positions}
        if len(rows) == 1:
            return max(cols) - min(cols) == len(positions) - 1
        if len(cols) == 1:
            return max(rows) - min(rows) == len(positions) - 1
        return False

    def clear_units(self, player_id: str) -> None:
        """Remove todas as unidades e limpa o board do jogador."""
        player = self.players.get(player_id)
        if not player:
            return
        player.units.clear()
        player.board = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
        player.shots = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
        player.reveals.clear()
        player.fighters_moved.clear()
        player.has_attacked = False
        player.ready = False

    def fleet_complete(self, player_id: str) -> bool:
        """Verifica se o jogador posicionou a frota padrão completa."""
        player = self.players.get(player_id)
        if not player:
            return False
        # Frota esperada (contagem por tipo)
        expected = {
            "porta_avioes": 1, "encouracado": 1, "cruzador": 1,
            "submarino": 1, "destroier": 1,
            "bombardeiro": 2, "caca": 2, "recon": 1,
        }
        counts: Dict[str, int] = {}
        for u in player.units:
            counts[u.type] = counts.get(u.type, 0) + 1
        return all(counts.get(k, 0) >= v for k, v in expected.items())

    def remaining_to_place(self, player_id: str) -> List[str]:
        """Lista tipos ainda faltando para completar a frota (com repetição)."""
        player = self.players.get(player_id)
        if not player:
            return []
        expected_list = [
            "porta_avioes", "encouracado", "cruzador", "submarino", "destroier",
            "bombardeiro", "bombardeiro", "caca", "caca", "recon",
        ]
        placed = [u.type for u in player.units]
        remaining = list(expected_list)
        for t in placed:
            if t in remaining:
                remaining.remove(t)
        return remaining
