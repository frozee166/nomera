"""Проверка переноса AGENTS.md в docs/ (шаг 19): каждый путь к файлу и каждый эндпоинт,
упомянутый в старом AGENTS.md, должен встречаться в новом AGENTS.md или в docs/*.md.

Запуск из корня репозитория (только стандартная библиотека):
    python tools/check_docs_moved.py                 # старый файл — AGENTS.md из коммита e05700c
    python tools/check_docs_moved.py --old REV:AGENTS.md
    python tools/check_docs_moved.py --old-file путь/к/старому.md
Код выхода 1 — что-то потеряно (список печатается)."""
import argparse
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXT = r"(?:py|mjs|js|css|html|json|md|webp|zip|png|ini|txt)"
PATH_RE = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)*[\w.*<>-]+\." + EXT + r"(?![\w])")
DIR_RE = re.compile(r"`((?:[\w.-]+/)+)`")
EP_RE = re.compile(r"(?<![\w.])/(?:api|ws|webhook|health|static)(?:/[^\s`)'\"|,;«»]*)?")


def tokens(text: str) -> tuple[set[str], set[str]]:
    paths = set(PATH_RE.findall(text)) | set(DIR_RE.findall(text))
    eps = set()
    for ep in EP_RE.findall(text):
        ep = ep.split("?")[0].rstrip(".:")
        eps.add(ep)
    return paths, eps


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default="e05700c:AGENTS.md")
    ap.add_argument("--old-file")
    a = ap.parse_args()
    if a.old_file:
        old = pathlib.Path(a.old_file).read_text(encoding="utf-8")
    else:
        old = subprocess.run(["git", "show", a.old], cwd=ROOT, capture_output=True, check=True,
                             encoding="utf-8").stdout
    new = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    new += "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "docs").glob("*.md")))
    paths, eps = tokens(old)
    lost = sorted(t for t in paths | eps if t not in new)
    print(f"Путей: {len(paths)}, эндпоинтов: {len(eps)}, потеряно: {len(lost)}")
    for t in lost:
        print("  нет:", t)
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(main())
