"""Production-readiness patch (in place, idempotent, never replaces a whole file).

Run from the project root:   python patch_prod.py

1. src/phase6/config.py       CORS origins can be set with CORS_ORIGINS (never "*"); default unchanged.
2. src/phase5/security.py     APP_ENV=production: refuse to start with missing JWT_SECRET / FERNET_KEY
   app/payments_main.py       instead of inventing dev keys (checked at start-up). Without APP_ENV nothing changes.
3. src/phase3/stock_screen.py screen_from_cache() reuses the metrics table and model estimates until a price file or the
                              model changes, instead of re-reading 40 CSVs and re-scoring on every chat message.
4. .github/workflows/ci.yml   installs lightgbm (so the ranker tests run) and adds a docker-build job.
A step whose expected text is not found is skipped and reported, so a file changed by someone else is never damaged.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
report = []


def patch(rel: str, marker: str, old: str, new: str, label: str) -> None:
    p = ROOT / rel
    if not p.exists():
        report.append(f"SKIP   {label}: {rel} not found")
        return
    s = p.read_text(encoding="utf-8")
    if marker in s:
        report.append(f"DONE   {label}: already applied")
        return
    if s.count(old) != 1:
        report.append(f"SKIP   {label}: expected text not found exactly once in {rel} (file changed? send it to me)")
        return
    p.write_text(s.replace(old, new), encoding="utf-8")
    report.append(f"APPLIED {label}")


# 1 ---------------------------------------------------------------- CORS from the environment
patch("src/phase6/config.py", "_parse_origins",
      '''# Browser origins allowed to call the gateway. Fixed on purpose: not configurable.
CORS_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]''',
      '''# Browser origins allowed to call the gateway. Default: the local frontend. Set CORS_ORIGINS=a,b in the environment for
# another address. A wildcard is never accepted.
def _parse_origins(raw: str) -> list[str]:
    out = [o.strip().rstrip("/") for o in raw.split(",") if o.strip() and o.strip() != "*"]
    return out or ["http://localhost:3000", "http://127.0.0.1:3000"]


CORS_ORIGINS = _parse_origins(os.getenv("CORS_ORIGINS", ""))''',
      "CORS origins from CORS_ORIGINS")

# 2 ---------------------------------------------------------------- no invented secrets in production
patch("src/phase5/security.py", 'APP_ENV", "").strip().lower() == "production"',
      '''    if new:
        _write_env_values(new)''',
      '''    if new and os.environ.get("APP_ENV", "").strip().lower() == "production":
        raise RuntimeError("APP_ENV=production but these secrets are not set in the environment: "
                           + ", ".join(sorted(new)) + ". Generate them with: python scripts/gen_secrets.py")
    if new:
        _write_env_values(new)''',
      "production refuses generated secrets")

# 2b --------------------------------------------------------------- fail at start-up, not at the first login
patch("app/payments_main.py", "refuse to start without real secrets",
      '''app.include_router(precheck_router)  # Phase 6: POST /payments/precheck (no money moves)''',
      '''app.include_router(precheck_router)  # Phase 6: POST /payments/precheck (no money moves)

import os as _os  # noqa: E402

if _os.environ.get("APP_ENV", "").strip().lower() == "production":
    from src.phase5 import security as _security  # noqa: E402

    _security.ensure_env_keys()  # APP_ENV=production: refuse to start without real secrets (never invents dev keys)''',
      "payments checks its secrets at start-up")

# 3 ---------------------------------------------------------------- reuse the screen inputs until the data changes
patch("src/phase3/stock_screen.py", "_INPUT_CACHE",
      '''def screen_from_cache(band: str, n: int = 5, savings_rate_pct: Optional[float] = None) -> dict:
    table = metrics_table()
    if table.empty:
        raise FileNotFoundError("No cached price data. Run once (needs internet): python -m src.phase3.stock_screen --refresh")
    ml, info = _ml_for_cache(table)
    return screen(band, table, n=n, savings_rate_pct=savings_rate_pct, ml=ml, ml_info=info)''',
      '''_INPUT_CACHE: dict = {"key": None, "value": None}


def _cache_key() -> tuple:
    """Changes whenever a cached price file, the universe override or the trained model changes (name, mtime, size)."""
    from pathlib import Path
    files = sorted(cfg.PROCESSED_DIR.glob("yf_*.csv"))
    files.append(cfg.DATA_DIR / "stocks" / "universe.json")
    try:
        from src.phase3 import stock_ranker as _sr
        files.append(Path(_sr.MODEL_PATH))
    except Exception:  # noqa: BLE001
        pass
    key = [id(metrics_table), id(_ml_for_cache)]
    for p in files:
        try:
            st = p.stat()
            key.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((p.name, 0, 0))
    return tuple(key)


def _cached_inputs():
    """(table, ml, info) for the screen. Recomputed only when the underlying files change, so every user's chat message
    does not re-read ~40 CSVs and re-score the model. The screen itself never mutates these objects."""
    key = _cache_key()
    if _INPUT_CACHE["key"] == key and _INPUT_CACHE["value"] is not None:
        return _INPUT_CACHE["value"]
    table = metrics_table()
    if table.empty:
        raise FileNotFoundError("No cached price data. Run once (needs internet): python -m src.phase3.stock_screen --refresh")
    ml, info = _ml_for_cache(table)
    _INPUT_CACHE.update(key=key, value=(table, ml, info))
    return table, ml, info


def screen_from_cache(band: str, n: int = 5, savings_rate_pct: Optional[float] = None) -> dict:
    table, ml, info = _cached_inputs()
    return screen(band, table, n=n, savings_rate_pct=savings_rate_pct, ml=ml, ml_info=info)''',
      "stock screen input cache")

# 4 ---------------------------------------------------------------- CI
patch(".github/workflows/ci.yml", "lightgbm",
      "PyJWT cryptography python-dotenv pytest langgraph langgraph-checkpoint-sqlite aiosqlite",
      "PyJWT cryptography python-dotenv pytest langgraph langgraph-checkpoint-sqlite aiosqlite lightgbm",
      "CI installs lightgbm")
ci = ROOT / ".github" / "workflows" / "ci.yml"
if ci.exists():
    s = ci.read_text(encoding="utf-8")
    if "docker-build:" in s:
        report.append("DONE   CI docker-build job: already applied")
    else:
        job = '''
  docker-build:
    runs-on: ubuntu-latest
    needs: [backend-tests, frontend-build]
    steps:
      - uses: actions/checkout@v4
      - name: Validate the compose file
        run: JWT_SECRET=ci FERNET_KEY=ci docker compose config -q
      - name: Build the backend image
        run: docker build -f Dockerfile.backend -t finavatar-backend:ci .
      - name: Build the frontend image
        run: docker build -t finavatar-frontend:ci ./frontend
      - name: Check that every service starts importing inside the image
        run: >
          docker run --rm finavatar-backend:ci python -c
          "import app.main, app.budget_main, app.investments_main, app.assistant_main, app.payments_main, app.gateway_main"
'''
        ci.write_text(s.rstrip("\n") + "\n" + job, encoding="utf-8")
        report.append("APPLIED CI docker-build job")

print("\n".join(report))
