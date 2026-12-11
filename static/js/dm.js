/* Личные сообщения (шаг 21, фаза 3): экран «Сообщения» — список диалогов и диалог.
   Вход: иконка в шапке (#messages-btn), плитка «Сообщения» в «Ещё», кнопка «Написать» в профиле игрока
   (событие 'screen' {name: 'dm', user}). Экран — вложенный экран «Ещё» (app.js SCREENS.dm); диалог —
   полноэкранный слой .dm-chat поверх. «Назад» (кнопка экрана и Telegram BackButton): диалог → список → закрыть
   (backDm возвращает true, пока закрыт только диалог). Нижняя навигация скрыта, пока открыт диалог.
   API: GET /api/dm/threads?page=, GET /api/dm/with/{id}?before=|after=&limit=, POST /api/dm/read|send|hide|notify,
   GET /api/dm/summary, GET/POST/DELETE /api/blocks, POST /api/reports (контракт — docs/api.md).
   Бейдж непрочитанных — только из /ws: hello (dm_unread_*) и события dm_message / dm_read (realtime.js),
   плюс ответы /summary и /read; без опроса. Отправка оптимистичная: client_id (uuid) сразу в ленте,
   «отправляется» → сообщение с сервера; без связи — «Не отправлено» и повтор тем же client_id;
   своё сообщение из /ws склеивается по client_id, повторы отбрасываются по id.
   Лимиты (длина, сроки) клиент не задаёт: text_max и причины — из state ответа GET /with. */
import { $, api, esc, tg, toast, haptic, tagChip } from './api.js';
import { avatarSvg, state as profile, setDmCount } from './profile.js';
import { openModal } from './car-view.js';
import { openPlayerProfile } from './player-profile.js';

const D = { box: null, token: 0, list: { items: [], page: 0, pages: 1, loading: false, error: '', token: 0 },
  notify: null, chat: null, unread: { threads: 0, messages: 0 } };
let chatSerial = 0;
const REASONS = [['spam', 'Спам'], ['abuse', 'Оскорбления'], ['scam', 'Мошенничество'], ['other', 'Другое']];
const TEXT_CODES = new Set(['dm_links', 'dm_stop_word', 'dm_repeat', 'dm_text_length', 'dm_text_invalid']);
const STATE_CODES = new Set(['dm_blocked', 'dm_muted', 'dm_unanswered']);
const icon = (id) => `<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#i-${id}"></use></svg>`;
const BACK_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>';
const MENU_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6h.01M12 12h.01M12 18h.01"/></svg>';
const BLOCK_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></svg>';
const FLAG_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 21V4h12l-2.5 4 2.5 4H5"/></svg>';
const SEND_SVG ='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12 20 4l-6 16-3-7-7-1Z"/></svg>';
const myId = () => Number(profile.profile?.telegram_id) || 0;
const avaOf = (u) => avatarSvg(u?.look?.avatar ?? u?.avatar);

/* Ник с VIP и тегом в одну строку: ник обрезается многоточием, VIP и тег не переносятся и не сжимаются */
function nickHtml(u) {
  if (!u?.nickname) return '<span class="dm-nick"><span class="dm-nm gone">Игрок удалён</span></span>';
  return `<span class="dm-nick"><span class="dm-nm">${esc(u.nickname)}</span>${u.vip || u.is_vip ? '<span class="tp-vip">VIP</span>' : ''}${tagChip(u.look)}</span>`;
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
function listTime(iso) {
  if (!iso) return '';
  const d = new Date(iso), now = new Date();
  const label = dayLabel(iso);
  if (label === 'Сегодня') return hm(iso);
  if (label === 'Вчера') return 'вчера';
  return d.toLocaleDateString('ru-RU', d.getFullYear() === now.getFullYear()
    ? { day: 'numeric', month: 'short' } : { day: '2-digit', month: '2-digit', year: '2-digit' });
}
const untilText = (iso) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });

/* ---------- Бейдж непрочитанных (шапка и плитка «Сообщения») ---------- */
export function setDmUnread(c) {
  const m = Number(c?.unread_messages), t = Number(c?.unread_threads);
  if (!Number.isFinite(m)) return;
  D.unread = { threads: Number.isFinite(t) ? t : 0, messages: Math.max(0, m) };
  paintBadge();
}
function paintBadge() {
  const n = D.unread.messages, badge = $('#dm-badge'), btn = $('#messages-btn');
  if (badge) {
    badge.hidden = n <= 0;
    badge.textContent = n > 99 ? '99+' : String(n);
    badge.classList.add('n');
  }
  btn?.setAttribute('aria-label', n > 0 ? `Сообщения, непрочитанных: ${n}` : 'Сообщения');
  if (btn) btn.title = 'Сообщения';
  setDmCount(n);
}

