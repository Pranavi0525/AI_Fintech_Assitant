# FinAvatar - AI-Powered FinTech Assistant (SIMULATED, educational)

> Simulated payments for demonstration only. No real money moves and no real bank, UPI or KYC integration exists in this system.
> Educational insights only, not licensed investment advice. Past performance does not guarantee future returns. This is not SEBI-registered advice.

A multi-service finance assistant: fraud scoring, expense categorisation and budgets, goal-based investment suggestions,
a RAG knowledge assistant over RBI/SEBI/NPCI/AMFI documents, simulated payments, loan/EMI maths, and a LangGraph chat agent.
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
  AG --> L[Explainer LLM :8005<br/>Qwen2.5-3B LoRA via Ollama]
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
Details per phase: `README_PHASE6.md`, `README_PHASE7.md`, `docs/README_PHASE1.md`. Demo walkthrough: `docs/VIVA_SCRIPT.md`.
Honest status of every feature: `docs/FEATURE_TRACKER.md`.

## Safety design
* Chat never moves money: text only produces a Confirm card; money moves only on the Confirm button with an Idempotency-Key.
* Prompt-injection phrases are blocked before any tool runs. The login token is never stored in chat memory.
* Fail-safe: payments are held as PENDING_REVIEW if the fraud service is down. Modules degrade to an "offline" card.
* Number validator on every LLM explanation; failed text is replaced by verified template text.

## Evaluation (what is measured, what is not)
* RAG retrieval: 48 drafted questions, hit@k and MRR for baseline hybrid vs LangChain+Chroma (dense, hybrid, rerank). Differences are
  one question out of 48, so treat them as noise. Only the questions marked `verified` in `eval/` have checked answers.
* Explainer: base vs LoRA-tuned Qwen on held-out cases, scored by the same number validator (see `README_PHASE7.md`).
* Not measured yet: RAGAS scores, laptop latency of the tuned model, any real-bank behaviour (there is none).

CI: GitHub Actions runs the Python tests and `next build` (`.github/workflows/ci.yml`).
