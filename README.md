# FinAvatar - AI-Powered FinTech Assistant (SIMULATED, educational)

> Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
> Educational insights only, not licensed investment advice. Past performance does not guarantee future returns. This is not SEBI-registered advice.

A multi-service finance assistant: fraud scoring, expense categorisation and budgets, bank-statement CSV import, goal-based
investment suggestions, SIP / retirement / portfolio planning calculators, a RAG knowledge assistant over RBI/SEBI/NPCI/AMFI
documents, simulated payments, loan/EMI maths, and a LangGraph chat agent that can also answer questions about your own spending.
The browser talks only to one gateway. Numbers come from deterministic code; an LLM may only phrase them, and its text is
rejected unless every number appears in the data it was given.

## Architecture
```mermaid
flowchart LR
  UI[Next.js frontend :3000] --> GW[Gateway FastAPI :8010]
  GW --> AG[LangGraph agent<br/>guard - classify - tools - explain - validate - confirm - finalize]
  AG --> F[Fraud :8000<br/>RandomForest + SHAP]
  AG --> B[Budget :8001<br/>categoriser, limits, forecast]
  AG --> I[Investments :8002<br/>risk profile, allocation, goal plan]
  AG --> R[RAG :8003<br/>BM25 + dense, citations, refusal]
  AG --> P[Payments :8004 SIMULATED<br/>JWT, audit chain, idempotency]
  AG --> L["Explainer LLM :8005, optional<br/>Qwen2.5-3B LoRA, training pending"]
  GW --> M[(SQLite: chat memory,<br/>manual entries, budgets)]
  P --> F
  P --> B
```
Ports: 8000 fraud, 8001 budget, 8002 investments, 8003 RAG, 8004 payments, 8005 explainer (optional), 8010 gateway, 3000 UI.

## Run (Windows)
1. `python -m venv venv` then `venv\Scripts\activate`, `pip install -r requirements_phase6.txt` (plus the phase files you need).
2. `python -m pytest -q` from the project root.
3. `.\scripts\start_all.bat` (Command Prompt) starts the services and gateway; `.\scripts\start_frontend.bat` starts the UI.
4. Seed demo users: `python -m src.phase5.seed_demo` (users `asha_demo`, `admin_demo`).
Pages: dashboard, chat, entries, budget, yearly, statements (CSV import), planning, invest, loan, pay, transactions, alerts, admin.
Details per phase: `README_PHASE6.md`, `README_PHASE7.md`, `docs/README_PHASE1.md`. Demo walkthrough: `docs/VIVA_SCRIPT.md`.
Honest status of every feature: `docs/FEATURE_TRACKER.md`.

## Safety design
* Chat never moves money: text only produces a Confirm card; money moves only on the Confirm button with an Idempotency-Key.
* Prompt-injection phrases are blocked before any tool runs. The login token is never stored in chat memory.
* Fail-safe: payments are held as PENDING_REVIEW if the fraud service is down. Modules degrade to an "offline" card.
* Number validator on every LLM explanation; failed text is replaced by verified template text.

## Which parts are machine learning, and which are plain code
| Machine learning | Used for | Trained by |
|---|---|---|
| RandomForest + SHAP | fraud score and reasons (PaySim, synthetic data) | this project |
| SGD text classifier (rules first) | expense categories | this project |
| bge-small embeddings, MiniLM cross-encoder | RAG retrieval and reranking | pretrained, used as is |
| llama3.2 via Ollama | RAG answers with citations | pretrained, used as is |
| Qwen2.5-3B + LoRA | explaining loan / allocation / budget cards | fine-tuned by this project (see status below) |

Deterministic code (no model): intent router, loan/EMI, SIP/retirement/portfolio maths, budget limits and forecast, CSV
statement parser, "ask about my money" engine, and the number validator.

## Evaluation (what is measured, what is not)
* Automated tests: 206 passed on the author's machine at the last full run (`python -m pytest -q`).
* RAG retrieval: 48 drafted questions, hit@k and MRR for baseline hybrid vs LangChain+Chroma (dense, hybrid, rerank). Differences are
  one question out of 48, so treat them as noise. Only 7 in-scope gold answers are verified against the PDFs, plus 9 out-of-scope.
* Explainer (Qwen2.5-3B + LoRA), Colab run, 90 held-out synthetic cases, base vs tuned, same number validator:
  all-numbers-supported 0.789 -> 1.00, unsupported numbers per reply 0.278 -> 0.00, advice phrases 0.167 -> 0.00.
  The cases come from the same rule-based generator as the training data, so this shows the model copies the template
  style and numbers faithfully; it does not show finance knowledge. This was measured on a 4-bit Hugging Face model with the
  adapter, not on the quantised GGUF file served by Ollama (that evaluation is pending: `scripts/eval_ollama.py`).
* FinanceParam (bharatgenai/FinanceParam) was probed only: LoRA attaches, but its custom architecture is not supported by
  llama.cpp, so it cannot be served through Ollama and is not part of the application.
* Not measured yet: RAGAS scores, fraud precision/recall/PR-AUC, categoriser accuracy, laptop latency of the tuned model,
  any real-bank behaviour (there is none).

CI: GitHub Actions runs the Python tests and `next build` (`.github/workflows/ci.yml`).
