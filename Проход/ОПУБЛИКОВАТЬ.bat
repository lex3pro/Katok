@echo off
chcp 866 >nul
rem Публикация сборки: коммит + тег + отправка в GitHub. Сначала собери (СБОРКА.bat).
set VENV=C:\Users\User\ZCodeProject\katok-build\venv
if not exist "%VENV%\Scripts\python.exe" (
    echo Не найден venv: %VENV%  (как создать - README.md)
    pause
    exit /b 1
)
"%VENV%\Scripts\python.exe" "%~dp0publish.py"
echo.
pause
