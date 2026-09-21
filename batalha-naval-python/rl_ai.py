"""
IA com Aprendizado por Reforço (Double DQN + Prioritized Experience Replay)
para Batalha Naval.

O agente aprende ONDE atirar observando o histórico de tiros.
- Placement, movimento de caças e escolha de arma especial: heurística
- Escolha da célula-alvo: Double DQN com PER (self-play)

Recompensas:
  miss   → -0.1
  hit    → +1.0
  sunk   → +3.0
  win    → +10.0
  lose   → -10.0

PER (Schaul et al., 2015):
  - SumTree para amostragem O(log n) por prioridade
  - P(i) ∝ (|TD_error| + ε)^α
  - Importance-sampling weights com β annealing
"""

from __future__ import annotations
import os
import random
import math
from collections import deque
from typing import List, Tuple, Optional, Dict, Deque

import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim

from game_logic import Game, PlayerState, Unit, BOARD_SIZE, UNIT_DEFS
from ai import BattleshipAI  # reutiliza placement e movimento heurístico

DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")
MODEL_PATH = os.path.join(os.path.dirname(__file__), "dqn_battleship.pt")

N_CELLS = BOARD_SIZE * BOARD_SIZE  # 144


# ---------------------------------------------------------------------------
# Rede neural
# ---------------------------------------------------------------------------
class DQN(nn.Module):
    """
    Entrada: mapa 12x12 de tiros (1 canal)
      -1.0 = miss,  0.0 = desconhecido,  1.0 = hit,  2.0 = sunk
    Saída: Q-value para cada uma das 144 células
    """

    def __init__(self):
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv2d(1, 32, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(32, 64, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(64, 64, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Flatten(),
            nn.Linear(64 * BOARD_SIZE * BOARD_SIZE, 256),
            nn.ReLU(),
            nn.Linear(256, N_CELLS),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (B, 1, 12, 12)
        return self.net(x)


# ---------------------------------------------------------------------------
# Prioritized Experience Replay (PER)
# ---------------------------------------------------------------------------
class SumTree:
    """
    Árvore binária de somas para amostragem O(log n) proporcional à prioridade.

    Folhas (índices capacity .. 2*capacity-1) guardam as prioridades.
    Nós internos guardam a soma dos filhos.
    """

    def __init__(self, capacity: int):
        self.capacity = capacity
        self.tree = np.zeros(2 * capacity - 1, dtype=np.float64)
        self.data = np.zeros(capacity, dtype=object)
        self.write = 0
        self.n_entries = 0

    def _propagate(self, idx: int, change: float):
        parent = (idx - 1) // 2
        self.tree[parent] += change
        if parent != 0:
            self._propagate(parent, change)

    def _retrieve(self, idx: int, s: float) -> int:
        left = 2 * idx + 1
        right = left + 1
        if left >= len(self.tree):
            return idx
        if s <= self.tree[left]:
            return self._retrieve(left, s)
        return self._retrieve(right, s - self.tree[left])

    @property
    def total(self) -> float:
        return float(self.tree[0])

    def add(self, priority: float, data):
        idx = self.write + self.capacity - 1
        self.data[self.write] = data
        self.update(idx, priority)
        self.write = (self.write + 1) % self.capacity
        self.n_entries = min(self.n_entries + 1, self.capacity)

    def update(self, idx: int, priority: float):
        change = priority - self.tree[idx]
        self.tree[idx] = priority
        self._propagate(idx, change)

    def get(self, s: float):
        idx = self._retrieve(0, s)
        data_idx = idx - self.capacity + 1
        return idx, self.tree[idx], self.data[data_idx]


class PrioritizedReplayBuffer:
    """
    Prioritized Experience Replay (Schaul et al., 2015).

    Prioridade  P(i) = p_i^α / sum(p^α)
    onde p_i = |TD_error| + ε

    Importance-sampling weight:
      w_i = (N * P(i))^(-β)   normalizado pelo max w

    α controla quanto priorizar (0 = uniforme, 1 = totalmente prioritário)
    β corrige o viés (começa baixo e sobe até 1)
    """

    def __init__(
        self,
        capacity: int = 50_000,
        alpha: float = 0.6,
        beta_start: float = 0.4,
        beta_frames: int = 100_000,
        epsilon: float = 1e-6,
    ):
        self.tree = SumTree(capacity)
        self.capacity = capacity
        self.alpha = alpha
        self.beta_start = beta_start
        self.beta_frames = beta_frames
        self.epsilon = epsilon
        self.frame = 0
        self.max_priority = 1.0  # prioridade inicial para transições novas

    def _beta(self) -> float:
        """β aumenta linearmente de beta_start → 1.0."""
        return min(1.0, self.beta_start + self.frame * (1.0 - self.beta_start) / self.beta_frames)

    def push(self, state, action, reward, next_state, done, mask, next_mask):
        """Nova transição entra com prioridade máxima (para ser amostrada logo)."""
        data = (state, action, reward, next_state, done, mask, next_mask)
        self.tree.add(self.max_priority ** self.alpha, data)

    def sample(self, batch_size: int):
        self.frame += 1
        beta = self._beta()

        states, actions, rewards, next_states, dones = [], [], [], [], []
        masks, next_masks = [], []
        indices, weights = [], []

        segment = self.tree.total / batch_size

        for i in range(batch_size):
            # Amostra uniforme dentro do segmento i
            a = segment * i
            b = segment * (i + 1)
            s = random.uniform(a, b)
            idx, priority, data = self.tree.get(s)

            if data is None or data == 0:
                # folha vazia (buffer ainda enchendo) — tenta de novo no meio
                s = random.uniform(0, self.tree.total)
                idx, priority, data = self.tree.get(s)
                if data is None or data == 0:
                    continue

            # Importance-sampling weight
            prob = priority / self.tree.total if self.tree.total > 0 else 1e-8
            w = (self.tree.n_entries * prob) ** (-beta)

            indices.append(idx)
            weights.append(w)
            st, ac, rw, ns, dn, mk, nmk = data
            states.append(st)
            actions.append(ac)
            rewards.append(rw)
            next_states.append(ns)
            dones.append(dn)
            masks.append(mk)
            next_masks.append(nmk)

        # Normaliza weights pelo máximo (estabilidade)
        weights = np.array(weights, dtype=np.float32)
        if weights.max() > 0:
            weights /= weights.max()

        return (
            np.array(states, dtype=np.float32),
            np.array(actions, dtype=np.int64),
            np.array(rewards, dtype=np.float32),
            np.array(next_states, dtype=np.float32),
            np.array(dones, dtype=np.float32),
            np.array(masks, dtype=np.float32),
            np.array(next_masks, dtype=np.float32),
            np.array(indices, dtype=np.int64),
            weights,
        )

    def update_priorities(self, indices, td_errors):
        """Atualiza prioridades com base no |TD-error| recém-calculado."""
        for idx, td in zip(indices, td_errors):
            priority = (abs(float(td)) + self.epsilon) ** self.alpha
            self.max_priority = max(self.max_priority, abs(float(td)) + self.epsilon)
            self.tree.update(int(idx), priority)

    def __len__(self):
        return self.tree.n_entries


# ---------------------------------------------------------------------------
# Agente RL
# ---------------------------------------------------------------------------
class RLAgent:
    def __init__(
        self,
        lr: float = 1e-3,
        gamma: float = 0.95,
        epsilon_start: float = 1.0,
        epsilon_end: float = 0.05,
        epsilon_decay: float = 0.995,
        batch_size: int = 64,
        target_update: int = 200,
    ):
        self.policy_net = DQN().to(DEVICE)
        self.target_net = DQN().to(DEVICE)
        self.target_net.load_state_dict(self.policy_net.state_dict())
        self.target_net.eval()

        self.optimizer = optim.Adam(self.policy_net.parameters(), lr=lr)
        self.buffer = PrioritizedReplayBuffer(capacity=50_000, alpha=0.6, beta_start=0.4)
        self.gamma = gamma
        self.epsilon = epsilon_start
        self.epsilon_end = epsilon_end
        self.epsilon_decay = epsilon_decay
        self.batch_size = batch_size
        self.target_update = target_update
        self.steps = 0
        self.losses: List[float] = []

    # ----- Estado -----
    @staticmethod
    def encode_state(player: PlayerState) -> np.ndarray:
        """Converte o board de shots em tensor 12x12."""
        grid = np.zeros((BOARD_SIZE, BOARD_SIZE), dtype=np.float32)
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                shot = player.shots[r][c]
                if shot is None:
                    grid[r, c] = 0.0
                elif shot["result"] == "miss":
                    grid[r, c] = -1.0
                elif shot["result"] == "hit":
                    grid[r, c] = 1.0
                elif shot["result"] == "sunk":
                    grid[r, c] = 2.0
        return grid

    @staticmethod
    def action_mask(player: PlayerState) -> np.ndarray:
        """1 = célula válida para atirar, 0 = já atacada."""
        mask = np.ones(N_CELLS, dtype=np.float32)
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                if player.shots[r][c] is not None:
                    mask[r * BOARD_SIZE + c] = 0.0
        return mask

    @staticmethod
    def cell_to_action(row: int, col: int) -> int:
        return row * BOARD_SIZE + col

    @staticmethod
    def action_to_cell(action: int) -> Tuple[int, int]:
        return divmod(action, BOARD_SIZE)

    # ----- Seleção de ação -----
    def select_action(self, state: np.ndarray, mask: np.ndarray, greedy: bool = False) -> int:
        if (not greedy) and random.random() < self.epsilon:
            # Exploração: célula aleatória válida
            valid = np.where(mask > 0)[0]
            if len(valid) == 0:
                return 0
            return int(random.choice(valid))

        with torch.no_grad():
            x = torch.from_numpy(state).unsqueeze(0).unsqueeze(0).to(DEVICE)  # (1,1,12,12)
            q = self.policy_net(x).cpu().numpy()[0]
            q[mask == 0] = -1e9  # mascara ações inválidas
            return int(np.argmax(q))

    # ----- Aprendizado -----
    def store(self, state, action, reward, next_state, done, mask, next_mask):
        self.buffer.push(state, action, reward, next_state, done, mask, next_mask)

    def learn(self) -> Optional[float]:
        if len(self.buffer) < self.batch_size:
            return None

        (states, actions, rewards, next_states, dones,
         masks, next_masks, indices, weights) = self.buffer.sample(self.batch_size)

        # Pode retornar batch menor se o buffer ainda está enchendo
        if len(actions) < self.batch_size // 2:
            return None

        states_t = torch.from_numpy(states).unsqueeze(1).to(DEVICE)
        actions_t = torch.from_numpy(actions).unsqueeze(1).to(DEVICE)
        rewards_t = torch.from_numpy(rewards).to(DEVICE)
        next_states_t = torch.from_numpy(next_states).unsqueeze(1).to(DEVICE)
        dones_t = torch.from_numpy(dones).to(DEVICE)
        next_masks_t = torch.from_numpy(next_masks).to(DEVICE)
        weights_t = torch.from_numpy(weights).to(DEVICE)

        # Q(s,a)
        q_values = self.policy_net(states_t).gather(1, actions_t).squeeze(1)

        # Double DQN: ação da policy, valor do target
        with torch.no_grad():
            next_q_policy = self.policy_net(next_states_t)
            next_q_policy[next_masks_t == 0] = -1e9
            next_actions = next_q_policy.argmax(dim=1, keepdim=True)
            next_q_target = self.target_net(next_states_t).gather(1, next_actions).squeeze(1)
            target = rewards_t + self.gamma * next_q_target * (1 - dones_t)

        # TD-errors para atualizar prioridades
        td_errors = (q_values - target).detach().cpu().numpy()

        # Loss ponderada pelos importance-sampling weights
        elementwise_loss = nn.functional.smooth_l1_loss(q_values, target, reduction="none")
        loss = (elementwise_loss * weights_t).mean()

        self.optimizer.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.policy_net.parameters(), 5.0)
        self.optimizer.step()

        # Atualiza prioridades no SumTree com |TD-error|
        self.buffer.update_priorities(indices, td_errors)

        self.steps += 1
        if self.steps % self.target_update == 0:
            self.target_net.load_state_dict(self.policy_net.state_dict())

        # Decay epsilon
        self.epsilon = max(self.epsilon_end, self.epsilon * self.epsilon_decay)

        loss_val = float(loss.item())
        self.losses.append(loss_val)
        return loss_val

    # ----- Persistência -----
    def save(self, path: str = MODEL_PATH):
        torch.save({
            "policy": self.policy_net.state_dict(),
            "target": self.target_net.state_dict(),
            "epsilon": self.epsilon,
            "steps": self.steps,
        }, path)
        print(f"[RL] Modelo salvo em {path}")

    def load(self, path: str = MODEL_PATH) -> bool:
        if not os.path.exists(path):
            return False
        data = torch.load(path, map_location=DEVICE, weights_only=True)
        self.policy_net.load_state_dict(data["policy"])
        self.target_net.load_state_dict(data["target"])
        self.epsilon = data.get("epsilon", self.epsilon_end)
        self.steps = data.get("steps", 0)
        print(f"[RL] Modelo carregado de {path} (epsilon={self.epsilon:.3f}, steps={self.steps})")
        return True


# ---------------------------------------------------------------------------
# Self-play training
# ---------------------------------------------------------------------------
def train_self_play(
    episodes: int = 500,
    max_shots_per_game: int = 120,
    save_every: int = 50,
    verbose: bool = True,
) -> RLAgent:
    """
    Treina o agente por self-play.
    Em cada episódio, dois agentes (mesmo cérebro) jogam um contra o outro
    de forma simplificada: só tiros normais, sem movimento de caças.
    """
    agent = RLAgent()
    # Tenta continuar de checkpoint
    agent.load()

    wins = 0
    for ep in range(1, episodes + 1):
        game = Game()
        game.host_id = "a"
        game.guest_id = "b"
        game.players["a"] = PlayerState(player_id="a")
        game.players["b"] = PlayerState(player_id="b")
        game.phase = "waiting"

        # Posicionamento heurístico para ambos
        for pid in ("a", "b"):
            h = BattleshipAI(pid)
            h.place_units(game)

        game.phase = "combat"
        game.current_turn = "a"

        # Estado por jogador
        last_state = {"a": None, "b": None}
        last_mask = {"a": None, "b": None}
        last_action = {"a": None, "b": None}
        total_reward = {"a": 0.0, "b": 0.0}

        shots = 0
        while game.phase == "combat" and shots < max_shots_per_game:
            pid = game.current_turn
            player = game.players[pid]

            state = RLAgent.encode_state(player)
            mask = RLAgent.action_mask(player)

            if mask.sum() == 0:
                break

            action = agent.select_action(state, mask)
            row, col = RLAgent.action_to_cell(action)

            # Executa tiro
            val = game.validate_attack(pid, "shot", row, col)
            if not val.get("valid"):
                # Ação inválida (não deveria acontecer com mask)
                reward = -1.0
                done = False
                next_state = state
                next_mask = mask
            else:
                result = game.execute_attack(pid, val)
                reward = 0.0
                for r in result.get("results", []):
                    if r["result"] == "miss":
                        reward += -0.1
                    elif r["result"] == "hit":
                        reward += 1.0
                    elif r["result"] == "sunk":
                        reward += 3.0
                if result.get("winner") == pid:
                    reward += 10.0
                elif result.get("winner") and result["winner"] != pid:
                    reward += -10.0

                done = game.phase == "finished"
                next_state = RLAgent.encode_state(player)
                next_mask = RLAgent.action_mask(player)

            # Armazena transição do turno anterior deste jogador
            if last_state[pid] is not None:
                agent.store(
                    last_state[pid], last_action[pid], reward,
                    next_state, float(done), last_mask[pid], next_mask
                )

            last_state[pid] = state
            last_mask[pid] = mask
            last_action[pid] = action
            total_reward[pid] += reward

            agent.learn()
            shots += 1

            if done:
                if game.winner == "a":
                    wins += 1
                break

            # Passa turno
            game.end_turn(pid)

        if ep % save_every == 0:
            agent.save()
            if verbose:
                avg_loss = np.mean(agent.losses[-100:]) if agent.losses else 0
                print(f"[RL] Ep {ep}/{episodes} | ε={agent.epsilon:.3f} | "
                      f"wins_a={wins}/{ep} | loss={avg_loss:.4f} | buffer={len(agent.buffer)}")

    agent.save()
    if verbose:
        print(f"[RL] Treino finalizado. Wins A: {wins}/{episodes}")
    return agent


# ---------------------------------------------------------------------------
# IA completa que usa RL para targeting
# ---------------------------------------------------------------------------
class RLBattleshipAI(BattleshipAI):
    """
    Extende a IA heurística, substituindo a escolha de célula-alvo pelo DQN.
    """

    def __init__(self, player_id: str = "ai", model_path: str = MODEL_PATH):
        super().__init__(player_id, difficulty="hard")
        self.agent = RLAgent()
        loaded = self.agent.load(model_path)
        if not loaded:
            print("[RL] Nenhum modelo pré-treinado encontrado. Usando exploração alta.")
            print("[RL] Rode train_self_play() ou o botão de treino para aprender.")
        # Em jogo real a política é sempre gulosa (greedy=True em choose_attack)

    def choose_attack(self, game: Game) -> Optional[dict]:
        player = game.players.get(self.player_id)
        if not player or player.has_attacked:
            return None

        self.turn_count += 1
        self._sync_from_shots(player)

        has_bomber = any(u.type == "bombardeiro" and not u.is_sunk for u in player.units)
        has_recon = any(u.type == "recon" and not u.is_sunk for u in player.units)

        state = RLAgent.encode_state(player)
        mask = RLAgent.action_mask(player)

        # Reconhecimento achou unidade ainda não atingida → atira nela
        for (r, c), info in player.reveals.items():
            if info.get("has_unit") and mask[RLAgent.cell_to_action(r, c)] > 0:
                return {"attack_type": "shot", "row": r, "col": c}

        # Recon ocasional no início
        if has_recon and self.turn_count <= 2 and random.random() < 0.3:
            valid = np.where(mask > 0)[0]
            if len(valid):
                a = int(random.choice(valid))
                r, c = RLAgent.action_to_cell(a)
                if (r, c) not in player.reveals:
                    return {"attack_type": "reveal", "row": r, "col": c}

        # Célula escolhida pelo DQN
        action = self.agent.select_action(state, mask, greedy=True)
        row, col = RLAgent.action_to_cell(action)

        # Às vezes usa bomb perto do alvo se tiver bombardeiro
        if has_bomber and random.random() < 0.2:
            bomb_origin = self._best_bomb_near(player, row, col)
            if bomb_origin:
                return {"attack_type": "bomb_2x2", "row": bomb_origin[0], "col": bomb_origin[1]}

        return {"attack_type": "shot", "row": row, "col": col}


# ---------------------------------------------------------------------------
# Script de treino standalone
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Treina DQN para Batalha Naval")
    parser.add_argument("--episodes", type=int, default=300)
    parser.add_argument("--save-every", type=int, default=50)
    args = parser.parse_args()
    print(f"Device: {DEVICE}")
    train_self_play(episodes=args.episodes, save_every=args.save_every)
