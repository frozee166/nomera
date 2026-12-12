/* Общий чат (шаг 23, фаза 3). Экран «Чат» в «Ещё» (app.js SCREENS.chat) — полноэкранный слой .ch-layer поверх приложения.
   API: GET /api/chat?before=|after= (лента, read_cursor, state, blocked_ids), POST /api/chat/send {text, client_id},
        POST /api/chat/read {cursor}, POST /api/reports {kind:'chat', message_id, reason, comment}, POST /api/blocks;
        админ: POST /api/admin/chat/delete|mute, GET /api/admin/chat/user/{id}.
   Живые события (/ws, realtime.js): подписка на тему chat:global только пока экран открыт, пачки chat_batch
   (новые и удалённые сообщения), chat_settings («только чтение» и пауза). Пока /ws не подписан — опрос раз в 10 с,
   только когда экран открыт и вкладка видна. Правила (уровень, возраст аккаунта, мут, пауза, тексты) — только на сервере:
   клиент показывает state и коды ошибок. */
import { $, api, esc, tg, toast, haptic, tagChip } from './api.js';
import { avatarSvg, state as profile } from './profile.js';
import { openModal } from './car-view.js';
import { openPlayerProfile } from './player-profile.js';
import { setWsTopics, wsSubscribed } from './realtime.js';

const TOPIC = 'chat:global';
const POLL_MS = 10000;
const READ_DWELL_MS = 1500;      // «задержались»: сообщение на экране столько — прочитано
const GROUP_MS = 5 * 60 * 1000;  // сообщения одного автора подряд в пределах 5 минут — одна группа
const MUTE_HOURS = [[1, '1 ч'], [24, '24 ч'], [168, '7 дн']];
const REASONS = [['spam', 'Спам'], ['abuse', 'Оскорбления'], ['scam', 'Мошенничество'], ['other', 'Другое']];
const TEXT_CODES = new Set(['chat_links', 'chat_stop_word', 'chat_repeat', 'chat_text_length', 'chat_text_invalid', 'chat_duplicate']);
const STATE_CODES = new Set(['chat_read_only', 'chat_muted', 'chat_level', 'chat_new_account']);
const icon = (id) => `<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-${id}"></use></svg>`;
const BACK_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>';
const BLOCK_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></svg>';
const FLAG_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 21V4h12l-2.5 4 2.5 4H5"/></svg>';
const MUTE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9v6h4l5 4V5L8 9H4Z"/><path d="m17 9 4 6M21 9l-4 6"/></svg>';
const LIST_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/></svg>';
const SEND_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12 20 4l-6 16-3-7-7-1Z"/></svg>';
const myId = () => Number(profile.profile?.telegram_id) || 0;
const avaOf = (u) => avatarSvg(u?.look?.avatar ?? u?.avatar);

let C = null;      // открытый экран чата
let serial = 0;

/* Ник с VIP и тегом в одну строку: ник обрезается многоточием, VIP и тег не сжимаются */
function nickHtml(u) {
  if (!u?.nickname) return '<span class="ch-nick"><span class="ch-nm gone">Игрок удалён</span></span>';
  return `<span class="ch-nick"><span class="ch-nm">${esc(u.nickname)}</span>${u.vip || u.is_vip ? '<span class="tp-vip">VIP</span>' : ''}${tagChip(u.look)}</span>`;
}

