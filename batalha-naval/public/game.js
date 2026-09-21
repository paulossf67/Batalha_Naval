const socket = io();

// ============== ESTADO LOCAL ==============
const state = {
  playerId: null,
  roomCode: null,
  phase: 'waiting',
  currentTurn: null,
  ownBoard: null,          // board próprio (unidades)
  units: [],
  shots: null,             // tiros que EU dei no inimigo (12x12)
  reveals: {},             // "row,col" -> { hasUnit, type } (reconhecimento)
  placement: { queue: [], horizontal: true, preview: [], valid: false, sent: false },
  selectedFighterId: null,
  validMoves: [],
  attackMode: 'shot',      // 'shot' | 'bomb_2x2' | 'reveal'
  bombPreview: []          // células destacadas no preview do bombardeio
};

// ============== ELEMENTOS DOM ==============
const screens = {
  lobby: document.getElementById('lobby'),
  game: document.getElementById('game')
};

// Ordem e tamanhos da frota (espelha o servidor)
const FLEET = [
  ['porta_avioes', 5], ['encouracado', 4], ['cruzador', 3], ['submarino', 3], ['destroier', 2],
  ['bombardeiro', 1], ['bombardeiro', 1], ['caca', 1], ['caca', 1], ['recon', 1]
];
const UNIT_NAMES = {
  porta_avioes: 'Porta-Aviões', encouracado: 'Encouraçado', cruzador: 'Cruzador',
  submarino: 'Submarino', destroier: 'Destróier', bombardeiro: 'Bombardeiro',
  caca: 'Caça', recon: 'Reconhecimento'
};

const els = {
  placementPanel: document.getElementById('placement-panel'),
  placeNext: document.getElementById('place-next'),
  btnRotate: document.getElementById('btn-rotate'),
  btnAuto: document.getElementById('btn-auto'),
  btnClear: document.getElementById('btn-clear'),
  btnReady: document.getElementById('btn-ready'),
  btnCreate: document.getElementById('btn-create'),
  btnJoin: document.getElementById('btn-join'),
  inputCode: document.getElementById('input-code'),
  lobbyStatus: document.getElementById('lobby-status'),
  roomCode: document.getElementById('room-code'),
  phaseLabel: document.getElementById('phase-label'),
  turnLabel: document.getElementById('turn-label'),
  ownBoard: document.getElementById('own-board'),
  enemyBoard: document.getElementById('enemy-board'),
  btnEndTurn: document.getElementById('btn-end-turn'),
  btnCancelMove: document.getElementById('btn-cancel-move'),
  moveHint: document.getElementById('move-hint'),
  attackHint: document.getElementById('attack-hint'),
  attackModeBar: document.getElementById('attack-mode-bar'),
  sunkBanner: document.getElementById('sunk-banner'),
  log: document.getElementById('log')
};

// ============== UTILITÁRIOS ==============
function log(msg, type = 'info') {
  const p = document.createElement('p');
  p.className = type;
  p.textContent = `[${new Date().toLocaleTimeString()}] ${msg}`;
  els.log.prepend(p);
}

// ============== ANIMAÇÕES COM JAVASCRIPT ==============

/**
 * Retorna a posição central de uma célula no tabuleiro (coordenadas de tela)
 */
function getCellCenter(boardEl, row, col) {
  const cell = boardEl.querySelector(`[data-row="${row}"][data-col="${col}"]`);
  if (!cell) return null;
  const rect = cell.getBoundingClientRect();
  const parentRect = boardEl.getBoundingClientRect();
  return {
    x: rect.left - parentRect.left + rect.width / 2,
    y: rect.top - parentRect.top + rect.height / 2,
    cell
  };
}

/**
 * Mostra texto flutuante acima de uma célula (HIT!, SUNK!, MISS, etc.)
 */
function spawnFloatingText(boardEl, row, col, text, type = 'hit') {
  const pos = getCellCenter(boardEl, row, col);
  if (!pos) return;

  const el = document.createElement('div');
  el.className = `floating-text ${type}`;
  el.textContent = text;
  el.style.left = `${pos.x}px`;
  el.style.top = `${pos.y - 10}px`;
  el.style.transform = 'translateX(-50%)';

  // Garante que o board tenha position relative
  if (getComputedStyle(boardEl).position === 'static') {
    boardEl.style.position = 'relative';
  }

  boardEl.appendChild(el);

  // Remove após a animação CSS terminar
  setTimeout(() => el.remove(), 1000);
}

