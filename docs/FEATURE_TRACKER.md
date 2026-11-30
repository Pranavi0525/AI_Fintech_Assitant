# FinAvatar feature tracker (honest status)

Status: **Built** = works and is covered by automated tests. **Partial** = works with a stated gap. **Planned** = not started.
"Evidence" says how it was checked. Nothing here is verified against a real bank; everything is simulated.
(This is a working list of the features that exist or were planned in this project, not a fixed 45-item list.)

| Area | Feature | Status | Evidence | Gap / caveat |
|---|---|---|---|---|
| Fraud | PaySim RandomForest + SHAP, block/review thresholds, /predict-fraud | Built | tests; live API health | Trained on PaySim (synthetic); not a production model |
| Fraud | Precision/recall/PR-AUC report, history, dashboard | Planned | - | |
| Fraud | XGBoost/LightGBM + MLflow beside RandomForest | Planned | - | |
| Budget | Categoriser (rules + SGD), /analyze, budget limits, forecast, recurring | Built | tests; live API | Limits are rule-based defaults from income |
| Budget | Budget-setting page, manual entries, yearly summary, registration page | Built | tests (test_personal) | |
| Budget | CSV bank-statement upload and analysis | Planned | - | |
| Budget | Downloadable monthly report, savings goals | Planned | - | |
| Invest | Risk questionnaire, band, allocation, goal plan, fund data | Built | tests; live API | Educational, not advice; data as-of dates are shown |
| Invest | Existing-portfolio analysis, SIP comparison, retirement projection | Planned | - | |
| Loan | EMI, amortisation, prepayment, offer comparison (Decimal maths) | Built | tests (test_loan) | |
| RAG | 10 RBI/SEBI/NPCI/AMFI PDFs, 267 chunks, hybrid search, citations, refusal | Built | live API; eval run | Answer generation via Ollama llama3.2 is slow (~20 s) |
| RAG | LangChain + Chroma dense/hybrid/rerank variants + evaluator | Built | 120 tests on your machine; eval run | Retrieval only; one-question differences are noise |
| RAG | Gold set with verified answers | Partial | 7 in-scope + 9 out-of-scope verified | 32 in-scope questions still unverified drafts |
| RAG | RAGAS scores | Planned | - | Needs more verified questions and a stronger judge |
| Payments | JWT, scrypt, Fernet, hash-chained audit, idempotency, fail-safe hold | Built | tests | Simulated; no real rails |
| Payments | Pre-check endpoint (no money moves), confirm cards | Built | tests | |
| Agent | LangGraph guard-classify-tools-explain-validate-confirm-finalize | Built | tests; browser check in sandbox | Confirm step is documentation of the UI button, not a graph interrupt |
| Agent | Per-user SQLite memory, clear-memory, injection guard | Built | tests | Rule-based injection phrases only |
| LLM | Explainer data generator, number checker, service on :8005, agent hook | Built | tests (mocked model) | Not yet run with a real tuned model |
| LLM | Qwen2.5-3B LoRA training + base-vs-tuned table | Partial | notebook written; base score measured on Colab | Training result pending |
| LLM | FinanceParam fine-tune | Partial | LoRA attaches (probe) | Cannot be served via Ollama; not a serving model |
| LLM | Ollama/GGUF serving on the laptop | Planned | - | Speed on 16 GB CPU unmeasured |
| Frontend | Home, login, register, chat (voice), dashboard, transactions, pay, invest, loan, alerts, admin, budget, entries, yearly | Built | `next build` passes (15 routes) | |
| Packaging | GitHub Actions: pytest + next build | Built | recipe run in a clean environment | Workflow itself not yet run on GitHub |
| Packaging | Dockerfile per service + compose | Planned | - | |
| Extras | FinBERT news sentiment, Kronos price context | Planned (optional) | - | Never as buy/sell advice |
