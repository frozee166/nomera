/* Типы и шансы (часть 5Б.4): редкости и шансы выпадения, страны, правила, мастерская, апгрейдер, рынок.
   Открывается как экран внутри «Ещё»: openOdds(box) / closeOdds(). API: GET /api/info/odds.
   Все числа и тексты правил берутся из ответа API, на клиенте ничего не вычисляется и не хардкодится. */
import { $, api, esc } from './api.js';
import { RARITY, flag, renderPlate } from './plate.js';
import { LAU, fmtNum, regionOf } from './market.js';

const O = { box: null, d: null, country: '' };

const pct = (x) => String(+Number(x).toFixed(4)).replace('.', ',');
const rname = (id) => O.d?.rarities?.find((r) => r.id === id)?.name ?? RARITY[id]?.name ?? id;
const rbadge = (id, lg) => `<span class="badge r-${esc(id)} ${lg ? 'lg' : ''}">${esc(rname(id))}</span>`;
// API отдаёт только display номера; регион для отрисовки выводим из него тем же helper, что и склад
const plate = (country, display) => display
  ? `<span class="pl-w">${renderPlate({ country, display, region: regionOf(country, display) }, 'sm')}</span>`
  : '<span class="dim od-none">нет примера</span>';
const curCountry = () => O.d.countries.find((c) => c.code === O.country);

/* ---------- Вход / выход ---------- */
export async function openOdds(box) {
  Object.assign(O, { box, d: null, country: '' });
  box.innerHTML = '<div class="loader">Загрузка…</div>';
  try {
    O.d = await api('/api/info/odds');
  } catch (e) {
    if (O.box !== box) return;
    box.innerHTML = `<div class="empty"><b>Раздел недоступен</b>${esc(e.message)}<br><button class="btn" id="od-retry">Повторить</button></div>`;
    $('#od-retry', box).onclick = () => openOdds(box);
    return;
  }
  if (O.box !== box) return;   // экран закрыли, пока шла загрузка
  if (!O.d.rarities?.length) { box.innerHTML = '<div class="empty"><b>Данных пока нет</b></div>'; return; }
  O.country = O.d.countries?.[0]?.code || '';
  build();
}

export function closeOdds() { O.box = null; O.d = null; }

/* ---------- Каркас ---------- */
function build() {
  O.box.innerHTML = `<div class="od" id="od">
    <div class="wk-head">
      <div><h1 class="h1">Типы и шансы</h1><p class="wk-sub">Форматы и редкости</p></div>
      <div class="wk-ico" aria-hidden="true"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg></div>
    </div>
    <h2 class="wk-h2">Редкости и шанс выпадения</h2>
    <div class="wk-lab">Страна для примеров</div>
    <div class="cflt" id="od-cs"></div>
    <div class="od-list" id="od-rar"></div>
    <h2 class="wk-h2">Формат страны</h2>
    <div id="od-cty"></div>
    <h2 class="wk-h2">Как определяется редкость</h2>
    <div id="od-rules"></div>
    <h2 class="wk-h2">Мастерская</h2>
    <div class="card od-blk" id="od-wk"></div>
    <h2 class="wk-h2">Апгрейдер</h2>
    <div class="card od-blk" id="od-up"></div>
    <h2 class="wk-h2">Рынок</h2>
    <div class="card od-blk" id="od-mk"></div>
    <p class="od-disc">Игровая валюта не имеет денежной стоимости и не выводится</p>
  </div>`;
  $('#od-cs').onclick = (e) => {
    const b = e.target.closest('[data-c]'); if (!b || b.dataset.c === O.country) return;
    O.country = b.dataset.c; paintTabs(); paintRarities(); paintCountry();
  };
  paintTabs(); paintRarities(); paintCountry(); paintRules(); paintWorkshop(); paintUpgrader(); paintMarket();
}

