/* Живые события сервера (/ws, шаг 18В, фаза 3). Клиент слушает только два события:
   balance     — новый баланс лавров (шапка и рынок);
   market_sold — продан мой лот (номер или машина): диалог поверх открытых окон, иначе тост.
   Одно соединение на приложение. При разрыве — повтор с растущей паузой (2 с → 60 с), без спама,
   если сервер недоступен. Пока вкладка скрыта, повторы не идут; при возврате — сразу одна попытка.
   Если /ws не работает, приложение работает как раньше: всё остальное идёт через HTTP API.
   window.__nomeraWs — только на локальном адресе (стенд): состояние и emit(msg) для проверки. */
import { tg, toast, haptic } from './api.js';
import { applySpin } from './profile.js';
import { emitChanged, fmtNum, LAU_TEXT, syncBal } from './market.js';
import { carsChanged } from './car-item.js';
import { infoDialog } from './likes.js';
import { sfx } from './sound.js';

const PING_MS = 25000;            // сервер закрывает соединение после 60 с тишины
const RETRY_MIN = 2000, RETRY_MAX = 60000;
const W = { ws: null, state: 'idle', retry: RETRY_MIN, timer: 0, ping: 0, started: false, log: [] };

export function startRealtime() {
  if (W.started || !tg?.initData || !('WebSocket' in window)) return;
  W.started = true;
  connect();
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible' || W.ws) return;
    clearTimeout(W.timer); connect();   // вернулись в приложение: одна попытка сразу, пауза дальше растёт как была
  });
}

function connect() {
  W.timer = 0;
  if (W.ws || document.visibilityState === 'hidden') return;
  let ws;
  try {
    ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  } catch { schedule(); return; }
  W.ws = ws; W.state = 'connecting';
  ws.onopen = () => {
    try { ws.send(JSON.stringify({ type: 'auth', init_data: tg.initData })); } catch { /* закроется само */ }
  };
  ws.onmessage = (e) => {
    let msg; try { msg = JSON.parse(e.data); } catch { return; }
    if (msg?.type === 'hello') {
      W.state = 'open'; W.retry = RETRY_MIN;
      clearInterval(W.ping);
      W.ping = setInterval(() => { try { ws.send('{"type":"ping"}'); } catch { /* разрыв обработает onclose */ } }, PING_MS);
      return;
    }
    handle(msg);
  };
  ws.onerror = () => { /* причину покажет onclose */ };
  ws.onclose = () => {
    clearInterval(W.ping);
    if (W.ws === ws) W.ws = null;
    W.state = 'closed';
    schedule();
  };
}

function schedule() {
  if (W.timer || document.visibilityState === 'hidden') return;   // скрытая вкладка: подключимся при возврате
  const wait = W.retry + Math.floor(Math.random() * 500);
  W.retry = Math.min(RETRY_MAX, W.retry * 2);
  W.timer = setTimeout(connect, wait);
}

/* ---------- События ---------- */
function handle(msg) {
  if (W.log.length >= 50) W.log.shift();
  W.log.push({ at: Date.now(), msg });
  if (msg.type === 'balance' && Number.isFinite(Number(msg.laurels))) {
    applySpin({ laurels: Number(msg.laurels) }); syncBal();
  } else if (msg.type === 'market_sold') {
    sold(msg);
  }
}

function sold(msg) {
  const price = `${fmtNum(msg.price ?? 0)} ${LAU_TEXT}`;   // простой текст: диалог или тост
  const isCar = msg.kind === 'car';
  const text = isCar
    ? `💰 Ваша машина ${msg.car?.title ?? ''} продана за ${price}`.replace('  ', ' ')
    : `💰 Ваш номер ${msg.plate?.display ?? ''} продан за ${price}`.replace('  ', ' ');
  sfx.play('coins'); haptic.ok();
  if (document.querySelector('.modal.show')) infoDialog(text);   // тост оказался бы под затемнением окна
  else toast(text);
  if (isCar) carsChanged(); else emitChanged();
}

/* Только для локального стенда: проверка уведомлений без настоящего сервера событий. */
if (['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) {
  window.__nomeraWs = {
    get state() { return W.state; },
    get retryMs() { return W.retry; },
    get log() { return W.log.slice(); },
    emit: (msg) => handle(msg),
  };
}
