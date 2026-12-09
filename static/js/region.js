/* Строка выбора региона на экране «Крутить». Список берётся из GET /api/spin/regions, сервер проверяет код повторно.
   Пустое поле — «Любой регион»: сервер берёт случайный регион при каждой прокрутке.
   Кнопка «Случайный» выбирает один регион наугад и закрепляет его, как выбор из списка. Наугад берутся
   только коды с all_rarities (подходят любой редкости), иначе обычный номер получил бы другой регион. */
import { $, api, esc, haptic } from './api.js';

const KEY = 'nomera-region';   // «RU:77»
const CYR = Object.fromEntries([...'АВСЕНІКМОРТХ'].map((ch, i) => [ch, 'ABCEHIKMOPTX'[i]]));

let regions = null;     // { RU: [{code, name}], ... }
let request = null;
let country = null;
let code = null;
let disabled = false;
let rolled = null;      // код, выбранный кнопкой «Случайный» (для подписи)

// Регион наугад: только подходящие любой редкости, не тот, что выбран сейчас
export function randomRegion(items, current, rnd = Math.random) {
  const safe = items.filter((item) => item.all_rarities !== false);
  const pool = (safe.length ? safe : items).filter((item) => item.code !== current);
  return pool.length ? pool[Math.floor(rnd() * pool.length)].code : current || null;
}
const pickRandom = () => randomRegion(list(), code);

function readSaved() {
  try {
    const [savedCountry, savedCode] = String(localStorage.getItem(KEY) || '').split(':');
    return savedCountry === country && savedCode ? savedCode : null;
  } catch { return null; }
}

function save() {
  try {
    if (code) localStorage.setItem(KEY, `${country}:${code}`);
    else localStorage.removeItem(KEY);
  } catch { /* выбор живёт только до перезапуска */ }
}

const list = () => regions?.[country] || [];
const find = (value) => list().find((item) => item.code === value);
const numeric = () => list().every((item) => /^\d+$/.test(item.code));
const maxLength = () => list().reduce((n, item) => Math.max(n, item.code.length), 0);

// Цифры или буквы по формату страны: верхний регистр, лишнее отрезается.
function normalize(value) {
  const upper = [...String(value).toUpperCase()].map((ch) => CYR[ch] || ch).join('');
  return upper.replace(numeric() ? /\D/g : /[^A-Z]/g, '').slice(0, maxLength());
}

export const getRegion = () => (find(code) ? code : null);

export function regionMarkup() {
  return `<div class="rg" id="rg" hidden>
    <div class="rg-line">
      <label class="rg-label" for="rg-input">Регион</label>
      <input class="rg-input" id="rg-input" autocomplete="off" autocapitalize="characters" spellcheck="false"
        placeholder="код" role="combobox" aria-expanded="false" aria-controls="rg-panel">
      <button type="button" class="rg-random" id="rg-random">Случайный</button>
      <div class="rg-panel" id="rg-panel" hidden>
        <input class="rg-search" id="rg-search" type="search" autocomplete="off" placeholder="Поиск по коду или названию" aria-label="Поиск региона">
        <div class="rg-list" id="rg-list"></div>
      </div>
    </div>
    <div class="rg-name" id="rg-name" aria-live="polite"></div>
    <div class="rg-hint">Выбор применится к следующему номеру.</div>
  </div>`;
}

function renderName() {
  const el = $('#rg-name'), input = $('#rg-input');
  if (!el || !input) return;
  const item = find(code);
  el.textContent = item ? (rolled === item.code ? `Случайно выбран: ${item.name}` : item.name)
    : input.value ? 'Такого кода нет, регион будет любым' : 'Любой регион';
  el.classList.toggle('on', Boolean(item));
  $('#rg-random').classList.toggle('on', Boolean(item) && rolled === item.code);
}

