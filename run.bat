@echo off
REM ============================================================
REM Sortly Sync - Windows Helper Script
REM ============================================================
REM Use this if Docker is not available on Windows
REM ============================================================

setlocal

set APP_DIR=%~dp0app
set CONFIG_PATH=%~dp0config\config.json
set DATA_PATH=%~dp0data
set LOG_PATH=%~dp0logs

if "%1"=="" goto help
if "%1"=="help" goto help
if "%1"=="setup" goto setup
if "%1"=="sync" goto sync
if "%1"=="status" goto status
if "%1"=="dashboard" goto dashboard
if "%1"=="test" goto test
goto help

:help
echo.
echo Sortly Inventory Sync - Windows
echo ================================
echo.
echo Usage: run.bat [command]
echo.
echo Commands:
echo   setup      - Initial setup
echo   sync       - Run sync now
echo   status     - Show status
echo   dashboard  - Open dashboard
echo   test       - Test configuration
echo.
goto end

:setup
echo Setting up...
if not exist config mkdir config
if not exist data\mdf mkdir data\mdf
if not exist logs\runs mkdir logs\runs
if not exist config\.env copy config\.env.sample config\.env
if not exist config\config.json copy config\config.sample.json config\config.json
echo.
echo Setup complete!
echo.
echo Next steps:
echo 1. Edit config\.env with your API tokens
echo 2. Edit config\config.json with store mappings
echo 3. Put .mdf files in data\mdf\
echo 4. Run: run.bat test
echo.
goto end

:sync
python %APP_DIR%\cli.py sync --config %CONFIG_PATH%
goto end

:status
python %APP_DIR%\cli.py status --config %CONFIG_PATH%
goto end

:dashboard
python %APP_DIR%\cli.py dashboard --config %CONFIG_PATH% --watch
goto end

:test
python %APP_DIR%\cli.py test --config %CONFIG_PATH%
goto end

:end
endlocal
