@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    echo Virtual muhit yaratilmoqda...
    py -3 -m venv venv
)
set "PYTHON=venv\Scripts\python.exe"
"%PYTHON%" -m pip install -q -r requirements.txt
"%PYTHON%" manage.py migrate
echo Server: http://127.0.0.1:8000/
"%PYTHON%" manage.py runserver
