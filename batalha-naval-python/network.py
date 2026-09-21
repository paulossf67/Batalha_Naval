"""
Camada de rede simples (TCP + JSON) para o Batalha Naval multiplayer.
"""

from __future__ import annotations
import socket
import threading
import json
import traceback
from typing import Callable, Optional, Dict, Any


DEFAULT_PORT = 5555
HEADER = 8  # tamanho fixo do cabeçalho com o length da mensagem


_send_lock = threading.Lock()
MAX_MSG = 1_000_000


def send_msg(sock: socket.socket, data: dict) -> None:
    payload = json.dumps(data, ensure_ascii=False, default=list).encode("utf-8")
    header = f"{len(payload):<{HEADER}}".encode("utf-8")
    with _send_lock:  # evita intercalar mensagens de threads diferentes
        sock.sendall(header + payload)


def recv_msg(sock: socket.socket) -> Optional[dict]:
    try:
        header = _recv_exact(sock, HEADER)
        if not header:
            return None
        length = int(header.decode("utf-8").strip())
        if not 0 < length <= MAX_MSG:
            return None
        payload = _recv_exact(sock, length)
        if not payload:
            return None
        return json.loads(payload.decode("utf-8"))
    except (ConnectionError, ValueError, json.JSONDecodeError, OSError):
        return None


def _recv_exact(sock: socket.socket, n: int) -> Optional[bytes]:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            return None
        data += chunk
    return data


class GameServer:
    """Servidor que hospeda uma partida (até 2 jogadores)."""

    def __init__(self, host: str = "0.0.0.0", port: int = DEFAULT_PORT):
        self.host = host
        self.port = port
        self.sock: Optional[socket.socket] = None
        self.clients: Dict[str, socket.socket] = {}  # player_id -> socket
        self.lock = threading.Lock()
        self.running = False
        self._counter = 0
        self.on_message: Optional[Callable[[str, dict], None]] = None
        self.on_connect: Optional[Callable[[str], None]] = None
        self.on_disconnect: Optional[Callable[[str], None]] = None

    def start(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((self.host, self.port))
        self.sock.listen(2)
        self.sock.settimeout(0.5)
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        print(f"[SERVER] Escutando em {self.host}:{self.port}")

    def stop(self) -> None:
        self.running = False
        with self.lock:
            for s in list(self.clients.values()):
                try:
                    s.close()
                except OSError:
                    pass
            self.clients.clear()
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass

    def _accept_loop(self) -> None:
        while self.running:
            try:
                client_sock, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            client_sock.settimeout(None)  # bloqueante: recv_msg lê mensagens completas
            with self.lock:
                if len(self.clients) >= 2:
                    full = True
                else:
                    full = False
                    self._counter += 1
                    player_id = f"p{self._counter}_{addr[1]}"
                    self.clients[player_id] = client_sock
            if full:
                try:
                    send_msg(client_sock, {"type": "error", "message": "Sala cheia"})
                except OSError:
                    pass
                client_sock.close()
                continue
            print(f"[SERVER] Conectado: {player_id} de {addr}")
            threading.Thread(target=self._client_loop, args=(player_id, client_sock), daemon=True).start()
            self._safe(self.on_connect, player_id)

    @staticmethod
    def _safe(fn, *args) -> None:
        """Executa callback sem deixar exceções matarem a thread de rede."""
        if fn:
            try:
                fn(*args)
            except Exception:
                traceback.print_exc()

    def _client_loop(self, player_id: str, sock: socket.socket) -> None:
        while self.running:
            msg = recv_msg(sock)
            if msg is None:
                break
            self._safe(self.on_message, player_id, msg)
        self._remove_client(player_id)

    def _remove_client(self, player_id: str) -> None:
        with self.lock:
            sock = self.clients.pop(player_id, None)
        if sock:
            try:
                sock.close()
            except OSError:
                pass
            print(f"[SERVER] Desconectado: {player_id}")
            self._safe(self.on_disconnect, player_id)

    def send_to(self, player_id: str, data: dict) -> None:
        with self.lock:
            sock = self.clients.get(player_id)
        if sock:
            try:
                send_msg(sock, data)
            except OSError:
                self._remove_client(player_id)

    def broadcast(self, data: dict, exclude: Optional[str] = None) -> None:
        with self.lock:
            ids = list(self.clients.keys())
        for pid in ids:
            if pid != exclude:
                self.send_to(pid, data)

    def get_player_ids(self) -> list:
        with self.lock:
            return list(self.clients.keys())


class GameClient:
    """Cliente que se conecta ao servidor."""

    def __init__(self):
        self.sock: Optional[socket.socket] = None
        self.connected = False
        self.on_message: Optional[Callable[[dict], None]] = None
        self.on_disconnect: Optional[Callable[[], None]] = None
        self._thread: Optional[threading.Thread] = None

    def connect(self, host: str, port: int = DEFAULT_PORT) -> bool:
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.settimeout(5)
            self.sock.connect((host, port))
            self.sock.settimeout(None)
            self.connected = True
            self._thread = threading.Thread(target=self._recv_loop, daemon=True)
            self._thread.start()
            print(f"[CLIENT] Conectado a {host}:{port}")
            return True
        except OSError as e:
            print(f"[CLIENT] Falha ao conectar: {e}")
            self.connected = False
            return False

    def disconnect(self) -> None:
        self.connected = False
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def send(self, data: dict) -> None:
        if self.sock and self.connected:
            try:
                send_msg(self.sock, data)
            except OSError:
                self.disconnect()

    def _recv_loop(self) -> None:
        while self.connected and self.sock:
            msg = recv_msg(self.sock)
            if msg is None:
                break
            if self.on_message:
                try:
                    self.on_message(msg)
                except Exception:
                    traceback.print_exc()
        was_connected = self.connected
        self.connected = False
        print("[CLIENT] Desconectado do servidor")
        if was_connected and self.on_disconnect:
            self.on_disconnect()