/* ---------- События /ws (realtime.js) ---------- */
export function dmHello(msg) {
  if (msg && 'dm_unread_messages' in msg) setDmUnread({ unread_threads: msg.dm_unread_threads, unread_messages: msg.dm_unread_messages });
  if (D.chat?.loaded) resync(D.chat);   // после разрыва /ws догружаем пропущенное (after)
}
export function dmEvent(msg) {
  if (msg?.type === 'dm_read') {
    setDmUnread(msg);
    const it = findThread(msg.user_id);
    if (it && it.unread) { it.unread = 0; paintList(); }
    return;
  }
  if (msg?.type !== 'dm_message' || !msg.message || !msg.user) return;
  setDmUnread(msg);
  const m = msg.message, u = msg.user, mine = Number(m.from_id) === myId();
  const c = D.chat, open = c && Number(c.user.id) === Number(u.id);
  upsertThread(u, m, mine, open);
  if (open) {
    if (addMsg(c, m)) {
      const near = atBottom(c);
      paintMsgs(c, 'auto');
      if (!mine && !near) { c.newCount++; paintNewBtn(c); }
    }
    if (!mine) scheduleRead(c);
  }
}

/* ---------- Экран (app.js SCREENS.dm) ---------- */
export function openDm(box, detail) {
  closeDm();
  D.box = box; D.token++;
  D.list = { items: [], page: 0, pages: 1, loading: false, error: '', token: 0 };
  box.innerHTML = `<section class="dm-screen">
    <header class="dm-head"><h1 class="h1">Сообщения</h1><p class="sub-p">Личная переписка с игроками клуба.</p></header>
    <div class="dm-list" id="dm-list"></div>
    <div class="dm-foot">
      <div class="tr-notify dm-notify"><span><b>Уведомления в Telegram</b><small>О новых сообщениях, когда приложение закрыто</small></span><label class="tr-switch"><input id="dm-notify" type="checkbox" disabled aria-label="Уведомления в Telegram"><i></i></label></div>
      <button class="dm-link" type="button" data-act="blocked"><span>Заблокированные</span>${icon('next')}</button>
    </div>
  </section>`;
  const toggle = $('#dm-notify', box);
  toggle.onchange = () => updateNotify(toggle);
  box.onclick = (e) => {
    const row = e.target.closest('.dm-row');
    if (row) { const it = findThread(row.dataset.uid); if (it) openThread(it); return; }
    const act = e.target.closest('[data-act]')?.dataset.act;
    if (act === 'more') loadList(false);
    else if (act === 'retry') loadList(true);
    else if (act === 'blocked') openBlocked();
  };
  loadList(true);
  loadSummary();
  if (detail?.user?.id) openChat(detail.user);
}
export function closeDm() {
  closeChat();
  D.box = null; D.token++;
}
/* «Назад»: true — закрыт диалог (экран остаётся), false — пора закрывать экран */
export function backDm() {
  if (D.chat) { closeChat(); return true; }
  return false;
}

async function loadSummary() {
  const token = D.token;
  try {
    const s = await api('/api/dm/summary');
    if (token !== D.token) return;
    setDmUnread(s);
    D.notify = s.notify_dm !== false;
    const t = D.box && $('#dm-notify', D.box);
    if (t) { t.checked = D.notify; t.disabled = false; }
  } catch { /* переключатель останется неактивным */ }
}

async function updateNotify(input) {
  input.disabled = true;
  try {
    const d = await api('/api/dm/notify', { method: 'POST', body: { enabled: input.checked } });
    D.notify = d.notify_dm !== false;
    if (input.isConnected) input.checked = D.notify;
    toast(D.notify ? 'Уведомления включены' : 'Уведомления выключены');
  } catch (e) {
    if (input.isConnected) input.checked = !input.checked;
    toast(e.message);
  } finally { if (input.isConnected) input.disabled = false; }
}

/* ---------- Список диалогов ---------- */
const findThread = (id) => D.list.items.find((t) => Number(t.user.id) === Number(id));

async function loadList(reset) {
  const L = D.list;
  if (L.loading && !reset) return;
  const token = ++L.token, screen = D.token;
  if (reset) { L.items = []; L.page = 0; L.pages = 1; }
  L.loading = true; L.error = '';
  paintList();
  try {
    const d = await api(`/api/dm/threads?page=${L.page + 1}`);
    if (token !== L.token || screen !== D.token) return;
    const seen = new Set(L.items.map((t) => Number(t.user.id)));
    for (const it of d.items || []) if (!seen.has(Number(it.user?.id))) L.items.push(it);
    L.page = d.page || L.page + 1; L.pages = d.pages || 1;
  } catch (e) {
    if (token !== L.token || screen !== D.token) return;
    L.error = e.message;
  } finally {
    if (token === L.token) { L.loading = false; paintList(); }
  }
}