function paintTabs() {
  $('#od-cs').innerHTML = (O.d.countries || []).map((c) =>
    `<button data-c="${esc(c.code)}" class="${c.code === O.country ? 'on' : ''}" title="${esc(c.name)}">${flag(c.code)}${esc(c.code)}</button>`).join('');
}

/* ---------- 1. Таблица редкостей ---------- */
function paintRarities() {
  const ex = curCountry()?.examples || {};
  $('#od-rar').innerHTML = O.d.rarities.map((r) => {
    const meta = [
      r.upgrade_points != null ? `Очки апгрейда: <b>${esc(r.upgrade_points)}</b>` : '',
      r.score_points != null ? `Очки коллекции: <b>${esc(r.score_points)}</b>` : '',
    ].filter(Boolean).join('<br>');
    return `<div class="od-row r-${esc(r.id)}">
      <div class="od-top">${rbadge(r.id, true)}<b class="od-pct">${pct(r.weight_percent)}%</b></div>
      <div class="od-bar" aria-hidden="true"><i style="width:${Math.min(100, Math.max(0, +r.weight_percent || 0))}%"></i></div>
      <div class="od-bot">${plate(O.country, ex[r.id])}<div class="od-meta">${meta}</div></div></div>`;
  }).join('');
}

/* ---------- 2. Страна ---------- */
function paintCountry() {
  const c = curCountry(), box = $('#od-cty');
  if (!c) { box.innerHTML = '<div class="empty slim"><b>Стран нет</b></div>'; return; }
  const regs = c.has_regions
    ? `${c.region_kind === 'digits' ? 'Цифровой код' : 'Буквенный код'}, всего регионов: <b>${c.regions_count}</b>${c.region_lengths?.length ? `, длина кода: ${esc(c.region_lengths.join(' или '))}` : ''}`
    : 'У этой страны нет регионов';
  const list = (title, arr) => (arr?.length
    ? `<details class="od-det"><summary>${title} <b>${arr.length}</b></summary><div class="od-ab sm">${arr.map((x) => `<i>${esc(x)}</i>`).join('')}</div></details>` : '');
  const lr = c.letter_rules;
  const lrows = lr ? [lr.pair && ['Пара букв', lr.pair], lr.uniform && ['Одинаковые буквы', lr.uniform]].filter(Boolean) : [];
  box.innerHTML = `<div class="card od-c">
    <div class="od-cn">${flag(c.code)}${esc(c.name)}</div>
    <div class="od-k">Формат номера</div>
    <div class="od-mask">${esc(c.format_mask || '—')}</div>
    <div class="hint">0 — цифра, A — буква. Цифр в основной части: ${esc(c.digits)}.</div>
    <div class="od-k">Допустимые буквы</div>
    <div class="od-ab">${(c.alphabet || []).map((l) => `<i>${esc(l)}</i>`).join('')}</div>
    <div class="od-k">Регион</div>
    <div class="od-txt">${regs}</div>
    ${list('Столичные регионы', c.capital_regions)}${list('«Красивые» регионы', c.beauty_regions)}
    ${lrows.length ? `<div class="od-k">Правила по буквам</div>${lrows.map(([t, v]) => `<div class="od-txt"><b>${t}.</b> ${esc(v)}</div>`).join('')}` : ''}
    <div class="od-k">Примеры по редкостям</div>
    <div class="sgrid">${O.d.rarities.map((r) => `<div class="scell r-${esc(r.id)}">${plate(c.code, c.examples?.[r.id])}<span class="im"><span>${rbadge(r.id)}</span></span></div>`).join('')}</div>
  </div>`;
}

