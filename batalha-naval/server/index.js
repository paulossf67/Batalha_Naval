const express = require('express');
const http = require('http');
const { Server } = require('socket.io');
const path = require('path');
const crypto = require('crypto');

const app = express();
const server = http.createServer(app);
const io = new Server(server);

app.use(express.static(path.join(__dirname, '../public')));

const PORT = process.env.PORT || 3000;

// ============== CONSTANTES DO JOGO ==============
const BOARD_SIZE = 12;

const UNIT_TYPES = {
  // Navios
  PORTA_AVIOES: { id: 'porta_avioes', name: 'Porta-Aviões', size: 5, type: 'ship', max: 1 },
  ENCOURACADO:  { id: 'encouracado',  name: 'Encouraçado',  size: 4, type: 'ship', max: 1 },
  CRUZEIRO:     { id: 'cruzador',     name: 'Cruzador',     size: 3, type: 'ship', max: 1 },
  SUBMARINO:    { id: 'submarino',    name: 'Submarino',    size: 3, type: 'ship', max: 1 },
  DESTROIER:    { id: 'destroier',    name: 'Destróier',    size: 2, type: 'ship', max: 1 },
  // Aeronaves
  BOMBARDEIRO:  { id: 'bombardeiro',  name: 'Bombardeiro',  size: 1, type: 'aircraft', max: 2, special: 'bomb_2x2' },
  CACA:         { id: 'caca',         name: 'Caça',         size: 1, type: 'aircraft', max: 2, special: 'move' },
  RECON:        { id: 'recon',        name: 'Reconhecimento', size: 1, type: 'aircraft', max: 1, special: 'reveal' }
};

// ============== ESTADO DAS SALAS ==============
const rooms = new Map(); // roomCode -> roomState

function createEmptyBoard() {
  return Array.from({ length: BOARD_SIZE }, () =>
    Array.from({ length: BOARD_SIZE }, () => null)
  );
}

function generateRoomCode() {
  let code;
  do {
    code = crypto.randomBytes(4).toString('hex').substring(0, 6).toUpperCase();
  } while (rooms.has(code));
  return code;
}

function createPlayer(id) {
  return {
    id,
    ready: false,
    board: createEmptyBoard(),        // tabuleiro com as unidades posicionadas
    shots: createEmptyBoard(),        // tiros que este jogador deu no inimigo
    reveals: {},                      // "row,col" -> info obtida por reconhecimento
    units: [],                        // lista de unidades com posições
    fightersMovedThisTurn: new Set(), // caças que já se moveram neste turno
    hasAttackedThisTurn: false        // já usou a ação de ataque no turno
  };
}

const FLEET_LIMITS = Object.fromEntries(Object.values(UNIT_TYPES).map(t => [t.id, t]));
const FLEET_SIZE = Object.values(UNIT_TYPES).reduce((n, t) => n + t.max, 0);

/**
 * Valida e instala a frota enviada por um jogador.
 * `units`: [{ type, positions: [{row, col}, ...] }]
 * Retorna { ok: true } ou { ok: false, message }.
 */
