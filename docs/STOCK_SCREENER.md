# Educational Indian stock screener (item 11)

**What it is:** in chat, a logged-in user asks "Which stocks suit my profile?" and gets a short list of Indian large-cap
stocks whose *historical risk* fits their profile, with the numbers, the reasons, and a model's resilience estimate.
**What it is not:** a buy/sell recommendation, a price prediction, or a promise that a stock "won't fall". The reply says so.

## The flow (one chat message)
1. **Router** (`intent.py`): "stocks/shares" + an ask ("suit me", "best", "low risk") -> `stock_screen`. Definitions ("what is a stock")
   -> knowledge module. Tips/timing ("this week", "multibagger", "target") -> the knowledge module's refusal. US/foreign -> refusal.
2. **Who is asking** (`orchestrator._stock_screen`): login required; saved risk band (questionnaire) = *willingness*.
3. **Capacity from transactions**: the budget module gives the latest month's savings rate. Under 10% -> band capped at
   Moderately Conservative; 10-20% -> capped at Moderate; never raised. No income recorded -> no cap, and it says so.
4. **Investments service** `POST /screen-stocks` (`stock_screen.py`): cached daily prices of ~39 NSE large caps + Nifty 50.
5. **Risk numbers** (`metrics.py`, 3-year window): 3y return, volatility, beta, max drawdown, Sharpe.
6. **Hard limits per band** (beta / volatility / worst fall). Failing stocks are removed and counted. *Rules always run first.*
7. **Score** = 65% rule score (weighted percentile of low volatility, shallow drawdown, Sharpe, 3y return; weights differ per band)
   + 35% ML resilience rank. Sector cap: at most 2 per sector.
8. **ML resilience estimate** (`stock_ranker.py`, LightGBM): "probability that this stock's worst fall over the next 12 months
   stays shallower than 20%". Features: 6m/12m trend, trend vs Nifty, 3m/1y volatility, beta, 1y drawdown, down-day size,
   distance below 1y high. The model only re-orders stocks that passed step 6; it cannot let a risky stock in.
9. **Card + text**: table with beta, volatility, worst fall, 3y return, resilience; "why these passed"; model drivers per stock.
   The chat text is built from the same numbers as the card so the agent's number validator can check every figure.

## Setup (Windows, venv active, project root)
PowerShell window 1 (project root):
```
Expand-Archive -Force .\item11_stock_screener.zip -DestinationPath .
pip install -r requirements_stock.txt
python patch_stock_screen.py
python -m pytest -q
python -m src.phase3.stock_screen --refresh        # needs internet, about 1-2 minutes, caches prices
python -m src.phase3.stock_ranker --train          # trains + walk-forward evaluation, saves models\stock_ranker.joblib
python -m src.phase3.stock_screen                  # prints the screen for every band from the cache
```
Then **restart the backend** (close the old service windows, then `.\scripts\start_all.bat`). The frontend picks up the card on refresh.
Try in chat: `Which stocks suit my profile?` | `suggest the best two US stocks` (refused) | `which stock should I buy this week` (refused).
Refresh prices and retrain about monthly: `python -m src.phase3.stock_screen --refresh` then `python -m src.phase3.stock_ranker --train`.

## Reading the evaluation (`reports\stock_ranker_eval.json`, printed by --train)
- **Walk-forward**: train on the past, test on the next ~6 months, move forward. Training rows are used only if their 12-month label
  was fully known before the test began (purge), so there is no look-ahead. `no_leakage_check` must be True.
- **AUC**: how well the model separates stocks that stayed within the limit from those that did not (0.5 = chance).
- **Top-5 hit rate vs baselines**: share of the model's top-5 that stayed within the limit, vs all stocks and vs simply "pick the
  5 calmest". **Report it honestly:** if the model does not beat "calmest 5", say so - that is a real finding, and the rules still work.
- Numbers on made-up test data are not results. Quote only what your real run prints.

## Honest limits (say these in the viva)
- Universe = today's large caps -> **survivorship bias**: stocks that fell out are missing, so backtests look better than live.
- Only price-based features. No valuation, dividend, news or fundamentals (FinBERT / fundamentals are future work).
- It estimates a probability about drawdown, **not** price direction. Past behaviour does not guarantee future behaviour.
- SEBI: not a registered adviser; this is an educational screen with disclosures. SEBI's AI guidelines are still being drafted.
- If LightGBM cannot be installed, scikit-learn is used automatically (works; per-stock "drivers" are not shown).

## Files
new: `src/phase3/stock_screen.py`, `src/phase3/stock_ranker.py`, `tests/test_stock_screen.py`, `tests/test_stock_ranker.py`,
`tests/test_stock_screen_chat.py`, `requirements_stock.txt`, `patch_stock_screen.py`, this doc.
patched in place: `src/phase6/intent.py`, `src/phase6/orchestrator.py`, `app/routers/investments.py`, `frontend/components/ChatCards.tsx`.
