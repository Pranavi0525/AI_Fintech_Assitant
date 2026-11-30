# Design decisions (one line each, with the reason)
* FastAPI per module + one gateway: modules stay independently testable and can be offline without breaking chat.
* SQLite, not PostgreSQL: single-user demo scale; keeps setup to zero services.
* Rule-based intent router first: deterministic, 42 test utterances, no LLM needed for routing.
* LangGraph agent over the existing orchestrator: tools reuse tested handlers, so their rules and disclaimers are unchanged.
* LLM only explains: numbers are computed by code (Decimal maths for loans), then validated against the LLM text.
* Hybrid RAG with a refusal gate: out-of-corpus questions are refused instead of answered from model memory.
* Payments are simulated and idempotent: a repeated Idempotency-Key never double-debits; audit log is hash-chained.