function installFleet(player, units) {
  if (!Array.isArray(units) || units.length !== FLEET_SIZE) {
    return { ok: false, message: 'Frota incompleta' };
  }

  const board = createEmptyBoard();
  const placed = [];
  const counts = {};

  for (const u of units) {
    const def = FLEET_LIMITS[u && u.type];
    if (!def) return { ok: false, message: 'Tipo de unidade inválido' };
    counts[def.id] = (counts[def.id] || 0) + 1;
    if (counts[def.id] > def.max) return { ok: false, message: `Unidades demais: ${def.name}` };

    const pos = u.positions;
    if (!Array.isArray(pos) || pos.length !== def.size) {
      return { ok: false, message: `Tamanho incorreto: ${def.name}` };
    }
    for (const p of pos) {
      if (!p || !Number.isInteger(p.row) || !Number.isInteger(p.col) || !isValidPosition(p.row, p.col)) {
        return { ok: false, message: 'Posição fora do tabuleiro' };
      }
    }
    const rows = pos.map(p => p.row);
    const cols = pos.map(p => p.col);
    const sameRow = rows.every(r => r === rows[0]);
    const sameCol = cols.every(c => c === cols[0]);
    const span = (arr) => Math.max(...arr) - Math.min(...arr);
    const contiguous = pos.length === 1 ||
      (sameRow && span(cols) === pos.length - 1) ||
      (sameCol && span(rows) === pos.length - 1);
    if (!contiguous) return { ok: false, message: `${def.name} deve ser contíguo em linha reta` };

    const unitId = `${def.id}-${counts[def.id]}`;
    for (const p of pos) {
      if (board[p.row][p.col] !== null) return { ok: false, message: 'Unidades sobrepostas' };
      board[p.row][p.col] = { unitId, type: def.id };
    }
    placed.push({
      unitId,
      type: def.id,
      size: def.size,
      hits: 0,
      positions: pos.map(p => ({ row: p.row, col: p.col }))
    });
  }

  player.board = board;
  player.units = placed;
  player.ready = true;
  return { ok: true };
}

function createRoom(hostId) {
  const code = generateRoomCode();
  const room = {
    code,
    players: { [hostId]: createPlayer(hostId) },
    hostId,
    guestId: null,
    phase: 'waiting', // waiting | placement | combat | finished
    currentTurn: null, // id do jogador da vez
    winner: null
  };
  rooms.set(code, room);
  return room;
}

// ============== LÓGICA DE MOVIMENTAÇÃO DOS CAÇAS ==============

/**
 * Verifica se uma posição está dentro do tabuleiro
 */
function isValidPosition(row, col) {
  return row >= 0 && row < BOARD_SIZE && col >= 0 && col < BOARD_SIZE;
}

/**
 * Verifica se a célula está livre (não tem nenhuma unidade)
 */
function isCellEmpty(board, row, col) {
  return board[row][col] === null;
}

/**
 * ============================================================
 * VALIDAÇÃO DE COLISÃO DETALHADA (Movimento de Caças)
 * ============================================================
 *
 * Esta função centraliza todas as regras de colisão ao tentar
 * mover um Caça para uma nova posição.
 *
 * Regras de colisão implementadas:
 *
 * 1. Limites do tabuleiro
 *    - A posição de destino deve estar dentro de 0..BOARD_SIZE-1
 *
 * 2. Célula ocupada por unidade viva
 *    - Não é permitido ocupar a mesma célula de qualquer outra unidade
 *      (navio ou aeronave) do próprio jogador.
 *    - Unidades inimigas não aparecem no board próprio, então não
 *      entram nesta verificação (fog of war).
 *
 * 3. Célula ocupada por unidade destruída (resto de naufrágio/abatimento)
 *    - Atualmente as células de unidades afundadas/abatidas ainda
 *      contêm a referência da unidade no board.
 *    - Por enquanto tratamos como ocupada (não se pode "passar por cima"
 *      de destroços). Isso pode ser relaxado no futuro se quisermos
 *      permitir movimento sobre unidades completamente destruídas.
 *
 * 4. Auto-colisão
 *    - O próprio caça que está se movendo não conta como ocupação
 *      (já é removido da posição antiga antes de colocar na nova).
 *
 * 5. Sobreposição de tamanho (preparado para o futuro)
 *    - Caças têm size = 1, então só verificamos a célula destino.
 *    - Se no futuro existir aeronave maior, esta função deve ser
 *      expandida para verificar todas as células que a unidade
 *      ocuparia.
 *
 * @param {Array} board          - Tabuleiro do jogador (matrix 12x12)
 * @param {number} targetRow     - Linha de destino
 * @param {number} targetCol     - Coluna de destino
 * @param {string} movingUnitId  - unitId do caça que está tentando se mover
 * @returns {{ valid: boolean, reason?: string, occupyingUnit?: object }}
 */
