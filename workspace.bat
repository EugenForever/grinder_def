@echo off
echo ========================================
echo        Grinder Pro Workspace
echo ========================================
echo.

echo Проверка папки logs...
if not exist "logs" mkdir logs

echo Запуск воркспейса...
py -3.12 main_workspace.py

echo.
echo Приложение завершено.
pause
