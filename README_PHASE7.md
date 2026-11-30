# Phase 7: fine-tuned explainer (Qwen2.5-3B LoRA) - SIMULATED system, educational only

What it is: a small LLM that writes the 2-4 sentence explanation for loan, allocation and budget cards.
What keeps it honest: the agent's number validator. Text is shown only if every number appears in the card data;
otherwise the verified template text is used. The model never produces the numbers, it only copies them.

## Steps
1. `python -m src.phase7.sft_data --out data/processed/sft`  (or use the files already in the zip)
2. Open `notebooks/finavatar_qwen_lora.ipynb` in Google Colab (T4 GPU), upload train/val/test.jsonl + src/phase7/numcheck.py,
   run Cells 1-8. Keep `sft_results.json`: it is your base-vs-tuned table. Cells 9-11 make the GGUF.
3. Put the GGUF in the project root and run `ollama create finavatar-qwen -f ollama/Modelfile`.
4. `python -m uvicorn app.llm_main:app --port 8005`
5. Start the gateway with `set EXPLAINER_URL=http://127.0.0.1:8005` (Command Prompt) or
   `$env:EXPLAINER_URL="http://127.0.0.1:8005"` (PowerShell), then `python -m uvicorn app.gateway_main:app --port 8010`.
   Without EXPLAINER_URL nothing changes (template text).

## Known limits (say these in the viva)
* Teacher targets are rule-based, not human or LLM written. The model learns style, number copying and declining advice.
* The validator reads "-5,609" as 5609, so negative figures can never be quoted. Deficit months say "nothing was left to save".
* Allocation text never quotes 3-year CAGR (stored as a fraction, 0.157, so "15.7%" would fail validation).
* Band names, asset classes and fund names in the synthetic allocation data are placeholders, not your Phase 3 outputs.
* Laptop speed with a 3B Q4 model on CPU is unmeasured; the gateway waits up to 30 s (EXPLAINER_TIMEOUT) then uses the template.
* FinanceParam can be fine-tuned (LoRA attaches) but llama.cpp has no converter for it, so it cannot be served via Ollama.
