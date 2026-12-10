/* Раздел «Друзья»: ссылка-приглашение, награды, статистика, список приглашённых */
import { $, api, esc, laurel, nickLink, tg, toast, haptic } from './api.js';
import { avatarSvg } from './profile.js';
import { plural } from './bonuses.js';

const SHARE_TEXT = 'Заходи в NOMER CLUB: коллекционируй автономера! Бонус по моей ссылке 🎁';
const lau = (n) => plural(n, ['лавр', 'лавра', 'лавров']);

export async function openFriends(root) {
  root.innerHTML = '<div class="loader">Загрузка…</div>';
  try {
    const d = await api('/api/friends');
    if (!root.isConnected) return;   // экран закрыли, пока грузилось
    render(root, d);
  } catch (e) {
    root.innerHTML = `<div class="empty"><b>Не удалось загрузить</b>${esc(e.message)}<button class="btn" id="fr-retry">Повторить</button></div>`;
    $('#fr-retry', root).onclick = () => openFriends(root);
  }
}

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* запасной способ ниже */ }
  try {
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.cssText = 'position:fixed;opacity:0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy'); ta.remove(); return ok;
  } catch { return false; }
}

function friendRow(f) {
  const ok = f.brought_bonus;
  return `<div class="friend"><div class="fa">${avatarSvg(f.avatar)}</div>
    <div class="fi"><b>${nickLink(f.id, f.nickname || 'Игрок')}</b><small>Уровень ${f.level}</small></div>
    <span class="fb ${ok ? 'ok' : ''}">${ok ? 'принёс бонус ✓' : 'ещё не активен'}</span></div>`;
}

function render(root, d) {
  const r = d.rewards || {};
  root.innerHTML = `<h1 class="h1">Друзья</h1>
    <div class="card inv">
      <b class="inv-t">Пригласите друзей</b>
      <div class="inv-link">${esc(d.link)}</div>
      <div class="inv-btns"><button class="btn ghost" id="fr-copy">Скопировать</button><button class="btn" id="fr-share">Пригласить</button></div>
      <ul class="rew">
        <li><span>🎁</span><div>Другу: <b>+${lau(r.invited)}</b> при входе по вашей ссылке</div></li>
        <li><span>${laurel()}</span><div>Вам: <b>+${lau(r.signup)}</b> за каждого друга</div></li>
        <li><span>⭐</span><div>И ещё <b>+${lau(r.activity)}</b>, когда друг сделает ${r.activity_spins} прокруток</div></li>
      </ul>
    </div>
    <div class="stats3">
      <div class="st"><b>${d.total}</b><small>приглашено</small></div>
      <div class="st"><b>${d.paid_count}</b><small>активных</small></div>
      <div class="st"><b>${laurel()} ${d.earned_laurels}</b><small>заработано</small></div>
    </div>
    <h2 class="sec">Ваши друзья</h2>
    ${d.friends.length ? d.friends.map(friendRow).join('') : '<div class="empty"><b>Пока никого.</b>Пригласите первого друга</div>'}
    ${d.total > d.friends.length ? `<div class="more-note">Показаны последние ${d.friends.length} из ${d.total}</div>` : ''}`;

  $('#fr-copy', root).onclick = async () => {
    const ok = await copyText(d.link);
    toast(ok ? 'Ссылка скопирована' : 'Не удалось скопировать, выделите ссылку вручную');
    ok ? haptic.ok() : haptic.err();
  };
  $('#fr-share', root).onclick = () => {
    const url = `https://t.me/share/url?url=${encodeURIComponent(d.link)}&text=${encodeURIComponent(SHARE_TEXT)}`;
    if (tg?.openTelegramLink) tg.openTelegramLink(url); else window.open(url, '_blank');
  };
}
