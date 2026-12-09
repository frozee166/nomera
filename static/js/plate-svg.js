/* Номерной знак как SVG в миллиметрах (шаг 12Б.1). Глифы нарисованы здесь же линиями
   постоянной толщины (по мотивам ГОСТ Р 50577), шрифты не нужны. Ноль без черты. */

const f = (n) => Math.round(n * 100) / 100;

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
    const r1y = (b.h * .47 - b.y0) / 2, r2y = (b.y1 - b.h * .47) / 2, rx1 = (b.x1 - b.x0) / 2 * .92, rx2 = (b.x1 - b.x0) / 2;
    const c1 = b.y0 + r1y, c2 = b.y1 - r2y, cx1 = b.cx - (b.x1 - b.x0) / 2 * .06;
    return `${from(cx1, c1, rx1, r1y, 200)}${arc(cx1, c1, rx1, r1y, 200, 450)}H${f(b.cx)}${arc(b.cx, c2, rx2, r2y, 270, 520)}`;
  },
  '4': (b) => {
    const xs = b.x0 + (b.x1 - b.x0) * .72, yb = b.h * .7;
    return `${M(xs, b.h + b.o)}V${f(b.y0 * .6)}L${f(b.x0)} ${f(yb)}H${f(b.w + b.o)}`;
  },
  '5': (b) => {
    const ry = (b.y1 - b.h * .35) / 2, rx = (b.x1 - b.x0) / 2 * 1.02, cy = b.y1 - ry;
    const [jx, jy] = pt(b.cx, cy, rx, ry, 214);
    return `${M(b.x1, b.y0)}H${f(jx)}V${f(jy)}${arc(b.cx, cy, rx, ry, 214, 512)}`;
  },
  '6': (b) => {
    const ry = (b.y1 - b.h * .31) / 2, rx = (b.x1 - b.x0) / 2, cy = b.y1 - ry;
    const big = (b.x1 - b.x0) * .95;
    return `${from(b.cx, cy, rx, ry, 0)}${arc(b.cx, cy, rx, ry, 0, 359.9)}Z${M(b.x0, cy)}C${f(b.x0)} ${f(b.y0 + b.h * .2)} ${f(b.x0 + big * .3)} ${f(b.y0)} ${f(b.x0 + big * .82)} ${f(b.y0)}`;
  },
  '7': (b) => `${M(-b.o, b.y0)}H${f(b.x1)}L${f(b.x0 + (b.x1 - b.x0) * .36)} ${f(b.h + b.o)}`,
  '8': (b) => {
    const mid = b.h * .46, r1y = (mid - b.y0) / 2, r2y = (b.y1 - mid) / 2, rx2 = (b.x1 - b.x0) / 2, rx1 = rx2 * .86;
    return `${from(b.cx, b.y0 + r1y, rx1, r1y, 0)}${arc(b.cx, b.y0 + r1y, rx1, r1y, 0, 359.9)}Z${from(b.cx, b.y1 - r2y, rx2, r2y, 0)}${arc(b.cx, b.y1 - r2y, rx2, r2y, 0, 359.9)}Z`;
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
  '-': (b) => `${M(-b.o, b.h * .5)}H${f(b.w + b.o)}`,
};
// Кириллица номера -> форма глифа (У рисуется отдельно: у кириллической буквы хвост, а не стойка)
const CYR = { 'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'Х': 'X', 'І': 'I' };
// Ширина глифа в долях высоты
const WIDTH = {
  digit: { '1': .4, _: .66 },
  letter: { A: .8, B: .72, C: .72, D: .74, E: .66, F: .64, G: .74, H: .74, I: .17, J: .64, K: .76, L: .62, M: .88, N: .76,
    O: .76, P: .7, Q: .76, R: .74, S: .7, T: .72, U: .74, V: .8, W: 1.04, X: .78, Y: .8, Z: .7, 'У': .78, '-': .5, _: .72 },
};

/* glyph(ch, x, y, h, s): глиф по левому верхнему углу; возвращает { svg, w }. */
export function glyphWidth(ch, h, k = 1) {
  const key = CYR[ch] || ch;
  const t = /\d/.test(key) ? WIDTH.digit : WIDTH.letter;
  return (t[key] ?? t._) * h * k;
}
let clipSeq = 0;
export function glyph(ch, x, y, h, s, attrs = '', k = 1) {
  const key = CYR[ch] || ch;
  const draw = DIGITS[key] || LETTERS[key];
  const w = glyphWidth(ch, h, k);
  if (!draw) return { svg: '', w };
  const b = box(w, h, s), id = `pg${++clipSeq}`;
  const svg = `<g transform="translate(${f(x)} ${f(y)})"><clipPath id="${id}"><rect width="${f(w)}" height="${f(h)}"/></clipPath>`
    + `<path clip-path="url(#${id})" d="${draw(b)}" fill="none" stroke-width="${f(s)}" ${attrs}/></g>`;
  return { svg, w };
}

/* Строка глифов, центрированных в заданных точках: items = [{ch, cx}], общая база снизу (yb). */
function placed(items, yb, h, s) {
  return items.map(({ ch, cx, hh = h, ss = s }) => glyph(ch, cx - glyphWidth(ch, hh) / 2, yb - hh, hh, ss).svg).join('');
}
// Строка по ширине: глифы подряд с шагом gap, центр строки в cx.
function run(text, cx, yb, h, s, gap, k = 1) {
  const chars = [...text], ws = chars.map((ch) => glyphWidth(ch, h, k));
  let x = cx - (ws.reduce((a, b) => a + b, 0) + gap * (chars.length - 1)) / 2;
  return chars.map((ch, i) => { const g = glyph(ch, x, yb - h, h, s, '', k).svg; x += ws[i] + gap; return g; }).join('');
}

const FLAG_RU = (x, y, w, h) => `<g transform="translate(${f(x)} ${f(y)})"><rect width="${f(w)}" height="${f(h / 3)}" fill="#fff"/><rect y="${f(h / 3)}" width="${f(w)}" height="${f(h / 3)}" fill="#1c57a5"/><rect y="${f(h * 2 / 3)}" width="${f(w)}" height="${f(h / 3)}" fill="#d52b1e"/><rect width="${f(w)}" height="${f(h)}" fill="none" stroke="#111" stroke-width=".8"/></g>`;

/* Номер РФ, тип 1: 520×112 мм. display «А150МР 97». */
export function plateRU(display, opts = {}) {
  const [main = '', region = ''] = String(display).split(' ');
  const ch = [...main];
  const S = opts.stroke ?? 9.2;
  // Центры знакомест по референсу: буква, три цифры, две буквы
  const cells = [
    { ch: ch[0], cx: 54, hh: 58 }, { ch: ch[1], cx: 108, hh: 76 }, { ch: ch[2], cx: 166, hh: 76 },
    { ch: ch[3], cx: 224, hh: 76 }, { ch: ch[4], cx: 288, hh: 58 }, { ch: ch[5], cx: 344, hh: 58 },
  ].filter((c) => c.ch);
  const ink = opts.ink ?? '#121212';
  const body = placed(cells, 94, 76, S);
  const reg = run(region, 458, 73, 62, S * .95, region.length > 2 ? 3 : 5, region.length > 2 ? .84 : 1.08);
  const rus = run('RUS', 431, 100, 18, 5, 2.2, 1.05);
  const chars = `<g stroke="${ink}" stroke-linejoin="miter" stroke-miterlimit="2.2">${body}${reg}${rus}</g>`;
  const emboss = opts.emboss === false ? '' :
    `<g stroke="#fff" stroke-linejoin="miter" stroke-miterlimit="2.2" opacity=".85" transform="translate(-.5 -.7)">${body}${reg}</g>`
    + `<g stroke="#000" stroke-linejoin="miter" stroke-miterlimit="2.2" opacity=".28" transform="translate(.7 1)">${body}${reg}</g>`;
  return `<svg class="pls" viewBox="0 0 520 112" role="img" aria-label="${display}" xmlns="http://www.w3.org/2000/svg">
    <defs><linearGradient id="plg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#e9e9e4"/></linearGradient></defs>
    <rect x=".4" y=".4" width="519.2" height="111.2" rx="9" fill="#141414" stroke="#6f6f6a" stroke-width=".8"/>
    <rect x="3.4" y="3.4" width="390.2" height="105.2" rx="7" fill="url(#plg)"/>
    <rect x="397.8" y="3.4" width="118.8" height="105.2" rx="7" fill="url(#plg)"/>
    ${emboss}${chars}${FLAG_RU(467, 81, 41, 19)}
  </svg>`;
}

/* ---------- UA, BY, KZ, GE: 520×112 мм, символы одной высоты, полоса страны слева ---------- */
const FLAGS = {
  UA: (w, h) => `<rect width="${w}" height="${h / 2}" fill="#0057b8"/><rect y="${h / 2}" width="${w}" height="${h / 2}" fill="#ffd700"/>`,
  BY: (w, h) => `<rect width="${w}" height="${h * 2 / 3}" fill="#c8313e"/><rect y="${h * 2 / 3}" width="${w}" height="${h / 3}" fill="#4aa657"/><rect width="${w * .16}" height="${h}" fill="#fff"/><path d="M${w * .08} 1v${h - 2}" stroke="#c8313e" stroke-width="${w * .08}" stroke-dasharray="1.6 1.2"/>`,
  KZ: (w, h) => `<rect width="${w}" height="${h}" fill="#00afca"/><circle cx="${w / 2}" cy="${h * .42}" r="${h * .2}" fill="#fec50c"/><path d="M${w * .3} ${h * .72}q${w * .2} ${-h * .12} ${w * .4} 0" stroke="#fec50c" stroke-width="${h * .06}" fill="none"/>`,
  GE: (w, h) => `<rect width="${w}" height="${h}" fill="#fff"/><path d="M${w / 2} 0v${h}M0 ${h / 2}h${w}" stroke="#e8112d" stroke-width="${h * .2}"/><path d="M${w * .25} ${h * .12}v${h * .26}M${w * .19} ${h * .25}h${w * .12}M${w * .75} ${h * .12}v${h * .26}M${w * .69} ${h * .25}h${w * .12}M${w * .25} ${h * .62}v${h * .26}M${w * .19} ${h * .75}h${w * .12}M${w * .75} ${h * .62}v${h * .26}M${w * .69} ${h * .75}h${w * .12}" stroke="#e8112d" stroke-width="${h * .07}"/>`,
};
const flagAt = (c, x, y, w, h) => `<g transform="translate(${f(x)} ${f(y)})">${FLAGS[c](w, h)}<rect width="${f(w)}" height="${f(h)}" fill="none" stroke="#0006" stroke-width=".6"/></g>`;

// Группы символов («AA», «1234», «BC») в поле [xa, xb]: внутри группы шаг gap, между группами gg.
function groups(parts, xa, xb, yb, h, s, gap, gg, kb = .84) {
  const widths = parts.map((t) => [...t].reduce((a, ch) => a + glyphWidth(ch, h, kb), 0) + gap * ([...t].length - 1));
  const total = widths.reduce((a, b) => a + b, 0) + gg * (parts.length - 1);
  const k = Math.min(1, (xb - xa) / total);   // длинный номер сжимается по ширине, высота та же
  const kg = kb * k;
  let x = (xa + xb) / 2 - total * k / 2;
  return parts.map((t, i) => {
    let out = '';
    for (const ch of t) { const g = glyph(ch, x, yb - h, h, s, '', kg); out += g.svg; x += g.w + gap * k; }
    x += (gg - gap) * k;
    return out;
  }).join('');
}

function frame(fields) {
  return `<defs><linearGradient id="plg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#e9e9e4"/></linearGradient></defs>
    <rect x=".4" y=".4" width="519.2" height="111.2" rx="9" fill="#141414" stroke="#6f6f6a" stroke-width=".8"/>
    ${fields.map(([x, w]) => `<rect x="${x}" y="3.4" width="${w}" height="105.2" rx="7" fill="url(#plg)"/>`).join('')}`;
}
function ink(body, emboss) {
  const g = (attrs) => `<g stroke-linejoin="miter" stroke-miterlimit="2.2" ${attrs}>${body}</g>`;
  return (emboss === false ? '' : g('stroke="#fff" opacity=".85" transform="translate(-.5 -.7)"') + g('stroke="#000" opacity=".28" transform="translate(.7 1)"'))
    + g('stroke="#121212"');
}
// Синяя полоса страны (UA, BY, GE) или белая с флагом (KZ)
function band(c, blue = true) {
  const x = 6.5, w = 42;
  const bg = blue ? `<rect x="${x}" y="6.5" width="${w}" height="99" rx="4" fill="#0f4aa8"/>` : '';
  const color = blue ? '#fff' : '#121212';
  return `${bg}${flagAt(c, x + 6, 22, w - 12, 20)}<g stroke="${color}" stroke-linejoin="miter">${run(c, x + w / 2, 92, 22, 4.4, 2.4)}</g>`;
}

export function plateUA(display, opts = {}) {
  const parts = String(display).split(' ').filter(Boolean);   // «AA 1234 BC»
  return svgWrap(display, frame([[3.4, 513.2]]) + band('UA') + ink(groups(parts, 56, 510, 91, 70, 8.6, 6, 24), opts.emboss));
}
export function plateBY(display, opts = {}) {
  const [main = '', reg = ''] = String(display).split('-');   // «1234 AB-7»
  const [digits = '', letters = ''] = main.split(' ').filter(Boolean);
  const parts = [digits, `${letters}-${reg}`];
  return svgWrap(display, frame([[3.4, 513.2]]) + band('BY') + ink(groups(parts, 56, 510, 91, 70, 8.6, 6, 24), opts.emboss));
}
export function plateKZ(display, opts = {}) {
  const t = String(display).split(' ').filter(Boolean);   // «123 ABC 02»
  const reg = t.pop() || '';
  return svgWrap(display, frame([[3.4, 425], [432.4, 84.2]]) + band('KZ', false)
    + ink(groups(t, 56, 424, 91, 70, 8.6, 6, 24) + groups([reg], 441, 508, 91, 66, 8.2, 5, 0), opts.emboss));
}
export function plateGE(display, opts = {}) {
  const parts = String(display).split('-').filter(Boolean);   // «AB-123-CD»
  const body = groups(parts.flatMap((p, i) => (i ? ['-', p] : [p])), 56, 510, 91, 70, 8.6, 6, 12);
  return svgWrap(display, frame([[3.4, 513.2]]) + band('GE') + ink(body, opts.emboss));
}
const svgWrap = (label, inner) => `<svg class="pls" viewBox="0 0 520 112" role="img" aria-label="${label}" xmlns="http://www.w3.org/2000/svg">${inner}</svg>`;

export function plateSVG(p, opts = {}) {
  const d = String(p.display || '');
  return ({ RU: plateRU, UA: plateUA, BY: plateBY, KZ: plateKZ, GE: plateGE }[p.country] || plateRU)(d, opts);
}
