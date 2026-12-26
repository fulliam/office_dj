@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONUNBUFFERED=1"
set "PYTHONHOME="
set "PYTHONPATH="
if exist "vendor\python\python.exe" set "PYTHON=%CD%\vendor\python\python.exe"
if defined PYTHON (
    "%PYTHON%" start.py %*
    goto done
)
py -3 -c "import sys;sys.exit(sys.version_info < (3,12))" >nul 2>&1
if not errorlevel 1 (
    py -3 start.py %*
    goto done
)
python -c "import sys;sys.exit(sys.version_info < (3,12))" >nul 2>&1
if not errorlevel 1 (
    python start.py %*
    goto done
)
where uv >nul 2>&1
if not errorlevel 1 (
    uv run --no-project --python 3.12 start.py %*
    goto done
)
echo Install Python 3.12+ or use the Windows Lite package.
if "%~1"=="" pause
exit /b 1
:done
set "result=%errorlevel%"
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
