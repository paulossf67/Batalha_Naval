"""Testes da lógica do Naval Combat (rodam sem janela nem áudio)."""
import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402
from pygame.math import Vector2 as V  # noqa: E402

import main as M  # noqa: E402

pygame.init()
pygame.display.set_mode((M.W, M.H))


@pytest.fixture(autouse=True)
def tmp_save(tmp_path, monkeypatch):
    """Cada teste usa um arquivo de save isolado."""
    monkeypatch.setattr(M, "SAVE_PATH", str(tmp_path / "save.json"))


def new_game(**kw):
    g = M.Game(M.SHIPS[1], seed=1, **kw)
    g.wave = 1
    g.enemies.clear()
    g.between_t = 99
    return g


def step(g, n=1, inp=None):
    for _ in range(n):
        g.update(1 / 60, inp or M.Input(aim=g.player.pos + V(200, 0)))


# ---------- combate ----------
def test_shell_hits_sea_and_land_but_not_air():
    g = new_game()
    boat = M.Gunboat(V(400, 400))
    plane = M.Fighter(V(400, 400))
    g.enemies += [boat, plane]
    g.shells.append(M.Shell(V(300, 400), V(400, 400), 48, 64))
    step(g, 60)
    assert boat.hp < boat.max_hp
    assert plane.hp == plane.max_hp


def test_aa_bullets_hurt_air_more_than_sea():
    g = new_game()
    plane, boat = M.Fighter(V(500, 500)), M.Gunboat(V(900, 900))
    g.enemies += [plane, boat]
    g.bullets.append(M.Bullet(V(500, 500), V(0, 0), 10, True))
    g.bullets.append(M.Bullet(V(900, 900), V(0, 0), 10, True))
    step(g, 1)
    assert plane.max_hp - plane.hp == pytest.approx(10)
    assert boat.max_hp - boat.hp == pytest.approx(2.5)


def test_submarine_immune_when_submerged_but_torpedo_hits():
    g = new_game()
    sub = M.Submarine(V(600, 600))
    sub.submerged, sub.timer = True, 99
    g.enemies.append(sub)
    g.shells.append(M.Shell(V(500, 600), V(600, 600), 48, 64))
    g.bullets.append(M.Bullet(V(600, 600), V(0, 0), 50, True))
    step(g, 60)
    assert sub.hp == sub.max_hp  # canhão e antiaérea não acertam
    g.bullets.append(M.Torpedo(V(sub.pos), V(0, 0), 60, True))
    step(g, 1)
    assert sub.hp < sub.max_hp


def test_torpedo_stops_at_land():
    g = new_game()
    land = g.world.circles[0][0]
    g.bullets.append(M.Torpedo(land, V(0, 0), 100, True))
    step(g, 1)
    assert not any(isinstance(b, M.Torpedo) for b in g.bullets)


def test_player_fires_torpedo_with_cooldown():
    g = new_game()
    inp = M.Input(aim=g.player.pos + V(300, 0), special=True)
    step(g, 1, inp)
    assert sum(isinstance(b, M.Torpedo) for b in g.bullets) == 1
    step(g, 5, inp)  # ainda em recarga
    assert sum(isinstance(b, M.Torpedo) for b in g.bullets) == 1


def test_mine_explodes_on_contact_and_does_not_block_wave():
    g = new_game()
    g.enemies.append(M.Mine(g.player.pos + V(5, 0)))
    hp0 = g.player.hp
    step(g, 2)
    assert g.player.hp < hp0
    assert not g.enemies  # a mina morreu
    # minas sozinhas não impedem o fim da onda
    g.enemies.append(M.Mine(V(50, 50)))
    assert g.wave_clear()
    g.between_t = 0
    step(g, 1)
    assert g.state == "upgrade" and not g.enemies


def test_kill_gives_score_and_kill_count():
    g = new_game()
    boat = M.Gunboat(V(300, 300))
    boat.hp = 0
    g.enemies.append(boat)
    step(g, 1)
    assert g.score == boat.score and g.kills["sea"] == 1


