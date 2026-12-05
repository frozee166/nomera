/* Общий выбор номеров (часть 5Б.5): окно на весь экран для Мастерской и Апгрейдера.
   Список по умолчанию: GET /api/workshop/candidates (Мастерская: редкость обязательна, берём по одной).
   Апгрейдер передаёт url '/api/upgrader/candidates' и allRarities: true: сервер сам отдаёт все подходящие редкости.
   Оба API отдают только свои номера без выставленных на рынок; номера с рынка (GET /api/market/my) дополнительно убираются на клиенте.
   Шанс и права на номера клиент не проверяет: всё проверяет сервер при крафте и апгрейде.

   openPlatePicker(opts) -> Promise<Map | null>
     Map: id номера -> номер (порядок выбора сохраняется) при «Готово», null при закрытии без изменений.
   Параметры opts:
     title         заголовок окна
     hint          подсказка под заголовком (простой текст, экранируется внутри)
     rarities      допустимые редкости, например ['common', 'rare'] (обязательно)
     url           адрес списка номеров (по умолчанию '/api/workshop/candidates')
     params        постоянные параметры запроса, например { target: 'epic' }
     allRarities   true: запрос без rarity, сервер сам отдаёт все допустимые (для /api/upgrader/candidates)
     limit         максимум номеров в выборе (по умолчанию 50)
     min           минимум для кнопки «Готово» (0 = можно любое число; для крафта min = limit)
     selected      уже выбранные: Map или массив пар [id, номер]
     countries     [{code}] для фильтра по странам (пусто = без фильтра)
     rarityFilter  показывать фильтр редкостей (по умолчанию, если редкостей больше одной)
     selectAll     кнопка «Выбрать все видимые» (по умолчанию да)
     single        при limit = 1: нажатие на другой номер заменяет выбранный (без ошибки «Не больше 1»)
     confirmText   (n, limit) => текст кнопки «Готово»
     perPage       размер страницы (по умолчанию 24)
   Также: closePlatePicker(apply), isPlatePickerOpen(), selectedHtml(map), removeSelected(map, button),
   fetchAllCandidates(url, params), isStaleError(msg), pruneUnavailable(map, loader). */
import { $, api, esc, toast, haptic } from './api.js';
import { RARITY, RARITY_ORDER, badge, flag } from './plate.js';
import { emitChanged, getMy, pkey, plateHtml } from './market.js';

const rname = (r) => RARITY[r]?.name ?? r;
const idOf = (it) => it.id ?? it.plate_id;
const CK = '<span class="wk-ck"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span>';
const cellHtml = (it, i, on) => `<button class="scell wk-cell r-${esc(it.rarity)} ${on ? 'sel' : ''}" data-i="${i}">${CK}
  <span class="pl-w">${plateHtml(it, 'sm')}</span>
  <span class="im"><span>${badge(it.rarity)}</span><span>${flag(it.country)}${esc(it.country)}</span></span></button>`;

let active = null;   // открытое окно: { finish(apply) }

export const isPlatePickerOpen = () => !!active;
export function closePlatePicker(apply = false) { active?.finish(apply); }

/* ---------- Показ выбранных номеров на экране вызывающего раздела ---------- */
// Нажатие на карточку убирает номер: см. removeSelected
export function selectedHtml(sel) {
  return [...sel.values()].map((it) =>
    `<button class="scell up-mini r-${esc(it.rarity)}" data-id="${esc(idOf(it))}" aria-label="Убрать номер ${esc(it.display)}">
      <span class="up-x" aria-hidden="true">×</span>
      <span class="pl-w">${plateHtml(it, 'sm')}</span>
      <span class="im"><span>${badge(it.rarity)}</span><span>${flag(it.country)}${esc(it.country)}</span></span></button>`).join('');
}
/* ---------- Устаревший выбор ---------- */
// Сервер отклоняет операцию, если номер уже на рынке, продан или сожжён (тексты из workshop.py / upgrader.py)
export const isStaleError = (msg) => /^(Часть выбранных номеров недоступна|Номера изменились)/.test(String(msg ?? ''));

