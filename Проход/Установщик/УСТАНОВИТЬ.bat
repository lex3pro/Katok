@echo off
chcp 866 >nul
setlocal
set DEST=C:\KatokScanner
set SRC=%~dp0

echo ==================================================
echo   УСТАНОВКА КОНТРОЛЯ ПРОХОДА НА КАТОК
echo ==================================================

if not exist "%SRC%katok-scanner.exe" (echo ОШИБКА: нет katok-scanner.exe рядом & pause & exit /b 1)

rem Работающее приложение не даёт перезаписать exe: останавливаем его и сторожа
rem и даём процессу пару секунд освободить файл
taskkill /f /im katok-scanner.exe >nul 2>&1
ping -n 3 127.0.0.1 >nul

if not exist "%DEST%" mkdir "%DEST%"
set COPIED=
for %%N in (1 2 3 4 5) do (
    if not defined COPIED (
        copy /Y "%SRC%katok-scanner.exe" "%DEST%\" >nul && set COPIED=1
        if not defined COPIED ping -n 3 127.0.0.1 >nul
    )
)
if not defined COPIED (
    echo ОШИБКА: не удалось записать %DEST%\katok-scanner.exe
    echo Закрой окно контроля прохода и запусти установку ещё раз.
    pause
    exit /b 1
)
if not exist "%SRC%config.ini" (
    echo.
    echo config.ini не найден - создан из config.ini.example.
    echo ВПИШИ в %DEST%\config.ini ключ сканера api_key, иначе билеты проверяться не будут!
    copy /Y "%SRC%config.ini.example" "%SRC%config.ini" >nul
)
if not exist "%DEST%\config.ini" copy /Y "%SRC%config.ini" "%DEST%\" >nul
echo Файлы скопированы в %DEST%

echo Ищу сканер Newland (COM-порт)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%SRC%setup-com.ps1" -Dest "%DEST%" > "%TEMP%\katok-com.txt"
type "%TEMP%\katok-com.txt" | find "SCANNER_OK" >nul && (for /f "tokens=2" %%P in ('type "%TEMP%\katok-com.txt"') do echo Сканер найден: %%P - записан в config.ini) || echo Сканер НЕ найден - проверь драйвер UFCOM и USB (в config.ini стоит port = auto, киоск найдёт его сам).

copy /Y "%SRC%katok-autostart.vbs" "%DEST%\" >nul
copy /Y "%DEST%\katok-autostart.vbs" "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\" >nul
echo Автозапуск установлен: каждое утро приложение будет подниматься само.

echo Запускаю прямо сейчас...
start "" "%DEST%\katok-scanner.exe" --watchdog

echo.
echo ==================================================
echo   ГОТОВО! Окно контроля прохода должно открыться.
echo ==================================================
echo  ЧЕК-ЛИСТ (один раз, от имени админа ПК):
echo  1. Драйвер сканера Newland UFCOM (Virtual COM) - если сканер НЕ найден выше.
echo  2. Автовход Windows: Win+R, netplwiz, снять галку требования пароля.
echo  3. Сон от сети: Никогда (Параметры - Система - Питание).
echo  4. Часы активности обновлений Windows = время работы катка.
echo  Скан-тест: навести сканер на QR-картинку билета.
echo  Логи: %DEST%\scan.log, watchdog.log, update.log
echo  Удаление: убрать vbs из Startup и удалить папку %DEST%
echo.
pause