/**
 * Cria partículas de explosão a partir de uma célula
 */
function spawnParticles(boardEl, row, col, color = '#ff5252', count = 8) {
  const pos = getCellCenter(boardEl, row, col);
  if (!pos) return;

  if (getComputedStyle(boardEl).position === 'static') {
    boardEl.style.position = 'relative';
  }

  for (let i = 0; i < count; i++) {
    const p = document.createElement('div');
    p.className = 'particle';
    p.style.left = `${pos.x}px`;
    p.style.top = `${pos.y}px`;
    p.style.background = color;
    p.style.transform = 'translate(-50%, -50%)';
    boardEl.appendChild(p);

    // Direção e distância aleatórias
    const angle = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.5;
    const dist = 20 + Math.random() * 30;
    const dx = Math.cos(angle) * dist;
    const dy = Math.sin(angle) * dist;
    const duration = 400 + Math.random() * 300;

    // Anima com Web Animations API
    p.animate(
      [
        { transform: 'translate(-50%, -50%) scale(1)', opacity: 1 },
        { transform: `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px)) scale(0)`, opacity: 0 }
      ],
      { duration, easing: 'ease-out', fill: 'forwards' }
    ).onfinish = () => p.remove();
  }
}

/**
 * Faz o tabuleiro tremer (screen shake)
 */
function shakeBoard(boardEl) {
  boardEl.classList.remove('shake');
  // Força reflow para reiniciar a animação
  void boardEl.offsetWidth;
  boardEl.classList.add('shake');
  setTimeout(() => boardEl.classList.remove('shake'), 400);
}

/**
 * Destaca temporariamente uma célula (flash amarelo)
 */
function flashCell(boardEl, row, col) {
  const cell = boardEl.querySelector(`[data-row="${row}"][data-col="${col}"]`);
  if (!cell) return;
  cell.classList.remove('flash-temp');
  void cell.offsetWidth;
  cell.classList.add('flash-temp');
  setTimeout(() => cell.classList.remove('flash-temp'), 350);
}

/**
 * Anima uma sequência de resultados de ataque (ideal para bombardeio 2x2)
 * Cada célula é revelada com um pequeno atraso, criando efeito em cascata.
 */
function animateAttackResults(boardEl, results) {
  results.forEach((r, index) => {
    setTimeout(() => {
      // Flash na célula
      flashCell(boardEl, r.row, r.col);

      // Texto flutuante
      const labels = {
        miss: 'MISS',
        hit: 'HIT!',
        sunk: 'SUNK!',
        revealed: r.hasUnit ? 'SHIP?' : 'CLEAR'
      };
      const type = r.result === 'revealed' ? 'reveal' : r.result;
      spawnFloatingText(boardEl, r.row, r.col, labels[r.result] || r.result.toUpperCase(), type);

      // Partículas em acertos e afundamentos
      if (r.result === 'hit') {
        spawnParticles(boardEl, r.row, r.col, '#ff5252', 6);
      } else if (r.result === 'sunk') {
        spawnParticles(boardEl, r.row, r.col, '#ff1744', 12);
        shakeBoard(boardEl);
      }
    }, index * 120); // atraso em cascata
  });
}

/**
 * Animação suave de movimento de caça (opcional, visual)
 * Destaca a célula de origem e destino.
 */
function animateFighterMove(boardEl, fromRow, fromCol, toRow, toCol) {
  flashCell(boardEl, fromRow, fromCol);
  setTimeout(() => flashCell(boardEl, toRow, toCol), 150);
}

function showScreen(name) {
  Object.values(screens).forEach(s => s.classList.remove('active'));
  screens[name].classList.add('active');
}

function showSunkBanner(text) {
  els.sunkBanner.textContent = text;
  els.sunkBanner.style.display = 'block';
  setTimeout(() => {
    els.sunkBanner.style.display = 'none';
  }, 3500);
}

