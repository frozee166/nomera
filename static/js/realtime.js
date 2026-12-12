/* Живые события сервера (/ws, шаг 18В, фаза 3). Клиент слушает события:
   balance     — новый баланс лавров (шапка и рынок);
   market_sold — продан мой лот (номер или машина): диалог поверх открытых окон, иначе тост;
   dm_message, dm_read и dm_unread_* в hello — личные сообщения (шаг 21), их разбирает dm.js;
   chat_batch, chat_settings — общий чат (шаг 23), их разбирает chat.js. Темы подписки ({"type":"sub"}) задаёт
   setWsTopics: чат подписывается на chat:global, пока его экран открыт; после каждого hello подписка повторяется.
   Одно соединение на приложение. При разрыве — повтор с растущей паузой (2 с → 60 с), без спама,
   если сервер недоступен. Пока вкладка скрыта, повторы не идут; при возврате — сразу одна попытка.
   Если /ws не работает, приложение работает как раньше: всё остальное идёт через HTTP API.
   window.__nomeraWs — только на локальном адресе (стенд): состояние и emit(msg) для проверки. */
import { tg, toast, haptic, esc, laurel } from './api.js';
import { applySpin } from './profile.js';
import { emitChanged, fmtNum, syncBal } from './market.js';
import { carsChanged } from './car-item.js';
import { sfx } from './sound.js';
import { dmEvent, dmHello } from './dm.js';
import { chatEvent, chatHello } from './chat.js';

const PING_MS = 25000;            // сервер закрывает соединение после 60 с тишины
const RETRY_MIN = 2000, RETRY_MAX = 60000;
const W = { ws: null, state: 'idle', retry: RETRY_MIN, timer: 0, ping: 0, started: false, log: [], topics: [], subbed: [] };

/* Темы живых событий (шаг 23): список заменяется целиком, [] — отписка. Сервер подтверждает {type:'subbed'}. */
export function setWsTopics(list) {
  W.topics = [...(list || [])];
  W.subbed = W.subbed.filter((t) => W.topics.includes(t));
  sendTopics();
}
export const wsSubscribed = (topic) => W.state === 'open' && W.subbed.includes(topic);
function sendTopics() {
  if (W.state !== 'open' || !W.ws) return;
  try { W.ws.send(JSON.stringify({ type: 'sub', topics: W.topics })); } catch { /* разрыв обработает onclose */ }
}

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
      dmHello(msg);   // снимок непрочитанных личных сообщений (бейдж) и догрузка открытого диалога
      W.subbed = [];
      if (W.topics.length) sendTopics();   // повторная подписка после переподключения
      chatHello();    // догрузка пропущенного в открытом чате (after)
      return;
    }
    handle(msg);
  };
  ws.onerror = () => { /* причину покажет onclose */ };
  ws.onclose = () => {
    clearInterval(W.ping);
    if (W.ws === ws) W.ws = null;
    W.state = 'closed';
    W.subbed = [];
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
  } else if (msg.type === 'dm_message' || msg.type === 'dm_read') {
    dmEvent(msg);   // личные сообщения (шаг 21): бейдж, список, открытый диалог — dm.js
  } else if (msg.type === 'subbed') {
    W.subbed = Array.isArray(msg.topics) ? msg.topics.filter((t) => W.topics.includes(t)) : [];
  } else if (msg.type === 'chat_batch' || msg.type === 'chat_settings') {
    chatEvent(msg);   // общий чат (шаг 23): пачки сообщений и удалений, переключатели админа — chat.js
  } else if (msg.type === 'hello') {
    dmHello(msg);   // только через __nomeraWs.emit на стенде; настоящий hello разбирает onmessage
    chatHello();
  }
}

function sold(msg) {
  const price = `${esc(fmtNum(msg.price ?? 0))}\u00a0${laurel()}`;
  const isCar = msg.kind === 'car';
  const name = esc(isCar ? msg.car?.title ?? '' : msg.plate?.display ?? '');
  const text = isCar ? `💰 Ваша машина ${name} продана за ${price}` : `💰 Ваш номер ${name} продан за ${price}`;
  sfx.play('coins'); haptic.ok();
  toast(text.replace('  ', ' '), { html: true });   // тост поверх окон (шаг 19)
  if (isCar) carsChanged(); else emitChanged();
}

/* Только для локального стенда: проверка уведомлений без настоящего сервера событий. */
if (['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) {
  window.__nomeraWs = {
    get state() { return W.state; },
    get retryMs() { return W.retry; },
    get log() { return W.log.slice(); },
    get topics() { return W.topics.slice(); },
    emit: (msg) => handle(msg),
  };
}
