# AI-Powered FinTech Assistant - Phase 1: Fraud Detection

Run all commands in Command Prompt from the project root.

## Install
    cd /d C:\Users\New\Downloads\Fintech_AI_Assistant
    if not exist venv python -m venv venv
    venv\Scripts\activate
    python -m pip install --upgrade pip
    pip install -r requirements.txt
    pip freeze > requirements.lock.txt

## Train
    python src\train_ulb.py
    python src\train_paysim.py
    python src\train_paysim.py --no-balance
    python src\train_ieee.py

Options: `--smote`, `--threshold-strategy precision --min-precision 0.5`,
`--models lr xgb lgbm`; PaySim and IEEE also accept `--sample-every N`.

## Evaluate and explain
    python src\evaluate_cross.py
    python src\explain.py
    python src\explain.py --datasets paysim_nobalance

## Start the API
    set FRAUD_MODEL=paysim
    uvicorn app.main:app --host 127.0.0.1 --port 8000

Optional, before starting: `set BLOCK_THRESHOLD=0.90` and `set REVIEW_THRESHOLD=0.40`.
To return to the validation-chosen values: `set BLOCK_THRESHOLD=` and `set REVIEW_THRESHOLD=`.
Interactive docs: http://127.0.0.1:8000/docs

## Sample requests (second Command Prompt window, PaySim model)
    curl http://127.0.0.1:8000/health

    curl -X POST http://127.0.0.1:8000/predict-fraud -H "Content-Type: application/json" -d "{\"transaction\":{\"step\":1,\"type\":\"TRANSFER\",\"amount\":181.0,\"oldbalanceOrg\":181.0,\"newbalanceOrig\":0.0,\"oldbalanceDest\":0.0,\"newbalanceDest\":0.0}}"

Python (standard library only; save as request.py in the project root):

```python
import json
import urllib.request

body = {"transaction": {"step": 1, "type": "TRANSFER", "amount": 181.0,
                        "oldbalanceOrg": 181.0, "newbalanceOrig": 0.0,
                        "oldbalanceDest": 0.0, "newbalanceDest": 0.0}}
request = urllib.request.Request("http://127.0.0.1:8000/predict-fraud",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
with urllib.request.urlopen(request) as response:
    print(json.dumps(json.load(response), indent=2))
```

Required fields: PaySim needs all seven shown above (`paysim_nobalance` takes only
step, type, amount). ULB needs Time, V1-V28, Amount. IEEE needs TransactionDT,
TransactionAmt and ProductCD; other model columns are optional (treated as missing,
so scores from very sparse requests are unreliable).

## Method
- 70/15/15 split by time. Preprocessing, imputing, scaling and SMOTE are fitted on training rows only.
- Validation is used for early stopping, model selection and thresholds, so validation
  scores are somewhat optimistic. Choose using validation; report the test results.
- BLOCK threshold: max validation F1 (or the precision rule). REVIEW threshold: lowest
  validation threshold with precision >= 0.10, never above BLOCK.
- Primary metric: PR-AUC. Compare it with the fraud rate (chance level).

## Limitations
ULB, PaySim and IEEE-CIS are proxy datasets; none contains real UPI transactions.
PaySim is synthetic and its balance features partly reflect the simulator's fraud rules.
ULB and IEEE features are largely anonymised, which limits interpretation and prevents
cross-dataset transfer. Scores are not calibrated probabilities and the system has not
been validated for production use.
## Phase 4 - Financial Q&A assistant (RAG), port 8003

Answers only from 10 public Indian regulator and investor-education documents
(AMFI, NPCI, RBI, SEBI), always with citations. If a question is not covered
it says "I could not find this in my knowledge base". It does not give personal
investment, tax or legal advice. Without an LLM key it runs in retrieval-only
mode, which shows the top passages with citations.

### Setup and run (PowerShell, from the project root)
```powershell
cd C:\Users\New\Downloads\Fintech_AI_Assistant
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements_phase4.txt
Copy-Item .env.example .env          # edit .env if you use an LLM
python -m src.phase4.ingest
python -m src.phase4.index
python -m src.phase4.build_eval_set
python -m src.phase4.evaluate
python -m src.phase4.run_demo
uvicorn app.assistant_main:app --reload --port 8003
```

