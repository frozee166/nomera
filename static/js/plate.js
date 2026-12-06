/* Справочники (страны, редкости) и отрисовка номерных знаков на CSS/SVG */
import { esc } from './api.js';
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

const LATIN_ROLL_LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
const ROLL_LETTERS = {
  RU: 'АВЕКМНОРСТУХ', UA: 'ABCEHIKMOPTX', BY: 'ABEIKMHOPCTX',
  KZ: LATIN_ROLL_LETTERS, GE: LATIN_ROLL_LETTERS,
  AM: LATIN_ROLL_LETTERS, US: LATIN_ROLL_LETTERS, DE: LATIN_ROLL_LETTERS,
  FR: LATIN_ROLL_LETTERS, GB: LATIN_ROLL_LETTERS, IT: LATIN_ROLL_LETTERS,
  ES: LATIN_ROLL_LETTERS, PL: LATIN_ROLL_LETTERS, AE: LATIN_ROLL_LETTERS,
};
const rollText = (value, country, seq) => Array.from(String(value ?? '')).map((ch) => {
  if (!/[\p{L}\d]/u.test(ch)) return esc(ch);
  const pool = /^\d$/.test(ch) ? '0123456789' : (ROLL_LETTERS[country] || 'ABCDEFGHIJKLMNOPQRSTUVWXYZ');
  const count = 6 + Math.floor(Math.random() * 3);
  const strip = Array.from({ length: count - 1 }, () => pool[Math.floor(Math.random() * pool.length)]);
  strip.push(ch);   // Последняя ячейка ленты — подтверждённый сервером символ.
  const delay = Math.min(seq.value * 18, 240); seq.value++;
  return `<span class="plate-symbol-slot" style="--spin-delay:${delay}ms;--spin-steps:${count - 1}"><span class="plate-symbol-strip">${strip.map((x) => `<i>${esc(x)}</i>`).join('')}</span></span>`;
}).join('');

/* renderPlate(plate, size): plate = {display, country, region}, size = 'sm' | 'md' | 'lg'.
   Возвращает HTML-строку. Все размеры внутри знака в em, поэтому он масштабируется от размера шрифта. */
export function renderPlate(p, size = 'md', options = {}) {
  const c = p.country, d = String(p.display || ''), rolling = options.rolling === true, seq = { value: 0 };
  const text = (value) => rolling ? rollText(value, c, seq) : esc(value);
  let main = d;                                              // «основной» текст без блока региона
  let region = p.region == null ? '' : String(p.region);
  if (c === 'RU') { [main] = d.split(' '); if (!region) region = d.split(' ')[1] || ''; } // «А777АА 77»
  else if (c === 'BY') { main = d.split('-')[0]; if (!region) region = d.split('-')[1] || ''; } // «1234 AB-7»
  else if (c === 'KZ') { main = d.slice(0, d.lastIndexOf(' ')); if (!region) region = d.slice(d.lastIndexOf(' ') + 1); } // «123 ABC 02»
  const padX = Math.max(.15, .5 - .015 * Math.max(0, Array.from(main).length - 1));
  const tx = `<span class="tx" style="--plate-pad-x:${padX}em">${text(main)}</span>`;
  const side = `<span class="side">${flag(c)}<em>${esc(c)}</em></span>`;  // национальная полоса слева
  let inner;
  if (c === 'RU') inner = `${tx}<span class="reg"><b>${text(region)}</b><i>RUS ${flag('RU')}</i></span>`;
  else if (c === 'BY') inner = `${tx}<span class="reg"><b>${text(region)}</b><i>${flag('BY')}</i></span>`;
  else if (c === 'KZ') inner = `${side}${tx}<span class="reg"><b>${text(region)}</b></span>`;
  else inner = `${side}${tx}`;                               // UA, GE и остальные форматы без отдельного региона
  return `<span class="pl ${size} pl-${esc(c)}${rolling ? ' roll-ready' : ''}" role="img" aria-label="${esc(d)}">${inner}</span>`;
}

export const renderLargePlate = (p, options = {}) => `<span class="plate-snow">${snowCapSVG()}${renderPlate(p, 'lg', options)}</span>`;

export function updatePlateSnow(root = document) {
  root.querySelectorAll('.plate-snow').forEach((wrap) => {
    const plate = wrap.querySelector(':scope > .pl.lg');
    wrap.classList.toggle('is-large', Boolean(plate && plate.getBoundingClientRect().width >= 200));
  });
}

const observedPlates = new Set();
const frameResizeObserver = typeof ResizeObserver !== 'undefined'
  ? new ResizeObserver((entries) => entries.forEach(({ target }) => updatePlateFrame(target)))
  : null;
function updatePlateFrame(plate) {
  const width = plate.getBoundingClientRect().width;
  if (width) plate.classList.toggle('no-rim', width < 90);
}
function watchPlateTree(node, observe = true) {
  if (!(node instanceof Element)) return;
  const plates = [...(node.matches('.pl') ? [node] : []), ...node.querySelectorAll('.pl')];
  for (const plate of plates) {
    if (observe && !observedPlates.has(plate)) {
      observedPlates.add(plate);
      frameResizeObserver?.observe(plate);
      updatePlateFrame(plate);
    } else if (!observe && observedPlates.has(plate)) {
      frameResizeObserver?.unobserve(plate);
      observedPlates.delete(plate);
    }
  }
}
if (typeof document !== 'undefined' && typeof MutationObserver !== 'undefined') {
  document.querySelectorAll('.pl').forEach((plate) => watchPlateTree(plate));
  const plateObserver = new MutationObserver((records) => {
    records.forEach((record) => {
      record.removedNodes.forEach((node) => watchPlateTree(node, false));
      record.addedNodes.forEach((node) => watchPlateTree(node));
    });
  });
  plateObserver.observe(document.documentElement, { childList: true, subtree: true });
}
addEventListener('resize', () => {
  observedPlates.forEach(updatePlateFrame);
  updatePlateSnow();
});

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
