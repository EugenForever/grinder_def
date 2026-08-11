@echo off
echo ========================================
echo    Mwc Futures Checker & Updater
echo ========================================
echo.

echo Запуск скрипта проверки новых фьючерсов...
py -3.12 scripts/check_and_update_futures.py

echo.
echo Проверка завершена.
pause
