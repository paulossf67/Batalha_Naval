"""
IA do oponente para Batalha Naval (navios + aeronaves).

Estratégias:
- Modo SEARCH: atira em padrão de xadrez (parity) para maximizar chance de achar navios
- Modo HUNT: após um acerto, prioritiza células adjacentes ao hit
- Usa Bombardeio 2x2 quando há cluster de hits ou área promissora
- Usa Reconhecimento no início ou quando há pouca informação
- Move caças de forma simples (afasta de áreas já bombardeadas ou aproxima do centro)
"""

from __future__ import annotations
import random
from typing import List, Tuple, Optional, Dict, Set
from game_logic import Game, PlayerState, Unit, BOARD_SIZE, UNIT_DEFS


class BattleshipAI:
    def __init__(self, player_id: str = "ai"):
        self.player_id = player_id
        # Células já atacadas (para não repetir)
        self.tried: Set[Tuple[int, int]] = set()
        # Hits ainda não resolvidos (navio não afundou)
        self.active_hits: List[Tuple[int, int]] = []
        # Direção atual de caça (quando há 2+ hits alinhados)
        self.hunt_direction: Optional[Tuple[int, int]] = None  # (dr, dc)
        # Contador de turnos para decidir quando usar recon
        self.turn_count = 0

    def reset(self):
        self.tried.clear()
        self.active_hits.clear()
        self.hunt_direction = None
        self.turn_count = 0

    # ------------------------------------------------------------------
    # Posicionamento
    # ------------------------------------------------------------------
    def place_units(self, game: Game) -> None:
        """Posiciona todas as unidades da IA de forma aleatória válida."""
        player = game.players.get(self.player_id)
        if not player:
            return

        # Ordem: navios grandes primeiro, depois aeronaves
        order = [
            "porta_avioes", "encouracado", "cruzador", "submarino", "destroier",
            "bombardeiro", "bombardeiro", "caca", "caca", "recon"
        ]

        for utype in order:
            defn = UNIT_DEFS[utype]
            size = defn["size"]
            placed = False
            for _ in range(200):  # tentativas
                horizontal = random.choice([True, False])
                if size == 1:
                    r = random.randint(0, BOARD_SIZE - 1)
                    c = random.randint(0, BOARD_SIZE - 1)
                    positions = [(r, c)]
                elif horizontal:
                    r = random.randint(0, BOARD_SIZE - 1)
                    c = random.randint(0, BOARD_SIZE - size)
                    positions = [(r, c + i) for i in range(size)]
                else:
                    r = random.randint(0, BOARD_SIZE - size)
                    c = random.randint(0, BOARD_SIZE - 1)
                    positions = [(r + i, c) for i in range(size)]

                # Verifica se todas as células estão livres
                if all(game.cell_empty(player.board, rr, cc) for rr, cc in positions):
                    result = game.place_unit(self.player_id, utype, positions)
                    if result.get("success"):
                        placed = True
                        break
            if not placed:
                print(f"[AI] Não conseguiu posicionar {utype}")

    # ------------------------------------------------------------------
    # Movimento de caças
    # ------------------------------------------------------------------
    def choose_fighter_moves(self, game: Game) -> List[dict]:
        """
        Decide movimentos dos caças.
        Estratégia simples: move para células adjacentes livres,
        preferindo áreas menos atacadas (centro ou longe de misses densos).
        """
        player = game.players.get(self.player_id)
        if not player:
            return []

        moves = []
        for unit in player.units:
            if unit.type != "caca" or unit.is_sunk:
                continue
            if unit.unit_id in player.fighters_moved:
                continue

            valid = game.get_valid_moves(self.player_id, unit.unit_id)
            if not valid:
                continue

            # Prefere mover em direção ao centro do tabuleiro
            center = BOARD_SIZE // 2
            scored = []
            for r, c in valid:
                dist_center = abs(r - center) + abs(c - center)
                scored.append((dist_center, r, c))
            scored.sort()  # menor distância ao centro primeiro

            # 50% de chance de realmente mover (não fica previsível)
            if random.random() < 0.55:
                _, tr, tc = scored[0]
                moves.append({"unit_id": unit.unit_id, "row": tr, "col": tc})

        return moves

    # ------------------------------------------------------------------
    # Escolha de ataque
    # ------------------------------------------------------------------
    def choose_attack(self, game: Game) -> Optional[dict]:
        """
        Retorna {"attack_type": ..., "row": ..., "col": ...} ou None.
        """
        player = game.players.get(self.player_id)
        if not player or player.has_attacked:
            return None

        self.turn_count += 1

        # Atualiza active_hits com base nos shots atuais
        self._sync_from_shots(player)

        has_bomber = any(u.type == "bombardeiro" and not u.is_sunk for u in player.units)
        has_recon = any(u.type == "recon" and not u.is_sunk for u in player.units)

        # 1) Se há hits ativos → modo HUNT
        if self.active_hits:
            target = self._hunt_target(player)
            if target:
                # Ocasionalmente usa bomb se o alvo permite área 2x2 interessante
                if has_bomber and random.random() < 0.25:
                    bomb_origin = self._best_bomb_near(player, target[0], target[1])
                    if bomb_origin:
                        return {"attack_type": "bomb_2x2", "row": bomb_origin[0], "col": bomb_origin[1]}
                return {"attack_type": "shot", "row": target[0], "col": target[1]}

        # 2) Início de jogo ou pouca info → recon ocasional
        if has_recon and self.turn_count <= 3 and random.random() < 0.4:
            cell = self._random_untried(player)
            if cell:
                return {"attack_type": "reveal", "row": cell[0], "col": cell[1]}

        # 3) Bombardeio oportunista (área com muitos candidatos)
        if has_bomber and random.random() < 0.15:
            origin = self._best_bomb_area(player)
            if origin:
                return {"attack_type": "bomb_2x2", "row": origin[0], "col": origin[1]}

        # 4) Tiro normal com parity (xadrez)
        cell = self._parity_target(player)
        if cell:
            return {"attack_type": "shot", "row": cell[0], "col": cell[1]}

        # Fallback: qualquer célula livre
        cell = self._random_untried(player)
        if cell:
            return {"attack_type": "shot", "row": cell[0], "col": cell[1]}

        return None

    # ------------------------------------------------------------------
    # Helpers de targeting
    # ------------------------------------------------------------------
    def _sync_from_shots(self, player: PlayerState):
        """Atualiza tried e active_hits a partir do board de shots."""
        self.tried.clear()
        hits = []
        sunk_cells = set()

        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                shot = player.shots[r][c]
                if shot is None:
                    continue
                self.tried.add((r, c))
                if shot.get("result") == "sunk":
                    sunk_cells.add((r, c))
                elif shot.get("result") == "hit":
                    hits.append((r, c))

        # Remove hits de navios já afundados (aproximação: se tem sunk perto, limpa)
        # Mais simples: mantém apenas hits cujo unit ainda não está marcado como sunk
        # Como não temos unit_id confiável em todos os casos, usamos: se qualquer sunk
        # compartilhou tipo recente, limpamos. Por simplicidade mantemos hits não-sunk.
        self.active_hits = [h for h in hits if h not in sunk_cells]

        # Se não há hits ativos, reseta direção
        if not self.active_hits:
            self.hunt_direction = None

    def _hunt_target(self, player: PlayerState) -> Optional[Tuple[int, int]]:
        """Escolhe a melhor célula adjacente a um hit ativo."""
        candidates = []

        # Se temos direção estabelecida (2+ hits alinhados)
        if len(self.active_hits) >= 2 and self.hunt_direction is None:
            self.hunt_direction = self._infer_direction()

        if self.hunt_direction and self.active_hits:
            dr, dc = self.hunt_direction
            # Estende nas duas pontas da linha
            for r, c in self.active_hits:
                for sign in (1, -1):
                    nr, nc = r + dr * sign, c + dc * sign
                    if self._is_free(player, nr, nc):
                        candidates.append((nr, nc))

        # Sempre adiciona adjacentes ortogonais de todos os hits
        for r, c in self.active_hits:
            for nr, nc in [(r-1, c), (r+1, c), (r, c-1), (r, c+1)]:
                if self._is_free(player, nr, nc):
                    candidates.append((nr, nc))

        if not candidates:
            self.hunt_direction = None
            return self._parity_target(player)

        # Remove duplicatas e escolhe aleatoriamente entre os candidatos
        candidates = list(set(candidates))
        return random.choice(candidates)

    def _infer_direction(self) -> Optional[Tuple[int, int]]:
        """Infere direção a partir de 2+ hits alinhados."""
        if len(self.active_hits) < 2:
            return None
        # Pega os dois primeiros e vê se estão na mesma linha/coluna
        (r1, c1), (r2, c2) = self.active_hits[0], self.active_hits[1]
        if r1 == r2:
            return (0, 1)  # horizontal
        if c1 == c2:
            return (1, 0)  # vertical
        return None

    def _parity_target(self, player: PlayerState) -> Optional[Tuple[int, int]]:
        """Escolhe célula em padrão de xadrez (boa para navios de tamanho >= 2)."""
        candidates = []
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                if (r + c) % 2 == 0 and self._is_free(player, r, c):
                    candidates.append((r, c))
        if candidates:
            return random.choice(candidates)
        return self._random_untried(player)

    def _random_untried(self, player: PlayerState) -> Optional[Tuple[int, int]]:
        free = [(r, c) for r in range(BOARD_SIZE) for c in range(BOARD_SIZE)
                if self._is_free(player, r, c)]
        return random.choice(free) if free else None

    def _is_free(self, player: PlayerState, r: int, c: int) -> bool:
        if not (0 <= r < BOARD_SIZE and 0 <= c < BOARD_SIZE):
            return False
        return player.shots[r][c] is None

    def _best_bomb_near(self, player: PlayerState, tr: int, tc: int) -> Optional[Tuple[int, int]]:
        """Encontra origem de bomb 2x2 que cubra o alvo e células livres."""
        for dr in (0, -1):
            for dc in (0, -1):
                sr, sc = tr + dr, tc + dc
                if self._can_bomb(player, sr, sc):
                    return (sr, sc)
        return None

    def _best_bomb_area(self, player: PlayerState) -> Optional[Tuple[int, int]]:
        """Escolhe a melhor área 2x2 ainda não atacada (aleatória entre válidas)."""
        options = []
        for r in range(BOARD_SIZE - 1):
            for c in range(BOARD_SIZE - 1):
                if self._can_bomb(player, r, c):
                    options.append((r, c))
        return random.choice(options) if options else None

    def _can_bomb(self, player: PlayerState, sr: int, sc: int) -> bool:
        for dr in range(2):
            for dc in range(2):
                r, c = sr + dr, sc + dc
                if not (0 <= r < BOARD_SIZE and 0 <= c < BOARD_SIZE):
                    return False
                if player.shots[r][c] is not None:
                    return False
        return True

    # ------------------------------------------------------------------
    # Turno completo da IA
    # ------------------------------------------------------------------
    def take_turn(self, game: Game) -> List[dict]:
        """
        Executa um turno completo da IA.
        Retorna lista de eventos ocorridos (para a UI mostrar).
        """
        events = []
        if game.phase != "combat" or game.current_turn != self.player_id:
            return events

        # 1. Move caças
        for mv in self.choose_fighter_moves(game):
            result = game.move_fighter(self.player_id, mv["unit_id"], mv["row"], mv["col"])
            if result.get("success"):
                events.append({"type": "move", **result})

        # 2. Ataca
        attack = self.choose_attack(game)
        if attack:
            val = game.validate_attack(self.player_id, attack["attack_type"], attack["row"], attack["col"])
            if val.get("valid"):
                result = game.execute_attack(self.player_id, val)
                events.append({"type": "attack", **result})
                # Atualiza estado interno da IA com o resultado
                self._sync_from_shots(game.players[self.player_id])

        # 3. Encerra turno
        end = game.end_turn(self.player_id)
        if end.get("success"):
            events.append({"type": "end_turn", "current_turn": end["current_turn"]})

        return events
