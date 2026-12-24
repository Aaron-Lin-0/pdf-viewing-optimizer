@echo off
setlocal
if not defined PDF_PYTHON set "PDF_PYTHON=%~dp0.venv\Scripts\python.exe"
"%PDF_PYTHON%" -X utf8 -u "%~dp0notebook_pdf.py" %*
if errorlevel 1 (
    echo See docs\notebooks.md for optional setup and recovery.
    pause
    exit /b 1
)
