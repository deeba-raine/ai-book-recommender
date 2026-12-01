@echo off
rem One-click launcher: builds books.db if missing, starts the FastAPI backend (which also serves the UI), opens the browser.
setlocal
set "ROOT=%~dp0"
set "PYTHONPATH=%ROOT%backend;%PYTHONPATH%"

echo Checking Python packages...
python -m pip install --quiet fastapi "uvicorn[standard]" pydantic
if errorlevel 1 (
    echo Could not install the Python packages. Is Python installed and on PATH?
    pause
    exit /b 1
)

if not exist "%ROOT%backend\books.db" (
    if not exist "%ROOT%data-pipeline\goodreads_books.json" (
        echo books.db not found, and the raw dataset is not in data-pipeline\.
        echo Put books.db in backend\ or the goodreads json files in data-pipeline\.
        pause
        exit /b 1
    )
    echo books.db not found. Building it from the dataset. This can take a while...
    python -m pip install --quiet pandas
    pushd "%ROOT%data-pipeline"
    python db_build.py
    if errorlevel 1 (
        popd
        del "%ROOT%backend\books.db" 2>nul
        echo Database build failed. The partial books.db was deleted.
        pause
        exit /b 1
    )
    popd
)

cd /d "%ROOT%backend"
echo Starting AI Book Assistant on http://127.0.0.1:8000 ...
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8000"
python -m uvicorn app:app --host 127.0.0.1 --port 8000
pause
