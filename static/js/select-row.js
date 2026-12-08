/* Общая строка-селектор. С animated: true список раскатывается вниз от кнопки (стили .select-row-anim). */
import { esc } from './api.js';

const bindings = new WeakMap();
const closeTimers = new WeakMap();
const CLOSE_MS = 170;   // чуть дольше CSS-сворачивания

export function selectRowMarkup({ id, label, value, valueHtml = '', options, className = '', animated = false }) {
  const safeId = esc(id);
  const triggerId = esc(`${id}-btn`);
  const listId = esc(`${id}-list`);
  const ownSound = animated ? ' data-sfx="own"' : '';   // свой звук вместо общего «tap»
  const optionHtml = (options || []).map((option, index) => `
    <button type="button" class="select-row-option ${option.value === value ? 'sel' : ''}"
      data-select-option="${esc(option.value)}" data-c="${esc(option.value)}"${animated ? `${ownSound} style="--i:${Math.min(index, 11)}"` : ''}>
      ${option.leadingHtml || ''}<span>${esc(option.label)}</span>
    </button>`).join('');

  const listHtml = animated ? `<div class="select-row-roll">${optionHtml}</div>` : optionHtml;

  return `<div class="select-row ${esc(className)}${animated ? ' select-row-anim' : ''}" id="${safeId}" data-select-row="${safeId}">
    <button type="button" class="select-row-trigger" id="${triggerId}"
      data-select-toggle aria-expanded="false" aria-controls="${listId}"${ownSound}>
      <span class="select-row-label">${esc(label)}</span>
      <span class="select-row-value">${valueHtml || esc(value)}</span>
      <span class="select-row-action">Изменить</span>
      <svg class="select-row-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
    </button>
    <div class="select-row-options" id="${listId}" hidden>${listHtml}</div>
  </div>`;
}

function openRow(row) {
  clearTimeout(closeTimers.get(row));
  const list = row.querySelector('.select-row-options');
  if (list) {
    list.hidden = false;
    void list.offsetHeight;   // фиксируем свёрнутое состояние, чтобы переход сработал
  }
  row.classList.add('open');
  row.querySelector('[data-select-toggle]')?.setAttribute('aria-expanded', 'true');
}

function closeRow(row) {
  row.classList.remove('open');
  row.querySelector('[data-select-toggle]')?.setAttribute('aria-expanded', 'false');
  const list = row.querySelector('.select-row-options');
  if (!list) return;
  clearTimeout(closeTimers.get(row));
  if (!row.classList.contains('select-row-anim') || matchMedia('(prefers-reduced-motion: reduce)').matches) {
    list.hidden = true;
    return;
  }
  closeTimers.set(row, setTimeout(() => { if (!row.classList.contains('open')) list.hidden = true; }, CLOSE_MS));
}

function closeRows(root) {
  root.querySelectorAll('.select-row.open').forEach(closeRow);
}

export function bindSelectRows(root, onSelect, onToggle) {
  if (!root || bindings.has(root)) return;

  const click = (event) => {
    const toggle = event.target.closest('[data-select-toggle]');
    if (toggle && root.contains(toggle)) {
      const row = toggle.closest('[data-select-row]');
      const willOpen = !row.classList.contains('open');
      closeRows(root);
      if (willOpen) openRow(row);
      onToggle?.(willOpen);
      return;
    }

    const option = event.target.closest('[data-select-option]');
    if (!option || !root.contains(option)) {
      root.querySelectorAll('.select-row-anim.open').forEach((row) => { if (!row.contains(event.target)) closeRow(row); });
      return;
    }
    const row = option.closest('[data-select-row]');
    const selection = { id: row?.dataset.selectRow, value: option.dataset.selectOption };
    closeRows(root);
    onToggle?.(false);
    onSelect?.(selection);
  };
  const outsideClick = (event) => {
    if (!root.contains(event.target)) closeRows(root);
  };

  root.addEventListener('click', click);
  document.addEventListener('click', outsideClick);
  bindings.set(root, { click, outsideClick });
}
