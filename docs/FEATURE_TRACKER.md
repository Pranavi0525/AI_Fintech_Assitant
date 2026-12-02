# FinAvatar feature tracker (honest status)

Everything is simulated; nothing is verified against a real bank.
Status words: **Built** = works and is covered by automated tests. **Browser-checked** = the author saw it work in the running app.
**Partial** = works with a stated gap. **Planned** = not started. Test count: 206 passed on the author's machine at the last full run.

| Area | Feature | Status | Evidence | Gap / caveat |
|---|---|---|---|---|
| Fraud | PaySim RandomForest + SHAP, block/review thresholds, /predict-fraud | Built | tests; live health check | PaySim is synthetic; not a production model |
| Fraud | Precision / recall / F1 / PR-AUC / false-positive report | Planned | - | |
| Fraud | XGBoost beside RandomForest, MLflow tracking | Planned | - | |
| Budget | Categoriser (rules + SGD), /analyze, limits, forecast, recurring | Built | tests; live API | Observed: "MEDICAL STORE" is filed under Food & Dining (Phase 2 rules, not changed) |
| Budget | Registration, manual entries, budget limits, yearly summary | Built | tests; pages build | |
| Statements | CSV bank-statement upload: preview, reject reasons, consent, import, duplicate detection | Built, browser-checked | 25 tests; preview, import and re-upload (12 duplicates) seen in the browser | No delete-whole-import, no column-mapping control, no PDF statements; category totals come from the Dashboard analysis, not the preview |
| Statements | Identical same-day entries no longer merged by Phase 2 | Built, browser-checked | 3 regression tests; Dashboard total and Food & Dining matched the prediction | |
| Invest | Risk questionnaire, band, allocation, goal plan, fund data | Built | tests; live API | Educational, not advice; data as-of dates shown |
| Planning | SIP, SIP comparison, retirement projection, portfolio concentration | Built, browser-checked | 21 tests; maths re-derived independently; screenshots matched | Returns and inflation are the user's assumptions, not forecasts |
| Loan | EMI, amortisation, prepayment, offer comparison (Decimal maths) | Built | tests | |
| Chat | "Ask about my money" (spend, income, savings, categories, merchants, largest expenses, month comparison) | Partial | 25+ tests; routing and tables seen in the browser | Whether the number check now reads "ok" for zero-result answers is not yet confirmed in the browser; Dashboard and chat label some payments with different categories (open decision) |
| RAG | 10 RBI/SEBI/NPCI/AMFI PDFs, 267 chunks, hybrid search, citations, refusal | Built | live API; evaluation run | Generation via llama3.2 is slow (~18-27 s) |
| RAG | LangChain + Chroma dense / hybrid / rerank + evaluator | Built | tests; evaluation run | Retrieval only; one-question differences are noise |
| RAG | Gold set with verified answers | Partial | 7 in-scope + 9 out-of-scope verified | ~24 in-scope drafts unverified |
| RAG | RAGAS | Planned | - | Needs more verified questions and a stronger judge |
| Payments | JWT, scrypt, Fernet, hash-chained audit, idempotency, fail-safe hold | Built | tests | Simulated; no real rails |
| Agent | LangGraph guard-classify-tools-explain-validate-confirm-finalize, per-user memory | Built | tests | Confirm step documents the UI button, not a graph interrupt |
| LLM | Explainer data generator, number checker, :8005 service, agent hook | Built | tests with a mocked model | Not yet run with a real tuned model inside the app |
| LLM | Qwen2.5-3B LoRA: base vs tuned table | Partial | Colab run 1 table (all-numbers-supported 0.789 -> 1.00) | In-distribution synthetic test; measured on a 4-bit HF model, not the GGUF |
| LLM | Qwen GGUF served via Ollama, Ollama evaluation and laptop speed | Planned (in progress) | `scripts/eval_ollama.py` written and tested against a stub | The first GGUF and adapter were lost to a Colab reset; a retrained save was found to contain the untrained base model; a re-run with a guarded save is pending |
| LLM | FinanceParam | Research only | LoRA attaches (probe) | Cannot be converted for Ollama; not part of the app |
| Frontend | Home, login, register, chat, dashboard, transactions, pay, invest, loan, alerts, admin, entries, budget, yearly, statements, planning | Built | `next build` passes (17 routes) | |
| Packaging | GitHub Actions: pytest + next build | Partial | workflow written | Never run on GitHub; the project has not been pushed |
| Packaging | Dockerfile per service + compose | Planned | - | |
| Analytics | Monthly report download, savings goals | Planned | - | |
| Extras | FinBERT news sentiment, Kronos price context | Planned (optional) | - | Never as buy/sell advice |
