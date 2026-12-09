/* Проверка границ глифов (шаг 12Б.1): каждый знак каждой страны лежит внутри пластины
   и внутри своего белого поля (или синей полосы UA/GE) с отступом не меньше 1 мм.
   Окно глифа — вложенный <svg class="pg">: краска знака за него не выходит, поэтому достаточно
   проверить окна. Номера собираются так, чтобы встретились все цифры и все буквы страны. */
import { plateSVG } from '/static/js/plate-svg.js';

const MIN = 1;
const chunks = (s, n) => Array.from({ length: Math.ceil(s.length / n) }, (_, i) => s.slice(i * n, i * n + n).padEnd(n, s[0]));
const LAT = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';

// Набор номеров на страну: все буквы её алфавита, все цифры в основной строке и в регионе
export const SETS = {
  RU: [...chunks('АВЕКМНОРСТУХ', 3).map((l, i) => `${l[0]}${['012', '345', '678', '901'][i]}${l[1]}${l[2]} ${['23', '456', '789', '10'][i]}`),
    'Х999ХХ 777', 'М111ММ 01'],
  UA: chunks('ABCEHIKMOPTX', 4).map((l, i) => `${l.slice(0, 2)} ${['0123', '4567', '8901'][i]} ${l.slice(2)}`),
  BY: chunks('ABEIKMHOPCTX', 2).map((l, i) => `${['0123', '4567', '8901', '2345', '6789', '1111'][i]} ${l}-${(i % 7) + 1}`).concat(['7777 MX-7']),
  KZ: chunks(LAT, 3).map((l, i) => `${['012', '345', '678', '901', '234', '567', '890', '111', '777'][i]} ${l} ${['01', '23', '45', '67', '89', '10', '17', '20', '08'][i]}`),
  GE: chunks(LAT, 4).map((l, i) => `${l.slice(0, 2)}-${['012', '345', '678', '901', '234', '567', '890'][i]}-${l.slice(2)}`),
};

function fields(doc) {
  const out = [...doc.querySelectorAll('rect')].filter((r) => /^url\(#plg\d*\)$/.test(r.getAttribute('fill') || ''))
    .map((r) => ({ x: +r.getAttribute('x'), y: +r.getAttribute('y'), w: +r.getAttribute('width'), h: +r.getAttribute('height'), name: 'поле' }));
  if (doc.querySelector('path[fill="#0f4aa8"]')) out.push({ x: 3.4, y: 3.4, w: 42.1, h: 105.2, name: 'полоса' });
  return out;
}

export function checkAll(sets = SETS) {
  const rows = [];
  for (const [country, displays] of Object.entries(sets)) {
    let n = 0, plate = Infinity, field = Infinity, worst = '';
    const chars = new Set(), bad = [];
    for (const display of displays) {
      const doc = new DOMParser().parseFromString(plateSVG({ country, display }, { emboss: false }), 'image/svg+xml');
      const fs = fields(doc);
      for (const g of doc.querySelectorAll('svg.pg')) {
        const x = +g.getAttribute('x'), y = +g.getAttribute('y'), w = +g.getAttribute('width'), h = +g.getAttribute('height');
        const ch = g.dataset.ch, cx = x + w / 2;
        const fld = fs.filter((q) => cx > q.x && cx < q.x + q.w).sort((a, b) => a.w - b.w)[0];
        const mp = Math.min(x, y, 520 - x - w, 112 - y - h);
        const mf = fld ? Math.min(x - fld.x, y - fld.y, fld.x + fld.w - x - w, fld.y + fld.h - y - h) : -Infinity;
        n++; chars.add(ch);
        if (Math.min(mp, mf) < Math.min(plate, field)) worst = `${ch} в «${display}»`;
        plate = Math.min(plate, mp); field = Math.min(field, mf);
        if (mp < MIN || mf < MIN) bad.push(`${ch} «${display}» (${mp.toFixed(1)} / ${mf.toFixed(1)})`);
      }
    }
    rows.push({ country, glyphs: n, chars: [...chars].sort().join(''), plate, field, worst, bad, ok: bad.length === 0 });
  }
  return rows;
}
