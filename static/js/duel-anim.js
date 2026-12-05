/* Анимация заезда (шаг 7Б.2): playRace(data) -> Promise, завершается после показа заезда
   (или по кнопке «Пропустить»). После этого вызывающий код сам показывает showDuelResult(data).

   data = ответ POST /api/duels/start: attacker/defender ({car, plate, ...}), opponent, result, timeline.
   Допущение: timeline.a_* = attacker (вы, слева), timeline.b_* = defender (соперник, справа).
   Реакция машины УЖЕ учтена внутри timeline (машина стоит на месте, пока не истекла её реакция),
   поэтому отдельную задержку на старт здесь не добавляем: она и так видна на сцене.

   Устройство: два прозрачных canvas (сцена снизу, табло сверху) и между ними две машины через renderCar
   (номер у renderCar — HTML, поэтому машины двигаем CSS-transform'ом, а не рисуем в canvas). */
import { api } from './api.js';
import { renderCar } from './car-view.js';
import { pick, K_TIME } from './duel-result.js';

/* ---------- Настройки ---------- */
const MAX_ON_SCREEN_S = 12;      // заезд на экране не дольше (ускоряем проигрывание)
const CD_STEP_S = 0.8;           // длительность одной цифры отсчёта
const CD_TOTAL_S = CD_STEP_S * 3;
const END_PAUSE_S = 1.0;         // пауза после финиша обеих машин
const SCALE0 = 0.35;             // масштаб машины на старте (на финише 1.0)
const SLOW_FRAME_S = 0.040;      // кадр дольше этого = «медленный»
const SLOW_FRAMES_LITE = 8;      // столько медленных кадров подряд -> упрощённый режим
const SNOW_N = 60;
const PRELOAD_TIMEOUT_MS = 4000;

const GOLD = '#e8c07a', GOLD2 = '#c9a45c', GOLD_DARK = '#6f5c35';
const BORDER = '#3a3626', TEXT = '#f2efe6', DIM = '#9a968a';
const FONT = "Manrope, sans-serif";
const BULB_COLORS = ['#e8c07a', '#fff1cf', '#c9a45c'];

const CSS = `
#da-root{position:fixed;inset:0;z-index:100;box-sizing:border-box;padding-top:var(--top,0px);padding-bottom:var(--bot,0px);
  background:#121212;overflow:hidden;touch-action:none;user-select:none;-webkit-user-select:none;opacity:0;transition:opacity .25s}
#da-root.on{opacity:1}
#da-root canvas{position:absolute;left:0;top:0;width:100%;height:100%;display:block;pointer-events:none}
#da-root .da-cars{position:absolute;inset:0;pointer-events:none}
#da-root .da-car{position:absolute;left:0;top:0;margin:0;transform-origin:50% 100%;will-change:transform;pointer-events:none}
#da-root .da-car img{display:block;width:100%;height:auto}
#da-skip{position:absolute;right:12px;top:calc(var(--top,0px) + 10px);z-index:3;padding:7px 12px;border-radius:12px;
  border:1px solid rgba(232,192,122,.35);background:rgba(18,18,18,.35);color:rgba(242,239,230,.6);font:700 12px ${FONT}}
`;

let cssDone = false;
let cfgDistance = null;            // дистанция из /api/duels/config (кэш на сессию)

const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);
const hapticImpact = (kind) => { try { window.Telegram?.WebApp?.HapticFeedback?.impactOccurred?.(kind); } catch (_) { /* не критично */ } };
const fmtSec = (v) => v.toFixed(2).replace('.', ',') + ' с';

function carSrc(car) {
  return car?.image_url || ('/static/cars/' + encodeURIComponent(car?.image ?? ''));
}

function preloadImage(src) {
  return new Promise((ok) => {
    const im = new Image();
    im.onload = () => (im.decode ? im.decode().then(ok, ok) : ok());
    im.onerror = ok;
    im.src = src;
  });
}

async function loadDistance() {
  if (cfgDistance) return cfgDistance;
  try {
    const c = await api('/api/duels/config');
    const v = pick(c, ['duel_distance_m', 'distance_m', 'DUEL_DISTANCE_M', 'distance']);
    if (v > 0) cfgDistance = Number(v);
  } catch (_) { /* возьмём из таймлайна */ }
  return cfgDistance;
}