function validateCollision(board, targetRow, targetCol, movingUnitId) {
  // 1. Limites do tabuleiro
  if (!isValidPosition(targetRow, targetCol)) {
    return {
      valid: false,
      reason: 'Posição fora dos limites do tabuleiro'
    };
  }

  const cell = board[targetRow][targetCol];

  // 2 e 3. Célula vazia?
  if (cell === null) {
    return { valid: true };
  }

  // 4. Se a célula contém a própria unidade que está se movendo
  //    (não deveria acontecer porque removemos antes, mas por segurança)
  if (cell.unitId === movingUnitId) {
    return { valid: true };
  }

  // Célula ocupada por outra unidade
  return {
    valid: false,
    reason: 'Célula de destino ocupada por outra unidade',
    occupyingUnit: {
      unitId: cell.unitId,
      type: cell.type
    }
  };
}

/**
 * Retorna as posições adjacentes ortogonais (cima, baixo, esquerda, direita)
 * Caças se movem apenas ortogonalmente, 1 casa por turno.
 */
function getAdjacentPositions(row, col) {
  const directions = [
    [-1, 0], // cima
    [1, 0],  // baixo
    [0, -1], // esquerda
    [0, 1]   // direita
  ];
  return directions
    .map(([dr, dc]) => ({ row: row + dr, col: col + dc }))
    .filter(pos => isValidPosition(pos.row, pos.col));
}

/**
 * Encontra uma unidade pelo seu ID único no array de units do jogador
 */
function findUnitById(units, unitId) {
  return units.find(u => u.unitId === unitId);
}

/**
 * Move um Caça para uma nova posição.
 * Regras:
 * - Só pode mover unidades do tipo 'caca'
 * - Só pode mover 1 casa ortogonal por turno
 * - Não pode mover para célula ocupada
 * - Não pode mover o mesmo caça duas vezes no mesmo turno
 * - Só pode mover durante a fase de combate e no turno do jogador
 *
 * @returns {object} { success: boolean, message?: string, newBoard?: array, units?: array }
 */
function moveFighter(room, playerId, unitId, targetRow, targetCol) {
  const player = room.players[playerId];
  if (!player) {
    return { success: false, message: 'Jogador não encontrado' };
  }

  // Validações de fase e turno
  if (room.phase !== 'combat') {
    return { success: false, message: 'Só é possível mover caças durante a fase de combate' };
  }
  if (room.currentTurn !== playerId) {
    return { success: false, message: 'Não é o seu turno' };
  }

  // Verifica se o caça já se moveu neste turno
  if (player.fightersMovedThisTurn.has(unitId)) {
    return { success: false, message: 'Este caça já se moveu neste turno' };
  }

  // Encontra a unidade
  const unit = findUnitById(player.units, unitId);
  if (!unit) {
    return { success: false, message: 'Unidade não encontrada' };
  }

  if (unit.type !== 'caca') {
    return { success: false, message: 'Apenas caças podem se mover' };
  }

  // Verifica se a unidade ainda está viva
  if (unit.hits >= unit.size) {
    return { success: false, message: 'Este caça já foi abatido' };
  }

  const fromRow = unit.positions[0].row;
  const fromCol = unit.positions[0].col;

  // Valida posição de destino (limites)
  if (!isValidPosition(targetRow, targetCol)) {
    return { success: false, message: 'Posição fora do tabuleiro' };
  }

  // Verifica se é adjacente ortogonal (distância Manhattan = 1)
  const distance = Math.abs(targetRow - fromRow) + Math.abs(targetCol - fromCol);
  if (distance !== 1) {
    return { success: false, message: 'Caças só podem se mover 1 casa ortogonal por turno' };
  }

  // ========== VALIDAÇÃO DE COLISÃO DETALHADA ==========
  const collision = validateCollision(player.board, targetRow, targetCol, unitId);
  if (!collision.valid) {
    let msg = collision.reason;
    if (collision.occupyingUnit) {
      msg += ` (${collision.occupyingUnit.type})`;
    }
    return { success: false, message: msg };
  }

  // === EXECUTA O MOVIMENTO ===
  // 1. Remove a unidade da posição antiga no board
  player.board[fromRow][fromCol] = null;

  // 2. Coloca na nova posição
  player.board[targetRow][targetCol] = {
    unitId: unit.unitId,
    type: unit.type,
    owner: playerId
  };

  // 3. Atualiza a posição na lista de units
  unit.positions = [{ row: targetRow, col: targetCol }];

  // 4. Marca que este caça já se moveu neste turno
  player.fightersMovedThisTurn.add(unitId);

  return {
    success: true,
    message: `Caça movido de (${fromRow},${fromCol}) para (${targetRow},${targetCol})`,
    board: player.board,
    units: player.units,
    movedUnitId: unitId
  };
}

