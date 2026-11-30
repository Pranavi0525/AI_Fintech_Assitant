
import os
import time
import requests
import pandas as pd
import yfinance as yf
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

MF_DIR = DATA / "mutual_funds"
STOCK_DIR = DATA / "stocks"
CRYPTO_DIR = DATA / "crypto"
MACRO_DIR = DATA / "macro"

for folder in [MF_DIR, STOCK_DIR, CRYPTO_DIR, MACRO_DIR]:
    folder.mkdir(parents=True, exist_ok=True)


def download_mutual_funds():
    print("\nDownloading mutual fund NAV history...")

    codes_file = MF_DIR / "scheme_codes.txt"

    if not codes_file.exists():
        print("scheme_codes.txt not found.")
        return

    codes = [
        x.strip() for x in codes_file.read_text().splitlines()
        if x.strip().isdigit()
    ]

    for code in codes:
        try:
            url = f"https://api.mfapi.in/mf/{code}"
            response = requests.get(url, timeout=30)
            response.raise_for_status()

            result = response.json()
            records = result.get("data", [])

            if not records:
                print(f"No NAV data for {code}")
                continue

            df = pd.DataFrame(records)
            df["date"] = pd.to_datetime(
                df["date"], format="%d-%m-%Y"
            )
            df["nav"] = pd.to_numeric(df["nav"], errors="coerce")
            df = df.dropna(subset=["nav"])
            df = df.sort_values("date")

            name = result.get("meta", {}).get(
                "scheme_name", f"scheme_{code}"
            )

            df.to_csv(
                MF_DIR / f"{code}.csv",
                index=False
            )

            print(f"Saved: {name} ({code})")

            time.sleep(0.5)

        except Exception as error:
            print(f"MFAPI error for {code}: {error}")


def download_stocks():
    print("\nDownloading stock market history...")

    ticker_file = STOCK_DIR / "tickers.txt"

    if not ticker_file.exists():
        print("tickers.txt not found.")
        return

    tickers = [
        x.strip() for x in ticker_file.read_text().splitlines()
        if x.strip()
    ]

    for ticker in tickers:
        try:
            df = yf.download(
                ticker,
                period="5y",
                interval="1d",
                auto_adjust=True,
                progress=False
            )

            if df.empty:
                print(f"No stock data: {ticker}")
                continue

            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            df.index.name = "Date"

            filename = ticker.replace("^", "").replace(".", "_")
            df.to_csv(STOCK_DIR / f"{filename}.csv")

            print(f"Saved: {ticker}")

        except Exception as error:
            print(f"Yahoo Finance error for {ticker}: {error}")


def download_crypto():
    print("\nDownloading cryptocurrency history...")

    api_key = os.getenv("COINGECKO_API_KEY")

    headers = {}
    if api_key:
        headers["x-cg-demo-api-key"] = api_key

    coins = ["bitcoin", "ethereum", "solana"]

    for coin in coins:
        try:
            url = (
                f"https://api.coingecko.com/api/v3/"
                f"coins/{coin}/market_chart"
            )

            response = requests.get(
                url,
                params={"vs_currency": "inr", "days": "365"},
                headers=headers,
                timeout=30
            )

            response.raise_for_status()
            result = response.json()

            prices = pd.DataFrame(
                result.get("prices", []),
                columns=["timestamp", "price_inr"]
            )

            if prices.empty:
                print(f"No crypto data: {coin}")
                continue

            prices["date"] = pd.to_datetime(
                prices["timestamp"], unit="ms"
            )

            prices.to_csv(
                CRYPTO_DIR / f"{coin}.csv",
                index=False
            )

            print(f"Saved: {coin}")

            time.sleep(2)

        except Exception as error:
            print(f"CoinGecko error for {coin}: {error}")


def download_fred():
    print("\nDownloading optional FRED macroeconomic data...")

    api_key = os.getenv("FRED_API_KEY")

    if not api_key:
        print("FRED_API_KEY not configured. Skipping FRED.")
        return

    series_ids = [
        x.strip()
        for x in os.getenv("FRED_SERIES_IDS", "").split(",")
        if x.strip()
    ]

    if not series_ids:
        print("No FRED series IDs configured.")
        return

    for series_id in series_ids:
        try:
            url = "https://api.stlouisfed.org/fred/series/observations"

            response = requests.get(
                url,
                params={
                    "series_id": series_id,
                    "api_key": api_key,
                    "file_type": "json"
                },
                timeout=30
            )

            response.raise_for_status()
            observations = response.json().get("observations", [])

            df = pd.DataFrame(observations)

            if not df.empty:
                df.to_csv(
                    MACRO_DIR / f"{series_id}.csv",
                    index=False
                )

                print(f"Saved FRED series: {series_id}")

        except Exception as error:
            print(f"FRED error for {series_id}: {error}")


if __name__ == "__main__":
    print("=" * 55)
    print("FINTECH AI ASSISTANT - DATA COLLECTION")
    print("=" * 55)

    download_mutual_funds()
    download_stocks()
    download_crypto()
    download_fred()

    print("\nData collection completed.")