function updateUI() {
  els.roomCode.textContent = state.roomCode || '----';
  els.phaseLabel.textContent = {
    waiting: 'Aguardando',
    placement: 'Posicionamento',
    combat: 'Combate',
    finished: 'Finalizado'
  }[state.phase] || state.phase;

  const isMyTurn = state.currentTurn === state.playerId;
  els.turnLabel.textContent = state.phase === 'combat'
    ? (isMyTurn ? 'SEU TURNO' : 'Turno do oponente')
    : '-';

  els.btnEndTurn.disabled = !(state.phase === 'combat' && isMyTurn);
  els.attackModeBar.style.display = (state.phase === 'combat') ? 'flex' : 'none';
}

// ============== CRIAÇÃO DOS TABULEIROS ==============
function createBoardGrid(container, isOwn) {
  container.innerHTML = '';
  for (let r = 0; r < 12; r++) {
    for (let c = 0; c < 12; c++) {
      const cell = document.createElement('div');
      cell.className = 'cell';
      cell.dataset.row = r;
      cell.dataset.col = c;

      if (isOwn) {
        cell.addEventListener('click', () => onOwnCellClick(r, c));
        cell.addEventListener('mouseenter', () => onOwnCellHover(r, c));
        cell.addEventListener('mouseleave', () => clearPlacePreview());
      } else {
        cell.addEventListener('click', () => onEnemyCellClick(r, c));
        cell.addEventListener('mouseenter', () => onEnemyCellHover(r, c));
        cell.addEventListener('mouseleave', () => clearBombPreview());
      }

      container.appendChild(cell);
    }
  }
}

// ============== RENDER — TABULEIRO PRÓPRIO ==============
function renderOwnBoard() {
  if (!state.ownBoard) return;

  const cells = els.ownBoard.querySelectorAll('.cell');
  cells.forEach(cell => {
    const r = +cell.dataset.row;
    const c = +cell.dataset.col;
    const content = state.ownBoard[r][c];

    cell.className = 'cell';
    cell.textContent = '';

    if (content) {
      // Unidade afundada / destroços
      if (content.sunk) {
        cell.classList.add('wreck');
      } else if (content.type === 'caca') {
        cell.classList.add('fighter');
        cell.textContent = '✈';
      } else if (content.type === 'bombardeiro') {
        cell.classList.add('aircraft');
        cell.textContent = '💣';
      } else if (content.type === 'recon') {
        cell.classList.add('aircraft');
        cell.textContent = '👁';
      } else {
        cell.classList.add('ship');
        cell.textContent = '■';
      }
    }

    // Seleção de caça
    if (state.selectedFighterId && content && content.unitId === state.selectedFighterId) {
      cell.classList.add('selected');
    }

    // Células válidas de movimento
    if (state.validMoves.some(p => p.row === r && p.col === c)) {
      cell.classList.add('valid-move');
    }

    // Preview do posicionamento
    if (state.placement.preview.some(p => p.row === r && p.col === c)) {
      cell.classList.add(state.placement.valid ? 'place-ok' : 'place-bad');
    }
  });
}

// ============== POSICIONAMENTO ==============
function startPlacement() {
  state.ownBoard = Array.from({ length: 12 }, () => Array(12).fill(null));
  state.units = [];
  state.reveals = {};
  state.placement = { queue: FLEET.slice(), horizontal: true, preview: [], valid: false, sent: false };
  els.placementPanel.style.display = 'flex';
  updatePlacementUI();
  renderOwnBoard();
  renderEnemyBoard();
}

function updatePlacementUI() {
  const pl = state.placement;
  if (pl.sent) {
    els.placeNext.textContent = 'Aguardando o oponente...';
  } else if (pl.queue.length) {
    const [type, size] = pl.queue[0];
    els.placeNext.textContent =
      `Posicione: ${UNIT_NAMES[type]} (${size}) — ${pl.horizontal ? 'horizontal' : 'vertical'}`;
  } else {
    els.placeNext.textContent = 'Frota completa! Clique em Pronto.';
  }
  els.btnReady.disabled = pl.sent || pl.queue.length > 0;
  [els.btnRotate, els.btnAuto, els.btnClear].forEach(b => { b.disabled = pl.sent; });
}