/**
 * Reseta o conjunto de caças movidos e a flag de ataque no início do turno do jogador
 */
function resetFighterMoves(room, playerId) {
  const player = room.players[playerId];
  if (player) {
    player.fightersMovedThisTurn.clear();
    player.hasAttackedThisTurn = false;
  }
}

/**
 * Retorna as posições válidas para onde um caça pode se mover
 * (usado pelo cliente para destacar células possíveis)
 * Usa a mesma função de validação de colisão para garantir consistência.
 */
function getValidMovePositions(room, playerId, unitId) {
  const player = room.players[playerId];
  if (!player) return [];

  const unit = findUnitById(player.units, unitId);
  if (!unit || unit.type !== 'caca' || unit.hits >= unit.size) return [];

  if (player.fightersMovedThisTurn.has(unitId)) return [];

  const fromRow = unit.positions[0].row;
  const fromCol = unit.positions[0].col;

  return getAdjacentPositions(fromRow, fromCol)
    .filter(pos => {
      const collision = validateCollision(player.board, pos.row, pos.col, unitId);
      return collision.valid;
    });
}

// ============== LÓGICA DE ATAQUE ==============

/**
 * ============================================================
 * VALIDAÇÃO DE ATAQUE DETALHADA
 * ============================================================
 *
 * Tipos de ataque suportados:
 *
 * 1. ATAQUE NORMAL (shot)
 *    - Qualquer jogador pode fazer
 *    - Atinge exatamente 1 célula
 *    - Resultado: 'hit' | 'miss' | 'sunk'
 *
 * 2. BOMBARDEIO (bomb_2x2) – exclusivo do Bombardeiro
 *    - Atinge uma área 2x2 a partir da célula escolhida (canto superior esquerdo)
 *    - Só pode ser usado se o jogador ainda tiver pelo menos 1 Bombardeiro vivo
 *    - Consome a ação de ataque do turno
 *
 * 3. RECONHECIMENTO (reveal) – exclusivo do Recon
 *    - Não causa dano
 *    - Revela o conteúdo de até 3 células adjacentes à célula alvo
 *    - Só pode ser usado se o jogador ainda tiver o Recon vivo
 *
 * Regras gerais de validação:
 *
 * A. Fase e turno
 *    - Só permitido na fase 'combat'
 *    - Deve ser o turno do jogador que está atacando
 *
 * B. Coordenadas
 *    - Todas as células do ataque devem estar dentro do tabuleiro
 *
 * C. Células já atacadas
 *    - Não é permitido atirar novamente em uma célula que já foi
 *      alvo de um ataque anterior (hit ou miss)
 *    - No caso do bombardeio 2x2, se QUALQUER célula da área já
 *      foi atacada, o ataque inteiro é rejeitado (para evitar
 *      sobreposição parcial confusa)
 *
 * D. Limite de ação por turno
 *    - Cada jogador pode realizar APENAS UM ataque por turno
 *      (normal, bombardeio ou reconhecimento)
 *    - Movimento de caças é independente do ataque
 *
 * E. Requisitos de unidade especial
 *    - Bombardeio exige pelo menos 1 Bombardeiro vivo
 *    - Reconhecimento exige o Recon vivo
 *
 * @returns {{ valid: boolean, reason?: string, cells?: Array<{row,col}>, attackType?: string }}
 */
