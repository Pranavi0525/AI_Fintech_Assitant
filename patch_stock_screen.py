"""Adds the educational Indian stock screen. Edits files IN PLACE (safe to re-run). Run from the project root:
    python patch_stock_screen.py
Needs the two NEW files in place first: src/phase3/stock_screen.py and tests/test_stock_screen*.py
Touches: src/phase6/intent.py, src/phase6/orchestrator.py, app/routers/investments.py, frontend/components/ChatCards.tsx
"""
import pathlib, sys
bad = []

def patch(path, marker, old, new, append=False):
    p = pathlib.Path(path)
    if not p.exists():
        bad.append(f"{path}: file not found"); return
    s = p.read_text(encoding="utf-8")
    if marker in s:
        print(f"  already applied: {path} [{marker[:36]}]"); return
    if append:
        p.write_text(s.rstrip("\n") + "\n" + new, encoding="utf-8"); print(f"  appended: {path}"); return
    if s.count(old) != 1:
        bad.append(f"{path}: anchor for [{marker[:36]}] not found exactly once"); return
    p.write_text(s.replace(old, new, 1), encoding="utf-8"); print(f"  patched: {path} [{marker[:36]}]")

# ------------------------------------------------------------------ intent.py
patch("src/phase6/intent.py", '"stock_screen", "small_talk"',
      '"reminders", "loan_emi", "my_money", "small_talk", "out_of_scope")',
      '"reminders", "loan_emi", "my_money", "stock_screen", "small_talk", "out_of_scope")')

patch("src/phase6/intent.py", "_STOCK_WORDS = ",
      "def mentions_foreign_market(message: str) -> bool:",
      r'''# "which stocks suit me" style questions -> the educational screen; tip/timing questions stay refused (RAG advice redirect)
_STOCK_WORDS = re.compile(r"\b(?:stocks?|shares|equities)\b")
_STOCK_ASK = re.compile(r"\b(?:suggest\w*|recommend\w*|best|good|pick|which|suit\w*|right for|my profile|my risk|safe|stable|"
                        r"low[- ]risk|should i (?:buy|invest)|worth)\b")
_STOCK_TIMING = re.compile(r"\b(?:this week|today|tomorrow|right now|intraday|target|tips?|multibagger|double|guarantee\w*|"
                           r"quick|short[- ]term trade|next year|next month)\b")


def mentions_foreign_market(message: str) -> bool:''')

patch("src/phase6/intent.py", "stock_screen_rule",
      "    for i, rule in enumerate(_INVEST_RULES):\n",
      '''    if not knowledge_start and _STOCK_WORDS.search(t) and (_STOCK_ASK.search(t) or _STOCK_TIMING.search(t)):
        if _STOCK_TIMING.search(t):
            return IntentResult("knowledge_qa", 0.8, "stock_tip_to_rag")
        return IntentResult("stock_screen", 0.85, "stock_screen_rule")

    for i, rule in enumerate(_INVEST_RULES):
''')

# ------------------------------------------------------------------ orchestrator.py
patch("src/phase6/orchestrator.py", 'in ("investment_reco", "out_of_scope", "knowledge_qa", "stock_screen")',
      'if intent in ("investment_reco", "out_of_scope", "knowledge_qa") and mentions_foreign_market(message):',
      'if intent in ("investment_reco", "out_of_scope", "knowledge_qa", "stock_screen") and mentions_foreign_market(message):')

patch("src/phase6/orchestrator.py", "_stock_screen(registry, store, token, message)",
      '    if intent == "my_money":\n        return await _my_money(registry, store, token, message)\n',
      '    if intent == "my_money":\n        return await _my_money(registry, store, token, message)\n'
      '    if intent == "stock_screen":\n        return await _stock_screen(registry, store, token, message)\n')

