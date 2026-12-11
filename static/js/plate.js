/* Справочники (страны, редкости) и отрисовка номерных знаков (SVG-модель plate-svg.js) */
import { esc } from './api.js';
import { plateSVG } from './plate-svg.js';
import { snowCapSVG } from './festive.js';

export const RARITY_ORDER = ['common', 'rare', 'epic', 'legendary', 'mythic'];
export const RARITY = {
  common: { name: 'Обычный' }, rare: { name: 'Редкий' }, epic: { name: 'Эпический' },
  legendary: { name: 'Легендарный' }, mythic: { name: 'Мифический' },
};
export const rank = (r) => RARITY_ORDER.indexOf(r);
export const COUNTRIES = {
  RU: { name: 'Россия' }, UA: { name: 'Украина' }, BY: { name: 'Беларусь' }, KZ: { name: 'Казахстан' }, GE: { name: 'Грузия' },
};

// Флаги 30x20 (рисуются SVG, чтобы не зависеть от эмодзи-флагов, которых нет в Windows)
const FLAGS = {
  RU: '<rect width="30" height="7" fill="#fff"/><rect y="7" width="30" height="6.5" fill="#1c57a5"/><rect y="13.5" width="30" height="6.5" fill="#d52b1e"/>',
  UA: '<rect width="30" height="10" fill="#0057b8"/><rect y="10" width="30" height="10" fill="#ffd700"/>',
  BY: '<rect width="30" height="13.4" fill="#c8313e"/><rect y="13.4" width="30" height="6.6" fill="#4aa657"/>',
  KZ: '<rect width="30" height="20" fill="#00afca"/><circle cx="15" cy="10" r="4" fill="#fec50c"/>',
  GE: '<rect width="30" height="20" fill="#fff"/><path d="M15 0v20M0 10h30" stroke="#e8112d" stroke-width="4"/><path d="M7 3v4M5 5h4M23 3v4M21 5h4M7 13v4M5 15h4M23 13v4M21 15h4" stroke="#e8112d" stroke-width="1"/>',
  AM: '<rect width="30" height="6.7" fill="#d90012"/><rect y="6.7" width="30" height="6.6" fill="#0033a0"/><rect y="13.3" width="30" height="6.7" fill="#f2a800"/>',
  US: '<rect width="30" height="20" fill="#fff"/><path d="M0 0h30v2H0zm0 4h30v2H0zm0 4h30v2H0zm0 4h30v2H0zm0 4h30v2H0z" fill="#b22234"/><rect width="13" height="11" fill="#3c3b6e"/><g fill="#fff"><circle cx="2" cy="2" r=".65"/><circle cx="6" cy="2" r=".65"/><circle cx="10" cy="2" r=".65"/><circle cx="4" cy="5" r=".65"/><circle cx="8" cy="5" r=".65"/><circle cx="2" cy="8" r=".65"/><circle cx="6" cy="8" r=".65"/><circle cx="10" cy="8" r=".65"/></g>',
  DE: '<rect width="30" height="6.7" fill="#111"/><rect y="6.7" width="30" height="6.6" fill="#d00"/><rect y="13.3" width="30" height="6.7" fill="#ffce00"/>',
  FR: '<rect width="10" height="20" fill="#0055a4"/><rect x="10" width="10" height="20" fill="#fff"/><rect x="20" width="10" height="20" fill="#ef4135"/>',
  GB: '<rect width="30" height="20" fill="#012169"/><path d="M0 0 30 20M30 0 0 20" stroke="#fff" stroke-width="5"/><path d="M0 0 30 20M30 0 0 20" stroke="#c8102e" stroke-width="2"/><path d="M15 0v20M0 10h30" stroke="#fff" stroke-width="7"/><path d="M15 0v20M0 10h30" stroke="#c8102e" stroke-width="3"/>',
  IT: '<rect width="10" height="20" fill="#009246"/><rect x="10" width="10" height="20" fill="#fff"/><rect x="20" width="10" height="20" fill="#ce2b37"/>',
  ES: '<rect width="30" height="5" fill="#aa151b"/><rect y="5" width="30" height="10" fill="#f1bf00"/><rect y="15" width="30" height="5" fill="#aa151b"/>',
  PL: '<rect width="30" height="10" fill="#fff"/><rect y="10" width="30" height="10" fill="#dc143c"/>',
  AE: '<rect width="8" height="20" fill="#ce1126"/><rect x="8" width="22" height="6.7" fill="#00732f"/><rect x="8" y="6.7" width="22" height="6.6" fill="#fff"/><rect x="8" y="13.3" width="22" height="6.7" fill="#111"/>',
};
export const flag = (c) => `<svg class="fl" viewBox="0 0 30 20" aria-hidden="true">${FLAGS[c] || ''}</svg>`;
export const badge = (r, cls = '') => `<span class="badge r-${esc(r)} ${esc(cls)}">${RARITY[r]?.name || esc(r)}</span>`;
/* Описание номера (шаг 18З): note считает сервер. На карточках — до 2 строк с обрезкой,
   в окнах (full) — целиком. Нет note — ничего, высота карточки не меняется. */
