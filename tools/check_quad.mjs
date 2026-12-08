/* Проверка static/js/quad.js. Запуск из корня проекта: node tools/check_quad.mjs */

// Куда matrix3d переносит точку (матрица записана по столбцам)
function apply(css, [x, y]) {
  const m = css.slice('matrix3d('.length, -1).split(',').map(Number);
  const w = m[3] * x + m[7] * y + m[15];
  return [(m[0] * x + m[4] * y + m[12]) / w, (m[1] * x + m[5] * y + m[13]) / w];
}

export function check({ quadMatrix3d, fitRect }, rounds = 2000) {
  const errors = [];
  let seed = 12345;
  const rand = () => (seed = (seed * 48271) % 2147483647) / 2147483647;   // повторяемый
  let worst = 0;

  for (let i = 0; i < rounds; i++) {
    const w = 20 + rand() * 400, h = 10 + rand() * 120;
    const x = rand() * 800, y = rand() * 800, qw = 30 + rand() * 300, qh = 15 + rand() * 120;
    const j = (size) => (rand() - 0.5) * size * 0.4;   // перспектива: каждый угол сдвинут независимо
    const quad = [[x + j(qw), y + j(qh)], [x + qw + j(qw), y + j(qh)],
      [x + qw + j(qw), y + qh + j(qh)], [x + j(qw), y + qh + j(qh)]];
    const css = quadMatrix3d(w, h, quad);
    [[0, 0], [w, 0], [w, h], [0, h]].forEach((p, k) => {
      const [u, v] = apply(css, p);
      worst = Math.max(worst, Math.hypot(u - quad[k][0], v - quad[k][1]));
    });
  }
  if (!(worst <= 0.01)) errors.push(`углы расходятся на ${worst} px`);

  // прямоугольник: только сдвиг и масштаб
  const css = quadMatrix3d(200, 50, [[30, 40], [430, 40], [430, 190], [30, 190]]);
  const m = css.slice('matrix3d('.length, -1).split(',').map(Number);
  const want = [2, 0, 0, 0, 0, 3, 0, 0, 0, 0, 1, 0, 30, 40, 0, 1];
  if (m.some((v, i) => Math.abs(v - want[i]) > 1e-9)) errors.push(`прямоугольник: ${css}`);

  // номер вписывается без растяжения
  const q = [[0, 0], [400, 0], [400, 100], [0, 100]];
  const wide = fitRect(200, 40, q), tall = fitRect(120, 40, q);
  if (wide.w !== 200 || Math.abs(wide.h - 50) > 1e-9) errors.push('fitRect: широкий номер');
  if (tall.h !== 40 || Math.abs(tall.w - 160) > 1e-9) errors.push('fitRect: узкий номер');

  if (quadMatrix3d(10, 10, [[0, 0], [0, 0], [0, 0], [0, 0]]) !== '') errors.push('вырожденный quad');
  return { ok: errors.length === 0, worst, errors };
}

if (typeof process !== 'undefined' && process.versions?.node) {
  // quad.js читается как текст, чтобы Node не требовал package.json с "type": "module"
  const { readFile } = await import('node:fs/promises');
  const source = await readFile(new URL('../static/js/quad.js', import.meta.url), 'utf8');
  const quad = await import('data:text/javascript,' + encodeURIComponent(source));
  const result = check(quad);
  console.log(result.ok ? `OK: наибольшее расхождение углов ${result.worst.toExponential(2)} px`
    : 'ОШИБКИ:\n - ' + result.errors.join('\n - '));
  process.exit(result.ok ? 0 : 1);
}
