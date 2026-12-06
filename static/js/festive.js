// festive.js — праздничные SVG-украшения: гирлянда-огоньки, еловая гирлянда с шарами, снежная шапка для номера.
// Все функции возвращают строку SVG (без внешних данных, безопасно вставлять через innerHTML).
// Детерминированно: генератор случайных чисел с фиксированным зерном, вид не меняется между открытиями.

function rng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const f = (n) => Math.round(n * 10) / 10;

// Лампочка: мягкое свечение (радиальный градиент), цоколь и колба. cls задаёт фазу мерцания (b0..b5).
function bulb(x, y, r, cls, color) {
  const c = color || '#fff1c2';
  return (
    `<g class="fx-bulb ${cls}">` +
    `<circle cx="${f(x)}" cy="${f(y)}" r="${f(r * 4.2)}" fill="url(#fxGlow)"/>` +
    `<rect x="${f(x - r * 0.55)}" y="${f(y - r * 1.55)}" width="${f(r * 1.1)}" height="${f(r * 0.9)}" rx="0.6" fill="#5a4a2a"/>` +
    `<ellipse cx="${f(x)}" cy="${f(y)}" rx="${f(r * 0.9)}" ry="${f(r * 1.15)}" fill="${c}"/>` +
    `<ellipse cx="${f(x - r * 0.28)}" cy="${f(y - r * 0.35)}" rx="${f(r * 0.3)}" ry="${f(r * 0.4)}" fill="#fff" opacity=".9"/>` +
    `</g>`
  );
}

const GLOW_DEFS =
  `<defs><radialGradient id="fxGlow"><stop offset="0" stop-color="#fff0b8" stop-opacity="1"/>` +
  `<stop offset=".35" stop-color="#ffd27a" stop-opacity=".35"/><stop offset="1" stop-color="#ffd27a" stop-opacity="0"/></radialGradient></defs>`;

/** Гирлянда-огоньки для шапки: провисающий провод и тёплые лампочки с мерцанием. */
export function lightsGarlandSVG() {
  const W = 480, H = 40, seg = 60, sag = 11, y0 = 9;
  const r = rng(7);
  let wire = `M0 ${y0 - 2}`;
  let bulbs = '';
  let i = 0;
  for (let x = 0; x < W + seg; x += seg) {
    const x1 = x + seg, mid = x + seg / 2;
    wire += ` Q ${mid} ${y0 + sag * 2} ${x1} ${y0 - 2}`;
    // две лампочки на сегмент: на «провисе» и ближе к концу
    const pts = [0.5, 0.18, 0.82];
    for (const t of pts) {
      const bx = (1 - t) * (1 - t) * x + 2 * (1 - t) * t * mid + t * t * x1;
      const by = (1 - t) * (1 - t) * (y0 - 2) + 2 * (1 - t) * t * (y0 + sag * 2) + t * t * (y0 - 2);
      if (t !== 0.5 && r() > 0.45) continue;
      const col = r() > 0.78 ? '#ffc766' : '#fff1c2';
      bulbs += bulb(bx, by + 3, 3.1, 'b' + (i++ % 6), col);
    }
  }
  return (
    `<svg class="fx-lights" viewBox="0 0 ${W} ${H}" width="100%" preserveAspectRatio="xMidYMin slice" aria-hidden="true">` +
    GLOW_DEFS +
    `<path d="${wire}" fill="none" stroke="#8a7440" stroke-opacity=".75" stroke-width="1.1" stroke-linecap="round"/>` +
    bulbs +
    `</svg>`
  );
}