export const plateNote = (note, full = false) =>
  note ? `<p class="pl-note${full ? ' full' : ''}"${full ? '' : ` title="${esc(note)}"`}>${esc(note)}</p>` : '';

/* renderPlate(plate, size): plate = {display, country}, size = 'sm' | 'md' | 'lg'.
   Возвращает HTML-строку: SVG-модель знака из plate-svg.js (520×112 мм) в обёртке .pl.
   Ширина обёртки в em (11,6em при высоте 2,5em), поэтому размер задаётся font-size, как раньше.
   sm — списки (склад, рынок, обмены, выбор номера): без тиснения.
   «RUS» и флаг РФ прячет CSS (container query в style.css), когда знак не шире 100 px (около 21,5 px по высоте):
   «Номер:» в гараже, мелкие обмены (в топе порог 60 px). options.mini убирает их совсем (на машинах больше не используется).
   options.compact (шаг 13А) — вариант для номера на машине шириной 50–140 px: блок страны крупнее ГОСТ, «RUS» и флаг видны.
   options.rolling — символы крутятся лентой (экран «Крутить»), см. класс .rolling в style.css. */
export function renderPlate(p, size = 'md', options = {}) {
  const c = String(p.country || 'RU'), d = String(p.display || ''), rolling = options.rolling === true, small = size === 'sm';
  const svg = plateSVG({ country: c, display: d }, { decor: true, rolling, emboss: !small, mini: options.mini === true, compact: options.compact === true });
  return `<span class="pl ${size} pl-${esc(c)}${rolling ? ' roll-ready' : ''}" role="img" aria-label="${esc(d)}">${svg}</span>`;
}

export const renderLargePlate = (p, options = {}) => `<span class="plate-snow">${snowCapSVG()}${renderPlate(p, 'lg', options)}</span>`;

export function updatePlateSnow(root = document) {
  root.querySelectorAll('.plate-snow').forEach((wrap) => {
    const plate = wrap.querySelector(':scope > .pl.lg');
    wrap.classList.toggle('is-large', Boolean(plate && plate.getBoundingClientRect().width >= 200));
  });
}
addEventListener('resize', () => updatePlateSnow());

/* Случайные «декоративные» номера для ленты анимации (настоящий результат приходит только от API) */
const L = {
  RU: 'АВЕКМНОРСТУХ', UA: 'ABCEHIKMOPTX', BY: 'ABEIKMHOPCTX',
  KZ: 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', GE: 'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
};
const pick = (a) => a[Math.floor(Math.random() * a.length)];
const dg = (n) => Array.from({ length: n }, () => Math.floor(Math.random() * 10)).join('');
const ls = (c, n) => Array.from({ length: n }, () => pick(L[c])).join('');
export function randomPlate(c) {
  if (c === 'RU') { const r = pick(['77', '78', '50', '52', '56', '99', '116', '161', '163', '174', '197', '777']); const l = ls(c, 3); return { country: c, region: r, display: `${l[0]}${dg(3)}${l.slice(1)} ${r}` }; }
  if (c === 'UA') { const r = pick(['AA', 'KA', 'AX', 'BC', 'BH', 'AE', 'KX', 'HH']); return { country: c, region: r, display: `${r} ${dg(4)} ${ls(c, 2)}` }; }
  if (c === 'BY') { const r = String(1 + Math.floor(Math.random() * 7)); return { country: c, region: r, display: `${dg(4)} ${ls(c, 2)}-${r}` }; }
  if (c === 'KZ') { const r = String(1 + Math.floor(Math.random() * 20)).padStart(2, '0'); return { country: c, region: r, display: `${dg(3)} ${ls(c, 3)} ${r}` }; }
  return { country: 'GE', region: null, display: `${ls('GE', 2)}-${dg(3)}-${ls('GE', 2)}` };
}
