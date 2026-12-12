/* Раздел «Бонусы»: уровень, ежедневный бонус, задания дня + индикатор-точка на «Ещё» */
import { $, api, esc, laurel, toast, haptic } from './api.js';
import { state, applySpin, setBadge } from './profile.js';
import { sfx } from './sound.js';
import { onSync } from './live.js';

// «1 лавр / 2 лавра / 5 лавров»
export const plural = (n, f) => {
  const a = Math.abs(n) % 100, b = a % 10;
  return `${n} ${a > 10 && a < 20 ? f[2] : b === 1 ? f[0] : b > 1 && b < 5 ? f[1] : f[2]}`;
};
const lau = (n) => plural(n, ['лавр', 'лавра', 'лавров']);
const pad = (n) => String(n).padStart(2, '0');

const B = { daily: null, tasks: null, deadline: 0, root: null, timer: 0, busy: false, reloading: false };

/* ---------- Данные и индикатор ---------- */
const unclaimed = () => (B.tasks ? B.tasks.tasks.filter((x) => x.can_claim).length + (B.tasks.all_bonus.can_claim ? 1 : 0) : 0);
function updateBadge() { setBadge('bonuses', !!B.daily?.can_claim || unclaimed() > 0); }
const setDeadline = (s) => { B.deadline = Date.now() + s * 1000; };

// Шаг 24: бонус или задание забраны на другом устройстве — значок и открытый экран обновляются
onSync(['profile'], () => refreshBadge());

export async function refreshBadge() {
  try {
    const [d, t] = await Promise.all([api('/api/bonus/daily'), api('/api/tasks')]);
    B.daily = d; B.tasks = t; setDeadline(t.reset_in);
    updateBadge();
    if (B.root) render();
  } catch { /* индикатор не критичен */ }
}
let bt;
export function initBonusBadge() {
  refreshBadge();
  // после прокруток задания могли выполниться
  document.addEventListener('plates:changed', () => { clearTimeout(bt); bt = setTimeout(refreshBadge, 1200); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshBadge(); });
}

/* ---------- Открытие / закрытие экрана ---------- */
export async function openBonuses(root) {
  B.root = root;
  root.onclick = (e) => {
    const c = e.target.closest('[data-claim]'); if (c) return claimTask(c);
    const d = e.target.closest('#daily-claim'); if (d) return claimDaily(d);
    if (e.target.closest('#bn-retry')) openBonuses(root);
  };
  if (B.daily && B.tasks) render(); else root.innerHTML = '<div class="loader">Загрузка…</div>';
  await refreshBadge();   // подтягивает свежие данные и перерисовывает
  if (B.root !== root) return;   // экран уже закрыли
  if (!B.daily || !B.tasks) {
    root.innerHTML = '<div class="empty"><b>Не удалось загрузить</b>Проверьте соединение<button class="btn" id="bn-retry">Повторить</button></div>';
    return;
  }
  clearInterval(B.timer);
  B.timer = setInterval(tick, 1000);
}
export function closeBonuses() { clearInterval(B.timer); B.root = null; }

function tick() {
  const el = B.root && $('#bn-reset', B.root); if (!el) return;
  const s = Math.max(0, Math.ceil((B.deadline - Date.now()) / 1000));
  el.textContent = `${pad(Math.floor(s / 3600))}:${pad(Math.floor((s % 3600) / 60))}:${pad(s % 60)}`;
  if (s === 0 && !B.reloading) {   // наступили новые сутки по МСК: берём новые задания
    B.reloading = true;
    refreshBadge().finally(() => setTimeout(() => { B.reloading = false; }, 3000));
  }
}

/* ---------- Отрисовка ---------- */
function levelCard() {
  const p = state.profile || {}, need = p.xp_for_next || 100, into = p.xp_into_level ?? 0;
  const xp = B.tasks?.tasks?.[0]?.reward?.xp ?? 25;
  return `<div class="card lvl"><div class="lvl-top"><b>Уровень ${p.level ?? 1}</b><span>${into} / ${need} XP</span></div>
    <div class="xp"><i style="width:${Math.min(100, (into / need) * 100)}%"></i></div>
    <small>1 прокрутка = 1 XP, задание +${xp} XP</small></div>`;
}