### Sample requests (curl.exe, JSON from files)
Quote the `@` in PowerShell: write `-d "@ask.json"`, not `-d @ask.json`.
```powershell
$utf8 = New-Object System.Text.UTF8Encoding $false
[System.IO.File]::WriteAllText("$PWD\ask.json", '{"question": "What is the Gold Monetization Scheme?", "top_k": 5}', $utf8)
[System.IO.File]::WriteAllText("$PWD\follow.json", '{"question": "Who can participate in it?", "history": [{"role": "user", "content": "What is the Gold Monetization Scheme?"}]}', $utf8)
[System.IO.File]::WriteAllText("$PWD\retrieve.json", '{"query": "UPI two-factor authentication", "source": "npci", "top_k": 3, "mode": "hybrid"}', $utf8)

curl.exe -s http://127.0.0.1:8003/health
curl.exe -s -X POST http://127.0.0.1:8003/ask -H "Content-Type: application/json" -d "@ask.json"
curl.exe -s -X POST http://127.0.0.1:8003/ask -H "Content-Type: application/json" -d "@follow.json"
curl.exe -s -X POST http://127.0.0.1:8003/retrieve -H "Content-Type: application/json" -d "@retrieve.json"
curl.exe -s http://127.0.0.1:8003/sources
```

### Mounting in another app later
```python
from app.routers import assistant
app.include_router(assistant.router, prefix="/assistant")
```
Educational information from public documents, not financial, tax or legal advice. Rules change; check the official source.

## Phase 5: SIMULATED payments, bills and security (port 8004)

> Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.

Standalone app on port 8004. Phase 1 (fraud, 8000) is called for every payment. Phase 2 (8001) is optional (categories).

### Run
```powershell
cd C:\Users\New\Downloads\Fintech_AI_Assistant
venv\Scripts\Activate.ps1
python -m src.phase5.seed_demo --reset
uvicorn app.payments_main:app --reload --port 8004
```
Demo users: `asha_demo`, `ravi_demo`, `meera_demo`, plus `admin_demo` (admin). Demo password: see `DEMO_PASSWORD` in `src\phase5\config.py`.
Re-run `seed_demo --reset` if repeated demo runs exhaust the daily limit.

### Sample requests (curl.exe with JSON files)
PowerShell 5.1: write JSON with `-Encoding ascii` (utf8 adds a BOM that breaks JSON parsing).
```powershell
mkdir samples -Force
'{"username":"asha_demo","password":"DemoPass#2026"}' | Set-Content -Encoding ascii samples\login.json
'{"beneficiary_id":1,"amount":250.50,"description":"demo transfer"}' | Set-Content -Encoding ascii samples\transfer.json
'{"bill_id":2}' | Set-Content -Encoding ascii samples\paybill.json
'{"biller":"Demo Gas Co","amount":420.00,"due_date":"2026-12-15","recurring":true}' | Set-Content -Encoding ascii samples\newbill.json

curl.exe -s http://127.0.0.1:8004/health

$r = curl.exe -s -X POST http://127.0.0.1:8004/auth/login -H "Content-Type: application/json" -d "@samples\login.json" | ConvertFrom-Json
$TOKEN = $r.data.access_token

curl.exe -s http://127.0.0.1:8004/accounts/me -H "Authorization: Bearer $TOKEN"
curl.exe -s http://127.0.0.1:8004/beneficiaries -H "Authorization: Bearer $TOKEN"
curl.exe -s -X POST http://127.0.0.1:8004/payments/transfer -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: demo-key-0001" -H "Content-Type: application/json" -d "@samples\transfer.json"
# repeat the exact same command: same transaction id, idempotent_replay=true, no second debit
curl.exe -s -X POST http://127.0.0.1:8004/payments/bill -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: demo-bill-0001" -H "Content-Type: application/json" -d "@samples\paybill.json"
curl.exe -s -X POST http://127.0.0.1:8004/bills -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "@samples\newbill.json"
curl.exe -s "http://127.0.0.1:8004/transactions?status=COMPLETED&limit=5" -H "Authorization: Bearer $TOKEN"
curl.exe -s http://127.0.0.1:8004/reminders -H "Authorization: Bearer $TOKEN"
```
Admin (review a PENDING_REVIEW transaction, verify the audit chain):
```powershell
'{"username":"admin_demo","password":"DemoPass#2026"}' | Set-Content -Encoding ascii samples\admin_login.json
'{"decision":"REJECT","note":"demo"}' | Set-Content -Encoding ascii samples\review.json
$a = curl.exe -s -X POST http://127.0.0.1:8004/auth/login -H "Content-Type: application/json" -d "@samples\admin_login.json" | ConvertFrom-Json
$ATOKEN = $a.data.access_token
curl.exe -s -X POST http://127.0.0.1:8004/admin/review/123 -H "Authorization: Bearer $ATOKEN" -H "Content-Type: application/json" -d "@samples\review.json"
curl.exe -s http://127.0.0.1:8004/admin/audit/verify -H "Authorization: Bearer $ATOKEN"
```
HTTP codes for payments: 200 COMPLETED, 202 PENDING_REVIEW, 403 BLOCKED, 422 FAILED.
Every response includes `simulated: true` and the SIMULATED notice.