function rowHtml(t) {
  const u = t.user || {}, unread = Number(t.unread) || 0;
  const mine = Number(t.last_from) === myId();
  const prev = t.expired ? '<span class="dm-prev gone">Сообщения удалены</span>'
    : `<span class="dm-prev">${mine ? '<b>Вы:</b> ' : ''}${esc(t.last_text || '')}</span>`;
  return `<button class="dm-row${unread ? ' unread' : ''}" type="button" data-uid="${esc(u.id)}">
    <span class="dm-ava">${avaOf(u)}</span>
    <span class="dm-mid"><span class="dm-line">${nickHtml(u)}<time>${esc(listTime(t.last_at))}</time></span>
      <span class="dm-line">${prev}${unread ? `<span class="dm-cnt">${unread > 99 ? '99+' : unread}</span>` : ''}</span></span>
  </button>`;
}

function paintList() {
  const el = D.box && $('#dm-list', D.box); if (!el) return;
  const L = D.list;
  if (!L.items.length) {
    if (L.loading) { el.innerHTML = `<div class="dm-sk">${'<i><b></b><s></s><s></s></i>'.repeat(5)}</div>`; return; }
    if (L.error) { el.innerHTML = `<div class="tr-empty"><b>Не удалось загрузить</b>${esc(L.error)}<button class="btn ghost dm-retry" data-act="retry">Повторить</button></div>`; return; }
    el.innerHTML = `<div class="tr-empty dm-empty">${icon('chat')}<b>Сообщений пока нет</b>Откройте профиль игрока и нажмите «Написать».</div>`;
    return;
  }
  const more = L.page < L.pages || L.loading || L.error;
  el.innerHTML = L.items.map(rowHtml).join('') + (more ? `<div class="dm-more">${L.error
    ? `<span>${esc(L.error)}</span><button class="btn ghost" data-act="more">Повторить</button>`
    : `<button class="btn ghost" data-act="more"${L.loading ? ' disabled' : ''}>${L.loading ? 'Загрузка…' : 'Показать ещё'}</button>`}</div>` : '');
}

function upsertThread(u, m, mine, open) {
  if (!D.box) return;
  const L = D.list;
  let it = findThread(u.id);
  if (it) L.items.splice(L.items.indexOf(it), 1);
  else it = { user: u, unread: 0 };
  Object.assign(it, { user: { ...it.user, ...u }, last_text: m.text, last_from: m.from_id, last_at: m.created_at, expired: false });
  if (!mine && !open) it.unread = (Number(it.unread) || 0) + 1;
  if (open) it.unread = 0;
  L.items.unshift(it);
  paintList();
}

function openThread(t) {
  if (!t.user?.nickname) { deletedDialog(t); return; }
  openChat(t.user);
}

/* Профиль собеседника удалён: открыть переписку нельзя, можно убрать её из списка */
function deletedDialog(t) {
  const m = openModal(`<div class="mcard pp-dlg dm-dlg"><p class="pc-why"><b>Игрок удалил профиль</b><br>Написать ему больше нельзя.</p>
    <button class="btn" data-hide>Скрыть диалог</button><button class="btn ghost" data-x>Закрыть</button></div>`, { top: true });
  m.el.querySelector('[data-hide]').onclick = async (e) => {
    e.target.disabled = true;
    try {
      await api('/api/dm/hide', { method: 'POST', body: { user_id: t.user.id } });
      m.close(); dropThread(t.user.id); toast('Диалог скрыт');
    } catch (err) { e.target.disabled = false; toast(err.message); }
  };
}
function dropThread(id) {
  const it = findThread(id);
  if (it) { D.list.items.splice(D.list.items.indexOf(it), 1); paintList(); }
}

/* ---------- Диалог ---------- */
const aliveChat = (c) => D.chat === c && c.el?.isConnected;

function cmpMsg(a, b) {
  if (!!a.pending !== !!b.pending) return a.pending ? 1 : -1;
  if (a.pending) return 0;
  const [am, ai] = String(a.cursor).split('_'), [bm, bi] = String(b.cursor).split('_');
  return (Number(am) - Number(bm)) || (ai < bi ? -1 : ai > bi ? 1 : 0);
}
/* Сообщение с сервера: повтор по id отбрасывается, своё ожидающее (тот же client_id) заменяется */
function addMsg(c, m) {
  if (!m?.id || c.ids.has(m.id)) return false;
  c.ids.add(m.id);
  const p = m.client_id ? c.msgs.find((x) => x.pending && x.client_id === m.client_id) : null;
  if (p) { Object.assign(p, m); delete p.pending; delete p.status; }
  else c.msgs.push({ ...m });
  c.msgs.sort(cmpMsg);
  return true;
}
const lastCursor = (c) => { for (let i = c.msgs.length - 1; i >= 0; i--) if (!c.msgs[i].pending) return c.msgs[i].cursor; return null; };