function dailyCard() {
  const d = B.daily;
  const cells = d.rewards.map((r, i) => {
    const n = i + 1, done = n <= d.completed_days, cur = d.can_claim && n === d.day;
    return `<div class="day ${done ? 'done' : ''} ${cur ? 'cur' : ''}"><small>${n}</small><b>${done ? '✓' : laurel()}</b><span>+${r}</span></div>`;
  }).join('');
  const btn = d.can_claim
    ? `<button class="btn" id="daily-claim">Забрать +${lau(d.reward)}</button>`
    : '<button class="btn ghost" disabled>Приходите завтра</button>';
  return `<div class="card daily"><div class="sec-head">Ежедневный бонус<small>день ${d.day} из ${d.cycle}</small></div>
    <div class="days">${cells}</div>${btn}</div>`;
}

function taskRow(title, text, pct, cnt, btn) {
  return `<div class="task"><div class="t-info"><b>${esc(title)}</b><small>${esc(text)}</small>
    <div class="t-bar"><div class="bar"><i style="width:${pct}%"></i></div><em>${cnt}</em></div></div>${btn}</div>`;
}
function claimBtn(claimed, can, id, n) {
  if (claimed) return '<button class="tbtn got" disabled>Получено ✓</button>';
  return `<button class="tbtn ${can ? 'ready' : ''}" ${can ? `data-claim="${id}"` : 'disabled'}>Забрать +${lau(n)}</button>`;
}
function tasksCard() {
  const t = B.tasks;
  const rows = t.tasks.map((x) => taskRow(x.title, x.text, Math.round((x.progress / x.goal) * 100),
    `${x.progress} / ${x.goal}`, claimBtn(x.claimed, x.can_claim, x.id, x.reward.laurels))).join('');
  const got = t.tasks.filter((x) => x.claimed).length, all = t.all_bonus;
  const bonus = taskRow('Бонус за все 5 заданий', 'Заберите награды за все задания дня', Math.round((got / t.tasks.length) * 100),
    `${got} / ${t.tasks.length}`, claimBtn(all.claimed, all.can_claim, 'all_bonus', all.laurels));
  return `<div class="card tasks"><div class="sec-head">Задания на сегодня</div>${rows}${bonus}
    <div class="reset">Обновление через <time id="bn-reset">--:--:--</time> · МСК</div></div>`;
}

function render() {
  if (!B.root || !B.daily || !B.tasks) return;
  B.root.innerHTML = `<h1 class="h1 sm">Удача приходит с вами.</h1>
    <p class="sub-p">Задания и ежедневные награды. Заработанные лавры для прокрутки и рынка.</p>
    ${levelCard()}${dailyCard()}${tasksCard()}`;
  tick();
}

/* ---------- Получение наград ---------- */
async function claimDaily(btn) {
  if (B.busy) return;
  B.busy = true; btn.disabled = true;
  try {
    const r = await api('/api/bonus/daily/claim', { method: 'POST' });
    applySpin({ laurels: r.laurels });   // баланс в шапке
    B.daily = { ...B.daily, can_claim: false, day: r.day, completed_days: r.completed_days, rewards: r.rewards, cycle: r.cycle };
    sfx.play('coins'); toast(`+${lau(r.gained.laurels)}`); haptic.ok();
  } catch (e) { sfx.play('fail'); toast(e.message); haptic.err(); await refreshBadge(); }
  finally { B.busy = false; updateBadge(); render(); }
}

async function claimTask(btn) {
  if (B.busy) return;
  B.busy = true; btn.disabled = true;
  const lvl0 = state.profile?.level ?? 1;
  try {
    const r = await api('/api/tasks/claim', { method: 'POST', body: { task_id: btn.dataset.claim } });
    B.tasks = { day: r.day, tasks: r.tasks, all_bonus: r.all_bonus, reset_in: r.reset_in };
    setDeadline(r.reset_in);
    applySpin({ laurels: r.laurels, xp: r.xp, level: r.level, xp_into_level: r.xp_into_level, xp_for_next: r.xp_for_next });
    sfx.play('coins'); toast(`+${lau(r.gained.laurels)}${r.all_bonus_laurels ? ' (с бонусом за все задания)' : ''}`); haptic.ok();
    if (r.level > lvl0) setTimeout(() => toast(`Новый уровень: ${r.level} 🎉`), 2000);
  } catch (e) { sfx.play('fail'); toast(e.message); haptic.err(); await refreshBadge(); }
  finally { B.busy = false; updateBadge(); render(); }
}
