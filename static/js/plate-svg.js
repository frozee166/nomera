/* Номерной знак как SVG в миллиметрах (шаг 12Б.1). Глифы нарисованы здесь же линиями
   постоянной толщины (по мотивам ГОСТ Р 50577), шрифты не нужны. Ноль без черты. */

const f = (n) => Math.round(n * 100) / 100;
const escAttr = (v) => String(v).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
// Свой id градиента у каждого знака: ссылка на чужой (например, в скрытом окне) в Chrome пропадает
let gidSeq = 0;
const gradient = (id) => `<defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#e9e9e4"/></linearGradient></defs>`;

/* Прокрутка символов (экран «Крутить»): в окне глифа лента из случайных знаков, последний —
   настоящий символ от сервера. Лента сдвигается CSS-переходом, когда у .pl появляется класс rolling.
   ROLL действует только пока строится основная строка и регион; «RUS» и код страны не крутятся. */
const ROLL_LETTERS = { RU: 'АВЕКМНОРСТУХ', UA: 'ABCEHIKMOPTX', BY: 'ABEIKMHOPCTX' };
let ROLL = null;
const ROLL_PAD = .12;   // запас окна маски сверху и снизу, доля высоты знака
function rollable(opts, country, fn) {
  if (!opts.rolling) return fn();
  ROLL = { letters: ROLL_LETTERS[country] || 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', seq: 0 };
  try { return fn(); } finally { ROLL = null; }
}

/* ---------- Глифы ----------
   Каждый глиф: ширина w для высоты h и штриха s, путь по осевой линии.
   Концы штрихов выходят за рамку глифа и обрезаются ею: так получаются ровные срезы. */
function box(w, h, s) {
  const x0 = s / 2, x1 = w - s / 2, y0 = s / 2, y1 = h - s / 2;
  return { w, h, s, x0, x1, y0, y1, cx: w / 2, cy: h / 2, o: s * 1.2 };
}
const pt = (cx, cy, rx, ry, deg) => [cx + rx * Math.cos(deg * Math.PI / 180), cy + ry * Math.sin(deg * Math.PI / 180)];
// Дуга эллипса от угла a1 к a2 (градусы, 0 — вправо, 90 — вниз); рисуется из текущей точки.
function arc(cx, cy, rx, ry, a1, a2) {
  const [x, y] = pt(cx, cy, rx, ry, a2);
  const large = Math.abs(a2 - a1) > 180 ? 1 : 0, sweep = a2 > a1 ? 1 : 0;
  return `A${f(rx)} ${f(ry)} 0 ${large} ${sweep} ${f(x)} ${f(y)}`;
}
const M = (x, y) => `M${f(x)} ${f(y)}`, L = (x, y) => `L${f(x)} ${f(y)}`;
const from = (cx, cy, rx, ry, a) => M(...pt(cx, cy, rx, ry, a));
// Овал с прямыми боками (0, О)
function stadium(x0, x1, y0, y1, k = 1) {
  const rx = (x1 - x0) / 2, ry = Math.min(rx * k, (y1 - y0) / 2), cx = (x0 + x1) / 2;
  return `${M(x0, y1 - ry)}V${f(y0 + ry)}${arc(cx, y0 + ry, rx, ry, 180, 360)}V${f(y1 - ry)}${arc(cx, y1 - ry, rx, ry, 0, 180)}Z`;
}
// Чаша справа от стойки: B, P, R, D
function bowl(x0, x1, ya, yb) {
  const r = Math.min((yb - ya) / 2, x1 - x0);
  return `${M(x0, ya)}H${f(x1 - r)}${arc(x1 - r, ya + r, r, r, 270, 360)}V${f(yb - r)}${arc(x1 - r, yb - r, r, r, 0, 90)}H${f(x0)}`;
}

const DIGITS = {
  '0': (b) => stadium(b.x0, b.x1, b.y0, b.y1, 1.08),
  '1': (b) => `${M(b.x1 - b.s * .15, -b.o)}V${f(b.h + b.o)}${M(b.x1 - b.s * .15, b.y0)}L${f(b.x0 - b.s * .1)} ${f(b.h * .27)}`,
  '2': (b) => {
    const rx = (b.x1 - b.x0) / 2, ry = rx * .98, cy = b.y0 + ry;
    return `${from(b.cx, cy, rx, ry, 192)}${arc(b.cx, cy, rx, ry, 192, 380)}L${f(b.x0)} ${f(b.y1)}H${f(b.w + b.o)}`;
  },
  '3': (b) => {
    // Чаши одной ширины на общей оси: верхняя ниже нижней только по высоте
    const r1y = (b.h * .47 - b.y0) / 2, r2y = (b.y1 - b.h * .47) / 2, rx1 = (b.x1 - b.x0) / 2, rx2 = rx1;
    const c1 = b.y0 + r1y, c2 = b.y1 - r2y, cx1 = b.cx;
    return `${from(cx1, c1, rx1, r1y, 200)}${arc(cx1, c1, rx1, r1y, 200, 450)}H${f(b.cx)}${arc(b.cx, c2, rx2, r2y, 270, 520)}`;
  },
  '4': (b) => {
    const xs = b.x0 + (b.x1 - b.x0) * .86, yb = b.h * .7;
    return `${M(xs, b.h + b.o)}V${f(b.y0 * .6)}L${f(b.x0)} ${f(yb)}H${f(b.w + b.o)}`;
  },
  '5': (b) => {
    const ry = (b.y1 - b.h * .35) / 2, rx = (b.x1 - b.x0) / 2 * 1.02, cy = b.y1 - ry;
    const [jx, jy] = pt(b.cx, cy, rx, ry, 214);
    return `${M(b.x1, b.y0)}H${f(jx)}V${f(jy)}${arc(b.cx, cy, rx, ry, 214, 512)}`;
  },
  '6': (b) => {
    const ry = (b.y1 - b.h * .4) / 2, rx = (b.x1 - b.x0) / 2, cy = b.y1 - ry;
    const big = (b.x1 - b.x0) * .95;
    return `${from(b.cx, cy, rx, ry, 0)}${arc(b.cx, cy, rx, ry, 0, 359.9)}Z${M(b.x0, cy)}C${f(b.x0)} ${f(b.y0 + b.h * .2)} ${f(b.x0 + big * .3)} ${f(b.y0)} ${f(b.x0 + big * .9)} ${f(b.y0 + b.h * .01)}`;
  },
  '7': (b) => `${M(-b.o, b.y0)}H${f(b.x1)}L${f(b.x0 + (b.x1 - b.x0) * .26)} ${f(b.h + b.o)}`,
  '8': (b) => {
    const mid = b.h * .46, r1y = (mid - b.y0) / 2, r2y = (b.y1 - mid) / 2, rx2 = (b.x1 - b.x0) / 2, rx1 = rx2 * .86;
    return `${from(b.cx, b.y0 + r1y, rx1, r1y, 0)}${arc(b.cx, b.y0 + r1y, rx1, r1y, 0, 359.9)}Z${from(b.cx, b.y1 - r2y, rx2, r2y, 0)}${arc(b.cx, b.y1 - r2y, rx2, r2y, 0, 359.9)}Z`;
  },
};
/* Белорусская «4» (по референсу BY): открытая — диагональ не доходит до стойки,
   стойка начинается от 0,45 высоты, перекладина на 0,65 высоты до правого края. */
const BY_FORMS = {
  '4': (b) => {
    const top = b.w * .69, yb = b.h * .65, kx = (top - b.x0) / yb;
    return `${M(top + kx * b.o, -b.o)}L${f(b.x0)} ${f(yb)}H${f(b.w + b.o)}${M(b.x1, b.h * .45)}V${f(b.h + b.o)}`;
  },
};
DIGITS['9'] = (b) => `${DIGITS['6'](b)}" transform="rotate(180 ${f(b.cx)} ${f(b.cy)})`;

const LETTERS = {
  A: (b) => {
    const top = -b.s * .2, k = b.h * .7;
    const lx = (y) => b.x0 - b.s * .1 + (b.cx - b.x0 + b.s * .1) * (1 - (y - top) / (b.h + b.o - top));
    return `${M(b.x0 - b.s * .1 - b.o * .4, b.h + b.o)}L${f(b.cx)} ${f(top)}L${f(b.x1 + b.s * .1 + b.o * .4)} ${f(b.h + b.o)}${M(lx(k), k)}H${f(b.w - lx(k))}`;
  },
  B: (b) => `${M(b.x0, -b.o)}V${f(b.h + b.o)}${bowl(b.x0, b.x1 - b.s * .12, b.y0, b.h * .47)}${bowl(b.x0, b.x1, b.h * .47, b.y1)}`,
  C: (b) => { const rx = (b.x1 - b.x0) / 2, ry = (b.y1 - b.y0) / 2; return `${from(b.cx, b.cy, rx, ry, -42)}${arc(b.cx, b.cy, rx, ry, -42, -318)}`; },
  D: (b) => `${M(b.x0, -b.o)}V${f(b.h + b.o)}${bowl(b.x0, b.x1, b.y0, b.y1)}`,
  E: (b) => `${M(b.w + b.o, b.y0)}H${f(b.x0)}V${f(b.y1)}H${f(b.w + b.o)}${M(b.x0, b.cy)}H${f(b.x1 - b.s * .4)}`,
  F: (b) => `${M(b.w + b.o, b.y0)}H${f(b.x0)}V${f(b.h + b.o)}${M(b.x0, b.h * .48)}H${f(b.x1 - b.s * .5)}`,
  G: (b) => { const rx = (b.x1 - b.x0) / 2, ry = (b.y1 - b.y0) / 2; return `${from(b.cx, b.cy, rx, ry, -40)}${arc(b.cx, b.cy, rx, ry, -40, -360)}V${f(b.h * .55)}H${f(b.cx + b.s * .2)}`; },
  H: (b) => `${M(b.x0, -b.o)}V${f(b.h + b.o)}${M(b.x1, -b.o)}V${f(b.h + b.o)}${M(b.x0, b.h * .5)}H${f(b.x1)}`,
  I: (b) => `${M(b.cx, -b.o)}V${f(b.h + b.o)}`,
  J: (b) => { const r = (b.x1 - b.x0) / 2; return `${M(b.x1, -b.o)}V${f(b.y1 - r)}${arc(b.cx, b.y1 - r, r, r, 0, 180)}V${f(b.y1 - r * 1.4)}`; },
  K: (b) => `${M(b.x0, -b.o)}V${f(b.h + b.o)}${M(b.x1 + b.s * .2, -b.o)}L${f(b.x0)} ${f(b.h * .6)}${M(b.x0 + (b.x1 - b.x0) * .3, b.h * .45)}L${f(b.x1 + b.s * .2)} ${f(b.h + b.o)}`,
  L: (b) => `${M(b.x0, -b.o)}V${f(b.y1)}H${f(b.w + b.o)}`,
  M: (b) => `${M(b.x0, b.h + b.o)}V${f(b.y0 * .4)}L${f(b.cx)} ${f(b.h * .66)}L${f(b.x1)} ${f(b.y0 * .4)}V${f(b.h + b.o)}`,
  N: (b) => `${M(b.x0, b.h + b.o)}V${f(b.y0 * .4)}L${f(b.x1)} ${f(b.y1 - b.y0 * .4)}V${f(-b.o)}`,
  O: (b) => stadium(b.x0, b.x1, b.y0, b.y1, 1.0),
  P: (b) => `${M(b.x0, b.h + b.o)}V${f(-b.o)}${bowl(b.x0, b.x1, b.y0, b.h * .58)}`,
  Q: (b) => `${LETTERS.O(b)}${M(b.cx + b.s * .3, b.h * .66)}L${f(b.x1 + b.s * .3)} ${f(b.h + b.o * .3)}`,
  R: (b) => `${LETTERS.P(b)}${M(b.cx, b.h * .56)}L${f(b.x1 + b.s * .2)} ${f(b.h + b.o)}`,
  S: (b) => {
    const r1y = (b.h * .49 - b.y0) / 2, r2y = (b.y1 - b.h * .49) / 2, rx1 = (b.x1 - b.x0) / 2 * .95, rx2 = (b.x1 - b.x0) / 2;
    const c1 = b.y0 + r1y, c2 = b.y1 - r2y;
    return `${from(b.cx, c1, rx1, r1y, -20)}${arc(b.cx, c1, rx1, r1y, -20, -270)}${arc(b.cx, c2, rx2, r2y, -90, 160)}`;
  },
  T: (b) => `${M(-b.o, b.y0)}H${f(b.w + b.o)}${M(b.cx, b.y0)}V${f(b.h + b.o)}`,
  U: (b) => { const r = (b.x1 - b.x0) / 2; return `${M(b.x0, -b.o)}V${f(b.y1 - r)}${arc(b.cx, b.y1 - r, r, r, 180, 0)}V${f(-b.o)}`; },
  V: (b) => `${M(b.x0 - b.s * .2, -b.o)}L${f(b.cx)} ${f(b.h + b.s * .2)}L${f(b.x1 + b.s * .2)} ${f(-b.o)}`,
  W: (b) => `${M(b.x0 - b.s * .1, -b.o)}L${f(b.x0 + (b.x1 - b.x0) * .24)} ${f(b.h + b.s * .2)}L${f(b.cx)} ${f(b.h * .3)}L${f(b.x0 + (b.x1 - b.x0) * .76)} ${f(b.h + b.s * .2)}L${f(b.x1 + b.s * .1)} ${f(-b.o)}`,
  X: (b) => `${M(b.x0 - b.s * .1, -b.o)}L${f(b.x1 + b.s * .1)} ${f(b.h + b.o)}${M(b.x1 + b.s * .1, -b.o)}L${f(b.x0 - b.s * .1)} ${f(b.h + b.o)}`,
  Y: (b) => `${M(b.x0 - b.s * .2, -b.o)}L${f(b.cx)} ${f(b.h * .52)}L${f(b.x1 + b.s * .2)} ${f(-b.o)}${M(b.cx, b.h * .52)}V${f(b.h + b.o)}`,
  Z: (b) => `${M(b.x0, b.y0)}H${f(b.x1)}L${f(b.x0)} ${f(b.y1)}H${f(b.x1)}`,
  'У': (b) => `${M(b.x1 + b.s * .1, -b.o)}L${f(b.x0 + (b.x1 - b.x0) * .3)} ${f(b.h + b.o)}${M(b.x0 - b.s * .1, -b.o)}L${f(b.x0 + (b.x1 - b.x0) * .58)} ${f(b.h * .68)}`,
  '-': (b) => `${M(-b.o, b.h * .44)}H${f(b.w + b.o)}`,
};
// Кириллица номера -> форма глифа (У рисуется отдельно: у кириллической буквы хвост, а не стойка)
const CYR = { 'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'Х': 'X', 'І': 'I' };
// Ширина глифа в долях высоты
const WIDTH = {
  digit: { '1': .44, _: .61 },
  letter: { A: .72, B: .72, C: .72, D: .74, E: .66, F: .64, G: .74, H: .71, I: .17, J: .64, K: .76, L: .62, M: .79, N: .76,
    O: .76, P: .64, Q: .76, R: .74, S: .7, T: .78, U: .74, V: .8, W: 1.04, X: .78, Y: .8, Z: .7, 'У': .78, '-': .45, _: .72 },
};

/* glyph(ch, x, y, h, s): глиф по левому верхнему углу; возвращает { svg, w }. */
export function glyphWidth(ch, h, k = 1) {
  const key = CYR[ch] || ch;
  const t = /\d/.test(key) ? WIDTH.digit : WIDTH.letter;
  return (t[key] ?? t._) * h * k;
}
/* Концы штрихов срезает окно вложенного <svg> размером с глиф (overflow hidden).
   Раньше это делал clipPath с id: при нескольких номерах на странице Chrome местами срезал
   верх и низ знаков. Окно без id от этого не зависит. class="pg" и data-ch — для проверки границ. */
export function glyph(ch, x, y, h, s, attrs = '', k = 1, forms) {
  const key = CYR[ch] || ch;
  const draw = forms?.[key] || DIGITS[key] || LETTERS[key];
  const w = glyphWidth(ch, h, k);
  if (!draw) return { svg: '', w };
  const b = box(w, h, s);
  const one = (d) => `<path d="${d(b)}" fill="none" stroke-width="${f(s)}" ${attrs}/>`;
  const cell = (d, dy = 0) => `<svg y="${f(dy)}" width="${f(w)}" height="${f(h)}" overflow="hidden">${one(d)}</svg>`;
  if (ROLL && /[\p{L}\d]/u.test(ch)) {
    /* Лента: каждый знак обрезан своим окном w×h, как в покое (концы штрихов ровные, ничего не торчит).
       Окно маски выше знака на ROLL_PAD·h сверху и снизу: знак целиком помещается в маску и въезжает в неё
       целым, обрезается только при выходе за запас. Шаг ленты h·(1 + 2·ROLL_PAD): в покое соседние знаки
       ленты лежат за пределами маски. Случайные знаки рисуются в ширине настоящего. */
    const m = h * ROLL_PAD, pitch = h + 2 * m;
    const pool = /\d/.test(ch) ? '0123456789' : ROLL.letters, n = 6 + Math.floor(Math.random() * 3);
    const strip = Array.from({ length: n - 1 }, () => pool[Math.floor(Math.random() * pool.length)]);
    const delay = Math.min(ROLL.seq++ * 18, 240);
    const cells = strip.map((c, i) => { const k = CYR[c] || c, d = forms?.[k] || DIGITS[k] || LETTERS[k]; return d ? cell(d, m + i * pitch) : ''; }).join('')
      + cell(draw, m + (n - 1) * pitch);
    const svg = `<svg class="pg pg-roll" data-ch="${escAttr(ch)}" x="${f(x)}" y="${f(y - m)}" width="${f(w)}" height="${f(h + 2 * m)}" overflow="hidden">`
      + `<g class="pgs" style="--spin-delay:${delay}ms;--roll:${f(-(n - 1) * pitch)}px">${cells}</g></svg>`;
    return { svg, w };
  }
  const svg = `<svg class="pg" data-ch="${escAttr(ch)}" x="${f(x)}" y="${f(y)}" width="${f(w)}" height="${f(h)}" overflow="hidden">${one(draw)}</svg>`;
  return { svg, w };
}

/* Строка глифов, центрированных в заданных точках: items = [{ch, cx}], общая база снизу (yb). */
function placed(items, yb, h, s) {
  return items.map(({ ch, cx, hh = h, ss = s }) => glyph(ch, cx - glyphWidth(ch, hh) / 2, yb - hh, hh, ss).svg).join('');
}
// Строка по ширине: глифы подряд с шагом gap, центр строки в cx.
// k — множитель ширины: число или функция от символа
function run(text, cx, yb, h, s, gap, k = 1) {
  const kk = (ch) => (typeof k === 'function' ? k(ch) : k);
  const chars = [...text], ws = chars.map((ch) => glyphWidth(ch, h, kk(ch)));
  let x = cx - (ws.reduce((a, b) => a + b, 0) + gap * (chars.length - 1)) / 2;
  return chars.map((ch, i) => { const g = glyph(ch, x, yb - h, h, s, '', kk(ch)).svg; x += ws[i] + gap; return g; }).join('');
}

const runWidth = (text, h, gap, k = 1) => [...text].reduce((a, ch) => a + glyphWidth(ch, h, k), 0) + gap * ([...text].length - 1);

const FLAG_RU = (x, y, w, h) => `<g transform="translate(${f(x)} ${f(y)})"><rect width="${f(w)}" height="${f(h / 3)}" fill="#fff"/><rect y="${f(h / 3)}" width="${f(w)}" height="${f(h / 3)}" fill="#1c57a5"/><rect y="${f(h * 2 / 3)}" width="${f(w)}" height="${f(h / 3)}" fill="#d52b1e"/><rect width="${f(w)}" height="${f(h)}" fill="none" stroke="#111" stroke-width=".8"/></g>`;

/* Толщина штриха, мм. Замер на стенде: модель уменьшается до разрешения референса,
   затем у обеих берётся медиана толщины по хребту карты расстояний (замер в мм):
   UA 7,75 → 7,6, BY 8,25 → 8,2; GE — среднее UA и BY.
   У РФ обрезка референса 241 px, её замер завышает штрих размытием: регион РФ и KZ берут
   долю штриха от высоты знака у основной строки РФ (9,2 / 76 ≈ 12,1 %), чтобы вес был одним шрифтом.
   opts.sw в plate*() перекрывает значения — для замеров на стенде. */
const RU_RATIO = 9.2 / 76;
// KZ: замер по фото настоящих номеров (строки «777XXX 17» и «777GGG 17») дал цифры 11,2 мм, буквы 7,8 мм,
// регион 10,8 мм. На экране это слишком жирно (решение заказчика): цифры и регион 9,8 / 9,6 мм —
// между замером и РФ (9,2), буквы 7,3 мм; цифры по-прежнему жирнее букв, как на фото.
const SW = { ru: 9.2, ruReg: f(58.3 * RU_RATIO), rus: 3.8, ua: 7.6, by: 8.2, ge: 7.9, kz: 9.8, kzLet: 7.3, kzReg: 9.6 };
const sw = (opts) => ({ ...SW, ...(opts.sw || {}) });

/* Наборы цифр: одна и та же форма глифа, меняются только высота, штрих и ширина знака (k). */
// k7 — «7» уже остальных только в двузначном регионе (по референсу); трёхзначный сужен целиком до .95
const RU_REG = { h: 58.3, k2: 1, k3: .95, k7: .9, gap2: 7.5, gap3: 3.5, cx2: 455.3, cx3: 457.2 };
export const GLYPH_SET = {
  get ruMain() { return { h: 76, s: SW.ru, k: () => 1, gap: 8 }; },
  get ruReg2() { return { h: RU_REG.h, s: SW.ruReg, k: (c) => RU_REG.k2 * (c === '7' ? RU_REG.k7 : 1), gap: RU_REG.gap2 }; },
  get ruReg3() { return { h: RU_REG.h, s: SW.ruReg, k: () => RU_REG.k3, gap: RU_REG.gap3 }; },
  get by() { return { h: 64, s: SW.by, k: (c) => ({ '1': 1.08 }[c] ?? .94), gap: 12, forms: BY_FORMS }; },
  get kzMain() { return { h: KZ.dh, s: SW.kz, k: (c) => (c === '1' ? KZ.k1 : KZ.k), gap: KZ.gap, forms: KZ_FORMS }; },
  get kzReg() { return { h: KZ.rh, s: SW.kzReg, k: (c) => (c === '1' ? KZ.k1 : KZ.rk), gap: KZ.rgap, forms: KZ_FORMS }; },
  get kzLet() { return { h: KZ.lh, s: SW.kzLet, k: kzK, gap: KZ.gap, chars: 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' }; },
  get ruLet() { return { h: 58, s: SW.ru, k: () => 1, gap: 8, chars: 'АВЕКМНОРСТУХ' }; },
};

/* Номер РФ, тип 1: 520×112 мм. display «А150МР 97». */
export function plateRU(display, opts = {}) {
  const [main = '', region = ''] = String(display).split(' ');
  const ch = [...main];
  const W = sw(opts), S = W.ru;
  // Центры знакомест по референсу: буква, три цифры, две буквы
  const cells = [
    { ch: ch[0], cx: 55, hh: 58 }, { ch: ch[1], cx: 113, hh: 76 }, { ch: ch[2], cx: 170.5, hh: 76 },
    { ch: ch[3], cx: 225.5, hh: 76 }, { ch: ch[4], cx: 288, hh: 58 }, { ch: ch[5], cx: 346, hh: 58 },
  ].filter((c) => c.ch);
  const ink = opts.ink ?? '#121212';
  const three = region.length > 2, R = RU_REG;
  // opts.compact (мелкий номер, шаг 13А): регион ниже (44 мм), «RUS» и флаг крупнее ГОСТ в 1,4–1,7 раза,
  // чтобы на знаке шириной 35–60 px флаг читался цветной полоской, а «RUS» — мелким текстом
  const C = opts.compact, rh = C ? 44 : R.h, rb = C ? 52 : 71.7, rs = C ? f(W.ruReg * 44 / R.h) : W.ruReg;
  const [body, reg] = rollable(opts, 'RU', () => [placed(cells, 93, 76, S), three
    ? run(region, R.cx3, rb, rh, rs, R.gap3 * rh / R.h, R.k3)
    : run(region, R.cx2, rb, rh, rs, R.gap2 * rh / R.h, (c) => R.k2 * (c === '7' ? R.k7 : 1))]);
  // Регион: те же глифы, что в основной строке, высота 58,3 мм по референсу.
  // Три цифры полной ширины в поле не помещаются — знаки сужены на 5 % (k3), форма та же.
  // «RUS» и флаг на одной вертикальной середине (y 89,5); высота 20 мм и ширина 56 мм по референсу.
  // Группа .pl-rus: в приложении её прячет CSS, когда знак около 20 px по высоте и мельче (там не читается);
  // opts.mini убирает её совсем (номер на машине в строках топа и дуэлях).
  const rus = C ? run('RUS', 401.5 + runWidth('RUS', 30, 3, .9) / 2, 102.5, 30, 5.4, 3, .9)
    : run('RUS', 433.6, 99.5, 20, W.rus, 3, 1.15);
  const chars = `<g stroke="${ink}" stroke-linejoin="miter" stroke-miterlimit="2.2">${body}${reg}</g>`;
  // Компактный блок: класс pl-rusc, CSS его не прячет (флаг виден всегда)
  // compact: 'flag' — совсем мелкий номер: «RUS» не читается, остаётся только флаг, крупнее и по центру поля
  const rusFlag = C === 'flag' ? `<g class="pl-rusc">${FLAG_RU(421, 63, 72, 39)}</g>`
    : C ? `<g class="pl-rusc"><g stroke="${ink}" stroke-linejoin="miter" stroke-miterlimit="2.2">${rus}</g>${FLAG_RU(470, 69, 43.5, 33)}</g>`
    : opts.mini ? '' : `<g class="pl-rus"><g stroke="${ink}" stroke-linejoin="miter" stroke-miterlimit="2.2">${rus}</g>${FLAG_RU(474.7, 81.6, 34.5, 15.8)}</g>`;
  const emboss = opts.emboss === false ? '' :
    `<g stroke="#fff" stroke-linejoin="miter" stroke-miterlimit="2.2" opacity=".85" transform="translate(-.5 -.7)">${body}${reg}</g>`
    + `<g stroke="#000" stroke-linejoin="miter" stroke-miterlimit="2.2" opacity=".28" transform="translate(.7 1)">${body}${reg}</g>`;
  return svgWrap(display, `${frame([[3.4, 390.2], [397.8, 118.8]])}${emboss}${chars}${rusFlag}`, opts);
}

/* ---------- UA, BY, KZ, GE: 520×112 мм, символы одной высоты, полоса страны слева ---------- */
const diamonds = (x, h, w) => Array.from({ length: Math.floor(h / (w * 1.1)) }, (_, i) => {
  const cy = w * .55 + i * w * 1.1;
  return `M${f(x)} ${f(cy - w / 2)}l${f(w / 2)} ${f(w / 2)}l${f(-w / 2)} ${f(w / 2)}l${f(-w / 2)} ${f(-w / 2)}Z`;
}).join('');
const FLAGS = {
  UA: (w, h) => `<rect width="${w}" height="${h / 2}" fill="#0057b8"/><rect y="${h / 2}" width="${w}" height="${h / 2}" fill="#ffd700"/>`,
  // Беларусь: красная и зелёная полосы, у древка белая полоса с красным орнаментом
  BY: (w, h) => `<rect width="${w}" height="${h * 2 / 3}" fill="#c8313e"/><rect y="${h * 2 / 3}" width="${w}" height="${h / 3}" fill="#4aa657"/><rect width="${f(w * .14)}" height="${h}" fill="#fff"/><path d="${diamonds(w * .07, h, w * .1)}" fill="#c8313e"/>`,
  KZ: (w, h) => `<rect width="${w}" height="${h}" fill="#00afca"/><circle cx="${f(w * .52)}" cy="${f(h * .4)}" r="${f(h * .19)}" fill="#fec50c"/><path d="M${f(w * .33)} ${f(h * .74)}q${f(w * .19)} ${f(-h * .13)} ${f(w * .38)} 0" stroke="#fec50c" stroke-width="${f(h * .06)}" fill="none"/><path d="M${f(w * .07)} 0v${h}" stroke="#fec50c" stroke-width="${f(w * .05)}" stroke-dasharray="${f(h * .06)} ${f(h * .04)}"/>`,
  GE: (w, h) => `<rect width="${w}" height="${h}" fill="#fff"/><path d="M${w / 2} 0v${h}M0 ${h / 2}h${w}" stroke="#e8112d" stroke-width="${h * .2}"/><path d="M${w * .25} ${h * .12}v${h * .26}M${w * .19} ${h * .25}h${w * .12}M${w * .75} ${h * .12}v${h * .26}M${w * .69} ${h * .25}h${w * .12}M${w * .25} ${h * .62}v${h * .26}M${w * .19} ${h * .75}h${w * .12}M${w * .75} ${h * .62}v${h * .26}M${w * .69} ${h * .75}h${w * .12}" stroke="#e8112d" stroke-width="${h * .07}"/>`,
};
const flagAt = (c, x, y, w, h) => `<g transform="translate(${f(x)} ${f(y)})">${FLAGS[c](w, h)}<rect width="${f(w)}" height="${f(h)}" fill="none" stroke="#0006" stroke-width=".6"/></g>`;

/* Группы символов («AA», «1234», «BC») в поле [xa, xb], по центру поля.
   gap — промежуток внутри группы, gg — между группами (число или список), kb — ширина глифов. */
function groups(parts, xa, xb, yb, h, s, gap, gg, kb = .84, forms) {
  const kc = (ch) => (typeof kb === 'function' ? kb(ch) : kb);
  // h и s — число или функция от символа (у KZ цифры выше и жирнее букв); база общая (yb)
  const hc = (ch) => (typeof h === 'function' ? h(ch) : h), sc = (ch) => (typeof s === 'function' ? s(ch) : s);
  const gaps = parts.map((_, i) => (Array.isArray(gg) ? gg[i] ?? 0 : gg));
  const widths = parts.map((t) => [...t].reduce((a, ch) => a + glyphWidth(ch, hc(ch), kc(ch)), 0) + gap * ([...t].length - 1));
  const total = widths.reduce((a, b) => a + b, 0) + gaps.slice(0, -1).reduce((a, b) => a + b, 0);
  const k = Math.min(1, (xb - xa) / total);   // длинный номер сжимается по ширине, высота та же
  let x = (xa + xb) / 2 - total * k / 2;
  return parts.map((t, i) => {
    let out = '';
    [...t].forEach((ch, j) => {
      const g = glyph(ch, x, yb - hc(ch), hc(ch), sc(ch), '', kc(ch) * k, forms);
      out += g.svg; x += g.w + (j < [...t].length - 1 ? gap * k : 0);
    });
    x += gaps[i] * k;
    return out;
  }).join('');
}

function frame(fields) {
  const id = `plg${++gidSeq}`;
  return `${gradient(id)}<rect x=".4" y=".4" width="519.2" height="111.2" rx="9" fill="#141414" stroke="#6f6f6a" stroke-width=".8"/>
    ${fields.map(([x, w]) => `<rect x="${x}" y="3.4" width="${w}" height="105.2" rx="7" fill="url(#${id})"/>`).join('')}`;
}
function ink(body, emboss) {
  const g = (attrs) => `<g stroke-linejoin="miter" stroke-miterlimit="2.2" ${attrs}>${body}</g>`;
  return (emboss === false ? '' : g('stroke="#fff" opacity=".85" transform="translate(-.5 -.7)"') + g('stroke="#000" opacity=".28" transform="translate(.7 1)"'))
    + g('stroke="#121212"');
}
// Синяя полоса слева (UA, GE): флаг сверху, код страны белым снизу. Левые углы скруглены вместе с полем.
// compact (шаг 13А): флаг крупнее в 1,5 раза — на мелком номере виден цветной полоской
function blueBand(c, compact) {
  return `<path d="M45.5 3.4V108.6H10.4a7 7 0 0 1-7-7V10.4a7 7 0 0 1 7-7Z" fill="#0f4aa8"/>${compact ? flagAt(c, 6, 14, 36, 24) : flagAt(c, 12.7, 24, 25.4, 16)}`
    + `<g stroke="#fff" stroke-linejoin="miter">${run(c, 25.4, 90, 21, 3.9, 2.6)}</g>`;
}
// Без полосы (BY, KZ): крупный флаг слева сверху, под ним код страны чёрным.
function whiteBand(c, [fx, fy, fw, fh], [cx, yb, th, ts]) {
  return `${flagAt(c, fx, fy, fw, fh)}<g stroke="#121212" stroke-linejoin="miter">${run(c, cx, yb, th, ts, th * .14)}</g>`;
}

/* Размеры знаков ниже — по замерам референсов в мм знака 520×112 (шаг 12Б.1). */
export function plateUA(display, opts = {}) {
  const parts = String(display).split(' ').filter(Boolean);   // «AA 1234 BC»
  const body = rollable(opts, 'UA', () => groups(parts, 56, 507, 90, 64, sw(opts).ua, 11, 39, (c) => (/\d/.test(c) ? .82 : .76)));
  return svgWrap(display, frame([[3.4, 513.2]]) + blueBand('UA', opts.compact) + ink(body, opts.emboss), opts);
}
export function plateBY(display, opts = {}) {
  const [main = '', reg = ''] = String(display).split('-');   // «1234 AB-7»
  const [digits = '', letters = ''] = main.split(' ').filter(Boolean);
  const body = rollable(opts, 'BY', () => groups([digits, letters, '-', reg], 84, 492, 88.5, 64, sw(opts).by, 12, [31.5, 16, 23], (c) => ({ '1': 1.08, '-': .87, T: .9 }[c] ?? .94), BY_FORMS));
  return svgWrap(display, frame([[3.4, 513.2]]) + whiteBand('BY', opts.compact ? [7, 9, 66, 42] : [9.4, 22.7, 53.4, 26], [30.8, 94.7, 24, 3.4]) + ink(body, opts.emboss), opts);
}
/* KZ по фото настоящих номеров (мм знака 520×112): цифры 81,5 мм (верх 14,5, база 96), буквы 62,5 мм
   на той же базе — отношение высот 1,3; ширина знаков 0,87 от РФ; промежутки 9,2 мм и между группами
   тоже около 9; рамка региона по x 397–400; регион: цифры 80 мм, «1» с флажком, «7» шире основной.
   Круглые буквы шире: G на фото 0,70 высоты против 0,68 у X (kr). «Kz»: K 30,5 мм, z на фото на 0–4 % ниже K
   (замер по трём номерам), здесь 0,97. */
const KZ = { dh: 81.5, lh: 62.5, base: 96, k: .87, kr: .95, k1: 1.06, gap: 9.2, gg: 9.3, rh: 80, rbase: 95.5, rk: .92, rgap: 9.8, zh: .97 };
const kzK = (c) => (c === '1' ? KZ.k1 : /[CDGOQS]/.test(c) ? KZ.kr : KZ.k);
const KZ_FORMS = {
  // «1»: флажок от верха стойки вниз влево до 0,43 высоты, конец среза поперёк штриха
  '1': (b) => `${M(b.x1, -b.o)}V${f(b.h + b.o)}${M(b.x1, b.y0)}L${f(b.x0)} ${f(b.h * .43)}`,
};
function kzCode(compact) {
  const K = glyph('K', 10.2, 96 - 30.5, 30.5, 3.4, '', 23 / (.76 * 30.5)).svg;
  const zh = 30.5 * KZ.zh, z = glyph('Z', 39.8, 96 - zh, zh, 3.4, '', 23.4 / (.7 * zh)).svg;
  return `${compact ? flagAt('KZ', 6, 8, 64, 48) : flagAt('KZ', 8.5, 18.5, 54.5, 33)}<g stroke="#121212" stroke-linejoin="miter">${K}${z}</g>`;
}
export function plateKZ(display, opts = {}) {
  const t = String(display).split(' ').filter(Boolean);   // «123 ABC 02»
  const reg = t.pop() || '';
  const W = sw(opts), dig = (c) => /\d/.test(c);
  const body = rollable(opts, 'KZ', () => groups(t, 78.8, 384.5, KZ.base, (c) => (dig(c) ? KZ.dh : KZ.lh), (c) => (dig(c) ? W.kz : W.kzLet),
    KZ.gap, KZ.gg, kzK, KZ_FORMS)
    + groups([reg], 404, 516, KZ.rbase, KZ.rh, W.kzReg, KZ.rgap, 0, (c) => (c === '1' ? KZ.k1 : KZ.rk), KZ_FORMS));
  return svgWrap(display, frame([[3.4, 392.5], [400.1, 116.5]]) + kzCode(opts.compact) + ink(body, opts.emboss), opts);
}
export function plateGE(display, opts = {}) {
  const parts = String(display).split('-').filter(Boolean);   // «AB-123-CD»
  const body = rollable(opts, 'GE', () => groups(parts.flatMap((p, i) => (i ? ['-', p] : [p])), 56, 510, 90, 64, sw(opts).ge, 10, 12, .86));
  return svgWrap(display, frame([[3.4, 513.2]]) + blueBand('GE', opts.compact) + ink(body, opts.emboss), opts);
}
// opts.decor: подпись даёт обёртка (renderPlate), сам SVG скрыт от экранного диктора
const svgWrap = (label, inner, opts = {}) => `<svg class="pls" viewBox="0 0 520 112" ${opts.decor ? 'aria-hidden="true" focusable="false"'
  : `role="img" aria-label="${escAttr(label)}"`} xmlns="http://www.w3.org/2000/svg">${inner}</svg>`;

export function plateSVG(p, opts = {}) {
  const d = String(p.display || '');
  return ({ RU: plateRU, UA: plateUA, BY: plateBY, KZ: plateKZ, GE: plateGE }[p.country] || plateRU)(d, opts);
}
