r"""
Optional polite fetcher for the knowledge base.

Input : data\raw\kb\urls.txt, one "source|url" per line (# starts a comment)
Output: HTML/PDF files in data\raw\kb\<source>\, data\raw\kb\url_map.json
        (file -> URL, used by ingest.py), reports\fetch_log.csv

Run: python -m src.phase4.fetch_kb
Never crashes when offline: every failure is logged and the loop continues.
Respects robots.txt, waits 2 s between requests, uses timeouts and a User-Agent.
Pages that return a verification challenge, or that contain no text, are skipped.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from . import config

try:
    import requests
except ImportError:
    requests = None
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

CHALLENGE_MARKERS = (
    "just a moment", "checking your browser", "verify you are human", "captcha",
    "access denied", "attention required", "enable javascript and cookies",
    "request unsuccessful", "are you a robot",
)
_robots: dict = {}
_last_request = 0.0


def robots_allows(url: str, session) -> bool:
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    rp = _robots.get(base)
    if rp is None:
        rp = RobotFileParser()
        try:
            r = session.get(base + "/robots.txt", timeout=config.FETCH_TIMEOUT,
                            headers={"User-Agent": config.FETCH_USER_AGENT})
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
            elif r.status_code in (404, 410):
                rp.allow_all = True
            else:
                rp.disallow_all = True   # 401/403/5xx: be conservative
        except Exception:
            rp.disallow_all = True       # cannot read robots.txt: be conservative
        rp.modified()                    # without this can_fetch() always returns False
        _robots[base] = rp
    return rp.can_fetch(config.FETCH_USER_AGENT, url)


def visible_text(html: str) -> str:
    if BeautifulSoup is None:
        return re.sub(r"<[^>]+>", " ", html)
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "form"]):
        tag.decompose()
    return soup.get_text(" ", strip=True)


def polite_get(session, url: str):
    global _last_request
    wait = config.FETCH_DELAY_SECONDS - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    _last_request = time.time()
    return session.get(url, timeout=config.FETCH_TIMEOUT, allow_redirects=True,
                       headers={"User-Agent": config.FETCH_USER_AGENT, "Accept": "text/html,application/pdf,*/*"})


def slug_for(url: str) -> str:
    p = urlparse(url)
    s = re.sub(r"[^a-z0-9]+", "-", (p.netloc + p.path).lower()).strip("-")[:60]
    return f"{s}-{hashlib.sha1(url.encode()).hexdigest()[:8]}"


def main() -> int:
    config.setup_console()
    config.ensure_dirs()
    if requests is None:
        print("[fetch_kb] 'requests' is not installed; nothing to do.")
        return 0
    if not config.URLS_FILE.exists():
        print(f"[fetch_kb] {config.URLS_FILE} not found. Create it with lines like: source|https://example.org/page")
        print("[fetch_kb] Sources are folder names, for example amfi, npci, rbi, sebi.")
        return 0

    entries = []
    for line in config.URLS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "|" not in line:
            continue
        source, url = [x.strip() for x in line.split("|", 1)]
        if re.fullmatch(r"[a-z0-9_]+", source.lower()) and url.startswith(("http://", "https://")):
            entries.append((source.lower(), url))
        else:
            print(f"[fetch_kb] ignoring malformed line: {line[:80]}")

    url_map = {}
    if config.URL_MAP_FILE.exists():
        try:
            url_map = json.loads(config.URL_MAP_FILE.read_text(encoding="utf-8"))
        except Exception:
            url_map = {}

    log_rows = []
    session = requests.Session()
    print(f"[fetch_kb] {len(entries)} URL(s) to try (delay {config.FETCH_DELAY_SECONDS}s)")
    for i, (source, url) in enumerate(entries, 1):
        status, note, saved = "failed", "", ""
        print(f"[fetch_kb] ({i}/{len(entries)}) {url}")
        try:
            if not robots_allows(url, session):
                status, note = "skipped", "disallowed by robots.txt (or robots.txt unreadable)"
            else:
                r = polite_get(session, url)
                ctype = r.headers.get("Content-Type", "").lower()
                head = r.text[:5000].lower() if "html" in ctype or "text" in ctype else ""
                if r.status_code in (403, 429, 503) or any(m in head for m in CHALLENGE_MARKERS):
                    status, note = "skipped", f"verification challenge or blocked (HTTP {r.status_code})"
                elif r.status_code != 200:
                    status, note = "failed", f"HTTP {r.status_code}"
                elif "pdf" in ctype or url.lower().split("?")[0].endswith(".pdf"):
                    if r.content[:5] != b"%PDF-":
                        status, note = "skipped", "response is not a real PDF"
                    else:
                        out_dir = config.KB_DIR / source
                        out_dir.mkdir(parents=True, exist_ok=True)
                        path = out_dir / (slug_for(url) + ".pdf")
                        path.write_bytes(r.content)
                        saved = path.relative_to(config.KB_DIR).as_posix()
                        url_map[saved] = url
                        status = "saved"
                else:
                    words = len(visible_text(r.text).split())
                    if words < config.MIN_HTML_WORDS:
                        status, note = "skipped", f"no usable text ({words} words)"
                    else:
                        out_dir = config.KB_DIR / source
                        out_dir.mkdir(parents=True, exist_ok=True)
                        path = out_dir / (slug_for(url) + ".html")
                        path.write_bytes(r.content)
                        saved = path.relative_to(config.KB_DIR).as_posix()
                        url_map[saved] = url
                        status = "saved"
        except requests.exceptions.RequestException as exc:
            status, note = "failed", f"network error: {type(exc).__name__}"
        except Exception as exc:  # never crash the loop
            status, note = "failed", f"unexpected error: {type(exc).__name__}"
        print(f"    -> {status} {note}")
        log_rows.append({"source": source, "url": url, "status": status, "note": note, "saved_as": saved})

    config.URL_MAP_FILE.write_text(json.dumps(url_map, indent=2), encoding="utf-8")
    with open(config.FETCH_LOG_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["source", "url", "status", "note", "saved_as"])
        w.writeheader()
        w.writerows(log_rows)
    ok = sum(1 for r in log_rows if r["status"] == "saved")
    print(f"[fetch_kb] done: {ok} saved, {len(log_rows) - ok} not saved. Log: {config.FETCH_LOG_CSV}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())