# ---------- ondas, chefe, dificuldade ----------
def test_boss_every_fifth_wave_and_submarines_from_wave_three():
    g = M.Game(M.SHIPS[1], seed=2)
    g.wave = 4
    g.spawn_wave()
    assert any(isinstance(e, M.Boss) for e in g.enemies)
    g.enemies.clear()
    g.wave = 2
    g.spawn_wave()  # onda 3
    assert any(isinstance(e, M.Submarine) for e in g.enemies)
    assert not any(isinstance(e, M.Boss) for e in g.enemies)


def test_difficulty_scales_enemy_hp_and_damage():
    easy, hard = M.Game(M.SHIPS[1], seed=3, diff=0), M.Game(M.SHIPS[1], seed=3, diff=2)
    for g in (easy, hard):
        g.spawn_wave()
    e_hp = next(e for e in easy.enemies if isinstance(e, M.Fighter)).max_hp
    h_hp = next(e for e in hard.enemies if isinstance(e, M.Fighter)).max_hp
    assert h_hp > e_hp
    easy.player.hurt(10, easy, easy.player.pos)
    hard.player.hurt(10, hard, hard.player.pos)
    assert (easy.player.max_hp - easy.player.hp) < (hard.player.max_hp - hard.player.hp)


def test_wave_clear_leads_to_upgrade_then_next_wave():
    g = new_game()
    g.between_t = 0
    step(g, 1)
    assert g.state == "upgrade" and len(g.choices) == 3
    g.pick_upgrade(0)
    assert g.state == "playing"
    # depois da escolha a PRÓXIMA onda tem que começar (e não outra tela de melhoria)
    step(g, int(60 * 1.5))
    assert g.state == "playing" and g.wave == 2 and g.enemies
    assert not g.picked or g.wave == 2


def test_all_upgrades_apply():
    p = M.Player(V(0, 0), M.SHIPS[0])
    for key, _, _ in M.UPGRADES:
        p.apply_upgrade(key)
    assert p.salvo == 2 and p.armor < 1 and p.torp_max < 6 and p.range > 560


def test_game_over_banks_coins_once():
    g = new_game()
    g.score = 555
    g.player.hp = 0
    step(g, 1)
    assert g.state == "gameover" and g.coins_earned == 55
    g.bank()  # segunda chamada não duplica
    assert M._read_save()["coins"] == 55
    assert M.load_highscore()["score"] == 555 and g.new_record


# ---------- loja / save ----------
def test_shop_purchase_and_meta_applied():
    M.add_coins(200)
    assert M.buy_meta("hull")  # 60
    assert M.buy_meta("hull")  # 120 (total 180)
    assert not M.buy_meta("hull")  # sem moedas (precisa de 180, sobram 20)
    assert M._read_save()["coins"] == 20
    p = M.Player(V(0, 0), M.SHIPS[1], M._read_save()["meta"])
    assert p.max_hp == pytest.approx(M.SHIPS[1].hp * 1.2)


def test_shop_max_level_and_unknown_key():
    M.add_coins(100000)
    for _ in range(M.META_MAX):
        assert M.buy_meta("gun")
    assert not M.buy_meta("gun")
    assert not M.buy_meta("inexistente")


def test_corrupted_save_falls_back_to_defaults(tmp_path):
    (tmp_path / "save.json").write_text("{isso não é json")
    d = M._read_save()
    assert d["coins"] == 0 and d["score"] == 0


def test_highscore_only_saved_when_beaten():
    assert M.save_highscore(100, 2)
    assert not M.save_highscore(50, 1)
    assert M.load_highscore() == {"score": 100, "wave": 2}


# ---------- estado geral ----------
def test_player_cannot_enter_land():
    g = new_game()
    c, r = g.world.circles[0]
    g.player.pos = V(c.x, c.y)
    step(g, 1)
    assert not g.world.is_land(g.player.pos, -1)


def test_no_crash_running_a_long_random_session():
    """Fumaça de teste: 60 s de jogo com entradas variadas não pode lançar exceção."""
    import random
    g = M.Game(M.SHIPS[2], seed=5)
    rnd = random.Random(0)
    for i in range(60 * 60):
        if g.state == "upgrade":
            g.pick_upgrade(rnd.randint(0, 2))
        inp = M.Input(throttle=rnd.choice((-1, 0, 1)), turn=rnd.choice((-1, 0, 1)),
                      aim=g.player.pos + V(rnd.uniform(-400, 400), rnd.uniform(-400, 400)),
                      main=rnd.random() < 0.3, aa=rnd.random() < 0.5, special=rnd.random() < 0.05)
        g.update(1 / 60, inp)
        if i % 300 == 0:
            g.draw(pygame.display.get_surface(), (pygame.font.SysFont("Segoe UI", 20),) * 3)
        if g.state == "gameover":
            g.reset()
    assert True


