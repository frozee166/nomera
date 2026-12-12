/* Экран обменов: список, история, предложения и выбор номеров. */
import { $, api, esc, laurel, nickLink, toast, haptic } from './api.js';
import { RARITY, RARITY_ORDER, badge, renderPlate } from './plate.js';
import { avatarSvg, state as profile, setTradeCount, applySpin } from './profile.js';
import { openPlatePicker } from './plate-picker.js';
import { openModal, hasModals } from './car-view.js';
import { onSync, keepScroll, wsOpen } from './live.js';
import { sfx } from './sound.js';

const STATUSES = ['accepted', 'declined', 'cancelled', 'expired', 'failed'];
const STATUS = {
  pending: ['Ждёт ответа', 'pending'], accepted: ['Принято', 'accepted'],
  declined: ['Отклонено', 'declined'], cancelled: ['Отозвано', 'cancelled'],
  expired: ['Истекло', 'expired'], failed: ['Не выполнено', 'failed'],
};
const PER = 20;
let serial = 0, current = null, badgeTimer = 0;
let tradeQueue = Promise.resolve(), lastTradeRequest = 0, tradeBackoffUntil = 0;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
function tradeApi(path, options) {
  const task = tradeQueue.then(async () => {
    let attempts = 0;
    while (true) {
      const delay = Math.max(0, 250 - (Date.now() - lastTradeRequest), tradeBackoffUntil - Date.now());
      if (delay) await wait(delay);
      try {
        const result = await api(path, options);
        lastTradeRequest = Date.now();
        return result;
      } catch (error) {
        lastTradeRequest = Date.now();
        if (!/Слишком много запросов|Ошибка сервера \(429\)/.test(error.message) || attempts >= 2) throw error;
        attempts++;
        const backoff = 500 * (2 ** (attempts - 1));
        tradeBackoffUntil = Date.now() + backoff;
        await wait(backoff);
      }
    }
  });
  tradeQueue = task.catch(() => {});
  return task;
}
const active = (ctx) => current === ctx && ctx.token === serial && ctx.box?.isConnected;
const activeList = (ctx, token) => active(ctx) && ctx.listToken === token;
const plateId = (p) => p?.id || `${p?.country}:${p?.key || p?.display}`;
const avatar = (id) => avatarSvg(id);
const expText = (n) => {
  const s = Math.max(0, Number(n) || 0), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} ч ${m} мин` : `${m} мин`;
};
const dateText = (s) => s ? new Date(s).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';

export async function refreshTradeSummary() {
  try {
    const d = await tradeApi('/api/trades/summary');
    setTradeCount(d.incoming_pending || 0);
    if (profile.profile && d.notify_trades !== undefined && profile.profile.notify_trades !== d.notify_trades) {
      profile.profile = { ...profile.profile, notify_trades: d.notify_trades };
    }
    return d;
  } catch { return null; }
}

export function initTradeBadge() {
  clearInterval(badgeTimer);
  refreshTradeSummary();
  // Шаг 24: опрос — только запасной путь без /ws; при живом /ws значок ведут trade_incoming/trade_update и hello
  badgeTimer = setInterval(() => { if (!document.hidden && !wsOpen()) refreshTradeSummary(); }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !wsOpen()) refreshTradeSummary(); });
}
// Обмены изменились (новое предложение, ответ, своё действие на другом устройстве): открытый список
// перечитывается, если игрок не составляет предложение и не держит открытое окно
onSync(['trades'], () => {
  const ctx = current;
  if (!ctx || !active(ctx) || ctx.creating || hasModals()) return;
  keepScroll(() => loadPage(ctx, true));
});

export function closeTrades() {
  serial++;
  if (current) { current.obs?.disconnect(); current = null; }
}

export function openTrades(box, prefill = null) {
  closeTrades();
  const ctx = { token: ++serial, listToken: 0, box, obs: null, tab: 'incoming', page: 0, pages: 1, items: [], loading: false, busy: false, feeds: [], seen: new Set(), create: null, prefill: prefill?.player || prefill || null, source: prefill?.source || '',
    prefillWant: Array.isArray(prefill?.want) ? prefill.want : [] };   // шаг 17: номер из профиля игрока сразу в «Вы получите»
  current = ctx;
  box.innerHTML = `<section class="tr-screen">
    <header class="tr-head"><div><h1 class="h1">Обмены</h1><p class="sub-p">Предлагайте номера и лавры другим игрокам.</p></div><button class="btn tr-new" data-act="new">Новое предложение</button></header>
    <div class="tr-notify"><span><b>Уведомления об обменах в Telegram</b><small>Сообщать о новых предложениях</small></span><label class="tr-switch"><input id="tr-notify" type="checkbox"><i></i></label></div>
    <nav class="tr-tabs"><button data-tab="incoming" class="on">Входящие</button><button data-tab="outgoing">Исходящие</button><button data-tab="history">История</button></nav>
    <div class="tr-body" id="tr-body"><div class="tr-skeleton">${skeletons()}</div></div>
    <div id="tr-more"></div>
  </section>`;
  const toggle = $('#tr-notify', box);
  toggle.checked = profile.profile?.notify_trades !== false;
  toggle.onchange = () => updateNotify(ctx, toggle);
  box.onclick = (e) => {
    const tab = e.target.closest('[data-tab]');
    if (tab) { ctx.tab = tab.dataset.tab; ctx.items = []; ctx.page = 0; ctx.pages = 1; ctx.seen.clear(); box.querySelectorAll('.tr-tabs button').forEach((b) => b.classList.toggle('on', b === tab)); return loadPage(ctx, true); }
    if (e.target.closest('[data-act="new"]')) return beginCreate(ctx, ctx.prefill);
    const open = e.target.closest('[data-trade]');
    if (open) { const item = ctx.items.find((x) => x.id === open.dataset.trade); if (item) showTrade(ctx, item); }
    if (e.target.closest('[data-act="more"]')) loadPage(ctx, false);
    if (e.target.closest('[data-act="retry"]')) loadPage(ctx, true);
    if (e.target.closest('[data-act="player-again"]')) renderCreate(ctx, 1);
  };
  refreshTradeSummary();
  if (ctx.prefill?.id) beginCreate(ctx, ctx.prefill);
  else loadPage(ctx, true);
}

function skeletons() { return Array.from({ length: 3 }, () => '<div class="tr-card tr-sk"><i></i><i></i><i></i></div>').join(''); }

async function updateNotify(ctx, input) {
  if (!active(ctx) || ctx.busy) return;
  ctx.busy = true; input.disabled = true;
  try {
    const d = await tradeApi('/api/trades/notify', { method: 'POST', body: { enabled: input.checked } });
    if (!active(ctx)) return;
    if (profile.profile) profile.profile = { ...profile.profile, notify_trades: d.notify_trades };
    toast(d.notify_trades ? 'Уведомления включены' : 'Уведомления выключены');
  } catch (e) { if (active(ctx)) { input.checked = !input.checked; toast(e.message); } }
  finally { ctx.busy = false; if (input.isConnected) input.disabled = false; }
}

async function loadPage(ctx, reset) {
  if (!active(ctx) || (ctx.loading && !reset)) return;
  const request = reset ? ++ctx.listToken : ctx.listToken;
  if (reset) { ctx.loading = false; ctx.creating = false; ctx.obs?.disconnect(); ctx.obs = null; }
  if (!activeList(ctx, request)) return;
  ctx.loading = true;
  const body = $('#tr-body', ctx.box);
  if (reset) {
    ctx.page = 0; ctx.pages = 1; ctx.items = []; ctx.seen.clear();
    body.innerHTML = '<div class="tr-skeleton">' + skeletons() + '</div>';
  }
  try {
    let rows = [];
    if (ctx.tab === 'history') rows = await historyBatch(ctx, request);
    else {
      const d = await tradeApi(`/api/trades/${ctx.tab}?page=${ctx.page + 1}&per_page=${PER}`);
      if (!activeList(ctx, request)) return;
      ctx.page = d.page; ctx.pages = d.pages;
      rows = d.items || [];
    }
    if (!activeList(ctx, request)) return;
    for (const it of rows) if (!ctx.seen.has(it.id)) { ctx.seen.add(it.id); ctx.items.push(it); }
    ctx.items.sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
    body.innerHTML = ctx.items.length ? ctx.items.map((it) => cardHtml(it)).join('') : '<div class="tr-empty"><b>Предложений пока нет</b><span>Здесь появятся ваши предложения обмена.</span></div>';
    const more = $('#tr-more', ctx.box);
    const hasMore = ctx.tab === 'history' ? ctx.feeds.some((f) => f.page < f.pages) : ctx.page < ctx.pages;
    more.innerHTML = hasMore ? '<button class="btn ghost tr-load" data-act="more">Показать ещё</button>' : '';
    if (hasMore) arm(ctx);
  } catch (e) {
    if (activeList(ctx, request)) body.innerHTML = `<div class="tr-empty"><b>Не удалось загрузить</b><span>${esc(e.message)}</span><button class="btn ghost" data-act="retry">Повторить</button></div>`;
  } finally { if (ctx.listToken === request) ctx.loading = false; }
}

async function historyBatch(ctx, request) {
  if (!ctx.feeds.length || ctx.page === 0) {
    ctx.feeds = ['incoming', 'outgoing'].flatMap((direction) => STATUSES.map((status) => ({ direction, status, page: 0, pages: 1 })));
  }
  const rows = [];
  for (const f of ctx.feeds) {
    if (!activeList(ctx, request) || f.page >= f.pages) continue;
    if (!activeList(ctx, request)) return [];
    const d = await tradeApi(`/api/trades/${f.direction}?status=${f.status}&page=${f.page + 1}&per_page=${PER}`);
    if (!activeList(ctx, request)) return [];
    f.page = d.page; f.pages = d.pages; rows.push(...(d.items || []));
  }
  ctx.page++;
  return rows;
}

function arm(ctx) {
  ctx.obs?.disconnect();
  const target = $('#tr-more', ctx.box);
  if (!target || !('IntersectionObserver' in window)) return;
  ctx.obs = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) loadPage(ctx, false); }, { rootMargin: '320px' });
  ctx.obs.observe(target);
}

function statusHtml(it) {
  const [label, cls] = STATUS[it.status] || ['Статус неизвестен', 'failed'];
  return `<span class="tr-status ${cls}">${esc(label)}</span>`;
}
function miniPlates(items) {
  const arr = items || [];
  return `<span class="tr-mini-plates">${arr.slice(0, 3).map((p) => renderPlate(p, 'sm')).join('')}${arr.length > 3 ? `<i>+${arr.length - 3} ещё</i>` : ''}${!arr.length ? '<i>—</i>' : ''}</span>`;
}
function cardHtml(it) {
  return `<button class="tr-card" data-trade="${esc(it.id)}">
    <div class="tr-card-top"><span class="tr-ava">${avatar(it.other?.avatar)}</span><span class="tr-person"><b>${nickLink(it.other?.id, it.other?.nickname || 'Игрок')}</b><small>Уровень ${esc(it.other?.level ?? '—')}</small></span>${statusHtml(it)}</div>
    <div class="tr-pair"><span><small>Отдаёт</small>${miniPlates(it.give)}${it.give_laurels ? `<b class="tr-lau">${laurel()} ${esc(it.give_laurels)}</b>` : ''}</span><span><small>Получает</small>${miniPlates(it.want)}${it.want_laurels ? `<b class="tr-lau">${laurel()} ${esc(it.want_laurels)}</b>` : ''}</span></div>
    <div class="tr-card-foot"><small>${esc(dateText(it.created_at))}</small>${it.status === 'pending' ? `<small>Осталось ${esc(expText(it.expires_in))}</small>` : ''}</div>
  </button>`;
}

function showTrade(ctx, it) {
  const who = esc(it.other?.nickname || 'Игрок');
  const plates = (xs) => (xs || []).length ? xs.map((p) => `<div class="tr-detail-plate">${renderPlate(p, 'md')}${badge(p.rarity)}<span>${esc(p.display)}</span></div>`).join('') : '<p class="tr-none">Номеров нет</p>';
  const role = it.direction === 'incoming';
  const actions = it.status === 'pending' ? (role
    ? '<div class="tr-actions"><button class="btn" data-do="accept">Принять</button><button class="btn ghost" data-do="decline">Отклонить</button></div>'
    : '<div class="tr-actions"><button class="btn ghost" data-do="cancel">Отозвать</button></div>') : '';
  const m = openModal(`<div class="mcard big tr-modal"><button class="mx" data-x aria-label="Закрыть">×</button><div class="mt">Предложение обмена</div>
    <div class="tr-detail-person"><span class="tr-ava">${avatar(it.other?.avatar)}</span><span><b>${nickLink(it.other?.id, it.other?.nickname || 'Игрок')}</b><small>Уровень ${esc(it.other?.level ?? '—')}</small></span>${statusHtml(it)}</div>
    <div class="tr-detail-side"><h3>${role ? 'Вы получите' : 'Вы отдаёте'}</h3><div class="tr-plates">${plates(it.give)}</div><p>${laurel()} Лавры: <b>${esc(it.give_laurels)}</b></p></div>
    <div class="tr-detail-side"><h3>${role ? 'Вы отдаёте' : 'Вы получите'}</h3><div class="tr-plates">${plates(it.want)}</div><p>${laurel()} Лавры: <b>${esc(it.want_laurels)}</b></p></div>
    <p class="tr-exp">Создано ${esc(dateText(it.created_at))}${it.status === 'pending' ? ` · истекает ${esc(dateText(it.expires_at))}` : ''}</p>
    ${it.status === 'failed' && it.fail_reason ? `<p class="tr-fail">${esc(it.fail_reason)}</p>` : ''}${actions}</div>`);
  m.el.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-do]'); if (!btn || btn.disabled) return;
    const action = btn.dataset.do;
    if (action === 'accept' && m.el.dataset.acceptConfirmed !== '1') { confirmAccept(m, it); return; }
    btn.disabled = true;
    try {
      const r = await tradeApi(`/api/trades/${encodeURIComponent(it.id)}/${action}`, { method: 'POST', body: action === 'accept' ? {} : undefined });
      m.close(); haptic.ok();
      if (action === 'accept') sfx.play('success');
      else if (action === 'decline') sfx.play('fail');
      if (r.laurels !== undefined) applySpin({ laurels: r.laurels });
      document.dispatchEvent(new Event('market:changed')); document.dispatchEvent(new Event('plates:changed'));
      toast(action === 'accept' ? 'Обмен принят' : action === 'decline' ? 'Предложение отклонено' : 'Предложение отозвано');
      if (active(ctx)) { ctx.page = 0; ctx.items = []; ctx.feeds = []; ctx.seen.clear(); loadPage(ctx, true); }
      refreshTradeSummary();
    } catch (err) {
      sfx.play('fail'); toast(err.message); haptic.err();
      if (/^(Обмен не состоялся:|Срок предложения истёк\.)/.test(err.message)) {
        m.close();
        if (active(ctx)) { ctx.page = 0; ctx.items = []; ctx.feeds = []; ctx.seen.clear(); loadPage(ctx, true); }
        refreshTradeSummary();
      } else if (btn.isConnected) btn.disabled = false;
    }
  });
}

function confirmAccept(m, it) {
  const c = openModal(`<div class="mcard tr-confirm"><div class="mt">Принять обмен?</div><p>Номера и лавры перейдут между вами и игроком <b>${esc(it.other?.nickname || 'Игрок')}</b>.</p><div class="tr-actions"><button class="btn" data-yes>Подтвердить</button><button class="btn ghost" data-x>Назад</button></div></div>`, { top: true });
  c.el.addEventListener('click', (e) => {
    if (e.target.closest('[data-yes]')) { c.close(); m.el.dataset.acceptConfirmed = '1'; m.el.querySelector('[data-do="accept"]')?.click(); }
  });
}

function beginCreate(ctx, prefill) {
  ctx.creating = true;
  ctx.create = { player: prefill?.id ? prefill : null, want: new Map(), give: new Map(), wantLaurels: 0, giveLaurels: 0, config: null, searchReq: 0, listReq: 0, targetPage: 0, targetPages: 1, targetQ: '', targetRarity: '', sending: false };
  if (ctx.create.player) for (const p of ctx.prefillWant || []) ctx.create.want.set(plateId(p), p);
  ctx.prefillWant = [];
  renderCreate(ctx, ctx.create.player ? 2 : 1);
}

function renderCreate(ctx, step) {
  if (!active(ctx) || !ctx.create) return;
  const c = ctx.create, body = $('#tr-body', ctx.box);
  if (step === 1) {
    body.innerHTML = `<div class="tr-create"><button class="tr-back" data-step="list">‹ К предложениям</button><h2>Новое предложение</h2><p>1. Выберите игрока</p><input class="search" id="tr-player-q" maxlength="16" placeholder="Начните вводить ник" autocomplete="off"><div id="tr-player-results" class="tr-player-results"><div class="tr-empty">Введите минимум 2 символа.</div></div></div>`;
    const input = $('#tr-player-q', body), results = $('#tr-player-results', body); let timer;
    input.oninput = () => { clearTimeout(timer); const val = input.value.trim(), req = ++c.searchReq; timer = setTimeout(async () => {
      if (val.length < 2) { results.innerHTML = '<div class="tr-empty">Введите минимум 2 символа.</div>'; return; }
      results.innerHTML = '<div class="tr-skeleton">' + skeletons() + '</div>';
      try { const d = await api('/api/top/search?q=' + encodeURIComponent(val)); if (!active(ctx) || req !== c.searchReq) return;
        results.innerHTML = (d.items || []).filter((p) => !p.is_me).map((p, i) => `<button class="tr-player" data-player="${i}"><span class="tr-ava">${avatar(p.avatar)}</span><span><b>${esc(p.nickname)}</b><small>Уровень ${esc(p.level)}</small></span></button>`).join('') || '<div class="tr-empty">Игроков не нашли.</div>';
        results._players = (d.items || []).filter((p) => !p.is_me);
      } catch (e) { if (active(ctx) && req === c.searchReq) results.innerHTML = `<div class="tr-empty">${esc(e.message)}</div>`; }
    }, 350); };
    results.onclick = (e) => {
      const b = e.target.closest('[data-player]'); if (!b) return;
      const player = results._players?.[+b.dataset.player]; if (!player) return;
      c.player = player; c.want.clear(); c.targetItems = []; c.targetLoaded = false;
      c.targetPage = 0; c.targetPages = 1; c.targetLoading = false; c.targetQ = ''; c.targetRarity = '';
      c.listReq++;
      renderCreate(ctx, 2);
    };
    body.onclick = (e) => { if (e.target.closest('[data-step="list"]')) { c.player = null; renderList(ctx); } };
    setTimeout(() => input.focus(), 50);
    return;
  }
  if (step === 2) {
    body.innerHTML = `<div class="tr-create"><button class="tr-back" data-step="players">‹ Выбрать игрока</button><h2>Новое предложение</h2><div class="tr-selected-player">${avatar(c.player?.avatar)}<span><b>${esc(c.player?.nickname)}</b><small>Уровень ${esc(c.player?.level ?? '—')}</small></span></div>${ctx.source === 'market' ? '<small class="tr-hint">Номер объявления выставлен на рынок и недоступен для обмена. Выберите другие свободные номера игрока.</small>' : ''}<h3>2. Вы получите</h3><div class="tr-select-bar"><input class="search" id="tr-target-q" placeholder="Поиск по номеру" autocomplete="off"><select id="tr-target-rarity"><option value="">Все редкости</option>${RARITY_ORDER.map((r) => `<option value="${r}" ${c.targetRarity === r ? 'selected' : ''}>${esc(RARITY[r].name)}</option>`).join('')}</select></div><div class="tr-selected-count" id="tr-want-count"></div><div class="tr-target-grid" id="tr-target-grid">${skeletons()}</div><button class="btn ghost" id="tr-target-more">Показать ещё</button><label class="tr-laurel-field">Лавры, которые вы отдаёте <input id="tr-give-lau" type="number" min="0" step="1" value="${esc(c.giveLaurels)}"></label><button class="btn tr-next" data-step="own">Далее: выбрать ваши номера</button></div>`;
    const q = $('#tr-target-q', body), rar = $('#tr-target-rarity', body);
    q.value = c.targetQ;
    let searchTimer;
    q.oninput = () => {
      c.targetQ = q.value;
      c.listReq++; // сразу сделать устаревшим ответ предыдущего фильтра
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadTargetPlates(ctx, true), 350);
    };
    rar.onchange = () => { clearTimeout(searchTimer); c.targetRarity = rar.value; loadTargetPlates(ctx, true); };
    $('#tr-target-more', body).onclick = () => loadTargetPlates(ctx, false);
    $('#tr-give-lau', body).oninput = (e) => { c.giveLaurels = e.target.value; };
    $('#tr-target-grid', body).onclick = (e) => {
      const b = e.target.closest('[data-plate]'); if (!b) return;
      const item = c.targetItems?.[+b.dataset.plate]; if (!item) return;
      const id = plateId(item); c.want.has(id) ? c.want.delete(id) : c.want.size < c.config.max_items_per_side ? c.want.set(id, item) : toast(`Максимум ${c.config.max_items_per_side} номеров`);
      b.classList.toggle('sel', c.want.has(id)); updateCreateCounts(ctx);
    };
    body.onclick = (e) => { if (e.target.closest('[data-step="players"]')) return renderCreate(ctx, 1); if (e.target.closest('[data-step="own"]')) return chooseOwn(ctx); };
    updateCreateCounts(ctx);
    if (c.targetLoaded) renderTargetItems(ctx);
    else if (!c.targetLoading) loadTargetPlates(ctx, true);
    return;
  }
  if (step === 3) {
    body.innerHTML = `<div class="tr-create"><button class="tr-back" data-step="target">‹ Назад</button><h2>Новое предложение</h2><h3>3. Вы отдаёте</h3><p>Выбрано номеров: <b>${c.give.size} / ${esc(c.config.max_items_per_side)}</b></p><div class="tr-own-preview">${[...c.give.values()].map((p) => `<span>${renderPlate(p, 'sm')}</span>`).join('') || '<small>Номера не выбраны</small>'}</div><button class="btn ghost" id="tr-own-pick">${c.give.size ? 'Изменить выбор номеров' : 'Выбрать номера'}</button><label class="tr-laurel-field">Лавры, которые отдаёт выбранный игрок <input id="tr-want-lau" type="number" min="0" step="1" value="${esc(c.wantLaurels)}"></label><button class="btn tr-next" data-step="review">Проверить предложение</button></div>`;
    $('#tr-own-pick', body).onclick = () => chooseOwn(ctx);
    $('#tr-want-lau', body).oninput = (e) => { c.wantLaurels = e.target.value; };
    body.onclick = (e) => { if (e.target.closest('[data-step="target"]')) renderCreate(ctx, 2); if (e.target.closest('[data-step="review"]')) renderCreate(ctx, 4); };
    return;
  }
  if (step === 4) {
    const nMax = c.config.max_items_per_side, maxL = c.config.max_laurels;
    const gl = parseAmount(c.giveLaurels), wl = parseAmount(c.wantLaurels);
    const invalid = (!c.give.size && !c.want.size) ||
      c.give.size > nMax || c.want.size > nMax || gl == null || wl == null || gl > maxL || wl > maxL ||
      (c.player.id === profile.profile?.telegram_id);
    body.innerHTML = `<div class="tr-create"><button class="tr-back" data-step="own">‹ Назад</button><h2>Подтверждение</h2><div class="tr-selected-player">${avatar(c.player.avatar)}<span><b>${esc(c.player.nickname)}</b></span></div><div class="tr-review-grid"><section><h3>Вы отдаёте</h3>${summaryPlates([...c.give.values()])}<p>${laurel()} ${esc(gl ?? (c.giveLaurels || 0))}</p></section><section><h3>Вы получите</h3>${summaryPlates([...c.want.values()])}<p>${laurel()} ${esc(wl ?? (c.wantLaurels || 0))}</p></section></div><div class="tr-client-error" id="tr-create-error">${invalid ? 'Проверьте игрока, номера и суммы лавров.' : ''}</div><button class="btn" id="tr-send" ${invalid ? 'disabled' : ''}>Отправить предложение</button></div>`;
    $('#tr-send', body).onclick = () => sendOffer(ctx);
    body.onclick = (e) => { if (e.target.closest('[data-step="own"]')) renderCreate(ctx, 3); };
  }
}

function summaryPlates(items) { return items.map((p) => `<div class="tr-detail-plate">${renderPlate(p, 'sm')}${badge(p.rarity)}<span>${esc(p.display)}</span></div>`).join('') || '<small>Нет номеров</small>'; }
function parseAmount(x) { if (String(x).trim() === '') return 0; const n = Number(x); return Number.isInteger(n) && n >= 0 ? n : null; }

async function loadTargetPlates(ctx, reset) {
  const c = ctx.create;
  if (!active(ctx) || !c) return;
  if (!c.config) {
    try { await ensureTradeConfig(c); } catch (e) { toast(e.message); return; }
    if (!active(ctx)) return;
  }
  if (reset) { c.targetPage = 0; c.targetPages = 1; c.targetItems = []; c.targetLoaded = false; c.listReq++; }
  else if (c.targetLoading) return;
  if (!reset && c.targetPage >= c.targetPages) return;
  const req = c.listReq; c.targetLoading = true;
  const grid = $('#tr-target-grid', ctx.box); if (!grid) { c.targetLoading = false; return; }
  if (reset) grid.innerHTML = skeletons();
  const p = new URLSearchParams({ page: c.targetPage + 1, per_page: 20 });
  if (c.targetQ.trim()) p.set('q', c.targetQ.trim()); if (c.targetRarity) p.set('rarity', c.targetRarity);
  try {
    const d = await tradeApi(`/api/trades/player/${encodeURIComponent(c.player.id)}/plates?${p}`);
    if (!active(ctx) || req !== c.listReq) return;
    c.targetPage = d.page; c.targetPages = d.pages; c.targetItems = reset ? (d.items || []) : [...(c.targetItems || []), ...(d.items || [])];
    c.targetLoaded = true;
    renderTargetItems(ctx);
    updateCreateCounts(ctx);
  } catch (e) {
    const currentGrid = $('#tr-target-grid', ctx.box);
    if (active(ctx) && req === c.listReq && currentGrid) currentGrid.innerHTML = `<div class="tr-empty">${esc(e.message)}</div>`;
  }
  finally { if (req === c.listReq) c.targetLoading = false; }
}

async function ensureTradeConfig(c) {
  if (c.config) return c.config;
  if (!c.configPromise) {
    c.configPromise = tradeApi('/api/trades/config').then((d) => { c.config = d; return d; }).finally(() => { c.configPromise = null; });
  }
  return c.configPromise;
}

function renderTargetItems(ctx, target = $('#tr-target-grid', ctx.box)) {
  const c = ctx.create;
  if (!target || !c) return;
  target.innerHTML = c.targetItems.map((it, i) => `<button class="tr-target ${c.want.has(plateId(it)) ? 'sel' : ''}" data-plate="${i}"><span>${renderPlate(it, 'sm')}</span>${badge(it.rarity)}<small>${esc(it.display)}</small></button>`).join('') || '<div class="tr-empty">Свободных номеров не найдено.</div>';
  const more = $('#tr-target-more', ctx.box);
  if (more) more.hidden = c.targetPage >= c.targetPages;
}

function updateCreateCounts(ctx) {
  const c = ctx.create, el = $('#tr-want-count', ctx.box); if (!el || !c) return;
  el.textContent = `Выбрано: ${c.want.size} / ${c.config?.max_items_per_side ?? '—'}`;
}

async function chooseOwn(ctx) {
  const c = ctx.create;
  if (!c.config) { try { await ensureTradeConfig(c); } catch (e) { toast(e.message); return; } }
  const selected = await openPlatePicker({ title: 'Вы отдаёте', hint: 'Выберите свободные номера, не выставленные на рынке.', url: '/api/garage/plate-candidates', allRarities: true, rarities: RARITY_ORDER, limit: c.config.max_items_per_side, selected: c.give, selectAll: true });
  if (!active(ctx) || !selected) return;
  c.give = selected;
  renderCreate(ctx, 3);
}

async function sendOffer(ctx) {
  const c = ctx.create, btn = $('#tr-send', ctx.box); if (!active(ctx) || c.sending || !btn) return;
  const gl = parseAmount(c.giveLaurels), wl = parseAmount(c.wantLaurels), error = $('#tr-create-error', ctx.box);
  if (gl == null || wl == null || (!c.give.size && !c.want.size) ||
      c.give.size > c.config.max_items_per_side || c.want.size > c.config.max_items_per_side ||
      gl > c.config.max_laurels || wl > c.config.max_laurels || c.player.id === profile.profile?.telegram_id) {
    error.textContent = 'Предложение должно содержать хотя бы один номер и корректные суммы лавров.'; return;
  }
  c.sending = true; btn.disabled = true;
  try {
    await tradeApi('/api/trades/create', { method: 'POST', body: { to_id: c.player.id, give: [...c.give.keys()], want: [...c.want.keys()], give_laurels: gl, want_laurels: wl } });
    if (!active(ctx)) return;
    toast('Предложение отправлено'); haptic.ok(); ctx.prefill = null; ctx.tab = 'outgoing'; ctx.page = 0; ctx.items = []; ctx.feeds = []; ctx.seen.clear();
    ctx.box.querySelectorAll('.tr-tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === 'outgoing'));
    loadPage(ctx, true); refreshTradeSummary();
  } catch (e) { if (active(ctx)) { error.textContent = e.message; toast(e.message); btn.disabled = false; } }
  finally { c.sending = false; }
}

function renderList(ctx) {
  const body = $('#tr-body', ctx.box); if (!body) return;
  body.innerHTML = '<div class="tr-empty">Возвращаем список…</div>';
  ctx.tab = 'incoming'; ctx.items = []; ctx.page = 0; ctx.feeds = []; ctx.seen.clear();
  ctx.box.querySelectorAll('.tr-tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === 'incoming'));
  loadPage(ctx, true);
}
