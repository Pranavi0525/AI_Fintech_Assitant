"""
Generate 3 SYNTHETIC demo users (about 6 months each) for demoing the UI.
EVERYTHING written here is synthetic: file names start with SYNTHETIC_, user_id / txn_id are prefixed
SYNTHETIC / SYN-, and every CSV row has data_source = SYNTHETIC.
Do NOT use these files to train or evaluate any model.
Run:  python -m src.phase2.make_demo_users
"""
import argparse
import calendar
import json
import random
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
from faker import Faker

from src.phase2 import config

DEFAULT_END = date(2026, 11, 24)
DAYS = 180

# name, vpa, mode, (min amount, max amount)
FOOD = [("Swiggy", "swiggy@icici", "UPI", (180, 650)), ("Zomato", "zomato@hdfcbank", "UPI", (200, 700)),
        ("Domino's Pizza", "dominos@okaxis", "UPI", (250, 800)), ("Starbucks Coffee", "", "CARD", (250, 700)),
        ("McDonald's", "", "CARD", (200, 500))]
GROCERY = [("BigBasket", "bigbasket@hdfcbank", "UPI", (600, 2800)), ("Blinkit", "blinkit@icici", "UPI", (150, 900)),
           ("Zepto", "zepto@okaxis", "UPI", (150, 900)), ("DMart", "", "CARD", (900, 4200))]
TRANSPORT = [("Uber India", "uber@axisbank", "UPI", (90, 520)), ("Ola Cabs", "olacabs@icici", "UPI", (80, 480)),
             ("Rapido", "rapido@ybl", "UPI", (40, 200)), ("IRCTC", "irctc@sbi", "UPI", (350, 2200)),
             ("Indian Oil", "", "CARD", (500, 2500))]
SHOP = [("Amazon", "amazon@apl", "CARD", (300, 6500)), ("Flipkart", "flipkart@axisbank", "UPI", (300, 5500)),
        ("Myntra", "myntra@icici", "UPI", (400, 3500)), ("Decathlon", "", "CARD", (500, 4000))]
HEALTH = [("Apollo Pharmacy", "apollopharmacy@ybl", "UPI", (150, 1800)), ("Tata 1mg", "1mg@icici", "UPI", (200, 1500)),
          ("Practo", "practo@hdfcbank", "UPI", (300, 900))]
FUN = [("BookMyShow", "bms@icici", "UPI", (250, 1400))]

PROFILES = [
    {"city": "BENGALURU", "salary": 85000, "rent": (22000, "HOUSE RENT"), "emi": ("BAJAJ FINSERV BIKE LOAN EMI", 8500),
     "sip": ("ZERODHA COIN", 10000), "lic": None, "electricity": ("BESCOM", "bescom@icici"),
     "mobile": ("JIO PREPAID", "jio@icici", 349), "broadband": ("ACT FIBERNET", "actfibernet@icici", 1049),
     "subs": [("Netflix", 649, 12, "CARD"), ("Spotify", 119, 15, "UPI")],
     "counts": {"food": (10, 16), "grocery": (5, 9), "transport": (6, 12), "shop": (1, 3), "health": (0, 2),
                "fun": (0, 2), "p2p": (1, 3), "atm": (0, 2), "local": (1, 3)}, "opening": 42000, "fees": None},
    {"city": "CHENNAI", "salary": 38000, "rent": (9500, "PG RENT"), "emi": ("BAJAJ FINSERV PHONE EMI", 3200),
     "sip": ("GROWW", 2000), "lic": None, "electricity": ("TANGEDCO", "tangedco@icici"),
     "mobile": ("AIRTEL PREPAID", "airtel@icici", 299), "broadband": None,
     "subs": [("Netflix", 649, 8, "CARD"), ("Spotify", 119, 14, "UPI"), ("Hotstar", 299, 20, "UPI")],
     "counts": {"food": (22, 32), "grocery": (3, 6), "transport": (10, 18), "shop": (2, 5), "health": (0, 1),
                "fun": (1, 3), "p2p": (2, 5), "atm": (1, 3), "local": (2, 4)}, "opening": 30000, "fees": None},
    {"city": "MUMBAI", "salary": 150000, "rent": (3500, "SOCIETY MAINTENANCE"), "emi": ("HDFC LTD HOME LOAN EMI", 32000),
     "sip": ("ZERODHA COIN", 25000), "lic": ("LIC OF INDIA PREMIUM", 4200),
     "electricity": ("ADANI ELECTRICITY", "adanielectricity@icici"),
     "mobile": ("AIRTEL POSTPAID", "airtel@icici", 799), "broadband": ("JIOFIBER", "jiofiber@icici", 999),
     "subs": [("Netflix", 649, 10, "CARD"), ("Spotify", 119, 16, "UPI"), ("Amazon Prime", 1499, 5, "CARD")],
     "counts": {"food": (8, 14), "grocery": (8, 14), "transport": (8, 14), "shop": (2, 5), "health": (1, 3),
                "fun": (1, 2), "p2p": (2, 4), "atm": (0, 2), "local": (2, 4)}, "opening": 120000,
     "fees": ("SCHOOL FEE TERM", 18000, (7, 10))},
]


