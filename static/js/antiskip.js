/* Ручной список защищённых номеров и редкостей для экрана прокрутки. */
import { $, api, esc, toast, haptic } from './api.js';
import { COUNTRIES, RARITY, RARITY_ORDER, badge, flag, renderPlate, renderLargePlate } from './plate.js';
import { openModal } from './car-view.js';
import { sfx } from './sound.js';

const EXAMPLES = { RU: 'А777АА 77', UA: 'AA 7777 BB', BY: '7777 AB-7', KZ: '777 ABC 01', GE: 'AA-777-BB' };
const S = { modal: null, data: null, items: [], country: 'RU', input: '', preview: null,
  previewing: false, loading: false, error: '', busy: false, previewSeq: 0,
  previewTimer: 0, previewAbort: null, loadAbort: null };
const rarityClass = (value) => RARITY_ORDER.includes(value) ? `r-${value}` : '';
const lockIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/></svg>';

export function openAntiskip() {
  if (S.modal?.el?.isConnected) return S.modal;
  S.data = null; S.items = []; S.country = localStorage.getItem('country') in COUNTRIES ? localStorage.getItem('country') : 'RU';
  S.input = ''; S.preview = null; S.previewing = false; S.loading = true; S.error = ''; S.busy = false;
  const modal = openModal('<div class="mcard gold antiskip-card" role="dialog" aria-modal="true" aria-label="Антискип номера"><div id="antiskip-content"></div></div>', {
    cls: 'antiskip-overlay',
    onClose: () => {
      clearTimeout(S.previewTimer); S.previewAbort?.abort(); S.loadAbort?.abort();
      S.modal = null;
    },
  });
  S.modal = modal;
  modal.el.addEventListener('click', handleClick);
  modal.el.addEventListener('keydown', handleKeydown);
  render(); loadItems();
  return modal;
}

function render() {
  const root = $('#antiskip-content', S.modal?.el);
  if (!root) return;
  const lockSeconds = S.data?.lock_seconds;
  const explanation = lockSeconds == null
    ? 'Защита остановит случайный пропуск номера.'
    : `Выберите номер или редкость, которые нельзя пропустить случайно. Такой номер заблокирует прокрутку на ${esc(lockSeconds)} сек., а пропуск потребует подтверждения.`;
  const head = `<header class="antiskip-head"><div class="antiskip-head-icon">${lockIcon}</div><div><h2>Антискип номера</h2><p>${explanation}</p></div><button class="antiskip-close" data-x aria-label="Закрыть">×</button></header>`;
  if (S.loading) { root.innerHTML = `${head}<div class="antiskip-loading"><i class="spinner"></i><span>Загружаем настройки…</span></div>`; return; }
  if (S.error) {
    root.innerHTML = `${head}<div class="antiskip-error"><p>${esc(S.error)}</p><button class="btn ghost" data-action="retry">Повторить</button></div>`;
    return;
  }

  const max = Number(S.data?.max) || 0;
  const full = S.items.length >= max;
  const selectedCountry = COUNTRIES[S.country] || COUNTRIES.RU;
  const rarityChoices = (S.data?.selectable_rarities || []).map((rarity) => {
    const selected = S.items.some((item) => item.kind === 'rarity' && item.rarity === rarity);
    const disabled = S.busy || (full && !selected) || selected;
    return `<button class="antiskip-rarity ${rarityClass(rarity)} ${selected ? 'selected' : ''}" data-action="add-rarity" data-rarity="${esc(rarity)}" ${disabled ? 'disabled' : ''}>
      <i></i><span>${esc(RARITY[rarity]?.name || rarity)}</span>${selected ? '<b aria-label="Добавлена">✓</b>' : ''}</button>`;
  }).join('');
  const countryChips = Object.entries(COUNTRIES).map(([code, item]) => `<button class="antiskip-country ${code === S.country ? 'selected' : ''}" data-action="country" data-country="${code}" aria-pressed="${code === S.country}" ${S.busy ? 'disabled' : ''}>${flag(code)}<span>${code}</span></button>`).join('');
  const previewPlate = S.input.trim() || EXAMPLES[S.country];
  const draft = { country: S.country, display: previewPlate };
  const previewText = S.previewing ? 'Проверяем номер…'
    : S.preview?.valid ? `Редкость · ${RARITY[S.preview.rarity]?.name || S.preview.rarity}`
      : 'Редкость · —';
  const previewError = !S.previewing && S.preview && !S.preview.valid
    ? `<div class="antiskip-preview-error">${esc(S.preview.error || 'Проверьте формат номера.')}</div>` : '';
  const saveDisabled = S.busy || full || !S.preview?.valid || S.previewing;
  const list = S.items.length ? S.items.map(renderEntry).join('')
    : '<div class="antiskip-empty">Пока ничего не добавлено.</div>';
  root.innerHTML = `${head}
    <section class="antiskip-section">
      <h3>Конкретный номер</h3>
      <div class="antiskip-countries">${countryChips}</div>
      <label class="antiskip-label" for="antiskip-number">Номер</label>
      <input id="antiskip-number" class="antiskip-input" type="text" inputmode="text" autocomplete="off" autocapitalize="characters" spellcheck="false" maxlength="24" placeholder="${EXAMPLES[S.country]}" value="${esc(S.input)}" ${S.busy ? 'disabled' : ''}>
      <div class="antiskip-live-plate">${renderLargePlate(draft)}</div>
      <div class="antiskip-preview-row"><span class="antiskip-preview-rarity ${rarityClass(S.preview?.rarity)}"><i></i>${esc(previewText)}</span></div>
      <div class="antiskip-preview-error" ${previewError ? '' : 'hidden'}>${previewError ? esc(S.preview.error || 'Проверьте формат номера.') : ''}</div>
      <button class="btn antiskip-save" data-action="save-plate" ${saveDisabled ? 'disabled' : ''}>Сохранить номер</button>
    </section>
    <section class="antiskip-section">
      <h3>Редкость</h3><div class="antiskip-rarities">${rarityChoices || '<p class="hint">Нет доступных редкостей.</p>'}</div>
      ${full ? '<p class="antiskip-limit">Лимит заполнен. Удалите запись, чтобы добавить другую.</p>' : ''}
    </section>
    <section class="antiskip-section antiskip-list-section">
      <div class="antiskip-list-head"><h3>Защищены при прокрутке</h3><b>${S.items.length} / ${max}</b></div>
      <div class="antiskip-list">${list}</div>
      <p class="antiskip-note">${autoProtectionText(S.data?.auto_protected_rarities || [])}</p>
    </section>`;
  bindPreviewEvents();
}