function openChat(user) {
  closeChat();
  const c = { user, token: ++chatSerial, msgs: [], ids: new Set(), nextBefore: null, state: null, loaded: false,
    loadingOld: false, newCount: 0, stick: true, error: '', readTimer: 0 };
  D.chat = c;
  const el = document.createElement('div');
  el.className = 'dm-chat';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Диалог');
  el.innerHTML = `<header class="dm-ch-head">
      <button class="dm-ch-back" type="button" data-act="back" aria-label="Назад">${BACK_SVG}</button>
      <button class="dm-ch-who" type="button" data-act="profile"></button>
      <button class="dm-ch-menu" type="button" data-act="menu" aria-label="Меню диалога">${MENU_SVG}</button>
    </header>
    <div class="dm-ch-scroll"><div class="dm-ch-msgs"></div></div>
    <button class="dm-ch-new" type="button" data-act="down" hidden>Новые сообщения ↓</button>
    <footer class="dm-ch-foot"></footer>`;
  document.body.append(el);
  c.el = el; c.scroll = $('.dm-ch-scroll', el);
  document.body.classList.add('dm-chat-open');
  if (tg?.isVersionAtLeast?.('7.7')) { try { tg.disableVerticalSwipes?.(); } catch { /* старый клиент */ } }
  bindViewport(c);
  el.onclick = (e) => onChatClick(c, e);
  c.scroll.addEventListener('scroll', () => onScroll(c), { passive: true });
  c.onVis = () => { if (!document.hidden && c.needRead) scheduleRead(c); };
  document.addEventListener('visibilitychange', c.onVis);
  paintHead(c);
  loadChat(c);
}

