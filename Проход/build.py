# -*- coding: utf-8 -*-
# Сборка katok-scanner.exe (PyInstaller: один файл, без консоли).
# Запуск — СБОРКА.bat рядом (PyInstaller берётся из venv), либо напрямую:
#   python build.py    в окружении, где стоят pyinstaller, pyserial, hidapi.
# Номер сборки читается из BUILD в katok_scanner.py и пишется в version.txt,
# так что exe и version.txt всегда совпадают.

import os
import re
import shutil
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "katok-scanner"


def exe_ok(path):
    """Та же проверка, что и в стороже: MZ в начале, печать архива в конце."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(2)
        f.seek(max(0, size - 4096))
        tail = f.read()
    return head == b"MZ" and b"MEI\x0c\x0b\x0a\x0b\x0e" in tail


def main():
    src = open(os.path.join(HERE, "katok_scanner.py"), encoding="utf-8").read()
    m = re.search(r'^BUILD = "([^"]+)"', src, re.M)
    if not m:
        raise SystemExit('В katok_scanner.py нет строки BUILD = "..."')
    build = m.group(1)

    try:
        import PyInstaller.__main__
    except ImportError:
        raise SystemExit("Нет PyInstaller: pip install pyinstaller pyserial hidapi "
                         "(или запусти через СБОРКА.bat)")

    work = os.path.join(tempfile.gettempdir(), "katok-build")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    PyInstaller.__main__.run([
        "--noconfirm", "--clean",
        "--onefile", "--windowed",
        "--name", NAME,
        "--distpath", os.path.join(work, "dist"),
        "--workpath", os.path.join(work, "work"),
        "--specpath", work,
        os.path.join(HERE, "katok_scanner.py"),
    ])
    exe = os.path.join(work, "dist", NAME + ".exe")
    if not os.path.exists(exe):
        raise SystemExit("PyInstaller не дал на выходе " + exe)
    if not exe_ok(exe):
        raise SystemExit("Собранный exe не прошёл проверку целостности")

    dst = os.path.join(HERE, "Установщик", NAME + ".exe")
    shutil.copyfile(exe, dst)
    with open(os.path.join(HERE, "version.txt"), "w", newline="") as f:
        f.write(build + "\n")
    shutil.rmtree(work, ignore_errors=True)
    print("Готово: сборка", build)
    print("  Установщик\\%s.exe  (%.1f МБ)" % (NAME, os.path.getsize(dst) / 1048576))
    print("  version.txt =", build)


if __name__ == "__main__":
    main()
