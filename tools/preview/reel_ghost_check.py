"""Проверка «призрака» после остановки барабана (экран «Крутить»).

Запускает headless Edge как телефон (390×844, DPR 2,77), делает серию прокруток на стенде
(`python tools/preview/server.py` должен работать) с разной редкостью (cookie preview_spin_force)
и задержкой ответа, снимает кадры экрана (CDP screencast, 30–60 в секунду) вокруг остановки
и ещё секунду после, и сравнивает каждый кадр с финальным (последним кадром записи, через 1,1–1,3 с
после остановки) в области номера.

Две проверки, обе обязаны пройти:
1) слои символа (DOM, каждый кадр requestAnimationFrame): символ нарисован тремя копиями ленты
   (светлое и тёмное тиснение и сам знак); после того как сам знак встал в финальное положение,
   ни одна копия того же символа не должна быть сдвинута на 0,5 физического пикселя и больше,
   а в последнем кадре вращения все копии совпадают — иначе это и есть «призрак»;
2) пиксели: каждый кадр после остановки (до +1,1 с) совпадает с финальным кадром в области номера.
Справочно по каждому символу (в своей колонке) считаются кадры, где тёмные штрихи уже на месте,
а бледная копия ещё отличается; они красные на контактном листе.
Снег (#snow), снежная шапка номера, бонус-снежинка (.gsnow)
и вспышка редкости (.flash) на время проверки скрыты: это снег и свечение над номером, а не символы.

Только стандартная библиотека Python. Запуск:
    python tools/preview/reel_ghost_check.py [--spins 12] [--out tools/preview/ref/step18e] [--tag after]
Код выхода 1, если хоть одна прокрутка не прошла проверку 1 или 2.
"""
import argparse, base64, json, os, shutil, socket, struct, subprocess, sys, tempfile, time, urllib.parse, urllib.request

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/microsoft-edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]
STAND = "http://127.0.0.1:8800"
W, H, DPR = 390, 844, 2.77
RARITIES = ["common", "rare", "epic", "legendary", "mythic"]
DELAYS = [200, 1000, 2500]
DIFF_LEVEL = 24      # отличие канала больше этого — пиксель отличается
DIFF_ALLOWED = 12    # столько отличающихся пикселей в кадре допускается (сглаживание)
# «ядро» штриха в ANALYZE_JS: сумма RGB < 150 — пиксель основного слоя знака (тиснение его не меняет)
INK_LANDED = .999   # совпадение ядра штрихов символа с финальным кадром, с которого символ «встал»
MIN_FPS = 30         # меньше кадров в секунду — прокрутка повторяется (до трёх попыток)


