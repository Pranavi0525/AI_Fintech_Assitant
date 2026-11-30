@echo off
REM Run from Command Prompt. Close any old service windows first (ports 8000-8004 and 8010 must be free).
cd /d C:\Users\New\Downloads\Fintech_AI_Assistant
start "fraud 8000" cmd /k "venv\Scripts\activate && python -m uvicorn app.main:app --port 8000"
start "budget 8001" cmd /k "venv\Scripts\activate && python -m uvicorn app.budget_main:app --port 8001"
start "invest 8002" cmd /k "venv\Scripts\activate && python -m uvicorn app.investments_main:app --port 8002"
start "rag 8003" cmd /k "venv\Scripts\activate && python -m uvicorn app.assistant_main:app --port 8003"
start "payments 8004" cmd /k "venv\Scripts\activate && python -m uvicorn app.payments_main:app --port 8004"
start "gateway 8010" cmd /k "venv\Scripts\activate && python -m uvicorn app.gateway_main:app --port 8010"
