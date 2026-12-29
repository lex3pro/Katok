@echo off
chcp 866 >nul
rem Публикация сборки: коммит + тег + отправка в GitHub. Сначала собери - СБОРКА.bat.
rem В скобках в тексте внутри блоков if писать нельзя: скобка закрывает блок.
set VENV=C:\Users\User\ZCodeProject\katok-build\venv
if not exist "%VENV%\Scripts\python.exe" goto noenv
"%VENV%\Scripts\python.exe" "%~dp0publish.py"
echo.
pause
exit /b 0

:noenv
echo Не найден venv: %VENV%
echo Как его создать - в README.md, раздел про окружение сборки.
pause
exit /b 1