// Скруглённый прямоугольник без ctx.roundRect (старые WebView)
function rr(c, x, y, w, h, r) {
  c.beginPath();
  c.moveTo(x + r, y);
  c.arcTo(x + w, y, x + w, y + h, r);
  c.arcTo(x + w, y + h, x, y + h, r);
  c.arcTo(x, y + h, x, y, r);
  c.arcTo(x, y, x + w, y, r);
  c.closePath();
}

function fit(c, text, maxW) {
  let t = String(text ?? '');
  if (c.measureText(t).width <= maxW) return t;
  while (t.length > 1 && c.measureText(t + '…').width > maxW) t = t.slice(0, -1);
  return t + '…';
}

export function playRace(data) {
  return new Promise((resolve) => {
    /* ---------- Данные ---------- */
    const tl = data?.timeline || data?.result?.timeline;
    const sides = [data?.attacker, data?.defender];
    if (!tl || !sides[0]?.car || !sides[1]?.car || !tl.a_dist || tl.a_dist.length < 2) { resolve(); return; }
    const res = data.result || {};
    const meWon = typeof res.won === 'boolean' ? res.won : (res.winner === 'a' || res.winner === 'attacker');
    const winIdx = meWon ? 0 : 1;

    const dt = tl.dt || 0.1;
    const dist = [tl.a_dist, tl.b_dist];
    const spd = [tl.a_speed, tl.b_speed];
    const n = dist[0].length;
    const results = [res.attacker, res.defender];

    let D = 0;                         // дистанция, м (уточняется из конфига)
    const tfin = [0, 0];               // время финиша (с гонки)
    const reaction = [0, 0];
    const names = ['Вы', String(data.opponent?.nickname || 'Соперник')];

    let done = false, raf = 0, root = null, ready = false;
    let sc, hc, sctx, hctx, bgc, bctx, carsEl, skipBtn;
    const carEl = [null, null], carH = [0, 0];

    const cleanup = () => {
      cancelAnimationFrame(raf);
      removeEventListener('resize', onResize);
      root?.remove();
      root = sc = hc = sctx = hctx = bgc = bctx = carsEl = null;
    };
    const finish = () => { if (done) return; done = true; cleanup(); resolve(); };

    /* ---------- Состояние кадра (всё выделено заранее) ---------- */
    let lite = !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
    let W = 0, H = 0, dpr = 1, topPad = 0, botPad = 0;
    let vx = 0, hz = 0, yRef = 0, tB = 1, R = 0, L = 0, cw = 0;
    let rate = 1;
    let clock = 0, last = 0, frames = 0, slow = 0;
    let goFired = false, flash = 0, doneAt = -1, scrollV = 0, scrollOff = 0;
    const fin = [false, false];
    const sp = [0, 0], pr = [0, 0], feet = [0, 0], cx = [0, 0];
    const hud = [
      { lastSp: -1, lastT: -1, spStr: '0', tStr: '', label: '', lineName: '', lineGo: '' },
      { lastSp: -1, lastT: -1, spStr: '0', tStr: '', label: '', lineName: '', lineGo: '' },
    ];
    const lastTf = ['', ''];
    let lastTop = -1;
    let bigFont = '', goFont = '', hudFont = [];

    // снег и гирлянда
    const sx = new Float32Array(SNOW_N), sy = new Float32Array(SNOW_N), sv = new Float32Array(SNOW_N),
      ss = new Float32Array(SNOW_N), sph = new Float32Array(SNOW_N);
    const BN = 28;
    const bx = new Float32Array(BN), by = new Float32Array(BN), bph = new Float32Array(BN);
    const bcol = new Uint8Array(BN);
    let snowW = 0;

    /* ---------- Раскладка ---------- */
    function layout() {
      W = root.clientWidth; H = root.clientHeight;
      const cs = getComputedStyle(root);
      topPad = parseFloat(cs.paddingTop) || 0; botPad = parseFloat(cs.paddingBottom) || 0;
      dpr = lite ? 1 : Math.min(2, window.devicePixelRatio || 1);
      for (const c of [sc, hc, bgc]) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
      sctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      hctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      bctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      vx = W / 2;
      hz = H * 0.30;
      yRef = H - botPad - H * 0.14;       // где машины стоят на финише
      R = 0.52 * W;                       // полудлина дороги на уровне финиша
      L = R / 2;                          // смещение центра полосы
      cw = 0.44 * W;                      // ширина машины на финише
      tB = (H - hz) / (yRef - hz);        // «глубина» нижнего края экрана

      carsEl.style.cssText = '';
      for (let i = 0; i < 2; i++) {
        carEl[i].style.width = cw + 'px';
        carH[i] = carEl[i].offsetHeight || cw * 0.5;
      }
      lastTop = -1; lastTf[0] = lastTf[1] = '';
      carEl[0]._tx = carEl[1]._tx = NaN;

      bigFont = `800 ${Math.round(W * 0.36)}px ${FONT}`;
      goFont = `800 ${Math.round(W * 0.2)}px ${FONT}`;

      // подписи табло подгоняем по ширине панели (один раз, не в кадре)
      const pw = W / 2 - 18;
      hctx.font = `700 11px ${FONT}`;
      for (let i = 0; i < 2; i++) {
        hud[i].label = fit(hctx, sides[i].car.title, pw - 24 - 54);
        const r = reaction[i];
        const rs = `реакция ${r.toFixed(3).replace('.', ',')} с`;
        const nm = fit(hctx, names[i], pw - 12 - hctx.measureText(' · ' + rs).width);
        hud[i].lineName = nm;
        hud[i].lineGo = `${nm} · ${rs}`;
      }

      // гирлянда
      for (let i = 0; i < BN; i++) {
        const side = i < BN / 2 ? 0 : 1, k = i % (BN / 2);
        const y0 = topPad + 70, y1 = H * 0.66;
        by[i] = y0 + (y1 - y0) * (k / (BN / 2 - 1));
        bx[i] = (side ? W - 9 : 9) + Math.sin(k * 1.3) * 7 * (side ? -1 : 1);
        bph[i] = (i * 2.399) % 6.283;
        bcol[i] = i % 3;
      }
      // снег (пересоздаём только при смене ширины)
      if (snowW !== W) {
        snowW = W;
        for (let i = 0; i < SNOW_N; i++) {
          sx[i] = Math.random() * W; sy[i] = Math.random() * H;
          sv[i] = 22 + Math.random() * 38; ss[i] = 1.2 + Math.random() * 1.6; sph[i] = Math.random() * 6.283;
        }
      }
      drawBackground();
    }

    // Статичный фон: небо, ёлки, земля, дорога, провода гирлянды
    function drawBackground() {
      const c = bctx;
      c.clearRect(0, 0, W, H);
      let g = c.createLinearGradient(0, 0, 0, hz);
      g.addColorStop(0, '#0a0b0a'); g.addColorStop(0.6, '#15170f'); g.addColorStop(1, '#2e2815');
      c.fillStyle = g; c.fillRect(0, 0, W, hz + 1);
      g = c.createRadialGradient(vx, hz, 0, vx, hz, W * 0.9);
      g.addColorStop(0, 'rgba(232,192,122,.32)'); g.addColorStop(1, 'rgba(232,192,122,0)');
      c.fillStyle = g; c.fillRect(0, 0, W, hz + 1);
      // ёлки на горизонте
      c.fillStyle = '#0c0f0c';
      c.beginPath();
      for (let x = -10; x < W + 10; x += 22) {
        const h = 10 + (Math.abs(Math.sin(x * 12.9898) * 43758.5453) % 1) * 24;
        c.moveTo(x, hz + 1); c.lineTo(x + 11, hz - h); c.lineTo(x + 22, hz + 1);
      }
      c.fill();
      // земля (снежные обочины)
      g = c.createLinearGradient(0, hz, 0, H);
      g.addColorStop(0, '#1d221d'); g.addColorStop(1, '#101310');
      c.fillStyle = g; c.fillRect(0, hz, W, H - hz);
      // дорога
      g = c.createLinearGradient(0, hz, 0, H);
      g.addColorStop(0, '#1a1c18'); g.addColorStop(1, '#2c2e28');
      c.fillStyle = g;
      c.beginPath(); c.moveTo(vx, hz); c.lineTo(vx + R * tB, H); c.lineTo(vx - R * tB, H); c.closePath(); c.fill();
      // кромки
      c.strokeStyle = GOLD_DARK; c.lineWidth = 2.5; c.globalAlpha = 0.9;
      c.beginPath(); c.moveTo(vx, hz); c.lineTo(vx + R * tB, H); c.moveTo(vx, hz); c.lineTo(vx - R * tB, H); c.stroke();
      c.globalAlpha = 1;
      // дымка у горизонта
      g = c.createLinearGradient(0, hz - 6, 0, hz + 50);
      g.addColorStop(0, 'rgba(232,192,122,.22)'); g.addColorStop(1, 'rgba(232,192,122,0)');
      c.fillStyle = g; c.fillRect(0, hz - 6, W, 56);
      // провода гирлянды по краям
      c.strokeStyle = '#2b2819'; c.lineWidth = 1.5;
      for (let side = 0; side < 2; side++) {
        const o = side * (BN / 2);
        c.beginPath(); c.moveTo(bx[o], by[o]);
        for (let k = 1; k < BN / 2; k++) c.lineTo(bx[o + k], by[o + k]);
        c.stroke();
      }
    }

    /* ---------- Кадр ---------- */
    function frame(ts) {
      if (done) return;
      raf = requestAnimationFrame(frame);
      if (!last) last = ts;
      const raw = (ts - last) / 1000; last = ts;
      const d = raw > 0.1 ? 0.1 : raw;
      clock += d;
      if (!lite && ++frames > 12) {          // первые кадры не считаем: идёт раскладка
        slow = raw > SLOW_FRAME_S ? slow + 1 : 0;
        if (slow >= SLOW_FRAMES_LITE) { lite = true; layout(); }
      }

      /* время гонки */
      const racing = clock >= CD_TOTAL_S;
      if (racing && !goFired) { goFired = true; hapticImpact('heavy'); }
      let tr = racing ? (clock - CD_TOTAL_S) * rate : 0;

      /* позиции */
      let lead = 0, vLead = 0;
      for (let i = 0; i < 2; i++) {
        if (racing && !fin[i] && tr >= tfin[i]) {
          fin[i] = true;
          if (!fin[1 - i]) { flash = 1; }
          if (fin[0] && fin[1] && doneAt < 0) doneAt = clock;
        }
        const f = tr / dt, k = f | 0, a = dist[i], b = spd[i];
        let dd, vv;
        if (k >= n - 1) { dd = a[n - 1]; vv = b[n - 1]; }
        else { const fr = f - k; dd = a[k] + (a[k + 1] - a[k]) * fr; vv = b[k] + (b[k + 1] - b[k]) * fr; }
        pr[i] = fin[i] ? 1 : clamp01(dd / D);
        sp[i] = vv;
        if (pr[i] > lead) lead = pr[i];
        if (vv > vLead) vLead = vv;
      }
      if (fin[0] && fin[1] && doneAt >= 0 && clock - doneAt >= END_PAUSE_S) { finish(); return; }
      if (flash > 0) flash -= d * 2.2;

      // скорость бегущей разметки: пропорциональна скорости быстрейшей машины, со сглаживанием
      scrollV += (vLead / 250 * 7 - scrollV) * Math.min(1, d * 5);
      scrollOff += scrollV * d;

      for (let i = 0; i < 2; i++) {
        const s = SCALE0 + (1 - SCALE0) * pr[i];
        feet[i] = hz + (yRef - hz) * s;
        cx[i] = vx + (i ? L : -L) * s;
      }

      /* ---- сцена ---- */
      const c = sctx;
      c.globalAlpha = 1;
      c.drawImage(bgc, 0, 0, W, H);

      if (!lite) {
        // бегущая разметка (в перспективе: глубина z, t = 1/z)
        c.fillStyle = GOLD;
        const span = 16, yr = yRef - hz;
        for (let k = 0; k < 16; k++) {
          const z0 = (((k - scrollOff) % span) + span) % span + 0.5, z1 = z0 + 0.42;
          const t0 = 1 / z0, t1 = 1 / z1;
          const y0 = hz + yr * t0, y1 = hz + yr * t1, w0 = 0.011 * W * t0, w1 = 0.011 * W * t1;
          c.globalAlpha = Math.min(1, t1 * 3) * 0.85;
          c.beginPath(); c.moveTo(vx - w0, y0); c.lineTo(vx + w0, y0); c.lineTo(vx + w1, y1); c.lineTo(vx - w1, y1); c.closePath(); c.fill();
        }
        c.globalAlpha = 1;
        // гирлянда
        for (let i = 0; i < BN; i++) {
          const al = 0.55 + 0.45 * Math.sin(clock * 3 + bph[i]);
          c.fillStyle = BULB_COLORS[bcol[i]];
          c.globalAlpha = al * 0.28; c.beginPath(); c.arc(bx[i], by[i], 7, 0, 6.283); c.fill();
          c.globalAlpha = al; c.beginPath(); c.arc(bx[i], by[i], 2.6, 0, 6.283); c.fill();
        }
        // снег
        c.fillStyle = '#fff'; c.globalAlpha = 0.7;
        for (let i = 0; i < SNOW_N; i++) {
          let y = sy[i] + sv[i] * d;
          if (y > H) { y = -4; sx[i] = Math.random() * W; }
          sy[i] = y;
          const x = sx[i] + Math.sin(y * 0.02 + sph[i]) * 10 * d * 6;
          sx[i] = x < -4 ? W : x > W + 4 ? -4 : x;
          c.fillRect(sx[i], y, ss[i], ss[i]);
        }
        c.globalAlpha = 1;
      }

      // финишная линия: проявляется по мере приближения лидера, вспыхивает при пересечении
      const fa = clamp01((lead - 0.5) / 0.3);
      if (fa > 0) {
        const tn = 1.09, tf = 0.93, tm = 1.0, yr = yRef - hz;
        const yN = hz + yr * tn, yM = hz + yr * tm, yF = hz + yr * tf;
        const fl = flash > 0 ? flash : 0;
        for (let pass = 0; pass < 2; pass++) {
          c.fillStyle = pass ? '#f2efe6' : '#0d0d0d';
          c.globalAlpha = Math.min(1, fa * (1 + fl));
          c.beginPath();
          for (let r = 0; r < 2; r++) {
            const ta = r ? tm : tn, tb = r ? tf : tm, ya = r ? yM : yN, yb = r ? yF : yM;
            for (let col = 0; col < 16; col++) {
              if (((r + col) & 1) !== pass) continue;
              const xa0 = vx + (-R + 2 * R * col / 16) * ta, xa1 = vx + (-R + 2 * R * (col + 1) / 16) * ta;
              const xb0 = vx + (-R + 2 * R * col / 16) * tb, xb1 = vx + (-R + 2 * R * (col + 1) / 16) * tb;
              c.moveTo(xa0, ya); c.lineTo(xa1, ya); c.lineTo(xb1, yb); c.lineTo(xb0, yb); c.closePath();
            }
          }
          c.fill();
        }
        if (fl > 0) {
          c.globalAlpha = fl; c.strokeStyle = GOLD; c.lineWidth = 3;
          c.beginPath(); c.moveTo(vx - R * tn, yN); c.lineTo(vx + R * tn, yN); c.stroke();
        }
        c.globalAlpha = 1;
      }

      // тени и положение машин
      c.fillStyle = '#000'; c.globalAlpha = 0.45;
      for (let i = 0; i < 2; i++) {
        const s = SCALE0 + (1 - SCALE0) * pr[i], rx = cw * s * 0.46;
        c.beginPath(); c.ellipse(cx[i], feet[i], rx, rx * 0.16, 0, 0, 6.283); c.fill();
      }
      c.globalAlpha = 1;
      for (let i = 0; i < 2; i++) {
        const s = SCALE0 + (1 - SCALE0) * pr[i];
        const el = carEl[i], tx = cx[i] - cw / 2, ty = feet[i] - carH[i];
        const key = tx * 1000 + ty * 7 + s * 100000;   // перерисовываем стиль, только если что-то сдвинулось
        if (Math.abs(key - el._tx) > 0.5 || el._tx !== el._tx) {
          el._tx = key;
          el.style.transform = `translate3d(${tx.toFixed(1)}px,${ty.toFixed(1)}px,0) scale(${s.toFixed(4)})`;
        }
      }
      const top = feet[1] > feet[0] ? 1 : 0;           // ближняя машина рисуется поверх
      if (top !== lastTop) { lastTop = top; carEl[top].style.zIndex = 2; carEl[1 - top].style.zIndex = 1; }

      /* ---- табло ---- */
      const h = hctx;
      h.clearRect(0, 0, W, H);
      if (flash > 0) { h.globalAlpha = Math.min(1, flash) * 0.5; h.fillStyle = '#fff1cf'; h.fillRect(0, 0, W, H); h.globalAlpha = 1; }

      const pw = W / 2 - 18, ph = 66, py = topPad + 48;
      for (let i = 0; i < 2; i++) {
        const px = i ? W / 2 + 6 : 12, q = hud[i];
        const isWin = fin[i] && i === winIdx;
        h.fillStyle = 'rgba(22,25,22,.78)';
        rr(h, px, py, pw, ph, 16); h.fill();
        h.strokeStyle = isWin ? GOLD : BORDER; h.lineWidth = isWin ? 2 : 1; h.stroke();

        const sInt = Math.round(sp[i]);
        if (sInt !== q.lastSp) { q.lastSp = sInt; q.spStr = String(sInt); }
        const tNow = fin[i] ? tfin[i] : tr, tc = Math.round(tNow * 100);
        if (tc !== q.lastT) { q.lastT = tc; q.tStr = fmtSec(tNow); }

        h.textBaseline = 'alphabetic';
        h.font = `700 11px ${FONT}`; h.fillStyle = DIM; h.textAlign = 'left';
        h.fillText(q.label, px + 12, py + 18);
        h.font = `800 12px ${FONT}`; h.fillStyle = fin[i] ? GOLD : TEXT; h.textAlign = 'right';
        h.fillText(q.tStr, px + pw - 12, py + 18);
        h.font = `800 30px ${FONT}`; h.fillStyle = isWin ? GOLD : TEXT;
        h.fillText(q.spStr, px + pw * 0.64, py + 54);
        h.font = `700 11px ${FONT}`; h.fillStyle = DIM; h.textAlign = 'left';
        h.fillText('км/ч', px + pw * 0.64 + 4, py + 54);

        // имя и реакция под панелью (лучшая реакция подсвечена)
        h.font = `600 11px ${FONT}`;
        h.fillStyle = racing && reaction[i] <= reaction[1 - i] ? GOLD2 : DIM;
        h.fillText(racing ? q.lineGo : q.lineName, px + 2, py + ph + 15);

        // полоска прогресса
        const bw = pw, by0 = H - botPad - 16;
        h.fillStyle = 'rgba(22,25,22,.78)'; rr(h, px, by0, bw, 6, 3); h.fill();
        h.strokeStyle = BORDER; h.lineWidth = 1; h.stroke();
        if (pr[i] > 0.004) { h.fillStyle = fin[i] ? GOLD : GOLD2; rr(h, px, by0, Math.max(6, bw * pr[i]), 6, 3); h.fill(); }
      }

      // победитель: золотая рамка и «ФИНИШ»
      if (fin[winIdx]) {
        const el = winIdx, fx = cx[el] - cw / 2 - 8, fy = feet[el] - carH[el] - 8, fw = cw + 16, fh = carH[el] + 16;
        const pulse = 0.75 + 0.25 * Math.sin(clock * 6);
        h.strokeStyle = GOLD; h.globalAlpha = 0.25 * pulse; h.lineWidth = 8; rr(h, fx, fy, fw, fh, 20); h.stroke();
        h.globalAlpha = pulse; h.lineWidth = 3; rr(h, fx, fy, fw, fh, 20); h.stroke();
        h.globalAlpha = 1;
        h.font = `800 24px ${FONT}`; h.textAlign = 'center'; h.fillStyle = GOLD;
        h.fillText('ФИНИШ', cx[el], fy - 8);
      }

      // обратный отсчёт
      if (clock < CD_TOTAL_S + CD_STEP_S) {
        const isGo = clock >= CD_TOTAL_S;
        const local = isGo ? (clock - CD_TOTAL_S) / CD_STEP_S : (clock % CD_STEP_S) / CD_STEP_S;
        const sc2 = lite ? 1 : 1.35 - 0.35 * (1 - (1 - local) * (1 - local));
        h.save();
        h.translate(vx, H * 0.46); h.scale(sc2, sc2);
        h.globalAlpha = 1 - local * local * local;
        h.font = isGo ? goFont : bigFont; h.textAlign = 'center'; h.textBaseline = 'middle';
        const txt = isGo ? 'Старт!' : String(3 - ((clock / CD_STEP_S) | 0));
        h.lineWidth = 8; h.strokeStyle = 'rgba(0,0,0,.6)'; h.strokeText(txt, 0, 0);
        h.fillStyle = GOLD; h.fillText(txt, 0, 0);
        h.restore();
      }
    }

    function onResize() { if (root && ready) layout(); }

    /* ---------- Запуск ---------- */
    (async () => {
      try {
        if (!cssDone) { const st = document.createElement('style'); st.textContent = CSS; document.head.append(st); cssDone = true; }
        root = document.createElement('div');
        root.id = 'da-root';
        root.innerHTML = '<canvas></canvas><div class="da-cars"></div><canvas></canvas><button id="da-skip" type="button">Пропустить ›</button>';
        [sc, carsEl, hc, skipBtn] = [root.children[0], root.children[1], root.children[2], root.children[3]];
        bgc = document.createElement('canvas');
        sctx = sc.getContext('2d'); hctx = hc.getContext('2d'); bctx = bgc.getContext('2d');
        skipBtn.onclick = finish;
        document.body.append(root);

        // предзагрузка картинок и дистанции
        const pre = Promise.all([preloadImage(carSrc(sides[0].car)), preloadImage(carSrc(sides[1].car)), loadDistance()]);
        await Promise.race([pre, new Promise((r) => setTimeout(r, PRELOAD_TIMEOUT_MS))]);
        if (done) return;

        for (let i = 0; i < 2; i++) {
          const el = renderCar(sides[i].car, sides[i].plate, { cls: 'da-car' });
          el.classList.add('da-car');
          carEl[i] = el;
          carsEl.append(el);
        }

        // дистанция и времена финиша
        D = cfgDistance || Math.max(dist[0][n - 1], dist[1][n - 1]);
        for (let i = 0; i < 2; i++) {
          const r = results[i];
          const re = pick(r, ['reaction', 'reaction_s']);
          reaction[i] = re != null ? Number(re) : 0;
          let t = pick(r, ['total']);
          if (t == null) { const tm = pick(r, K_TIME); t = tm != null ? Number(tm) + reaction[i] : null; }
          if (t == null || !(t > 0)) {                       // запасной вариант: по таймлайну
            let k = 0; while (k < n - 1 && dist[i][k] < D - 0.01) k++;
            t = k * dt;
          }
          tfin[i] = Number(t);
        }
        rate = Math.max(1, Math.max(tfin[0], tfin[1]) / MAX_ON_SCREEN_S);

        layout();
        addEventListener('resize', onResize);
        ready = true;
        // картинки могли дорисоваться уже после первой раскладки — перемерим высоту
        for (let i = 0; i < 2; i++) carEl[i].querySelector('img')?.addEventListener('load', () => { if (root) { carH[i] = carEl[i].offsetHeight || carH[i]; carEl[i]._tx = NaN; } });
        requestAnimationFrame(() => { root?.classList.add('on'); });
        raf = requestAnimationFrame(frame);
      } catch (e) {
        console.error('playRace:', e);
        finish();
      }
    })();
  });
}
