# -*- coding: utf-8 -*-
# Сборка katok-scanner.exe (PyInstaller: один файл, без консоли).
# Запуск — СБОРКА.bat рядом (PyInstaller берётся из venv), либо напрямую:
#   python build.py    в окружении, где стоят pyinstaller, pyserial, hidapi.
# Номер сборки читается из BUILD в katok_scanner.py и пишется в version.txt,
# так что exe и version.txt всегда совпадают.

import os
import re
import shutil
import struct
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "katok-scanner"
VERSION_RE = r"\d+\.\d+\.\d+|20\d{6}-\d+"     # «1.0.1» или старый формат «20261229-8»


def exe_ok(path):
    """Та же проверка, что и в стороже: MZ в начале, печать архива в конце."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(2)
        f.seek(max(0, size - 4096))
        tail = f.read()
    return head == b"MZ" and b"MEI\x0c\x0b\x0a\x0b\x0e" in tail


def exe_build(path):
    """Номер сборки, зашитый в exe (константа BUILD внутри katok_scanner), или None."""
    try:
        import marshal
        with open(path, "rb") as f:
            data = f.read()
        i = data.rfind(b"MEI\x0c\x0b\x0a\x0b\x0e")
        if i < 0:
            return None
        pkg, toc, toclen = struct.unpack("!III", data[i + 8:i + 20])
        p, end = len(data) - pkg + toc, len(data) - pkg + toc + toclen
        while p < end:
            size, off, clen, _ulen, cflag, etype = struct.unpack("!iIIIBc", data[p:p + 18])
            name = data[p + 18:p + size].rstrip(b"\0").decode("utf-8", "replace")
            if etype == b"s" and name == "katok_scanner":
                raw = data[len(data) - pkg + off:len(data) - pkg + off + clen]
                if cflag:
                    raw = zlib.decompress(raw)
                for c in marshal.loads(raw).co_consts:
                    if isinstance(c, str) and re.fullmatch(VERSION_RE, c):
                        return c
                return None
            p += size
    except Exception:
        return None
    return None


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
    if not exe_ok(exe) or exe_build(exe) != build:
        raise SystemExit("Собранный exe не прошёл проверку (целостность / номер сборки)")

    dst = os.path.join(HERE, "Установщик", NAME + ".exe")
    shutil.copyfile(exe, dst)
    with open(os.path.join(HERE, "version.txt"), "w", newline="") as f:
        f.write(build + "\n")
    shutil.rmtree(work, ignore_errors=True)
    print("Готово: сборка", build)
    print("  Установщик\\%s.exe  (%.1f МБ)" % (NAME, os.path.getsize(dst) / 1048576))
    print("  version.txt =", build)
    print("Теперь опубликуй: ОПУБЛИКОВАТЬ.bat")


if __name__ == "__main__":
    main()
