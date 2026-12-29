# -*- coding: utf-8 -*-
# Публикация сборки: коммит + тег v<сборка> + отправка в GitHub одной операцией.
# Киоски обновляются именно из GitHub: version.txt на ветке main и exe из тега.
# Перед отправкой сверяет, что исходник, version.txt и exe — одной и той же сборки.
# Запуск — ОПУБЛИКОВАТЬ.bat рядом (после СБОРКА.bat).

import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))      # папка Проход
REPO = os.path.dirname(HERE)                           # корень репозитория
NAME = "katok-scanner"


def git(*args):
    return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def main():
    from build import exe_build    # та же проверка, что и в сборке
    src = open(os.path.join(HERE, "katok_scanner.py"), encoding="utf-8").read()
    build = re.search(r'^BUILD = "([^"]+)"', src, re.M).group(1)
    exe = os.path.join(HERE, "Установщик", NAME + ".exe")
    stamp = open(os.path.join(HERE, "version.txt"), encoding="utf-8").read().strip()
    inside = exe_build(exe) if os.path.exists(exe) else None
    if not (build == stamp == inside):
        raise SystemExit("Сборка не согласована, ничего не отправляю:\n"
                         "  BUILD в katok_scanner.py: %s\n  version.txt: %s\n"
                         "  внутри exe: %s\n  -> запусти СБОРКА.bat" % (build, stamp, inside))
    tag = "v" + build
    if git("ls-remote", "--tags", "origin", "refs/tags/" + tag).stdout.strip():
        raise SystemExit("Сборка %s уже опубликована. Для новой поменяй BUILD и пересобери." % build)

    git("add", "-A")
    if git("status", "--porcelain").stdout.strip():
        r = git("commit", "-m", "Сборка " + build)
        if r.returncode:
            raise SystemExit("git commit не удался:\n" + r.stderr)
    git("tag", "-f", "-a", tag, "-m", "Сборка " + build)
    # main и тег уходят одной атомарной операцией: version.txt на ветке не может
    # появиться раньше, чем тег с exe
    r = git("push", "--atomic", "origin", "main", tag)
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    if r.returncode:
        raise SystemExit("git push не удался")
    print("Опубликована сборка", build)
    print("  https://github.com/lex3pro/Katok/releases/tag/" + tag)
    print("  Киоски подхватят её: при включении, дальше раз в несколько часов вне сеансов или по кнопке.")


if __name__ == "__main__":
    main()
