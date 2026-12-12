/* Живые события сервера (/ws, шаг 18В, фаза 3). Клиент слушает события:
   balance     — новый баланс лавров (шапка и рынок);
   market_sold — продан мой лот (номер или машина): диалог поверх открытых окон, иначе тост;
   dm_message, dm_read и dm_unread_* в hello — личные сообщения (шаг 21), их разбирает dm.js;
   chat_batch, chat_settings — общий чат (шаг 23), их разбирает chat.js. Темы подписки ({"type":"sub"}) задаёт
   setWsTopics: чат подписывается на chat:global, пока его экран открыт; после каждого hello подписка повторяется.
   Шаг 24 (протокол 2):
   hello       — proto, conn, at и снимок: лавры и профиль, входящие обмены, непрочитанные DM. conn уходит
                 в заголовок X-WS-Conn изменяющих запросов (api.js), чтобы sync не возвращался на это устройство.
                 Повторный hello (после переподключения): события могли пропасть — открытый экран перечитывается,
                 остальные помечаются устаревшими (live.js), открытые ленты рынка получают кнопку «Обновить»;
   sync        — {scopes}: мои данные изменились на другом устройстве или второй стороной сделки (live.js);
   market_batch — новые и закрытые лоты для подписчиков market:plates / market:cars (market-live.js);
   duel_defended — на меня напали в дуэли: тост, история дуэлей перечитается; баланс не меняется;
   balance с reason=referral_bonus и gained — тост «Бонус за друга»;
   trade_incoming, trade_update — значок обменов и открытый экран обменов.
   Одно соединение на приложение. Каждые 25 с — ping, pong ждём 5 с, иначе соединение считается мёртвым
   и открывается заново; при возврате в приложение — сразу ping с тем же ожиданием. При разрыве — повтор
   с растущей паузой (2 с → 60 с) и случайной добавкой 0–3 с, чтобы клиенты не ломились разом.
   Пока вкладка скрыта, повторы не идут; при возврате — сразу одна попытка.
   Если /ws не работает, приложение работает как раньше: всё остальное идёт через HTTP API.
   window.__nomeraWs — только на локальном адресе (стенд): состояние и emit(msg) для проверки. */
import { tg, api, toast, haptic, esc, laurel, setWsConn } from './api.js';
import { applySpin, setProfile, setTradeCount, state as profileState } from './profile.js';
import { emitChanged, fmtNum, syncBal } from './market.js';
import { carsChanged } from './car-item.js';
import { sfx } from './sound.js';
import { dmEvent, dmHello } from './dm.js';
import { chatEvent, chatHello } from './chat.js';
import { liveSync, onSync, setWsOpen, SYNC_SCOPES } from './live.js';
import { marketBatch } from './market-live.js';

const PING_MS = 25000;            // сервер закрывает соединение после 60 с тишины
const PONG_WAIT_MS = 5000;        // нет pong за это время — соединение мёртвое (сеть пропала без закрытия)
const RETRY_MIN = 2000, RETRY_MAX = 60000, RETRY_JITTER = 3000;
const MAX_TOPICS = 4;             // как realtime.MAX_TOPICS_PER_CONNECTION на сервере
const W = { ws: null, state: 'idle', retry: RETRY_MIN, timer: 0, ping: 0, pong: 0, started: false, log: [],
  topics: [], subbed: [], owners: new Map(), conn: '', proto: 0, hellos: 0 };

/* Темы живых событий: у каждого экрана своя часть (owner: 'chat', 'market'), на сервер уходит объединение
   (не больше MAX_TOPICS). [] — экран отписался. Сервер подтверждает {type:'subbed'}. */
export function setWsTopics(owner, list) {
  if (list?.length) W.owners.set(owner, [...list]); else W.owners.delete(owner);
  const next = [...new Set([...W.owners.values()].flat())].slice(0, MAX_TOPICS);
  if (next.length === W.topics.length && next.every((t, i) => t === W.topics[i])) return;
  W.topics = next;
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
    if (document.visibilityState !== 'visible') return;
    if (W.ws) { if (W.state === 'open') ping(); return; }   // соединение могло умереть, пока приложение было свёрнуто
    clearTimeout(W.timer); connect();   // вернулись в приложение: одна попытка сразу, пауза дальше растёт как была
  });
}

function ping() {
  const ws = W.ws; if (!ws || W.state !== 'open') return;
  try { ws.send('{"type":"ping"}'); } catch { /* разрыв обработает onclose */ }
  if (!W.pong) W.pong = setTimeout(() => { W.pong = 0; if (W.ws === ws) drop(ws); }, PONG_WAIT_MS);
}