class WS:
    """Минимальный WebSocket-клиент (RFC 6455) для CDP: текстовые кадры, маска клиента."""
    def __init__(self, url):
        u = urllib.parse.urlparse(url)
        self.s = socket.create_connection((u.hostname, u.port or 80))
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
                        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.s.recv(1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError(head.decode(errors="replace"))
        self.buf = b""

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(1 << 20)
            if not chunk:
                raise ConnectionError("CDP закрыл соединение")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _frame(self, opcode, data):
        head = bytes([0x80 | opcode])
        n = len(data)
        head += bytes([0x80 | n]) if n < 126 else (bytes([0xFE]) + struct.pack(">H", n) if n < 65536 else bytes([0xFF]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data)) if n < 4096 else _xor(data, mask)
        self.s.sendall(head + mask + body)

    def send(self, text):
        self._frame(1, text.encode())

    def recv(self):
        parts = []
        while True:
            b0, b1 = self._read(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126: n = struct.unpack(">H", self._read(2))[0]
            elif n == 127: n = struct.unpack(">Q", self._read(8))[0]
            data = self._read(n)
            if op == 9: self._frame(10, data); continue
            if op == 8: raise ConnectionError("CDP закрыл соединение")
            parts.append(data)
            if b0 & 0x80:
                return b"".join(parts).decode()


def _xor(data, mask):
    # быстрый XOR длинного тела через целые числа
    full = (mask * (len(data) // 4 + 1))[:len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(full, "big")).to_bytes(len(data), "big")


class CDP:
    def __init__(self, ws):
        self.ws, self.n, self.frames, self.recording = ws, 0, [], False

    def cmd(self, method, **params):
        self.n += 1
        my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("method") == "Page.screencastFrame":
                p = msg["params"]
                if self.recording:
                    self.frames.append((p["metadata"]["timestamp"] * 1000, p["data"]))
                self.n += 1
                self.ws.send(json.dumps({"id": self.n, "method": "Page.screencastFrameAck", "params": {"sessionId": p["sessionId"]}}))
                continue
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def js(self, code):
        r = self.cmd("Runtime.evaluate", expression=f"(async()=>{{{code}}})()", awaitPromise=True, returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description") or r["exceptionDetails"])
        return r.get("result", {}).get("value")


# Одна прокрутка: задержка ответа, момент остановки (у #reel появился класс pending после spinning)
SPIN_JS = r"""
const DELAY = %d, sl = (ms) => new Promise((r) => setTimeout(r, ms));
const of = window.__origFetch || (window.__origFetch = window.fetch.bind(window));
window.fetch = async (u, o) => { const r = await of(u, o);
  if (String(u).includes('/api/spin') && o && o.method === 'POST' && !String(u).includes('claim')) await sl(DELAY);
  return r; };
const claim = [...document.querySelectorAll('[data-action="claim"]')].find((b) => b.offsetParent);
if (claim) { claim.click(); for (let i = 0; i < 50 && document.querySelector('#reel.pending'); i++) await sl(100); }
await sl(400);
const reel = document.querySelector('#reel');
let spinning = false, stopAt = null, rectSpin = null, rf = true;
// положение номера в последнем кадре вращения: в момент остановки карточка меняет разметку и номер сдвигается
// слои символа по кадрам: у символа три копии ленты (светлое, тёмное тиснение и сам знак) в окнах с одними x, y;
// запоминается сдвиг каждой копии (в экранных пикселях) в каждом кадре вращения
const layerLog = [];
const tick = (ts) => { if (!rf) return; const p = document.querySelector('#track .pl');
  if (stopAt == null && p && reel.classList.contains('spinning')) {
    const q = p.getBoundingClientRect(); rectSpin = [q.left, q.top, q.width, q.height];
    const k = q.width / 520, groups = {};
    for (const g of p.querySelectorAll('.pgs')) {
      const w = g.parentElement, key = w.getAttribute('x') + ',' + w.getAttribute('y');
      const m = /translateY\(([-\d.e]+)px\)/.exec(g.style.transform || '');
      (groups[key] = groups[key] || []).push(m ? +m[1] * k : 0);
    }
    layerLog.push([ts, Object.values(groups)]);
  }
  requestAnimationFrame(tick); };
requestAnimationFrame(tick);
const mo = new MutationObserver(() => {
  if (reel.classList.contains('spinning')) spinning = true;
  else if (spinning && stopAt == null && reel.classList.contains('pending')) stopAt = performance.now();
});
mo.observe(reel, { attributes: true, attributeFilter: ['class'] });
const t0 = performance.now();
[...document.querySelectorAll('[data-action="spin"]')].find((b) => b.offsetParent).click();
for (let i = 0; i < 300 && stopAt == null; i++) await sl(50);
await sl(1300);
mo.disconnect(); rf = false; window.fetch = of;
const pl = document.querySelector('#track .pl'), r = pl.getBoundingClientRect();
// колонки символов (окна .pg; у символа три слоя с одним x — берётся одно окно), от левого края номера
const cols = new Map();
for (const g of pl.querySelectorAll('svg.pg')) {
  const q = g.getBoundingClientRect(); cols.set(g.getAttribute('x') + ',' + g.getAttribute('y'), [q.left - r.left, q.right - r.left + 2]);
}
// «призрак» по слоям: после того как сам знак (последняя копия) встал в финальное положение, любая другая
// копия того же символа ещё не на месте. Считаются кадры и время до остановки последнего слоя.
const dpr = devicePixelRatio || 1;
let splitFrames = 0, splitMs = 0, splitPx = 0, splitFrom = null, splitTo = null;
if (layerLog.length) {
  const last = layerLog[layerLog.length - 1][1];
  last.forEach((fin, j) => {
    const mainOk = (k) => Math.abs(layerLog[k][1][j].at(-1) - fin.at(-1)) * dpr < .5;
    let mk = layerLog.length - 1; while (mk > 0 && mainOk(mk - 1)) mk--;
    for (let k = mk; k < layerLog.length; k++) {
      const off = Math.max(...layerLog[k][1][j].map((v, c) => Math.abs(v - fin[c]))) * dpr;
      if (off >= .5) { const t = layerLog[k][0]; splitFrom = splitFrom == null ? t : Math.min(splitFrom, t); splitTo = Math.max(splitTo ?? t, t); splitFrames++; splitMs = Math.max(splitMs, layerLog[k][0] - layerLog[mk][0]); splitPx = Math.max(splitPx, off); }
    }
    // в последнем кадре вращения все копии символа должны совпадать
    const spread = (Math.max(...fin) - Math.min(...fin)) * dpr;
    if (spread >= .5) { splitFrames++; splitPx = Math.max(splitPx, spread); }
  });
}
return { t0: performance.timeOrigin + t0, layers: { frames: layerLog.length, split_frames: splitFrames, split_ms: Math.round(splitMs), split_px: +splitPx.toFixed(1),
  // окно расхождения слоёв относительно остановки (мс), для подписи кадров контактного листа
  win: splitFrom == null || stopAt == null ? null : [splitFrom - stopAt, splitTo - stopAt + 17] }, stop: stopAt == null ? null : performance.timeOrigin + stopAt,
  rect: [r.left, r.top, r.width, r.height], rect_spin: rectSpin, cols: [...cols.values()], cls: reel.className,
  plate: pl.getAttribute('aria-label') || pl.querySelector('[aria-label]')?.getAttribute('aria-label') || pl.textContent.trim() };
"""

# Анализ в странице: кадры по одному, сравнение с финальным в области номера, контактный лист
ANALYZE_JS = r"""
const A = window.__ga || (window.__ga = {});
const load = async (b64) => createImageBitmap(await (await fetch('data:image/png;base64,' + b64)).blob());
const crop = (bmp, rect) => { const k = bmp.width / innerWidth, [x, y, w, h] = rect.map((v) => Math.round(v * k));
  const c = new OffscreenCanvas(w, h), g = c.getContext('2d', { willReadFrequently: true });
  g.drawImage(bmp, x, y, w, h, 0, 0, w, h); return { c, d: g.getImageData(0, 0, w, h).data }; };
const ARG = %s;
if (ARG.op === 'ref') {
  if (ARG.reset) { A.refs = []; A.thumbs = []; A.cols = ARG.cols; }
  const r = crop(await load(ARG.png), ARG.rect); A.refs.push({ rect: ARG.rect, c: r.c, d: r.d }); return A.refs.length;
}
// эталон — финальный кадр той же разметки: до остановки последний кадр вращения, после — последний кадр записи
// (в момент остановки карточка меняет разметку и номер сдвигается); берётся пара, где знаки совпадают лучше
const bmp = await load(ARG.png);
let best = null;
for (const ref of A.refs) {
  const f = crop(bmp, ref.rect), a = f.d, b = ref.d;
  if (a.length !== b.length) continue;
  const W = f.c.width, k = W / ref.rect[2];
  // по каждой колонке символа: отличающиеся пиксели и совпадение тёмных штрихов (основной слой знака)
  const cols = A.cols.map(([x0, x1]) => ({ x0: Math.max(0, Math.floor(x0 * k)), x1: Math.min(W, Math.ceil(x1 * k)), diff: 0, dark: 0, darkRef: 0, both: 0 }));
  let diff = 0, maxd = 0, dark = 0, darkRef = 0, both = 0;
  for (let i = 0; i < a.length; i += 4) {
    const d = Math.max(Math.abs(a[i] - b[i]), Math.abs(a[i + 1] - b[i + 1]), Math.abs(a[i + 2] - b[i + 2]));
    const da = a[i] + a[i + 1] + a[i + 2] < 150, db = b[i] + b[i + 1] + b[i + 2] < 150, x = (i / 4) %% W;
    if (d > %d) diff++;
    if (d > maxd) maxd = d;
    dark += da; darkRef += db; both += da && db;
    for (const c of cols) if (x >= c.x0 && x < c.x1) { if (d > %d) c.diff++; c.dark += da; c.darkRef += db; c.both += da && db; }
  }
  const ink = both / Math.max(1, dark + darkRef - both);
  if (!best || ink > best.ink) best = { c: f.c, diff, maxd, ink,
    cols: cols.map((c) => ({ diff: c.diff, ink: +(c.both / Math.max(1, c.dark + c.darkRef - c.both)).toFixed(4) })) };
}
A.thumbs.push({ t: ARG.t, c: best.c, diff: best.diff });
return { diff: best.diff, maxd: best.maxd, ink: +best.ink.toFixed(4), cols: best.cols };
"""

SHEET_JS = r"""
const A = window.__ga, ARG = %s, th = A.thumbs.filter((x) => x.t >= ARG.from && x.t <= ARG.to);
const R = A.refs[0].c, cw = 360, ch = Math.round(cw * R.height / R.width) + 18, cols = 4, rows = Math.ceil(th.length / cols);
const c = new OffscreenCanvas(cw * cols, Math.max(1, rows) * ch), g = c.getContext('2d');
g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
const ST = new Map(ARG.status.map(([t, s]) => [t, s])), COL = { ghost: '#c00', move: '#666', ok: '#060' },
  TXT = { ghost: 'призрак', move: 'символы едут', ok: 'совпадает' };
th.forEach((x, i) => { const X = (i %% cols) * cw, Y = Math.floor(i / cols) * ch, s = ST.get(x.t) || 'ok';
  g.drawImage(x.c, X, Y + 18, cw, ch - 18);
  g.fillStyle = COL[s]; g.fillRect(X, Y, cw, 18);
  g.fillStyle = '#fff'; g.font = 'bold 13px sans-serif';
  g.fillText(`${x.t >= 0 ? '+' : ''}${Math.round(x.t)} мс · ${TXT[s]} · отличий ${x.diff}`, X + 6, Y + 13); });
const blob = await c.convertToBlob({ type: 'image/png' }), buf = new Uint8Array(await blob.arrayBuffer());
let s = ''; for (let i = 0; i < buf.length; i += 32768) s += String.fromCharCode(...buf.subarray(i, i + 32768));
return btoa(s);
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--spins", type=int, default=12)
    ap.add_argument("--out", default=os.path.join("tools", "preview", "ref", "step18e"))
    ap.add_argument("--tag", default="check", help="приставка имён контактных листов")
    ap.add_argument("--edge", default=next((p for p in EDGE_PATHS if os.path.exists(p)), None))
    ap.add_argument("--port", type=int, default=9341)
    a = ap.parse_args()
    try:
        urllib.request.urlopen(STAND + "/", timeout=5).close()
    except OSError:
        sys.exit(f"Стенд {STAND} не отвечает: запустите python tools/preview/server.py")
    if not a.edge:
        sys.exit("Не найден Edge: укажите --edge")
    os.makedirs(a.out, exist_ok=True)
    prof = tempfile.mkdtemp(prefix="reel-ghost-")
    proc = subprocess.Popen([a.edge, "--headless=new", f"--remote-debugging-port={a.port}", "--no-first-run",
                             f"--user-data-dir={prof}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results, worst = [], None
    try:
        page = None
        for _ in range(80):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{a.port}/json")) if t["type"] == "page")
                break
            except Exception:
                time.sleep(.25)
        c = CDP(WS(page["webSocketDebuggerUrl"]))
        c.cmd("Page.enable"); c.cmd("Runtime.enable"); c.cmd("Network.enable")
        c.cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=DPR, mobile=True)
        c.cmd("Network.setCookie", name="preview_scenario", value="full", url=STAND + "/")
        c.cmd("Page.navigate", url=STAND + "/?scenario=full")
        for _ in range(60):
            time.sleep(.5)
            try:
                if c.js("return !!document.querySelector('#reel') && !!document.querySelector('[data-action=\"spin\"]')"):
                    break
            except RuntimeError:
                pass
        time.sleep(1)
        c.js("document.querySelector('#snow')?.remove(); const s=document.createElement('style');"
             "s.textContent='.flash,.fx-snowcap,#snow,.gsnow{display:none!important}'; document.head.append(s);")
        for i in range(a.spins):
            for attempt in range(3):
                rarity, delay = RARITIES[i % len(RARITIES)], DELAYS[i % len(DELAYS)]
                c.cmd("Network.setCookie", name="preview_spin_force", value=rarity, url=STAND + "/")
                c.frames.clear(); c.recording = True
                c.cmd("Page.startScreencast", format="png", maxWidth=round(W * DPR), maxHeight=round(H * DPR), everyNthFrame=1)
                info = c.js(SPIN_JS % delay)
                c.cmd("Page.stopScreencast"); c.recording = False
                if info["stop"] is None:
                    results.append({"spin": i + 1, "rarity": rarity, "error": "барабан не остановился"}); break
                stop = info["stop"]
                # финальный кадр — последний кадр записи (1,1–1,3 с после остановки), тем же путём, что и остальные;
                # для кадров до смены разметки — последний кадр вращения (все ленты уже на месте)
                ref = max(c.frames)[1]
                c.js(ANALYZE_JS % (json.dumps({"op": "ref", "reset": True, "rect": info["rect"], "cols": info["cols"], "png": ref}), DIFF_LEVEL, DIFF_LEVEL))
                before = [f for f in c.frames if f[0] - stop < -5]
                if before and info.get("rect_spin"):
                    c.js(ANALYZE_JS % (json.dumps({"op": "ref", "rect": info["rect_spin"], "png": max(before)[1]}), DIFF_LEVEL, DIFF_LEVEL))
                frames = sorted((t - stop, d) for t, d in c.frames if -900 <= t - stop <= 1100)
                rows = []
                for t, d in frames:
                    m = c.js(ANALYZE_JS % (json.dumps({"op": "frame", "t": t, "png": d}), DIFF_LEVEL, DIFF_LEVEL))
                    rows.append((t, m))
                # Каждый символ отдельно: «символ встал» — с этого кадра его тёмные штрихи (основной слой знака)
                # совпадают с финальным кадром до конца. Отличия в его колонке после этого — «призрак».
                ncol = len(info["cols"])
                landed = []
                for j in range(ncol):
                    lk = next((k for k in range(len(rows)) if all(m["cols"][j]["ink"] >= INK_LANDED for _, m in rows[k:])), None)
                    landed.append(lk)
                if any(lk is None for lk in landed):
                    results.append({"spin": i + 1, "rarity": rarity, "error": "номер не совпал с финальным кадром"}); break
                status, ghost_ms, max_diff = [], 0, 0
                for k, (t, m) in enumerate(rows):
                    g = [j for j in range(ncol) if k >= landed[j] and m["cols"][j]["diff"] > DIFF_ALLOWED]
                    for j in range(ncol):
                        if k >= landed[j]:
                            max_diff = max(max_diff, m["cols"][j]["diff"])
                    for j in g:
                        ghost_ms = max(ghost_ms, round(t - rows[landed[j]][0]))
                    win = info["layers"].get("win")
                    split = bool(win) and win[0] <= t <= win[1]
                    status.append([t, "ghost" if g or split else ("move" if k < max(landed) else "ok")])
                gaps = [rows[k + 1][0] - rows[k][0] for k in range(len(rows) - 1)]
                fps = round(1000 / (sum(gaps) / len(gaps))) if gaps else 0
                after_stop = [m["diff"] for t, m in rows if t >= 0]
                lay = info["layers"]
                res = {"spin": i + 1, "rarity": rarity, "delay": delay, "plate": info["plate"], "frames": len(rows), "fps": fps,
                       # 1) слои символа (DOM, каждый кадр rAF): после остановки знака его тиснение ещё едет
                       "layer_split_frames": lay["split_frames"], "layer_split_ms": lay["split_ms"], "layer_split_px": lay["split_px"],
                       # 2) пиксели: каждый кадр после остановки (до +1,1 с) против финального кадра
                       "frames_after_stop": len(after_stop), "after_stop_bad_frames": sum(1 for d in after_stop if d > DIFF_ALLOWED),
                       "after_stop_max_diff_px": max(after_stop, default=0),
                       # 3) пиксели по символам до остановки (справочно, на контактном листе — красным)
                       "glyph_ghost_frames": sum(1 for _, s in status if s == "ghost"), "glyph_ghost_ms": ghost_ms,
                       "glyph_max_diff_px": max_diff}
                res["ghost"] = bool(res["layer_split_frames"] or res["after_stop_bad_frames"])
                if res["fps"] < MIN_FPS and attempt < 2:   # компьютер занят: кадров мало, прокрутка повторяется
                    print(f"прокрутка {i + 1}: {res['fps']} кадров/с, меньше {MIN_FPS} — повтор", flush=True); continue
                results.append(res)
                print(json.dumps(res, ensure_ascii=False), flush=True)
                if os.environ.get("REEL_DUMP"):
                    with open(os.environ["REEL_DUMP"], "a", encoding="utf-8") as fd:
                        fd.write(json.dumps({"spin": i + 1, "rows": [[t, m["cols"]] for t, m in rows]}) + "\n")
                score = (res["layer_split_ms"], res["layer_split_frames"], res["glyph_ghost_frames"], res["glyph_max_diff_px"])
                if worst is None or score > worst[0]:
                    png = c.js(SHEET_JS % json.dumps({"from": rows[min(landed)][0] - 100, "to": 1000, "status": status}))
                    worst = (score, res, png)
                break
        if worst:
            name = os.path.join(a.out, f"{a.tag}_sheet_worst.png")
            open(name, "wb").write(base64.b64decode(worst[2]))
            print(f"Контактный лист худшей прокрутки ({worst[1]['rarity']}, {worst[1]['plate']}): {name}")
    finally:
        proc.kill()
        time.sleep(.5)
        shutil.rmtree(prof, ignore_errors=True)
    ghosts = [r for r in results if r.get("ghost") or r.get("error")]
    print(f"Прокруток: {len(results)}, с «призраком» после остановки: {len(ghosts)}")
    sys.exit(1 if ghosts else 0)


if __name__ == "__main__":
    main()
