@echo off
setlocal
if not defined PDF_PYTHON set "PDF_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PDF_PYTHON%" (
    where "%PDF_PYTHON%" >nul 2>&1
    if errorlevel 1 (
        echo Python interpreter not found: "%PDF_PYTHON%"
        echo Extract the entire ZIP, install Python 3.10 or newer, run Setup Dependencies.cmd in this folder,
        echo then install requirements-notebook.txt into .venv ^(or set PDF_PYTHON to an existing interpreter^).
        echo See docs\notebooks.md for optional setup and recovery.
        pause
        exit /b 1
    )
)
"%PDF_PYTHON%" -X utf8 -u "%~dp0notebook_pdf.py" %*
if errorlevel 1 (
    echo See docs\notebooks.md for optional setup and recovery.
    pause
    exit /b 1
)