function closeChat() {
  const c = D.chat; if (!c) return;
  D.chat = null;
  clearTimeout(c.readTimer);
  c.unbindVV?.();
  document.removeEventListener('visibilitychange', c.onVis);
  c.el?.remove();
  document.body.classList.remove('dm-chat-open');
  if (tg?.isVersionAtLeast?.('7.7')) { try { tg.enableVerticalSwipes?.(); } catch { /* старый клиент */ } }
  paintList();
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

function paintHead(c) {
  const u = c.user, who = $('.dm-ch-who', c.el);
  who.innerHTML = `<span class="dm-ava sm">${avaOf(u)}</span><span class="dm-ch-id">${nickHtml(u)}${u.level != null ? `<small>Уровень ${esc(u.level)}</small>` : ''}</span>`;
  who.setAttribute('aria-label', u.nickname ? `Профиль игрока ${u.nickname}` : 'Игрок удалён');
}

async function loadChat(c) {
  c.error = '';
  paintMsgs(c, 'bottom');
  try {
    const r = await api(`/api/dm/with/${encodeURIComponent(c.user.id)}`);
    if (!aliveChat(c)) return;
    applyDialog(c, r, false);
    c.loaded = true;
    paintHead(c); paintFoot(c); paintMsgs(c, 'bottom');
    const it = findThread(c.user.id); if (it) it.unread = 0;
    markRead(c);   // при открытии: POST /read (ответ даёт счётчики для бейджа)
  } catch (e) {
    if (!aliveChat(c)) return;
    c.error = e.message; paintMsgs(c, 'bottom'); paintFoot(c);
  }
}

function applyDialog(c, r, isAfter) {
  if (r.user) c.user = { ...c.user, ...r.user };
  if (r.state) c.state = r.state;
  if (!isAfter) c.nextBefore = r.next_before || null;
  for (const m of [...(r.items || [])].reverse()) addMsg(c, m);
}

/* Догрузка после разрыва /ws или после отказа, меняющего состояние (блок, мут, лимит) */
async function resync(c) {
  if (!aliveChat(c) || c.resyncing) return;
  c.resyncing = true;
  try {
    let added = 0;
    for (let i = 0; i < 5; i++) {
      const cur = lastCursor(c);
      const r = await api(`/api/dm/with/${encodeURIComponent(c.user.id)}${cur ? `?after=${encodeURIComponent(cur)}` : ''}`);
      if (!aliveChat(c)) return;
      const before = c.ids.size;
      applyDialog(c, r, !!cur);
      added += c.ids.size - before;
      if (!cur || !r.has_more_after) break;
    }
    paintHead(c); paintFoot(c); paintMsgs(c, 'auto');
    if (added) markRead(c);
  } catch { /* следующее событие или открытие диалога догрузит */ }
  finally { c.resyncing = false; }
}

async function loadOlder(c) {
  if (!c.nextBefore || c.loadingOld || !c.loaded) return;
  c.loadingOld = true; paintMsgs(c, 'keep');
  try {
    const r = await api(`/api/dm/with/${encodeURIComponent(c.user.id)}?before=${encodeURIComponent(c.nextBefore)}`);
    if (!aliveChat(c)) return;
    c.nextBefore = r.next_before || null;
    for (const m of r.items || []) addMsg(c, m);
  } catch (e) { if (aliveChat(c)) toast(e.message); }
  finally {
    c.loadingOld = false;
    if (aliveChat(c)) paintMsgs(c, 'keep');
  }
}

function markRead(c) {
  clearTimeout(c.readTimer);
  if (document.hidden) { c.needRead = true; return; }
  c.needRead = false;
  api('/api/dm/read', { method: 'POST', body: { user_id: c.user.id } })
    .then((r) => setDmUnread(r)).catch(() => { /* прочитается при следующем открытии */ });
}
/* Пока диалог открыт, новые входящие читаются (с небольшой задержкой, пачкой) */
function scheduleRead(c) {
  clearTimeout(c.readTimer);
  c.readTimer = setTimeout(() => { if (aliveChat(c)) markRead(c); }, 400);
}

const atBottom = (c) => c.scroll.scrollHeight - c.scroll.scrollTop - c.scroll.clientHeight < 80;
function onScroll(c) {
  c.stick = atBottom(c);
  if (c.stick && c.newCount) { c.newCount = 0; paintNewBtn(c); }
  if (c.scroll.scrollTop < 160) loadOlder(c);
}
function paintNewBtn(c) {
  c.el.style.setProperty('--dm-foot-h', `${$('.dm-ch-foot', c.el).offsetHeight}px`);   // кнопка над полем ввода любой высоты
  $('.dm-ch-new', c.el).hidden = !c.newCount;
}

function msgHtml(m, me) {
  const mine = m.pending || Number(m.from_id) === me;
  const st = m.status === 'failed' ? '<span class="dm-st fail">Не отправлено</span>'
    : m.pending ? '<span class="dm-st">отправляется…</span>' : '';
  return `<div class="dm-msg ${mine ? 'me' : 'them'}${m.pending ? ` ${m.status === 'failed' ? 'failed' : 'sending'}` : ''}" data-cid="${esc(m.client_id || '')}">
    <div class="dm-bub"><span class="dm-txt">${esc(m.text)}</span><span class="dm-meta">${st}<time>${esc(hm(m.created_at))}</time></span></div>
    ${m.status === 'failed' ? `<button class="dm-retry-msg" type="button" data-act="resend" data-cid="${esc(m.client_id)}">Повторить</button>` : ''}
  </div>`;
}

/* mode: bottom — прокрутить вниз; keep — сохранить место (подгрузка старых сверху без сдвига);
   auto — если игрок был внизу, остаться внизу, иначе не двигать */
function paintMsgs(c, mode) {
  const sc = c.scroll, box = $('.dm-ch-msgs', c.el);
  const fromBottom = sc.scrollHeight - sc.scrollTop - sc.clientHeight;
  const near = fromBottom < 80;
  let html = '';
  if (c.error && !c.msgs.length) {
    html = `<div class="tr-empty dm-ch-err"><b>Не удалось открыть диалог</b>${esc(c.error)}<button class="btn ghost" data-act="reload">Повторить</button></div>`;
  } else if (!c.loaded && !c.msgs.length) {
    html = `<div class="dm-ch-sk">${['them', 'me', 'them', 'me', 'me'].map((s) => `<i class="${s}"></i>`).join('')}</div>`;
  } else {
    if (c.loadingOld) html += '<div class="dm-ch-note">Загрузка…</div>';
    else if (!c.nextBefore && c.msgs.length) html += '<div class="dm-ch-note">Начало переписки</div>';
    if (!c.msgs.length) html += `<div class="dm-ch-hello">${icon('chat')}<span>Сообщений пока нет. Напишите первым.</span></div>`;
    let last = '';
    const me = myId();
    for (const m of c.msgs) {
      const k = dayKey(m.created_at);
      if (k !== last) { html += `<div class="dm-day"><span>${esc(dayLabel(m.created_at))}</span></div>`; last = k; }
      html += msgHtml(m, me);
    }
  }
  box.innerHTML = html;
  if (mode === 'bottom' || (mode === 'auto' && near)) sc.scrollTop = sc.scrollHeight;
  else if (mode === 'keep') sc.scrollTop = sc.scrollHeight - sc.clientHeight - fromBottom;
  c.stick = atBottom(c);
}

/* Низ диалога: поле ввода или плашка с причиной, почему писать нельзя */
function paintFoot(c) {
  const foot = $('.dm-ch-foot', c.el), s = c.state;
  if (!c.loaded || !s) { foot.innerHTML = ''; return; }
  if (!s.can_send) {
    const plate = {
      blocked_by_me: '<b>Вы заблокировали игрока</b><button class="btn ghost" type="button" data-act="unblock">Разблокировать</button>',
      dm_blocked: '<b>Нельзя написать этому игроку</b>',
      dm_muted: `<b>Вы ограничены до ${esc(s.muted_until ? untilText(s.muted_until) : '…')}</b><small>Писать сообщения пока нельзя.</small>`,
      dm_unanswered: '<b>Дождитесь ответа</b><small>Собеседник ещё не ответил на ваши сообщения.</small>',
    }[s.reason] || '<b>Писать сейчас нельзя</b>';
    const keep = $('textarea', foot)?.value;
    if (keep) c.draft = keep;
    foot.innerHTML = `<div class="dm-plate ${esc(s.reason || '')}">${plate}</div>`;
    return;
  }
  if ($('.dm-comp', foot)) { updateCounter(c); return; }
  foot.innerHTML = `<div class="dm-err" hidden></div>
    <div class="dm-comp"><textarea rows="1" placeholder="Сообщение" aria-label="Сообщение" enterkeyhint="send"></textarea>
      <button class="dm-send" type="button" data-act="send" aria-label="Отправить" disabled>${SEND_SVG}</button></div>
    <div class="dm-count" hidden></div>`;
  const ta = $('textarea', foot);
  if (c.draft) { ta.value = c.draft; c.draft = ''; }
  /* Сервер не принимает переносы строк (управляющие символы, services/moderation.py): Enter отправляет,
     вставленные переносы становятся пробелами; поле растёт за счёт переноса длинного текста */
  ta.addEventListener('input', () => {
    if (/[\r\n]/.test(ta.value)) {
      const pos = ta.selectionStart;
      ta.value = ta.value.replace(/\r\n?|\n/g, ' ');
      ta.setSelectionRange(pos, pos);
    }
    grow(ta); setErr(c, ''); updateCounter(c);
  });
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); send(c); } });
  ta.addEventListener('focus', () => { if (c.stick) setTimeout(() => { c.scroll.scrollTop = c.scroll.scrollHeight; }, 250); });
  grow(ta); updateCounter(c);
}
/* Поле растёт до 5 строк (max-height в dm.css), дальше прокручивается само */
function grow(ta) {
  const stick = D.chat?.stick;
  ta.style.height = 'auto';
  ta.style.height = `${ta.scrollHeight + ta.offsetHeight - ta.clientHeight}px`;   // + рамка (box-sizing: border-box)
  if (stick && D.chat) D.chat.scroll.scrollTop = D.chat.scroll.scrollHeight;
}
function updateCounter(c) {
  const foot = $('.dm-ch-foot', c.el), ta = $('textarea', foot); if (!ta) return;
  const max = Number(c.state?.text_max) || 0, len = ta.value.trim().length;
  const cnt = $('.dm-count', foot), over = max && len > max;
  cnt.hidden = !max || len < max * 0.8;
  cnt.textContent = `${len} / ${max}`;
  cnt.classList.toggle('over', !!over);
  $('.dm-send', foot).disabled = !len || !!over;
}
function setErr(c, text) {
  const el = $('.dm-ch-foot .dm-err', c.el); if (!el) return;
  el.textContent = text; el.hidden = !text;
}
/* Отказ сервера: набранный текст возвращается в поле (или в черновик, если поле сменилось плашкой) */
function restoreText(c, text) {
  const ta = $('.dm-ch-foot textarea', c.el);
  if (ta) {
    if (!ta.value.trim()) ta.value = text;
    grow(ta); updateCounter(c);
  } else if (!c.draft) c.draft = text;
}

