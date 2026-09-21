# Naval Combat

Ação naval em tempo real (pygame). Enfrente inimigos no **mar**, na **terra** e no **ar**.

    pip install pygame numpy
    python main.py

`numpy` é opcional: sem ele o jogo roda em silêncio.
Executável sem Python: `build_exe.bat` (cria `dist/NavalCombat.exe`).
Testes: `python -m pytest test_naval.py` (39 testes).

## Modos
| Modo | Objetivo |
|---|---|
| **Ondas** | Ondas infinitas; melhoria a cada onda; chefe a cada 5 |
| **Comboio** | Escolte 3 cargueiros até o outro lado do mapa; perde se todos afundarem |
| **Porto** | Destrua todos os depósitos da ilha inimiga, defendida por torres |
| **Sobrevivência** | Aguente 4 minutos de ataques constantes |

## Controles
| Teclado / mouse | Ação |
|---|---|
| W / S, A / D | acelera / ré, leme |
| Mouse | mira |
| Botão esquerdo | canhões principais (artilharia: mar e terra) |
| Botão direito / Espaço | metralhadoras antiaéreas (aviões) |
| E / Q | torpedo (só alvos no mar, inclusive submarinos submersos) |
| F / Shift (segurar) | mergulhar (só o Submarino): imune a tiros, sem canhões; consome bateria |
| 1 / 2 / 3 ou clique | melhoria |
| P / M / N / R / Esc | pausa / som / música / recomeçar / menu |
| Menu: ← →, ↑ ↓, TAB, S, C | navio, dificuldade, modo, loja, conquistas |

**Controle (gamepad, estilo Xbox):** sticks movem e miram; A ou RT canhões; B ou RB antiaéreas;
X ou LB torpedo; Y mergulha; Start pausa; no menu D-pad escolhe, A começa, Y troca o modo, X abre a loja.

## O que tem
- 6 navios: Destróier, Cruzador, Encouraçado, Torpedeira (torpedo a cada 2,5 s),
  Porta-aviões (lança 2 caças aliados) e Submarino (mergulha e fica imune a tiros)
- Inimigos: canhoneiras, torres, caças, bombardeiros, submarinos (só torpedo os atinge),
  minas flutuantes e chefes
- Clima: tempestade (tiros mais espalhados, navio mais lento) e noite (só se vê perto)
- 3 dificuldades, 10 melhorias por onda, loja permanente (moedas = pontos ÷ 10), 12 conquistas
- Fumaça e fogo em navios danificados, caixas de reparo, minimapa, sons e música gerados por código
- Recorde, moedas, compras e conquistas salvos em `highscore.json`
