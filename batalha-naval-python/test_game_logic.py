"""Testes básicos da lógica do jogo."""
from game_logic import Game, PlayerState, BOARD_SIZE


def test_place_and_fleet():
    g = Game()
    g.players["p"] = PlayerState(player_id="p")
    g.phase = "placement"
    r = g.place_unit("p", "destroier", [(0, 0), (0, 1)])
    assert r["success"], r
    assert g.players["p"].board[0][0]["type"] == "destroier"
    assert not g.fleet_complete("p")
    print("test_place_and_fleet OK")


def test_move_fighter():
    g = Game()
    g.players["p"] = PlayerState(player_id="p")
    g.players["e"] = PlayerState(player_id="e")
    g.host_id, g.guest_id = "p", "e"
    g.phase = "waiting"
    g.place_unit("p", "caca", [(5, 5)])
    g.phase = "combat"
    g.current_turn = "p"
    r = g.move_fighter("p", g.players["p"].units[0].unit_id, 5, 6)
    assert r["success"], r
    assert g.players["p"].board[5][6] is not None
    assert g.players["p"].board[5][5] is None
    print("test_move_fighter OK")


def test_attack_and_sunk():
    g = Game()
    g.players["a"] = PlayerState(player_id="a")
    g.players["b"] = PlayerState(player_id="b")
    g.host_id, g.guest_id = "a", "b"
    g.phase = "waiting"
    g.place_unit("b", "caca", [(3, 3)])
    g.phase = "combat"
    g.current_turn = "a"
    val = g.validate_attack("a", "shot", 3, 3)
    assert val["valid"], val
    res = g.execute_attack("a", val)
    assert res["success"]
    assert res["results"][0]["result"] == "sunk"
    assert g.phase == "finished"
    assert g.winner == "a"
    print("test_attack_and_sunk OK")


if __name__ == "__main__":
    test_place_and_fleet()
    test_move_fighter()
    test_attack_and_sunk()
    print("ALL TESTS PASSED")
