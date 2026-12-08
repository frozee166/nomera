/* Перспектива номера на машине (шаг 12Б): чистые функции без DOM. Проверка: node tools/check_quad.mjs.
   Четырёхугольник всегда в порядке: левый верхний, правый верхний, правый нижний, левый нижний. */

// Решение системы n×(n+1) методом Гаусса с выбором главного элемента. null, если система вырождена
function solve(m) {
  const n = m.length;
  for (let col = 0; col < n; col++) {
    let best = col;
    for (let r = col + 1; r < n; r++) if (Math.abs(m[r][col]) > Math.abs(m[best][col])) best = r;
    if (Math.abs(m[best][col]) < 1e-12) return null;
    [m[col], m[best]] = [m[best], m[col]];
    for (let r = 0; r < n; r++) {
      if (r === col) continue;
      const k = m[r][col] / m[col][col];
      for (let c = col; c <= n; c++) m[r][c] -= k * m[col][c];
    }
  }
  return m.map((row, i) => row[n] / row[i]);
}

/* CSS-преобразование прямоугольника (0,0),(w,0),(w,h),(0,h) в четыре точки quad (пиксели).
   Элементу нужен transform-origin: 0 0. Для вырожденного quad возвращает пустую строку. */
export function quadMatrix3d(w, h, quad) {
  const src = [[0, 0], [w, 0], [w, h], [0, h]];
  const rows = [];
  src.forEach(([x, y], i) => {
    const [u, v] = quad[i];
    rows.push([x, y, 1, 0, 0, 0, -u * x, -u * y, u]);
    rows.push([0, 0, 0, x, y, 1, -v * x, -v * y, v]);
  });
  const s = solve(rows);
  if (!s) return '';
  const [a, b, c, d, e, f, g, k] = s;   // H = [[a,b,c],[d,e,f],[g,k,1]]
  return `matrix3d(${[a, d, 0, g, b, e, 0, k, 0, 0, 1, 0, c, f, 0, 1].join(',')})`;
}

/* Прямоугольник с пропорциями quad, в который целиком помещается номер w×h.
   Номер кладётся по центру и не растягивается: пропорции букв сохраняются. */
export function fitRect(w, h, quad) {
  const len = (p, q) => Math.hypot(q[0] - p[0], q[1] - p[1]);
  const [tl, tr, br, bl] = quad;
  const aspect = (len(tl, tr) + len(bl, br)) / (len(tl, bl) + len(tr, br));
  return w / h > aspect ? { w, h: w / aspect } : { w: h * aspect, h };
}
