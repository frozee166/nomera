/* Отладочная страница стенда: ?scenario=cars_quads. Каждая машина × каждый вид из настоящего
   каталога, номер рисуется тем же renderCar, что в приложении. Углы можно подвинуть и скопировать;
   файлы из браузера не меняются. */
import { renderCar, VIEW_LABELS } from '/static/js/car-view.js';

const SAMPLES = {
  RU: { country: 'RU', display: 'А777АА 777', rarity: 'epic' },
  UA: { country: 'UA', display: 'AA 1234 KA', rarity: 'rare' },
  BY: { country: 'BY', display: '1234 AB-7', rarity: 'rare' },
  KZ: { country: 'KZ', display: '123 ABC 02', rarity: 'rare' },
  GE: { country: 'GE', display: 'AB-123-CD', rarity: 'common' },
};
const $ = (s) => document.querySelector(s);
const cars = await (await fetch('/preview/cars_quads.json')).json();
const sample = () => ($('#noplate').checked ? null : SAMPLES[$('#country').value]);

$('#country').innerHTML = Object.keys(SAMPLES).map((c) => `<option>${c}</option>`).join('');

function overlay(view) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'q');
  svg.setAttribute('viewBox', `0 0 ${view.size[0]} ${view.size[1]}`);
  svg.innerHTML = '<polygon></polygon>';
  svg.update = () => svg.firstChild.setAttribute('points', view.quad.map(([x, y]) => `${x * view.size[0]},${y * view.size[1]}`).join(' '));
  svg.update();
  return svg;
}

// Одна машина, один вид: renderCar с front = этот вид, чтобы контейнер имел его пропорции
function carBox(car, name) {
  const view = car.views[name];
  const box = renderCar({ ...car, views: { front: view } }, sample());
  const svg = overlay(view);
  svg.style.display = $('#frame').checked ? '' : 'none';
  box.append(svg);
  return { box, svg, view };
}

function paintGrid() {
  const grid = $('#grid');
  grid.innerHTML = '';
  let cells = 0;
  for (const car of cars) {
    const row = document.createElement('div');
    row.className = 'cq-row';
    row.innerHTML = `<b></b><div class="cq-cells"></div>`;
    row.firstChild.textContent = `${car.car_id}. ${car.title} (${car.image_url.split('/').pop()})`;
    for (const name of Object.keys(VIEW_LABELS)) {
      if (!car.views?.[name]) continue;
      const cell = document.createElement('button');
      cell.className = 'cq-cell';
      cell.dataset.car = car.car_id;
      cell.dataset.view = name;
      cell.append(carBox(car, name).box);
      cell.insertAdjacentHTML('beforeend', `<small>${VIEW_LABELS[name]}</small>`);
      cell.onclick = () => openEditor(car, name);
      row.lastChild.append(cell);
      cells++;
    }
    grid.append(row);
  }
  $('#count').textContent = `машин: ${cars.length}, видов: ${cells}. Нажмите на вид, чтобы поправить углы.`;
}

const convex = (q) => q.every((a, i) => {
  const b = q[(i + 1) % 4], c = q[(i + 2) % 4];
  return (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) > 0;
});

function openEditor(car, name) {
  const ed = $('#editor');
  const original = car.views[name].quad.map((p) => [...p]);
  ed.hidden = false;
  ed.innerHTML = `<div class="cq-bar"><b></b>
      <button class="btn ghost" data-a="close">Закрыть</button>
      <button class="btn ghost" data-a="reset">Сбросить</button>
      <label><input type="checkbox" data-a="zoom" checked> крупно</label></div>
    <div class="cq-stage"><div class="cq-zoom"></div></div>
    <div class="cq-bar"><button class="btn" data-a="copy">Скопировать JSON</button><span data-a="msg"></span></div>
    <textarea readonly></textarea>
    <p class="cq-bar">Вставьте фрагмент в data/cars_catalog.json: машина ${car.car_id}, views.${name}.</p>`;
  ed.querySelector('b').textContent = `${car.title}: ${VIEW_LABELS[name]}`;
  const zoom = ed.querySelector('.cq-zoom'), text = ed.querySelector('textarea'), msg = ed.querySelector('[data-a="msg"]');
  const { box, svg, view } = carBox(car, name);
  svg.style.display = '';
  zoom.append(box);

  // увеличение вокруг номера: считается по исходным углам, чтобы картинка не прыгала при перетаскивании
  let k = 1;
  const applyZoom = () => {
    k = ed.querySelector('[data-a="zoom"]').checked ? 3 : 1;
    const cx = original.reduce((s, p) => s + p[0], 0) / 4, cy = original.reduce((s, p) => s + p[1], 0) / 4;
    zoom.style.transform = k === 1 ? '' : `translate(${(0.5 - cx * k) * 100}%, ${(0.5 - cy * k) * 100}%) scale(${k})`;
    handles.forEach((h) => { h.style.transform = `scale(${1 / k})`; });
  };

  const handles = view.quad.map((_, i) => {
    const h = document.createElement('div');
    h.className = 'cq-h';
    zoom.append(h);
    h.onpointerdown = (e) => { e.preventDefault(); h.setPointerCapture(e.pointerId); };
    h.onpointermove = (e) => {
      if (!h.hasPointerCapture(e.pointerId)) return;
      const r = zoom.getBoundingClientRect();
      const clamp = (v) => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;
      view.quad[i] = [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)];
      update();
    };
    return h;
  });

  const fragment = () => `"quad": ${JSON.stringify(view.quad)},\n"manual": true`;
  function update() {
    handles.forEach((h, i) => { h.style.left = view.quad[i][0] * 100 + '%'; h.style.top = view.quad[i][1] * 100 + '%'; });
    svg.update();
    box.relayout();
    text.value = fragment();
    msg.textContent = convex(view.quad) ? '' : 'Четырёхугольник вывернут: такой каталог не пройдёт проверку';
    msg.className = 'cq-warn';
  }

  ed.onclick = async (e) => {
    const a = e.target.dataset?.a;
    if (a === 'close') { view.quad = original; ed.hidden = true; ed.innerHTML = ''; }
    if (a === 'reset') { view.quad = original.map((p) => [...p]); update(); }
    if (a === 'zoom') applyZoom();
    if (a === 'copy') {
      try { await navigator.clipboard.writeText(fragment()); msg.className = ''; msg.textContent = 'Скопировано'; }
      catch { text.select(); msg.className = 'cq-warn'; msg.textContent = 'Буфер недоступен: скопируйте из поля ниже'; }
    }
  };
  applyZoom();
  update();
}

for (const id of ['country', 'frame', 'noplate']) $('#' + id).onchange = paintGrid;
paintGrid();