/* Мёртвое соединение: не ждём закрытия (без сети оно может идти минутами) — отпускаем и подключаемся заново. */
function drop(ws) {
  ws.onclose = null; ws.onmessage = null;
  try { ws.close(); } catch { /* уже закрыто */ }
  closed(ws);
}

function closed(ws) {
  clearInterval(W.ping); clearTimeout(W.pong); W.pong = 0;
  if (W.ws === ws) W.ws = null;
  W.state = 'closed'; W.subbed = []; W.conn = '';
  setWsConn(''); setWsOpen(false);
  schedule();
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
      clearInterval(W.ping); clearTimeout(W.pong); W.pong = 0;
      W.ping = setInterval(ping, PING_MS);
      hello(msg);
      return;
    }
    if (msg?.type === 'pong') { clearTimeout(W.pong); W.pong = 0; return; }
    handle(msg);
  };
  ws.onerror = () => { /* причину покажет onclose */ };
  ws.onclose = () => closed(ws);
}

function schedule() {
  if (W.timer || document.visibilityState === 'hidden') return;   // скрытая вкладка: подключимся при возврате
  const wait = W.retry + Math.floor(Math.random() * RETRY_JITTER);
  W.retry = Math.min(RETRY_MAX, W.retry * 2);
  W.timer = setTimeout(connect, wait);
}

/* hello: снимок состояния. Повторный hello — после разрыва: события за это время могли пропасть. */
function hello(msg) {
  W.proto = Number(msg.proto) || 1;
  W.conn = W.proto >= 2 && typeof msg.conn === 'string' ? msg.conn : '';
  setWsConn(W.conn); setWsOpen(true);
  const again = W.hellos++ > 0;
  // Лавры из снимка; остальной профиль после разрыва перечитает liveSync(['profile']) ниже
  if (Number.isFinite(Number(msg.profile?.laurels))) { applySpin({ laurels: Number(msg.profile.laurels) }); syncBal(); }
  if (msg.incoming_pending !== undefined) setTradeCount(Number(msg.incoming_pending) || 0);   // сверка значка обменов
  dmHello(msg);   // снимок непрочитанных личных сообщений (бейдж) и догрузка открытого диалога
  W.subbed = [];
  if (W.topics.length) sendTopics();   // повторная подписка после переподключения
  chatHello();    // догрузка пропущенного в открытом чате (after)
  if (again) {
    liveSync(SYNC_SCOPES);   // открытый экран перечитается, остальные — при открытии
    document.dispatchEvent(new CustomEvent('ws:resync'));   // ленты рынка: «Обновить»
  }
}

/* ---------- События ---------- */
function handle(msg) {
  if (W.log.length >= 50) W.log.shift();
  W.log.push({ at: Date.now(), msg });
  if (msg.type === 'balance') {
    if (Number.isFinite(Number(msg.laurels))) { applySpin({ laurels: Number(msg.laurels) }); syncBal(); }
    if (msg.reason === 'referral_bonus' && Number(msg.gained) > 0) {
      sfx.play('coins'); haptic.ok();
      toast(`🎁 Бонус за друга: +${fmtNum(Number(msg.gained))} лавров`);   // без ника и подробностей
    }
  } else if (msg.type === 'sync') {
    liveSync(Array.isArray(msg.scopes) ? msg.scopes : []);
  } else if (msg.type === 'market_batch') {
    marketBatch(msg);
  } else if (msg.type === 'duel_defended') {
    defended(msg);
  } else if (msg.type === 'trade_incoming' || msg.type === 'trade_update') {
    if (msg.incoming_total !== undefined) setTradeCount(Number(msg.incoming_total) || 0);
    liveSync(['trades']);   // открытый экран обменов перечитается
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

function defended(msg) {
  const nick = esc(msg.attacker?.nickname || 'Игрок');
  sfx.play(msg.won ? 'coins' : 'fail'); haptic.sel();
  toast(`⚔️ Игрок ${nick} напал на вас: ${msg.won ? 'вы победили' : 'вы проиграли'}`, { html: true });
  document.dispatchEvent(new CustomEvent('duels:defended'));   // история дуэлей перечитается
}

// Профиль (лавры, уровень, бесплатные прокрутки, бонусы) изменился на другом устройстве
onSync(['profile'], async () => {
  try {
    const d = await api('/api/me');
    const p = d.profile ?? null;
    if (p && profileState.profile) setProfile(p);
  } catch { /* шапка обновится при следующем запросе */ }
});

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
    get conn() { return W.conn; },
    get proto() { return W.proto; },
    ping,
    emit: (msg) => handle(msg),
  };
}
