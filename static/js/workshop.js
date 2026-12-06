/* Мастерская (часть 5Б.2): рецепты, страна/регион результата, выбор 20 номеров, подтверждение,
   анимация горна и результат. Открывается как экран внутри «Ещё»: openWorkshop(box) / closeWorkshop().
   API: GET /api/workshop/recipes, GET /api/workshop/candidates, POST /api/workshop/craft. */
import { $, api, esc, toast, haptic } from './api.js';
import { COUNTRIES, badge, flag } from './plate.js';
import { burst, emitChanged, hideModal, plateHtml, regionOf, showModal } from './market.js';
import { applySpin } from './profile.js';
import { sfx } from './sound.js';
import { openPlatePicker, closePlatePicker, selectedHtml, removeSelected, fetchAllCandidates, isStaleError, pruneUnavailable } from './plate-picker.js';

const CAND_URL = '/api/workshop/candidates';   // Мастерская остаётся на старом API
const CONFIRM_DELAY = 1500;   // «Крафтить» активна через 1,5 секунды
const FORGE_MIN = 1900;       // анимация горна идёт не короче этого времени

const W = {
  box: null, data: null, rid: null, country: '', region: '',
  sel: new Map(),             // id номера -> номер (порядок выбора сохраняется)
  busy: false, auto: false, odds: null, oddsTried: false,
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rec = () => W.data.recipes.find((r) => r.id === W.rid);
const need = () => rec()?.need ?? 20;
const idOf = (it) => it.id ?? it.plate_id;
const pct = (c) => String(+(c * 100).toFixed(2)).replace('.', ',');
const fmtDt = (iso) => new Date(iso).toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
const vipActive = () => W.data?.vip_until && new Date(W.data.vip_until) > new Date();

/* ---------- Вход / выход ---------- */
export async function openWorkshop(box) {
  closePlatePicker(false);
  Object.assign(W, { box, data: null, rid: null, country: '', region: '', sel: new Map(), busy: false, auto: false });
  box.innerHTML = '<div class="loader">Загрузка…</div>';
  try {
    W.data = await api('/api/workshop/recipes');
  } catch (e) {
    if (W.box !== box) return;
    box.innerHTML = `<div class="empty"><b>Мастерская недоступна</b>${esc(e.message)}<br><button class="btn" id="wk-retry">Повторить</button></div>`;
    $('#wk-retry', box).onclick = () => openWorkshop(box);
    return;
  }
  if (W.box !== box) return;   // экран закрыли, пока шла загрузка
  if (!W.data.recipes.length) { box.innerHTML = '<div class="empty"><b>Рецептов пока нет</b></div>'; return; }
  W.rid = W.data.recipes[0].id;
  W.country = W.data.countries.some((c) => c.code === 'RU') ? 'RU' : (W.data.countries[0]?.code || '');
  buildShell();
  paintAll();
}

export function closeWorkshop() {
  closePlatePicker(false); W.box = null; W.sel = new Map();
}

/* ---------- Каркас ---------- */
function buildShell() {
  W.box.innerHTML = `<div class="wk" id="wk">
    <div class="wk-head">
      <div><h1 class="h1">Мастерская</h1><p class="wk-sub">Двадцать номеров. Одна новая глава коллекции</p></div>
      <div class="wk-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M10 7l3-3 7 7-3 3z"/><path d="M13.5 13.5l-9 8"/></svg></div>
    </div>
    <div class="wk-recipes" id="wk-rcs"></div>
    <div class="card wk-info" id="wk-info"></div>
    <div class="card wk-dest" id="wk-dest"></div>
    <h2 class="wk-h2">Номера для сжигания</h2>
    <button class="btn" id="wk-pick">Выбрать номера</button>
    <div class="wk-acts">
      <button class="btn ghost" id="wk-auto"></button>
      <button class="btn ghost" id="wk-clear">Снять весь выбор</button>
    </div>
    <div class="wk-count" id="wk-count"></div>
    <div class="sgrid" id="wk-grid"></div>
    <div id="wk-empty"></div>
    <div class="wk-cta"><button class="btn" id="wk-check" disabled></button></div>
  </div>`;
  const root = $('#wk');

  $('#wk-rcs').onclick = (e) => {
    const b = e.target.closest('[data-r]'); if (!b || W.busy || b.dataset.r === W.rid) return;
    haptic.sel(); W.rid = b.dataset.r; W.sel.clear();
    paintRecipes(); paintInfo(); paintDest(); paintSel(); paintCount();
  };
  $('#wk-dest').onclick = (e) => {
    if (W.busy) return;
    const c = e.target.closest('[data-c]');
    if (c && c.dataset.c !== W.country) { haptic.sel(); W.country = c.dataset.c; W.region = ''; paintDest(); return; }
    if (e.target.closest('#wk-rnd')) { W.region = ''; const i = $('#wk-reg'); if (i) i.value = ''; paintRnd(); }
  };
  $('#wk-dest').oninput = (e) => {
    if (e.target.id !== 'wk-reg') return;
    W.region = e.target.value.trim(); paintRnd();
  };
  $('#wk-pick').onclick = pickPlates;
  $('#wk-auto').onclick = autoPick;
  $('#wk-clear').onclick = () => { if (W.busy || !W.sel.size) return; W.sel.clear(); paintSel(); paintCount(); haptic.tap(); };
  $('#wk-check').onclick = () => { if (!W.busy && W.sel.size === need()) openConfirm(); };
  $('#wk-grid').onclick = (e) => {   // нажатие на номер убирает его из выбора
    if (W.busy) return;
    if (removeSelected(W.sel, e.target)) { haptic.tap(); paintSel(); paintCount(); }
  };
  root.dataset.ready = '1';
}

function paintAll() { paintRecipes(); paintInfo(); paintDest(); paintSel(); paintCount(); }

/* ---------- Рецепты и описание (всё из API) ---------- */
function paintRecipes() {
  $('#wk-rcs').innerHTML = W.data.recipes.map((r) => {
    const have = W.data.available[r.from] ?? 0;
    return `<button class="wk-rc ${r.id === W.rid ? 'on' : ''} ${have < r.need ? 'low' : ''}" data-r="${esc(r.id)}">
      <span class="wk-rc-r"><b>${r.need}</b>${badge(r.from)}</span>
      <svg viewBox="0 0 24 24"><path d="M12 5v14M6 13l6 6 6-6"/></svg>
      <span class="wk-rc-r"><b>1</b>${r.to ? badge(r.to) : `<span class="wk-vipb">👑 VIP · ${r.vip_days} дн.</span>`}</span>
      <small>У вас: <b>${have}</b> из ${r.need}</small></button>`;
  }).join('');
}

function paintInfo() {
  const r = rec(), d = W.data;
  const win = r.to
    ? `При успехе вы получите один случайный номер выбранной страны (${esc(r.to_name)}).`
    : `При успехе вы получите VIP на ${r.vip_days} дн.${vipActive() ? ' Срок текущего VIP продлится.' : ''}`;
  $('#wk-info').innerHTML = `<p><b>Шанс успеха: ${pct(r.chance ?? d.success_chance)}%.</b> ${win} При неудаче награды не будет. Все ${r.need} выбранных номеров сгорают при любом исходе. Платные эксклюзивы, ставки и номера в сделках недоступны.</p>
    <p>За крафт начисляется ${d.xp_per_craft} XP в любом случае.${vipActive() ? ` VIP активен до ${fmtDt(d.vip_until)}.` : ''}</p>`;
}

/* ---------- Страна и регион результата (только для рецептов с номером) ---------- */
function paintDest() {
  const box = $('#wk-dest'), r = rec();
  box.hidden = !r.to;
  if (!r.to) return;
  const c = W.data.countries.find((x) => x.code === W.country);
  const regs = c?.regions || [];
  box.innerHTML = `<div class="wk-lab">Страна результата</div>
    <div class="cflt" id="wk-cs">${W.data.countries.map((x) =>
    `<button data-c="${esc(x.code)}" class="${x.code === W.country ? 'on' : ''}" title="${esc(x.name)}">${flag(x.code)}${esc(x.code)}</button>`).join('')}</div>
    <div class="wk-lab wk-lab2">Регион результата</div>
    ${regs.length
    ? `<div class="wk-regrow"><button class="wk-rnd" id="wk-rnd">🎲 Случайный</button>
        <input id="wk-reg" list="wk-rl" placeholder="Код региона" maxlength="4" autocomplete="off" spellcheck="false" value="${esc(W.region)}"></div>
        <datalist id="wk-rl">${regs.map((x) => `<option value="${esc(x)}"></option>`).join('')}</datalist>
        <div class="hint">Оставьте «Случайный», если регион не важен. Подходит ли регион, проверит сервер до сжигания.</div>`
    : `<div class="hint">В стране «${esc(COUNTRIES[W.country]?.name ?? W.country)}» нет регионов: номер выпадет случайный.</div>`}`;
  paintRnd();
}
function paintRnd() { $('#wk-rnd')?.classList.toggle('on', !W.region); }

/* ---------- Счётчик и кнопка проверки ---------- */
function paintCount() {
  const r = rec(), n = W.sel.size, av = W.data.available[r.from] ?? 0;
  const el = $('#wk-count');
  el.classList.toggle('full', n === r.need);
  el.innerHTML = `Выбрано <b>${n} / ${r.need}</b> · Доступно: <b>${av}</b>`;
  const b = $('#wk-check');
  b.textContent = `Проверить крафт · ${n} / ${r.need}`;
  b.disabled = n !== r.need || W.busy;
  $('#wk-auto').textContent = `Автовыбор ${r.need}`;
  $('#wk-clear').disabled = !n || W.busy;
}
function lock(on) {
  $('#wk')?.classList.toggle('wk-busy', on);
  document.querySelectorAll('#wk button, #wk input').forEach((el) => { el.disabled = on ? true : el.disabled; });
  if (!on && W.box) { document.querySelectorAll('#wk button, #wk input').forEach((el) => { el.disabled = false; }); paintCount(); }
}

/* ---------- Выбранные номера и окно выбора (общий компонент plate-picker.js) ---------- */
function paintSel() {
  const grid = $('#wk-grid'); if (!grid) return;
  grid.innerHTML = selectedHtml(W.sel);
  $('#wk-empty').innerHTML = W.sel.size ? '' : `<div class="empty slim"><b>Номера не выбраны</b>Нажмите «Выбрать номера» или «Автовыбор». Подойдут ваши номера редкости «${esc(rec().from_name)}», не выставленные на рынок</div>`;
}

async function pickPlates() {
  if (W.busy || W.auto) return;
  const r = rec(), rid = W.rid;
  const res = await openPlatePicker({
    title: 'Номера для крафта',
    hint: `Нужно выбрать ровно ${r.need}. Здесь только ваши номера редкости «${r.from_name}», не выставленные на рынок.`,
    rarities: [r.from], limit: r.need, min: r.need, selected: W.sel,
    countries: W.data.countries, selectAll: true,
    confirmText: (n, lim) => `Готово · ${n} / ${lim}`,
  });
  if (!res || !W.box || !$('#wk') || rid !== W.rid) return;
  W.sel = res; paintSel(); paintCount();
}

/* ---------- Автовыбор: самые «незначительные» номера нужной редкости ----------
   Критерий (из /api/info/odds): обычный регион < «красивый» < столичный; при равенстве — сначала старые. */
async function ensureOdds() {
  if (W.odds || W.oddsTried) return;
  W.oddsTried = true;
  try { W.odds = await api('/api/info/odds'); } catch { /* без данных сортируем только по дате */ }
}
function weight(it) {
  const c = W.odds?.countries?.find((x) => x.code === it.country); if (!c) return 0;
  const reg = it.region ?? regionOf(it.country, it.display);
  return c.capital_regions?.includes(reg) ? 2 : c.beauty_regions?.includes(reg) ? 1 : 0;
}
const fetchAll = async (rarity) => (await fetchAllCandidates(CAND_URL, { rarity })).items;
async function autoPick() {
  if (W.busy || W.auto) return;
  W.auto = true;
  const btn = $('#wk-auto'); btn.disabled = true;
  const rid = W.rid, nd = need();
  try {
    const [all] = await Promise.all([fetchAll(rec().from), ensureOdds()]);
    if (!W.box || rid !== W.rid) return;
    all.sort((a, b) => weight(a) - weight(b) || String(a.created_at).localeCompare(String(b.created_at)));
    W.sel = new Map(all.slice(0, nd).map((it) => [idOf(it), it]));
    paintSel(); paintCount(); haptic.ok();
    toast(all.length < nd ? `Доступно только ${all.length} из ${nd} номеров` : `Выбрано автоматически: ${nd}`);
  } catch (e) { haptic.err(); toast(e.message); }
  finally { W.auto = false; if ($('#wk-auto')) $('#wk-auto').disabled = W.busy; }
}

/* ---------- Подтверждение ---------- */
function destText(r) {
  return r.to
    ? `${esc(r.to_name)} номер · ${flag(W.country)}${esc(W.country)} · ${W.region ? 'регион ' + esc(W.region) : 'случайный регион'}`
    : `VIP на ${r.vip_days} дн.`;
}
function openConfirm() {
  const r = rec(), nd = r.need, first = [...W.sel.values()].slice(0, 3);
  const m = showModal('wk-confirm', `<div class="mcard gold"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Сжечь ${nd} номеров ради шанса ${pct(r.chance ?? W.data.success_chance)}%?</div>
    <p class="ask"><b>Это нельзя отменить.</b></p>
    <div class="wk-three">${first.map((it) => `<div>${plateHtml(it, 'sm')}</div>`).join('')}</div>
    ${nd > first.length ? `<div class="wk-more dim">и ещё ${nd - first.length}</div>` : ''}
    <div class="wk-dst dim">Результат: ${destText(r)}</div>
    <div class="mb2"><button class="btn ghost" data-x>Отмена</button><button class="btn" id="wk-go" disabled>Крафтить</button></div></div>`, false);
  const go = $('#wk-go', m);
  setTimeout(() => { if (go.isConnected && m.classList.contains('show')) go.disabled = false; }, CONFIRM_DELAY);
  go.onclick = () => { if (go.disabled) return; hideModal(m); craft(); };
}

/* ---------- Крафт: горн, запрос, результат ---------- */
const FLAMES = [[60, '0s'], [90, '.15s'], [115, '.05s'], [100, '.3s'], [125, '.1s'], [95, '.25s'], [70, '.2s']];
const forgeHtml = () => `<div class="mcard wk-res">
  <div class="wk-forge"><div class="wk-flames">${FLAMES.map(([h, d]) => `<i style="--h:${h}px;--d:${d}"></i>`).join('')}</div><div class="wk-coal"></div></div>
  <div class="mt">Горн раскаляется…</div><p class="dim">Номера отправляются в огонь</p></div>`;

async function craft() {
  if (W.busy) return;
  const r = rec();
  const body = { recipe: W.rid, plate_ids: [...W.sel.keys()] };
  if (r.to) { body.country = W.country; body.region = W.region.trim() || null; }
  W.busy = true; lock(true); haptic.heavy();
  const rm = showModal('wk-result', forgeHtml(), true);
  try {
    const [res] = await Promise.all([api('/api/workshop/craft', { method: 'POST', body }), sleep(FORGE_MIN)]);
    applySpin(res);          // XP и уровень в шапке и в карточке профиля
    emitChanged();           // склад и рынок помечаются на перезагрузку
    showResult(rm, res);
    refreshAfter();
  } catch (e) {
    hideModal(rm); sfx.play('fail'); haptic.err();
    // Номер успели выставить на рынок или он пропал: убираем такие из выбора, склад обновится
    const gone = isStaleError(e.message) ? await pruneUnavailable(W.sel, () => fetchAllCandidates(CAND_URL, { rarity: r.from })) : [];
    if (gone.length) { if (W.box && $('#wk')) paintSel(); } else toast(e.message);
    refreshCounts();
  } finally { W.busy = false; lock(false); }
}

async function refreshCounts() {
  try { W.data = await api('/api/workshop/recipes'); } catch { return; }
  if (!W.box || !$('#wk')) return;
  paintRecipes(); paintInfo(); paintCount();
}
async function refreshAfter() {
  W.sel.clear();
  await refreshCounts();
  if (W.box && $('#wk')) { paintDest(); paintSel(); paintCount(); }
}

function showResult(m, res) {
  const rw = res.reward, xp = `+${res.gained_xp} XP`;
  if (!res.success || !rw) {
    const em = Array.from({ length: 18 }, (_, i) =>
      `<i class="wk-em" style="--x:${8 + ((i * 53) % 84)}%;--s:${3 + (i % 3)}px;--dx:${((i % 5) - 2) * 14}px;--t:${(2.2 + (i % 4) * 0.5).toFixed(1)}s;--dl:${((i * 0.17) % 1.4).toFixed(2)}s"></i>`).join('');
    m.innerHTML = `<div class="mcard wk-res fail">
      <div class="wk-ashes">${em}</div>
      <div class="wk-t">Не повезло. Номера сгорели</div>
      <p class="dim">Сожжено номеров: ${res.burned_count} · ${xp}</p>
      <div class="wk-rb"><button class="btn" data-x>Попробовать снова</button></div></div>`;
    sfx.play('fail'); haptic.err();
    return;
  }
  let reel, title, meta;
  if (rw.type === 'plate') {
    const p = rw.plate;
    reel = `<div class="reel fx idle r-${esc(p.rarity)}"><i class="flash"></i><div class="row">${plateHtml(p, 'lg')}</div></div>
      <div class="cen">${badge(p.rarity, 'lg')}</div>`;
    title = 'Новый номер в коллекции!';
    meta = `${flag(p.country)}${esc(COUNTRIES[p.country]?.name ?? p.country)}${p.region ? ' · регион ' + esc(p.region) : ''} · ${xp}`
      + (rw.downgraded ? '<br>Выпал номер другой редкости, чем в рецепте.' : '');
    setTimeout(() => burst(p.rarity), 120);
  } else {
    reel = `<div class="reel fx idle r-legendary"><i class="flash"></i><div class="row wk-vipbig">👑 VIP</div></div>`;
    title = `VIP на ${rw.days} дн.`;
    meta = `VIP активен до ${esc(fmtDt(rw.vip_until))} · ${xp}`;
    setTimeout(() => burst('legendary'), 120);
  }
  m.innerHTML = `<div class="mcard wk-res ok">${reel}
    <div class="wk-t">${title}</div><p class="wk-meta">${meta}</p>
    <div class="wk-rb"><button class="btn" data-x>Отлично</button><button class="btn ghost" id="wk-stash">На склад</button></div></div>`;
  sfx.play('success'); sfx.play('coins', { delay: 360 }); haptic.ok();
  $('#wk-stash', m).onclick = () => {
    hideModal(m);
    document.dispatchEvent(new CustomEvent('nav', { detail: 'stash' }));
  };
}
