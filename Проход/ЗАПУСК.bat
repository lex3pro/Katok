@echo off
chcp 866 >nul
rem Запуск контроля прохода на каток ИЗ ИСХОДНИКА katok_scanner.py (режим отладки).
rem Нужен установленный Python. АВТООБНОВЛЕНИЕ ЗДЕСЬ НЕ РАБОТАЕТ:
rem оно есть только в собранном exe - Установщик\katok-scanner.exe --watchdog
cd /d "%~dp0"

rem 1) pythonw есть в PATH
where pythonw >nul 2>&1
if not errorlevel 1 (
    start "" pythonw katok_scanner.py
    exit /b 0
)

rem 2) лаунчер py (pyw)
where pyw >nul 2>&1
if not errorlevel 1 (
    start "" pyw -3 katok_scanner.py
    exit /b 0
)

rem 3) Python установлен, но не прописан в PATH - ищем в стандартных папках
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do (
    if exist "%%~D\pythonw.exe" (
        start "" "%%~D\pythonw.exe" katok_scanner.py
        exit /b 0
    )
)

echo.
echo Python на этом компьютере не найден - исходник запустить нельзя.
echo Для компа у турникета нужен exe: запусти УСТАНОВИТЬ.bat из папки Установщик
echo (или katok-scanner.exe --watchdog). ЗАПУСК.bat - только для отладки.
echo.
pause
exit /b 1
