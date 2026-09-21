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


def _duel():
    g = Game()
    g.players["a"] = PlayerState(player_id="a")
    g.players["b"] = PlayerState(player_id="b")
    g.host_id, g.guest_id = "a", "b"
    g.phase = "waiting"
    return g


def _shoot(g, who, kind, r, c):
    val = g.validate_attack(who, kind, r, c)
    assert val["valid"], val
    return g.execute_attack(who, val)


def test_big_ship_sunk_updates_earlier_hits():
    g = _duel()
    g.place_unit("b", "destroier", [(0, 0), (0, 1)])
    g.place_unit("b", "caca", [(9, 9)])
    g.phase, g.current_turn = "combat", "a"
    _shoot(g, "a", "shot", 0, 0)
    g.end_turn("a"); g.end_turn("b")
    res = _shoot(g, "a", "shot", 0, 1)
    assert res["newly_sunk"][0]["type"] == "destroier"
    shots = g.players["a"].shots
    assert shots[0][0]["result"] == "sunk" and shots[0][1]["result"] == "sunk"
    print("test_big_ship_sunk_updates_earlier_hits OK")


def test_reveal_does_not_block_shots():
    g = _duel()
    g.place_unit("b", "cruzador", [(4, 4), (4, 5), (4, 6)])
    g.phase, g.current_turn = "combat", "a"
    g.players["a"].units.append(__import__("game_logic").Unit("recon-1", "recon", 1, [(0, 0)]))
    res = _shoot(g, "a", "reveal", 4, 4)
    assert len(res["results"]) == 3
    assert all(g.players["a"].shots[r["row"]][r["col"]] is None for r in res["results"])
    assert g.players["a"].reveals[(4, 4)]["has_unit"]
    g.end_turn("a"); g.end_turn("b")
    val = g.validate_attack("a", "shot", 4, 4)
    assert val["valid"], val
    print("test_reveal_does_not_block_shots OK")


def test_bomb_2x2():
    g = _duel()
    g.place_unit("b", "destroier", [(1, 1), (1, 2)])
    g.place_unit("a", "bombardeiro", [(11, 11)])
    g.phase, g.current_turn = "combat", "a"
    res = _shoot(g, "a", "bomb_2x2", 0, 1)
    kinds = sorted(r["result"] for r in res["results"])
    assert kinds == ["miss", "miss", "sunk", "sunk"], kinds
    assert not g.validate_attack("a", "shot", 5, 5)["valid"]  # já atacou no turno
    print("test_bomb_2x2 OK")


def test_end_turn_resets_flags():
    g = _duel()
    g.place_unit("b", "caca", [(2, 2)])
    g.phase, g.current_turn = "combat", "a"
    g.players["b"].has_attacked = True
    assert g.end_turn("a")["success"]
    assert g.current_turn == "b" and not g.players["b"].has_attacked
    assert not g.end_turn("a")["success"]
    print("test_end_turn_resets_flags OK")


def test_client_side_apply():
    g = _duel()
    g.place_unit("b", "destroier", [(0, 0), (0, 1)])
    g.phase, g.current_turn = "combat", "a"
    res = _shoot(g, "a", "shot", 0, 0)
    c = _duel()  # visão do atacante
    c.apply_attack_result("a", res)
    assert c.players["a"].shots[0][0]["result"] == "hit"
    g.end_turn("a"); g.end_turn("b")
    res = _shoot(g, "a", "shot", 0, 1)
    c.apply_attack_result("a", res)
    assert c.players["a"].shots[0][0]["result"] == "sunk"
    print("test_client_side_apply OK")


if __name__ == "__main__":
    test_place_and_fleet()
    test_move_fighter()
    test_attack_and_sunk()
    test_big_ship_sunk_updates_earlier_hits()
    test_reveal_does_not_block_shots()
    test_bomb_2x2()
    test_end_turn_resets_flags()
    test_client_side_apply()
    print("ALL TESTS PASSED")