/** Еловая гирлянда для верхней кромки карточки: хвоя, золотой провод с огоньками, шары и снежинка. */
export function firGarlandSVG() {
  const W = 360, H = 78;
  const r = rng(2026);
  const greens = ['#0f2c1a', '#143a22', '#1b4a2b', '#245c35', '#2f7040', '#3f8a4f', '#5ea365'];
  let back = '', front = '';
  // «лапы»: хвоинки растут от линии ветки вниз веером
  for (let k = 0; k < 760; k++) {
    const x = r() * (W + 20) - 10;
    const base = 2 + r() * 14 + Math.sin(x / 22) * 3;       // линия ветки с лёгкой волной
    const ang = (r() - 0.5) * 1.15;                           // отклонение от вертикали
    const len = 18 + r() * 28 - Math.abs(ang) * 6;
    const x2 = x + Math.sin(ang) * len, y2 = base + Math.cos(ang) * len * (0.75 + r() * 0.35);
    const col = greens[Math.min(greens.length - 1, Math.floor(r() * r() * greens.length + (k > 420 ? 2 : 0)))];
    const sw = 0.9 + r() * 0.9;
    const line = `<path d="M${f(x)} ${f(base)} Q ${f(x + Math.sin(ang) * len * 0.5 + (r() - 0.5) * 3)} ${f(base + len * 0.5)} ${f(x2)} ${f(y2)}" stroke="${col}" stroke-width="${f(sw)}" fill="none" stroke-linecap="round"/>`;
    (k < 300 ? back : front).concat('');
    if (k < 420) back += line; else front += line;
  }
  // золотой провод
  const wirePts = [];
  let wire = 'M-4 34';
  for (let x = 0; x <= W + 40; x += 60) wire += ` Q ${x + 30} 54 ${x + 60} 34`;
  // огоньки на проводе
  let lights = '';
  const lightX = [24, 62, 101, 139, 176, 214, 251, 292, 331];
  lightX.forEach((x, idx) => {
    const seg = Math.floor(x / 60), t = (x - seg * 60) / 60;
    const x0 = seg * 60, x1 = x0 + 60, mid = x0 + 30;
    const y = (1 - t) * (1 - t) * 34 + 2 * (1 - t) * t * 54 + t * t * 34;
    lights += bulb(x, y + 2, 2.9, 'b' + (idx % 6), idx % 4 === 2 ? '#ffc766' : '#fff1c2');
  });
  // шары на «крючках»
  const ball = (x, y, rad, kind, id) => {
    const g1 = kind === 'red' ? ['#ff6a6a', '#d02a35', '#7a0f1a'] : ['#fff0a8', '#e6b84a', '#9a6a1b'];
    return (
      `<g class="fx-orn">` +
      `<line x1="${x}" y1="${y - rad - 5}" x2="${x}" y2="${y - rad}" stroke="#b99a4a" stroke-width=".9"/>` +
      `<rect x="${x - 2.4}" y="${y - rad - 3.4}" width="4.8" height="3.4" rx=".8" fill="#d8b45a"/>` +
      `<circle cx="${x}" cy="${y}" r="${rad}" fill="url(#${id})"/>` +
      `<ellipse cx="${f(x - rad * 0.35)}" cy="${f(y - rad * 0.4)}" rx="${f(rad * 0.28)}" ry="${f(rad * 0.18)}" fill="#fff" opacity=".75" transform="rotate(-30 ${f(x - rad * 0.35)} ${f(y - rad * 0.4)})"/>` +
      `</g>`
    );
  };
  const defs =
    `<defs>` +
    `<radialGradient id="fxRed" cx=".35" cy=".3" r=".85"><stop offset="0" stop-color="#ff7a78"/><stop offset=".45" stop-color="#d12c37"/><stop offset="1" stop-color="#6e0c18"/></radialGradient>` +
    `<radialGradient id="fxGold" cx=".35" cy=".3" r=".85"><stop offset="0" stop-color="#fff2b0"/><stop offset=".45" stop-color="#e3b447"/><stop offset="1" stop-color="#8a5c14"/></radialGradient>` +
    `<radialGradient id="fxGlow"><stop offset="0" stop-color="#ffe9a6" stop-opacity=".9"/><stop offset=".35" stop-color="#ffd27a" stop-opacity=".4"/><stop offset="1" stop-color="#ffd27a" stop-opacity="0"/></radialGradient>` +
    `</defs>`;
  const flake = (x, y, s) => {
    let a = '';
    for (let i = 0; i < 6; i++) {
      const ang = (Math.PI / 3) * i;
      const dx = Math.cos(ang) * s, dy = Math.sin(ang) * s;
      a += `<line x1="${x}" y1="${y}" x2="${f(x + dx)}" y2="${f(y + dy)}"/>`;
      const bx = x + dx * 0.6, by = y + dy * 0.6;
      const px = -Math.sin(ang) * s * 0.2, py = Math.cos(ang) * s * 0.2;
      a += `<line x1="${f(bx - px)}" y1="${f(by - py)}" x2="${f(bx + px)}" y2="${f(by + py)}"/>`;
    }
    return `<g class="fx-orn" stroke="#e23a45" stroke-width="1.7" stroke-linecap="round"><line x1="${x}" y1="${y - s - 6}" x2="${x}" y2="${y - s}" stroke="#b99a4a" stroke-width=".9"/>${a}<circle cx="${x}" cy="${y}" r="2.2" fill="#ff8a86" stroke="none"/></g>`;
  };
  const orn =
    ball(32, 62, 9.5, 'red', 'fxRed') + ball(78, 66, 9.5, 'gold', 'fxGold') + ball(124, 60, 8.5, 'red', 'fxRed') +
    flake(168, 64, 11) + ball(214, 63, 9.5, 'gold', 'fxGold') + ball(262, 64, 10, 'red', 'fxRed') +
    ball(306, 62, 9.5, 'gold', 'fxGold') + ball(344, 63, 9, 'red', 'fxRed');
  return (
    `<svg class="fx-fir" viewBox="0 0 ${W} ${H}" width="100%" preserveAspectRatio="xMidYMin slice" aria-hidden="true">` +
    defs +
    `<rect x="0" y="0" width="${W}" height="14" fill="#10301c"/>` +
    back +
    `<path d="${wire}" fill="none" stroke="#c9a85a" stroke-opacity=".85" stroke-width="1" stroke-linecap="round"/>` +
    front +
    lights +
    orn +
    `</svg>`
  );
}

/** Снежная шапка по верхней кромке номера: вставляй первым дочерним элементом контейнера номера (position:relative). */
export function snowCapSVG() {
  const W = 300, H = 12;
  const r = rng(11);
  let d = `M0 ${H} L0 6`;
  let x = 0;
  while (x < W) {
    const w = 30 + r() * 38, h = 2.5 + r() * 3.5;
    let x1 = Math.min(W, x + w); if (W - x1 < 24) x1 = W;
    d += ` C ${f(x + w * 0.2)} ${f(6 - h)} ${f(x + w * 0.8)} ${f(6 - h)} ${f(x1)} 6`;
    x = x1;
  }
  d += ` L${W} ${H} Z`;
  // небольшие снежные комья, свисающие на номер
  let lumps = '';
  for (let i = 0; i < 5; i++) {
    const cx = 18 + r() * (W - 36), rad = 2.2 + r() * 2.8;
    lumps += `<ellipse cx="${f(cx)}" cy="${f(H - 2.5 + r() * 1.5)}" rx="${f(rad * 1.7)}" ry="${f(rad)}" fill="#e8f0fa"/>`;
  }
  return (
    `<svg class="fx-snowcap" viewBox="0 0 ${W} ${H}" width="100%" height="${H}" preserveAspectRatio="none" aria-hidden="true">` +
    `<defs><linearGradient id="fxSnow" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#cfddef"/></linearGradient></defs>` +
    `<path d="${d}" fill="url(#fxSnow)"/>` + lumps +
    `</svg>`
  );
}