function placementCells(row, col) {
  const pl = state.placement;
  if (!pl.queue.length) return [];
  const size = pl.queue[0][1];
  return Array.from({ length: size }, (_, i) => ({
    row: pl.horizontal ? row : row + i,
    col: pl.horizontal ? col + i : col
  }));
}

function cellsFree(cells) {
  return cells.length > 0 && cells.every(p =>
    p.row >= 0 && p.row < 12 && p.col >= 0 && p.col < 12 && !state.ownBoard[p.row][p.col]);
}

function placeUnit(type, size, cells) {
  const n = state.units.filter(u => u.type === type).length + 1;
  const unitId = `${type}-${n}`;
  cells.forEach(p => { state.ownBoard[p.row][p.col] = { unitId, type, owner: state.playerId }; });
  state.units.push({ unitId, type, size, hits: 0, positions: cells.map(p => ({ ...p })) });
}

function onOwnCellHover(row, col) {
  const pl = state.placement;
  if (state.phase !== 'placement' || pl.sent) return;
  pl.preview = placementCells(row, col);
  pl.valid = cellsFree(pl.preview);
  renderOwnBoard();
}

function clearPlacePreview() {
  if (!state.placement.preview.length) return;
  state.placement.preview = [];
  renderOwnBoard();
}

function placeAt(row, col) {
  const pl = state.placement;
  if (pl.sent || !pl.queue.length) return;
  const cells = placementCells(row, col);
  if (!cellsFree(cells)) {
    log('Posição inválida', 'error');
    return;
  }
  const [type, size] = pl.queue.shift();
  placeUnit(type, size, cells);
  pl.preview = [];
  updatePlacementUI();
  renderOwnBoard();
}

function autoPlaceFleet() {
  for (let attempt = 0; attempt < 50; attempt++) {
    state.ownBoard = Array.from({ length: 12 }, () => Array(12).fill(null));
    state.units = [];
    let ok = true;
    for (const [type, size] of FLEET) {
      let done = false;
      for (let t = 0; t < 200 && !done; t++) {
        const horizontal = Math.random() < 0.5;
        const row = Math.floor(Math.random() * (horizontal ? 12 : 13 - size));
        const col = Math.floor(Math.random() * (horizontal ? 13 - size : 12));
        const cells = Array.from({ length: size }, (_, i) => ({
          row: horizontal ? row : row + i,
          col: horizontal ? col + i : col
        }));
        if (cellsFree(cells)) {
          placeUnit(type, size, cells);
          done = true;
        }
      }
      if (!done) { ok = false; break; }
    }
    if (ok) {
      state.placement.queue = [];
      state.placement.preview = [];
      updatePlacementUI();
      renderOwnBoard();
      return;
    }
  }
}

// ============== RENDER — TABULEIRO INIMIGO ==============
function renderEnemyBoard() {
  if (!state.shots) {
    // Inicializa shots vazio se ainda não existir
    state.shots = Array.from({ length: 12 }, () => Array(12).fill(null));
  }

  const cells = els.enemyBoard.querySelectorAll('.cell');
  cells.forEach(cell => {
    const r = +cell.dataset.row;
    const c = +cell.dataset.col;
    const shot = state.shots[r][c];

    cell.className = 'cell';
    cell.textContent = '';

    if (shot) {
      if (shot.result === 'miss') {
        cell.classList.add('miss');
      } else if (shot.result === 'hit') {
        cell.classList.add('hit');
      } else if (shot.result === 'sunk') {
        cell.classList.add('sunk');
      }
    } else if (state.reveals[`${r},${c}`]) {
      cell.classList.add('revealed');
      cell.classList.add(state.reveals[`${r},${c}`].hasUnit ? 'has-unit' : 'empty');
    }

    // Preview do bombardeio
    if (state.bombPreview.some(p => p.row === r && p.col === c)) {
      cell.classList.add('bomb-preview');
    }
  });
}