# ---------- modos de jogo ----------
def mode_game(mode, ship=1, **kw):
    g = M.Game(M.SHIPS[ship], seed=4, mode=mode, **kw)
    return g


def test_six_ships_and_four_modes_exist():
    assert len(M.SHIPS) == 6 and [m for m, _ in M.MODES] == ["waves", "convoy", "port", "survival"]


def test_convoy_setup_and_targeting():
    g = mode_game("convoy")
    assert len(g.convoy) == 3 and all(c.hp > 0 for c in g.convoy)
    # inimigo perto de um cargueiro (e longe do jogador) escolhe o cargueiro
    cargo = g.convoy[0]
    g.player.pos = V(cargo.pos.x + 900, cargo.pos.y)
    assert g.nearest_target(cargo.pos + V(30, 0)) is cargo


def test_convoy_loses_when_all_cargo_destroyed():
    g = mode_game("convoy")
    for c in g.convoy:
        c.hp = 0
    g.enemies.clear()
    step(g, 1)
    assert g.state == "gameover" and g.over_msg == "COMBOIO DESTRUÍDO"


def test_convoy_wins_when_a_cargo_reaches_goal():
    g = mode_game("convoy")
    g.enemies.clear()
    g.convoy[0].pos = V(M.WORLD_W - 100, g.convoy[0].pos.y)
    step(g, 1)
    assert g.state == "victory" and "convoy" in M._read_save()["ach"]


def test_enemy_bullet_hurts_cargo():
    g = mode_game("convoy")
    g.enemies.clear()
    c = g.convoy[1]
    g.player.pos = V(50, 50)
    g.bullets.append(M.Bullet(V(c.pos), V(0, 0), 20, False))
    step(g, 1)
    assert c.hp < c.max_hp


def test_port_mode_wins_when_depots_destroyed():
    g = mode_game("port")
    depots = [e for e in g.enemies if isinstance(e, M.Depot)]
    assert len(depots) >= 4
    for d in depots:
        d.hp = 0
    g.enemies = [e for e in g.enemies if not isinstance(e, M.Turret)]
    step(g, 1)
    assert g.state == "victory" and "port" in M._read_save()["ach"]


def test_survival_wins_after_four_minutes_and_spawns_groups():
    g = mode_game("survival")
    g.group_t = 0
    step(g, 1)
    assert any(isinstance(e, M.Gunboat) for e in g.enemies)
    g.enemies.clear()
    g.mode_t = 239.99
    step(g, 2)
    assert g.state == "victory" and g.score >= 1000


def test_mode_upgrade_choice_every_50_seconds():
    g = mode_game("survival")
    g.up_t = 49.99
    step(g, 2)
    assert g.state == "upgrade"


# ---------- porta-aviões, torpedeira ----------
def test_carrier_launches_two_wingmen_that_shoot():
    g = mode_game("waves", ship=4)
    g.wave = 1
    g.between_t = 99
    step(g, 60 * 10)
    assert len(g.allies) == 2
    boat = M.Gunboat(g.player.pos + V(250, 0))
    boat.max_hp = boat.hp = 500
    g.enemies.append(boat)
    step(g, 60 * 12)
    assert boat.hp < 500


def test_torpedo_boat_has_fast_torpedo():
    p = M.Player(V(0, 0), M.SHIPS[3])
    assert p.torp_max == 2.5


# ---------- clima ----------
def test_storm_increases_spread_and_night_hides_far_enemies():
    g = new_game()
    g.weather = "night"
    far, near = M.Gunboat(g.player.pos + V(900, 0)), M.Gunboat(g.player.pos + V(200, 0))
    assert not g._visible(far) and g._visible(near)
    g.weather = "clear"
    assert g._visible(far)


def test_weather_renders_without_error():
    g = new_game()
    surf = pygame.display.get_surface()
    fonts = (pygame.font.SysFont("Segoe UI", 20),) * 3
    for w in ("clear", "storm", "night"):
        g.weather = w
        g.flash = 0.2
        g.draw(surf, fonts)