patch("src/phase6/orchestrator.py", "def summarize_stock_screen",
      "async def _list_beneficiaries(registry, token) -> list[dict]:",
      r'''def summarize_stock_screen(d: dict) -> str:
    """Chat text built ONLY from numbers that are also in the card, so the agent's number validator can check it."""
    picks = d.get("picks") or []
    lines = [f"Educational screen of Indian large-cap stocks for your {d.get('band_used')} band, using the last "
             f"{d.get('window_years')} years of prices (data as of {d.get('data_as_of')})."]
    if d.get("band_used") != d.get("band_requested") and d.get("savings_rate_pct") is not None:
        lines.append(f"Your band was lowered from {d.get('band_requested')} to {d.get('band_used')} because your recorded "
                     f"savings rate is {d['savings_rate_pct']}%.")
    elif d.get("savings_rate_pct") is None:
        lines.append("No income was recorded, so I could not check your savings rate and used your saved band as it is.")
    if not picks:
        lines.append(f"No stock passes this band's risk limits in the price data I have ({d.get('with_data')} of "
                     f"{d.get('universe_size')} stocks had enough history).")
    else:
        lines.append(f"{d.get('passing')} of {d.get('with_data')} stocks with enough history pass this band's limits. "
                     "Best matches on historical risk and return:")
        ml = d.get("ml") or {}
        if ml.get("used"):
            lines.append(f"The order also uses a trained model's resilience estimate: the chance that a stock's worst fall over "
                         f"the next {ml.get('horizon_days')} trading days stays shallower than {ml.get('drawdown_limit_pct')}%.")
        for p in picks:
            res = f", resilience estimate {p['resilience_pct']}%" if p.get("resilience_pct") is not None else ""
            lines.append(f"- {p['name']} ({p['sector']}): beta {p['beta']:.2f}, volatility {p['vol_pct']}%, "
                         f"worst fall {p['drawdown_pct']}%{res}.")
    lines.append("This is a screen of past data, not a recommendation to buy or sell any security.")
    return "\n".join(lines)


async def _stock_screen(registry, store, token, message):
    if not token:
        return login_required(registry, "stock_screen", "investments")
    uid = await identify(registry, token)
    saved = store.get_band(uid)
    if not saved:
        return respond(registry, "stock_screen", "investments",
                       "I need your risk profile before I can screen stocks for you. It takes about two minutes: "
                       "eight questions on the Invest page.",
                       cards=[{"type": "risk_questionnaire", "data": {"href": "/invest"}}], disclaimer=config.DISCLAIMER)
    rate, note = None, None
    try:
        analysis, _ = await analyze_user(registry, token, store=store)
        s = (analysis or {}).get("summary") or {}
        income = _num(s, "total_income")
        if income is not None and income > 0:
            rate = _num(s, "savings_rate_pct")
    except (ModuleOffline, UpstreamError):
        note = "The budget module was not reachable, so I could not adjust for your savings rate."
    body: dict = {"band": saved["band"], "n": 5}
    if rate is not None:
        body["savings_rate_pct"] = rate
    reply = await registry.investments.request("POST", "/screen-stocks", json_body=body)
    if reply.status == 409:
        return respond(registry, "stock_screen", "investments",
                       "The stock price data has not been downloaded yet, so I can't screen stocks. The project owner can "
                       "download it once with: python -m src.phase3.stock_screen --refresh", disclaimer=config.DISCLAIMER)
    if reply.status >= 400 or not isinstance(reply.data, dict):
        raise UpstreamError("investments", reply.status, "stock screen failed")
    d = reply.data
    text = summarize_stock_screen(d)
    if note:
        text += " Note: " + note
    return respond(registry, "stock_screen", "investments", text,
                   cards=[{"type": "stock_screen", "data": {**d, "note": note}}],
                   disclaimer=d.get("disclaimer") or config.DISCLAIMER, modules_used=["budget", "investments"])


async def _list_beneficiaries(registry, token) -> list[dict]:''')

