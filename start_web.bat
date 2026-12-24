@echo off
cd /d "%~dp0"
echo Starting StudyAI personal web app at http://127.0.0.1:8000/
echo Press Ctrl+C to stop.
.venv\Scripts\python.exe personal_server.py
pause
