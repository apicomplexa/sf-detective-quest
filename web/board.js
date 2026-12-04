(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const entryPanel = $('entry-panel');
  const boardShell = $('board-shell');
  const form = $('team-form');
  const viewport = $('viewport');
  const world = $('world');
  const cards = $('cards');
  const threads = $('threads');
  const status = $('board-status');
  const teamLabel = $('team-label');
  const clueCount = $('clue-count');
  const TEAM_KEY = 'quest-team-code';
  const cameraKey = () => `quest-board-camera:${team || 'guest'}`;
  let team = '';
  try { team = sessionStorage.getItem(TEAM_KEY) || ''; } catch (_) { /* storage is optional */ }
  let scale = 1;
  let x = 0;
  let y = 0;
  let pollTimer = 0;
  let busy = false;
  let data = null;
  let boardSignature = '';
  let teamGeneration = 0;
  let fitPending = false;

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const positions = {
    incident: { left: 785, top: 420 },
    suspects: [
      { left: 170, top: 145 }, { left: 1235, top: 145 },
      { left: 130, top: 610 }, { left: 1290, top: 610 },
      { left: 785, top: 730 }
    ]
  };

  function applyCamera() {
    world.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
    $('zoom-value').textContent = `${Math.round(scale * 100)}%`;
    try { sessionStorage.setItem(cameraKey(), JSON.stringify({x, y, scale})); } catch (_) { /* storage can be disabled */ }
  }
  function fitBoard() {
    const rect = viewport.getBoundingClientRect();
    const nodeRects = [...cards.querySelectorAll('.case-card, .empty-clues')].map((node) => ({
      right: node.offsetLeft + node.offsetWidth,
      bottom: node.offsetTop + node.offsetHeight
    }));
    const w = Math.max(1, ...nodeRects.map((node) => node.right)) + 70;
    const h = Math.max(1, ...nodeRects.map((node) => node.bottom)) + 70;
    scale = Math.min((rect.width - 30) / w, (rect.height - 30) / h, 1);
    x = (rect.width - w * scale) / 2;
    y = (rect.height - h * scale) / 2;
    applyCamera();
  }
  function positionForClue(slot, index) {
    const safeSlot = Number.isInteger(Number(slot)) && Number(slot) >= 0 ? Number(slot) : index;
    const col = safeSlot % 4;
    const row = Math.floor(safeSlot / 4);
    return { left: 165 + col * 355, top: 1000 + row * 150 };
  }
  function card(className, kicker, title, text, pos, id) {
    const article = document.createElement('article');
    article.className = `case-card ${className}`;
    article.dataset.cardId = id;
    article.style.left = `${pos.left}px`;
    article.style.top = `${pos.top}px`;
    article.innerHTML = `<span class="card-kicker">${escapeHtml(kicker)}</span><h2>${escapeHtml(title)}</h2>${text ? `<p>${escapeHtml(text)}</p>` : ''}`;
    cards.append(article);
    return article;
  }
  function drawBoard(payload) {
    data = payload;
    const signature = JSON.stringify(payload);
    if (signature === boardSignature) return;
    const isInitialBoard = !boardSignature;
    boardSignature = signature;
    cards.replaceChildren();
    threads.replaceChildren();
    threads.setAttribute('viewBox', '0 0 1900 1320');
    card('incident-card', 'ОБСТОЯТЕЛЬСТВА', payload.incident?.title || 'Происшествие', payload.incident?.text || '', positions.incident, 'incident');
    const suspectPoints = new Map();
    (payload.suspects || []).forEach((suspect, index) => {
      const pos = positions.suspects[index] || {left: 100 + (index % 4) * 350, top: 170 + Math.floor(index / 4) * 250};
      const node = card('suspect-card', `ЛИЦО ${String(index + 1).padStart(2, '0')}`, suspect.title || suspect.id, suspect.text || '', pos, suspect.id);
      suspectPoints.set(suspect.id, {x: pos.left + 135, y: pos.top + node.offsetHeight / 2});
    });
    const clueList = payload.clues || [];
    clueList.forEach((clue, index) => {
      const pos = positionForClue(clue.slot, index);
      const node = card('clue-card', `УЛИКА · ${String(Number(clue.slot) + 1 || index + 1).padStart(2, '0')}`, 'Материал дела', clue.text || '', pos, `clue-${clue.slot ?? index}`);
      const from = {x: pos.left + 131, y: pos.top};
      (clue.suspect_ids || []).forEach((suspectId) => {
        const to = suspectPoints.get(suspectId);
        if (!to) return;
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        const bend = Math.max(50, Math.abs(to.y - from.y) * .32);
        path.setAttribute('d', `M ${from.x} ${from.y} C ${from.x} ${from.y - bend}, ${to.x} ${to.y + bend}, ${to.x} ${to.y}`);
        path.setAttribute('class', 'thread');
        threads.append(path);
      });
      node.dataset.suspects = JSON.stringify(clue.suspect_ids || []);
    });
    clueCount.textContent = clueList.length ? `Улик на доске: ${clueList.length}` : 'Улик пока нет';
    if (!clueList.length) {
      const empty = document.createElement('div');
      empty.className = 'empty-clues';
      empty.textContent = 'Здесь появятся улики, открытые командой. Решайте загадки по QR-кодам и возвращайтесь на доску.';
      cards.append(empty);
    }
    if (isInitialBoard && fitPending) { fitBoard(); fitPending = false; }
  }
  async function fetchBoard() {
    if (!team || busy) return;
    busy = true;
    const requestTeam = team;
    const requestGeneration = teamGeneration;
    try {
      const response = await fetch('/api/board', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({team:requestTeam}), credentials:'same-origin', cache:'no-store'});
      const payload = await response.json();
      if (requestGeneration !== teamGeneration || requestTeam !== team) return;
      if (!response.ok) throw new Error(payload.error || 'Не удалось открыть доску. Проверьте код команды.');
      if (payload.incident && Array.isArray(payload.suspects) && Array.isArray(payload.clues)) {
        drawBoard(payload);
        status.textContent = navigator.onLine ? 'Доска обновлена' : 'Связь восстановлена · доска обновлена';
        status.classList.remove('offline');
      } else throw new Error('Сервер вернул неполные материалы дела.');
    } catch (error) {
      status.textContent = navigator.onLine ? error.message : 'Нет связи. Доска обновится автоматически, когда соединение восстановится.';
      status.classList.toggle('offline', !navigator.onLine);
    } finally { busy = false; }
  }
  function openBoard(initialPayload = null) {
    entryPanel.hidden = true;
    $('case-heading').hidden = false;
    boardShell.hidden = false;
    teamLabel.textContent = `КОМАНДА · ${team}`;
    if (initialPayload) drawBoard(initialPayload);
    let restoredCamera = false;
    try {
      const saved = JSON.parse(sessionStorage.getItem(cameraKey()) || 'null');
      if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y) && Number.isFinite(saved.scale) && saved.scale > 0.01 && saved.scale <= 2.2) {
        ({x, y, scale} = saved);
        restoredCamera = true;
      }
    } catch (_) { /* use a fresh camera */ }
    fitPending = !restoredCamera;
    if (initialPayload && fitPending) { fitBoard(); fitPending = false; }
    applyCamera();
    fetchBoard();
    clearInterval(pollTimer);
    pollTimer = setInterval(fetchBoard, 3000);
  }
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const input = $('team-code');
    team = input.value.trim();
    if (!team) return;
    $('entry-error').textContent = '';
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      const response = await fetch('/api/board', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({team}), credentials:'same-origin'});
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || 'Код команды не принят. Проверьте его у ведущего.');
      try { sessionStorage.setItem(TEAM_KEY, team); } catch (_) { /* the server cookie still identifies this browser */ }
      openBoard(payload);
    } catch (error) { $('entry-error').textContent = error.message || 'Не удалось подключиться. Попробуйте ещё раз.'; }
    finally { button.disabled = false; }
  });
  $('change-team').addEventListener('click', () => { teamGeneration++; boardSignature = ''; fitPending = false; clearInterval(pollTimer); try { sessionStorage.removeItem(TEAM_KEY); } catch (_) { /* storage is optional */ } team = ''; entryPanel.hidden = false; $('case-heading').hidden = true; boardShell.hidden = true; $('team-label').textContent = 'Командная доска'; });
  function zoomAtCenter(factor) {
    const next = Math.max(.18, Math.min(2.2, scale * factor));
    const centerX = viewport.clientWidth / 2;
    const centerY = viewport.clientHeight / 2;
    x = centerX - (centerX - x) * next / scale;
    y = centerY - (centerY - y) * next / scale;
    scale = next;
    applyCamera();
  }
  $('zoom-in').addEventListener('click', () => zoomAtCenter(1.18));
  $('zoom-out').addEventListener('click', () => zoomAtCenter(1 / 1.18));
  $('fit-board').addEventListener('click', fitBoard);
  let pointer = null;
  viewport.addEventListener('pointerdown', (event) => { if (event.target.closest('button')) return; pointer = {id:event.pointerId, sx:event.clientX, sy:event.clientY, x, y}; viewport.setPointerCapture(event.pointerId); });
  viewport.addEventListener('pointermove', (event) => { if (!pointer || event.pointerId !== pointer.id) return; x = pointer.x + event.clientX - pointer.sx; y = pointer.y + event.clientY - pointer.sy; applyCamera(); });
  const stopDrag = (event) => { if (pointer && event.pointerId === pointer.id) pointer = null; };
  viewport.addEventListener('pointerup', stopDrag);
  viewport.addEventListener('pointercancel', stopDrag);
  viewport.addEventListener('wheel', (event) => { if (!event.ctrlKey && Math.abs(event.deltaY) < Math.abs(event.deltaX)) return; event.preventDefault(); scale = Math.max(.25, Math.min(2.2, scale * (event.deltaY < 0 ? 1.08 : .92))); applyCamera(); }, {passive:false});
  window.addEventListener('resize', () => { if (!data) return; /* Keep the saved camera and user position. */ });
  window.addEventListener('online', fetchBoard);
  window.addEventListener('offline', () => { status.textContent = 'Нет связи. Доска обновится автоматически, когда соединение восстановится.'; status.classList.add('offline'); });
  if (team) { $('team-code').value = team; openBoard(); }
})();
