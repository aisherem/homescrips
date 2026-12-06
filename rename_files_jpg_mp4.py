"""Переименовывает медиафайлы в каталоге `path` и всех вложенных папках
по дате съёмки.

- jpg/jpeg: дата/время из EXIF (DateTimeOriginal) + суффикс камеры (a51, iph15...);
- mp4: сначала дата из метаданных (exiftool, UTC -> локальное время),
  иначе разбор имени файла (VID_YYYYMMDD_HHMMSS, PXL_..., старые форматы);
- mov: аналогично mp4, иначе имя вида 2025-01-04 13.16.44.mov.

Каталоги обходятся рекурсивно; коллизии имён считаются внутри каждой папки,
в логе пути указываются относительно корня `path`.
Целевое имя: "YYYY-MM-DD HH-MM-SS[_камера][ суффикс].расширение".
Повторный запуск безопасен (идемпотентен), коллизии получают суффикс -1, -2...
Операции пишутся в rename_files.log (в .gitignore), в конце — отчёт:
переименовано / уже переименовано / не имеют exif.
Запуск: python3 rename_files_jpg_mp4.py [--dry-run]
"""

import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

from PIL import Image

DRY_RUN = "--dry-run" in sys.argv  # python3 rename_files_jpg_mp4.py --dry-run

path = "/mnt/c/2026/"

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

LOG_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "rename_files.log"
)

stats = {"renamed": 0, "already": 0, "no_exif": 0}


def log(message):
    print(message)
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write(message + "\n")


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


def parse_dt(line):
    """Строка exiftool 'YYYY:MM:DD HH:MM:SS[±HH:MM|Z]' -> локальный datetime; None."""
    m = re.match(
        r"^(\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2})([+-]\d{2}:?\d{2}|Z)?$",
        line.strip(),
    )
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(1), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    off = m.group(2)
    if not off:
        return dt
    if off == "Z":
        off = "+00:00"
    elif ":" not in off:
        off = f"{off[:3]}:{off[3:]}"
    sign = 1 if off[0] == "+" else -1
    delta = timedelta(hours=sign * int(off[1:3]), minutes=sign * int(off[4:6]))
    return dt.replace(tzinfo=timezone(delta)).astimezone().replace(tzinfo=None)


def exiftool_dt(file_path):
    """datetime из метаданных через exiftool; None, если exiftool нет или даты нет.

    QuickTime (mov/mp4) хранит даты в UTC — флаг QuickTimeUTC включает
    конвертацию UTC -> локальное время при извлечении.
    """
    try:
        for tag in (
            "-DateTimeOriginal",
            "-CreateDate",
            "-MediaCreateDate",
            "-TrackCreateDate",
        ):
            result = subprocess.run(
                ["exiftool", "-api", "QuickTimeUTC=1", "-s3", tag, file_path],
                capture_output=True,
                text=True,
                timeout=30,
            )
            for line in result.stdout.strip().splitlines():
                dt = parse_dt(line)
                if dt:
                    return dt
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return None


def name_suffix(stem):
    """Суффикс после даты-времени в имени (PXL_99, 1, ...); '' если нет."""
    m = re.match(r"^(?:VID_|PXL_)?\d{8}_\d{6}(?:_(.+))?$", stem)
    if m:
        add = m.group(1)
        return "" if not add or add == "None" else add
    m = re.match(
        r"^\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}(?:-\d+)?(?:\s+(.+))?$",
        stem,
    )
    if m:
        add = m.group(1) or ""
        return "" if add == "None" else add
    return ""


def unique_target(dir_path, base, ext, current):
    name = f"{base}{ext}"
    if name == current:
        return None
    full = os.path.join(dir_path, name)
    current_full = os.path.join(dir_path, current)
    count = 1
    while name in used_names or os.path.exists(full):
        if name not in used_names and os.path.samefile(full, current_full):
            return None
        name = f"{base}-{count}{ext}"
        full = os.path.join(dir_path, name)
        count += 1
    used_names.add(name)
    return name


def do_rename(dir_path, current, base, ext):
    target = unique_target(dir_path, base, ext, current)
    src_rel = os.path.relpath(os.path.join(dir_path, current), path)
    if target is None:
        stats["already"] += 1
        log(f"{src_rel} - > (уже переименовано)")
        return
    target_rel = os.path.relpath(os.path.join(dir_path, target), path)
    if DRY_RUN:
        stats["renamed"] += 1
        log(f"{src_rel} - > {target_rel} (dry-run)")
        return
    try:
        os.rename(os.path.join(dir_path, current), os.path.join(dir_path, target))
    except OSError as e:
        log(f"{src_rel}: ошибка переименования: {e}")
        return
    stats["renamed"] += 1
    log(f"{src_rel} - > {target_rel}")


