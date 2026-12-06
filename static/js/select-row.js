/* Общая строка-селектор: список остаётся отдельным блоком для будущих анимаций. */
import { esc } from './api.js';

const bindings = new WeakMap();

export function selectRowMarkup({ id, label, value, valueHtml = '', options, className = '' }) {
  const safeId = esc(id);
  const triggerId = esc(`${id}-btn`);
  const listId = esc(`${id}-list`);
  const legacyListClass = String(className).split(/\s+/).includes('dd') ? ' dd-list' : '';
  const optionHtml = (options || []).map((option) => `
    <button type="button" class="select-row-option ${option.value === value ? 'sel' : ''}"
      data-select-option="${esc(option.value)}" data-c="${esc(option.value)}">
      ${option.leadingHtml || ''}<span>${esc(option.label)}</span>
    </button>`).join('');

  return `<div class="select-row ${esc(className)}" id="${safeId}" data-select-row="${safeId}">
    <button type="button" class="select-row-trigger" id="${triggerId}"
      data-select-toggle aria-expanded="false" aria-controls="${listId}">
      <span class="select-row-label">${esc(label)}</span>
      <span class="select-row-value">${valueHtml || esc(value)}</span>
      <span class="select-row-action">Изменить</span>
      <svg class="select-row-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
    </button>
    <div class="select-row-options${legacyListClass}" id="${listId}" hidden>${optionHtml}</div>
  </div>`;
}

function closeRows(root) {
  root.querySelectorAll('.select-row.open').forEach((row) => {
    row.classList.remove('open');
    row.querySelector('[data-select-toggle]')?.setAttribute('aria-expanded', 'false');
    const list = row.querySelector('.select-row-options');
    if (list) list.hidden = true;
  });
}

export function bindSelectRows(root, onSelect) {
  if (!root || bindings.has(root)) return;

  const click = (event) => {
    const toggle = event.target.closest('[data-select-toggle]');
    if (toggle && root.contains(toggle)) {
      const row = toggle.closest('[data-select-row]');
      const willOpen = !row.classList.contains('open');
      closeRows(root);
      if (willOpen) {
        row.classList.add('open');
        toggle.setAttribute('aria-expanded', 'true');
        const list = row.querySelector('.select-row-options');
        if (list) list.hidden = false;
      }
      return;
    }

    const option = event.target.closest('[data-select-option]');
    if (!option || !root.contains(option)) return;
    const row = option.closest('[data-select-row]');
    const selection = { id: row?.dataset.selectRow, value: option.dataset.selectOption };
    closeRows(root);
    onSelect?.(selection);
  };
  const outsideClick = (event) => {
    if (!root.contains(event.target)) closeRows(root);
  };

  root.addEventListener('click', click);
  document.addEventListener('click', outsideClick);
  bindings.set(root, { click, outsideClick });
}