// ============== MOVIMENTO DE CAÇAS ==============
function onOwnCellClick(row, col) {
  if (state.phase === 'placement') {
    placeAt(row, col);
    return;
  }
  if (state.phase !== 'combat') {
    log('Só é possível mover caças na fase de combate', 'error');
    return;
  }
  if (state.currentTurn !== state.playerId) {
    log('Não é o seu turno', 'error');
    return;
  }

  const content = state.ownBoard?.[row]?.[col];

  if (content && content.type === 'caca' && !content.sunk) {
    selectFighter(content.unitId);
    return;
  }

  if (state.selectedFighterId) {
    const isValid = state.validMoves.some(p => p.row === row && p.col === col);
    if (isValid) {
      socket.emit('moveFighter', {
        unitId: state.selectedFighterId,
        targetRow: row,
        targetCol: col
      });
      log(`Movendo caça para (${row},${col})...`);
    } else {
      log('Posição inválida para movimento', 'error');
    }
  }
}

function selectFighter(unitId) {
  if (state.selectedFighterId === unitId) {
    clearSelection();
    return;
  }
  state.selectedFighterId = unitId;
  state.validMoves = [];
  els.btnCancelMove.style.display = 'inline-block';
  els.moveHint.textContent = 'Clique em uma célula verde para mover o Caça (1 casa ortogonal).';
  socket.emit('getValidMoves', { unitId });
  renderOwnBoard();
}

function clearSelection() {
  state.selectedFighterId = null;
  state.validMoves = [];
  els.btnCancelMove.style.display = 'none';
  els.moveHint.textContent = 'Clique em um Caça (✈) para movê-lo ou selecione um modo de ataque e clique no tabuleiro inimigo.';
  renderOwnBoard();
}

// ============== ATAQUE NO TABULEIRO INIMIGO ==============
function onEnemyCellClick(row, col) {
  if (state.phase !== 'combat') {
    log('Só é possível atacar na fase de combate', 'error');
    return;
  }
  if (state.currentTurn !== state.playerId) {
    log('Não é o seu turno', 'error');
    return;
  }

  // Já atirou nesta célula? (reconhecimento não é bloqueado; bomba é validada no servidor)
  if (state.attackMode === 'shot' && state.shots?.[row]?.[col]) {
    log('Você já atacou esta célula', 'error');
    return;
  }

  // Limpa seleção de movimento se estiver ativa
  clearSelection();

  socket.emit('attack', {
    attackType: state.attackMode,
    targetRow: row,
    targetCol: col
  });

  const modeNames = {
    shot: 'Tiro normal',
    bomb_2x2: 'Bombardeio 2×2',
    reveal: 'Reconhecimento'
  };
  log(`Atacando (${row},${col}) com ${modeNames[state.attackMode]}...`);
}

function onEnemyCellHover(row, col) {
  if (state.attackMode !== 'bomb_2x2') return;
  if (state.phase !== 'combat' || state.currentTurn !== state.playerId) return;

  // Mostra preview da área 2x2
  state.bombPreview = [];
  for (let dr = 0; dr < 2; dr++) {
    for (let dc = 0; dc < 2; dc++) {
      const r = row + dr;
      const c = col + dc;
      if (r >= 0 && r < 12 && c >= 0 && c < 12) {
        state.bombPreview.push({ row: r, col: c });
      }
    }
  }
  renderEnemyBoard();
}

function clearBombPreview() {
  if (state.bombPreview.length === 0) return;
  state.bombPreview = [];
  renderEnemyBoard();
}

// ============== EVENTOS SOCKET ==============
socket.on('connect', () => {
  state.playerId = socket.id;
  log('Conectado ao servidor');
});

socket.on('roomCreated', ({ code, playerId }) => {
  state.roomCode = code;
  state.playerId = playerId;
  els.lobbyStatus.textContent = `Sala criada! Código: ${code}. Aguardando oponente...`;
  log(`Sala criada: ${code}`);
});

socket.on('playerJoined', ({ code, hostId, guestId, phase }) => {
  state.roomCode = code;
  state.phase = phase;
  showScreen('game');
  createBoardGrid(els.ownBoard, true);
  createBoardGrid(els.enemyBoard, false);
  state.shots = Array.from({ length: 12 }, () => Array(12).fill(null));
  updateUI();
  log('Oponente entrou! Posicione sua frota.');
  startPlacement();
});