function validateAttack(room, playerId, attackType, targetRow, targetCol) {
  const player = room.players[playerId];
  if (!player) {
    return { valid: false, reason: 'Jogador não encontrado' };
  }

  // A. Fase e turno
  if (room.phase !== 'combat') {
    return { valid: false, reason: 'Só é possível atacar durante a fase de combate' };
  }
  if (room.currentTurn !== playerId) {
    return { valid: false, reason: 'Não é o seu turno' };
  }

  // Já atacou neste turno?
  if (player.hasAttackedThisTurn) {
    return { valid: false, reason: 'Você já realizou um ataque neste turno' };
  }

  // B + C. Valida coordenadas e células já atacadas conforme o tipo
  if (attackType === 'shot') {
    return validateNormalShot(player, targetRow, targetCol);
  }

  if (attackType === 'bomb_2x2') {
    return validateBombAttack(player, targetRow, targetCol);
  }

  if (attackType === 'reveal') {
    return validateRevealAttack(player, targetRow, targetCol);
  }

  return { valid: false, reason: 'Tipo de ataque inválido' };
}

/**
 * Validação específica do ataque normal (1 célula)
 */
function validateNormalShot(player, row, col) {
  if (!isValidPosition(row, col)) {
    return { valid: false, reason: 'Posição fora do tabuleiro' };
  }

  // Já atirou nesta célula?
  if (player.shots[row][col] !== null) {
    return { valid: false, reason: 'Você já atirou nesta célula' };
  }

  return {
    valid: true,
    attackType: 'shot',
    cells: [{ row, col }]
  };
}

/**
 * Validação do bombardeio 2x2
 * targetRow/targetCol = canto superior esquerdo da área
 */
function validateBombAttack(player, startRow, startCol) {
  // Precisa ter pelo menos 1 bombardeiro vivo
  const hasAliveBomber = player.units.some(
    u => u.type === 'bombardeiro' && u.hits < u.size
  );
  if (!hasAliveBomber) {
    return { valid: false, reason: 'Você não possui Bombardeiro vivo para realizar este ataque' };
  }

  // Monta as 4 células da área 2x2
  const cells = [];
  for (let dr = 0; dr < 2; dr++) {
    for (let dc = 0; dc < 2; dc++) {
      const r = startRow + dr;
      const c = startCol + dc;
      if (!isValidPosition(r, c)) {
        return { valid: false, reason: 'Área do bombardeio sai dos limites do tabuleiro' };
      }
      cells.push({ row: r, col: c });
    }
  }

  // Nenhuma das células pode ter sido atacada antes
  for (const cell of cells) {
    if (player.shots[cell.row][cell.col] !== null) {
      return {
        valid: false,
        reason: `A célula (${cell.row},${cell.col}) da área já foi atacada anteriormente`
      };
    }
  }

  return {
    valid: true,
    attackType: 'bomb_2x2',
    cells
  };
}

/**
 * Validação do reconhecimento (revela células, sem dano)
 */
function validateRevealAttack(player, row, col) {
  // Precisa ter o recon vivo
  const hasAliveRecon = player.units.some(
    u => u.type === 'recon' && u.hits < u.size
  );
  if (!hasAliveRecon) {
    return { valid: false, reason: 'Você não possui Avião de Reconhecimento vivo' };
  }

  if (!isValidPosition(row, col)) {
    return { valid: false, reason: 'Posição fora do tabuleiro' };
  }

  // Células que serão reveladas: a própria + adjacentes ortogonais (até 5 no total)
  // Mas limitamos a 3 células para não ficar muito forte
  const adjacent = getAdjacentPositions(row, col);
  for (let i = adjacent.length - 1; i > 0; i--) { // embaralha para não favorecer uma direção
    const j = Math.floor(Math.random() * (i + 1));
    [adjacent[i], adjacent[j]] = [adjacent[j], adjacent[i]];
  }
  const candidates = [{ row, col }, ...adjacent.slice(0, 2)]; // máximo 3 células

  // Filtra apenas posições válidas (já garantido pelo getAdjacent)
  const cells = candidates.filter(p => isValidPosition(p.row, p.col));

  return {
    valid: true,
    attackType: 'reveal',
    cells
  };
}

/**
 * Executa o ataque após a validação ter passado.
 * Retorna o resultado detalhado de cada célula atingida.
 */