// Все доступные номера постранично: { items, complete }. complete = false, если упёрлись в предел страниц
export async function fetchAllCandidates(url, params = {}, { perPage = 100, maxPages = 15 } = {}) {
  const items = []; let page = 1, pages = 1;
  do {
    const d = await api(url + '?' + new URLSearchParams({ ...params, page, per_page: perPage }));
    items.push(...(d.items || [])); pages = d.pages || 1; page++;
  } while (page <= pages && page <= maxPages);
  return { items, complete: pages < page };
}

/* Убирает из выбора номера, которые уже недоступны: стоят на рынке или пропали со склада.
   loader() -> { items, complete } со свежим списком доступных номеров. Склад и рынок помечаются на обновление.
   Возвращает убранные номера и сам показывает уведомление (если что-то убрано). */
export async function pruneUnavailable(sel, loader) {
  let listed = new Set(), avail = null;
  try { listed = new Set(((await getMy(true)).listings || []).map((l) => pkey(l.country, l.display))); } catch { /* рынок недоступен */ }
  try { const r = await loader(); if (r.complete) avail = new Set(r.items.map(idOf)); } catch { /* без сверки со складом */ }
  const gone = [];
  for (const [k, it] of [...sel]) {
    if (listed.has(pkey(it.country, it.display)) || (avail && !avail.has(k))) { sel.delete(k); gone.push(it); }
  }
  emitChanged();   // склад и рынок перечитаются при следующем открытии
  if (gone.length) {
    haptic.err();
    toast(gone.length === 1
      ? `Номер ${gone[0].display} недоступен: он выставлен на рынок или изменился. Убран из выбора`
      : `Убрано из выбора: ${gone.length}. Эти номера выставлены на рынок или изменились`);
  }
  return gone;
}

export function removeSelected(sel, target) {
  const b = target.closest?.('.up-mini'); if (!b) return false;
  const k = [...sel.keys()].find((x) => String(x) === b.dataset.id);
  if (k === undefined) return false;
  sel.delete(k);
  return true;
}