def months_between(start, end):
    cur = date(start.year, start.month, 1)
    while cur <= end:
        yield cur.year, cur.month
        cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)


def build_user(idx, prof, end_date, seed):
    rng = random.Random(seed + idx)
    fake = Faker("en_IN")
    fake.seed_instance(seed + idx)
    start = end_date - timedelta(days=DAYS)
    city = prof["city"]
    last4 = f"{rng.randint(0, 9999):04d}"
    rows = []

    def ref():
        return str(rng.randint(10 ** 11, 10 ** 12 - 1))

    def emit(day, amount, direction, channel, narration):
        if day < start or day > end_date:
            return
        ts = datetime(day.year, day.month, day.day, rng.randint(7, 22), rng.randint(0, 59), rng.randint(0, 59))
        rows.append({"timestamp": ts, "amount": round(float(amount), 2), "direction": direction,
                     "channel": channel, "description": narration})

    def dom(y, m, d):
        return date(y, m, min(d, calendar.monthrange(y, m)[1]))

    def rand_day(y, m):
        return date(y, m, rng.randint(1, calendar.monthrange(y, m)[1]))

    def merchant_narr(name, vpa, mode):
        if mode == "UPI":
            if rng.random() < 0.5:
                return f"UPI/{ref()}/{name}/{vpa}/Payment from PhonePe"
            return f"UPI-{name.upper()}-{vpa}-HDFC0{rng.randint(0, 999999):06d}-{ref()}-UPI"
        if rng.random() < 0.5:
            return f"POS 4{last4}XXXXXXXX{last4} {name.upper()} {city}"
        return f"ECOM PUR/{name.upper()}/{ref()}"

    def mode_channel(mode):
        return "UPI" if mode == "UPI" else "card"

    def phone():
        return str(rng.choice([9, 8, 7])) + str(rng.randint(10 ** 8, 10 ** 9 - 1))

    company = fake.last_name().upper() + " TECHNOLOGIES PVT LTD"
    landlord = fake.name().upper()
    rent_amt, rent_label = prof["rent"]

    for y, m in months_between(start, end_date):
        mon = date(y, m, 1).strftime("%b").upper()
        emit(dom(y, m, 1), prof["salary"], "credit", "netbanking",
             f"NEFT-N{ref()[:9]}-{company}-SALARY {mon}")
        emit(dom(y, m, rng.randint(1, 5)), rent_amt, "debit", "netbanking",
             f"IMPS-{ref()}-{landlord}-{rent_label} {mon}")
        if prof["emi"]:
            emit(dom(y, m, 7), prof["emi"][1], "debit", "netbanking", f"NACH-DR-{prof['emi'][0]}-{ref()[:8]}")
        if prof["sip"]:
            emit(dom(y, m, 5), prof["sip"][1], "debit", "netbanking", f"NACH-DR-{prof['sip'][0]} SIP-{ref()[:8]}")
        if prof["lic"]:
            emit(dom(y, m, 9), prof["lic"][1], "debit", "netbanking", f"{prof['lic'][0]}-{ref()[:8]}")
        if prof["fees"] and m in prof["fees"][2]:
            emit(dom(y, m, 6), prof["fees"][1], "debit", "netbanking",
                 f"NEFT-{ref()[:9]}-{prof['fees'][0]}-{fake.last_name().upper()} SCHOOL")
        name, vpa = prof["electricity"]
        emit(dom(y, m, rng.randint(6, 10)), rng.uniform(1400, 2600), "debit", "UPI",
             f"UPI/{ref()}/{vpa}/{name} BILL PAYMENT/Payment from PhonePe")
        mname, mvpa, mamt = prof["mobile"]
        emit(dom(y, m, 10), mamt, "debit", "UPI", f"UPI/{ref()}/{mvpa}/{mname} RECHARGE/Payment from PhonePe")
        if prof["broadband"]:
            bname, bvpa, bamt = prof["broadband"]
            emit(dom(y, m, 11), bamt, "debit", "UPI", f"UPI/{ref()}/{bvpa}/{bname}/Payment from PhonePe")
        for sname, samt, sday, smode in prof["subs"]:
            if smode == "CARD":
                emit(dom(y, m, sday), samt, "debit", "card", f"ECOM PUR/{sname.upper()} COM/{ref()}")
            else:
                emit(dom(y, m, sday), samt, "debit", "UPI",
                     f"UPI/{ref()}/{sname.lower().replace(' ', '')}@icici/{sname.upper()} INDIA/AutoPay mandate")
        if m == 9:
            emit(dom(y, m, 30), rng.uniform(350, 900), "credit", "netbanking",
                 f"INT.PD:01-07-{y} to 30-09-{y}")

        for key, pool in (("food", FOOD), ("grocery", GROCERY), ("transport", TRANSPORT), ("shop", SHOP),
                          ("health", HEALTH), ("fun", FUN)):
            lo, hi = prof["counts"][key]
            for _ in range(rng.randint(lo, hi)):
                name, vpa, mode, (amin, amax) = rng.choice(pool)
                emit(rand_day(y, m), rng.randint(amin, amax), "debit", mode_channel(mode),
                     merchant_narr(name, vpa, mode))
        for _ in range(rng.randint(*prof["counts"]["local"])):
            shop = f"{fake.last_name()} Stores".upper()
            emit(rand_day(y, m), rng.randint(120, 1800), "debit", "UPI",
                 f"UPI/{ref()}/{shop}/{fake.last_name().lower()}@okaxis/Payment from PhonePe")
        for _ in range(rng.randint(*prof["counts"]["p2p"])):
            emit(rand_day(y, m), rng.randint(200, 3000), "debit", "UPI", f"UPI/{ref()}/{phone()}@ybl/Sent using Paytm")
        if rng.random() < 0.6:
            emit(rand_day(y, m), rng.randint(500, 4000), "credit", "UPI", f"UPI/{ref()}/{phone()}@ybl/Received from friend")
        for _ in range(rng.randint(*prof["counts"]["atm"])):
            emit(rand_day(y, m), rng.choice([2000, 3000, 5000]), "debit", "cash", f"ATM WDL {ref()[:6]} {city}")

    df = pd.DataFrame(rows).sort_values("timestamp").reset_index(drop=True)
    delta = np.where(df["direction"] == "credit", df["amount"], -df["amount"])
    cum = np.cumsum(delta)
    opening = max(prof["opening"], float(-cum.min()) + 2000)
    df["balance_after"] = np.round(opening + cum, 2)
    df["txn_id"] = [f"SYN-U{idx}-{i:05d}" for i in range(len(df))]
    df["user_id"] = f"SYNTHETIC_USER_{idx}"
    df["merchant"] = ""
    df["category"] = ""
    df["data_source"] = "SYNTHETIC"
    return df[config.SCHEMA_COLUMNS + ["data_source"]]


