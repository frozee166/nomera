/* Машина игрока на вкладке «Ещё» (шаг 12Б). Та же, что в его карточке топа: GET /api/top/me.
   profile.js перерисовывает «Ещё» целиком, поэтому готовый блок хранится здесь и вставляется заново. */
import { $, api, esc } from './api.js';
import { renderCarViewer } from './car-view.js';

let node = null, key = '', pending = false;

export function paintProfileCar() {
  const slot = $('#more-car');
  if (slot) slot.replaceChildren(...(node ? [node] : []));
}

export async function refreshProfileCar() {
  if (pending) return;
  pending = true;
  try {
    const d = await api('/api/top/me?kind=score');
    const next = JSON.stringify([d.car, d.car_plate]);
    if (next === key) return;
    key = next;
    const view = node?.querySelector('.cvw')?.view();
    node = null;
    if (d.car) {
      node = document.createElement('div');
      node.className = 'card prof-car';
      node.innerHTML = `<div class="prof-car-title"><b>Моя машина</b><small>${esc(d.car.title)}</small></div>`;
      node.append(renderCarViewer(d.car, d.car_plate || null, { view }));
    }
    paintProfileCar();
  } catch {
    /* блок второстепенный: при сбое остаётся то, что было */
  } finally {
    pending = false;
  }
}