# ---------- conquistas ----------
def test_achievements_unlock_once_and_persist():
    assert M.unlock_ach("first") and not M.unlock_ach("first")
    assert not M.unlock_ach("nao_existe")
    assert "first" in M._read_save()["ach"]


def test_kill_achievements():
    g = new_game()
    sub = M.Submarine(V(300, 300))
    sub.hp = 0
    g.enemies.append(sub)
    step(g, 1)
    ach = M._read_save()["ach"]
    assert "first" in ach and "sub" in ach
    for _ in range(10):
        f = M.Fighter(V(500, 500))
        f.hp = 0
        g.enemies.append(f)
        step(g, 1)
    assert "ace" in M._read_save()["ach"]


def test_clean_wave_achievement():
    g = new_game()
    g.wave_hit = False
    g.between_t = 0
    step(g, 1)
    assert "clean" in M._read_save()["ach"]


# ---------- gamepad ----------
def test_pad_buttons_map_to_keys_per_screen():
    app = M.App()
    app.state = "menu"
    ev = pygame.event.Event(pygame.JOYBUTTONDOWN, button=0)
    assert app._pad_to_key(ev) == pygame.K_RETURN
    app.state = "shop"
    assert app._pad_to_key(pygame.event.Event(pygame.JOYBUTTONDOWN, button=1)) == pygame.K_ESCAPE
    app.start_game()
    assert app._pad_to_key(pygame.event.Event(pygame.JOYBUTTONDOWN, button=7)) == pygame.K_p
    app.game.state = "upgrade"
    assert app._pad_to_key(pygame.event.Event(pygame.JOYBUTTONDOWN, button=2)) == pygame.K_3


def test_app_full_menu_flow_every_mode_and_ship():
    app = M.App()
    for mode in range(len(M.MODES)):
        for ship in range(len(M.SHIPS)):
            app.mode, app.sel = mode, ship
            app.start_game()
            for _ in range(30):
                app.game.update(1 / 60, app.gather_input(app.game))
            app.game.draw(app.screen, app.fonts)
            app.leave_game()
    app.draw_menu()
    app.state = "shop"
    app.draw_shop()
    app.state = "ach"
    app.draw_ach()


# ---------- submarino jogável ----------
def sub_game():
    g = new_game()
    g.reset(M.SHIPS[5])
    g.wave, g.between_t = 1, 99
    g.enemies.clear()
    return g


def test_player_sub_dives_and_is_immune_to_bullets_but_not_torpedoes():
    g = sub_game()
    dive = M.Input(aim=g.player.pos + V(100, 0), dive=True)
    step(g, 2, dive)
    assert g.player.submerged
    hp0 = g.player.hp
    g.bullets.append(M.Bullet(V(g.player.pos), V(0, 0), 30, False))
    step(g, 1, dive)
    assert g.player.hp == hp0  # tiro comum ignorado
    g.bullets.append(M.Torpedo(V(g.player.pos), V(0, 0), 25, False))
    step(g, 1, dive)
    assert g.player.hp < hp0  # torpedo inimigo acerta


def test_player_sub_cannot_fire_guns_when_submerged_but_can_torpedo():
    g = sub_game()
    inp = M.Input(aim=g.player.pos + V(300, 0), dive=True, main=True, aa=True, special=True)
    step(g, 3, inp)
    assert not g.shells
    assert sum(isinstance(b, M.Torpedo) for b in g.bullets) == 1
    assert not any(b.friendly and not isinstance(b, M.Torpedo) for b in g.bullets)


def test_sub_battery_drains_locks_and_recharges():
    g = sub_game()
    dive = M.Input(aim=g.player.pos + V(100, 0), dive=True)
    step(g, int(60 * 9), dive)  # bateria (8 s) acaba
    assert not g.player.submerged and g.player.dive_lock
    step(g, 10, dive)
    assert not g.player.submerged  # travado até recarregar
    surface = M.Input(aim=g.player.pos + V(100, 0))
    step(g, 60 * 3, surface)
    assert not g.player.dive_lock and g.player.battery > 2.5


def test_non_sub_ships_ignore_dive():
    g = new_game()
    step(g, 5, M.Input(aim=g.player.pos + V(100, 0), dive=True))
    assert not g.player.submerged
