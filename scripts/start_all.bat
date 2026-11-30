@echo off
REM Starts all five services + gateway, each in its own window. Run from the project root:  .\scripts\start_all.bat
cd /d "%~dp0\.."
start "Phase1 Fraud 8000"    cmd /k "venv\Scripts\activate && python -m uvicorn app.main:app --port 8000"
start "Phase2 Budget 8001"   cmd /k "venv\Scripts\activate && python -m uvicorn app.budget_main:app --port 8001"
start "Phase3 Invest 8002"   cmd /k "venv\Scripts\activate && python -m uvicorn app.investments_main:app --port 8002"
start "Phase4 RAG 8003"      cmd /k "venv\Scripts\activate && python -m uvicorn app.assistant_main:app --port 8003"
start "Phase5 Payments 8004" cmd /k "venv\Scripts\activate && python -m uvicorn app.payments_main:app --port 8004"
timeout /t 8 >nul
start "Phase6 Gateway 8010"  cmd /k "venv\Scripts\activate && python -m uvicorn app.gateway_main:app --port 8010"
echo Services starting. Frontend: scripts\start_frontend.bat