async function send(c, retry = null) {
  if (!aliveChat(c) || !c.state?.can_send && !retry) return;
  let p = retry;
  if (!p) {
    const ta = $('.dm-ch-foot textarea', c.el); if (!ta) return;
    const text = ta.value.replace(/\r\n?|\n/g, ' ').trim(), max = Number(c.state?.text_max) || Infinity;
    if (!text || text.length > max) return;
    p = { client_id: uuid(), text, from_id: myId(), created_at: new Date().toISOString(), pending: true, status: 'sending' };
    c.msgs.push(p);
    ta.value = ''; grow(ta); updateCounter(c); setErr(c, '');
    ta.focus();
    paintMsgs(c, 'bottom');
  } else {
    p.status = 'sending';
    paintMsgs(c, 'auto');
  }
  haptic.tap();
  try {
    const r = await api('/api/dm/send', { method: 'POST', body: { to_id: c.user.id, text: p.text, client_id: p.client_id } });
    if (!aliveChat(c)) return;
    addMsg(c, r.message);
    paintMsgs(c, 'auto');
    upsertThread(c.user, r.message, true, true);
  } catch (e) {
    if (!aliveChat(c)) return;
    sendFailed(c, p, e);
  }
}

function sendFailed(c, p, e) {
  if (!e.code && (!e.status || e.status >= 500)) {   // нет связи или сбой сервера: можно повторить тем же client_id
    p.status = 'failed'; paintMsgs(c, 'auto'); haptic.err();
    return;
  }
  c.msgs = c.msgs.filter((x) => x !== p);
  paintMsgs(c, 'auto');
  restoreText(c, p.text);
  haptic.err();
  if (e.code === 'dm_rate') toast(e.message);
  else if (TEXT_CODES.has(e.code)) setErr(c, e.message);
  else if (e.code === 'dm_new_threads_limit') setErr(c, 'Лимит новых диалогов на сегодня');
  else if (STATE_CODES.has(e.code)) {
    if (e.code === 'dm_muted' && c.state) c.state = { ...c.state, can_send: false, reason: 'dm_muted', muted_until: e.data?.until || c.state.muted_until };
    else if (e.code === 'dm_unanswered' && c.state) c.state = { ...c.state, can_send: false, reason: 'dm_unanswered', unanswered_left: 0 };
    paintFoot(c);
    resync(c);   // точное состояние (кто кого заблокировал) — с сервера
  } else toast(e.message);
}

