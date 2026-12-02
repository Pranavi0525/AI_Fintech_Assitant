# Design decisions (one line each, with the reason)
* FastAPI per module + one gateway: modules stay independently testable and can be offline without breaking chat.
* SQLite, not PostgreSQL: single-user demo scale; zero services to install.
* Rule-based intent router first: deterministic and explainable (42+ test utterances), no LLM needed for routing.
* LangGraph agent over the existing orchestrator: tools reuse tested handlers, so their rules and disclaimers are unchanged.
* LLM only explains: numbers are computed by code (Decimal / integer paise), then validated against the LLM text.
* Hybrid RAG with a refusal gate: out-of-corpus questions are refused instead of answered from model memory.
* Payments are simulated and idempotent: a repeated Idempotency-Key never double-debits; the audit log is hash-chained.
* Statement import is preview-then-consent, and the server re-validates the CSV on import (it never trusts rows from the browser).
* Imported statement rows are stored as ordinary manual entries, so one analysis path serves manual, imported and payment data.
* Duplicate detection is count-based, so re-uploading a file imports nothing and genuine repeat purchases are not lost.
* Phase 2 (budget) is not modified: gateway code works around its behaviour (for example unique timestamps per entry).

# Where machine learning is used, and where it is not
| Piece | Method | Trained by |
|---|---|---|
| Fraud scoring | RandomForest + SHAP (PaySim, synthetic) | this project |
| Expense category | rules first, SGD text classifier as fallback | this project |
| RAG retrieval | bge-small embeddings + BM25 hybrid; MiniLM cross-encoder rerank (optional variant) | pretrained |
| RAG answers | llama3.2 via Ollama, with citations and refusal | pretrained |
| Explanations | Qwen2.5-3B + LoRA via Ollama, behind the number validator | fine-tuned by this project |
| Intent routing, loan, planning, budget limits, forecast, CSV parsing, spending questions, number validation | deterministic code | n/a |

Principle: ML where a pattern must be learned (fraud, categories, retrieval, phrasing); plain code wherever a number must be exact.

# Data flows
1. Fraud: PaySim -> features -> RandomForest -> block / review thresholds -> score + SHAP reasons.
2. Spending: manual entries + imported statement rows + completed simulated payments -> categoriser -> budget engine -> totals, alerts, forecast.
3. Statement import: CSV text -> validate -> preview -> consent -> saved as the user's entries; duplicates skipped.
4. RAG: 10 PDFs -> 267 chunks -> embeddings -> hybrid search -> optional rerank -> refusal gate -> answer with citations.
5. Explainer: rule-generated examples (1,800) -> LoRA on Colab -> GGUF -> Ollama -> number validator -> template fallback.

# Known limitations (say these before an examiner finds them)
* PaySim is synthetic; fraud numbers say nothing about real banks.
* The explainer's test set is in-distribution; it proves faithful copying, not finance knowledge.
* The Dashboard re-categorises payments with Phase 2, while the chat keeps a payment's own label when it is a known category; totals agree, category splits can differ.
* Only 7 in-scope RAG gold answers are verified; RAGAS has not been run.
