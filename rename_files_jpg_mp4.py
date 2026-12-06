"""Переименовывает медиафайлы в папке `path` по дате съёмки.

- jpg/jpeg: дата/время из EXIF (DateTimeOriginal) + суффикс камеры (a51, iph15...);
- VID_*.mp4: дата из имени файла VID_YYYYMMDD_HHMMSS[_суффикс];
- прочие mp4: нормализация старых и PXL-форматов имени;
- mov: дата из метаданных (exiftool, если установлен), иначе разбор имени файла.

Целевое имя: "YYYY-MM-DD HH-MM-SS[_камера][ суффикс].расширение".
Повторный запуск безопасен (идемпотентен), коллизии получают суффикс -1, -2...
Запуск: python3 rename_files_jpg_mp4.py [--dry-run]
"""

import os
import re
import subprocess
import sys
from datetime import datetime

from PIL import Image

DRY_RUN = "--dry-run" in sys.argv  # python3 rename_files_jpg_mp4.py --dry-run

path = "/mnt/c/2026-1/"

CAMERAS = {
    "SM-A515F": "a51",
    "SM-A505FM": "a50",
    "iPhone 7": "iph7",
    "iPhone 8": "iph8",
    "iPhone 11 Pro": "iph11",
    "iPhone 13": "iph13",
    "iPhone 15": "iph15",
    "SM-A325F": "a32",
    "CH7n": "c18p",
    "CK7n": "c20p",
}

used_names = set()


def fmt_date(d):
    # 20260115 -> 2026-01-15
    return f"{d[0:4]}-{d[4:6]}-{d[6:8]}"


def fmt_time(t):
    # 140550 -> 14-05-50
    return f"{t[0:2]}-{t[2:4]}-{t[4:6]}"


def as_text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def detect_source(camera):
    for key, value in CAMERAS.items():
        if key in camera:
            return value
    return ""


def unique_target(base, ext, current):
    name = f"{base}{ext}"
    if name == current:
        return None
    full = os.path.join(path, name)
    current_full = os.path.join(path, current)
    count = 1
    while name in used_names or os.path.exists(full):
        if name not in used_names and os.path.samefile(full, current_full):
            return None
        name = f"{base}-{count}{ext}"
        full = os.path.join(path, name)
        count += 1
    used_names.add(name)
    return name


def do_rename(current, base, ext):
    target = unique_target(base, ext, current)
    if target is None:
        print(f"{current} - > (уже переименовано)")
        return
    if DRY_RUN:
        print(f"{current} - > {target} (dry-run)")
        return
    try:
        os.rename(os.path.join(path, current), os.path.join(path, target))
    except OSError as e:
        print(f"{current}: ошибка переименования: {e}")
        return
    print(f"{current} - > {target}")


onlyfiles = sorted(
    f for f in os.listdir(path) if os.path.isfile(os.path.join(path, f))
)

list_jpg = []
list_mp4 = []
list_mp4_2 = []
list_mov = []

for f in onlyfiles:
    low = f.lower()
    if low.endswith((".jpg", ".jpeg")):
        list_jpg.append(f)
    elif low.startswith("vid_") and low.endswith(".mp4"):
        list_mp4.append(f)
    elif low.endswith(".mp4"):
        list_mp4_2.append(f)
    elif low.endswith(".mov"):
        list_mov.append(f)

for f in list_jpg:
    try:
        with Image.open(os.path.join(path, f)) as im:
            exif = im._getexif() or {}
    except OSError as e:
        print(f"{f}: не удалось открыть: {e}")
        continue

    source_name = detect_source(as_text(exif.get(272, "")))
    dt_str = exif.get(36867)
    if not dt_str:
        print(f"{f} has not exif")
        continue
    try:
        dt = datetime.strptime(as_text(dt_str), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        print(f"{f}: неожиданный формат даты EXIF: {dt_str}")
        continue
    base = dt.strftime("%Y-%m-%d %H-%M-%S")
    if source_name:
        base = f"{base}_{source_name}"
    do_rename(f, base, ".jpg")

for f in list_mp4:
    # VID_20211229_140550[_add].mp4
    stem, _ = os.path.splitext(f)
    m = re.match(r"^VID_(\d{8})_(\d{6})(?:_(.+))?$", stem)
    if not m:
        print(f"{f}: неожиданный формат имени, пропуск")
        continue
    base = f"{fmt_date(m.group(1))} {fmt_time(m.group(2))}"
    add = m.group(3)
    if add:
        base = f"{base} {add}"
    do_rename(f, base, ".mp4")

for f in list_mp4_2:
    # 2026-01-15 14-05-50[ None| N].mp4, 20260115_140550[_num].mp4, PXL_20260115_140550.mp4
    stem, _ = os.path.splitext(f)
    m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2})\s+None$", stem)
    if m:
        do_rename(f, m.group(1), ".mp4")
        continue
    if re.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}(?:-\d+)?(?:\s+\S+)*", stem
    ):
        print(f"{f} - > (уже переименовано)")
        continue
    m = re.match(r"^(?:PXL_)?(\d{8})_(\d{6})(?:_(.+))?$", stem)
    if m:
        base = f"{fmt_date(m.group(1))} {fmt_time(m.group(2))}"
        add = m.group(3)
        if add and add != "None":
            base = f"{base} {add}"
        do_rename(f, base, ".mp4")
        continue
    print(f"{f}: неожиданный формат имени, пропуск")

for f in list_mov:
    file_path = os.path.join(path, f)

    # Получаем дату съёмки из метаданных (exiftool), иначе разбираем имя файла
    date_time = ""
    try:
        for tag in ("-DateTimeOriginal", "-CreateDate"):
            result = subprocess.run(
                ["exiftool", "-s3", tag, file_path],
                capture_output=True,
                text=True,
                timeout=30,
            )
            lines = result.stdout.strip().splitlines()
            if lines:
                date_time = lines[0][:19]
                break
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass

    if date_time:
        try:
            dt = datetime.strptime(date_time, "%Y:%m:%d %H:%M:%S")
            do_rename(f, dt.strftime("%Y-%m-%d %H-%M-%S"), ".mov")
            continue
        except ValueError:
            pass

    # Проверяем исходный формат имени:
    # 2025-01-04 13.16.44.mov
    stem, _ = os.path.splitext(f)

    m = re.match(r"^(\d{4}-\d{2}-\d{2}) (\d{2})\.(\d{2})\.(\d{2})$", stem)

    if m:
        do_rename(
            f,
            f"{m.group(1)} {m.group(2)}-{m.group(3)}-{m.group(4)}",
            ".mov"
        )
        continue

    # Проверяем, не переименован ли файл ранее:
    # 2025-01-04 13-16-44.mov
    if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}(?:-\d+)?", stem):
        print(f"{f} - > (уже переименовано)")
        continue

    print(f"{f}: неожиданный формат имени, пропуск")