/* ---------- Окно выбора ---------- */
export function openPlatePicker(o = {}) {
  closePlatePicker(false);   // одновременно открыто только одно окно выбора
  return new Promise((resolve) => {
    const rars = RARITY_ORDER.filter((r) => (o.rarities || []).includes(r));
    if (!rars.length) { toast('Нет подходящих редкостей для выбора'); resolve(null); return; }
    const allowed = new Set(rars);
    const limit = Math.max(1, Number(o.limit) || 50);
    const min = Math.min(limit, Math.max(0, Number(o.min) || 0));
    const perPage = Math.min(100, Math.max(1, Number(o.perPage) || 24));
    const countries = o.countries || [];
    const url = o.url || '/api/workshop/candidates', base = o.params || {}, multi = !!o.allRarities;
    const showRar = o.rarityFilter ?? rars.length > 1;
    const bulk = o.selectAll !== false;
    const doneText = o.confirmText || ((n) => `Готово · ${n}`);

    // Начальный выбор: только допустимые редкости и не больше лимита
    const sel = new Map();
    for (const [k, it] of (o.selected instanceof Map ? o.selected : new Map(o.selected || []))) {
      if (sel.size >= limit) break;
      if (it && allowed.has(it.rarity)) sel.set(k, it);
    }
    const P = { rar: '', country: '', q: '', items: [], seen: new Set(), queue: [], page: 0, pages: 1, loading: false, req: 0, obs: null, listed: new Set() };

    const el = document.createElement('div');
    el.className = 'modal full show'; el.id = 'pp-modal';
    el.innerHTML = `<div class="mcard big pp">
      <button class="mx" data-x aria-label="Закрыть без изменений">×</button>
      <div class="mt">${esc(o.title || 'Выбор номеров')}</div>
      ${o.hint ? `<p class="hint pp-h">${esc(o.hint)}</p>` : ''}
      ${showRar ? '<div class="chips" id="pp-r"></div>' : ''}
      ${countries.length ? '<div class="cflt" id="pp-c"></div>' : ''}
      <input class="search" id="pp-q" placeholder="Комбинация или регион" autocomplete="off" spellcheck="false">
      <div class="wk-acts">${bulk ? '<button class="btn" id="pp-all">Выбрать все видимые</button>' : ''}<button class="btn ghost" id="pp-none">Снять весь выбор</button></div>
      <div class="wk-count" id="pp-count"></div>
      <div class="sgrid" id="pp-grid"></div>
      <div id="pp-empty"></div>
      <div id="pp-more"></div>
      <div class="pp-bar"><button class="btn" id="pp-done">Готово</button></div>
    </div>`;
    document.body.appendChild(el);
    document.body.classList.add('modal-open');

    const q = (s) => el.querySelector(s);
    const grid = q('#pp-grid');
    let timer;

    function finish(apply) {
      if (active !== api_) return;
      if (apply && sel.size < min) { haptic.err(); toast(`Нужно выбрать минимум ${min}`); return; }
      active = null;
      clearTimeout(timer);
      P.obs?.disconnect(); P.obs = null; P.req++;
      el.remove();
      if (!document.querySelector('.modal.show')) document.body.classList.remove('modal-open');
      resolve(apply ? new Map(sel) : null);
    }
    const api_ = { finish };
    active = api_;

    /* --- Отрисовка --- */
    const filters = () => {
      if (showRar) {
        q('#pp-r').innerHTML = `<button class="chip ${P.rar === '' ? 'on' : ''}" data-r="">Все</button>` +
          rars.map((r) => `<button class="chip r-${esc(r)} ${P.rar === r ? 'on' : ''}" data-r="${esc(r)}"><i class="dot"></i>${esc(rname(r))}</button>`).join('');
      }
      if (countries.length) {
        q('#pp-c').innerHTML = `<button data-c="" class="${P.country === '' ? 'on' : ''}">Все страны</button>` +
          countries.map((c) => `<button data-c="${esc(c.code)}" class="${P.country === c.code ? 'on' : ''}">${flag(c.code)}${esc(c.code)}</button>`).join('');
      }
    };
    const count = () => {
      const n = sel.size, c = q('#pp-count');
      c.classList.toggle('full', n >= limit);
      c.innerHTML = `Выбрано <b>${n} / ${limit}</b> · Показано: <b>${P.items.length}</b>`;
      const d = q('#pp-done');
      d.textContent = doneText(n, limit);
      d.disabled = n < min;
      q('#pp-none').disabled = !n;
    };
    const sync = () => grid.querySelectorAll('.wk-cell').forEach((b) => {
      const it = P.items[+b.dataset.i];
      b.classList.toggle('sel', !!it && sel.has(idOf(it)));
    });

    /* --- Загрузка: «Все» = по очереди все допустимые редкости (от низшей), каждая постранично --- */
    async function load(reset) {
      if (reset) {
        P.items = []; P.seen = new Set(); P.page = 0; P.pages = 1;
        P.queue = multi ? [P.rar] : (P.rar ? [P.rar] : rars.slice());   // '' = все редкости одним запросом
        grid.innerHTML = '';
        q('#pp-empty').innerHTML = '<div class="loader">Загрузка…</div>';
        P.obs?.disconnect(); count();
      } else if (P.loading || !P.queue.length) return;
      const my = ++P.req; P.loading = true;
      try {
        if (reset) {   // что стоит на рынке сейчас (кэш market.js); сбой рынка не мешает выбору
          try { P.listed = new Set(((await getMy()).listings || []).map((l) => pkey(l.country, l.display))); } catch { /* без доп. фильтра */ }
          if (my !== P.req || active !== api_) return;
        }
        let got = 0;
        while (P.queue.length && got === 0) {   // идём дальше, пока не найдём номера или не кончатся редкости
          const rar = P.queue[0];
          const p = new URLSearchParams({ ...base, page: P.page + 1, per_page: perPage });
          if (rar) p.set('rarity', rar);
          if (P.country) p.set('country', P.country);
          if (P.q.trim()) p.set('q', P.q.trim());
          let d;
          try { d = await api(url + '?' + p); }
          catch (e) {
            if (my !== P.req || active !== api_) return;
            if (String(e.message).startsWith('Для этой редкости')) { P.queue.shift(); P.page = 0; P.pages = 1; continue; }   // у редкости нет рецептов: пропускаем
            throw e;
          }
          if (my !== P.req || active !== api_) return;
          const fresh = (d.items || []).filter((it) => {
            const id = idOf(it);
            if (id == null || P.seen.has(id) || !allowed.has(it.rarity) || P.listed.has(pkey(it.country, it.display))) return false;
            P.seen.add(id); return true;
          });
          const from = P.items.length;
          P.items.push(...fresh); got += fresh.length;
          grid.insertAdjacentHTML('beforeend', fresh.map((it, k) => cellHtml(it, from + k, sel.has(idOf(it)))).join(''));
          P.page = d.page; P.pages = d.pages;
          if (P.page >= P.pages) { P.queue.shift(); P.page = 0; P.pages = 1; }
        }
        q('#pp-empty').innerHTML = P.items.length ? '' : (P.q.trim()
          ? '<div class="empty slim"><b>Ничего не найдено</b>Измените запрос или фильтры</div>'
          : '<div class="empty slim"><b>Нет подходящих номеров</b>Здесь появятся ваши номера нужной редкости, не выставленные на рынок</div>');
        count(); arm();
      } catch (e) {
        if (my === P.req && active === api_) { toast(e.message); q('#pp-empty').innerHTML = `<div class="error">${esc(e.message)}</div>`; }
      } finally { if (my === P.req) P.loading = false; }
    }
    function arm() {   // подгрузка при прокрутке: следим за пустым блоком под списком
      P.obs?.disconnect();
      if (!P.queue.length) return;
      P.obs = new IntersectionObserver((es) => { if (es.some((x) => x.isIntersecting)) load(false); }, { root: q('.pp'), rootMargin: '400px' });
      P.obs.observe(q('#pp-more'));
    }

    /* --- События --- */
    el.onclick = (e) => { if (e.target.closest('[data-x]')) finish(false); };
    q('#pp-r')?.addEventListener('click', (e) => {
      const b = e.target.closest('[data-r]'); if (!b) return;
      P.rar = b.dataset.r; filters(); load(true);
    });
    q('#pp-c')?.addEventListener('click', (e) => {
      const b = e.target.closest('[data-c]'); if (!b) return;
      P.country = P.country === b.dataset.c ? '' : b.dataset.c; filters(); load(true);
    });
    q('#pp-q').oninput = (e) => { clearTimeout(timer); const v = e.target.value; timer = setTimeout(() => { P.q = v; load(true); }, 400); };
    q('#pp-none').onclick = () => { sel.clear(); sync(); count(); haptic.tap(); };
    q('#pp-done').onclick = () => finish(true);
    const all = q('#pp-all');
    if (all) all.onclick = () => {
      let add = 0, limited = false;
      for (const it of P.items) {
        const id = idOf(it); if (id == null || sel.has(id)) continue;
        if (sel.size >= limit) { limited = true; break; }
        sel.set(id, it); add++;
      }
      sync(); count(); haptic.ok();
      toast(limited ? `Лимит ${limit}: добавлено ${add}` : add ? `Добавлено: ${add}` : 'Все показанные номера уже выбраны');
    };
    grid.onclick = (e) => {
      const b = e.target.closest('.wk-cell'); if (!b) return;
      const it = P.items[+b.dataset.i]; if (!it) return;
      const id = idOf(it);
      if (id == null) return toast('Не удалось определить номер. Обновите окно.');
      if (sel.has(id)) { sel.delete(id); b.classList.remove('sel'); }
      else {
        if (o.single && limit === 1 && sel.size) { sel.clear(); grid.querySelectorAll('.wk-cell.sel').forEach((x) => x.classList.remove('sel')); }
        if (sel.size >= limit) { haptic.err(); return toast(`Не больше ${limit} номеров`); }
        sel.set(id, it); b.classList.add('sel');
      }
      haptic.sel(); count();
    };

    filters(); count(); load(true);
  });
}
