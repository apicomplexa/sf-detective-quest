(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const id = decodeURIComponent(location.pathname.split('/').filter(Boolean).pop() || '');
  const form = $('answer-form');
  const submitButton = form.querySelector('button[type=submit]');
  let busy = false;
  let submitted = false;
  let team = '';
  $('puzzle-id').textContent = 'МАТЕРИАЛ ЗАГАДКИ';
  const showAccepted = () => { submitted = true; form.hidden = true; $('accepted').hidden = false; };
  const showError = (message) => { $('submit-error').textContent = message; };
  async function loadPuzzle() {
    try {
      const response = await fetch(`/api/q/${encodeURIComponent(id)}`, {credentials:'same-origin', cache:'no-store'});
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || 'Не удалось загрузить загадку. Проверьте ссылку.');
      $('puzzle-title').textContent = payload.prompt || 'Загадка';
      $('puzzle-hint').textContent = payload.hint || '';
      if (payload.image) {
        const image = $('puzzle-image');
        image.src = payload.image;
        image.alt = `Иллюстрация к загадке ${id}`;
        $('image-wrap').hidden = false;
        $('large-image').src = payload.image;
        $('large-image').alt = image.alt;
      }
      if (payload.submitted) showAccepted();
      else form.hidden = false;
      $('load-error').hidden = true;
    } catch (error) {
      $('puzzle-title').textContent = 'Не удалось открыть материал';
      form.hidden = true;
      $('load-error-text').textContent = `${error.message || 'Ошибка соединения.'} `;
      $('load-error').hidden = false;
    }
  }
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (busy || submitted) return;
    const answer = $('answer').value.trim();
    team = $('team-code').value.trim();
    if (!answer || !team) { showError('Введите код команды и ответ.'); return; }
    showError(''); busy = true; submitButton.disabled = true;
    try {
      const response = await fetch(`/api/q/${encodeURIComponent(id)}`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({team, answer}), credentials:'same-origin'});
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || 'Ответ не принят. Проверьте код команды и попробуйте ещё раз.');
      if (!payload.submitted) throw new Error('Сервер не подтвердил ответ. Попробуйте ещё раз.');
      try { sessionStorage.setItem('quest-team-code', team); } catch (_) { /* do not block submission */ }
      showAccepted();
    } catch (error) { showError(error.message || 'Нет связи. Проверьте подключение и отправьте ответ ещё раз.'); }
    finally { busy = false; submitButton.disabled = false; }
  });
  $('retry-load').addEventListener('click', () => { $('puzzle-title').textContent = 'Загрузка загадки…'; $('load-error').hidden = true; loadPuzzle(); });
  const dialog = $('image-dialog');
  $('image-zoom').addEventListener('click', () => dialog.showModal());
  $('puzzle-image').addEventListener('click', () => dialog.showModal());
  $('close-image').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
  loadPuzzle();
})();
