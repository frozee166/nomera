/* Машина игрока на вкладке «Ещё» (шаг 12Б, шаг 13А). Это машина профиля, которую игрок выбрал в гараже;
   та же, что в его карточке топа: GET /api/top/me (car, car_plate, profile_car_view).
   Переключение вида здесь сохраняет ракурс как основной (POST /api/profile/car) с задержкой SAVE_DELAY:
   быстрые нажатия дают один запрос. profile.js перерисовывает «Ещё» целиком, поэтому готовый блок
   хранится здесь и вставляется заново. */
import { $, api, esc, toast } from './api.js';
import { renderCarViewer } from './car-view.js';
import { setMyPlace } from './profile.js';
import { onSync } from './live.js';

const SAVE_DELAY = 800;
let node = null, key = '', pending = false, timer = 0, saved = null;

export function paintProfileCar() {
  const slot = $('#more-car');
  if (slot) slot.replaceChildren(...(node ? [node] : []));
}

function saveView(carId, view) {
  clearTimeout(timer);
  if (view === saved) return;
  timer = setTimeout(async () => {
    try {
      const r = await api('/api/profile/car', { method: 'POST', body: { car_id: carId, view } });
      saved = r.profile_car_view;
      key = JSON.stringify([r.car, r.car_plate, r.profile_car_view]);
      document.dispatchEvent(new CustomEvent('profilecar:changed'));
    } catch (e) {
      toast(e.message);   // вид на экране остаётся, основным останется прежний
    }
  }, SAVE_DELAY);
}

// Шаг 24: машина профиля могла смениться на другом устройстве — блок на открытом «Ещё» перечитывается
onSync(['cars', 'profile'], () => {
  if ($('#tab-more')?.classList.contains('active') && !$('#more-home')?.hidden) refreshProfileCar();
});

export async function refreshProfileCar() {
  if (pending) return;
  pending = true;
  try {
    const d = await api('/api/top/me?kind=score');
    setMyPlace(d.place);   // место на карточке «Мой профиль» (шаг 17Б)
    const next = JSON.stringify([d.car, d.car_plate, d.profile_car_view ?? null]);
    if (next === key) return;
    key = next;
    clearTimeout(timer);
    node = null;
    saved = d.profile_car_view ?? null;
    // car_auto (шаг 18Г): машина в топе взята из гаража, игрок её не выбирал — здесь подсказка
    if (d.car && !d.car_auto) {
      const carId = d.car.car_id;
      node = document.createElement('div');
      node.className = 'card prof-car';
      node.innerHTML = `<div class="prof-car-title"><b>Моя машина</b><small>${esc(d.car.title)}</small></div>`;
      node.append(renderCarViewer(d.car, d.car_plate || null, {
        view: saved || undefined,
        onView: (view) => saveView(carId, view),
      }));
    } else {
      // Машина не выбрана: подсказка, где её поставить (в профиле и в топе машины нет)
      node = document.createElement('div');
      node.className = 'card prof-car none';
      node.innerHTML = `<div class="prof-car-title"><b>Моя машина</b></div>
        <p>Машина не выбрана. Поставьте её в профиль в гараже: она появится здесь и в топе.</p>
        <button class="btn ghost" type="button">Мой гараж</button>`;
      node.querySelector('button').onclick = () => document.dispatchEvent(new CustomEvent('screen', { detail: 'garage' }));
    }
    paintProfileCar();
  } catch {
    /* блок второстепенный: при сбое остаётся то, что было */
  } finally {
    pending = false;
  }
}