function onChatClick(c, e) {
  const actEl = e.target.closest('[data-act]'); if (!actEl) return;
  const act = actEl.dataset.act;
  if (act === 'back') closeChat();
  else if (act === 'profile') { if (c.user?.nickname) openPlayerProfile(c.user.id); }
  else if (act === 'menu') openMenu(c);
  else if (act === 'send') send(c);
  else if (act === 'resend') { const p = c.msgs.find((x) => x.pending && x.client_id === actEl.dataset.cid); if (p) send(c, p); }
  else if (act === 'down') { c.scroll.scrollTo({ top: c.scroll.scrollHeight, behavior: 'smooth' }); c.newCount = 0; paintNewBtn(c); }
  else if (act === 'unblock') setBlock(c, false, actEl);
  else if (act === 'reload') loadChat(c);
}

/* ---------- Меню диалога ---------- */
function openMenu(c) {
  const by = !!c.state?.blocked_by_me, has = c.user?.nickname;
  const m = openModal(`<div class="mcard dm-menu" role="menu">
    <div class="dm-menu-who">${nickHtml(c.user)}</div>
    ${has ? `<button class="dm-mi" type="button" data-m="profile">${icon('friends')}<span>Профиль игрока</span></button>` : ''}
    <button class="dm-mi" type="button" data-m="${by ? 'unblock' : 'block'}">${BLOCK_SVG}<span>${by ? 'Разблокировать' : 'Заблокировать'}</span></button>
    <button class="dm-mi" type="button" data-m="report">${FLAG_SVG}<span>Пожаловаться</span></button>
    <button class="dm-mi danger" type="button" data-m="hide">${icon('trash')}<span>Скрыть диалог</span></button>
    <button class="btn ghost" type="button" data-x>Отмена</button></div>`, { top: true, cls: 'dm-sheet' });
  m.el.querySelector('.dm-menu').onclick = (e) => {
    const k = e.target.closest('[data-m]')?.dataset.m; if (!k) return;
    m.close();
    if (k === 'profile') openPlayerProfile(c.user.id);
    else if (k === 'block') confirmDlg('Заблокировать игрока?', 'Он не сможет писать вам и предлагать обмены, активные обмены между вами отменятся. Разблокировать можно в любой момент.', 'Заблокировать')
      .then((ok) => ok && setBlock(c, true));
    else if (k === 'unblock') setBlock(c, false);
    else if (k === 'report') openReport(c);
    else if (k === 'hide') confirmDlg('Скрыть диалог?', 'Он пропадёт из списка. Если вы или собеседник напишете снова, диалог вернётся.', 'Скрыть')
      .then((ok) => ok && hideChat(c));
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

async function setBlock(c, on, btn = null) {
  if (btn) btn.disabled = true;
  try {
    if (on) await api('/api/blocks', { method: 'POST', body: { user_id: c.user.id } });
    else await api(`/api/blocks/${encodeURIComponent(c.user.id)}`, { method: 'DELETE' });
    toast(on ? 'Игрок заблокирован' : 'Игрок разблокирован');
    haptic.ok();
    if (aliveChat(c)) resync(c);
  } catch (e) {
    toast(e.message);
    if (btn?.isConnected) btn.disabled = false;
  }
}

async function hideChat(c) {
  try {
    await api('/api/dm/hide', { method: 'POST', body: { user_id: c.user.id } });
    const id = c.user.id;
    if (D.chat === c) closeChat();
    dropThread(id);
    toast('Диалог скрыт');
  } catch (e) { toast(e.message); }
}

function openReport(c) {
  const m = openModal(`<div class="mcard dm-report">
    <h3 class="dm-r-title">Пожаловаться</h3>
    <p class="dm-r-sub">Вместе с жалобой модераторы увидят последние сообщения этого диалога.</p>
    <div class="dm-reasons" role="radiogroup" aria-label="Причина">${REASONS.map(([v, t]) =>
    `<label class="dm-reason"><input type="radio" name="dm-reason" value="${v}"><span>${t}</span></label>`).join('')}</div>
    <label class="dm-r-label" for="dm-r-comment">Комментарий (необязательно)</label>
    <textarea id="dm-r-comment" rows="3" placeholder="Что случилось?"></textarea>
    <div class="error dm-r-err"></div>
    <button class="btn" type="button" data-send disabled>Отправить жалобу</button>
    <button class="btn ghost" type="button" data-x>Отмена</button></div>`, { top: true });
  const sendBtn = m.el.querySelector('[data-send]'), err = m.el.querySelector('.dm-r-err');
  m.el.querySelector('.dm-reasons').onchange = () => { sendBtn.disabled = false; };
  sendBtn.onclick = async () => {
    const reason = m.el.querySelector('input[name="dm-reason"]:checked')?.value; if (!reason) return;
    sendBtn.disabled = true; err.textContent = '';
    try {
      const r = await api('/api/reports', { method: 'POST', body: { user_id: c.user.id, kind: 'dm', reason, comment: m.el.querySelector('textarea').value } });
      m.close();
      toast(r.ignored ? 'Жалоба на этот диалог уже отправлена' : 'Жалоба отправлена');
      haptic.ok();
    } catch (e) { err.textContent = e.message; sendBtn.disabled = false; haptic.err(); }
  };
}

/* ---------- Заблокированные ---------- */
function openBlocked() {
  const m = openModal(`<div class="mcard ph dm-blocked"><div class="ph-head"><button class="ph-back" type="button" data-x>‹ Назад</button><div class="ph-title">Заблокированные</div></div>
    <div class="dm-bl-body"></div></div>`, { cls: 'full' });
  const body = m.el.querySelector('.dm-bl-body');
  const load = async () => {
    body.innerHTML = `<div class="dm-sk">${'<i><b></b><s></s></i>'.repeat(3)}</div>`;
    try {
      const d = await api('/api/blocks');
      if (!m.el.isConnected) return;
      const items = d.items || [];
      body.innerHTML = items.length ? items.map((u) => `<div class="dm-bl-row" data-uid="${esc(u.id)}"><span class="dm-ava">${avaOf(u)}</span>${nickHtml(u)}
        <button class="btn ghost dm-bl-un" type="button" data-un>Разблокировать</button></div>`).join('')
        : '<div class="tr-empty"><b>Список пуст</b>Вы никого не блокировали.</div>';
    } catch (e) {
      if (m.el.isConnected) body.innerHTML = `<div class="tr-empty"><b>Не удалось загрузить</b>${esc(e.message)}<button class="btn ghost dm-retry" type="button" data-retry>Повторить</button></div>`;
    }
  };
  body.onclick = async (e) => {
    if (e.target.closest('[data-retry]')) { load(); return; }
    const b = e.target.closest('[data-un]'); if (!b) return;
    const row = b.closest('.dm-bl-row'), id = row.dataset.uid;
    b.disabled = true;
    try {
      await api(`/api/blocks/${encodeURIComponent(id)}`, { method: 'DELETE' });
      row.remove();
      toast('Игрок разблокирован');
      if (!body.querySelector('.dm-bl-row')) body.innerHTML = '<div class="tr-empty"><b>Список пуст</b>Вы никого не блокировали.</div>';
      if (D.chat && String(D.chat.user.id) === String(id)) resync(D.chat);
    } catch (err) { b.disabled = false; toast(err.message); }
  };
  load();
}
