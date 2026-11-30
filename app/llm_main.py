"""Phase 7 explainer LLM service on port 8005. Run: python -m uvicorn app.llm_main:app --port 8005"""
from src.phase7.llm_service import create_app

app = create_app()
