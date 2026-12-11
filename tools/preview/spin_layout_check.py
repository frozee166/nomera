"""Проверка раскладки экрана «Крутить» (шаг 18Ж): номер не сдвигается ни при прокрутке, ни при остановке.

Headless Edge с DPR 2,77 на запущенном стенде (python tools/preview/server.py), ширина 390 и 360 CSS px.
Для каждой ширины: экран до первой прокрутки (скриншот), затем прокрутки обычной и эпической редкости
с ответом сервера через 0,2 / 1 / 2,5 с. В каждом кадре requestAnimationFrame от нажатия до 1,2 с после
остановки записывается положение барабана и плашки номера; меняться оно не должно. После остановки
блоки карточки (барабан, строка редкости, кнопки, счётчик бесплатных) сравниваются с экраном до прокрутки:
положение и высота должны совпасть. Скриншоты — tools/preview/ref/step18j/ (в git не попадают).
Кнопка «На склад» не пересоздаётся и после остановки только плавно проявляется (прозрачность
не падает), иначе — «моргает». Код выхода 1 при любом сдвиге или моргании. Запуск: python tools/preview/spin_layout_check.py
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reel_ghost_check import CDP, WS, EDGE_PATHS, STAND  # noqa: E402

DPR, H = 2.77, 844
WIDTHS = (390, 360)
CASES = [("common", 200), ("common", 1000), ("common", 2500), ("epic", 200), ("epic", 1000), ("epic", 2500)]
EPS = 0.05   # CSS px

BLOCKS_JS = r"""
const R = (s) => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return [+b.top.toFixed(2), +b.height.toFixed(2)]; };
return { stage: R('#spin-stage'), reel: R('#reel'), plate: R('#track .pl'), res: R('#res'), actions: R('#spin-actions'), free: R('#free-line') };
"""

SPIN_JS = r"""
const DELAY = %d, sl = (ms) => new Promise((r) => setTimeout(r, ms));
const of = window.__origFetch || (window.__origFetch = window.fetch.bind(window));
window.fetch = async (u, o) => { if (String(u).includes('/api/spin') && o && o.method === 'POST' && !String(u).includes('claim')) await sl(DELAY); return of(u, o); };
const claim = document.querySelector('[data-action="claim"]:not(:disabled)');
if (claim) { claim.click(); for (let i = 0; i < 60 && document.querySelector('#reel.pending'); i++) await sl(100); await sl(400); }
const top = (s) => { const e = document.querySelector(s); return e ? +e.getBoundingClientRect().top.toFixed(2) : null; };
const reel = new Set(), plate = new Set(); let run = true, frames = 0;
// «На склад» не должна моргать: тот же элемент всё время, после остановки прозрачность только растёт
const claim0 = document.querySelector('.spin-claim'), ops = []; let stopAt = null, replaced = false;
const tick = () => {
  if (!run) return; frames++; reel.add(top('#reel')); plate.add(top('#track .pl'));
  const b = document.querySelector('.spin-claim'); if (b !== claim0) replaced = true;
  if (stopAt == null && document.querySelector('#reel.pending')) stopAt = frames;
  if (stopAt != null && b) ops.push(+getComputedStyle(b).opacity);
  requestAnimationFrame(tick);
};
requestAnimationFrame(tick);
[...document.querySelectorAll('[data-action="spin"]')].find((b) => b.offsetParent).click();
for (let i = 0; i < 200 && !document.querySelector('#reel.pending'); i++) await sl(25);
const stopped = !!document.querySelector('#reel.pending');
await sl(1200); run = false;
let dips = 0; for (let i = 1; i < ops.length; i++) if (ops[i] < ops[i - 1] - 0.001) dips++;
return { stopped, frames, reel: [...reel], plate: [...plate], claim_replaced: replaced, claim_dips: dips, claim_last: ops.at(-1) };
"""


def shot(c, path):
    data = c.cmd("Page.captureScreenshot", format="png")["data"]
    with open(path, "wb") as f:
        f.write(base64.b64decode(data))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join("tools", "preview", "ref", "step18j"))
    ap.add_argument("--edge", default=next((p for p in EDGE_PATHS if os.path.exists(p)), None))
    ap.add_argument("--port", type=int, default=9343)
    a = ap.parse_args()
    try:
        urllib.request.urlopen(STAND + "/", timeout=5).close()
    except OSError:
        sys.exit(f"Стенд {STAND} не отвечает: запустите python tools/preview/server.py")
    if not a.edge:
        sys.exit("Не найден Edge: укажите --edge")
    os.makedirs(a.out, exist_ok=True)
    prof = tempfile.mkdtemp(prefix="spin-layout-")
    proc = subprocess.Popen([a.edge, "--headless=new", f"--remote-debugging-port={a.port}", "--no-first-run",
                             f"--user-data-dir={prof}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    bad = 0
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
        for w in WIDTHS:
            c.cmd("Emulation.setDeviceMetricsOverride", width=w, height=H, deviceScaleFactor=DPR, mobile=True)
            c.cmd("Network.setCookie", name="preview_scenario", value="full", url=STAND + "/")
            c.cmd("Network.deleteCookies", name="preview_spin_force", url=STAND + "/")
            # стенд изредка не отдаёт один из модулей и страница остаётся на «Загрузка…»: тогда загружаем заново
            for _ in range(3):
                c.cmd("Page.navigate", url=STAND + "/?scenario=full")
                ready = False
                for _ in range(30):
                    time.sleep(.5)
                    try:
                        ready = c.js("return !!document.querySelector('#reel') && !!document.querySelector('[data-action=\"spin\"]')")
                    except RuntimeError:
                        ready = False
                    if ready:
                        break
                if ready:
                    break
            else:
                sys.exit(f"{w} px: экран «Крутить» не загрузился за три попытки")
            time.sleep(1)
            c.js("document.querySelector('#snow')?.remove(); const s=document.createElement('style');"
                 "s.textContent='#snow,.gsnow{display:none!important}'; document.head.append(s);")
            # стенд стартует с выпавшим номером: сначала на склад, чтобы получить экран до первой прокрутки
            c.js("const b=document.querySelector('[data-action=\"claim\"]:not(:disabled)'); if(b){b.click();"
                 "for(let i=0;i<60&&document.querySelector('#reel.pending');i++) await new Promise(r=>setTimeout(r,100));}"
                 "await new Promise(r=>setTimeout(r,3500));")  # тост «Номер добавлен на склад» уходит
            idle = c.js(BLOCKS_JS)
            shot(c, os.path.join(a.out, f"{w}_idle.png"))
            print(f"{w} px, до прокрутки: {json.dumps(idle, ensure_ascii=False)}")
            for rarity, delay in CASES:
                c.cmd("Network.setCookie", name="preview_spin_force", value=rarity, url=STAND + "/")
                r = c.js(SPIN_JS % delay)
                after = c.js(BLOCKS_JS)
                moved = len(r["reel"]) != 1 or len(r["plate"]) != 1 or abs(r["reel"][0] - idle["reel"][0]) > EPS \
                    or abs(r["plate"][0] - idle["plate"][0]) > EPS
                diff = [k for k in ("stage", "reel", "plate", "res", "actions", "free")
                        if any(abs(x - y) > EPS for x, y in zip(after[k], idle[k]))]
                blink = r["claim_replaced"] or r["claim_dips"] > 0 or r["claim_last"] != 1
                ok = r["stopped"] and not moved and not diff and not blink
                bad += not ok
                print(f"{w} px {rarity:9} {delay:5} мс: кадров {r['frames']}, барабан {r['reel']}, номер {r['plate']}, "
                      f"отличия блоков: {diff or 'нет'}, «На склад»: {'моргает' if blink else 'плавно'} — {'OK' if ok else 'ОШИБКА'}")
                if delay == 1000:
                    shot(c, os.path.join(a.out, f"{w}_{rarity}_after.png"))
    finally:
        proc.terminate()
    print(f"Итого: {'сдвигов и моргания нет' if not bad else f'с ошибкой {bad}'}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