socket.on('fleetAccepted', () => {
  state.placement.sent = true;
  updatePlacementUI();
  log('Frota enviada. Aguardando o oponente...', 'success');
});

socket.on('gameStart', ({ currentTurn }) => {
  state.phase = 'combat';
  state.currentTurn = currentTurn;
  els.placementPanel.style.display = 'none';
  clearPlacePreview();
  updateUI();
  log(currentTurn === state.playerId ? 'Combate iniciado! Você começa.' : 'Combate iniciado! O oponente começa.', 'success');
});

socket.on('opponentLeft', () => {
  state.phase = 'finished';
  updateUI();
  showSunkBanner('O oponente desconectou. Voltando ao lobby...');
  setTimeout(() => location.reload(), 3000);
});

socket.on('validMoves', ({ unitId, positions }) => {
  if (state.selectedFighterId !== unitId) return;
  state.validMoves = positions;
  renderOwnBoard();
  if (positions.length === 0) {
    log('Este caça não tem movimentos disponíveis', 'error');
  }
});

socket.on('fighterMoved', ({ unitId, board, units, message }) => {
  // Captura posição antiga antes de atualizar (para animação)
  const oldUnit = state.units.find(u => u.unitId === unitId);
  const from = oldUnit?.positions?.[0];

  state.ownBoard = board;
  state.units = units;
  clearSelection();
  renderOwnBoard();

  // Animação de movimento
  const newUnit = units.find(u => u.unitId === unitId);
  const to = newUnit?.positions?.[0];
  if (from && to) {
    animateFighterMove(els.ownBoard, from.row, from.col, to.row, to.col);
  }

  log(message, 'success');
});

socket.on('turnChanged', ({ currentTurn }) => {
  state.currentTurn = currentTurn;
  clearSelection();
  clearBombPreview();
  updateUI();
  const isMyTurn = currentTurn === state.playerId;
  log(isMyTurn ? 'É o seu turno! Mova caças e/ou ataque.' : 'Turno do oponente.');
});

// ----- Resultado do MEU ataque -----
socket.on('attackResult', ({ attackType, results, newlySunk, winner }) => {
  // Atualiza o board de shots local
  results.forEach(r => {
    if (r.result === 'revealed') {
      state.reveals[`${r.row},${r.col}`] = { hasUnit: r.hasUnit, type: r.type };
    } else {
      state.shots[r.row][r.col] = { result: r.result, unitId: r.unitId, type: r.type };
    }
  });
  // Acertos anteriores em unidades afundadas agora também viram 'sunk'
  (newlySunk || []).forEach(u => {
    state.shots.forEach(row => row.forEach(shot => {
      if (shot && shot.unitId === u.unitId) shot.result = 'sunk';
    }));
  });

  renderEnemyBoard();

  // ===== ANIMAÇÕES JS =====
  animateAttackResults(els.enemyBoard, results);

  // Log por célula
  results.forEach(r => {
    if (r.result === 'miss') {
      log(`Água em (${r.row},${r.col})`, 'info');
    } else if (r.result === 'hit') {
      log(`💥 ACERTO em (${r.row},${r.col}) — ${r.type}`, 'success');
    } else if (r.result === 'sunk') {
      log(`☠️ AFUNDADO em (${r.row},${r.col}) — ${r.type}`, 'sunk');
    } else if (r.result === 'revealed') {
      const info = r.hasUnit ? `unidade (${r.type})` : 'água';
      log(`👁 Revelado (${r.row},${r.col}): ${info}`, 'info');
    }
  });

  // Banner de afundamento
  if (newlySunk && newlySunk.length > 0) {
    const names = newlySunk.map(u => u.name || u.type).join(', ');
    showSunkBanner(`☠️ Você afundou: ${names}!`);
    log(`Unidades afundadas: ${names}`, 'sunk');
  }

  if (winner) {
    const msg = winner === state.playerId ? '🏆 VOCÊ VENCEU!' : '💀 Você perdeu...';
    showSunkBanner(msg);
    log(msg, winner === state.playerId ? 'success' : 'error');
    state.phase = 'finished';
    updateUI();
  }
});