/* ---------- 3. Правила редкости ---------- */
function paintRules() {
  $('#od-rules').innerHTML = O.d.rarities.map((r) => `<div class="card od-rule r-${esc(r.id)}">
      ${rbadge(r.id, true)}
      <p class="od-txt">${esc(r.description)}</p>
      ${r.rules?.length ? `<ul>${r.rules.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}</div>`).join('') +
    (O.d.rules_note ? `<p class="od-note">${esc(O.d.rules_note)}</p>` : '');
}

/* ---------- 4. Мастерская ---------- */
function paintWorkshop() {
  const w = O.d.workshop; if (!w) { $('#od-wk').innerHTML = '<div class="dim">Нет данных</div>'; return; }
  const rows = (w.recipes || []).map((r) => `<div class="od-rc">
      <span class="od-rs"><b>${esc(r.need)}</b>${rbadge(r.from)}</span><span class="od-ar">→</span>
      <span class="od-rs"><b>1</b>${r.to ? rbadge(r.to) : `<span class="wk-vipb">👑 VIP · ${esc(r.vip_days)} дн.</span>`}</span>
      <span class="od-ch">${pct(r.chance_percent)}%</span></div>`).join('');
  $('#od-wk').innerHTML = `${rows}
    <div class="od-txt">Номеров на один крафт: <b>${esc(w.plates_per_craft)}</b>. Шанс успеха: <b>${pct(w.success_percent)}%</b>. За крафт начисляется <b>${esc(w.xp_per_craft)}</b> XP.</div>
    ${w.note ? `<p class="od-note">${esc(w.note)}</p>` : ''}`;
}

/* ---------- 4. Апгрейдер ---------- */
function paintUpgrader() {
  const u = O.d.upgrader; if (!u) { $('#od-up').innerHTML = '<div class="dim">Нет данных</div>'; return; }
  const f = u.formula || {};
  const pts = Object.entries(u.points || {}).map(([id, p]) => `<div class="od-pr r-${esc(id)}">${rbadge(id)}<b>${esc(p)}</b></div>`).join('');
  const div = f.divisor != null && f.divisor !== 1 ? ` × ${esc(f.divisor)}` : '';
  $('#od-up').innerHTML = `
    <div class="od-k first">Формула шанса</div>
    <div class="od-mask sm">шанс = очки ставки ÷ (очки цели${div})</div>
    <div class="od-txt">Шанс всегда в пределах от <b>${pct(f.min_percent)}%</b> до <b>${pct(f.max_percent)}%</b>. Считает сервер: на экране апгрейдера показано настоящее значение для вашей ставки.</div>
    ${f.chance ? `<div class="hint">На сервере: ${esc(f.chance)}</div>` : ''}
    <div class="od-k">Очки номеров</div>
    <div class="od-pts">${pts}</div>
    <div class="od-k">Как это работает</div>
    <div class="od-txt">Ставьте свои номера редкости ниже цели${u.targets?.length ? ` (цели: ${u.targets.map((t) => esc(rname(t))).join(', ')})` : ''}. Чем больше очков набирает ставка относительно очков цели, тем выше шанс. Ставка: от <b>${esc(u.min_plates)}</b> до <b>${esc(u.max_plates)}</b> номеров, запусков в час: <b>${esc(u.runs_per_hour)}</b>.</div>
    ${u.note ? `<p class="od-note">${esc(u.note)}</p>` : ''}`;
}

/* ---------- 5. Рынок ---------- */
function paintMarket() {
  const m = O.d.market; if (!m) { $('#od-mk').innerHTML = '<div class="dim">Нет данных</div>'; return; }
  const row = (k, v) => `<div class="brow"><span>${k}</span><b>${v}</b></div>`;
  $('#od-mk').innerHTML = `<div class="bal-rows od-bal">
      ${row('Комиссия с продажи', `${pct(m.fee_percent)}%`)}
      ${row('Минимальная комиссия', `${fmtNum(m.min_fee)} ${LAU}`)}
      ${row('Цена от', `${fmtNum(m.min_price)} ${LAU}`)}
      ${row('Цена до', `${fmtNum(m.max_price)} ${LAU}`)}
      ${row('Активных лотов', esc(m.max_active_listings))}
      ${row('Активных лотов с VIP', esc(m.max_active_listings_vip))}
    </div>${m.note ? `<p class="od-note">${esc(m.note)}</p>` : ''}`;
}