def process_dir(dir_path):
    used_names.clear()  # коллизии имён считаются внутри каждой папки

    onlyfiles = sorted(
        f for f in os.listdir(dir_path)
        if os.path.isfile(os.path.join(dir_path, f))
    )

    list_jpg = []
    list_mp4 = []
    list_mov = []

    for f in onlyfiles:
        low = f.lower()
        if low.endswith((".jpg", ".jpeg")):
            list_jpg.append(f)
        elif low.endswith(".mp4"):
            list_mp4.append(f)
        elif low.endswith(".mov"):
            list_mov.append(f)

    for f in list_jpg:
        rel = os.path.relpath(os.path.join(dir_path, f), path)
        try:
            with Image.open(os.path.join(dir_path, f)) as im:
                exif = im._getexif() or {}
        except OSError as e:
            log(f"{rel}: не удалось открыть: {e}")
            continue

        source_name = detect_source(as_text(exif.get(272, "")))
        dt_str = exif.get(36867)
        if not dt_str:
            stats["no_exif"] += 1
            log(f"{rel} has not exif")
            continue
        try:
            dt = datetime.strptime(as_text(dt_str), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            log(f"{rel}: неожиданный формат даты EXIF: {dt_str}")
            continue
        base = dt.strftime("%Y-%m-%d %H-%M-%S")
        if source_name:
            base = f"{base}_{source_name}"
        do_rename(dir_path, f, base, ".jpg")

    for f in list_mp4:
        rel = os.path.relpath(os.path.join(dir_path, f), path)
        stem, _ = os.path.splitext(f)

        # Дата из метаданных (exiftool), иначе из имени файла
        dt = exiftool_dt(os.path.join(dir_path, f))
        if dt:
            base = dt.strftime("%Y-%m-%d %H-%M-%S")
            add = name_suffix(stem)
            if add:
                base = f"{base} {add}"
            do_rename(dir_path, f, base, ".mp4")
            continue

        # VID_20211229_140550[_add].mp4
        m = re.match(r"^VID_(\d{8})_(\d{6})(?:_(.+))?$", stem)
        if m:
            base = f"{fmt_date(m.group(1))} {fmt_time(m.group(2))}"
            add = m.group(3)
            if add and add != "None":
                base = f"{base} {add}"
            do_rename(dir_path, f, base, ".mp4")
            continue

        # 2026-01-15 14-05-50 None.mp4
        m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2})\s+None$", stem)
        if m:
            do_rename(dir_path, f, m.group(1), ".mp4")
            continue

        # Уже переименованные файлы
        if re.fullmatch(
            r"\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}(?:-\d+)?(?:\s+\S+)*", stem
        ):
            stats["already"] += 1
            log(f"{rel} - > (уже переименовано)")
            continue

        # 20260115_140550[_num].mp4, PXL_20260115_140550.mp4
        m = re.match(r"^(?:PXL_)?(\d{8})_(\d{6})(?:_(.+))?$", stem)
        if m:
            base = f"{fmt_date(m.group(1))} {fmt_time(m.group(2))}"
            add = m.group(3)
            if add and add != "None":
                base = f"{base} {add}"
            do_rename(dir_path, f, base, ".mp4")
            continue

        log(f"{rel}: неожиданный формат имени, пропуск")

    for f in list_mov:
        rel = os.path.relpath(os.path.join(dir_path, f), path)

        # Дата из метаданных (exiftool), иначе из имени файла
        dt = exiftool_dt(os.path.join(dir_path, f))
        if dt:
            do_rename(dir_path, f, dt.strftime("%Y-%m-%d %H-%M-%S"), ".mov")
            continue

        # Проверяем исходный формат имени:
        # 2025-01-04 13.16.44.mov
        stem, _ = os.path.splitext(f)

        m = re.match(r"^(\d{4}-\d{2}-\d{2}) (\d{2})\.(\d{2})\.(\d{2})$", stem)

        if m:
            do_rename(
                dir_path,
                f,
                f"{m.group(1)} {m.group(2)}-{m.group(3)}-{m.group(4)}",
                ".mov"
            )
            continue

        # Проверяем, не переименован ли файл ранее:
        # 2025-01-04 13-16-44.mov
        if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}(?:-\d+)?", stem):
            stats["already"] += 1
            log(f"{rel} - > (уже переименовано)")
            continue

        log(f"{rel}: неожиданный формат имени, пропуск")


mode = "dry-run" if DRY_RUN else "run"
log(f"=== {datetime.now():%Y-%m-%d %H:%M:%S} запуск ({mode}), папка {path} ===")

if not os.path.isdir(path):
    log(f"папка не найдена: {path}")
    sys.exit(1)

for root, dirs, _files in os.walk(path):
    dirs.sort()
    process_dir(root)

log(
    f"Отчёт: переименовано {stats['renamed']}, "
    f"уже переименовано {stats['already']}, "
    f"не имеют exif {stats['no_exif']}"
)
