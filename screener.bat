@echo off
echo ========================================
echo        Grinder Pro Screener
echo ========================================
echo.

echo Проверка папки logs...
if not exist "logs" mkdir logs

echo Запуск скринера...
py -3.12 main_refactored.py

echo.
echo Приложение завершено.
pause