/**
 * ============================================================
 * LÓGICA DE AFUNDAMENTO (Sinking)
 * ============================================================
 *
 * Conceitos:
 *
 * - Cada unidade tem `size` (quantidade de células que ocupa) e `hits`
 *   (quantidade de células já atingidas).
 * - Uma unidade é considerada AFUNDADA / ABATIDA quando:
 *     unit.hits >= unit.size
 * - Como a validação de ataque impede atirar duas vezes na mesma célula,
 *   cada célula de uma unidade contribui no máximo +1 para `hits`.
 * - No caso de bombardeio 2x2, várias células da mesma unidade podem
 *   ser atingidas no mesmo ataque → hits aumenta de uma vez só.
 *
 * O que acontece quando uma unidade afunda:
 *
 * 1. Todas as células dessa unidade que foram atingidas neste ataque
 *    recebem o resultado 'sunk' (em vez de apenas a última).
 * 2. As células da unidade no board do defensor são marcadas com
 *    `sunk: true` (para que o próprio jogador veja os destroços e
 *    a validação de colisão continue tratando como ocupado).
 * 3. A unidade continua existindo em `player.units` (com hits >= size),
 *    mas é ignorada em verificações de "ainda vivo".
 * 4. Se NENHUMA unidade do defensor estiver viva, o jogo termina e
 *    o atacante é declarado vencedor.
 *
 * Observações importantes:
 * - Unidades de size 1 (aeronaves) afundam com um único acerto.
 * - Navios grandes precisam ser atingidos em todas as suas células.
 * - O resultado 'sunk' é mais forte que 'hit' e deve ser mostrado
 *   prioritariamente na UI.
 */
function executeAttack(room, attackerId, validationResult) {
  const attacker = room.players[attackerId];
  const defenderId = room.hostId === attackerId ? room.guestId : room.hostId;
  const defender = room.players[defenderId];

  if (!defender) {
    return { success: false, message: 'Defensor não encontrado' };
  }

  const results = [];
  // Guarda unidades que foram atingidas neste ataque para decidir
  // depois quais delas acabaram de afundar
  const unitsHitThisAttack = new Map(); // unitId -> unit

  for (const { row, col } of validationResult.cells) {
    // ---------- RECONHECIMENTO (sem dano) ----------
    if (validationResult.attackType === 'reveal') {
      const content = defender.board[row][col];
      const revealed = content
        ? { hasUnit: true, type: content.type, unitId: content.unitId }
        : { hasUnit: false };

      attacker.reveals[`${row},${col}`] = revealed;
      results.push({ row, col, result: 'revealed', ...revealed });
      continue;
    }

    // ---------- ATAQUE COM DANO ----------
    const content = defender.board[row][col];

    if (!content) {
      attacker.shots[row][col] = { result: 'miss' };
      results.push({ row, col, result: 'miss' });
      continue;
    }

    const unit = findUnitById(defender.units, content.unitId);
    if (!unit) {
      attacker.shots[row][col] = { result: 'miss' };
      results.push({ row, col, result: 'miss' });
      continue;
    }

    // Já estava afundada antes deste ataque? (não deveria acontecer
    // porque validação impede re-tiro, mas por segurança)
    if ((unit.hits || 0) >= unit.size) {
      attacker.shots[row][col] = { result: 'sunk', unitId: unit.unitId, type: unit.type };
      results.push({ row, col, result: 'sunk', unitId: unit.unitId, type: unit.type });
      continue;
    }

    // Aplica o dano
    unit.hits = (unit.hits || 0) + 1;
    unitsHitThisAttack.set(unit.unitId, unit);

    // Resultado temporário (pode virar 'sunk' no pós-processamento)
    const cellResult = {
      row,
      col,
      result: 'hit',
      unitId: unit.unitId,
      type: unit.type,
      hits: unit.hits,
      size: unit.size
    };

    attacker.shots[row][col] = {
      result: 'hit',
      unitId: unit.unitId,
      type: unit.type
    };

    results.push(cellResult);
  }

  // ========== PÓS-PROCESSAMENTO DE AFUNDAMENTO ==========
  // Agora que todos os hits do ataque foram aplicados, verificamos
  // quais unidades acabaram de atingir hits >= size.
  const newlySunkUnits = [];

  for (const unit of unitsHitThisAttack.values()) {
    if (unit.hits >= unit.size) {
      newlySunkUnits.push(unit);

      // Marca todas as células desta unidade no board do defensor
      // como destroços (sunk: true)
      for (const pos of unit.positions) {
        if (defender.board[pos.row] && defender.board[pos.row][pos.col]) {
          defender.board[pos.row][pos.col].sunk = true;
        }
      }

      // Atualiza os resultados das células deste ataque que pertencem
      // a esta unidade: troca 'hit' por 'sunk'
      for (const r of results) {
        if (r.unitId === unit.unitId && r.result === 'hit') {
          r.result = 'sunk';
        }
      }
      // Acertos de ataques anteriores nesta unidade também viram 'sunk'
      for (const shotRow of attacker.shots) {
        for (const shot of shotRow) {
          if (shot && shot.unitId === unit.unitId) shot.result = 'sunk';
        }
      }
    }
  }

  // Marca que o jogador já atacou neste turno
  attacker.hasAttackedThisTurn = true;

  // ========== CONDIÇÃO DE VITÓRIA ==========
  const defenderStillAlive = defender.units.some(u => (u.hits || 0) < u.size);
  if (!defenderStillAlive) {
    room.phase = 'finished';
    room.winner = attackerId;
  }

  return {
    success: true,
    attackType: validationResult.attackType,
    results,
    newlySunk: newlySunkUnits.map(u => {
      // Tenta encontrar o nome amigável na tabela de tipos
      const typeEntry = Object.values(UNIT_TYPES).find(t => t.id === u.type);
      return {
        unitId: u.unitId,
        type: u.type,
        name: typeEntry ? typeEntry.name : u.type
      };
    }),
    winner: room.winner || null
  };
}