function render() {
  const root = $('#rg'), input = $('#rg-input');
  if (!root || !input) return;
  root.hidden = !list().length;
  if (root.hidden) { closePanel(); return; }
  if (code && !find(code)) { code = null; save(); }
  input.value = code || '';
  input.maxLength = maxLength();
  input.inputMode = numeric() ? 'numeric' : 'text';
  renderName();
}

function renderList(query = '') {
  const el = $('#rg-list');
  if (!el) return;
  const text = query.trim().toLowerCase().replaceAll('ё', 'е');
  const asCode = [...text.toUpperCase()].map((ch) => CYR[ch] || ch).join('');
  const items = list().filter((item) => !text || item.code.startsWith(asCode)
    || item.name.toLowerCase().replaceAll('ё', 'е').includes(text));
  el.innerHTML = items.length
    ? items.map((item) => `<button type="button" class="rg-item${item.code === code ? ' sel' : ''}" data-region="${esc(item.code)}"><b>${esc(item.code)}</b><span>${esc(item.name)}</span></button>`).join('')
    : '<div class="rg-empty">Ничего не найдено</div>';
}

function openPanel() {
  const panel = $('#rg-panel');
  if (!panel || disabled || !panel.hidden) return;
  $('#rg-search').value = '';
  renderList();
  panel.hidden = false;
  $('#rg-input').setAttribute('aria-expanded', 'true');
}

function closePanel() {
  const panel = $('#rg-panel');
  if (!panel) return;
  panel.hidden = true;
  $('#rg-input').setAttribute('aria-expanded', 'false');
}

// Набранное дополняется ведущим нулём (KZ: «2» → «02»); несуществующий код очищается.
function commit() {
  const input = $('#rg-input');
  if (!input) return;
  if (!code && input.value) {
    const padded = input.value.padStart(maxLength(), '0');
    if (find(padded)) { code = padded; save(); }
  }
  input.value = code || '';
  renderName();
}

function choose(value, random = false) {
  code = value;
  rolled = random ? value : null;
  save();
  const input = $('#rg-input');
  input.value = code || '';
  input.blur();
  closePanel();
  renderName();
}

export function bindRegion() {
  const root = $('#rg'), input = $('#rg-input');
  input.addEventListener('focus', openPanel);
  input.addEventListener('click', openPanel);
  input.addEventListener('input', () => {
    input.value = normalize(input.value);
    code = find(input.value) ? input.value : null;
    rolled = null;
    save();
    openPanel();
    renderList(input.value);
    renderName();
  });
  input.addEventListener('blur', commit);
  root.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    if (event.target === input) { commit(); input.blur(); }
    closePanel();
  });
  $('#rg-search').addEventListener('input', (event) => renderList(event.target.value));
  $('#rg-list').addEventListener('click', (event) => {
    const item = event.target.closest('[data-region]');
    if (!item) return;
    haptic.sel();
    choose(item.dataset.region);
  });
  $('#rg-random').addEventListener('click', () => {
    const code = pickRandom();
    if (!code) return;
    haptic.sel();
    choose(code, true);
    const name = $('#rg-name');   // короткая вспышка: выбор изменился, даже если строка была открыта
    name?.classList.remove('rolled'); void name?.offsetWidth; name?.classList.add('rolled');
  });
  document.addEventListener('click', (event) => { if (!root.contains(event.target)) closePanel(); });
}

export function setRegionCountry(next) {
  if (next === country) return;
  const first = country === null;
  country = next;
  code = first ? readSaved() : null;   // смена страны сбрасывает регион
  if (!first) save();
  closePanel();
  render();
}

export function loadRegions() {
  if (regions || request) return;
  request = api('/api/spin/regions')
    .then((data) => { regions = data.countries || {}; render(); })
    .catch(() => { /* без списка строка скрыта, регион случайный; повторим при возврате на вкладку */ })
    .finally(() => { request = null; });
}

export function resetRegion() { choose(null); }

export function setRegionDisabled(value) {
  disabled = value;
  for (const id of ['#rg-input', '#rg-random']) { const el = $(id); if (el) el.disabled = value; }
  if (value) closePanel();
}
