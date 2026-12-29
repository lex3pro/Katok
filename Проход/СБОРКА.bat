@echo off
chcp 866 >nul
rem Сборка katok-scanner.exe одной командой. Вся логика - в build.py рядом.
rem PyInstaller берётся из venv (как его создать - README.md, раздел "Сборка").
set VENV=C:\Users\User\ZCodeProject\katok-build\venv
if not exist "%VENV%\Scripts\python.exe" (
    echo Не найден venv: %VENV%
    echo Как его создать - в README.md, раздел "Сборка".
    pause
    exit /b 1
)
"%VENV%\Scripts\python.exe" "%~dp0build.py"
echo.
pause
