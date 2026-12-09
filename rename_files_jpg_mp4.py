"""Переименовывает медиафайлы в каталоге `path` и всех вложенных папках
по дате съёмки.

- jpg/jpeg/png: дата/время из EXIF (DateTimeOriginal) + суффикс камеры
  (a51, iph15...);
- heic/heif: дата и модель из метаданных через exiftool (без pillow-heif),
  иначе — дата модификации файла с суффиксом исходного имени;
- mp4: сначала дата из метаданных (exiftool, UTC -> локальное время),
  иначе разбор имени файла (VID_YYYYMMDD_HHMMSS, PXL_..., старые форматы);
- mov: аналогично mp4, иначе имя вида 2025-01-04 13.16.44.mov.

С ключом --recursive обходятся рекурсивно все вложенные папки, без ключа —
обрабатывается только сама папка `path`. Коллизии имён считаются внутри
каждой папки, в логе пути указываются относительно корня `path`.
Целевое имя: "YYYY-MM-DD HH-MM-SS[_камера][ суффикс].расширение".
Если дата из файла недоступна (нет EXIF-даты у jpg/png, имя mp4/mov не
подходит ни под один шаблон) — берётся дата модификации файла, исходное имя
добавляется суффиксом: test.jpg -> 2026-01-15 14-05-50_test.jpg.
Повторный запуск безопасен (идемпотентен), коллизии получают суффикс -1, -2...
Операции пишутся в rename_files.log (в .gitignore), в конце — отчёт:
переименовано / уже переименовано / не имеют exif.
Запуск: python3 rename_files_jpg_mp4.py [папка] [--dry-run] [--recursive]

Папка передаётся первым аргументом (можно после флагов); если не указана —
берётся значение переменной `default_dir` в начале файла.
В конце печатается время выполнения; при превышении лимита 180 с скрипт
прерывается, при ошибке выводится сообщение о неудачном завершении.
"""

import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

from PIL import Image

default_dir = "/mnt/c/2026/"

DRY_RUN = "--dry-run" in sys.argv  # python3 rename_files_jpg_mp4.py --dry-run
RECURSIVE = "--recursive" in sys.argv  # обходить и вложенные папки

# Папка для обработки: первый аргумент без "--", иначе значение по умолчанию
_cli_args = [a for a in sys.argv[1:] if not a.startswith("--")]
path = (
    os.path.abspath(os.path.expanduser(_cli_args[0]))
    if _cli_args
    else default_dir
)

TIMEOUT_SECONDS = 180  # лимит выполнения: 3 минуты
start_time = time.monotonic()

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
        log(
            f"Скрипт прерван: превышено время выполнения "
            f"(лимит {TIMEOUT_SECONDS} с, затрачено {fmt_elapsed(spent)})"
        )
        sys.exit(124)


def reraise(err):
    raise err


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


def exiftool_model(file_path):
    """Модель камеры из метаданных через exiftool; '' если недоступно."""
    try:
        result = subprocess.run(
            ["exiftool", "-s3", "-Model", file_path],
            capture_output=True,
            text=True,
            timeout=30,
        )
        lines = result.stdout.strip().splitlines()
        return lines[0].strip() if lines else ""
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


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


def fallback_rename(dir_path, f, rel, ext):
    """Переименование по дате модификации файла, когда дата из содержимого
    недоступна; исходное имя — суффиксом: test.jpg -> 2026-01-15 14-05-50_test.jpg.
    """
    stem = os.path.splitext(f)[0]
    if re.match(r"^\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}", stem):
        stats["already"] += 1
        log(f"{rel} - > (уже переименовано)")
        return
    ts = os.path.getmtime(os.path.join(dir_path, f))
    dt = datetime.fromtimestamp(ts)
    base = f"{dt.strftime('%Y-%m-%d %H-%M-%S')}_{stem}"
    do_rename(dir_path, f, base, ext)