// ----- Fui atacado -----
socket.on('underAttack', ({ attackType, results, newlySunk, winner }) => {
  // Atualiza o próprio board com os hits recebidos (marca sunk se necessário)
  (newlySunk || []).forEach(u => {
    const unit = state.units.find(x => x.unitId === u.unitId);
    if (unit) {
      unit.positions.forEach(p => {
        const cell = state.ownBoard?.[p.row]?.[p.col];
        if (cell) cell.sunk = true;
      });
    }
  });

  renderOwnBoard();

  // ===== ANIMAÇÕES JS (no próprio tabuleiro) =====
  animateAttackResults(els.ownBoard, results);
  // Tremer sempre que receber qualquer dano
  if (results.some(r => r.result === 'hit' || r.result === 'sunk')) {
    shakeBoard(els.ownBoard);
  }

  results.forEach(r => {
    if (r.result === 'miss') {
      log(`Oponente errou em (${r.row},${r.col})`, 'info');
    } else if (r.result === 'hit') {
      log(`💥 Seu ${r.type} foi atingido em (${r.row},${r.col})!`, 'error');
    } else if (r.result === 'sunk') {
      log(`☠️ Seu ${r.type} foi AFUNDADO em (${r.row},${r.col})!`, 'sunk');
    }
  });

  if (newlySunk && newlySunk.length > 0) {
    const names = newlySunk.map(u => u.name || u.type).join(', ');
    showSunkBanner(`☠️ Seu(s) ${names} foi(ram) afundado(s)!`);
  }

  if (winner) {
    const msg = winner === state.playerId ? '🏆 VOCÊ VENCEU!' : '💀 Você perdeu...';
    showSunkBanner(msg);
    log(msg, winner === state.playerId ? 'success' : 'error');
    state.phase = 'finished';
    updateUI();
  }
});

socket.on('gameOver', ({ winner, message }) => {
  state.phase = 'finished';
  updateUI();
  showSunkBanner(message);
  log(message, winner === state.playerId ? 'success' : 'error');
});

socket.on('error', ({ message }) => {
  log(message, 'error');
});

// ============== BOTÕES E MODOS DE ATAQUE ==============
els.btnCreate.addEventListener('click', () => {
  socket.emit('createRoom');
});

els.btnJoin.addEventListener('click', () => {
  const code = els.inputCode.value.trim().toUpperCase();
  if (!code) return;
  socket.emit('joinRoom', { code });
});

els.btnEndTurn.addEventListener('click', () => {
  socket.emit('endTurn');
  clearSelection();
  clearBombPreview();
});

els.btnRotate.addEventListener('click', () => {
  state.placement.horizontal = !state.placement.horizontal;
  updatePlacementUI();
});
els.btnAuto.addEventListener('click', autoPlaceFleet);
els.btnClear.addEventListener('click', () => startPlacement());
els.btnReady.addEventListener('click', () => {
  socket.emit('placeFleet', {
    units: state.units.map(u => ({ type: u.type, positions: u.positions }))
  });
});
document.addEventListener('keydown', (e) => {
  if ((e.key === 'r' || e.key === 'R') && state.phase === 'placement' && !state.placement.sent
      && document.activeElement.tagName !== 'INPUT') {
    state.placement.horizontal = !state.placement.horizontal;
    updatePlacementUI();
  }
});

els.btnCancelMove.addEventListener('click', () => {
  clearSelection();
});

// Seletor de modo de ataque
document.querySelectorAll('.mode-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.mode-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    state.attackMode = btn.dataset.mode;
    clearBombPreview();

    const hints = {
      shot: 'Clique em uma célula do tabuleiro inimigo para atirar.',
      bomb_2x2: 'Clique no canto superior esquerdo da área 2×2 que deseja bombardear.',
      reveal: 'Clique em uma célula para revelar ela e adjacentes (sem causar dano).'
    };
    els.attackHint.textContent = hints[state.attackMode];
    log(`Modo de ataque: ${btn.textContent.trim()}`);
  });
});