function renderEntry(item) {
  const rarity = RARITY[item.rarity]?.name || item.rarity || '';
  const content = item.kind === 'plate'
    ? `<div class="antiskip-entry-plate">${renderPlate(item, 'sm')}<span>${esc(item.display)}</span></div>`
    : `<div class="antiskip-entry-rarity ${rarityClass(item.rarity)}"><i></i><span>${esc(rarity)}</span></div>`;
  return `<div class="antiskip-entry" data-antiskip-item="${esc(item.id)}">${content}<button class="antiskip-remove" data-action="remove" data-id="${esc(item.id)}" aria-label="Удалить запись" ${S.busy ? 'disabled' : ''}>×</button></div>`;
}

function autoProtectionText(rarities) {
  const names = rarities.map((rarity) => (RARITY[rarity]?.name || rarity).toLowerCase());
  if (!names.length) return 'Особые номера автоматически защищены.';
  return `${names[0][0].toLocaleUpperCase('ru')}${names[0].slice(1)}${names.length > 1 ? ` и ${names.slice(1).join(' и ')}` : ''} номера защищены всегда.`;
}

function bindPreviewEvents() {
  const input = $('#antiskip-number', S.modal?.el);
  if (!input) return;
  input.addEventListener('input', onNumberInput);
}

function formatInput(value) {
  return String(value || '').toLocaleUpperCase('ru').replace(/[^\p{L}\d\s-]/gu, '').replace(/\s+/g, ' ').slice(0, 24);
}

function onNumberInput(event) {
  const input = event.currentTarget;
  const clean = formatInput(input.value);
  if (input.value !== clean) {
    const start = input.selectionStart;
    input.value = clean;
    input.setSelectionRange(Math.min(start ?? clean.length, clean.length), Math.min(start ?? clean.length, clean.length));
  }
  S.input = clean;
  S.preview = null;
  S.previewing = Boolean(clean.trim());
  updatePreviewView();
  queuePreview();
}

function updatePreviewView() {
  const preview = $('.antiskip-live-plate', S.modal?.el);
  if (preview) preview.innerHTML = renderLargePlate({ country: S.country, display: S.input.trim() || EXAMPLES[S.country] });
  const chip = $('.antiskip-preview-rarity', S.modal?.el);
  const error = $('.antiskip-preview-error', S.modal?.el);
  const save = $('[data-action="save-plate"]', S.modal?.el);
  if (chip) {
    chip.className = `antiskip-preview-rarity ${rarityClass(S.preview?.rarity)}`;
    chip.innerHTML = `<i></i>${esc(S.previewing ? 'Проверяем номер…' : S.preview?.valid ? `Редкость · ${RARITY[S.preview.rarity]?.name || S.preview.rarity}` : 'Редкость · —')}`;
  }
  if (error) {
    const message = !S.previewing && S.preview && !S.preview.valid ? (S.preview.error || 'Проверьте формат номера.') : '';
    error.textContent = message; error.hidden = !message;
  }
  if (save) save.disabled = S.busy || S.items.length >= Number(S.data?.max || 0) || !S.preview?.valid || S.previewing;
}