# ------------------------------------------------------------------ investments router
patch("app/routers/investments.py", "def screen_stocks", "", r'''

class StockScreenRequest(BaseModel):
    band: str
    n: int = Field(default=5, ge=1, le=10)
    savings_rate_pct: Optional[float] = Field(default=None, ge=-1000, le=100)


@router.post("/screen-stocks")
def screen_stocks(req: StockScreenRequest):
    """Educational Indian large-cap stock SCREEN for a risk band (optionally lowered by the user's savings rate).
    Reads cached prices only; run `python -m src.phase3.stock_screen --refresh` once to download them."""
    from src.phase3 import stock_screen as ss
    if req.band not in cfg.BAND_ORDER:
        raise HTTPException(422, f"band must be one of {cfg.BAND_ORDER}")
    try:
        return ss.screen_from_cache(req.band, n=req.n, savings_rate_pct=req.savings_rate_pct)
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc))
''', append=True)

# ------------------------------------------------------------------ frontend card
patch("frontend/components/ChatCards.tsx", 'case "stock_screen"',
      '    case "module_offline":',
      r'''    case "stock_screen": {
      const picks: Json[] = d.picks ?? [];
      return (
        <div className="rounded-lg border border-line p-3 text-sm space-y-2" role="group" aria-label="Educational stock screen">
          <p className="font-semibold">Educational stock screen: {d.band_used} band</p>
          {d.band_used !== d.band_requested && (
            <p role="status" className="text-xs">▲ Band lowered from {d.band_requested}: {(d.cap_reasons ?? []).join(" ")}</p>
          )}
          {picks.length > 0 ? (
            <table className="w-full text-left">
              <caption className="sr-only">Stocks passing the {d.band_used} band limits, best match first</caption>
              <thead className="text-xs text-muted"><tr>
                <th className="py-1 pr-2">Stock</th><th className="pr-2 text-right">Score</th><th className="pr-2 text-right">Beta</th>
                <th className="pr-2 text-right">Volatility</th><th className="pr-2 text-right">Worst fall</th><th className="pr-2 text-right">3y return</th><th className="text-right">Resilience</th>
              </tr></thead>
              <tbody>{picks.map((p) => (
                <tr key={p.symbol} className="border-t border-line">
                  <td className="py-1 pr-2">{p.name}<span className="text-muted"> · {p.sector}</span></td>
                  <td className="pr-2 text-right">{p.score}</td><td className="pr-2 text-right">{Number(p.beta).toFixed(2)}</td>
                  <td className="pr-2 text-right">{p.vol_pct}%</td><td className="pr-2 text-right">{p.drawdown_pct}%</td>
                  <td className="pr-2 text-right">{p.cagr3y_pct}%</td>
                  <td className="text-right">{p.resilience_pct != null ? `${p.resilience_pct}%` : "–"}</td>
                </tr>))}</tbody>
            </table>
          ) : <p>No stock passes this band's limits in the price data available.</p>}
          {picks.length > 0 && (
            <details className="text-xs">
              <summary className="cursor-pointer">Why these passed</summary>
              <ul className="mt-1 list-disc pl-5">{picks.map((p) => <li key={p.symbol}>{p.name}: {(p.reasons ?? []).join("; ")}{(p.drivers ?? []).length > 0 ? ` Model drivers: ${(p.drivers ?? []).map((x: Json) => `${x.label} ${x.effect}`).join(", ")}.` : ""}</li>)}</ul>
            </details>
          )}
          <p className="text-xs text-muted">
            {d.passing} of {d.with_data} stocks with enough history pass; {d.universe_size} screened; prices as of {d.data_as_of}. Historical risk only: not a
            recommendation to buy or sell.{d.ml?.used ? ` Resilience = model estimate that the worst fall over the next ${d.ml.horizon_days} trading days stays under ${d.ml.drawdown_limit_pct}% (walk-forward AUC ${d.ml.walk_forward_auc ?? "n/a"}).` : ""}{d.note ? ` ${d.note}` : ""}
          </p>
        </div>
      );
    }

    case "module_offline":''')

if bad:
    print("\nCOULD NOT APPLY:", *bad, sep="\n  - "); sys.exit(1)
print("\nDone. Now run: python -m pytest -q   then restart the Investments module (:8002) AND the gateway.")
