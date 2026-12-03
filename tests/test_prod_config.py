"""Production-readiness settings: CORS from the environment, strict secrets, cached stock-screen inputs."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))

from src.phase3 import config as cfg  # noqa: E402
from src.phase3 import stock_screen as ss  # noqa: E402
from src.phase5 import security  # noqa: E402
from src.phase6 import config as gw  # noqa: E402


def test_cors_parsing_never_allows_wildcard():
    assert gw._parse_origins("") == ["http://localhost:3000", "http://127.0.0.1:3000"]
    assert gw._parse_origins(" https://a.example , https://b.example/ ") == ["https://a.example", "https://b.example"]
    assert gw._parse_origins("*") == ["http://localhost:3000", "http://127.0.0.1:3000"]
    assert "*" not in gw._parse_origins("https://a.example,*")
    assert "*" not in gw.CORS_ORIGINS


def test_production_refuses_to_invent_secrets(monkeypatch):
    written = []
    monkeypatch.setattr(security, "_KEYS_READY", False)
    monkeypatch.setattr(security, "_write_env_values", lambda v: written.append(v))
    monkeypatch.setenv("JWT_SECRET", "")
    monkeypatch.setenv("FERNET_KEY", "")
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        security.ensure_env_keys()
    assert written == []                                    # nothing was generated or written to disk


def test_production_accepts_secrets_from_the_environment(monkeypatch):
    monkeypatch.setattr(security, "_KEYS_READY", False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "s" * 40)
    if security.CRYPTO_AVAILABLE:
        monkeypatch.setenv("FERNET_KEY", security.Fernet.generate_key().decode())
    security.ensure_env_keys()                               # must not raise


def test_dev_mode_still_generates_keys(monkeypatch):
    written = []
    monkeypatch.setattr(security, "_KEYS_READY", False)
    monkeypatch.setattr(security, "_write_env_values", lambda v: written.append(v))
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("JWT_SECRET", "")
    monkeypatch.setenv("FERNET_KEY", "")
    security.ensure_env_keys()
    assert written and "JWT_SECRET" in written[0]


def test_stock_screen_inputs_are_cached_until_a_file_changes(tmp_path, monkeypatch):
    from test_stock_screen import _world
    table = _world()
    calls = {"table": 0}

    def fake_table(*a, **k):
        calls["table"] += 1
        return table

    monkeypatch.setattr(cfg, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(ss, "metrics_table", fake_table)
    monkeypatch.setattr(ss, "_ml_for_cache", lambda t: (None, None))
    (tmp_path / "yf_A.csv").write_text("Date,Close\n2026-01-01,1\n")
    first = ss.screen_from_cache("Moderate")
    second = ss.screen_from_cache("Conservative")
    assert calls["table"] == 1                               # second chat message did not recompute
    assert first["band_used"] == "Moderate" and second["band_used"] == "Conservative"
    (tmp_path / "yf_A.csv").write_text("Date,Close\n2026-01-01,1\n2026-01-02,2\n")      # a refresh replaced the file
    ss.screen_from_cache("Moderate")
    assert calls["table"] == 2


def test_empty_cache_still_raises(tmp_path, monkeypatch):
    import pandas as pd
    monkeypatch.setattr(cfg, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(ss, "metrics_table", lambda *a, **k: pd.DataFrame())
    with pytest.raises(FileNotFoundError):
        ss.screen_from_cache("Moderate")


def test_payments_service_refuses_to_start_in_production_without_secrets():
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, APP_ENV="production", JWT_SECRET="", FERNET_KEY="")
    r = subprocess.run([sys.executable, "-c", "import app.payments_main"], cwd=root, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode != 0 and "APP_ENV=production" in r.stderr
    ok = dict(env, JWT_SECRET="s" * 40)
    ok["FERNET_KEY"] = __import__("cryptography.fernet", fromlist=["Fernet"]).Fernet.generate_key().decode()
    r2 = subprocess.run([sys.executable, "-c", "import app.payments_main"], cwd=root, env=ok,
                        capture_output=True, text=True, timeout=120)
    assert r2.returncode == 0, r2.stderr[-400:]
