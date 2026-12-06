"""Перемещает jpg/jpeg, mp4/mov и png из корневой папки `path` в подпапки по дате.

Имя подпапки — первая часть имени файла (дата), дефисы заменяются на подчёркивания:
"2026-01-15 14-05-50_a51.jpg" -> "2026_01_15/2026-01-15 14-05-50_a51.jpg".
Файлы с префиксом IMG_ (не переименованные) и не-медиафайлы пропускаются
с сообщением в консоль. Коллизии получают суффикс -1, -2... (без перезаписи).
Запуск: python3 move_jpg_mp4.py [--dry-run]
"""

import os
import sys
from shutil import move

DRY_RUN = "--dry-run" in sys.argv  # python3 move_jpg_mp4.py --dry-run

path = "/mnt/c/2026/"

used_dsts = set()


def make_dir(filename):
    # 2026-01-15 14-05-50_a51.jpg -> 2026_01_15
    # photo.png (без пробела) -> photo
    stem = os.path.splitext(filename)[0]
    first = stem.split()[0] if " " in stem else stem
    return first.replace("-", "_")


def move_file(f, dir_name):
    src = os.path.join(path, f)
    dst_dir = os.path.join(path, dir_name)
    base, ext = os.path.splitext(f)
    dst = os.path.join(dst_dir, f)
    count = 1
    while os.path.exists(dst) or dst in used_dsts:
        dst = os.path.join(dst_dir, f"{base}-{count}{ext}")
        count += 1
    used_dsts.add(dst)
    rel = os.path.relpath(dst, path)
    if DRY_RUN:
        print(f"{f} - > {rel} (dry-run)")
        return
    try:
        os.makedirs(dst_dir, exist_ok=True)
        move(src, dst)
    except OSError as e:
        print(f"{f}: ошибка перемещения: {e}")
        return
    print(f"{f} - > {rel}")


onlyfiles = sorted(
    f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f))
)

list_jpg = []
list_mp4 = []
list_png = []

for f in onlyfiles:
    if f.startswith("IMG_"):
        print(f"{f}: пропуск (IMG_, не переименован)")
        continue
    low = f.lower()
    if low.endswith((".jpg", ".jpeg")):
        list_jpg.append(f)
    elif low.endswith((".mp4", ".mov")):
        list_mp4.append(f)
    elif low.endswith(".png"):
        list_png.append(f)
    else:
        print(f"{f}: пропуск (не медиа)")

for f in list_jpg + list_mp4 + list_png:
    move_file(f, make_dir(f))
