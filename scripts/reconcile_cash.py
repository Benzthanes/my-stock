#!/usr/bin/env python3
"""
Compare the balances shown in the Dime! app with data/ledger.json and data/portfolio.json.

Read-only. It never writes any file. Pass what the app shows and it prints each difference.

Usage:
    python3 scripts/reconcile_cash.py --save 40000.59 --usd 3506.20
    python3 scripts/reconcile_cash.py --usd 3506.20 --holding LLY=27.6477631 --holding NOK=10

Exit code is 0 when everything is within tolerance and 1 when anything differs, so it can gate a script.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.trades import data_path, load_ledger  # noqa: E402

CASH_TOLERANCE = 0.005    # half a satang / half a cent
SHARE_TOLERANCE = 1e-6


def _holding_arg(text: str):
    ticker, sep, shares = text.partition("=")
    if not sep or not ticker.strip():
        raise argparse.ArgumentTypeError(f"expected TICKER=SHARES, got {text!r}")
    try:
        return ticker.strip().upper(), float(shares)
    except ValueError:
        raise argparse.ArgumentTypeError(f"shares must be a number in {text!r}") from None


def load_holdings(portfolio_path: Optional[str] = None) -> Dict[str, float]:
    with open(portfolio_path or data_path("portfolio.json"), encoding="utf-8") as f:
        portfolio = json.load(f)
    return {h["ticker"].upper(): float(h["shares"]) for h in portfolio.get("holdings", [])}


def reconcile(app_save: Optional[float] = None, app_usd: Optional[float] = None,
              app_holdings: Optional[Dict[str, float]] = None,
              ledger_path: Optional[str] = None, portfolio_path: Optional[str] = None) -> List[Dict]:
    """One row per item checked: name, recorded, app, diff, ok."""
    rows = []
    cash = load_ledger(ledger_path)["cash"]
    for name, app_value, recorded in (("Dime! Save (THB)", app_save, cash.get("dime_save_thb", 0.0)),
                                      ("Dime! USD", app_usd, cash.get("dime_usd", 0.0))):
        if app_value is None:
            continue
        diff = round(app_value - recorded, 2)
        rows.append({"name": name, "recorded": recorded, "app": app_value, "diff": diff,
                     "ok": abs(app_value - recorded) <= CASH_TOLERANCE})
    if app_holdings:
        recorded_holdings = load_holdings(portfolio_path)
        for ticker in sorted(set(app_holdings) | set(recorded_holdings)):
            recorded = recorded_holdings.get(ticker, 0.0)
            app_value = app_holdings.get(ticker, 0.0)
            diff = round(app_value - recorded, 7)
            rows.append({"name": f"{ticker} (หุ้น)", "recorded": recorded, "app": app_value, "diff": diff,
                         "ok": abs(diff) <= SHARE_TOLERANCE})
    return rows


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Compare Dime! app balances with the ledger (read-only).")
    parser.add_argument("--save", type=float, help="Dime! Save balance shown in the app (THB)")
    parser.add_argument("--usd", type=float, help="Dime! USD balance shown in the app")
    parser.add_argument("--holding", type=_holding_arg, action="append", default=[],
                        help="TICKER=SHARES as shown in the app; repeat for each stock. "
                             "When given, tickers missing here count as 0 shares in the app.")
    args = parser.parse_args(argv)
    if args.save is None and args.usd is None and not args.holding:
        parser.error("give at least one of --save, --usd or --holding")

    rows = reconcile(args.save, args.usd, dict(args.holding) or None)
    for r in rows:
        mark = "OK  " if r["ok"] else "DIFF"
        fmt = ",.7f" if "หุ้น" in r["name"] else ",.2f"
        print(f"[{mark}] {r['name']:<18} ledger {r['recorded']:>16{fmt}}  app {r['app']:>16{fmt}}  "
              f"diff {r['diff']:+{fmt}}")
    bad = [r for r in rows if not r["ok"]]
    print(f"ตรวจ {len(rows)} รายการ ต่าง {len(bad)} รายการ. ไม่ได้เขียนไฟล์ใด.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
