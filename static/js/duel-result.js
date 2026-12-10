/* Экран результата дуэли (шаг 7Б.1): showDuelResult(data, { onAgain, onBack }).
   data = ответ POST /api/duels/start. Баланс/XP в шапке обновляет duels.js (applySpin) до вызова. */
import { $, esc, nickLink, toast, haptic } from './api.js';
import { state } from './profile.js';
import { renderCar, openModal, carBurst } from './car-view.js';

/* ---------- Общие форматтеры (их же использует duels.js) ---------- */
export const pick = (o, keys) => { for (const k of keys) if (o && o[k] != null) return o[k]; return null; };
const comma = (v, d) => Number(v).toFixed(d).replace('.', ',');
export const sec = (v, d = 2) => (v == null || isNaN(v) ? '—' : `${comma(v, d)} с`);
export const kmh = (v) => (v == null || isNaN(v) ? '—' : `${Math.round(v)} км/ч`);
export const hp = (v) => (v == null || isNaN(v) ? '—' : `${Math.round(v)} л.с.`);
// Ключи могут называться по-разному в ответе физики: берём первое найденное
export const K_T100 = ['t0_100_s', 't0_100', 't100', 'time_100', 'time_to_100', 't_100'];
export const K_SPEED = ['speed_kmh', 'finish_speed_kmh', 'speed', 'v_finish_kmh', 'speed_dist_kmh'];
export const K_TIME = ['time', 'time_s', 'time_402', 't402', 't_402', 't_dist'];
export const K_POWER = ['power_hp', 'power', 'hp', 'power_hp_eff'];
const withBonus = (side) => {
  const base = side?.car?.specs?.power_hp;
  return base == null ? null : base * (1 + (side.bonus || 0));
};

const CROWN = '<i class="dr-crown" aria-label="Победитель">👑</i>';

function cardHtml(id, name, level, flags, side, winner, playerId = null) {
  const b = side.bonus_pct > 0 ? `Номер: +${esc(side.bonus_pct)}% к мощности` : 'Без бонуса номера';
  return `<div class="dr-card ${winner ? 'win' : ''}" id="${id}">
    ${winner ? CROWN : ''}
    <div class="dr-img"></div>
    <b class="dr-car">${esc(side.car.title)}</b>
    <span class="dr-nick">${playerId ? nickLink(playerId, name) : esc(name)}${flags}</span>
    <small class="dr-lvl">Уровень ${esc(level)}</small>
    <small class="dr-bonus">${b}</small></div>`;
}

export function showDuelResult(data, { onAgain, onBack } = {}) {
  if (data?.error) { toast(data.error); return null; }
  const won = !!data.result.won;
  const A = data.attacker, D = data.defender, opp = data.opponent;
  const ra = data.result.attacker, rd = data.result.defender;
  const me = state.profile || {};

  const myFlags = me.is_vip ? '<span class="tp-vip">VIP</span>' : '';
  const oppFlags = (opp.is_vip ? '<span class="tp-vip">VIP</span>' : '') + (opp.is_bot ? '<i class="dl-bot">Бот</i>' : '');

  // [подпись, моё, его, меньше = лучше, формат]
  const rows = [
    ['Время заезда', pick(ra, K_TIME), pick(rd, K_TIME), true, (v) => sec(v, 2)],
    ['Скорость на финише', pick(ra, K_SPEED), pick(rd, K_SPEED), false, kmh],
    ['Время до 100 км/ч', pick(ra, K_T100), pick(rd, K_T100), true, (v) => sec(v, 2)],
    ['Мощность с бонусом', withBonus(A), withBonus(D), false, hp],
  ];
  const table = rows.map(([label, a, b, low, f]) => {
    let wa = false, wb = false;
    if (a != null && b != null && a !== b) { wa = low ? a < b : a > b; wb = !wa; }
    return `<div class="dr-row"><span class="${wa ? 'best' : ''}">${esc(f(a))}</span><small>${esc(label)}</small><span class="${wb ? 'best' : ''}">${esc(f(b))}</span></div>`;
  }).join('');

  const rw = data.rewards || {};
  const botNote = won && opp.is_bot ? '<div class="dr-note">Награда за бота уменьшена</div>' : '';
  const left = Number(data.attacks_left) || 0;

  const m = openModal(`<div class="mcard big dr ${won ? 'won' : 'lost'}">
    <button class="mx" data-x aria-label="Закрыть">×</button>
    <h1 class="dr-title">${won ? 'Победа!' : 'Поражение'}</h1>
    <div class="dr-cards">
      ${cardHtml('dr-me', me.nickname || 'Вы', data.level ?? me.level ?? 1, myFlags, A, won)}
      <span class="dr-vs">VS</span>
      ${cardHtml('dr-op', opp.nickname, opp.level, oppFlags, D, !won, opp.is_bot ? null : opp.id)}
    </div>
    <div class="dr-table">${table}</div>
    <div class="dr-rw">
      <div><b>+${esc(rw.laurels ?? 0)}</b><small>лавров</small></div>
      <div><b>+${esc(rw.xp ?? 0)}</b><small>XP</small></div>
    </div>${botNote}
    <div class="mb2">
      <button class="btn ghost" id="dr-back">К дуэлям</button>
      <button class="btn" id="dr-again" ${left > 0 ? '' : 'disabled'}>Ещё раз<small>${left > 0 ? `Атак: ${esc(left)}` : 'Атаки закончились'}</small></button>
    </div></div>`, { cls: 'full', onClose: undefined });

  const q = (s) => m.el.querySelector(s);
  // Шаг 13А: если в заезде машина профиля, она стоит в ракурсе профиля (иначе спереди)
  q('#dr-me .dr-img').append(renderCar(A.car, A.plate, { view: A.profile_car_view || undefined }));
  q('#dr-op .dr-img').append(renderCar(D.car, D.plate, { view: D.profile_car_view || undefined }));
  q('#dr-back').onclick = () => { m.close(); onBack?.(); };
  q('#dr-again').onclick = () => { if (q('#dr-again').disabled) return; m.close(); onAgain?.(); };

  if (won) { carBurst(); haptic.ok(); } else haptic.err();
  return m;
}
