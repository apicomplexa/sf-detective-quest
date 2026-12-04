const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');

class Element {
  constructor(id = '') {
    this.id = id;
    this.hidden = false;
    this.value = '';
    this.textContent = '';
    this.innerHTML = '';
    this.style = {};
    this.dataset = {};
    this.children = [];
    this.listeners = {};
    this.disabled = false;
    this.className = '';
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  async dispatch(type, event = {}) {
    let result;
    for (const fn of this.listeners[type] || []) result = await fn({ preventDefault() {}, target: this, pointerId: 1, clientX: 0, clientY: 0, ...event });
    return result;
  }
  append(child) { this.children.push(child); }
  replaceChildren(...children) { this.children = children; }
  querySelector() { return this.submitButton; }
  querySelectorAll(selector) { return selector.includes('case-card') ? this.children.filter((child) => child.className.includes('case-card') || child.className.includes('empty-clues')) : []; }
  setAttribute() {}
  setPointerCapture() {}
  closest() { return null; }
  get offsetLeft() { return Number.parseFloat(this.style.left) || 0; }
  get offsetTop() { return Number.parseFloat(this.style.top) || 0; }
  get offsetWidth() { return this.className.includes('incident-card') ? 330 : this.className.includes('clue-card') ? 262 : this.className.includes('empty-clues') ? 300 : 270; }
  get offsetHeight() { return this.className.includes('incident-card') ? 170 : 130; }
  getBoundingClientRect() { return { width: 0, height: 0 }; }
}

test('opening a board with a hidden zero-sized viewport creates a valid camera and zoom controls work', async () => {
  const ids = ['entry-panel','board-shell','team-form','viewport','world','cards','threads','board-status','team-label','clue-count','team-code','entry-error','case-heading','change-team','zoom-in','zoom-out','zoom-value','fit-board'];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element(id)]));
  const viewport = elements.viewport;
  const shell = elements['board-shell'];
  shell.hidden = true;
  viewport.clientWidth = 320;
  viewport.clientHeight = 500;
  viewport.getBoundingClientRect = () => shell.hidden ? {width:0,height:0} : {width:320,height:500};
  const form = elements['team-form'];
  form.submitButton = new Element('submit-button');
  form.querySelector = () => form.submitButton;
  elements.cards.querySelectorAll = () => elements.cards.children.filter((child) => child.className.includes('case-card') || child.className.includes('empty-clues'));
  const storage = new Map();
  const sessionStorage = {getItem: (key) => storage.get(key) || null, setItem: (key, value) => storage.set(key, String(value)), removeItem: (key) => storage.delete(key)};
  const payload = {
    incident: {title:'Происшествие', text:'Описание'},
    suspects: [{id:'s1',title:'Подозреваемый',text:'Профиль'}],
    clues: []
  };
  const context = {
    document: {getElementById: (id) => elements[id], createElement: () => new Element(), createElementNS: () => new Element()},
    window: {addEventListener() {}},
    navigator: {onLine: true},
    sessionStorage,
    setInterval: () => 1,
    clearInterval() {},
    fetch: async () => ({ok:true, json:async () => payload})
  };
  vm.runInNewContext(fs.readFileSync('web/board.js','utf8'), context);
  elements['team-code'].value = 'TEAM-1';
  await form.dispatch('submit');

  const camera = JSON.parse(storage.get('quest-board-camera:TEAM-1'));
  assert.ok(camera.scale > 0, `expected positive zoom, got ${camera.scale}`);
  assert.ok(Number.isFinite(camera.x) && Number.isFinite(camera.y));
  const initialZoom = Number(elements['zoom-value'].textContent.replace('%',''));
  await elements['zoom-in'].dispatch('click');
  assert.ok(Number(elements['zoom-value'].textContent.replace('%','')) > initialZoom);
  assert.ok(JSON.parse(storage.get('quest-board-camera:TEAM-1')).scale > camera.scale);
});
