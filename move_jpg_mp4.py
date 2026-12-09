"""Перемещает медиафайлы (jpg/jpeg, png, heic/heif, mp4/mov) из корневой
папки `path` в подпапки, а не-медиафайлы перемещает в NOT-JPG-etc.

- Имя по шаблону "YYYY-MM-DD ..." -> папка YYYY_MM_DD (первая часть имени,
  дефисы заменяются подчёркиваниями):
  "2026-01-15 14-05-50_a51.jpg" -> "2026_01_15/2026-01-15 14-05-50_a51.jpg".
- Медиафайл без шаблона в имени (random.mp4, DSC_0042.jpg, IMG_0001.jpg)
  -> папка с годом создания файла, например "2026/random.mp4".
- Не-медиафайлы (txt, kml и т.п.) перемещаются в NOT-JPG-etc.
Коллизии получают суффикс -1, -2... (без перезаписи).
Запуск: python3 move_jpg_mp4.py [папка] [--dry-run]

Папка передаётся первым аргументом (можно после флага); если не указана —
берётся значение переменной `default_dir` в начале файла.
В конце печатается время выполнения; при превышении лимита 180 с скрипт
прерывается, при ошибке выводится сообщение о неудачном завершении.
"""

import os
import re
import sys
import time
from datetime import datetime
from shutil import move

default_dir = "/mnt/c/2026/"

DRY_RUN = "--dry-run" in sys.argv  # python3 move_jpg_mp4.py --dry-run

# Папка для обработки: первый аргумент без "--", иначе значение по умолчанию
_cli_args = [a for a in sys.argv[1:] if not a.startswith("--")]
path = (
    os.path.abspath(os.path.expanduser(_cli_args[0]))
    if _cli_args
    else default_dir
)

TIMEOUT_SECONDS = 180  # лимит выполнения: 3 минуты
start_time = time.monotonic()

NOT_MEDIA_DIR = "NOT-JPG-etc"

if not os.path.isdir(path):
    print(f"папка не найдена: {path}")
    sys.exit(1)


def fmt_elapsed(sec):
    if sec >= 60:
        m, s = divmod(sec, 60)
        if s < 0.05:
            return f"{int(m)} мин"
        return f"{int(m)} мин {s:.1f} с"
    return f"{sec:.1f} с"


def check_timeout():
    spent = time.monotonic() - start_time
    if spent > TIMEOUT_SECONDS:
        print(
            f"Скрипт прерван: превышено время выполнения "
            f"(лимит {TIMEOUT_SECONDS} с, затрачено {fmt_elapsed(spent)})"
        )
        sys.exit(124)


used_dsts = set()


def first_token(filename):
    stem = os.path.splitext(filename)[0]
    return stem.split()[0] if " " in stem else stem


def make_dir(filename):
    # 2026-01-15 14-05-50_a51.jpg -> 2026_01_15
    return first_token(filename).replace("-", "_")


def is_date_name(filename):
    # 2026-01-15 ... -> True; random.mp4, DSC_0042.jpg -> False
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", first_token(filename)))


def year_dir(filename):
    # Год создания файла; на /mnt/c (Windows) getctime = время создания
    ts = os.path.getctime(os.path.join(path, filename))
    return str(datetime.fromtimestamp(ts).year)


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


try:
    onlyfiles = sorted(
        f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f))
    )

    list_media = []
    list_not_media = []

    for f in onlyfiles:
        low = f.lower()
        if low.endswith((".jpg", ".jpeg", ".png", ".heic", ".heif", ".mp4", ".mov")):
            list_media.append(f)
        else:
            list_not_media.append(f)

    for f in list_media:
        check_timeout()
        if is_date_name(f):
            move_file(f, make_dir(f))
        else:
            move_file(f, year_dir(f))

    for f in list_not_media:
        check_timeout()
        move_file(f, NOT_MEDIA_DIR)
except Exception as e:
    print(f"Скрипт завершился с ошибкой: {type(e).__name__}: {e}")
    sys.exit(1)

print(f"Скрипт выполнен успешно за {fmt_elapsed(time.monotonic() - start_time)}")
