# Running FinAvatar in production style

Educational project: payments are simulated, stock output is an educational risk screen, not advice.

## 1. Keep the stock prices fresh (real NSE data from Yahoo Finance)

`python -m src.phase3.stock_refresh` replaces the old `stock_screen --refresh`:

1. downloads the 39 stocks and the Nifty 50 index
2. **validates every download before it may replace the cached file**: at least 756 rows, no missing/zero/negative
   prices, newest candle not older than the cached one, history not shorter than the cached one;
   warnings (not rejections) for a stale last candle, one-day moves over 40%, and gaps over 10 days
3. swaps files atomically, so the API never reads a half-written CSV
4. writes `reports/stock_data_health.json` and exits with code 1 when the run needs a human
   (the index failed, or more than 10% of stocks are rejected/stale/missing)
5. retrains the ranker when its model is older than 7 days, and **puts the old model back** if the new one has a
   walk-forward AUC below 0.50 or fails the no-leakage check

Choose ONE way to schedule it (not both):

| Where you run the app | Do this |
|---|---|
| Directly on Windows (venv) | `.\scripts\schedule_stock_refresh.ps1` once. It registers a weekday 16:30 task that also runs when the PC was off (StartWhenAvailable). Test: `Start-ScheduledTask -TaskName FinAvatar-StockRefresh` |
| Docker | nothing: the `stock-refresh` service in `docker-compose.yml` runs `--daemon --catch-up` (weekdays 16:30 India time, plus once at start if the last run is older than 20 hours) |

Reading `reports/stock_data_health.json`: `status` is `ok`, `degraded` (some stock stale/rejected, run still usable) or
`failed`; `problem_tickers` lists them; `per_ticker` shows rows, last candle, errors and warnings for each stock.

The stock screen reuses its calculated inputs until a price file or the model changes, so many users chatting at once
do not each re-read 40 CSV files.

## 2. Run everything with Docker

One-time:
1. Install Docker Desktop. Make sure Ollama is running on your computer (`ollama ps`).
2. Put real secrets in `.env`: `python scripts/gen_secrets.py` prints `JWT_SECRET` and `FERNET_KEY`. Add the other lines
   of `.env.example` (they have defaults, so only add what you want to change). `.env` is never copied into an image.
3. Your `data/`, `models/` and `reports/` folders are mounted into the containers, so everything you built locally
   (RAG index, trained models, processed data) is used as it is.

Start: `docker compose build` (builds the backend image once and the frontend image; the first time takes about 15 minutes),
then `docker compose up -d`. Open http://localhost:3000. After changing code: `docker compose build`, then `docker compose up -d`.

| Command | What it does |
|---|---|
| `docker compose ps` | each service and its health |
| `docker compose logs -f gateway` | follow one service |
| `docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d` | also publish ports 8000-8004 for `/docs` pages |
| `docker compose down` | stop (data stays in your folders) |

Only ports 3000 (frontend) and 8010 (gateway) are published by default; the other services talk over the private
compose network. The payments service starts only when `JWT_SECRET` and `FERNET_KEY` are set; it never invents
development keys when `APP_ENV=production` (set for you in compose).

If the chat says "Retrieval-only mode" under Docker, the assistant container cannot reach Ollama. The compose file points
it at `host.docker.internal:11434`. If that fails, start Ollama listening on all interfaces
(`setx OLLAMA_HOST 0.0.0.0`, restart Ollama) and try again.

Linux hosts: the containers run as user 10001, so make the mounted folders writable: `chmod -R a+rwX data models reports`.

## 3. Settings you can change (in `.env`)

| Variable | Meaning | Default |
|---|---|---|
| `JWT_SECRET`, `FERNET_KEY` | login token and encryption keys | required |
| `CORS_ORIGINS` | browser addresses allowed to call the gateway (comma separated, `*` is ignored) | localhost:3000 |
| `CHAT_RATE_MAX`, `LOGIN_RATE_MAX` | requests per minute | 20, 10 |
| `DOCKER_LLM_BASE_URL` | where containers find Ollama | host.docker.internal:11434/v1 |
| `NEXT_PUBLIC_API_BASE` | where the BROWSER finds the gateway (baked in at build time: rebuild after changing) | http://127.0.0.1:8010 |

## 4. What has and has not been checked

Checked by running it (Linux, Python 3.13 sandbox): 268 tests pass; every service module starts and answers `/health`
from an image-like folder layout holding only `app/` and `src/`; the CORS override works; the compose file validates and
refuses to start without the secrets; the frontend production steps (`npm ci --omit=dev`, copy `.next`, `npm run start`)
serve HTTP 200; the combined Python requirements resolve together.

NOT checked: the Docker images themselves were never built (no Docker daemon was available), the Windows Task Scheduler
script was never run, the live Yahoo download was only exercised through your own earlier `--refresh` run, and nothing
was load-tested. GitHub Actions has not run the new `docker-build` job yet: the first push will show whether it passes.
