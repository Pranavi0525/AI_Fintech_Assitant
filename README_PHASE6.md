# Phase 6 - Gateway + Next.js UI (SIMULATED payments)

Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists.
Educational insights only, not licensed investment advice. This is not SEBI-registered advice.

## Install (once) - Command Prompt, project root
    venv\Scripts\activate
    pip install -r requirements_phase6.txt
    python -m pytest -q
Expect the gateway tests (33) and the precheck test to pass.

## Seed demo users (only if you have not already)
    python -m src.phase5.seed_demo

## Run
    .\scripts\start_all.bat          (five services + gateway, six windows)
    .\scripts\start_frontend.bat     (installs on first run, then http://localhost:3000)
Check http://127.0.0.1:8010/health - every module should say up. Log in with asha_demo (password is DEMO_PASSWORD in src\phase5\config.py) or admin_demo.

## Things to try in chat (asha_demo)
1. "suggest a long term investment plan"   -> risk questionnaire / allocation card
2. "how can I save more"                    -> budget card
3. "is paying 90000 rupees to Offshore Demo Ltd safe?" -> fraud card with reasons
4. "send 500 to Ravi"                        -> confirm card; nothing moves until you press Confirm
5. "what is KYC"                            -> RAG answer with citations (first call ~20 s)

## Known caveats
- /payments/precheck was verified only against mocks here; run `python -m pytest tests\test_phase5_precheck.py`.
- Admin review decision values are assumed APPROVE / REJECT; if the admin page errors, check src\phase5\services.review_decision.
- Account balance field names are handled as `balance` or `balance_paise`.
