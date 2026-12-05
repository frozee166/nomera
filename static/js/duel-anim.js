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

// Анимация отключена: сразу показываем результат
export function playRace(data) {
  return Promise.resolve();
}