// ============== SOCKET.IO ==============
const isInt = Number.isInteger;

function findRoomByPlayer(playerId) {
  for (const room of rooms.values()) {
    if (room.players[playerId]) return room;
  }
  return null;
}

io.on('connection', (socket) => {
  console.log(`Jogador conectado: ${socket.id}`);

  // Criar sala
  socket.on('createRoom', () => {
    if (findRoomByPlayer(socket.id)) {
      socket.emit('error', { message: 'Você já está em uma sala' });
      return;
    }
    const room = createRoom(socket.id);
    socket.join(room.code);
    socket.emit('roomCreated', { code: room.code, playerId: socket.id });
    console.log(`Sala criada: ${room.code}`);
  });

  // Entrar em sala
  socket.on('joinRoom', ({ code } = {}) => {
    if (findRoomByPlayer(socket.id)) {
      socket.emit('error', { message: 'Você já está em uma sala' });
      return;
    }
    const roomCode = typeof code === 'string' ? code.toUpperCase() : '';
    const room = rooms.get(roomCode);
    if (!room) {
      socket.emit('error', { message: 'Sala não encontrada' });
      return;
    }
    if (room.guestId) {
      socket.emit('error', { message: 'Sala já está cheia' });
      return;
    }
    if (room.phase !== 'waiting') {
      socket.emit('error', { message: 'Jogo já começou' });
      return;
    }

    room.guestId = socket.id;
    room.players[socket.id] = createPlayer(socket.id);
    room.phase = 'placement';
    socket.join(roomCode);

    io.to(roomCode).emit('playerJoined', {
      code: room.code,
      hostId: room.hostId,
      guestId: room.guestId,
      phase: room.phase
    });
  });

  // Enviar frota posicionada (equivale a "pronto")
  socket.on('placeFleet', ({ units } = {}) => {
    const room = findRoomByPlayer(socket.id);
    if (!room || room.phase !== 'placement') {
      socket.emit('error', { message: 'Não está na fase de posicionamento' });
      return;
    }
    const player = room.players[socket.id];
    if (player.ready) {
      socket.emit('error', { message: 'Frota já enviada' });
      return;
    }
    const result = installFleet(player, units);
    if (!result.ok) {
      socket.emit('error', { message: `Frota inválida: ${result.message}` });
      return;
    }
    socket.emit('fleetAccepted');

    const both = room.guestId && Object.values(room.players).every(p => p.ready);
    if (both) {
      room.phase = 'combat';
      room.currentTurn = room.hostId;
      io.to(room.code).emit('gameStart', { currentTurn: room.currentTurn });
    }
  });

  // Movimentar caça
  socket.on('moveFighter', ({ unitId, targetRow, targetCol } = {}) => {
    const room = findRoomByPlayer(socket.id);
    if (!room) {
      socket.emit('error', { message: 'Você não está em nenhuma sala' });
      return;
    }
    if (typeof unitId !== 'string' || !isInt(targetRow) || !isInt(targetCol)) return;

    const result = moveFighter(room, socket.id, unitId, targetRow, targetCol);

    if (result.success) {
      // O oponente não vê o movimento (fog of war)
      socket.emit('fighterMoved', {
        unitId: result.movedUnitId,
        board: result.board,
        units: result.units,
        message: result.message
      });
    } else {
      socket.emit('error', { message: result.message });
    }
  });

  // Solicitar posições válidas de movimento (para UI)
  socket.on('getValidMoves', ({ unitId } = {}) => {
    const room = findRoomByPlayer(socket.id);
    if (!room || typeof unitId !== 'string') return;

    const positions = getValidMovePositions(room, socket.id, unitId);
    socket.emit('validMoves', { unitId, positions });
  });

  // ========== ATAQUE ==========
  // attackType: 'shot' | 'bomb_2x2' | 'reveal'
  socket.on('attack', ({ attackType, targetRow, targetCol } = {}) => {
    const room = findRoomByPlayer(socket.id);
    if (!room) {
      socket.emit('error', { message: 'Você não está em nenhuma sala' });
      return;
    }
    if (!isInt(targetRow) || !isInt(targetCol)) return;

    const validation = validateAttack(room, socket.id, attackType, targetRow, targetCol);
    if (!validation.valid) {
      socket.emit('error', { message: validation.reason });
      return;
    }

    const result = executeAttack(room, socket.id, validation);
    if (!result.success) {
      socket.emit('error', { message: result.message });
      return;
    }

    // Atacante recebe tudo, inclusive o que o reconhecimento revelou
    socket.emit('attackResult', {
      attackType: result.attackType,
      results: result.results,
      newlySunk: result.newlySunk,
      winner: result.winner
    });

    // Defensor: reconhecimento não causa dano, então não vaza nada
    const defenderId = room.hostId === socket.id ? room.guestId : room.hostId;
    io.to(defenderId).emit('underAttack', {
      attackType: result.attackType,
      results: result.attackType === 'reveal' ? [] : result.results,
      newlySunk: result.attackType === 'reveal' ? [] : result.newlySunk,
      winner: result.winner
    });

    if (result.winner) {
      io.to(room.code).emit('gameOver', {
        winner: result.winner,
        message: result.winner === socket.id ? 'Você venceu!' : 'Você perdeu!'
      });
    }
  });

  socket.on('endTurn', () => {
    const room = findRoomByPlayer(socket.id);
    if (!room || room.phase !== 'combat' || room.currentTurn !== socket.id) return;

    const opponentId = room.hostId === socket.id ? room.guestId : room.hostId;
    room.currentTurn = opponentId;
    resetFighterMoves(room, opponentId);

    io.to(room.code).emit('turnChanged', { currentTurn: room.currentTurn });
  });

  socket.on('disconnect', () => {
    console.log(`Jogador desconectado: ${socket.id}`);
    const room = findRoomByPlayer(socket.id);
    if (!room) return;
    // Sala não é recuperável sem o jogador: avisa o outro e remove
    const otherId = room.hostId === socket.id ? room.guestId : room.hostId;
    if (otherId) io.to(otherId).emit('opponentLeft');
    rooms.delete(room.code);
  });
});

server.listen(PORT, () => {
  console.log(`Servidor rodando em http://localhost:${PORT}`);
});
