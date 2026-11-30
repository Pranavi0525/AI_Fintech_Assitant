"""
Builds the fund universe by CATEGORY RULES (no hand-picked names):
  1. keep only Direct plan + Growth option (regular and IDCW/dividend excluded and counted),
  2. assign each scheme to a bucket using the regex rules in config.UNIVERSE_RULES,
  3. order candidates by scheme code (older funds first, one per AMC first),
  4. keep the first candidates whose real NAV history (mfapi.in / cache) is >= 3.1 years and fresh.

Run:  python -m src.phase3.fund_universe
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from src.phase3 import config as cfg
from src.phase3 import data_loader as dl

DIV_RE = r"idcw|dividend|payout|reinvest|income distribution"


def classify(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy().reset_index(drop=True)
    plan = d["plan"].fillna("").str.lower()
    opt = d["option"].fillna("").str.lower()
    name = d["scheme_name"].fillna("").str.lower()
    d["is_direct"] = plan.str.contains("direct") | (plan.eq("") & name.str.contains("direct"))
    d["is_idcw"] = opt.str.contains(DIV_RE) | (opt.eq("") & name.str.contains(DIV_RE))
    d["is_growth"] = (opt.str.contains("growth") | (opt.eq("") & name.str.contains("growth"))) & ~d["is_idcw"]
    d["name_excluded"] = name.str.contains(cfg.GLOBAL_NAME_EXCLUDE, regex=True)
    d["exclusion_reason"] = np.select(
        [~d["is_direct"], d["is_idcw"], ~d["is_growth"], d["name_excluded"], d["nav"].isna()],
        ["regular_plan", "idcw_or_dividend", "non_growth_option", "excluded_name_pattern", "nav_missing"],
        default="")
    return d


def assign_buckets(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["bucket"] = ""
    cat = d["category"].fillna("")
    name = d["scheme_name"].fillna("")
    for rule in cfg.UNIVERSE_RULES:
        m = cat.str.contains(rule["category_regex"], case=False, regex=True)
        if rule.get("name_regex"):
            m &= name.str.contains(rule["name_regex"], case=False, regex=True)
        if rule.get("name_exclude"):
            m &= ~name.str.contains(rule["name_exclude"], case=False, regex=True)
        m &= d["bucket"].eq("")
        d.loc[m, "bucket"] = rule["bucket"]
    d["asset_class"] = d["bucket"].map(cfg.BUCKET_TO_ASSET_CLASS).fillna("")
    return d


def build_universe(refresh: bool = False, verbose: bool = True) -> pd.DataFrame:
    cfg.ensure_dirs()
    sch = dl.load_scheme_table(refresh=refresh, verbose=verbose)
    amfi_date = sch["date"].max()
    d = assign_buckets(classify(sch))

    in_scope = d[d["bucket"] != ""]
    report = {
        "amfi_snapshot_date": str(amfi_date.date()),
        "total_scheme_rows": int(len(d)),
        "exclusions_all_rows_first_matching_reason": d.loc[d["exclusion_reason"] != "", "exclusion_reason"].value_counts().to_dict(),
        "rows_matching_a_bucket_rule": int(len(in_scope)),
        "exclusions_inside_bucket_categories": in_scope.loc[in_scope["exclusion_reason"] != "", "exclusion_reason"].value_counts().to_dict(),
        "direct_growth_candidates_per_bucket": in_scope[in_scope["exclusion_reason"] == ""]["bucket"].value_counts().to_dict(),
        "selection_rule": ("direct+growth only; per bucket order by scheme code ascending (older first), one fund per AMC first; "
                           f"accept if NAV history >= {cfg.UNIVERSE_MIN_HISTORY_YEARS} years and last NAV within "
                           f"{cfg.UNIVERSE_MAX_NAV_AGE_DAYS} days of the AMFI date"),
        "skipped": [], "bucket_results": {},
    }
    if verbose:
        print("=" * 78)
        print("PHASE 3 - FUND UNIVERSE (rule-based)")
        print("=" * 78)
        print(f"AMFI snapshot date          : {amfi_date.date()}")
        print(f"Total scheme rows           : {len(d)}")
        print(f"Excluded (first reason)     : {report['exclusions_all_rows_first_matching_reason']}")
        print(f"  -> regular plans excluded : {report['exclusions_all_rows_first_matching_reason'].get('regular_plan', 0)}")
        print(f"  -> IDCW/dividend excluded : {report['exclusions_all_rows_first_matching_reason'].get('idcw_or_dividend', 0)}")
        print(f"Direct-growth candidates    : {report['direct_growth_candidates_per_bucket']}")

    elig = d[(d["exclusion_reason"] == "") & (d["bucket"] != "")].copy()
    elig["code_int"] = pd.to_numeric(elig["scheme_code"], errors="coerce")
    elig = elig.dropna(subset=["code_int"]).sort_values("code_int")

    accepted, order_no = [], 0
    for rule in cfg.UNIVERSE_RULES:
        b, quota = rule["bucket"], rule["quota"]
        sub = elig[elig["bucket"] == b]
        if sub.empty:
            msg = f"bucket '{b}': no direct-growth schemes matched rule {rule['category_regex']!r}"
            report["skipped"].append(msg)
            if verbose:
                print("  WARNING:", msg)
            continue
        first = sub.drop_duplicates("amc", keep="first")
        rest = sub.drop(first.index)
        cands = pd.concat([first, rest]).head(quota * cfg.CANDIDATE_OVERSAMPLE)
        got, short, stale, nodata = 0, 0, 0, 0
        if verbose:
            print(f"\n[{b}] quota {quota}, checking up to {len(cands)} candidates")
        for row in cands.itertuples():
            if got >= quota:
                break
            s, src, _ = dl.fetch_mfapi(row.scheme_code)
            if s is None or len(s) < 30:
                nodata += 1
                if verbose:
                    print(f"   {row.scheme_code}: no NAV history ({src})")
                continue
            yrs = (s.index.max() - s.index.min()).days / 365.25
            if yrs < cfg.UNIVERSE_MIN_HISTORY_YEARS:
                short += 1
                if verbose:
                    print(f"   {row.scheme_code}: only {yrs:.1f}y history -> rejected")
                continue
            if (amfi_date - s.index.max()).days > cfg.UNIVERSE_MAX_NAV_AGE_DAYS:
                stale += 1
                if verbose:
                    print(f"   {row.scheme_code}: last NAV {s.index.max().date()} is stale -> rejected")
                continue
            got += 1
            order_no += 1
            accepted.append(dict(
                scheme_code=row.scheme_code, scheme_name=row.scheme_name, amc=row.amc, category=row.category,
                bucket=b, asset_class=cfg.BUCKET_TO_ASSET_CLASS[b], isin=row.isin, nav=row.nav,
                nav_date=row.date, history_start=s.index.min(), history_end=s.index.max(),
                history_years=round(yrs, 2), n_obs=len(s), history_source=src, history_verified=True,
                selection_order=order_no))
            if verbose:
                print(f"   + {row.scheme_code}: {row.scheme_name[:60]} | {yrs:.1f}y | {src}")
        report["bucket_results"][b] = dict(quota=quota, accepted=got, rejected_short_history=short,
                                           rejected_stale=stale, no_history=nodata)
        if got < quota and verbose:
            print(f"   NOTE: bucket '{b}' filled {got}/{quota}")

    if not accepted:
        print("\nWARNING: no fund history could be verified (offline with empty cache?). Writing UNVERIFIED candidates "
              "so you can inspect the rules; re-run online to build a usable universe.")
        order_no = 0
        for rule in cfg.UNIVERSE_RULES:
            sub = elig[elig["bucket"] == rule["bucket"]]
            first = sub.drop_duplicates("amc", keep="first")
            for row in pd.concat([first, sub.drop(first.index)]).head(rule["quota"]).itertuples():
                order_no += 1
                accepted.append(dict(
                    scheme_code=row.scheme_code, scheme_name=row.scheme_name, amc=row.amc, category=row.category,
                    bucket=rule["bucket"], asset_class=cfg.BUCKET_TO_ASSET_CLASS[rule["bucket"]], isin=row.isin,
                    nav=row.nav, nav_date=row.date, history_start=pd.NaT, history_end=pd.NaT, history_years=np.nan,
                    n_obs=0, history_source="missing", history_verified=False, selection_order=order_no))
    uni = pd.DataFrame(accepted)
    uni.to_csv(cfg.UNIVERSE_CSV, index=False)
    report["universe_size"] = int(len(uni))
    report["universe_by_asset_class"] = uni["asset_class"].value_counts().to_dict() if len(uni) else {}
    report["skipped"] += list(dl.SKIPPED)
    cfg.UNIVERSE_REPORT_JSON.write_text(json.dumps(cfg.to_jsonable(report), indent=2), encoding="utf-8")
    if verbose:
        print("\n" + "-" * 78)
        print(f"Universe size: {len(uni)} funds  |  by asset class: {report['universe_by_asset_class']}")
        print(f"Saved: {cfg.UNIVERSE_CSV}")
        print(f"Saved: {cfg.UNIVERSE_REPORT_JSON}")
        if not 25 <= len(uni) <= 40:
            print("  NOTE: universe size is outside the 25-40 target; see skipped items above.")
        print(cfg.DISCLAIMER)
    return uni


def load_universe() -> pd.DataFrame:
    if not cfg.UNIVERSE_CSV.exists():
        raise FileNotFoundError(f"{cfg.UNIVERSE_CSV} not found. Run: python -m src.phase3.fund_universe")
    return pd.read_csv(cfg.UNIVERSE_CSV, dtype={"scheme_code": str})


def main() -> None:
    build_universe()


if __name__ == "__main__":
    main()