function queuePreview() {
  clearTimeout(S.previewTimer); S.previewAbort?.abort();
  if (!S.input.trim()) { S.preview = null; S.previewing = false; updatePreviewView(); return; }
  const seq = ++S.previewSeq;
  S.previewTimer = setTimeout(async () => {
    const controller = new AbortController(); S.previewAbort = controller;
    try {
      const result = await api('/api/antiskip/preview', { method: 'POST', body: { country: S.country, text: S.input }, signal: controller.signal });
      if (seq !== S.previewSeq || !S.modal?.el?.isConnected) return;
      S.preview = result; S.previewing = false; updatePreviewView();
    } catch (error) {
      if (error.name === 'AbortError' || seq !== S.previewSeq) return;
      S.preview = { valid: false, error: error.message }; S.previewing = false; updatePreviewView();
    }
  }, 300);
}

function handleKeydown(event) {
  if (event.key === 'Enter' && event.target.id === 'antiskip-number') {
    event.preventDefault(); if (S.preview?.valid && !S.busy) addPlate();
  }
}

async function handleClick(event) {
  const button = event.target.closest('[data-action]');
  if (!button || S.busy) return;
  sfx.play('tap');
  const action = button.dataset.action;
  if (action === 'retry') return loadItems();
  if (action === 'country') {
    if (!COUNTRIES[button.dataset.country]) return;
    clearTimeout(S.previewTimer); S.previewAbort?.abort(); S.previewSeq++;
    S.country = button.dataset.country; S.input = ''; S.preview = null; S.previewing = false;
    render(); return;
  }
  if (action === 'add-rarity') return addRarity(button.dataset.rarity);
  if (action === 'save-plate') return addPlate();
  if (action === 'remove') return removeEntry(button.dataset.id, button);
}

async function loadItems() {
  if (!S.modal?.el?.isConnected) return;
  S.loadAbort?.abort(); S.loadAbort = new AbortController();
  S.loading = true; S.error = ''; render();
  try {
    const data = await api('/api/antiskip', { signal: S.loadAbort.signal });
    if (!S.modal?.el?.isConnected) return;
    S.data = data; S.items = Array.isArray(data.items) ? data.items : [];
    S.loading = false; S.error = ''; render();
  } catch (error) {
    if (error.name === 'AbortError') return;
    S.loading = false; S.error = error.message || 'Не удалось загрузить список антискипа.'; render();
    toast(S.error); sfx.play('fail');
  }
}

function setBusy(value) {
  S.busy = value;
  if (!value) return;
  const root = $('#antiskip-content', S.modal?.el);
  root?.querySelectorAll('button, input').forEach((el) => { el.disabled = true; });
}

async function addRarity(rarity) {
  if (!S.data?.selectable_rarities?.includes(rarity) || S.items.some((item) => item.kind === 'rarity' && item.rarity === rarity)) return;
  setBusy(true);
  try {
    const result = await api('/api/antiskip', { method: 'POST', body: { kind: 'rarity', rarity } });
    S.items = result.items || []; sfx.play('success'); haptic.ok(); render();
  } catch (error) {
    sfx.play('fail'); haptic.err(); toast(error.code === 'duplicate_antiskip' ? 'Уже в списке' : error.message);
    if (error.code === 'duplicate_antiskip' || error.code === 'antiskip_full') await refreshItems();
  } finally { S.busy = false; render(); }
}

async function addPlate() {
  if (!S.preview?.valid || S.previewing || S.busy || !S.input.trim()) return;
  setBusy(true);
  try {
    const result = await api('/api/antiskip', { method: 'POST', body: { kind: 'plate', country: S.country, text: S.input } });
    S.items = result.items || []; sfx.play('success'); haptic.ok(); render();
  } catch (error) {
    sfx.play('fail'); haptic.err(); toast(error.code === 'duplicate_antiskip' ? 'Уже в списке' : error.message);
    if (error.code === 'duplicate_antiskip' || error.code === 'antiskip_full') await refreshItems();
  } finally { S.busy = false; render(); }
}

async function removeEntry(id, button) {
  if (!id || S.busy) return;
  setBusy(true);
  try {
    const result = await api('/api/antiskip/remove', { method: 'POST', body: { id } });
    const row = button.closest('[data-antiskip-item]');
    if (!motionReduced() && row?.animate) {
      try { await row.animate([{ opacity: 1, transform: 'translateX(0) scale(1)' }, { opacity: 0, transform: 'translateX(18px) scale(.96)' }], { duration: 200, easing: 'ease-in' }).finished; }
      catch { /* закрытие окна может отменить уход строки */ }
    }
    S.items = result.items || []; sfx.play('success'); haptic.ok(); render();
  } catch (error) {
    sfx.play('fail'); haptic.err(); toast(error.message);
    if (error.status === 404 || error.code === 'antiskip_not_found') await refreshItems();
  } finally { S.busy = false; render(); }
}

async function refreshItems() {
  try {
    const data = await api('/api/antiskip');
    S.data = data; S.items = Array.isArray(data.items) ? data.items : [];
  } catch { /* Ошибка уже показана в действии; список останется доступен для повтора. */ }
}