def main(end_date=DEFAULT_END, seed=config.SEED):
    config.ensure_dirs()
    frames = []
    for idx, prof in enumerate(PROFILES, start=1):
        df = build_user(idx, prof, end_date, seed)
        path = config.DEMO_DIR / f"SYNTHETIC_demo_user_{idx}.csv"
        df.to_csv(path, index=False)
        frames.append(df)
        print(f"[SYNTHETIC] user {idx} ({prof['city'].title()}): {len(df)} transactions, "
              f"{df['timestamp'].min():%Y-%m-%d} to {df['timestamp'].max():%Y-%m-%d} -> {path}")
    sample = frames[0].head(90).copy()
    sample["timestamp"] = sample["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")
    request = {"_note": "SYNTHETIC DATA for demo only",
               "transactions": sample[["txn_id", "user_id", "timestamp", "amount", "direction", "description",
                                       "channel"]].to_dict(orient="records")}
    req_path = config.DEMO_DIR / "SYNTHETIC_analyze_request.json"
    with open(req_path, "w", encoding="utf-8") as fh:
        json.dump(request, fh, indent=2)
    with open(config.DEMO_DIR / "SYNTHETIC_README.txt", "w", encoding="utf-8") as fh:
        fh.write("ALL FILES IN THIS FOLDER ARE SYNTHETIC. They were generated with Faker and random numbers "
                 "for UI demos only. They are not real transactions and must not be used to train or "
                 "evaluate the model.\n")
    print(f"[SYNTHETIC] sample API request -> {req_path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--end-date", default=DEFAULT_END.isoformat(), help="YYYY-MM-DD, last day of data")
    ap.add_argument("--seed", type=int, default=config.SEED)
    a = ap.parse_args()
    main(date.fromisoformat(a.end_date), a.seed)