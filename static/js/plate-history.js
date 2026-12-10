/* Экран «История номера» (шаг 16): полноэкранное окно поверх склада (склад под ним не
   перерисовывается, поэтому позиция ленты сохраняется). Данные — GET /api/history/plate/{id}/owners:
   где номер сейчас, счётчики «Владельцев» и «Периодов владения», периоды владения (новые сверху),
   подгрузка курсором. Ник — ссылка на карточку игрока (как в топе). */
import { api, esc } from './api.js';
import { COUNTRIES, flag, renderLargePlate, updatePlateSnow } from './plate.js';
import { avatarSvg } from './profile.js';
import { openPlayerProfile } from './player-profile.js';
import { openModal, openStacked } from './car-view.js';
import { fmtNum } from './market.js';

const PAGE = 20;
/* Дата и время периода (шаг 17В): «7 дек. 2026, 13:34» в часовом поясе устройства (timeZone — только для проверки) */
export function fmtDateTime(iso, timeZone) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const day = d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', year: 'numeric', timeZone }).replace(' г.', '');
  const time = d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone });
  return `${day}, ${time}`.replace(/ /g, '\u00a0');   // неразрывно: строка переносится только у «—»
}
function plural(n, [one, few, many]) {
  const a = Math.abs(n) % 100, b = a % 10;
  return a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many;
}
const nick = (p) => p
  ? `<button class="ph-nick" data-player="${esc(p.id)}">${esc(p.nickname ?? 'Игрок')}</button>${p.is_me ? '<em class="ph-me">Вы</em>' : ''}`
  : '<span class="ph-nick off">Игрок</span>';

function howText(how) {
  switch (how.kind) {
    case 'spin': return 'Получен в прокрутке';
    case 'craft': return 'Создан в мастерской';
    case 'upgrade': return 'Получен в апгрейдере';
    case 'market': return how.price != null ? `Куплен на рынке за ${fmtNum(how.price)} ${plural(how.price, ['лавр', 'лавра', 'лавров'])}` : 'Куплен на рынке';
    case 'gift': return `Подарок от ${esc(how.giver?.nickname ?? 'игрока')}`;
    default: return 'Получен в обмене';
  }
}
const datesText = (it) => `${it.from ? fmtDateTime(it.from) : 'Дата неизвестна'} — ${it.to ? fmtDateTime(it.to) : 'по настоящее время'}`;

function rowHtml(it) {
  return `<li class="ph-row${it.to ? '' : ' now'}">
    <span class="ph-ava">${avatarSvg(it.owner?.avatar)}</span>
    <span class="ph-main"><span class="ph-who">${nick(it.owner)}</span>
      <span class="ph-dates">${datesText(it)}</span>
      <span class="ph-how">${howText(it.how)}</span></span></li>`;
}

// Окно в общем стеке (шаг 17): история того же номера, уже открытая ниже, не дублируется
export function openPlateHistory(plate) {
  return openStacked(`plate:${plate.id}`, () => buildHistory(plate));
}

function buildHistory(plate) {
  const m = openModal(`<div class="mcard ph"><div class="ph-head"><button class="ph-back" data-x>‹ Назад</button><div class="ph-title">История номера</div></div>
    <div class="mplate ph-plate">${renderLargePlate(plate)}</div>
    <div class="ph-geo">${flag(plate.country)}<span>${esc(COUNTRIES[plate.country]?.name ?? plate.country)}${plate.region_name ? ` · ${esc(plate.region_name)}` : ''}</span></div>
    <div class="ph-body"><div class="ph-sk"><i></i><i></i><i></i></div></div></div>`, { cls: 'full' });
  updatePlateSnow(m.el);
  const body = m.el.querySelector('.ph-body'), scroller = m.el.querySelector('.mcard');
  const st = { cursor: null, loading: false, done: false };

  body.addEventListener('click', (e) => {
    const b = e.target.closest('[data-player]'); if (b) { openPlayerProfile(b.dataset.player); return; }
    if (e.target.closest('[data-retry]')) { body.innerHTML = '<div class="ph-sk"><i></i><i></i><i></i></div>'; load(); }
  });

  async function load() {
    if (st.loading || st.done) return;
    st.loading = true;
    const first = st.cursor == null;
    try {
      const q = new URLSearchParams({ limit: PAGE }); if (st.cursor) q.set('cursor', st.cursor);
      const d = await api(`/api/history/plate/${encodeURIComponent(plate.id)}/owners?${q}`);
      if (!m.el.isConnected) return;
      if (first) {
        const where = d.current.state === 'market' ? 'Сейчас на рынке' : 'Сейчас на складе';
        body.innerHTML = `<div class="ph-now">${where}: ${nick(d.current.owner)}</div>
          <div class="ph-stats"><div><b>${fmtNum(d.owners_count)}</b><small>${plural(d.owners_count, ['Владелец', 'Владельца', 'Владельцев'])}</small></div>
            <div><b>${fmtNum(d.periods_count)}</b><small>${plural(d.periods_count, ['Период владения', 'Периода владения', 'Периодов владения'])}</small></div></div>
          <ol class="ph-list"></ol><div class="ph-tail"></div>`;
      }
      body.querySelector('.ph-list').insertAdjacentHTML('beforeend', d.items.map(rowHtml).join(''));
      st.cursor = d.next_cursor; st.done = !d.next_cursor;
      body.querySelector('.ph-tail').innerHTML = st.done
        ? (d.earlier_unknown ? '<div class="ph-earlier">Более ранняя история недоступна</div>' : '')
        : '<div class="ph-sk"><i></i></div>';
    } catch (e) {
      if (first) body.innerHTML = `<div class="tr-empty">${esc(e.message)}<button class="btn ghost" data-retry>Повторить</button></div>`;
      else body.querySelector('.ph-tail').innerHTML = `<div class="ph-earlier">${esc(e.message)}</div>`;
    } finally { st.loading = false; setTimeout(more, 0); }
  }
  function more() {   // подгрузка, когда низ списка близко
    if (st.done || st.loading || !m.el.isConnected) return;
    if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 400) load();
  }
  scroller.addEventListener('scroll', more, { passive: true });
  load();
  return m;
}