def process_dir(dir_path):
    check_timeout()
    used_names.clear()  # коллизии имён считаются внутри каждой папки

    onlyfiles = sorted(
        f for f in os.listdir(dir_path)
        if os.path.isfile(os.path.join(dir_path, f))
    )

    list_img = []
    list_heic = []
    list_mp4 = []
    list_mov = []

    for f in onlyfiles:
        low = f.lower()
        if low.endswith((".jpg", ".jpeg", ".png")):
            list_img.append(f)
        elif low.endswith((".heic", ".heif")):
            list_heic.append(f)
        elif low.endswith(".mp4"):
            list_mp4.append(f)
        elif low.endswith(".mov"):
            list_mov.append(f)

    for f in list_img:
        check_timeout()
        rel = os.path.relpath(os.path.join(dir_path, f), path)
        out_ext = ".png" if f.lower().endswith(".png") else ".jpg"
        try:
            with Image.open(os.path.join(dir_path, f)) as im:
                exif = im._getexif() or {}
        except OSError as e:
            log(f"{rel}: не удалось открыть: {e}")
            fallback_rename(dir_path, f, rel, out_ext)
            continue

        source_name = detect_source(as_text(exif.get(272, "")))
        dt_str = exif.get(36867)
        if not dt_str:
            stats["no_exif"] += 1
            log(f"{rel} has not exif")
            fallback_rename(dir_path, f, rel, out_ext)
            continue
        try:
            dt = datetime.strptime(as_text(dt_str), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            log(f"{rel}: неожиданный формат даты EXIF: {dt_str}")
            fallback_rename(dir_path, f, rel, out_ext)
            continue
        base = dt.strftime("%Y-%m-%d %H-%M-%S")
        if source_name:
            base = f"{base}_{source_name}"
        do_rename(dir_path, f, base, out_ext)

    for f in list_heic:
        check_timeout()
        rel = os.path.relpath(os.path.join(dir_path, f), path)
        ext = os.path.splitext(f)[1].lower()
        file_path = os.path.join(dir_path, f)

        # Дата и модель камеры из метаданных (exiftool читает heic/heif)
        dt = exiftool_dt(file_path)
        if dt:
            source_name = detect_source(exiftool_model(file_path))
            base = dt.strftime("%Y-%m-%d %H-%M-%S")
            if source_name:
                base = f"{base}_{source_name}"
            do_rename(dir_path, f, base, ext)
            continue

        # exiftool недоступен или нет даты -> дата модификации, имя суффиксом
        stats["no_exif"] += 1
        log(f"{rel} has not exif")
        fallback_rename(dir_path, f, rel, ext)

    for f in list_mp4:
        check_timeout()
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

        # Дата модификации файла, исходное имя суффиксом
        fallback_rename(dir_path, f, rel, ".mp4")

    for f in list_mov:
        check_timeout()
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

        # Дата модификации файла, исходное имя суффиксом
        fallback_rename(dir_path, f, rel, ".mov")


mode = "dry-run" if DRY_RUN else "run"
if RECURSIVE:
    mode += ", recursive"
log(f"=== {datetime.now():%Y-%m-%d %H:%M:%S} запуск ({mode}), папка {path} ===")

if not os.path.isdir(path):
    log(f"папка не найдена: {path}")
    sys.exit(1)

try:
    if RECURSIVE:
        # onerror: ошибки доступа к папкам не должны игнорироваться os.walk
        for root, dirs, _files in os.walk(path, onerror=reraise):
            dirs.sort()
            process_dir(root)
    else:
        process_dir(path)

    log(
        f"Отчёт: переименовано {stats['renamed']}, "
        f"уже переименовано {stats['already']}, "
        f"не имеют exif {stats['no_exif']}"
    )
except Exception as e:
    log(f"Скрипт завершился с ошибкой: {type(e).__name__}: {e}")
    sys.exit(1)

log(f"Скрипт выполнен успешно за {fmt_elapsed(time.monotonic() - start_time)}")