function uuid() {
  if (crypto?.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
}

/* ---------- Даты ---------- */
const dayKey = (iso) => { const d = new Date(iso); return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`; };
const hm = (iso) => new Date(iso).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
function dayLabel(iso) {
  const d = new Date(iso), now = new Date();
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (dayKey(iso) === dayKey(now.toISOString())) return 'Сегодня';
  if (dayKey(iso) === dayKey(y.toISOString())) return 'Вчера';
  return d.toLocaleDateString('ru-RU', d.getFullYear() === now.getFullYear()
    ? { day: 'numeric', month: 'long' } : { day: 'numeric', month: 'long', year: 'numeric' });
}
const untilText = (iso) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });

/* ---------- Курсоры «<мс>_<id>» ---------- */
function cmpCursor(a, b) {
  if (!a || !b) return a ? 1 : b ? -1 : 0;
  const [am, ai] = String(a).split('_'), [bm, bi] = String(b).split('_');
  return (Number(am) - Number(bm)) || (ai < bi ? -1 : ai > bi ? 1 : 0);
}
function cmpMsg(a, b) {
  if (!!a.pending !== !!b.pending) return a.pending ? 1 : -1;
  if (a.pending) return 0;
  return cmpCursor(a.cursor, b.cursor);
}
const lastCursor = () => { for (let i = C.msgs.length - 1; i >= 0; i--) if (!C.msgs[i].pending) return C.msgs[i].cursor; return null; };
const alive = (c) => C === c && c.el?.isConnected;

/* Сообщение с сервера: повтор по id отбрасывается, своё ожидающее (тот же client_id) заменяется;
   сообщения заблокированных и удалённые не показываются */
function addMsg(c, m) {
  if (!m?.id) return false;
  if (c.ids.has(m.id)) {   // своё уже пришло пачкой /ws раньше ответа на отправку: ожидающее с тем же client_id лишнее
    if (m.client_id) c.msgs = c.msgs.filter((x) => !(x.pending && x.client_id === m.client_id));
    return false;
  }
  if (c.gone.has(m.id) || c.blocked.has(Number(m.from_id))) return false;
  c.ids.add(m.id);
  /* В пачке /ws client_id нет (его видит только автор в ответе на отправку): своё сообщение склеивается
     с ожидающим по client_id, а если его нет — с первым ожидающим с тем же текстом */
  const mine = Number(m.from_id) === myId();
  const p = m.client_id ? c.msgs.find((x) => x.pending && x.client_id === m.client_id)
    : mine ? c.msgs.find((x) => x.pending && x.status !== 'failed' && x.text === m.text) : null;
  if (p) { Object.assign(p, m, { client_id: m.client_id || p.client_id }); delete p.pending; delete p.status; }
  else c.msgs.push({ ...m });
  c.msgs.sort(cmpMsg);
  return true;
}
function dropMsg(c, id) {
  c.gone.add(id);
  if (!c.ids.has(id)) return false;
  c.ids.delete(id);
  c.msgs = c.msgs.filter((x) => x.id !== id);
  return true;
}
function applyBlocked(c, ids) {
  c.blocked = new Set((ids || []).map(Number));
  const hidden = c.msgs.filter((x) => !x.pending && c.blocked.has(Number(x.from_id)));
  if (!hidden.length) return false;
  for (const x of hidden) c.ids.delete(x.id);
  c.msgs = c.msgs.filter((x) => !hidden.includes(x));
  return true;
}

/* ---------- События /ws (realtime.js) ---------- */
export function chatHello() {
  if (C?.loaded) resync(C);   // после разрыва /ws догружаем пропущенное (after)
}
export function chatEvent(msg) {
  const c = C; if (!c || !c.loaded) return;
  if (msg?.type === 'chat_settings') { applySettings(c, msg); return; }
  if (msg?.type !== 'chat_batch' || (msg.room && msg.room !== 'global')) return;
  let changed = false, fresh = 0;
  for (const id of msg.deleted || []) changed = dropMsg(c, id) || changed;
  if (!c.hasMoreAfter) {   // пока не догружен хвост ленты, новые придут через after, без дыр
    const me = myId();
    for (const m of msg.messages || []) {
      if (addMsg(c, m)) { changed = true; if (Number(m.from_id) !== me) fresh++; }
    }
  }
  if (msg.more || (c.hasMoreAfter && (msg.messages || []).length)) resync(c);
  if (!changed) return;
  const near = atBottom(c);
  paintMsgs(c, 'auto');
  if (fresh && !near) { c.newCount += fresh; paintNewBtn(c); }
  scheduleRead(c);
}

/* «Только чтение» и пауза меняются сразу; точное состояние (мут, уровень) — с сервера */
function applySettings(c, s) {
  if (!c.state) return;
  const st = { ...c.state };
  if (typeof s.read_only === 'boolean') st.read_only = s.read_only;
  if (Number.isFinite(Number(s.slow_seconds))) st.slow_seconds = Number(s.slow_seconds);
  if (st.read_only && !st.is_admin) Object.assign(st, { can_send: false, reason: 'chat_read_only' });
  else if (!st.read_only && st.reason === 'chat_read_only') { Object.assign(st, { can_send: true, reason: null }); resync(c); }
  c.state = st;
  if (c.slowUntil && st.slow_seconds < c.slowSecs) {   // паузу уменьшили: отсчёт сокращается
    c.slowUntil = Math.min(c.slowUntil, c.slowFrom + st.slow_seconds * 1000);
  }
  paintFoot(c);
}

/* ---------- Экран (app.js SCREENS.chat) ---------- */
export function openChat(box) {
  closeChat();
  const c = { token: ++serial, msgs: [], ids: new Set(), gone: new Set(), blocked: new Set(), nextBefore: null,
    hasMoreAfter: false, state: null, loaded: false, loadingOld: false, loadingNew: false, newCount: 0, stick: true,
    error: '', readTimer: 0, readSent: null, readCursor: null, anchor: null, firstPaint: true,
    slowUntil: 0, slowFrom: 0, slowSecs: 0, slowTimer: 0, pollTimer: 0, draft: '' };
  C = c;
  box.innerHTML = '';
  const el = document.createElement('div');
  el.className = 'ch-layer';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Общий чат');
  el.innerHTML = `<header class="ch-head">
      <button class="ch-back" type="button" data-act="back" aria-label="Назад">${BACK_SVG}</button>
      <div class="ch-title"><b>Чат клуба</b><small>Общий чат игроков</small></div>
    </header>
    <div class="ch-scroll"><div class="ch-msgs"></div></div>
    <button class="ch-new" type="button" data-act="down" hidden></button>
    <footer class="ch-foot"></footer>`;
  document.body.append(el);
  c.el = el; c.scroll = $('.ch-scroll', el);
  document.body.classList.add('ch-open');
  if (tg?.isVersionAtLeast?.('7.7')) { try { tg.disableVerticalSwipes?.(); } catch { /* старый клиент */ } }
  bindViewport(c);
  el.onclick = (e) => onClick(c, e);
  c.scroll.addEventListener('scroll', () => onScroll(c), { passive: true });
  c.onVis = () => { if (!document.hidden) { scheduleRead(c); if (c.loaded && !wsSubscribed(TOPIC)) resync(c); } };
  document.addEventListener('visibilitychange', c.onVis);
  setWsTopics('chat', [TOPIC]);
  c.pollTimer = setInterval(() => {   // запасной опрос: только экран открыт, вкладка видна и /ws не подписан
    if (alive(c) && c.loaded && !document.hidden && !wsSubscribed(TOPIC)) resync(c);
  }, POLL_MS);
  load(c);
}

export function closeChat() {
  const c = C; if (!c) return;
  C = null;
  setWsTopics('chat', []);
  clearTimeout(c.readTimer); clearInterval(c.pollTimer); clearInterval(c.slowTimer);
  c.unbindVV?.();
  document.removeEventListener('visibilitychange', c.onVis);
  c.el?.remove();
  document.body.classList.remove('ch-open');
  if (tg?.isVersionAtLeast?.('7.7')) { try { tg.enableVerticalSwipes?.(); } catch { /* старый клиент */ } }
}

/* Клавиатура: высота слоя — видимая часть окна (visualViewport), поле ввода остаётся над клавиатурой */
function bindViewport(c) {
  const vv = window.visualViewport;
  const apply = () => {
    if (!c.el) return;
    const h = vv ? vv.height : innerHeight, top = vv ? vv.offsetTop : 0;
    const stick = c.stick;
    c.el.style.height = `${Math.round(h)}px`;
    c.el.style.transform = top ? `translateY(${Math.round(top)}px)` : '';
    c.el.classList.toggle('kb', innerHeight - h > 80);
    if (stick) c.scroll.scrollTop = c.scroll.scrollHeight;
  };
  apply();
  vv?.addEventListener('resize', apply);
  vv?.addEventListener('scroll', apply);
  addEventListener('resize', apply);
  tg?.onEvent?.('viewportChanged', apply);
  c.unbindVV = () => {
    vv?.removeEventListener('resize', apply);
    vv?.removeEventListener('scroll', apply);
    removeEventListener('resize', apply);
    tg?.offEvent?.('viewportChanged', apply);
  };
}

/* ---------- Загрузка ---------- */
function applyPage(c, r) {
  if (r.state) c.state = r.state;
  if ('blocked_ids' in r) applyBlocked(c, r.blocked_ids);
  for (const m of [...(r.items || [])].reverse()) addMsg(c, m);
}

async function load(c) {
  c.error = '';
  paintMsgs(c, 'bottom');
  try {
    const r = await api('/api/chat?room=global');
    if (!alive(c)) return;
    applyPage(c, r);
    c.nextBefore = r.next_before || null;
    c.hasMoreAfter = !!r.has_more_after;
    c.readCursor = c.readSent = r.read_cursor || null;
    /* Разделитель «Непрочитанные сообщения»: первое чужое сообщение новее read_cursor. Без read_cursor (чат ещё
       не открывали) разделителя нет. Он держится на месте, пока экран открыт; при следующем входе его нет. */
    const me = myId();
    const first = c.readCursor ? c.msgs.find((m) => Number(m.from_id) !== me && cmpCursor(m.cursor, c.readCursor) > 0) : null;
    c.anchor = first?.id || null;
    c.loaded = true;
    paintFoot(c);
    paintMsgs(c, c.anchor ? 'anchor' : 'bottom');
    if (c.hasMoreAfter) paintNewBtn(c);
    scheduleRead(c);
  } catch (e) {
    if (!alive(c)) return;
    c.error = e.message; paintMsgs(c, 'bottom'); paintFoot(c);
  }
}

/* Догрузка новых (after): после разрыва /ws, по more из chat_batch, запасным опросом, после отказа сервера */
async function resync(c, pages = 5) {
  if (!alive(c) || c.loadingNew || !c.loaded) return;
  c.loadingNew = true;
  try {
    let added = 0, fresh = 0;
    const me = myId();
    for (let i = 0; i < pages; i++) {
      const cur = lastCursor();
      const r = await api(`/api/chat?room=global${cur ? `&after=${encodeURIComponent(cur)}` : ''}`);
      if (!alive(c)) return;
      const before = new Set(c.ids);
      applyPage(c, r);
      for (const m of c.msgs) if (m.id && !before.has(m.id)) { added++; if (Number(m.from_id) !== me) fresh++; }
      c.hasMoreAfter = !!(cur && r.has_more_after);
      if (!c.hasMoreAfter) break;
    }
    const near = atBottom(c);
    paintFoot(c); paintMsgs(c, 'auto');
    if (fresh && !near) c.newCount += fresh;
    paintNewBtn(c);
    if (added) scheduleRead(c);
  } catch { /* следующее событие, опрос или открытие догрузит */ }
  finally { c.loadingNew = false; }
}

async function loadOlder(c) {
  if (!c.nextBefore || c.loadingOld || !c.loaded) return;
  c.loadingOld = true; paintMsgs(c, 'keep');
  try {
    const r = await api(`/api/chat?room=global&before=${encodeURIComponent(c.nextBefore)}`);
    if (!alive(c)) return;
    c.nextBefore = r.next_before || null;
    applyPage(c, r);
  } catch (e) { if (alive(c)) toast(e.message); }
  finally {
    c.loadingOld = false;
    if (alive(c)) paintMsgs(c, 'keep');
  }
}

/* ---------- Прочитано: POST /api/chat/read до последнего сообщения, которое игрок увидел ---------- */
function seenCursor(c) {
  const sc = c.scroll, bottom = sc.getBoundingClientRect().bottom;
  const els = c.el.querySelectorAll('.ch-msg[data-cur]');
  for (let i = els.length - 1; i >= 0; i--) {
    const r = els[i].getBoundingClientRect();
    if (r.top + Math.min(r.height, 24) <= bottom) return els[i].dataset.cur;
  }
  return null;
}
function scheduleRead(c) {
  clearTimeout(c.readTimer);
  if (!alive(c) || !c.loaded || document.hidden) return;
  c.readTimer = setTimeout(() => markRead(c), atBottom(c) && !c.hasMoreAfter ? 400 : READ_DWELL_MS);
}
function markRead(c) {
  if (!alive(c) || document.hidden) return;
  const cur = atBottom(c) && !c.hasMoreAfter ? lastCursor() : seenCursor(c);
  if (!cur || cmpCursor(cur, c.readSent) <= 0) return;
  c.readSent = cur;
  api('/api/chat/read', { method: 'POST', body: { room: 'global', cursor: cur } })
    .catch(() => { if (C === c && c.readSent === cur) c.readSent = null; });   // не вышло — попробуем при следующей прокрутке
}

/* ---------- Прокрутка ---------- */
const atBottom = (c) => c.scroll.scrollHeight - c.scroll.scrollTop - c.scroll.clientHeight < 80;
function onScroll(c) {
  c.stick = atBottom(c);
  if (c.stick && c.newCount && !c.hasMoreAfter) { c.newCount = 0; paintNewBtn(c); }
  if (c.scroll.scrollTop < 160) loadOlder(c);
  if (c.hasMoreAfter && c.scroll.scrollHeight - c.scroll.scrollTop - c.scroll.clientHeight < 400) resync(c, 1);
  scheduleRead(c);
}
function paintNewBtn(c) {
  if (!alive(c)) return;
  c.el.style.setProperty('--ch-foot-h', `${$('.ch-foot', c.el).offsetHeight}px`);   // кнопка над полем ввода любой высоты
  const btn = $('.ch-new', c.el), show = c.newCount > 0 || (c.hasMoreAfter && !atBottom(c));
  btn.hidden = !show;
  btn.textContent = c.newCount > 0 ? `Новые сообщения ↓ (${c.newCount > 99 ? '99+' : c.newCount})` : 'Новые сообщения ↓';
}
async function goDown(c) {
  c.newCount = 0;
  if (c.hasMoreAfter) await resync(c, 20);   // хвост ещё не загружен (много непрочитанных): догружаем до конца
  if (!alive(c)) return;
  c.scroll.scrollTo({ top: c.scroll.scrollHeight, behavior: 'smooth' });
  paintNewBtn(c);
}

/* ---------- Лента ---------- */
function msgHtml(m, prev, me, c) {
  const mine = m.pending || Number(m.from_id) === me;
  const u = m.user || {};
  const head = !mine && (!prev || prev.pending || Number(prev.from_id) !== Number(m.from_id)
    || new Date(m.created_at) - new Date(prev.created_at) > GROUP_MS || dayKey(prev.created_at) !== dayKey(m.created_at)
    || prev.id === c.anchorPrev);
  const st = m.status === 'failed' ? '<span class="ch-st fail">Не отправлено</span>'
    : m.pending ? '<span class="ch-st">отправляется…</span>' : '';
  const cls = `ch-msg ${mine ? 'me' : 'them'}${head ? ' head' : ''}${m.pending ? ` ${m.status === 'failed' ? 'failed' : 'sending'}` : ''}`;
  const who = u.nickname ? `data-act="who" data-uid="${esc(m.from_id)}"` : 'disabled';
  return `<div class="${cls}"${m.id ? ` data-id="${esc(m.id)}" data-cur="${esc(m.cursor)}"` : ''} data-cid="${esc(m.client_id || '')}">
    ${mine ? '' : head ? `<button class="ch-ava" type="button" ${who} aria-label="${esc(u.nickname ? `Профиль ${u.nickname}` : 'Игрок удалён')}">${avaOf(u)}</button>` : '<span class="ch-ava-gap"></span>'}
    <div class="ch-body">
      <div class="ch-bub"${m.id ? ' data-act="menu"' : ''}>${head ? `<button class="ch-who" type="button" ${who}>${nickHtml(u)}</button>` : ''}<span class="ch-txt">${esc(m.text)}</span><span class="ch-meta">${st}<time>${esc(hm(m.created_at))}</time></span></div>
      ${m.status === 'failed' ? `<button class="ch-retry" type="button" data-act="resend" data-cid="${esc(m.client_id)}">Повторить</button>` : ''}
    </div>
  </div>`;
}

/* mode: bottom — вниз; anchor — к разделителю непрочитанных; keep — сохранить место (подгрузка старых);
   auto — если игрок был внизу, остаться внизу, иначе не двигать */
function paintMsgs(c, mode) {
  const sc = c.scroll, box = $('.ch-msgs', c.el);
  const fromBottom = sc.scrollHeight - sc.scrollTop - sc.clientHeight;
  const near = fromBottom < 80;
  let html = '';
  if (c.error && !c.msgs.length) {
    html = `<div class="tr-empty ch-err"><b>Не удалось открыть чат</b>${esc(c.error)}<button class="btn ghost" type="button" data-act="reload">Повторить</button></div>`;
  } else if (!c.loaded && !c.msgs.length) {
    html = `<div class="ch-sk">${['them', 'them', 'me', 'them', 'me', 'them'].map((s) => `<i class="${s}"><b></b><s></s></i>`).join('')}</div>`;
  } else {
    if (c.loadingOld) html += '<div class="ch-note">Загрузка…</div>';
    else if (!c.nextBefore && c.msgs.length) html += `<div class="ch-note">Сообщения хранятся ${esc(c.state?.ttl_days ?? 7)} дней</div>`;
    if (!c.msgs.length) html += `<div class="ch-hello">${icon('chats')}<b>В чате пока тихо</b><span>Напишите первым — сообщение увидят все игроки клуба.</span></div>`;
    let last = '', prev = null;
    const me = myId();
    const ai = c.anchor ? c.msgs.findIndex((x) => x.id === c.anchor) : -1;
    c.anchorPrev = ai > 0 ? c.msgs[ai - 1].id : null;
    for (const m of c.msgs) {
      const k = dayKey(m.created_at);
      if (k !== last) { html += `<div class="ch-day"><span>${esc(dayLabel(m.created_at))}</span></div>`; last = k; prev = null; }
      if (m.id && m.id === c.anchor) html += '<div class="ch-unread" id="ch-unread"><span>Непрочитанные сообщения</span></div>';
      html += msgHtml(m, prev, me, c);
      prev = m;
    }
  }
  box.innerHTML = html;
  if (mode === 'anchor') {
    const a = $('#ch-unread', box);
    if (a) sc.scrollTop = Math.max(0, a.offsetTop - box.offsetTop - 8);
    else sc.scrollTop = sc.scrollHeight;
  } else if (mode === 'bottom' || (mode === 'auto' && near)) sc.scrollTop = sc.scrollHeight;
  else if (mode === 'keep') sc.scrollTop = sc.scrollHeight - sc.clientHeight - fromBottom;
  c.stick = atBottom(c);
}

/* ---------- Низ: поле ввода или плашка ---------- */
function plateHtml(s) {
  if (s.reason === 'chat_read_only') return '<b>Чат временно только для чтения</b><small>Читать можно, писать — позже.</small>';
  if (s.reason === 'chat_muted') return `<b>Вы ограничены до ${esc(s.muted_until ? untilText(s.muted_until) : '…')}</b><small>Писать в чат пока нельзя.</small>`;
  if (s.reason === 'chat_level') return `<b>Писать можно с ${esc(s.need_level)} уровня · у вас ${esc(s.level ?? 1)}</b><small>Уровень растёт за прокрутки и задания.</small>`;
  if (s.reason === 'chat_new_account') {
    const left = s.new_account_until ? Math.max(1, Math.ceil((new Date(s.new_account_until) - Date.now()) / 3600000)) : null;
    return `<b>${left ? `Писать можно через ${left} ч после регистрации` : esc(s.message || 'Писать пока нельзя')}</b><small>Пока можно читать чат.</small>`;
  }
  return `<b>${esc(s.message || 'Писать сейчас нельзя')}</b>`;
}

function paintFoot(c) {
  const foot = $('.ch-foot', c.el), s = c.state;
  if (!c.loaded || !s) { foot.innerHTML = ''; return; }
  if (!s.can_send) {
    const keep = $('textarea', foot)?.value;
    if (keep) c.draft = keep;
    foot.innerHTML = `<div class="ch-plate ${esc(s.reason || '')}">${plateHtml(s)}</div>`;
    paintNewBtn(c);
    return;
  }
  if (!$('.ch-comp', foot)) {
    foot.innerHTML = `<div class="ch-err-t" hidden></div>
      <div class="ch-comp"><textarea rows="1" placeholder="Сообщение в чат" aria-label="Сообщение в чат" enterkeyhint="send"></textarea>
        <button class="ch-send" type="button" data-act="send" aria-label="Отправить" disabled>${SEND_SVG}</button></div>
      <div class="ch-under"><span class="ch-slow" hidden></span><span class="ch-count" hidden></span></div>`;
    const ta = $('textarea', foot);
    if (c.draft) { ta.value = c.draft; c.draft = ''; }
    /* Сервер не принимает переносы строк: Enter отправляет, вставленные переносы становятся пробелами */
    ta.addEventListener('input', () => {
      if (/[\r\n]/.test(ta.value)) {
        const pos = ta.selectionStart;
        ta.value = ta.value.replace(/\r\n?|\n/g, ' ');
        ta.setSelectionRange(pos, pos);
      }
      grow(c, ta); setErr(c, ''); updateCounter(c);
    });
    ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); send(c); } });
    ta.addEventListener('focus', () => { if (c.stick) setTimeout(() => { if (alive(c)) c.scroll.scrollTop = c.scroll.scrollHeight; }, 250); });
    grow(c, ta);
  }
  updateCounter(c);
  paintSlow(c);
  paintNewBtn(c);
}
function grow(c, ta) {
  const stick = c.stick;
  ta.style.height = 'auto';
  ta.style.height = `${ta.scrollHeight + ta.offsetHeight - ta.clientHeight}px`;   // + рамка (box-sizing: border-box)
  if (stick) c.scroll.scrollTop = c.scroll.scrollHeight;
}
function updateCounter(c) {
  const foot = $('.ch-foot', c.el), ta = $('textarea', foot); if (!ta) return;
  const max = Number(c.state?.text_max) || 0, len = ta.value.trim().length;
  const cnt = $('.ch-count', foot), over = max && len > max;
  cnt.hidden = !max || len < max * 0.8;
  cnt.textContent = `${len} / ${max}`;
  cnt.classList.toggle('over', !!over);
  $('.ch-send', foot).disabled = !len || !!over || slowLeft(c) > 0;
}
function setErr(c, text) {
  const el = $('.ch-foot .ch-err-t', c.el); if (!el) return;
  el.textContent = text; el.hidden = !text;
}
function restoreText(c, text) {
  const ta = $('.ch-foot textarea', c.el);
  if (ta) {
    if (!ta.value.trim()) ta.value = text;
    grow(c, ta); updateCounter(c);
  } else if (!c.draft) c.draft = text;
}

/* Пауза между сообщениями: обратный отсчёт под полем, кнопка «Отправить» неактивна */
const slowLeft = (c) => Math.max(0, Math.ceil((c.slowUntil - Date.now()) / 1000));
function startSlow(c, seconds) {
  if (!(seconds > 0)) return;
  c.slowFrom = Date.now(); c.slowSecs = seconds;
  c.slowUntil = Math.max(c.slowUntil, c.slowFrom + seconds * 1000);
  clearInterval(c.slowTimer);
  c.slowTimer = setInterval(() => { if (alive(c)) paintSlow(c); else clearInterval(c.slowTimer); }, 250);
  paintSlow(c);
}
function paintSlow(c) {
  const el = $('.ch-foot .ch-slow', c.el), left = slowLeft(c);
  if (!left) { clearInterval(c.slowTimer); c.slowUntil = 0; }
  if (el) { el.hidden = !left; el.textContent = left ? `Следующее сообщение через ${left} с` : ''; }
  if ($('.ch-foot textarea', c.el)) {
    const ta = $('.ch-foot textarea', c.el), max = Number(c.state?.text_max) || Infinity, len = ta.value.trim().length;
    $('.ch-foot .ch-send', c.el).disabled = !len || len > max || left > 0;
  }
}

async function send(c, retry = null) {
  if (!alive(c) || (!c.state?.can_send && !retry)) return;
  let p = retry;
  if (!p) {
    if (slowLeft(c) > 0) return;
    const ta = $('.ch-foot textarea', c.el); if (!ta) return;
    const text = ta.value.replace(/\r\n?|\n/g, ' ').trim(), max = Number(c.state?.text_max) || Infinity;
    if (!text || text.length > max) return;
    p = { client_id: uuid(), text, from_id: myId(), created_at: new Date().toISOString(), pending: true, status: 'sending' };
    c.msgs.push(p);
    ta.value = ''; grow(c, ta); updateCounter(c); setErr(c, '');
    ta.focus();
    paintMsgs(c, 'bottom');
    startSlow(c, Number(c.state?.slow_seconds) || 0);
  } else {
    p.status = 'sending';
    paintMsgs(c, 'auto');
  }
  haptic.tap();
  try {
    const r = await api('/api/chat/send', { method: 'POST', body: { room: 'global', text: p.text, client_id: p.client_id } });
    if (!alive(c)) return;
    addMsg(c, r.message);
    if (r.message?.cursor && cmpCursor(r.message.cursor, c.readSent) > 0) c.readSent = r.message.cursor;   // своё — прочитано сервером
    paintMsgs(c, 'auto');
  } catch (e) {
    if (!alive(c)) return;
    sendFailed(c, p, e);
  }
}

function sendFailed(c, p, e) {
  c.slowUntil = 0; clearInterval(c.slowTimer); paintSlow(c);   // отправка не принята — паузы после неё нет (сервер сам скажет chat_slow)
  if (!e.code && (!e.status || e.status >= 500)) {   // нет связи или сбой сервера: можно повторить тем же client_id
    p.status = 'failed'; paintMsgs(c, 'auto'); haptic.err();
    return;
  }
  c.msgs = c.msgs.filter((x) => x !== p);
  paintMsgs(c, 'auto');
  restoreText(c, p.text);
  haptic.err();
  if (e.code === 'chat_slow') {
    startSlow(c, Number(e.retry_after ?? e.data?.retry_after) || 1);
    setErr(c, e.message);
  } else if (TEXT_CODES.has(e.code)) {
    setErr(c, e.message);
  } else if (STATE_CODES.has(e.code)) {
    const d = e.data || {}, st = { ...(c.state || {}), can_send: false, reason: e.code, message: e.message };
    if (e.code === 'chat_muted') st.muted_until = d.until || st.muted_until;
    if (e.code === 'chat_level') Object.assign(st, { level: d.level ?? st.level, need_level: d.need_level ?? st.need_level });
    if (e.code === 'chat_new_account') st.new_account_until = d.until || st.new_account_until;
    if (e.code === 'chat_read_only') st.read_only = true;
    c.state = st;
    paintFoot(c);
    resync(c);   // точное состояние — с сервера
  } else setErr(c, e.message);
}

function onClick(c, e) {
  const actEl = e.target.closest('[data-act]'); if (!actEl || actEl.disabled) return;
  const act = actEl.dataset.act;
  if (act === 'back') document.dispatchEvent(new CustomEvent('screen-back'));
  else if (act === 'who') openPlayerProfile(Number(actEl.dataset.uid));
  else if (act === 'menu') { const id = actEl.closest('.ch-msg')?.dataset.id; const m = id && c.msgs.find((x) => x.id === id); if (m) openMenu(c, m); }
  else if (act === 'send') send(c);
  else if (act === 'resend') { const p = c.msgs.find((x) => x.pending && x.client_id === actEl.dataset.cid); if (p) send(c, p); }
  else if (act === 'down') goDown(c);
  else if (act === 'reload') load(c);
}

/* ---------- Меню сообщения ---------- */
function openMenu(c, msg) {
  const me = myId(), mine = Number(msg.from_id) === me, admin = !!c.state?.is_admin;
  const u = msg.user || { id: msg.from_id }, has = !!u.nickname;
  if (mine && !admin) return;
  const item = (k, svg, text, cls = '') => `<button class="dm-mi${cls}" type="button" data-m="${k}">${svg}<span>${text}</span></button>`;
  const m = openModal(`<div class="mcard dm-menu ch-menu" role="menu">
    <div class="dm-menu-who">${nickHtml(u)}<p class="ch-quote">${esc(msg.text)}</p></div>
    ${!mine && has ? item('profile', icon('friends'), 'Профиль игрока') : ''}
    ${!mine ? item('report', FLAG_SVG, 'Пожаловаться') : ''}
    ${!mine ? item('block', BLOCK_SVG, 'Заблокировать') : ''}
    ${admin ? `<div class="ch-adm-cap">Модерация</div>
      ${item('delete', icon('trash'), 'Удалить сообщение', ' danger')}
      ${!mine ? item('mute', MUTE_SVG, 'Замутить…') : ''}
      ${item('user', LIST_SVG, 'Сообщения игрока')}` : ''}
    <button class="btn ghost" type="button" data-x>Отмена</button></div>`, { top: true, cls: 'dm-sheet' });
  m.el.querySelector('.ch-menu').onclick = (e) => {
    const k = e.target.closest('[data-m]')?.dataset.m; if (!k) return;
    m.close();
    if (k === 'profile') openPlayerProfile(Number(msg.from_id));
    else if (k === 'report') openReport(msg);
    else if (k === 'block') confirmDlg('Заблокировать игрока?', 'Его сообщения в чате будут скрыты у вас, он не сможет писать вам и предлагать обмены. Разблокировать можно в «Сообщениях» → «Заблокированные».', 'Заблокировать')
      .then((ok) => ok && block(c, msg.from_id));
    else if (k === 'delete') confirmDlg('Удалить сообщение?', 'Оно исчезнет из чата у всех игроков.', 'Удалить')
      .then((ok) => ok && adminDelete(c, msg));
    else if (k === 'mute') openMute(u.id ?? msg.from_id, u);
    else if (k === 'user') openUserMessages(u.id ?? msg.from_id, u);
  };
}

/* Подтверждение без таймеров: только явное «да» или «Отмена» */
function confirmDlg(title, text, okLabel) {
  return new Promise((resolve) => {
    let done = false;
    const m = openModal(`<div class="mcard pp-dlg dm-dlg"><p class="pc-why"><b>${esc(title)}</b><br>${esc(text)}</p>
      <button class="btn" type="button" data-ok>${esc(okLabel)}</button><button class="btn ghost" type="button" data-x>Отмена</button></div>`,
    { top: true, onClose: () => { if (!done) resolve(false); } });
    m.el.querySelector('[data-ok]').onclick = () => { done = true; m.close(); resolve(true); };
  });
}

/* Блок: сообщения автора исчезают из ленты на месте, без перезагрузки */
async function block(c, userId) {
  try {
    await api('/api/blocks', { method: 'POST', body: { user_id: Number(userId) } });
    toast('Игрок заблокирован · его сообщения скрыты');
    haptic.ok();
    if (!alive(c)) return;
    applyBlocked(c, [...c.blocked, Number(userId)]);
    paintMsgs(c, 'keep');
  } catch (e) { toast(e.message); }
}

function openReport(msg) {
  const m = openModal(`<div class="mcard dm-report">
    <h3 class="dm-r-title">Пожаловаться</h3>
    <p class="dm-r-sub">Модераторы увидят это сообщение и ваш комментарий.</p>
    <p class="ch-quote r">${esc(msg.text)}</p>
    <div class="dm-reasons" role="radiogroup" aria-label="Причина">${REASONS.map(([v, t]) =>
    `<label class="dm-reason"><input type="radio" name="ch-reason" value="${v}"><span>${t}</span></label>`).join('')}</div>
    <label class="dm-r-label" for="ch-r-comment">Комментарий (необязательно)</label>
    <textarea id="ch-r-comment" rows="3" placeholder="Что случилось?"></textarea>
    <div class="error dm-r-err"></div>
    <button class="btn" type="button" data-send disabled>Отправить жалобу</button>
    <button class="btn ghost" type="button" data-x>Отмена</button></div>`, { top: true });
  const sendBtn = m.el.querySelector('[data-send]'), err = m.el.querySelector('.dm-r-err');
  m.el.querySelector('.dm-reasons').onchange = () => { sendBtn.disabled = false; };
  sendBtn.onclick = async () => {
    const reason = m.el.querySelector('input[name="ch-reason"]:checked')?.value; if (!reason) return;
    sendBtn.disabled = true; err.textContent = '';
    try {
      const r = await api('/api/reports', { method: 'POST', body: { kind: 'chat', message_id: msg.id, reason, comment: m.el.querySelector('textarea').value } });
      m.close();
      toast(r.ignored ? 'Жалоба на это сообщение уже отправлена' : 'Жалоба отправлена');
      haptic.ok();
    } catch (e) { err.textContent = e.message; sendBtn.disabled = false; haptic.err(); }
  };
}

/* ---------- Админ ---------- */
async function adminDelete(c, msg) {
  try {
    const r = await api('/api/admin/chat/delete', { method: 'POST', body: { message_id: msg.id } });
    toast(r.already ? 'Сообщение уже удалено' : 'Сообщение удалено');
    haptic.ok();
    if (alive(c) && dropMsg(c, msg.id)) paintMsgs(c, 'keep');
  } catch (e) { toast(e.message); }
}

function openMute(userId, u) {
  const m = openModal(`<div class="mcard dm-report ch-mute">
    <h3 class="dm-r-title">Замутить</h3>
    <div class="dm-menu-who">${nickHtml(u)}</div>
    <div class="dm-reasons" role="radiogroup" aria-label="Где">
      <label class="dm-reason"><input type="radio" name="ch-scope" value="chat" checked><span>Только чат</span></label>
      <label class="dm-reason"><input type="radio" name="ch-scope" value="all"><span>Чат и личные</span></label></div>
    <div class="dm-r-label">Срок</div>
    <div class="ch-hours">${MUTE_HOURS.map(([h, t]) => `<button class="btn" type="button" data-h="${h}">${t}</button>`).join('')}</div>
    <div class="error dm-r-err"></div>
    <button class="btn ghost" type="button" data-h="0">Снять мут</button>
    <button class="btn ghost" type="button" data-x>Отмена</button></div>`, { top: true });
  const err = m.el.querySelector('.dm-r-err');
  m.el.querySelector('.ch-mute').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-h]'); if (!b) return;
    const hours = Number(b.dataset.h), scope = m.el.querySelector('input[name="ch-scope"]:checked')?.value || 'chat';
    m.el.querySelectorAll('[data-h]').forEach((x) => { x.disabled = true; });
    err.textContent = '';
    try {
      const r = await api('/api/admin/chat/mute', { method: 'POST', body: { user_id: Number(userId), hours, scope } });
      m.close();
      toast(hours ? `Ограничен до ${untilText(r.until)}` : 'Мут снят');
      haptic.ok();
    } catch (er) {
      err.textContent = er.message; haptic.err();
      m.el.querySelectorAll('[data-h]').forEach((x) => { x.disabled = false; });
    }
  });
}

function openUserMessages(userId, u) {
  const m = openModal(`<div class="mcard ph ch-umsgs"><div class="ph-head"><button class="ph-back" type="button" data-x>‹ Назад</button><div class="ph-title">Сообщения игрока</div></div>
    <div class="ch-u-who">${nickHtml(u)}<small class="ch-u-mute"></small></div>
    <div class="ch-u-body"><div class="loader">Загрузка…</div></div><div class="ch-u-more"></div></div>`, { cls: 'full' });
  const body = m.el.querySelector('.ch-u-body'), more = m.el.querySelector('.ch-u-more');
  let next = null, first = true;
  const row = (it) => `<div class="ch-u-row${it.deleted ? ' del' : ''}"><time>${esc(dayLabel(it.created_at))}, ${esc(hm(it.created_at))}</time>
    <span>${esc(it.text)}</span>${it.deleted ? '<small>Удалено</small>' : ''}</div>`;
  const load = async () => {
    more.innerHTML = first ? '' : '<div class="loader">Загрузка…</div>';
    try {
      const d = await api(`/api/admin/chat/user/${encodeURIComponent(userId)}${next ? `?before=${encodeURIComponent(next)}` : ''}`);
      if (!m.el.isConnected) return;
      if (first) {
        const mutes = [['Чат', d.chat_muted_until], ['Чат и личные', d.muted_until]].filter(([, t]) => t && new Date(t) > new Date());
        m.el.querySelector('.ch-u-mute').textContent = mutes.length ? mutes.map(([k, t]) => `${k}: мут до ${untilText(t)}`).join(' · ') : 'Без ограничений';
        body.innerHTML = '';
      }
      first = false;
      const items = d.items || [];
      if (!items.length && !body.children.length) body.innerHTML = '<div class="tr-empty"><b>Сообщений нет</b>За последние дни игрок не писал в чат.</div>';
      else body.insertAdjacentHTML('beforeend', items.map(row).join(''));
      next = d.next_before || null;
      more.innerHTML = next ? '<button class="btn ghost" type="button" data-more>Показать ещё</button>' : '';
    } catch (e) {
      if (!m.el.isConnected) return;
      more.innerHTML = `<div class="tr-empty"><b>Не удалось загрузить</b>${esc(e.message)}<button class="btn ghost dm-retry" type="button" data-more>Повторить</button></div>`;
      if (first) body.innerHTML = '';
    }
  };
  more.onclick = (e) => { if (e.target.closest('[data-more]')) load(); };
  load();
}
