/* Золотая снежинка: периодически пролетает по экрану, тап по ней = награда */
import { api, toast, haptic } from './api.js';
import { applySpin } from './profile.js';
import { spinBusy } from './spin.js';
import { sfx } from './sound.js';

export const SNOW_BUILDUP_SECONDS = 60;
const BUILDUP_MS = SNOW_BUILDUP_SECONDS * 1000;
const SNOW_SPEED = (() => {
  const value = Number(new URLSearchParams(location.search).get('snowspeed'));
  return Number.isFinite(value) && value > 0 ? value : 1;
})();
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
let buildupElapsed = 0, buildupLast = 0, buildupTimer = 0, buildupActive = false;
const paintSnowLevel = () => document.documentElement.style.setProperty('--snow-level', String(Math.min(1, buildupElapsed / BUILDUP_MS)));
paintSnowLevel();

function stopSnowBuildup() {
  if (buildupActive && buildupLast) {
    buildupElapsed += Math.max(0, performance.now() - buildupLast) * SNOW_SPEED;
    buildupLast = 0;
    paintSnowLevel();
  }
  buildupActive = false;
  if (buildupTimer) { clearInterval(buildupTimer); buildupTimer = 0; }
}

function advanceSnowBuildup() {
  const now = performance.now();
  if (buildupLast) buildupElapsed += Math.max(0, now - buildupLast) * SNOW_SPEED;
  buildupLast = now;
  paintSnowLevel();
  if (buildupElapsed >= BUILDUP_MS) {
    buildupElapsed = BUILDUP_MS;
    buildupLast = 0;
    paintSnowLevel();
    if (buildupTimer) { clearInterval(buildupTimer); buildupTimer = 0; }
  }
}

export function setSnowBuildupEnabled(enabled) {
  if (!enabled || document.hidden) { stopSnowBuildup(); return; }
  buildupActive = true;
  if (reducedMotion.matches) {
    buildupElapsed = BUILDUP_MS;
    buildupLast = 0;
    paintSnowLevel();
    if (buildupTimer) { clearInterval(buildupTimer); buildupTimer = 0; }
    return;
  }
  if (buildupElapsed >= BUILDUP_MS || buildupTimer) return;
  buildupLast = performance.now();
  buildupTimer = setInterval(advanceSnowBuildup, 1000);
}

reducedMotion.addEventListener?.('change', (event) => {
  if (event.matches && buildupActive) setSnowBuildupEnabled(true);
});

const POLL_MS = 60_000;            // проверка статуса раз в минуту (и при запуске)
const FLY_MS = 12_000;             // если не поймали за 12 секунд, улетает
const MISS_COOLDOWN_MS = 180_000;  // после пропуска не показываем снова минимум 3 минуты
const RETRY_MS = 4_000;            // если сейчас нельзя (идёт прокрутка), пробуем чуть позже
let flying = false, missUntil = 0;

// Не мешаем: пока идёт прокрутка/показан её результат и пока открыты окна
const blocked = () => spinBusy() || document.querySelector('.modal.show, .sheet.show');

async function check() {
  if (flying || document.hidden || Date.now() < missUntil) return;
  try {
    const s = await api('/api/snowflake/status');
    if (s.available) spawnWhenFree();
  } catch { /* тихо: попробуем через минуту */ }
}

function spawnWhenFree(n = 0) {
  if (flying) return;
  if (blocked()) { if (n < 8) setTimeout(() => spawnWhenFree(n + 1), RETRY_MS); return; }
  spawn();
}

function spawn() {
  flying = true;
  const W = innerWidth, H = innerHeight, size = 64;
  const el = document.createElement('button');
  el.className = 'gsnow';
  el.setAttribute('aria-label', 'Золотая снежинка');
  el.innerHTML = '<span class="gs-in"><svg viewBox="0 0 24 24"><path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.5 4.5L12 6.5l2.5-2M9.5 19.5l2.5-2 2.5 2"/></svg></span>';
  document.body.appendChild(el);

  // Медленный полёт сверху вниз с покачиванием
  const x0 = W * (0.12 + Math.random() * 0.76), drift = (Math.random() < 0.5 ? -1 : 1) * W * 0.25, amp = 30 + Math.random() * 26;
  const frames = Array.from({ length: 13 }, (_, i) => {
    const t = i / 12;
    const x = Math.min(W - size - 4, Math.max(4, x0 + drift * t + Math.sin(t * Math.PI * 3) * amp));
    const y = -size + (H + size * 2) * t;
    return { transform: `translate(${x.toFixed(1)}px,${y.toFixed(1)}px) rotate(${(t * 240).toFixed(0)}deg)` };
  });
  const anim = el.animate(frames, { duration: FLY_MS, easing: 'linear', fill: 'forwards' });
  let caught = false;

  anim.onfinish = () => {   // улетела
    if (caught) return;
    el.remove(); flying = false; missUntil = Date.now() + MISS_COOLDOWN_MS;
  };

  el.addEventListener('pointerdown', async (e) => {
    e.preventDefault();
    if (caught) return;
    caught = true; anim.pause();
    el.classList.add('caught'); haptic.heavy();   // вспышка и исчезновение (CSS)
    try {
      const r = await api('/api/snowflake/catch', { method: 'POST' });
      applySpin({ laurels: r.laurels });   // баланс в шапке
      sfx.play('coins'); toast(`+${r.gained.laurels} лавров! Вы поймали золотую снежинку`); haptic.ok();
    } catch (err) {
      sfx.play('fail'); toast(err.message); haptic.err(); missUntil = Date.now() + MISS_COOLDOWN_MS;
    }
    setTimeout(() => { el.remove(); flying = false; }, 450);
  });
}

export function initSnowflake() {
  check();
  setInterval(check, POLL_MS);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) check(); });
}
