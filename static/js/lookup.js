/* Окно «Поиск владельца номера»: GET /api/plates/lookup */
import { $, api, esc, nickLink, haptic } from './api.js';
import { COUNTRIES, badge, flag, plateNote } from './plate.js';
import { LAU, busy, confirmBuy, fmtNum, hideModal, plateHtml, regionOf, showModal } from './market.js';
import { state } from './profile.js';

const HINTS = { RU: 'А777АА 77', UA: 'AA 1234 BB', BY: '1234 AB-7', KZ: '123 ABC 02', GE: 'AB-123-CD' };

export function openLookup() {
  let country = localStorage.getItem('lk_country');
  if (!COUNTRIES[country]) country = 'RU';
  const m = showModal('mk-lookup', `<div class="mcard gold big"><button class="mx" data-x aria-label="Закрыть">×</button>
    <div class="mt">Поиск владельца номера</div>
    <label for="lk-c">Страна</label>
    <select id="lk-c">${Object.entries(COUNTRIES).map(([c, x]) => `<option value="${c}" ${c === country ? 'selected' : ''}>${x.name}</option>`).join('')}</select>
    <label for="lk-q">Номер</label>
    <div class="frow"><input id="lk-q" maxlength="32" autocomplete="off" spellcheck="false" placeholder="${HINTS[country]}"><button class="btn" id="lk-go">Найти</button></div>
    <div class="hint">Введите номер целиком. Кириллица и латиница равнозначны.</div>
    <div class="lk-res" id="lk-res"></div></div>`);
  const sel = $('#lk-c', m), inp = $('#lk-q', m), go = $('#lk-go', m), res = $('#lk-res', m);

  sel.onchange = () => { country = sel.value; localStorage.setItem('lk_country', country); inp.placeholder = HINTS[country]; res.innerHTML = ''; };
  inp.onkeydown = (e) => { if (e.key === 'Enter') { inp.blur(); search(); } };
  go.onclick = search;

  function search() {
    const q = inp.value.trim();
    if (!q) { res.innerHTML = '<div class="error">Введите номер для поиска.</div>'; return Promise.resolve(); }
    return busy(go, async () => {
      res.innerHTML = '<div class="lcard sk"><i style="height:14px;width:45%"></i><i style="height:64px"></i></div>';
      try {
        show(await api('/api/plates/lookup?' + new URLSearchParams({ country, q })));
      } catch (e) {
        res.innerHTML = `<div class="error">${esc(e.message)}</div>`; haptic.err();
      }
    });
  }

  function show(d) {
    if (!d.exists) {
      res.innerHTML = `<div class="lk-free"><b>Номер свободен</b>${esc(d.message || 'Его можно выбить в прокрутках')}
        <button class="btn" id="lk-spin">Крутить</button></div>`;
      $('#lk-spin', res).onclick = () => { hideModal(m); document.dispatchEvent(new CustomEvent('nav', { detail: 'spin' })); };
      return;
    }
    const it = { ...d, region: regionOf(d.country, d.display) };
    const mine = d.owner_nickname && state.profile &&
      d.owner_nickname.toLowerCase() === String(state.profile.nickname).toLowerCase();
    res.innerHTML = `<div class="lk-card r-${esc(d.rarity)}">
      <div class="mplate">${plateHtml(it, 'lg')}</div><div class="cen">${badge(d.rarity, 'lg')}</div>${plateNote(d.note, true)}
      <div class="mrow">${flag(d.country)}${esc(COUNTRIES[d.country]?.name ?? d.country)}</div>
      <div class="mrow">Владелец: <b>${mine ? esc(d.owner_nickname) : nickLink(d.owner_id, d.owner_nickname ?? '—')}</b>${mine ? ' <em class="mine">Это вы</em>' : ''}</div>
      ${d.owner_level != null ? `<div class="mrow dim">Уровень ${esc(d.owner_level)}</div>` : ''}
      ${d.owner_id && !mine ? '<button class="btn ghost lk-trade" id="lk-trade">Предложить обмен</button>' : ''}
      ${d.listed && d.price != null
    ? `<div class="lk-sale"><span class="price">${LAU} ${fmtNum(d.price)}</span>${mine ? '<span class="dim">на продаже</span>' : '<button class="btn lb" id="lk-buy">Купить</button>'}</div>`
    : (d.listed ? '<div class="mrow dim">Выставлен на продажу</div>' : '<div class="mrow dim">Не продаётся</div>')}
    </div>`;
    $('#lk-buy', res)?.addEventListener('click', () => confirmBuy(
      { id: d.listing_id, display: d.display, country: d.country, region: it.region, rarity: d.rarity, price: d.price, note: d.note },
      { onDone: search, onFail: search },   // после покупки или ошибки показываем актуальный результат
    ));
    $('#lk-trade', res)?.addEventListener('click', () => { hideModal(m); document.dispatchEvent(new CustomEvent('screen', { detail: { name: 'trades', player: { id: d.owner_id, nickname: d.owner_nickname, level: d.owner_level }, source: 'lookup' } })); });
  }
}
