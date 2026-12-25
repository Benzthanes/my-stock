"""
Master Portfolio & Account Summary Engine
Aggregates:
1. KKP Official Statement (Deposits & Cash)
2. Live Active Holdings (from TradingView API)
3. Closed Realized Trades Ledger (trades.json)
4. Dividend Stream
5. Complete Buy Orders Ledger (55 buy orders from OCR with accurate execution dates)
6. Complete Cash Flow & Deposit Ledger (54 transactions from KKP Statement & Dime! Save since account opening)
into one single interactive HTML Master Dashboard and CLI summary.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from src.portfolio import load_portfolio, analyze_portfolio
from src.trades import (
    load_trades, calculate_trades_summary, load_ledger,
    resolve_slip_relative_path, get_slip_modal_component, _atomic_write_many
)
from html import escape

from src.fmt import FMT_MONEY_JS, money, pct
from src.fx import resolve_usdthb, resolve_usdthb_with_source
from src.html_report import get_chart_modal_component, _make_chart_onclick, _format_fx_badge
from src.nav import nav_bar_html
from src.portfolio import CONCENTRATION_WARN_PCT
from src.scoring import ETF_TICKERS
from src.wealth_timeline import calculate_daily_wealth_timeline

MONTH_MAP = {
    "มค": 1, "กพ": 2, "มีค": 3, "เมย": 4, "พค": 5, "มิย": 6,
    "กค": 7, "สค": 8, "กย": 9, "ตค": 10, "พย": 11, "ธค": 12
}

CONCENTRATION_RISK_THRESHOLD_PCT = CONCENTRATION_WARN_PCT


def format_win_rate_text(winning_trades: int, total_trades: int, win_rate_pct: float) -> str:
    """Format Win Rate: show % only when >= 20 trades, else show 'X/Y ไม้กำไร'."""
    if total_trades >= 20:
        return f"Win Rate {win_rate_pct:.1f}% ({winning_trades}/{total_trades} ไม้กำไร)"
    elif total_trades > 0:
        return f"{winning_trades}/{total_trades} ไม้กำไร"
    return "0/0 ไม้กำไร"


def parse_num(val_str):
    if not val_str:
        return 0.0
    s = re.sub(r"[^\d\.\-]", "", str(val_str))
    try:
        return float(s)
    except:
        return 0.0


def parse_thai_date(date_str):
    if not date_str:
        return (0, 0, 0, 0, 0, 0)
    m = re.search(r"(\d{1,2})\s+([^\s]+)\s+(\d{2,4})\s*-\s*(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?", str(date_str))
    if m:
        day = int(m.group(1))
        raw_m = re.sub(r"[\.\s]", "", m.group(2))
        month = MONTH_MAP.get(raw_m, 0)
        year = int(m.group(3))
        if year < 100:
            year += 2000 - 43
        elif year > 2500:
            year -= 543
        hour = int(m.group(4))
        minute = int(m.group(5))
        second = int(m.group(6)) if m.group(6) else 0
        return (year, month, day, hour, minute, second)
    m2 = re.search(r"(\d{1,2})\s+([^\s]+)\s+(\d{2,4})", str(date_str))
    if m2:
        day = int(m2.group(1))
        raw_m = re.sub(r"[\.\s]", "", m2.group(2))
        month = MONTH_MAP.get(raw_m, 0)
        year = int(m2.group(3))
        if year < 100:
            year += 2000 - 43
        elif year > 2500:
            year -= 543
        return (year, month, day, 12, 0, 0)
    return (0, 0, 0, 0, 0, 0)


def load_ocr_buy_orders():
    ocr_path = Path("data/.ocr_extracted.json")
    if not ocr_path.exists():
        return []
    with open(ocr_path, "r", encoding="utf-8") as f:
        ocr_data = json.load(f)

    buy_orders = []

    for item in ocr_data:
        fn = item.get("filename", "")
        lines = item.get("lines", [])
        text = "\n".join(lines)
        full_str = " ".join(lines)

        if "รายละเอียดคำสั่ง" in full_str and re.search(r"ซื้อ\s+[A-Z0-9]+", full_str):
            ticker_m = re.search(r"ซื้อ\s+([A-Z0-9]+)", full_str)
            ticker = ticker_m.group(1) if ticker_m else "UNKNOWN"
            if ticker == "SKHYV":
                ticker = "SKHY"

            # Shares
            shares = 0.0
            sh_m = re.search(r"จำนวนหุ้น\s*\n*([\d\.]+)", text)
            if not sh_m:
                sh_m = re.search(r"([\d\.]+)\s*\n*จำนวนหุ้น", text)
            if not sh_m:
                sh_m = re.search(r"([\d\.]+)\s*หุ้น", text)
            if sh_m:
                shares = parse_num(sh_m.group(1))

            # Exec price
            price_usd = 0.0
            p_m = re.search(r"[ร]?าคาที่ได้จริง[\s\S]*?([\d\.\,]+)\s*USD", text)
            if not p_m:
                p_m = re.search(r"ราคาที่คุณตั้ง\s*[\.\s]*\n*([\d\.\,]+)\s*USD", text)
            if p_m:
                price_usd = parse_num(p_m.group(1))

            # Amounts USD
            amt_usd = 0.0
            u_m = re.search(r"จำนวนเงิน\s*\(USD\)\s*\n*([\d\.\,]+)\s*USD", text)
            if not u_m:
                u_m = re.search(r"มูลค่าหุ้น\s*\n*([\d\.\,]+)\s*USD", text)
            if not u_m:
                u_m = re.search(r"ยอดที่ต้องชำระ\s*\n*([\d\.\,]+)\s*USD", text)
            if not u_m:
                u_m = re.search(r"([\d\.\,]+)\s*USD\s*\n*ใช้ราคาตลาด", text)
            if not u_m:
                u_m = re.search(r"([\d\.\,]+)\s*USD\s*\n*ราคาที่คุณตั้ง", text)
            if u_m:
                amt_usd = parse_num(u_m.group(1))
            elif shares > 0 and price_usd > 0:
                amt_usd = round(shares * price_usd, 2)

            # Amounts THB
            amt_thb = 0.0
            thb_m = re.search(r"([\d\.\,]+)\s*THB\s*\n*ใช้ราคาตลาด", text)
            if not thb_m:
                thb_m = re.search(r"([\d\.\,]+)\s*THB\s*\n*ราคาที่คุณตั้ง", text)
            if not thb_m:
                thb_m = re.search(r"มูลค่าหุ้น\s*\n*([\d\.\,]+)\s*THB", text)
            if not thb_m:
                thb_m = re.search(r"ยอดที่ต้องชำระ\s*\n*([\d\.\,]+)\s*THB", text)
            if thb_m:
                amt_thb = parse_num(thb_m.group(1))

            # FX Rate
            fx_rate = 0.0
            fx_m = re.search(r"1\s*USD\s*=\s*([\d\.\,]+)\s*THB", text)
            if fx_m:
                fx_rate = parse_num(fx_m.group(1))

            # Date extraction: prioritize actual date format (DD Mon YY - HH:MM)
            date_str = ""
            d_succ = re.search(r"วันที่คำสั่งสำเร็จ[\s\S]*?(\d{1,2}\s+[^\s\n]+\s+\d{2,4}\s*-\s*\d{1,2}:\d{1,2}(?::\d{1,2})?\s*น\.?)", text)
            if d_succ:
                date_str = d_succ.group(1).strip()
            else:
                d_sub = re.search(r"วันที่ส่งคำสั่ง[\s\S]*?(\d{1,2}\s+[^\s\n]+\s+\d{2,4}\s*-\s*\d{1,2}:\d{1,2}(?::\d{1,2})?\s*น\.?)", text)
                if d_sub:
                    date_str = d_sub.group(1).strip()
                else:
                    d_any = re.search(r"(\d{1,2}\s+[^\s\n]+\s+\d{2,4}\s*-\s*\d{1,2}:\d{1,2}(?::\d{1,2})?\s*น\.?)", text)
                    date_str = d_any.group(1).strip() if d_any else ""

            order_type = "Limit" if "ตั้งราคาเอง" in text or "Limit" in text else "Market"
            account = "Dime! Save (THB)" if (amt_thb > 0 or "Dime! Save" in text) else "Dime! USD"

            buy_orders.append({
                "fn": fn,
                "ticker": ticker,
                "shares": shares,
                "price_usd": price_usd,
                "amt_usd": amt_usd,
                "amt_thb": amt_thb,
                "fx_rate": fx_rate,
                "date": date_str,
                "order_type": order_type,
                "account": account
            })

    sort_buy_orders(buy_orders)
    return buy_orders


def sort_buy_orders(buy_orders):
    buy_orders.sort(
        key=lambda x: (parse_thai_date(x["date"]), int(re.sub(r"\D", "", x["fn"])) if re.sub(r"\D", "", x["fn"]) else 0),
        reverse=True
    )


# Sell-slip details for hand-entered trades that predate sell_date/order_type in trades.json.
# Keyed by trade id, not ticker: a ticker can be sold again later and must not inherit an old slip.
OCR_SELL_SLIPS = {
    "TRD-20260617-SPCX": {"fn": "IMG_5562.webp", "date": "17 มิ.ย. 69 - 20:37 น.", "order_type": "Market"},
    "TRD-20260625-QQQI": {"fn": "IMG_5561.webp", "date": "25 มิ.ย. 69 - 22:37 น.", "order_type": "Market"},
    "TRD-20260710-SKHY": {"fn": "IMG_5560.webp", "date": "10 ก.ค. 69 - 22:52 น.", "order_type": "Limit"},
    "TRD-20260728-NOW": {"fn": "IMG_5567.webp", "date": "28 ก.ค. 69 - 21:24 น.", "order_type": "Market"},
    "TRD-20260728-MNST": {"fn": "IMG_5568.webp", "date": "28 ก.ค. 69 - 21:28 น.", "order_type": "Market"},
    "TRD-20260728-PLTR": {"fn": "IMG_5570.webp", "date": "28 ก.ค. 69", "order_type": "Market"},
    "TRD-20261006-VST": {"fn": "IMG_5581.webp", "date": "6 ต.ค. 69 - 23:12 น.", "order_type": "Market"},
    "TRD-20261104-VRT": {"fn": "IMG_5873.webp", "date": "4 พ.ย. 69 - 21:31 น.", "order_type": "Market"},
    "TRD-20261106-VOO": {"fn": "IMG_5876.webp", "date": "6 พ.ย. 69 - 00:42 น.", "order_type": "Market"},
    "TRD-20261106-ABNB": {"fn": "IMG_5877.webp", "date": "6 พ.ย. 69 - 21:34 น.", "order_type": "Market"},
}


def legacy_sell_slip(trade):
    return OCR_SELL_SLIPS.get(trade.get("id", ""), {})


def build_all_orders(buy_orders, closed_trades):
    all_orders = []
    for b in buy_orders:
        item = dict(b)
        item["action"] = "BUY"
        all_orders.append(item)

    for t in closed_trades:
        tk = t.get("ticker", "")
        if t.get("sell_slips") and isinstance(t["sell_slips"], list):
            for sl in t["sell_slips"]:
                all_orders.append({
                    "action": "SELL",
                    "ticker": tk,
                    "shares": sl.get("shares", 0.0),
                    "price_usd": sl.get("price_usd", 0.0),
                    "amt_usd": sl.get("net_usd", 0.0),
                    "amt_thb": 0.0,
                    "fx_rate": 0.0,
                    "date": sl.get("date", t.get("date", "")),
                    "order_type": sl.get("order_type", "Market"),
                    "account": "Dime! USD",
                    "fn": sl.get("file", "")
                })
        else:
            info = legacy_sell_slip(t)
            fn = t.get("sell_slip") or info.get("fn", "")
            dt = t.get("sell_date") or info.get("date") or t.get("date", "")
            ot = t.get("order_type") or info.get("order_type") or "Market"
            all_orders.append({
                "action": "SELL",
                "ticker": tk,
                "shares": t.get("shares", 0.0),
                "price_usd": t.get("sell_price_usd", 0.0),
                "amt_usd": t.get("net_revenue_usd", 0.0),
                "amt_thb": 0.0,
                "fx_rate": 0.0,
                "date": dt,
                "order_type": ot,
                "account": "Dime! USD",
                "fn": fn
            })

    all_orders.sort(
        key=lambda x: (
            parse_thai_date(x.get("date", "")),
            int(re.sub(r"\D", "", str(x.get("fn", "")))) if re.sub(r"\D", "", str(x.get("fn", ""))) else 0
        ),
        reverse=True
    )
    return all_orders


def load_statement_cash_flow(manual_movements):
    stmt_path = Path("data/.statement_text.txt")
    if not stmt_path.exists() or stmt_path.stat().st_size == 0:
        return list(manual_movements)

    text = stmt_path.read_text(encoding="utf-8")

    # 1. Parse PromptPay deposits from statement
    pp_dates = re.findall(r"(\d{2}/\d{2}/\d{4})\s+รับเงินโอนจากต่าง\s*\n*ธนาคาร", text)
    pp_amts = re.findall(r"([\d\.\,]+)\s+([\d\.\,]+)\s+PROMPTPAY", text)

    records = []
    for d, (amt, bal) in zip(pp_dates, pp_amts):
        records.append({
            "date_str": d,
            "type": "ฝากเงิน (โอนเข้า Dime! Save)",
            "amount_thb": float(amt.replace(",", "")),
            "balance_thb": float(bal.replace(",", "")),
            "channel": "PROMPTPAY",
            "ref": "KKP Statement (ทางการ)"
        })

    # 2. Parse debits/credits from statement
    debits = re.findall(r"(\d{2}/\d{2}/\d{4})\s+([^\d\n]+?)\s+([\d\.\,]+)\s+([\d\.\,]+)\s+([A-Z0-9]+)", text)
    for d, desc, amt_str, bal_str, ch in debits:
        amt = float(amt_str.replace(",", ""))
        bal = float(bal_str.replace(",", ""))
        desc = desc.strip()
        if "โอนเงินไปต่างธนาคาร" in desc:
            t_type = "โอนเงินออกไปต่างธนาคาร"
            amt = -amt
        elif "ดอกเบี้ย" in desc:
            t_type = "ดอกเบี้ยรับบัญชีเงินฝาก"
        else:
            t_type = "ชำระค่าซื้อหุ้น / ตัดเงินลงทุน"
            amt = -amt
        records.append({
            "date_str": d,
            "type": t_type,
            "amount_thb": amt,
            "balance_thb": bal,
            "channel": ch,
            "ref": "KKP Statement (ทางการ)"
        })

    all_records = list(manual_movements) + records
    all_records.sort(key=lambda x: _cash_dt_key(x["date_str"]), reverse=True)
    return all_records


def _cash_dt_key(d_str):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", d_str or "")
    if m:
        tm = re.search(r"(\d{2}):(\d{2})", d_str)
        hr = int(tm.group(1)) if tm else 12
        mn = int(tm.group(2)) if tm else 0
        return (int(m.group(3)), int(m.group(2)), int(m.group(1)), hr, mn)
    return (0, 0, 0, 0, 0)


def summarize_cash_movements(movements):
    """Counts and dates for the cash-flow captions, so they follow the ledger instead of hard-coded text."""
    deposits = [m for m in movements
                if m.get("channel") == "PROMPTPAY" and float(m.get("amount_thb", 0) or 0) > 0]
    from_statement = sum(1 for m in deposits if "Statement" in str(m.get("ref", "")))
    withdrawals = [m for m in movements if "โอนเงินออก" in str(m.get("type", ""))]
    latest = max(movements, key=lambda m: _cash_dt_key(m.get("date_str", "")), default=None)
    return {
        "deposit_count": len(deposits),
        "deposit_from_statement": from_statement,
        "deposit_from_slips": len(deposits) - from_statement,
        "withdrawal_count": len(withdrawals),
        "withdrawal_dates": sorted({m.get("date_str", "")[:10] for m in withdrawals},
                                   key=_cash_dt_key),
        "latest": latest,
    }


def cash_flow_captions(movements):
    s = summarize_cash_movements(movements)
    deposits = f"({s['deposit_count']} รายการ จาก Statement {s['deposit_from_statement']} ครั้ง และสลิป {s['deposit_from_slips']} ครั้ง)"
    if s["withdrawal_dates"]:
        withdrawals = f"({s['withdrawal_count']} ครั้ง เมื่อวันที่ {', '.join(s['withdrawal_dates'])})"
    else:
        withdrawals = "(ยังไม่มีรายการโอนออก)"
    latest = s["latest"]
    if latest:
        save_note = (f"(รายการล่าสุด {latest.get('type', '-')} "
                     f"{money(float(latest.get('amount_thb', 0) or 0), 'THB')} เมื่อ {latest.get('date_str', '-')})")
    else:
        save_note = "(ยังไม่มีรายการเคลื่อนไหว)"
    kpi = f"PromptPay {s['deposit_count']} ครั้ง และถอนออก {s['withdrawal_count']} ครั้ง"
    return {"deposits": deposits, "withdrawals": withdrawals, "save_note": save_note, "kpi": kpi}


def _slip_onclick(*args):
    return escape(f"openSlipModal({', '.join(json.dumps(str(a), ensure_ascii=False) for a in args)})", quote=True)


def dividend_net_usd(d):
    """Cash received for one dividend: gross amount_usd minus withholding tax."""
    return d.get("amount_usd", 0.0) - d.get("withholding_tax_usd", 0.0)


def dividend_thb(d, fx_rate):
    """THB value of the net cash from one dividend at the FX recorded with it, else at the current rate."""
    return dividend_net_usd(d) * (d.get("fx_rate") or fx_rate)


def generate_master_dashboard_data(ledger_path=None):
    ledger = load_ledger(ledger_path)

    # 1. Active Portfolio Live Market Data
    portfolio_data = load_portfolio()
    live_summary = analyze_portfolio(portfolio_data)
    fx_rate, fx_source = resolve_usdthb_with_source(live_summary.get("fx_rate_usd_thb"))

    # 2. Closed Trades Data
    trades_data = load_trades()
    trades_summary = calculate_trades_summary(trades_data)

    # 3. Capital and cash balances from data/ledger.json (seeded from KKP_STATEMENT_20261007.pdf & slips)
    net_injected_capital_thb = ledger["net_injected_capital_thb"]
    gross_promptpay_deposits_thb = ledger["gross_deposits_thb"]
    transfer_out_thb = ledger["transfer_out_thb"]
    dime_save_cash_thb = ledger["cash"]["dime_save_thb"]
    dime_save_interest_thb = ledger["dime_save_interest_thb"]

    # 4. Dime! USD Cash Balance
    dime_usd_cash = ledger["cash"]["dime_usd"]
    dime_usd_cash_thb = round(dime_usd_cash * fx_rate, 2)

    # 5. Total Combined Net Worth (NAV)
    stock_market_val_usd = live_summary["total_market_val_usd"]
    stock_market_val_thb = live_summary["total_market_val_thb"]
    stock_cost_usd = live_summary["total_cost_usd"]
    stock_cost_thb = live_summary["total_cost_thb"]
    stock_unrealized_pl_usd = live_summary["total_pl_usd"]
    stock_unrealized_pl_thb = live_summary["total_pl_thb"]
    stock_unrealized_pl_pct = live_summary["total_pl_pct"]

    total_cash_thb = round(dime_save_cash_thb + dime_usd_cash_thb, 2)
    total_net_worth_thb = round(stock_market_val_thb + total_cash_thb, 2)
    total_net_worth_usd = round(total_net_worth_thb / fx_rate, 2)

    all_time_profit_thb = round(total_net_worth_thb - net_injected_capital_thb, 2)
    all_time_roi_pct = round((all_time_profit_thb / net_injected_capital_thb * 100.0), 2) if net_injected_capital_thb else 0.0

    # 6. Realized & Dividend Streams
    total_realized_pl_usd = trades_summary["total_realized_pl_usd"]
    total_realized_pl_thb = trades_summary["total_realized_pl_thb"]
    dividends_list = ledger["dividends"]
    # amount_usd is gross; the cash actually received is gross minus withholding tax.
    total_dividends_gross_usd = round(sum(d["amount_usd"] for d in dividends_list), 2)
    total_dividends_tax_usd = round(sum(d.get("withholding_tax_usd", 0.0) for d in dividends_list), 2)
    total_dividends_usd = round(sum(dividend_net_usd(d) for d in dividends_list), 2)
    total_dividends_thb = round(sum(dividend_thb(d, fx_rate) for d in dividends_list), 2)
    total_realized_and_div_thb = round(total_realized_pl_thb + total_dividends_thb + dime_save_interest_thb, 2)

    # 7. Detailed Buy Orders (55 orders from OCR) & Cash Flow (54 transactions from KKP Statement)
    buy_orders = load_ocr_buy_orders() + ledger["buy_orders"]
    sort_buy_orders(buy_orders)
    cash_movements = load_statement_cash_flow(ledger["cash_movements"])

    result_data = {
        "portfolio_name": live_summary.get("portfolio_name", "ไม่รวยก็ซวยอ่ะค้าบ"),
        "broker": "Dime! (KKP Securities)",
        "account_no": "2081682995",
        "fx_rate": fx_rate,
        "fx_source": fx_source,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "net_injected_capital_thb": net_injected_capital_thb,
        "gross_deposits_thb": gross_promptpay_deposits_thb,
        "transfer_out_thb": transfer_out_thb,
        "dime_save_cash_thb": dime_save_cash_thb,
        "dime_usd_cash": dime_usd_cash,
        "dime_usd_cash_thb": dime_usd_cash_thb,
        "total_cash_thb": total_cash_thb,
        "stock_market_val_usd": stock_market_val_usd,
        "stock_market_val_thb": stock_market_val_thb,
        "stock_cost_usd": stock_cost_usd,
        "stock_cost_thb": stock_cost_thb,
        "stock_unrealized_pl_usd": stock_unrealized_pl_usd,
        "stock_unrealized_pl_thb": stock_unrealized_pl_thb,
        "stock_unrealized_pl_pct": stock_unrealized_pl_pct,
        "total_net_worth_thb": total_net_worth_thb,
        "total_net_worth_usd": total_net_worth_usd,
        "all_time_profit_thb": all_time_profit_thb,
        "all_time_roi_pct": all_time_roi_pct,
        "trades_summary": trades_summary,
        "closed_trades": trades_data.get("trades", []),
        "dividends_list": dividends_list,
        "total_dividends_usd": total_dividends_usd,
        "total_dividends_gross_usd": total_dividends_gross_usd,
        "total_dividends_tax_usd": total_dividends_tax_usd,
        "total_dividends_thb": total_dividends_thb,
        "total_realized_and_div_thb": total_realized_and_div_thb,
        "positions": live_summary.get("positions", []),
        "buy_orders": buy_orders,
        "all_orders": build_all_orders(buy_orders, trades_data.get("trades", [])),
        "cash_movements": cash_movements,
        "card_spending": ledger.get("card_spending", []),
    }

    try:
        wealth_res = calculate_daily_wealth_timeline(result_data)
        result_data["wealth_timeline"] = wealth_res.get("timeline", [])
        result_data["wealth_summary"] = wealth_res.get("summary", {})
    except Exception as exc:
        print(f"⚠️ Error computing wealth timeline: {exc}", file=sys.stderr)
        result_data["wealth_timeline"] = []
        result_data["wealth_summary"] = {}

    return result_data


def render_asset_allocation_bar(data):
    nav_thb = data.get("total_net_worth_thb") or 1.0
    stocks_thb = data.get("stock_market_val_thb") or 0.0
    dime_save_thb = data.get("dime_save_cash_thb") or 0.0
    dime_usd_thb = data.get("dime_usd_cash_thb") or 0.0
    dime_usd = data.get("dime_usd_cash") or 0.0

    pct_stocks = max(0.0, min(100.0, (stocks_thb / nav_thb) * 100)) if nav_thb > 0 else 0.0
    pct_dime_usd = max(0.0, min(100.0, (dime_usd_thb / nav_thb) * 100)) if nav_thb > 0 else 0.0
    pct_dime_save = max(0.0, min(100.0, (dime_save_thb / nav_thb) * 100)) if nav_thb > 0 else 0.0

    return f"""
    <div class="card" style="margin-bottom: 24px; padding: 18px 22px; background: rgba(13, 21, 39, 0.7); border: 1px solid rgba(255, 255, 255, 0.08);">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 8px;">
            <div style="display: flex; align-items: center; gap: 8px;">
                <span style="font-size: 1.15rem;">📊</span>
                <strong style="color: #f8fafc; font-size: 0.98rem; font-weight: 700;">สัดส่วนการจัดสรรสินทรัพย์รวม (Asset Allocation)</strong>
            </div>
            <div style="color: #94a3b8; font-size: 0.85rem;">
                NAV สุทธิ: <strong id="alloc-nav-val" style="color: #60a5fa; font-family: 'Inter', sans-serif;">{money(nav_thb, 'THB')}</strong>
            </div>
        </div>
        <div style="display: flex; width: 100%; height: 14px; border-radius: 999px; overflow: hidden; background: rgba(255, 255, 255, 0.05); margin-bottom: 14px; box-shadow: inset 0 2px 4px rgba(0,0,0,0.4);">
            <div id="alloc-bar-stocks" style="width: {pct_stocks:.1f}%; background: linear-gradient(90deg, #10b981, #059669); transition: width 0.6s ease;" title="หุ้นสหรัฐฯ: {pct_stocks:.1f}%"></div>
            <div id="alloc-bar-dime-usd" style="width: {pct_dime_usd:.1f}%; background: linear-gradient(90deg, #3b82f6, #2563eb); transition: width 0.6s ease;" title="เงินสด Dime! USD: {pct_dime_usd:.1f}%"></div>
            <div id="alloc-bar-dime-save" style="width: {pct_dime_save:.1f}%; background: linear-gradient(90deg, #8b5cf6, #7c3aed); transition: width 0.6s ease;" title="เงินฝาก Dime! Save: {pct_dime_save:.1f}%"></div>
        </div>
        <div style="display: flex; gap: 16px 24px; flex-wrap: wrap; font-size: 0.82rem; color: #94a3b8;">
            <div style="display: inline-flex; align-items: center; gap: 8px;">
                <span style="width: 10px; height: 10px; border-radius: 50%; background: #10b981; display: inline-block;"></span>
                <span>หุ้นสหรัฐฯ (Active Stocks): <strong id="alloc-lbl-stocks" style="color: #f8fafc;">{pct_stocks:.1f}%</strong> ({money(stocks_thb, 'THB')})</span>
            </div>
            <div style="display: inline-flex; align-items: center; gap: 8px;">
                <span style="width: 10px; height: 10px; border-radius: 50%; background: #3b82f6; display: inline-block;"></span>
                <span>เงินสด Dime! USD: <strong id="alloc-lbl-dime-usd" style="color: #f8fafc;">{pct_dime_usd:.1f}%</strong> ({money(dime_usd_thb, 'THB')} / {money(dime_usd)})</span>
            </div>
            <div style="display: inline-flex; align-items: center; gap: 8px;">
                <span style="width: 10px; height: 10px; border-radius: 50%; background: #8b5cf6; display: inline-block;"></span>
                <span>เงินฝาก Dime! Save: <strong id="alloc-lbl-dime-save" style="color: #f8fafc;">{pct_dime_save:.1f}%</strong> ({money(dime_save_thb, 'THB')})</span>
            </div>
        </div>
    </div>
    """


def render_wealth_chart_section(data):
    timeline = data.get("wealth_timeline", [])
    summary = data.get("wealth_summary", {})
    timeline_json = json.dumps(timeline, ensure_ascii=False)

    start_date = summary.get("start_date", "2026-02-02")
    end_date = summary.get("end_date", "")
    ath_nav_thb = summary.get("ath_nav_thb", 0.0)
    current_nav_thb = summary.get("current_nav_thb", data.get("total_net_worth_thb", 0.0))
    current_capital_thb = summary.get("current_capital_thb", data.get("net_injected_capital_thb", 0.0))
    current_profit_thb = summary.get("current_profit_thb", data.get("all_time_profit_thb", 0.0))
    current_roi_pct = summary.get("current_roi_pct", data.get("all_time_roi_pct", 0.0))
    total_days = summary.get("total_days", len(timeline))

    p_color = "#10b981" if current_profit_thb >= 0 else "#f43f5e"

    return f"""
    <!-- SECTION: TOTAL WEALTH & NAV TIMELINE CHART -->
    <div class="wealth-chart-card">
        <div class="wealth-chart-header">
            <div>
                <div class="wealth-chart-title">
                    <span>📈</span> กราฟการเติบโตของสินทรัพย์รวมสุทธิ (Total Wealth & NAV Growth)
                    <span class="badge badge-info" style="font-size: 0.78rem; font-weight: 600;">เริ่มตั้งแต่เติมเงินวันแรก 2 ก.พ. 2569</span>
                </div>
                <div class="wealth-chart-sub">
                    ติดตามมูลค่าพอร์ตรวมสุทธิ (หุ้น + เงินสด) เทียบกับเงินต้นเติมสุทธิตามจริง ({total_days} วัน)
                </div>
            </div>
            <div class="wealth-controls-bar">
                <!-- Currency Toggle -->
                <div class="chart-ctrl-group" title="สลับหน่วยสกุลเงิน">
                    <button id="btn-ccy-thb" class="ctrl-btn active" onclick="switchWealthCcy('THB')">฿ THB</button>
                    <button id="btn-ccy-usd" class="ctrl-btn" onclick="switchWealthCcy('USD')">$ USD</button>
                </div>
                <!-- Timeframe Filters -->
                <div class="chart-ctrl-group" title="เลือกช่วงเวลา">
                    <button id="btn-tf-1m" class="ctrl-btn" onclick="setWealthTf('1M')">1M</button>
                    <button id="btn-tf-3m" class="ctrl-btn" onclick="setWealthTf('3M')">3M</button>
                    <button id="btn-tf-6m" class="ctrl-btn" onclick="setWealthTf('6M')">6M</button>
                    <button id="btn-tf-all" class="ctrl-btn active" onclick="setWealthTf('ALL')">ALL</button>
                </div>
            </div>
        </div>

        <!-- Dynamic HUD / Crosshair Stats Strip -->
        <div class="wealth-hud">
            <div class="wealth-hud-item">
                <span class="wealth-hud-label">วันที่อ้างอิง</span>
                <span id="whud-date" class="wealth-hud-val" style="font-size: 1.02rem;">{end_date} <span style="color:#00e5ff; font-weight:600;">(ล่าสุด)</span></span>
                <span class="wealth-hud-sub" style="color: var(--text-muted);">เริ่ม: {start_date}</span>
            </div>
            <div class="wealth-hud-item">
                <span class="wealth-hud-label">สินทรัพย์รวมสุทธิ (NAV)</span>
                <span id="whud-nav" class="wealth-hud-val" style="color: #00e5ff;">{money(current_nav_thb, 'THB')}</span>
                <span class="wealth-hud-sub" style="color: #38bdf8;">ATH: {money(ath_nav_thb, 'THB')}</span>
            </div>
            <div class="wealth-hud-item">
                <span class="wealth-hud-label">เงินต้นเติมสะสมสุทธิ</span>
                <span id="whud-capital" class="wealth-hud-val" style="color: #fbbf24;">{money(current_capital_thb, 'THB')}</span>
                <span class="wealth-hud-sub" style="color: var(--text-muted);">KKP Statement & Slips</span>
            </div>
            <div class="wealth-hud-item">
                <span class="wealth-hud-label">กำไรสุทธิรวม (All-Time Profit)</span>
                <span id="whud-profit" class="wealth-hud-val" style="color: {p_color};">{money(current_profit_thb, 'THB', signed=True)} ({pct(current_roi_pct, 2)})</span>
                <span class="wealth-hud-sub" style="color: {p_color};">ผลตอบแทนสุทธิตลอดกาล</span>
            </div>
            <div class="wealth-hud-item">
                <span class="wealth-hud-label">มูลค่าหุ้นในพอร์ต</span>
                <span id="whud-stock" class="wealth-hud-val">{money(data.get('stock_market_val_thb', 0.0), 'THB')}</span>
                <span class="wealth-hud-sub">เงินสด: <strong id="whud-cash" style="color: #10b981;">{money(data.get('total_cash_thb', 0.0), 'THB')}</strong></span>
            </div>
        </div>

        <!-- Main Chart Canvas Container -->
        <div id="wealth-chart-container" style="width: 100%; height: 320px; position: relative;"></div>

        <!-- Sub-Pane: Cumulative Net Profit & ROI Curve -->
        <div class="wealth-subchart-header">
            <div class="subchart-title-box">
                <span>💰</span> <span id="subchart-title-text">กราฟกำไรสุทธิสะสมตลอดกาล (Cumulative All-Time Net Profit)</span>
                <span id="sub-profit-badge" style="font-size: 0.80rem; font-weight: 700; padding: 2px 10px; border-radius: 9999px; background: rgba(16, 185, 129, 0.15); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.3);">
                    {money(current_profit_thb, 'THB', signed=True)} ({pct(current_roi_pct, 2)})
                </span>
            </div>
            <div class="subchart-ctrls-box">
                <span id="sub-mode-hint" style="font-size: 0.78rem; color: var(--text-muted);">เส้นฐาน 0 บาท (เขียว = กำไรสะสม / แดง = ขาดทุนสะสม)</span>
                <div class="chart-ctrl-group" style="margin: 0;" title="สลับมุมมองกำไรเป็นจำนวนเงินหรืออัตราส่วนต่อเงินทุน">
                    <button id="btn-sub-val" class="ctrl-btn active" onclick="switchSubChartMode('VAL')">จำนวนเงิน (฿)</button>
                    <button id="btn-sub-pct" class="ctrl-btn" onclick="switchSubChartMode('PCT')">อัตราส่วน (%)</button>
                </div>
            </div>
        </div>
        <div id="wealth-subchart-container" style="width: 100%; height: 135px; position: relative;"></div>

        <!-- Legend and Footnote -->
        <div class="wealth-legend-bar">
            <div style="display: flex; gap: 20px; flex-wrap: wrap; align-items: center;">
                <span class="legend-item">
                    <span class="legend-dot" style="background: #00e5ff; box-shadow: 0 0 10px rgba(0, 229, 255, 0.8);"></span>
                    <strong style="color: #00e5ff;">มูลค่าสินทรัพย์รวม (Total NAV: หุ้น + เงินสด)</strong>
                </span>
                <span class="legend-item">
                    <span class="legend-dot" style="background: #fbbf24; box-shadow: 0 0 10px rgba(251, 191, 36, 0.8);"></span>
                    <strong style="color: #fbbf24;">เงินต้นเติมสะสมสุทธิ (Net Capital)</strong>
                </span>
                <span class="legend-item">
                    <span class="legend-dot" style="background: #10b981; box-shadow: 0 0 10px rgba(16, 185, 129, 0.8);"></span>
                    <strong style="color: #10b981;">Diff กำไรเหนือทุน (NAV &gt; ทุน)</strong>
                </span>
                <span class="legend-item">
                    <span class="legend-dot" style="background: #f43f5e; box-shadow: 0 0 10px rgba(244, 63, 94, 0.8);"></span>
                    <strong style="color: #f43f5e;">Diff ต่ำกว่าทุน (NAV &lt; ทุน)</strong>
                </span>
                <span class="legend-item">
                    <span class="legend-dot" style="background: #34d399; box-shadow: 0 0 10px rgba(52, 211, 153, 0.8);"></span>
                    <strong id="legend-profit-text" style="color: #34d399;">เส้นกำไรสุทธิสะสม (Net Profit Baseline)</strong>
                </span>
            </div>
            <div style="font-size: 0.78rem; color: var(--text-muted);">
                💡 ชี้เมาส์บนกราฟเพื่อดูมูลค่า กำไร และสัดส่วนสินทรัพย์ในแต่ละวัน | หน้าต่างบนและล่างจะเลื่อนและซูมพร้อมกันอัตโนมัติ
            </div>
        </div>
    </div>

    <!-- Chart Script -->
    <script>
    (function() {{
        const rawData = {timeline_json};
        let currentCcy = 'THB';
        let currentTf = 'ALL';
        let currentSubMode = 'VAL';
        let chartInstance = null;
        let subChartInstance = null;
        let navSeries = null;
        let capSeries = null;
        let profitSeries = null;
        let zeroPriceLine = null;
        let diffCanvas = null;
        let animFrameId = null;
        let isSyncingRange = false;

        if (!rawData || !rawData.length) {{
            const c = document.getElementById('wealth-chart-container');
            if (c) c.innerHTML = '<div style="display:flex;align-items:center;justify-content:center;height:100%;color:#94a3b8;">ยังไม่มีข้อมูลเส้นเวลาสินทรัพย์</div>';
            return;
        }}

        const latestPoint = rawData[rawData.length - 1];

        function updateHud(pt) {{
            if (!pt) pt = latestPoint;
            const isThb = (currentCcy === 'THB');
            const ccySym = isThb ? '฿' : '$';
            const navVal = isThb ? pt.nav_thb : pt.nav_usd;
            const capVal = isThb ? pt.capital_thb : pt.capital_usd;
            const profitVal = isThb ? pt.profit_thb : pt.profit_usd;
            const stockVal = isThb ? pt.stock_thb : pt.stock_usd;
            const cashVal = isThb ? pt.cash_thb : pt.cash_usd;
            const roiVal = pt.roi_pct;

            const dateEl = document.getElementById('whud-date');
            const navEl = document.getElementById('whud-nav');
            const capEl = document.getElementById('whud-capital');
            const profitEl = document.getElementById('whud-profit');
            const stockEl = document.getElementById('whud-stock');
            const cashEl = document.getElementById('whud-cash');
            const subBadgeEl = document.getElementById('sub-profit-badge');

            if (dateEl) {{
                const isLatest = (pt.time === latestPoint.time);
                dateEl.innerHTML = pt.time + (isLatest ? ' <span style="color:#60a5fa; font-weight:600;">(ล่าสุด)</span>' : '');
            }}
            if (navEl) navEl.textContent = fmtMoney(navVal, ccySym);
            if (capEl) capEl.textContent = fmtMoney(capVal, ccySym);
            if (profitEl) {{
                const pColor = profitVal >= 0 ? '#10b981' : '#f43f5e';
                profitEl.style.color = pColor;
                profitEl.textContent = fmtMoney(profitVal, ccySym, true) + ' (' + fmtPct(roiVal, 2) + ')';
            }}
            if (subBadgeEl) {{
                const pColor = profitVal >= 0 ? '#10b981' : '#f43f5e';
                const pBg = profitVal >= 0 ? 'rgba(16, 185, 129, 0.15)' : 'rgba(244, 63, 94, 0.15)';
                const pBorder = profitVal >= 0 ? 'rgba(16, 185, 129, 0.3)' : 'rgba(244, 63, 94, 0.3)';
                subBadgeEl.style.color = pColor;
                subBadgeEl.style.background = pBg;
                subBadgeEl.style.borderColor = pBorder;
                if (currentSubMode === 'PCT') {{
                    subBadgeEl.textContent = fmtPct(roiVal, 2) + ' (' + fmtMoney(profitVal, ccySym, true) + ')';
                }} else {{
                    subBadgeEl.textContent = fmtMoney(profitVal, ccySym, true) + ' (' + fmtPct(roiVal, 2) + ')';
                }}
            }}
            if (stockEl) stockEl.textContent = fmtMoney(stockVal, ccySym);
            if (cashEl) cashEl.textContent = fmtMoney(cashVal, ccySym);
        }}

        function syncDiffCanvasSize() {{
            const container = document.getElementById('wealth-chart-container');
            if (!container) return;
            if (!diffCanvas) diffCanvas = document.getElementById('wealth-diff-canvas');
            if (!diffCanvas) return;
            const mainCanvas = container.querySelector('.tv-lightweight-charts canvas') || container.querySelector('canvas:not(#wealth-diff-canvas)');
            const w = mainCanvas ? mainCanvas.clientWidth : (container.clientWidth || 900);
            const h = mainCanvas ? mainCanvas.clientHeight : 320;
            const dpr = window.devicePixelRatio || 1;
            const targetW = Math.round(w * dpr);
            const targetH = Math.round(h * dpr);
            if (diffCanvas.width !== targetW || diffCanvas.height !== targetH) {{
                diffCanvas.width = targetW;
                diffCanvas.height = targetH;
                diffCanvas.style.width = w + 'px';
                diffCanvas.style.height = h + 'px';
            }}
        }}

        function drawDiffRibbon() {{
            const container = document.getElementById('wealth-chart-container');
            if (!container || !chartInstance || !navSeries || !capSeries) return;
            if (!diffCanvas) diffCanvas = document.getElementById('wealth-diff-canvas');
            if (!diffCanvas) return;
            syncDiffCanvasSize();
            const ctx = diffCanvas.getContext('2d');
            if (!ctx) return;
            const dpr = window.devicePixelRatio || 1;
            ctx.clearRect(0, 0, diffCanvas.width, diffCanvas.height);

            ctx.save();
            ctx.scale(dpr, dpr);

            const mainCanvas = container.querySelector('.tv-lightweight-charts canvas') || container.querySelector('canvas:not(#wealth-diff-canvas)');
            const clipW = mainCanvas ? mainCanvas.clientWidth : (container.clientWidth || 900);
            const clipH = mainCanvas ? mainCanvas.clientHeight : 380;
            ctx.beginPath();
            ctx.rect(0, 0, clipW, clipH);
            ctx.clip();

            const ts = chartInstance.timeScale();
            const isThb = (currentCcy === 'THB');
            const greenFill = 'rgba(16, 185, 129, 0.42)';
            const redFill = 'rgba(244, 63, 94, 0.42)';

            for (let i = 0; i < rawData.length - 1; i++) {{
                const p1 = rawData[i];
                const p2 = rawData[i + 1];

                const x1 = ts.timeToCoordinate(p1.time);
                const x2 = ts.timeToCoordinate(p2.time);
                if (x1 === null || x2 === null) continue;

                const vNav1 = isThb ? p1.nav_thb : p1.nav_usd;
                const vCap1 = isThb ? p1.capital_thb : p1.capital_usd;
                const vNav2 = isThb ? p2.nav_thb : p2.nav_usd;
                const vCap2 = isThb ? p2.capital_thb : p2.capital_usd;

                const yNav1 = navSeries.priceToCoordinate(vNav1);
                const yCap1 = capSeries.priceToCoordinate(vCap1);
                const yNav2 = navSeries.priceToCoordinate(vNav2);
                const yCap2 = capSeries.priceToCoordinate(vCap2);
                if (yNav1 === null || yCap1 === null || yNav2 === null || yCap2 === null) continue;

                const diff1 = vNav1 - vCap1;
                const diff2 = vNav2 - vCap2;

                if ((diff1 >= 0 && diff2 >= 0) || (diff1 <= 0 && diff2 <= 0)) {{
                    ctx.fillStyle = (diff1 >= 0 && diff2 >= 0) ? greenFill : redFill;
                    ctx.beginPath();
                    ctx.moveTo(x1, yNav1);
                    ctx.lineTo(x2, yNav2);
                    ctx.lineTo(x2, yCap2);
                    ctx.lineTo(x1, yCap1);
                    ctx.closePath();
                    ctx.fill();
                }} else {{
                    const t = Math.abs(diff1) / (Math.abs(diff1) + Math.abs(diff2));
                    const xm = x1 + t * (x2 - x1);
                    const ymNav = yNav1 + t * (yNav2 - yNav1);
                    const ymCap = yCap1 + t * (yCap2 - yCap1);
                    const ym = (ymNav + ymCap) / 2;

                    ctx.fillStyle = diff1 >= 0 ? greenFill : redFill;
                    ctx.beginPath();
                    ctx.moveTo(x1, yNav1);
                    ctx.lineTo(xm, ym);
                    ctx.lineTo(x1, yCap1);
                    ctx.closePath();
                    ctx.fill();

                    ctx.fillStyle = diff2 >= 0 ? greenFill : redFill;
                    ctx.beginPath();
                    ctx.moveTo(xm, ym);
                    ctx.lineTo(x2, yNav2);
                    ctx.lineTo(x2, yCap2);
                    ctx.closePath();
                    ctx.fill();
                }}
            }}
            ctx.restore();
        }}

        function scheduleDiffRibbonDraw() {{
            if (animFrameId) cancelAnimationFrame(animFrameId);
            animFrameId = requestAnimationFrame(drawDiffRibbon);
        }}

        function initChart() {{
            const container = document.getElementById('wealth-chart-container');
            const subContainer = document.getElementById('wealth-subchart-container');
            if (!container) return;

            if (typeof LightweightCharts === 'undefined') {{
                container.innerHTML = '<div style="display:flex;align-items:center;justify-content:center;height:100%;color:#94a3b8;background:rgba(255,255,255,0.02);border-radius:10px;">⚠️ กำลังโหลดไลบรารีกราฟ หรือเครือข่ายออฟไลน์</div>';
                return;
            }}

            container.innerHTML = '';
            if (subContainer) subContainer.innerHTML = '';

            const isMobile = (window.innerWidth || container.clientWidth || 900) <= 640;
            const mainHeight = isMobile ? 240 : 320;
            const subHeight = isMobile ? 110 : 135;
            container.style.height = mainHeight + 'px';
            if (subContainer) subContainer.style.height = subHeight + 'px';

            const commonOpts = {{
                layout: {{
                    background: {{ type: 'solid', color: 'transparent' }},
                    textColor: '#94a3b8',
                    fontFamily: "'Inter', 'Prompt', -apple-system, sans-serif",
                    fontSize: isMobile ? 11 : 12
                }},
                grid: {{
                    vertLines: {{ color: 'rgba(255, 255, 255, 0.04)' }},
                    horzLines: {{ color: 'rgba(255, 255, 255, 0.04)' }}
                }},
                rightPriceScale: {{
                    borderColor: 'rgba(255, 255, 255, 0.08)',
                    autoScale: true,
                    scaleMargins: {{
                        top: 0.1,
                        bottom: 0.1
                    }}
                }},
                handleScroll: {{
                    mouseWheel: true,
                    pressedMouseMove: true,
                    horzTouchDrag: true,
                    vertTouchDrag: false
                }},
                handleScale: {{
                    axisPressedMouseMove: true,
                    mouseWheel: true,
                    pinch: true
                }},
                crosshair: {{
                    mode: LightweightCharts.CrosshairMode.Normal,
                    vertLine: {{
                        color: 'rgba(96, 165, 250, 0.4)',
                        width: 1,
                        style: LightweightCharts.LineStyle.Dashed
                    }},
                    horzLine: {{
                        color: 'rgba(96, 165, 250, 0.4)',
                        width: 1,
                        style: LightweightCharts.LineStyle.Dashed
                    }}
                }}
            }};

            chartInstance = LightweightCharts.createChart(container, Object.assign({{}}, commonOpts, {{
                width: container.clientWidth || (isMobile ? 360 : 900),
                height: mainHeight,
                timeScale: {{
                    visible: false,
                    fixLeftEdge: true,
                    fixRightEdge: true
                }}
            }}));

            if (subContainer) {{
                subChartInstance = LightweightCharts.createChart(subContainer, Object.assign({{}}, commonOpts, {{
                    width: subContainer.clientWidth || (isMobile ? 360 : 900),
                    height: subHeight,
                    timeScale: {{
                        borderColor: 'rgba(255, 255, 255, 0.08)',
                        visible: true,
                        timeVisible: true,
                        secondsVisible: false,
                        fixLeftEdge: true,
                        fixRightEdge: true
                    }}
                }}));

                profitSeries = subChartInstance.addBaselineSeries({{
                    baseValue: {{ type: 'price', price: 0 }},
                    topLineColor: '#10b981',
                    topFillColor1: 'rgba(16, 185, 129, 0.35)',
                    topFillColor2: 'rgba(16, 185, 129, 0.04)',
                    bottomLineColor: '#f43f5e',
                    bottomFillColor1: 'rgba(244, 63, 94, 0.04)',
                    bottomFillColor2: 'rgba(244, 63, 94, 0.35)',
                    lineWidth: 2.5
                }});

                zeroPriceLine = profitSeries.createPriceLine({{
                    price: 0,
                    color: 'rgba(255, 255, 255, 0.45)',
                    lineWidth: 1.5,
                    lineStyle: LightweightCharts.LineStyle.Dashed,
                    axisLabelVisible: true,
                    title: '฿0.00'
                }});

                chartInstance.timeScale().subscribeVisibleLogicalRangeChange(range => {{
                    if (isSyncingRange || !range || !subChartInstance) return;
                    isSyncingRange = true;
                    subChartInstance.timeScale().setVisibleLogicalRange(range);
                    isSyncingRange = false;
                }});

                subChartInstance.timeScale().subscribeVisibleLogicalRangeChange(range => {{
                    if (isSyncingRange || !range || !chartInstance) return;
                    isSyncingRange = true;
                    chartInstance.timeScale().setVisibleLogicalRange(range);
                    isSyncingRange = false;
                }});

                subChartInstance.subscribeCrosshairMove(function(param) {{
                    if (!param || !param.time || !param.seriesData || !param.seriesData.get(profitSeries)) {{
                        updateHud(latestPoint);
                        return;
                    }}
                    const timeStr = typeof param.time === 'string' ? param.time : 
                        (param.time.year + '-' + String(param.time.month).padStart(2, '0') + '-' + String(param.time.day).padStart(2, '0'));
                    const matchPt = rawData.find(d => d.time === timeStr);
                    if (matchPt) {{
                        updateHud(matchPt);
                    }}
                }});
            }}

            navSeries = chartInstance.addLineSeries({{
                color: '#00e5ff',
                lineWidth: 3
            }});

            capSeries = chartInstance.addLineSeries({{
                color: '#fbbf24',
                lineColor: '#fbbf24',
                lineWidth: 2.5,
                lineStyle: LightweightCharts.LineStyle.Solid,
                lineType: LightweightCharts.LineType.WithSteps
            }});

            diffCanvas = document.getElementById('wealth-diff-canvas');
            if (!diffCanvas) {{
                diffCanvas = document.createElement('canvas');
                diffCanvas.id = 'wealth-diff-canvas';
                diffCanvas.style.position = 'absolute';
                diffCanvas.style.left = '0';
                diffCanvas.style.top = '0';
                diffCanvas.style.pointerEvents = 'none';
                diffCanvas.style.zIndex = '2';
                container.appendChild(diffCanvas);
            }}

            chartInstance.timeScale().subscribeVisibleTimeRangeChange(scheduleDiffRibbonDraw);
            chartInstance.timeScale().subscribeVisibleLogicalRangeChange(scheduleDiffRibbonDraw);

            feedData();
            setTimeout(scheduleDiffRibbonDraw, 80);
            setTimeout(scheduleDiffRibbonDraw, 250);

            chartInstance.subscribeCrosshairMove(function(param) {{
                if (!param || !param.time || !param.seriesData || !param.seriesData.get(navSeries)) {{
                    updateHud(latestPoint);
                    return;
                }}
                const timeStr = typeof param.time === 'string' ? param.time : 
                    (param.time.year + '-' + String(param.time.month).padStart(2, '0') + '-' + String(param.time.day).padStart(2, '0'));
                const matchPt = rawData.find(d => d.time === timeStr);
                if (matchPt) {{
                    updateHud(matchPt);
                }}
            }});

            if (window.ResizeObserver) {{
                const resizeObserver = new ResizeObserver(entries => {{
                    if (entries.length > 0 && chartInstance) {{
                        const newWidth = entries[0].contentRect.width;
                        const isMob = newWidth <= 640;
                        const mH = isMob ? 240 : 320;
                        const sH = isMob ? 110 : 135;
                        if (newWidth > 0) {{
                            chartInstance.applyOptions({{ width: newWidth, height: mH }});
                            container.style.height = mH + 'px';
                            if (subChartInstance) {{
                                subChartInstance.applyOptions({{ width: newWidth, height: sH }});
                                if (subContainer) subContainer.style.height = sH + 'px';
                            }}
                            scheduleDiffRibbonDraw();
                        }}
                    }}
                }});
                resizeObserver.observe(container);
            }}

            updateHud(latestPoint);
        }}

        function feedData() {{
            if (!navSeries || !capSeries) return;
            const isThb = (currentCcy === 'THB');
            const navData = rawData.map(d => ({{ time: d.time, value: isThb ? d.nav_thb : d.nav_usd }}));
            const capData = rawData.map(d => ({{ time: d.time, value: isThb ? d.capital_thb : d.capital_usd }}));

            let subData;
            let subPriceFormatter;
            let zeroTitle;
            if (currentSubMode === 'PCT') {{
                subData = rawData.map(d => ({{ time: d.time, value: d.roi_pct }}));
                subPriceFormatter = (p) => (p >= 0 ? '+' : '') + p.toFixed(2) + '%';
                zeroTitle = '0.0%';
            }} else {{
                subData = rawData.map(d => ({{ time: d.time, value: isThb ? d.profit_thb : d.profit_usd }}));
                subPriceFormatter = (p) => fmtMoney(p, isThb ? '฿' : '$');
                zeroTitle = isThb ? '฿0.00' : '$0.00';
            }}

            navSeries.setData(navData);
            capSeries.setData(capData);
            if (profitSeries) {{
                profitSeries.setData(subData);
                profitSeries.applyOptions({{
                    priceFormat: {{ type: 'custom', formatter: subPriceFormatter }}
                }});
                if (zeroPriceLine) {{
                    zeroPriceLine.applyOptions({{
                        title: zeroTitle
                    }});
                }}
            }}

            const priceFormatter = (p) => fmtMoney(p, isThb ? '฿' : '$');
            navSeries.applyOptions({{
                color: '#00e5ff',
                priceFormat: {{ type: 'custom', formatter: priceFormatter }}
            }});
            capSeries.applyOptions({{
                color: '#fbbf24',
                lineColor: '#fbbf24',
                priceFormat: {{ type: 'custom', formatter: priceFormatter }}
            }});

            applyTimeframe(currentTf);
            scheduleDiffRibbonDraw();
        }}

        function applyTimeframe(tf) {{
            if (!chartInstance || !rawData.length) return;
            currentTf = tf;

            ['1m', '3m', '6m', 'all'].forEach(k => {{
                const btn = document.getElementById('btn-tf-' + k);
                if (btn) btn.classList.toggle('active', k === tf.toLowerCase());
            }});

            if (tf === 'ALL') {{
                chartInstance.timeScale().fitContent();
                if (subChartInstance) subChartInstance.timeScale().fitContent();
                setTimeout(scheduleDiffRibbonDraw, 40);
                return;
            }}

            const lastDate = new Date(latestPoint.time);
            let days = 30;
            if (tf === '3M') days = 90;
            if (tf === '6M') days = 180;

            const fromDate = new Date(lastDate);
            fromDate.setDate(fromDate.getDate() - days);
            const fromStr = fromDate.toISOString().split('T')[0];

            chartInstance.timeScale().setVisibleRange({{
                from: fromStr,
                to: latestPoint.time
            }});
            if (subChartInstance) {{
                subChartInstance.timeScale().setVisibleRange({{
                    from: fromStr,
                    to: latestPoint.time
                }});
            }}
            setTimeout(scheduleDiffRibbonDraw, 40);
        }}

        window.switchSubChartMode = function(mode) {{
            currentSubMode = mode;
            const btnVal = document.getElementById('btn-sub-val');
            const btnPct = document.getElementById('btn-sub-pct');
            const titleEl = document.getElementById('subchart-title-text');
            const hintEl = document.getElementById('sub-mode-hint');
            const legendProfitEl = document.getElementById('legend-profit-text');

            if (btnVal) btnVal.classList.toggle('active', mode === 'VAL');
            if (btnPct) btnPct.classList.toggle('active', mode === 'PCT');

            if (mode === 'PCT') {{
                if (titleEl) titleEl.textContent = 'กราฟอัตราส่วนกำไรสะสมต่อเงินทุน (Cumulative ROI %)';
                if (hintEl) hintEl.textContent = 'เส้นฐาน 0.0% (เขียว = กำไรเหนือทุน / แดง = ขาดทุน)';
                if (legendProfitEl) legendProfitEl.textContent = 'เส้นอัตราส่วนกำไรสะสมต่อทุน (ROI % Baseline)';
            }} else {{
                const ccySym = (currentCcy === 'THB') ? 'บาท' : 'ดอลลาร์';
                if (titleEl) titleEl.textContent = 'กราฟกำไรสุทธิสะสมตลอดกาล (Cumulative All-Time Net Profit)';
                if (hintEl) hintEl.textContent = 'เส้นฐาน 0 ' + ccySym + ' (เขียว = กำไรสะสม / แดง = ขาดทุนสะสม)';
                if (legendProfitEl) legendProfitEl.textContent = 'เส้นกำไรสุทธิสะสม (Net Profit Baseline)';
            }}

            feedData();
            updateHud(latestPoint);
        }};

        window.switchWealthCcy = function(ccy) {{
            currentCcy = ccy;
            const btnThb = document.getElementById('btn-ccy-thb');
            const btnUsd = document.getElementById('btn-ccy-usd');
            const btnSubVal = document.getElementById('btn-sub-val');
            const hintEl = document.getElementById('sub-mode-hint');
            if (btnThb) btnThb.classList.toggle('active', ccy === 'THB');
            if (btnUsd) btnUsd.classList.toggle('active', ccy === 'USD');
            if (btnSubVal) btnSubVal.textContent = (ccy === 'THB') ? 'จำนวนเงิน (฿)' : 'จำนวนเงิน ($)';
            if (currentSubMode === 'VAL' && hintEl) {{
                hintEl.textContent = 'เส้นฐาน 0 ' + (ccy === 'THB' ? 'บาท' : 'ดอลลาร์') + ' (เขียว = กำไรสะสม / แดง = ขาดทุนสะสม)';
            }}
            feedData();
            updateHud(latestPoint);
        }};

        window.setWealthTf = function(tf) {{
            applyTimeframe(tf);
        }};

        window.__WEALTH_CHART_UPDATE__ = function(liveData) {{
            if (!liveData || !rawData.length) return;
            const last = rawData[rawData.length - 1];
            if (liveData.total_net_worth_thb !== undefined) last.nav_thb = liveData.total_net_worth_thb;
            if (liveData.total_net_worth_usd !== undefined) last.nav_usd = liveData.total_net_worth_usd;
            if (liveData.stock_market_val_thb !== undefined) last.stock_thb = liveData.stock_market_val_thb;
            if (liveData.stock_market_val_usd !== undefined) last.stock_usd = liveData.stock_market_val_usd;
            if (liveData.total_cash_thb !== undefined) last.cash_thb = liveData.total_cash_thb;
            if (liveData.all_time_profit_thb !== undefined) last.profit_thb = liveData.all_time_profit_thb;
            if (liveData.all_time_roi_pct !== undefined) last.roi_pct = liveData.all_time_roi_pct;
            feedData();
            updateHud(last);
        }};

        if (document.readyState === 'loading') {{
            document.addEventListener('DOMContentLoaded', initChart);
        }} else {{
            initChart();
        }}
    }})();
    </script>
    """


def get_live_refresh_script(data):
    net_injected = float(data.get("net_injected_capital_thb", 0.0))
    dime_save_cash = float(data.get("dime_save_cash_thb", 0.0))
    dime_usd_cash = float(data.get("dime_usd_cash", 0.0))
    fx_rate = float(data.get("fx_rate") or resolve_usdthb(None))

    return f"""
    <script>
    {FMT_MONEY_JS}
    const PORTFOLIO_STATIC = {{
        netInjectedCapitalThb: {net_injected},
        dimeSaveCashThb: {dime_save_cash},
        dimeUsdCash: {dime_usd_cash},
        fxRate: {fx_rate}
    }};

    let liveIntervalSec = 0; // default 0 = ปิด
    let liveCountdownSec = 0;
    let liveCountdownTimer = null;
    let lastSyncTimeStr = '';

    window.setLiveInterval = function(sec) {{
        liveIntervalSec = parseInt(sec, 10) || 0;
        try {{
            localStorage.setItem('portfolio_live_interval', liveIntervalSec);
        }} catch (e) {{}}

        [0, 5, 15, 30, 60].forEach(s => {{
            const b = document.getElementById('btn-live-' + s);
            if (b) b.classList.toggle('active', s === liveIntervalSec);
            const rb = document.getElementById('rnav-live-' + s);
            if (rb) rb.classList.toggle('active', s === liveIntervalSec);
        }});

        if (liveCountdownTimer) {{
            clearInterval(liveCountdownTimer);
            liveCountdownTimer = null;
        }}

        const ts = document.getElementById('rnav-live-status') || document.getElementById('refresh-timestamp');

        if (liveIntervalSec <= 0) {{
            if (ts) {{
                ts.innerHTML = lastSyncTimeStr 
                    ? '🟢 ซิงค์ล่าสุด: <strong style="color: #60a5fa;">' + lastSyncTimeStr + ' น.</strong>'
                    : '⚪ อัปเดตด้วยตนเอง';
            }}
            return;
        }}

        liveCountdownSec = liveIntervalSec;
        updateLiveCountdownStatus();
        refreshLiveQuotes();

        liveCountdownTimer = setInterval(() => {{
            if (document.hidden) return; // Pause on locked screen to save mobile battery
            liveCountdownSec--;
            if (liveCountdownSec <= 0) {{
                liveCountdownSec = liveIntervalSec;
                refreshLiveQuotes();
            }}
            updateLiveCountdownStatus();
        }}, 1000);
    }};

    function updateLiveCountdownStatus() {{
        const ts = document.getElementById('rnav-live-status') || document.getElementById('refresh-timestamp');
        if (!ts || liveIntervalSec <= 0) return;
        const pulseDot = '<span style="display:inline-block; width:7px; height:7px; border-radius:50%; background:#10b981; box-shadow:0 0 6px #10b981; margin-right:4px;"></span>';
        ts.innerHTML = pulseDot + 'Live (' + liveIntervalSec + 's): <strong style="color:#10b981;">' + liveCountdownSec + 's</strong>' + 
            (lastSyncTimeStr ? ' | <strong style="color:#60a5fa;">' + lastSyncTimeStr + ' น.</strong>' : '');
    }}

    document.addEventListener('visibilitychange', () => {{
        if (!document.hidden && liveIntervalSec > 0) {{
            liveCountdownSec = liveIntervalSec;
            refreshLiveQuotes();
            updateLiveCountdownStatus();
        }}
    }});

    async function refreshLiveQuotes() {{
        const btn = document.getElementById('rnav-btn-refresh') || document.getElementById('btn-refresh-live');
        const icon = document.getElementById('rnav-refresh-icon') || document.getElementById('refresh-icon');
        const text = document.getElementById('rnav-refresh-text') || document.getElementById('refresh-text');
        const ts = document.getElementById('rnav-live-status') || document.getElementById('refresh-timestamp');

        if (btn) {{
            btn.disabled = true;
            btn.style.opacity = '0.7';
        }}
        if (text) text.textContent = 'กำลังดึงราคา...';
        if (icon) icon.style.transform = 'rotate(360deg)';

        try {{
            // 1. Fetch USD/THB rate
            let currentFx = PORTFOLIO_STATIC.fxRate;
            try {{
                const fxRes = await fetch('https://scanner.tradingview.com/forex/scan', {{
                    method: 'POST',
                    mode: 'cors',
                    body: JSON.stringify({{
                        symbols: {{ tickers: ['FX_IDC:USDTHB'] }},
                        columns: ['close']
                    }})
                }});
                if (fxRes.ok) {{
                    const fxData = await fxRes.json();
                    if (fxData.data && fxData.data.length > 0 && fxData.data[0].d && fxData.data[0].d[0]) {{
                        currentFx = parseFloat(fxData.data[0].d[0]);
                    }}
                }}
            }} catch (e) {{
                console.warn('Could not fetch latest FX rate, using fallback', e);
            }}

            // 2. Collect symbols from rows
            const rows = document.querySelectorAll('tr.holding-row');
            const tickers = [];
            rows.forEach(r => {{
                const ex = r.dataset.exchange || 'NASDAQ';
                const tk = r.dataset.ticker;
                if (tk) {{
                    tickers.push(ex + ':' + tk);
                }}
            }});

            if (tickers.length === 0) {{
                throw new Error('ไม่พบรายชื่อหุ้นในตาราง');
            }}

            // 3. Fetch stock quotes from TradingView Scanner API (simple request without custom headers)
            const stockRes = await fetch('https://scanner.tradingview.com/america/scan', {{
                method: 'POST',
                mode: 'cors',
                body: JSON.stringify({{
                    symbols: {{ tickers: tickers }},
                    columns: ['close', 'change']
                }})
            }});

            if (!stockRes.ok) {{
                throw new Error('TradingView ตอบกลับด้วยรหัส ' + stockRes.status);
            }}

            const stockData = await stockRes.json();
            const quotes = {{}};
            (stockData.data || []).forEach(item => {{
                const symParts = (item.s || '').split(':');
                const ticker = symParts.length > 1 ? symParts[1] : symParts[0];
                quotes[ticker] = {{
                    close: item.d[0],
                    change: item.d[1]
                }};
            }});

            // 4. Update rows and compute totals
            let totalMarketValUsd = 0;
            let totalCostUsd = 0;
            let totalCostThb = 0;

            rows.forEach(r => {{
                const ticker = r.dataset.ticker;
                const shares = parseFloat(r.dataset.shares) || 0;
                const avgCost = parseFloat(r.dataset.cost) || 0;
                const serverValUsd = parseFloat(r.dataset.serverValUsd);
                const quote = quotes[ticker];
                const costUsd = parseFloat(r.dataset.costUsd) || shares * avgCost;
                // THB P/L uses the THB actually paid, matching the server-rendered value.
                const costThb = parseFloat(r.dataset.costThb) || costUsd * currentFx;

                if (!(quote && typeof quote.close === 'number')) {{
                    if (!isNaN(serverValUsd)) {{
                        totalMarketValUsd += serverValUsd;
                        totalCostUsd += costUsd;
                        totalCostThb += costThb;
                        r.dataset.currentValUsd = serverValUsd;
                        r.title = 'ไม่ได้ราคาสด ใช้มูลค่าล่าสุดจากเซิร์ฟเวอร์';
                    }} else {{
                        r.dataset.currentValUsd = 0;
                    }}
                    return;
                }}

                const close = quote.close;
                const valUsd = shares * close;
                const valThb = valUsd * currentFx;
                const plUsd = valUsd - costUsd;
                const plThb = valThb - costThb;
                const plPct = costUsd > 0 ? (plUsd / costUsd * 100) : 0;

                totalMarketValUsd += valUsd;
                totalCostUsd += costUsd;
                totalCostThb += costThb;

                r.dataset.currentValUsd = valUsd;
                r.title = '';

                const priceCell = r.querySelector('.cell-price');
                const valUsdCell = r.querySelector('.cell-val-usd');
                const valThbCell = r.querySelector('.cell-val-thb');
                const plUsdCell = r.querySelector('.cell-pl-usd');
                const plThbCell = r.querySelector('.cell-pl-thb');
                const plPctCell = r.querySelector('.cell-pl-pct');

                const color = plUsd >= 0 ? '#10b981' : '#f43f5e';

                if (priceCell) priceCell.textContent = fmtMoney(close, '$');
                if (valUsdCell) valUsdCell.textContent = fmtMoney(valUsd, '$');
                if (valThbCell) valThbCell.textContent = fmtMoney(valThb, '฿');

                if (plUsdCell) {{
                    plUsdCell.textContent = fmtMoney(plUsd, '$', true);
                    plUsdCell.style.color = color;
                }}
                if (plThbCell) {{
                    plThbCell.textContent = fmtMoney(plThb, '฿', true);
                    plThbCell.style.color = color;
                }}
                if (plPctCell) {{
                    plPctCell.textContent = fmtPct(plPct, 2);
                    plPctCell.style.color = color;
                }}

                r.style.transition = 'background-color 0.4s ease';
                r.style.backgroundColor = 'rgba(59, 130, 246, 0.12)';
                setTimeout(() => {{ r.style.backgroundColor = ''; }}, 600);
            }});

            // 5. Update weights
            rows.forEach(r => {{
                const valUsd = parseFloat(r.dataset.currentValUsd) || 0;
                const weightPct = totalMarketValUsd > 0 ? (valUsd / totalMarketValUsd * 100) : 0;
                const weightCell = r.querySelector('.cell-weight');
                if (weightCell) weightCell.textContent = weightPct.toFixed(1) + '%';
            }});

            // 5b. Update mobile cards
            const cards = document.querySelectorAll('.holding-card');
            cards.forEach(c => {{
                const ticker = c.dataset.ticker;
                const quote = quotes[ticker];
                const shares = parseFloat(c.dataset.shares) || 0;
                const avgCost = parseFloat(c.dataset.cost) || 0;
                const costUsd = parseFloat(c.dataset.costUsd) || (shares * avgCost);
                const costThb = parseFloat(c.dataset.costThb) || (costUsd * currentFx);

                if (quote && typeof quote.close === 'number') {{
                    const close = quote.close;
                    const valUsd = shares * close;
                    const valThb = valUsd * currentFx;
                    const plUsd = valUsd - costUsd;
                    const plThb = valThb - costThb;
                    const plPct = costUsd > 0 ? (plUsd / costUsd * 100) : 0;
                    const color = plUsd >= 0 ? '#10b981' : '#f43f5e';
                    const plBg = plUsd >= 0 ? 'rgba(16, 185, 129, 0.12)' : 'rgba(244, 63, 94, 0.12)';
                    const plBorder = plUsd >= 0 ? 'rgba(16, 185, 129, 0.25)' : 'rgba(244, 63, 94, 0.25)';

                    const priceEl = c.querySelector('.cell-price');
                    const valUsdEl = c.querySelector('.cell-val-usd');
                    const valThbEl = c.querySelector('.cell-val-thb');
                    const plUsdEl = c.querySelector('.cell-pl-usd');
                    const plThbEl = c.querySelector('.cell-pl-thb');
                    const plPctEl = c.querySelector('.cell-pl-pct');
                    const weightEl = c.querySelector('.cell-weight');

                    if (priceEl) priceEl.textContent = fmtMoney(close, '$');
                    if (valUsdEl) valUsdEl.textContent = fmtMoney(valUsd, '$');
                    if (valThbEl) valThbEl.textContent = '(' + fmtMoney(valThb, '฿') + ')';
                    if (plUsdEl) {{ plUsdEl.textContent = fmtMoney(plUsd, '$', true); plUsdEl.style.color = color; }}
                    if (plThbEl) {{ plThbEl.textContent = fmtMoney(plThb, '฿', true); plThbEl.style.color = color; }}
                    if (plPctEl) {{
                        plPctEl.textContent = fmtPct(plPct, 2);
                        plPctEl.style.color = color;
                        plPctEl.style.background = plBg;
                        plPctEl.style.borderColor = plBorder;
                    }}
                    if (weightEl && totalMarketValUsd > 0) {{
                        weightEl.textContent = (valUsd / totalMarketValUsd * 100).toFixed(1) + '%';
                    }}
                }}
            }});

            // 6. Update KPIs
            const totalMarketValThb = totalMarketValUsd * currentFx;
            const totalPlUsd = totalMarketValUsd - totalCostUsd;
            const totalPlThb = totalMarketValUsd * currentFx - totalCostThb;
            const totalPlPct = totalCostUsd > 0 ? (totalPlUsd / totalCostUsd * 100) : 0;

            const totalCashThb = PORTFOLIO_STATIC.dimeSaveCashThb + (PORTFOLIO_STATIC.dimeUsdCash * currentFx);
            const totalNetWorthThb = totalMarketValThb + totalCashThb;
            const totalNetWorthUsd = currentFx > 0 ? (totalNetWorthThb / currentFx) : 0;

            const allTimeProfitThb = totalNetWorthThb - PORTFOLIO_STATIC.netInjectedCapitalThb;
            const allTimeRoiPct = PORTFOLIO_STATIC.netInjectedCapitalThb > 0 ? (allTimeProfitThb / PORTFOLIO_STATIC.netInjectedCapitalThb * 100) : 0;

            // DOM updates
            const kpiNetWorthThb = document.getElementById('kpi-net-worth-thb');
            const kpiNetWorthUsdSub = document.getElementById('kpi-net-worth-usd-sub');
            const kpiAllTimeProfitThb = document.getElementById('kpi-all-time-profit-thb');
            const kpiAllTimeRoiSub = document.getElementById('kpi-all-time-roi-sub');
            const kpiStockValUsd = document.getElementById('kpi-stock-market-val-usd');
            const kpiStockValThb = document.getElementById('kpi-stock-market-val-thb');
            const kpiStockUnrealizedPl = document.getElementById('kpi-stock-unrealized-pl');
            const kpiFxPill = document.getElementById('kpi-fx-pill');
            const kpiTotalCashThb = document.getElementById('kpi-total-cash-thb');

            if (kpiNetWorthThb) kpiNetWorthThb.textContent = fmtMoney(totalNetWorthThb, '฿');
            if (kpiNetWorthUsdSub) kpiNetWorthUsdSub.textContent = '~' + fmtMoney(totalNetWorthUsd, '$') + ' USD (หุ้น + เงินสด)';

            const atColor = allTimeProfitThb >= 0 ? '#10b981' : '#f43f5e';
            if (kpiAllTimeProfitThb) {{
                kpiAllTimeProfitThb.textContent = fmtMoney(allTimeProfitThb, '฿', true);
                kpiAllTimeProfitThb.style.color = atColor;
            }}
            if (kpiAllTimeRoiSub) {{
                kpiAllTimeRoiSub.textContent = fmtPct(allTimeRoiPct, 2) + ' All-Time ROI';
                kpiAllTimeRoiSub.style.color = atColor;
            }}

            if (kpiStockValUsd) kpiStockValUsd.textContent = fmtMoney(totalMarketValUsd, '$');
            if (kpiStockValThb) kpiStockValThb.textContent = fmtMoney(totalMarketValThb, '฿');

            const unColor = totalPlUsd >= 0 ? '#10b981' : '#f43f5e';
            if (kpiStockUnrealizedPl) {{
                kpiStockUnrealizedPl.textContent = fmtMoney(totalPlUsd, '$', true) + ' (' + fmtPct(totalPlPct, 2) + ')';
                kpiStockUnrealizedPl.style.color = unColor;
            }}

            if (kpiTotalCashThb) kpiTotalCashThb.textContent = fmtMoney(totalCashThb, '฿');
            if (kpiFxPill) kpiFxPill.textContent = '⚡ 1 USD = ' + currentFx.toFixed(2) + ' THB';

            // Update Asset Allocation Bar
            const allocBarStocks = document.getElementById('alloc-bar-stocks');
            const allocLblStocks = document.getElementById('alloc-lbl-stocks');
            const allocNavVal = document.getElementById('alloc-nav-val');
            if (allocBarStocks && totalNetWorthThb > 0) {{
                const sPct = Math.max(0, Math.min(100, (totalMarketValThb / totalNetWorthThb) * 100));
                allocBarStocks.style.width = sPct.toFixed(1) + '%';
                allocBarStocks.title = 'หุ้นสหรัฐฯ: ' + sPct.toFixed(1) + '%';
                if (allocLblStocks) allocLblStocks.textContent = sPct.toFixed(1) + '%';
                if (allocNavVal) allocNavVal.textContent = fmtMoney(totalNetWorthThb, '฿');
            }}

            if (typeof window.__WEALTH_CHART_UPDATE__ === 'function') {{
                window.__WEALTH_CHART_UPDATE__({{
                    total_net_worth_thb: totalNetWorthThb,
                    total_net_worth_usd: totalNetWorthUsd,
                    stock_market_val_thb: totalMarketValThb,
                    stock_market_val_usd: totalMarketValUsd,
                    total_cash_thb: totalCashThb,
                    all_time_profit_thb: allTimeProfitThb,
                    all_time_roi_pct: allTimeRoiPct
                }});
            }}

            const now = new Date();
            const timeStr = now.toLocaleTimeString('th-TH', {{ hour: '2-digit', minute: '2-digit', second: '2-digit' }});
            lastSyncTimeStr = timeStr;
            if (liveIntervalSec > 0) {{
                updateLiveCountdownStatus();
            }} else {{
                if (ts) ts.innerHTML = '🟢 ราคาเรียลไทม์ล่าสุด: <strong style="color: #60a5fa;">' + timeStr + ' น.</strong>';
            }}

            // Broadcast to other open tabs
            const livePayload = {{
                quotes: quotes,
                currentFx: currentFx,
                timeStr: timeStr,
                timestamp: Date.now()
            }};
            try {{
                localStorage.setItem('portfolio_live_bus', JSON.stringify(livePayload));
            }} catch (e) {{}}
            try {{
                if (!window.__LIVE_BC__) window.__LIVE_BC__ = new BroadcastChannel('stock_portfolio_live_channel');
                window.__LIVE_BC__.postMessage(livePayload);
            }} catch (e) {{}}

        }} catch (err) {{
            console.warn('Direct TradingView fetch blocked (common on mobile iOS/WebKit ITP), syncing from Cloud data:', err);
            try {{
                const cloudRes = await fetch('../data/account_summary.json?t=' + Date.now());
                if (cloudRes.ok) {{
                    const cData = await cloudRes.json();
                    const cPositions = cData.positions || [];
                    const cMap = {{}};
                    cPositions.forEach(p => {{ cMap[p.ticker] = p; }});

                    const rows = document.querySelectorAll('tr.holding-row');
                    rows.forEach(r => {{
                        const ticker = r.dataset.ticker;
                        const p = cMap[ticker];
                        if (p) {{
                            const close = p.close_price;
                            const valUsd = p.current_val_usd;
                            const valThb = p.current_val_thb;
                            const plUsd = p.unrealized_pl_usd;
                            const plThb = p.unrealized_pl_thb;
                            const plPct = p.unrealized_pl_pct;
                            const weightPct = p.weight_pct;

                            const priceCell = r.querySelector('.cell-price');
                            const valUsdCell = r.querySelector('.cell-val-usd');
                            const valThbCell = r.querySelector('.cell-val-thb');
                            const plUsdCell = r.querySelector('.cell-pl-usd');
                            const plThbCell = r.querySelector('.cell-pl-thb');
                            const plPctCell = r.querySelector('.cell-pl-pct');
                            const weightCell = r.querySelector('.cell-weight');

                            const color = plUsd >= 0 ? '#10b981' : '#f43f5e';

                            if (priceCell) priceCell.textContent = fmtMoney(close, '$');
                            if (valUsdCell) valUsdCell.textContent = fmtMoney(valUsd, '$');
                            if (valThbCell) valThbCell.textContent = fmtMoney(valThb, '฿');
                            if (plUsdCell) {{
                                plUsdCell.textContent = fmtMoney(plUsd, '$', true);
                                plUsdCell.style.color = color;
                            }}
                            if (plThbCell) {{
                                plThbCell.textContent = fmtMoney(plThb, '฿', true);
                                plThbCell.style.color = color;
                            }}
                            if (plPctCell) {{
                                plPctCell.textContent = fmtPct(plPct, 2) + '';
                                plPctCell.style.color = color;
                            }}
                            if (weightCell) weightCell.textContent = (weightPct === null || weightPct === undefined) ? '-' : weightPct.toFixed(1) + '%';

                            r.style.transition = 'background-color 0.4s ease';
                            r.style.backgroundColor = 'rgba(16, 185, 129, 0.12)';
                            setTimeout(() => {{ r.style.backgroundColor = ''; }}, 600);
                        }}
                    }});

                    const kpiNetWorthThb = document.getElementById('kpi-net-worth-thb');
                    const kpiNetWorthUsdSub = document.getElementById('kpi-net-worth-usd-sub');
                    const kpiAllTimeProfitThb = document.getElementById('kpi-all-time-profit-thb');
                    const kpiAllTimeRoiSub = document.getElementById('kpi-all-time-roi-sub');
                    const kpiStockValUsd = document.getElementById('kpi-stock-market-val-usd');
                    const kpiStockValThb = document.getElementById('kpi-stock-market-val-thb');
                    const kpiStockUnrealizedPl = document.getElementById('kpi-stock-unrealized-pl');
                    const kpiFxPill = document.getElementById('kpi-fx-pill');
                    const kpiTotalCashThb = document.getElementById('kpi-total-cash-thb');

                    if (kpiNetWorthThb) kpiNetWorthThb.textContent = fmtMoney((cData.total_net_worth_thb || 0), '฿');
                    if (kpiNetWorthUsdSub) kpiNetWorthUsdSub.textContent = '~' + fmtMoney((cData.total_net_worth_usd || 0), '$') + ' USD (หุ้น + เงินสด)';

                    const atProfit = cData.all_time_profit_thb || 0;
                    const atRoi = cData.all_time_roi_pct || 0;
                    const atColor = atProfit >= 0 ? '#10b981' : '#f43f5e';
                    if (kpiAllTimeProfitThb) {{
                        kpiAllTimeProfitThb.textContent = fmtMoney(atProfit, '฿', true);
                        kpiAllTimeProfitThb.style.color = atColor;
                    }}
                    if (kpiAllTimeRoiSub) {{
                        kpiAllTimeRoiSub.textContent = fmtPct(atRoi, 2) + ' All-Time ROI';
                        kpiAllTimeRoiSub.style.color = atColor;
                    }}

                    if (kpiStockValUsd) kpiStockValUsd.textContent = fmtMoney((cData.stock_market_val_usd || 0), '$');
                    if (kpiStockValThb) kpiStockValThb.textContent = fmtMoney((cData.stock_market_val_thb || 0), '฿');

                    const unPlUsd = cData.stock_unrealized_pl_usd || 0;
                    const unPlPct = cData.stock_unrealized_pl_pct || 0;
                    const unColor = unPlUsd >= 0 ? '#10b981' : '#f43f5e';
                    if (kpiStockUnrealizedPl) {{
                        kpiStockUnrealizedPl.textContent = fmtMoney(unPlUsd, '$', true) + ' (' + fmtPct(unPlPct, 2) + ')';
                        kpiStockUnrealizedPl.style.color = unColor;
                    }}

                    if (kpiTotalCashThb) kpiTotalCashThb.textContent = fmtMoney((cData.total_cash_thb || 0), '฿');
                    if (kpiFxPill) kpiFxPill.textContent = '⚡ 1 USD = ' + (cData.fx_rate || PORTFOLIO_STATIC.fxRate).toFixed(2) + ' THB';

                    if (typeof window.__WEALTH_CHART_UPDATE__ === 'function') {{
                        window.__WEALTH_CHART_UPDATE__(cData);
                    }}

                    lastSyncTimeStr = cData.updated_at || '';
                    if (liveIntervalSec > 0) {{
                        updateLiveCountdownStatus();
                    }} else {{
                        if (ts) ts.innerHTML = '☁️ ซิงค์ข้อมูลล่าสุดจาก Cloud: <strong style="color: #60a5fa;">' + (cData.updated_at || '') + ' น.</strong>';
                    }}
                }}
            }} catch (fallbackErr) {{
                console.error('Cloud sync fallback error:', fallbackErr);
                if (ts) ts.innerHTML = '⚠️ ซิงค์ขัดข้อง กรุณาลองใหม่อีกครั้ง';
            }}
        }} finally {{
            if (btn) {{
                btn.disabled = false;
                btn.style.opacity = '1';
            }}
            if (text) text.textContent = 'รีเฟรชราคา';
            if (icon) icon.style.transform = '';
        }}
    }}

    window.toggleStockCardAccordion = function(cardEl) {{
        if (!cardEl) return;
        cardEl.classList.toggle('expanded');
    }};
    </script>
    """


def generate_master_dashboard_html(data):
    at_color = "#10b981" if data["all_time_profit_thb"] >= 0 else "#f43f5e"

    un_color = "#10b981" if data["stock_unrealized_pl_thb"] >= 0 else "#f43f5e"
    rz_color = "#10b981" if data["trades_summary"]["total_realized_pl_thb"] >= 0 else "#f43f5e"
    rd_color = "#10b981" if data["total_realized_and_div_thb"] >= 0 else "#f43f5e"
    cash_caps = cash_flow_captions(data.get("cash_movements", []))

    # Concentration risk check
    heavy_positions = [
        p for p in data.get("positions", [])
        if (p.get("weight_pct") or 0.0) >= CONCENTRATION_RISK_THRESHOLD_PCT
    ]
    if heavy_positions:
        items_desc = ", ".join(f"<strong>{p['ticker']} = {p['weight_pct']:.1f}%</strong>" for p in heavy_positions)
        concentration_callout_html = f"""
        <div class="card" style="background: rgba(245, 158, 11, 0.08); border: 1px solid rgba(245, 158, 11, 0.25); border-left: 4px solid var(--amber); margin-bottom: 24px; padding: 14px 18px; display: flex; align-items: center; gap: 12px;">
            <span style="font-size: 1.25rem;">⚠️</span>
            <div>
                <strong style="color: var(--amber);">แจ้งเตือนความเสี่ยงการกระจุกตัว:</strong> พอร์ตมีหุ้นเดี่ยวเกินเกณฑ์ {CONCENTRATION_RISK_THRESHOLD_PCT:.0f}% ({items_desc} ของพอร์ต) ควรระมัดระวังความผันผวนเฉพาะตัวของหุ้น
            </div>
        </div>
        """
    else:
        concentration_callout_html = ""

    fx_source = data.get("fx_source")
    if not fx_source:
        _, fx_source = resolve_usdthb_with_source(data.get("fx_rate"))
    fx_badge_html = _format_fx_badge(fx_source)

    # 1. Active Holdings Rows & Mobile Cards
    holdings_rows = ""
    holdings_mobile_cards = ""
    for p in data["positions"]:
        p_pl_usd = p["unrealized_pl_usd"]
        p_pl_thb = p["unrealized_pl_thb"]
        p_pl_pct = p["unrealized_pl_pct"]
        c = "#10b981" if (p_pl_usd or 0) >= 0 else "#f43f5e"
        c_bg = "rgba(16, 185, 129, 0.12)" if (p_pl_usd or 0) >= 0 else "rgba(244, 63, 94, 0.12)"
        c_border = "rgba(16, 185, 129, 0.25)" if (p_pl_usd or 0) >= 0 else "rgba(244, 63, 94, 0.25)"
        onclick_js = _make_chart_onclick(p)
        ex = escape(str(p.get('exchange', 'NASDAQ')), quote=True)
        tk = escape(str(p['ticker']), quote=True)
        server_val = p.get('current_val_usd')
        server_val_attr = f' data-server-val-usd="{server_val}"' if server_val is not None else ""

        is_etf = p['ticker'] in ETF_TICKERS
        tag_text = "Index ETF" if is_etf else "US Stock"
        tag_bg = "rgba(139, 92, 246, 0.15)" if is_etf else "rgba(59, 130, 246, 0.15)"
        tag_color = "#c084fc" if is_etf else "#60a5fa"
        tag_border = "rgba(139, 92, 246, 0.3)" if is_etf else "rgba(59, 130, 246, 0.3)"

        holdings_rows += f"""
        <tr class="holding-row" data-ticker="{tk}" data-exchange="{ex}" data-shares="{p['shares']}" data-cost="{p['avg_cost_usd']}" data-cost-usd="{p.get('total_cost_usd') or ''}" data-cost-thb="{p.get('cost_thb') or ''}"{server_val_attr}>
            <td style="font-weight: 700; font-family: 'Inter', sans-serif; white-space: nowrap;">
                <span class="clickable-ticker" onclick="{onclick_js}" style="background: rgba(59, 130, 246, 0.15); color: #60a5fa; border: 1px solid rgba(59, 130, 246, 0.3); padding: 3px 8px; border-radius: 6px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 4px;" title="คลิกเปิดดูกราฟเทคนิคัลอัจฉริยะ">{tk} 📈</span>
            </td>
            <td>{escape(str(p.get('name') or '-'))}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{p['shares']:.4f}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{money(p['avg_cost_usd'])}</td>
            <td class="cell-price" style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 600; white-space: nowrap;">{money(p.get('close_price'), na='n/a')}</td>
            <td class="cell-val-usd" style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{money(p.get('current_val_usd'), na='n/a')}</td>
            <td class="cell-val-thb" style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{money(p.get('current_val_thb'), 'THB', na='n/a')}</td>
            <td class="cell-pl-usd" style="text-align: right; color: {c}; font-family: 'Inter', sans-serif; font-weight: 700; white-space: nowrap;">{money(p_pl_usd, signed=True, na='n/a')}</td>
            <td class="cell-pl-thb" style="text-align: right; color: {c}; font-family: 'Inter', sans-serif; font-weight: 600; white-space: nowrap;">{money(p_pl_thb, 'THB', signed=True, na='n/a')}</td>
            <td class="cell-pl-pct" style="text-align: right; color: {c}; font-family: 'Inter', sans-serif; font-weight: 700; white-space: nowrap;">{pct(p_pl_pct, digits=2, na='n/a')}</td>
            <td class="cell-weight" style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{pct(p.get('weight_pct'), signed=False)}</td>
        </tr>
        """

        holdings_mobile_cards += f"""
        <div class="stock-card holding-card" data-ticker="{tk}" data-exchange="{ex}" data-shares="{p['shares']}" data-cost="{p['avg_cost_usd']}" data-cost-usd="{p.get('total_cost_usd') or ''}" data-cost-thb="{p.get('cost_thb') or ''}" onclick="toggleStockCardAccordion(this)">
            <div class="stock-card-top">
                <div class="stock-card-left">
                    <div style="display: flex; align-items: center; gap: 8px;">
                        <span class="stock-card-ticker">{tk}</span>
                        <span style="background: {tag_bg}; color: {tag_color}; border: 1px solid {tag_border}; padding: 1px 7px; border-radius: 4px; font-size: 0.72rem; font-weight: 700;">{tag_text}</span>
                    </div>
                    <div class="stock-card-name">{escape(str(p.get('name') or '-'))}</div>
                </div>
                <div class="stock-card-right">
                    <div class="stock-card-price cell-price">{money(p.get('close_price'), na='n/a')}</div>
                    <div class="stock-card-pl-badge cell-pl-pct" style="color: {c}; background: {c_bg}; border: 1px solid {c_border};">
                        {pct(p_pl_pct, digits=2, na='n/a')}
                    </div>
                </div>
            </div>
            <div class="stock-card-quick-bar">
                <div style="display: flex; align-items: center; gap: 6px;">
                    <span style="color: var(--text-muted); font-size: 0.78rem;">พอร์ต:</span>
                    <strong class="cell-weight" style="font-size: 0.82rem; color: #f8fafc;">{pct(p.get('weight_pct'), signed=False)}</strong>
                </div>
                <div style="display: flex; align-items: center; gap: 6px;">
                    <span style="color: var(--text-muted); font-size: 0.78rem;">มูลค่า:</span>
                    <strong class="cell-val-usd" style="font-size: 0.82rem; color: #f8fafc;">{money(p.get('current_val_usd'), na='n/a')}</strong>
                    <span class="cell-val-thb" style="color: var(--text-muted); font-size: 0.76rem;">({money(p.get('current_val_thb'), 'THB', na='n/a')})</span>
                </div>
                <div class="stock-card-expand-icon">▼</div>
            </div>
            <div class="stock-card-accordion">
                <div class="accordion-grid">
                    <div class="accordion-item">
                        <span class="acc-label">จำนวนหุ้น</span>
                        <span class="acc-val">{p['shares']:.4f} หุ้น</span>
                    </div>
                    <div class="accordion-item">
                        <span class="acc-label">ต้นทุนเฉลี่ย</span>
                        <span class="acc-val">{money(p['avg_cost_usd'])}</span>
                    </div>
                    <div class="accordion-item">
                        <span class="acc-label">ต้นทุนรวม ($)</span>
                        <span class="acc-val">{money(p.get('total_cost_usd'))}</span>
                    </div>
                    <div class="accordion-item">
                        <span class="acc-label">ต้นทุนรวม (฿)</span>
                        <span class="acc-val">{money(p.get('cost_thb'), 'THB')}</span>
                    </div>
                    <div class="accordion-item">
                        <span class="acc-label">กำไร/ขาดทุน ($)</span>
                        <span class="acc-val cell-pl-usd" style="color: {c}; font-weight: 700;">{money(p_pl_usd, signed=True, na='n/a')}</span>
                    </div>
                    <div class="accordion-item">
                        <span class="acc-label">กำไร/ขาดทุน (฿)</span>
                        <span class="acc-val cell-pl-thb" style="color: {c}; font-weight: 700;">{money(p_pl_thb, 'THB', signed=True, na='n/a')}</span>
                    </div>
                </div>
                <div style="margin-top: 10px; display: flex; justify-content: flex-end;">
                    <button type="button" onclick="event.stopPropagation(); {onclick_js}" style="background: rgba(59, 130, 246, 0.15); border: 1px solid rgba(59, 130, 246, 0.35); color: #60a5fa; border-radius: 6px; padding: 6px 12px; font-size: 0.8rem; font-weight: 600; cursor: pointer; display: inline-flex; align-items: center; gap: 4px;">
                        📈 ดูกราฟสด & สัญญาณ {tk}
                    </button>
                </div>
            </div>
        </div>
        """

    html = f"""<!DOCTYPE html>
<html lang="th">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
    <meta http-equiv="Pragma" content="no-cache">
    <meta http-equiv="Expires" content="0">
    <title>Master Portfolio & Wealth Summary - {escape(str(data['portfolio_name']))}</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=Prompt:wght@300;400;500;600;700&display=swap" rel="stylesheet">
    <!-- TradingView Lightweight Charts -->
    <script type="text/javascript" src="https://unpkg.com/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js"></script>
    <style>
        :root {{
            --bg-body: #070b14;
            --bg-card: #0d1527;
            --bg-card-subtle: #111c34;
            --border-color: rgba(255, 255, 255, 0.08);
            --border-subtle: rgba(255, 255, 255, 0.04);
            --text-main: #f8fafc;
            --text-secondary: #94a3b8;
            --text-muted: #64748b;
            --emerald: #10b981;
            --rose: #f43f5e;
            --blue: #3b82f6;
            --amber: #f59e0b;
            --purple: #8b5cf6;
            --radius-sm: 8px;
            --radius-md: 14px;
            --radius-lg: 18px;
        }}
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            font-family: 'Prompt', 'Inter', sans-serif;
            background-color: var(--bg-body);
            color: var(--text-main);
            line-height: 1.6;
            padding: 24px;
            min-height: 100vh;
        }}
        .container {{ max-width: 1480px; margin: 0 auto; }}
        .header {{
            display: flex; justify-content: space-between; align-items: center;
            flex-wrap: wrap; gap: 16px; margin-bottom: 24px; padding-bottom: 20px;
            border-bottom: 1px solid var(--border-color);
        }}
        .meta-pill {{
            background: var(--bg-card); padding: 8px 16px; border-radius: var(--radius-sm);
            border: 1px solid var(--border-color); font-size: 0.88rem; color: var(--text-secondary);
        }}
        .grid-4-cols {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 18px; margin-bottom: 24px; }}
        .grid-3-cols {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 18px; margin-bottom: 24px; }}
        .card {{
            background: var(--bg-card); border: 1px solid var(--border-color);
            border-radius: var(--radius-md); padding: 24px;
        }}
        .kpi-label {{ font-size: 0.82rem; color: var(--text-secondary); text-transform: uppercase; margin-bottom: 8px; letter-spacing: 0.5px; }}
        .kpi-value {{ font-size: 1.95rem; font-weight: 700; font-family: 'Inter', sans-serif; }}
        .kpi-subtext {{ font-size: 0.88rem; color: var(--text-muted); margin-top: 6px; }}
        .section-title {{
            font-size: 1.25rem; font-weight: 700; margin-bottom: 16px;
            display: flex; align-items: center; gap: 10px;
        }}
        .table-container {{
            overflow-x: auto;
            border-radius: var(--radius-md);
            border: 1px solid var(--border-color);
            background: var(--bg-card);
        }}
        table {{
            width: 100%; border-collapse: collapse; font-size: 0.90rem;
        }}
        th {{
            background: #0f192e; color: var(--text-secondary);
            padding: 12px 14px; text-align: left; font-weight: 600;
            border-bottom: 1px solid var(--border-color);
            position: sticky; top: 0; z-index: 10;
        }}
        td {{
            padding: 12px 14px; border-bottom: 1px solid var(--border-subtle);
        }}
        tr:hover td {{
            background: rgba(255, 255, 255, 0.02);
        }}
        .badge {{
            padding: 4px 10px; border-radius: 6px; font-size: 0.8rem; font-weight: 600; display: inline-block;
        }}
        .badge-success {{ background: rgba(16, 185, 129, 0.15); color: var(--emerald); }}
        .badge-rose {{ background: rgba(244, 63, 94, 0.15); color: var(--rose); }}
        .badge-info {{ background: rgba(59, 130, 246, 0.15); color: var(--blue); }}
        .badge-purple {{ background: rgba(139, 92, 246, 0.15); color: var(--purple); }}
        .badge-amber {{ background: rgba(245, 158, 11, 0.15); color: var(--amber); border: 1px solid rgba(245, 158, 11, 0.3); }}
        .badge-neutral {{ background: rgba(255, 255, 255, 0.08); color: var(--text-secondary); }}
        .master-tab-bar {{
            display: flex;
            gap: 12px;
            margin-bottom: 24px;
            border-bottom: 1px solid var(--border-color);
            padding-bottom: 14px;
            overflow-x: auto;
            scrollbar-width: none;
        }}
        .master-tab-bar::-webkit-scrollbar {{ display: none; }}
        .master-tab-btn {{
            display: inline-flex;
            align-items: center;
            gap: 8px;
            padding: 10px 20px;
            background: rgba(255, 255, 255, 0.03);
            border: 1px solid var(--border-color);
            border-radius: 10px;
            color: var(--text-secondary);
            font-family: 'Prompt', 'Inter', -apple-system, sans-serif;
            font-size: 0.95rem;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.2s ease;
            white-space: nowrap;
        }}
        .master-tab-btn:hover {{
            color: #fff;
            background: rgba(255, 255, 255, 0.07);
            border-color: rgba(255, 255, 255, 0.2);
        }}
        .master-tab-btn.active {{
            color: #60a5fa;
            background: rgba(59, 130, 246, 0.15);
            border-color: #3b82f6;
            box-shadow: 0 0 15px rgba(59, 130, 246, 0.2);
        }}
        .tab-badge {{
            padding: 2px 8px;
            background: rgba(255, 255, 255, 0.08);
            border-radius: 6px;
            font-size: 0.78rem;
            font-weight: 500;
            color: inherit;
        }}
        .sub-tab-bar {{
            display: flex;
            gap: 8px;
            margin-bottom: 24px;
            flex-wrap: wrap;
        }}
        .sub-tab-btn {{
            padding: 8px 16px;
            background: rgba(255, 255, 255, 0.03);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            color: var(--text-secondary);
            font-family: 'Prompt', 'Inter', -apple-system, sans-serif;
            font-size: 0.88rem;
            font-weight: 500;
            cursor: pointer;
            transition: all 0.15s ease;
        }}
        .sub-tab-btn:hover {{
            color: #fff;
            background: rgba(255, 255, 255, 0.08);
        }}
        .sub-tab-btn.active {{
            background: rgba(139, 92, 246, 0.2);
            border-color: #8b5cf6;
            color: #c084fc;
            font-weight: 600;
        }}
        /* WEALTH & NAV GROWTH TIMELINE CARD */
        .wealth-chart-card {{
            background: linear-gradient(180deg, rgba(13, 21, 39, 0.95) 0%, rgba(9, 14, 26, 0.98) 100%);
            border: 1px solid rgba(59, 130, 246, 0.25);
            border-radius: var(--radius-lg);
            padding: 24px;
            margin-bottom: 36px;
            box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
        }}
        .wealth-chart-header {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            flex-wrap: wrap;
            gap: 16px;
            margin-bottom: 18px;
        }}
        .wealth-chart-title {{
            font-size: 1.25rem;
            font-weight: 800;
            color: #f8fafc;
            display: flex;
            align-items: center;
            gap: 10px;
            flex-wrap: wrap;
        }}
        .wealth-chart-sub {{
            font-size: 0.86rem;
            color: var(--text-secondary);
            margin-top: 4px;
        }}
        .wealth-controls-bar {{
            display: flex;
            gap: 10px;
            flex-wrap: wrap;
            align-items: center;
        }}
        .chart-ctrl-group {{
            display: inline-flex;
            background: rgba(255, 255, 255, 0.04);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            padding: 3px;
            gap: 3px;
        }}
        .ctrl-btn {{
            padding: 6px 12px;
            border-radius: 6px;
            border: 1px solid transparent;
            background: transparent;
            color: var(--text-secondary);
            font-size: 0.82rem;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.15s ease;
            font-family: inherit;
        }}
        .ctrl-btn:hover {{
            color: #f8fafc;
            background: rgba(255, 255, 255, 0.06);
        }}
        .ctrl-btn.active {{
            background: rgba(59, 130, 246, 0.25);
            border-color: #3b82f6;
            color: #60a5fa;
            font-weight: 700;
        }}
        .wealth-hud {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
            gap: 12px;
            background: rgba(15, 23, 42, 0.6);
            border: 1px solid rgba(255, 255, 255, 0.06);
            border-radius: 12px;
            padding: 14px 18px;
            margin-bottom: 16px;
        }}
        .wealth-hud-item {{
            display: flex;
            flex-direction: column;
            gap: 2px;
        }}
        .wealth-hud-label {{
            font-size: 0.74rem;
            color: var(--text-muted);
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }}
        .wealth-hud-val {{
            font-size: 1.15rem;
            font-weight: 700;
            font-family: 'Inter', sans-serif;
            color: #f8fafc;
        }}
        .wealth-hud-sub {{
            font-size: 0.78rem;
            color: var(--text-secondary);
            font-family: 'Inter', sans-serif;
        }}
        .wealth-legend-bar {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 14px;
            margin-top: 14px;
            padding-top: 12px;
            border-top: 1px solid rgba(255, 255, 255, 0.05);
            font-size: 0.82rem;
            color: var(--text-secondary);
        }}
        .legend-item {{
            display: inline-flex;
            align-items: center;
            gap: 8px;
        }}
        .legend-dot {{
            width: 10px;
            height: 10px;
            border-radius: 50%;
        }}

        /* SUBCHART RESPONSIVE LAYOUT */
        .wealth-subchart-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
            margin-top: 14px;
            margin-bottom: 6px;
            padding: 6px 4px 0 4px;
            border-top: 1px solid rgba(255, 255, 255, 0.06);
        }}
        .subchart-title-box {{
            display: flex;
            align-items: center;
            gap: 10px;
            flex-wrap: wrap;
            font-size: 0.88rem;
            font-weight: 700;
            color: #cbd5e1;
        }}
        .subchart-ctrls-box {{
            display: flex;
            align-items: center;
            gap: 12px;
            flex-wrap: wrap;
        }}

        @media (max-width: 640px) {{
            .wealth-chart-card {{
                padding: 12px 10px;
                margin-bottom: 20px;
                border-radius: 12px;
            }}
            .wealth-chart-header {{
                gap: 10px;
                margin-bottom: 12px;
            }}
            .wealth-chart-title {{
                font-size: 1.05rem;
                line-height: 1.35;
                gap: 6px;
            }}
            .wealth-chart-sub {{
                font-size: 0.78rem;
            }}
            .wealth-controls-bar {{
                width: 100%;
                justify-content: space-between;
            }}
            .wealth-hud {{
                grid-template-columns: repeat(2, 1fr);
                gap: 8px;
                padding: 10px 12px;
                border-radius: 10px;
            }}
            .wealth-hud-item:last-child {{
                grid-column: span 2;
            }}
            .wealth-hud-label {{
                font-size: 0.68rem;
            }}
            .wealth-hud-val {{
                font-size: 1.0rem;
            }}
            .wealth-hud-sub {{
                font-size: 0.72rem;
            }}
            .wealth-subchart-header {{
                flex-direction: column;
                align-items: stretch;
                gap: 8px;
            }}
            .subchart-title-box {{
                font-size: 0.82rem;
                justify-content: space-between;
            }}
            .subchart-ctrls-box {{
                width: 100%;
                justify-content: flex-end;
            }}
            #sub-mode-hint {{
                display: none;
            }}
            .wealth-legend-bar {{
                font-size: 0.72rem;
                gap: 8px 10px;
                padding-top: 10px;
                margin-top: 10px;
            }}
            .legend-item {{
                font-size: 0.72rem;
                gap: 6px;
            }}
            .header h1 {{
                font-size: 1.35rem !important;
            }}
            .header p {{
                font-size: 0.82rem !important;
            }}
        }}

        /* RESPONSIVE STOCK CARDS FOR MOBILE */
        .holdings-mobile-cards {{
            display: none;
            flex-direction: column;
            gap: 12px;
        }}
        .holdings-desktop-table {{
            display: block;
        }}

        @media (max-width: 768px) {{
            .holdings-desktop-table {{
                display: none !important;
            }}
            .holdings-mobile-cards {{
                display: flex !important;
            }}
        }}

        .stock-card {{
            background: var(--bg-card);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            padding: 14px 16px;
            cursor: pointer;
            transition: transform 0.2s cubic-bezier(0.4, 0, 0.2, 1), border-color 0.2s ease, box-shadow 0.2s ease;
        }}
        .stock-card:hover {{
            transform: translateY(-2px);
            border-color: rgba(59, 130, 246, 0.45);
            box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4), 0 0 12px rgba(59, 130, 246, 0.15);
        }}
        .stock-card-top {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 10px;
        }}
        .stock-card-ticker {{
            font-size: 1.15rem;
            font-weight: 800;
            font-family: 'Inter', sans-serif;
            color: #ffffff;
            letter-spacing: -0.01em;
        }}
        .stock-card-name {{
            font-size: 0.82rem;
            color: var(--text-secondary);
            margin-top: 3px;
            max-width: 190px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}
        .stock-card-right {{
            text-align: right;
            display: flex;
            flex-direction: column;
            align-items: flex-end;
            gap: 4px;
        }}
        .stock-card-price {{
            font-size: 1.08rem;
            font-weight: 700;
            font-family: 'Inter', sans-serif;
            color: #f8fafc;
        }}
        .stock-card-pl-badge {{
            display: inline-flex;
            align-items: center;
            padding: 2px 8px;
            border-radius: 6px;
            font-size: 0.78rem;
            font-weight: 700;
            font-family: 'Inter', sans-serif;
        }}
        .stock-card-quick-bar {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-top: 10px;
            padding-top: 8px;
            border-top: 1px solid rgba(255, 255, 255, 0.05);
            font-size: 0.8rem;
        }}
        .stock-card-expand-icon {{
            font-size: 0.74rem;
            color: var(--text-muted);
            transition: transform 0.25s ease;
        }}
        .stock-card.expanded .stock-card-expand-icon {{
            transform: rotate(180deg);
            color: #60a5fa;
        }}
        .stock-card-accordion {{
            max-height: 0;
            opacity: 0;
            overflow: hidden;
            transition: max-height 0.3s cubic-bezier(0.4, 0, 0.2, 1), opacity 0.25s ease, margin-top 0.25s ease;
        }}
        .stock-card.expanded .stock-card-accordion {{
            max-height: 350px;
            opacity: 1;
            margin-top: 12px;
            padding-top: 12px;
            border-top: 1px dashed rgba(255, 255, 255, 0.08);
        }}
        .accordion-grid {{
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 10px 14px;
        }}
        .accordion-item {{
            display: flex;
            flex-direction: column;
            gap: 2px;
        }}
        .acc-label {{
            font-size: 0.72rem;
            color: var(--text-muted);
        }}
        .acc-val {{
            font-size: 0.88rem;
            font-family: 'Inter', sans-serif;
            color: #f1f5f9;
        }}
    </style>
</head>
<body>
    <div class="container">
        {nav_bar_html('master')}
        <!-- HEADER -->
        <div class="header">
            <div>
                <h1 style="font-size: 2.1rem; font-weight: 800; letter-spacing: -0.5px;">
                    💎 ศูนย์รวมข้อมูลพอร์ตการลงทุน Master Summary
                </h1>
                <p style="color: var(--text-secondary); font-size: 0.95rem; margin-top: 4px;">
                    พอร์ต: <strong style="color: #fff;">{escape(str(data['portfolio_name']))}</strong> | 
                    โบรกเกอร์: <strong style="color: #fff;">{escape(str(data['broker']))}</strong> | 
                    บัญชี: <code>{escape(str(data['account_no']))}</code>
                </p>
            </div>
            <div style="display: flex; flex-direction: column; align-items: flex-end; gap: 8px;">
                <div style="display: flex; gap: 10px; align-items: center; flex-wrap: wrap; justify-content: flex-end;">
                    <span id="kpi-fx-pill" class="meta-pill">⚡ 1 USD = {data['fx_rate']:.2f} THB{fx_badge_html}</span>
                    <a href="https://github.com/Benzthanes/Stock-portfolio/actions/workflows/update_portfolio.yml" target="_blank" style="display: inline-flex; align-items: center; gap: 4px; text-decoration: none; background: rgba(16, 185, 129, 0.15); border: 1px solid rgba(16, 185, 129, 0.35); color: #34d399; padding: 7px 12px; border-radius: 8px; font-size: 0.85rem; font-weight: 600; transition: all 0.2s ease; font-family: inherit;">
                        <span>⚡ สั่งคำนวณสดบน Cloud ↗</span>
                    </a>
                </div>
            </div>
        </div>

        <!-- 4 MAIN HERO KPIS -->
        <div class="grid-4-cols">
            <div class="card" style="border-left: 4px solid var(--blue);">
                <div class="kpi-label" title="Total Net Worth / NAV">มูลค่าพอร์ตรวมสุทธิ</div>
                <div id="kpi-net-worth-thb" class="kpi-value" style="color: #60a5fa; white-space: nowrap;">{money(data['total_net_worth_thb'], 'THB')}</div>
                <div id="kpi-net-worth-usd-sub" class="kpi-subtext">~{money(data['total_net_worth_usd'])} USD (หุ้น + เงินสด)</div>
            </div>
            <div class="card" style="border-left: 4px solid var(--purple);">
                <div class="kpi-label" title="Net Deposited Capital">เงินต้นทุนเติมสุทธิ</div>
                <div class="kpi-value" style="white-space: nowrap;">{money(data['net_injected_capital_thb'], 'THB')}</div>
                <div class="kpi-subtext">จาก KKP Statement ทางการ 100% ({cash_caps['kpi']})</div>
            </div>
            <div class="card" style="border-left: 4px solid {at_color};">
                <div class="kpi-label" title="All-Time Net Profit">กำไรรวมสุทธิของพอร์ต</div>
                <div id="kpi-all-time-profit-thb" class="kpi-value" style="color: {at_color}; white-space: nowrap;">{money(data['all_time_profit_thb'], 'THB', signed=True)}</div>
                <div id="kpi-all-time-roi-sub" class="kpi-subtext" style="color: {at_color}; font-weight: 700;">{pct(data['all_time_roi_pct'], digits=2)} All-Time ROI</div>
            </div>
            <div class="card" style="border-left: 4px solid var(--emerald);">
                <div class="kpi-label" title="Total Idle Cash">เงินสดคงเหลือรวม</div>
                <div id="kpi-total-cash-thb" class="kpi-value" style="white-space: nowrap;">{money(data['total_cash_thb'], 'THB')}</div>
                <div class="kpi-subtext">Dime! Save: {money(data['dime_save_cash_thb'], 'THB')} | Dime! USD: {money(data['dime_usd_cash'])}</div>
            </div>
        </div>

        {concentration_callout_html}

        <!-- SECONDARY METRICS: 3-COLS -->
        <div class="grid-3-cols">
            <div class="card">
                <div class="kpi-label" title="Active Holdings">หุ้นที่กำลังถือครอง</div>
                <div style="font-size: 1.45rem; font-weight: 700;">{len(data['positions'])} บริษัท</div>
                <div style="margin-top: 8px; font-size: 0.9rem; color: var(--text-secondary);">
                    มูลค่าตลาด: <strong id="kpi-stock-market-val-usd">{money(data['stock_market_val_usd'])}</strong> (<span id="kpi-stock-market-val-thb">{money(data['stock_market_val_thb'], 'THB')}</span>)<br>
                    กำไรที่ยังไม่ขาย: <strong id="kpi-stock-unrealized-pl" style="color: {un_color};">{money(data['stock_unrealized_pl_usd'], signed=True)} ({pct(data['stock_unrealized_pl_pct'], digits=2)})</strong>
                </div>
            </div>
            <div class="card">
                <div class="kpi-label" title="Realized P&L">กำไรที่ขายทำกำไรจริง</div>
                <div style="font-size: 1.45rem; font-weight: 700; color: {rz_color}; white-space: nowrap;">{money(data['trades_summary']['total_realized_pl_thb'], 'THB', signed=True)}</div>
                <div style="margin-top: 8px; font-size: 0.9rem; color: var(--text-secondary);">
                    คิดเป็นดอลลาร์: <strong style="color: {rz_color}; white-space: nowrap;">~{money(data['trades_summary']['total_realized_pl_usd'], signed=True)} USD</strong><br>
                    ผลงานเทรด: <strong style="color: #10b981;">{format_win_rate_text(data['trades_summary'].get('winning_trades', 0), data['trades_summary'].get('total_trades', 0), data['trades_summary'].get('win_rate_pct', 0.0))}</strong>
                </div>
            </div>
            <div class="card">
                <div class="kpi-label" title="Dividends">เงินปันผลรับสะสม</div>
                <div style="font-size: 1.45rem; font-weight: 700; color: #10b981; white-space: nowrap;">{money(data['total_dividends_usd'], signed=True)}</div>
                <div style="margin-top: 8px; font-size: 0.9rem; color: var(--text-secondary);">
                    คิดเป็นเงินไทย: <strong style="color: #10b981; white-space: nowrap;">{money(data['total_dividends_thb'], 'THB', signed=True)}</strong> (รับรวม {len(data['dividends_list'])} ครั้ง)<br>
                    ก่อนภาษี {money(data.get('total_dividends_gross_usd', data['total_dividends_usd']))} • หักภาษี ณ ที่จ่าย {money(data.get('total_dividends_tax_usd', 0))}<br>
                    รวมกำไรปิดไม้ + ปันผล: <strong style="color: {rd_color}; white-space: nowrap;">{money(data['total_realized_and_div_thb'], 'THB', signed=True)}</strong>
                </div>
            </div>
        </div>

        {render_asset_allocation_bar(data)}

        {render_wealth_chart_section(data)}

        <!-- SECTION 1: ACTIVE HOLDINGS TABLE & MOBILE CARDS -->
        <div style="margin-bottom: 36px;">
            <div class="section-title">
                <span>📈</span> 1. รายการหุ้นที่กำลังถือครองในพอร์ต (Active Holdings: {len(data.get('positions', []))} ตัว)
                <span class="badge badge-info">ราคาตลาดสดจาก TradingView API</span>
            </div>
            <!-- Desktop Tabular View -->
            <div class="holdings-desktop-table card" style="padding: 0; overflow-x: auto;">
                <table>
                    <thead>
                        <tr>
                            <th>Ticker</th>
                            <th>ชื่อบริษัท</th>
                            <th style="text-align: right;">จำนวนหุ้น</th>
                            <th style="text-align: right;">ต้นทุน ($)</th>
                            <th style="text-align: right;">ราคาตลาด ($)</th>
                            <th style="text-align: right;">มูลค่า ($)</th>
                            <th style="text-align: right;">มูลค่า (฿)</th>
                            <th style="text-align: right;">กำไร ($)</th>
                            <th style="text-align: right;">กำไร (฿)</th>
                            <th style="text-align: right;">% ผลตอบแทน</th>
                            <th style="text-align: right;">สัดส่วน</th>
                        </tr>
                    </thead>
                    <tbody>
                        {holdings_rows}
                    </tbody>
                </table>
            </div>

            <!-- Mobile Modern Stock Cards (< 768px) -->
            <div class="holdings-mobile-cards">
                {holdings_mobile_cards}
            </div>

            <!-- Link to Deep-Dive Health & Catalysts -->
            <div class="card" style="margin-top: 18px; padding: 16px 20px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 14px; background: rgba(59, 130, 246, 0.05); border: 1px solid rgba(59, 130, 246, 0.2);">
                <div style="display: flex; align-items: center; gap: 12px;">
                    <span style="font-size: 1.4rem;">🔭</span>
                    <div>
                        <div style="color: #f8fafc; font-size: 0.95rem; font-weight: 700;">ต้องการอ่านวิสัยทัศน์ ตัวเร่งราคา และบทวิเคราะห์ข่าว AI เชิงลึกรายตัว?</div>
                        <div style="color: var(--text-secondary); font-size: 0.84rem;">ตรวจสุขภาพพอร์ต สัดส่วนกลุ่มธุรกิจ แผน Action Roadmap และปฏิทินงบการเงิน</div>
                    </div>
                </div>
                <a href="portfolio_review.html" style="display: inline-flex; align-items: center; gap: 6px; background: rgba(59, 130, 246, 0.15); border: 1px solid rgba(59, 130, 246, 0.35); color: #60a5fa; padding: 8px 16px; border-radius: 8px; font-size: 0.88rem; font-weight: 600; text-decoration: none; transition: all 0.2s;">
                    <span>ดูรายงานตรวจสุขภาพพอร์ตฉบับเต็ม</span> <span>→</span>
                </a>
            </div>
        </div>

        <!-- LINK TO COMPLETE TRADES LEDGER -->
        <div class="card" style="margin-top: 24px; background: linear-gradient(135deg, rgba(59, 130, 246, 0.08) 0%, rgba(139, 92, 246, 0.08) 100%); border: 1px solid rgba(139, 92, 246, 0.3); padding: 24px; text-align: center;">
            <div style="font-size: 1.2rem; font-weight: 700; color: #fff; margin-bottom: 8px;">
                📑 รายการซื้อขาย เงินปันผล และประวัติเดินบัญชีทั้งหมด
            </div>
            <p style="color: var(--text-secondary); font-size: 0.92rem; margin-bottom: 16px;">
                ตรวจสอบประวัติคำสั่งซื้อ-ขายหุ้น {len(data.get('all_orders', data.get('buy_orders', [])))} ไม้ | ปิดขายทำกำไร {len(data.get('closed_trades', []))} ไม้ | ปันผลรับ {len(data.get('dividends_list', []))} ครั้ง | เดินบัญชี {len(data.get('cash_movements', []))} รายการ
            </p>
            <a href="trades_ledger.html" style="display: inline-flex; align-items: center; gap: 8px; background: #3b82f6; color: #fff; padding: 10px 24px; border-radius: 10px; font-weight: 600; text-decoration: none; transition: background 0.2s;">
                <span>ดูรายการซื้อขายทั้งหมด</span> <span>→</span>
            </a>
        </div>

    </div>
    <script>
    window.addEventListener('DOMContentLoaded', function() {{
        var hash = (window.location.hash || '').replace('#', '');
        if (['ledger', 'transactions', 'trades', 'buys', 'sells', 'divs', 'cash'].indexOf(hash) !== -1) {{
            window.location.replace('trades_ledger.html' + window.location.hash);
        }}
    }});
    </script>
    {get_live_refresh_script(data)}
    {get_chart_modal_component()}
</body>
</html>
"""
    return html


def generate_master_ledger_html(data):
    buy_orders = data.get("buy_orders", [])
    closed_trades = data.get("closed_trades", [])
    dividends_list = data.get("dividends_list", [])
    cash_movements = data.get("cash_movements", [])
    trades_summary = data.get("trades_summary", {})
    fx_rate = data.get("fx_rate")
    fx_source = data.get("fx_source")
    if not fx_rate or not fx_source:
        r, s = resolve_usdthb_with_source(fx_rate)
        fx_rate = fx_rate or r
        fx_source = fx_source or s
    fx_badge_html = _format_fx_badge(fx_source)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    rz_color = "#10b981" if trades_summary.get("total_realized_pl_thb", 0) >= 0 else "#f43f5e"

    total_buys_usd = sum(b.get("amt_usd", 0.0) for b in buy_orders)
    total_buys_thb = sum(b.get("amt_thb", 0.0) for b in buy_orders)

    # 1. Complete Unified Orders History (Buys + Sells)
    all_orders = data.get("all_orders") or build_all_orders(buy_orders, closed_trades)
    sell_orders = [o for o in all_orders if o.get("action") == "SELL"]
    total_sells_usd = sum(s.get("amt_usd", 0.0) for s in sell_orders)

    order_rows = ""
    order_mobile_cards = ""
    for idx, o in enumerate(all_orders):
        is_buy = o.get("action") == "BUY"
        if is_buy:
            action_badge = '<span class="badge" style="background: rgba(16, 185, 129, 0.18); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.4); font-weight: 700; padding: 2px 8px; border-radius: 6px; font-size: 0.8rem; display: inline-block;">🟢 ซื้อ (BUY)</span>'
            m_action_tag = '<span style="background: rgba(16, 185, 129, 0.2); color: #10b981; font-weight: 700; padding: 2px 7px; border-radius: 6px; font-size: 0.74rem;">🟢 ซื้อ</span>'
            m_amt_color = '#fff'
            m_amt_sign = ''
        else:
            action_badge = '<span class="badge" style="background: rgba(244, 63, 94, 0.18); color: #f43f5e; border: 1px solid rgba(244, 63, 94, 0.4); font-weight: 700; padding: 2px 8px; border-radius: 6px; font-size: 0.8rem; display: inline-block;">🔴 ขาย (SELL)</span>'
            m_action_tag = '<span style="background: rgba(244, 63, 94, 0.2); color: #f43f5e; font-weight: 700; padding: 2px 7px; border-radius: 6px; font-size: 0.74rem;">🔴 ขาย</span>'
            m_amt_color = '#10b981'
            m_amt_sign = '+'

        acc_badge = '<span class="badge badge-success">Dime! Save (THB)</span>' if "Save" in o.get("account", "") else '<span class="badge badge-info">Dime! USD</span>'
        type_badge = f'<span class="badge badge-purple">{escape(str(o.get("order_type", "Market")))}</span>' if o.get("order_type") == "Limit" else '<span class="badge badge-neutral">Market</span>'
        fx_val = o.get("fx_rate", 0)
        fx_str = money(fx_val, 'THB') if fx_val > 0 else "-"
        amt_thb_val = o.get("amt_thb", 0)
        thb_str = money(amt_thb_val, 'THB') if amt_thb_val > 0 else "-"
        fn_val = o.get("fn", "")
        fn_html = escape(str(fn_val or "-"))
        slip_path = resolve_slip_relative_path(fn_val)
        if slip_path:
            o_tick = o.get("ticker", "-")
            o_dt = o.get("date", "-")
            o_sh = o.get("shares", 0.0)
            o_pr = o.get("price_usd", 0.0)
            o_amt = o.get("amt_usd", 0.0)
            if is_buy:
                o_info = f"{o_sh:.4f} หุ้น @ {money(o_pr)}"
                slip_html = f'<button type="button" onclick="{_slip_onclick(slip_path, fn_val, o_tick, o_dt, o_info)}" class="slip-badge-btn" title="คลิกเพื่อดูสลิปคำสั่งซื้อ">🧾 {fn_html}</button>'
                m_slip_btn = f'<button type="button" onclick="{_slip_onclick(slip_path, fn_val, o_tick, o_dt, o_info)}" class="slip-badge-btn" style="padding: 2px 8px; font-size: 0.75rem;" title="คลิกเพื่อดูสลิป">🧾 สลิป</button>'
            else:
                o_info = f"ขาย {o_sh:.4f} หุ้น @ {money(o_pr)} • รับเงิน {money(o_amt)}"
                slip_html = f'<button type="button" onclick="{_slip_onclick(slip_path, fn_val, o_tick, o_dt, o_info)}" class="slip-badge-btn" style="border-color: rgba(244,63,94,0.4); color: #fb7185;" title="คลิกเพื่อดูสลิปคำสั่งขาย">🧾 {fn_html}</button>'
                m_slip_btn = f'<button type="button" onclick="{_slip_onclick(slip_path, fn_val, o_tick, o_dt, o_info)}" class="slip-badge-btn" style="border-color: rgba(244,63,94,0.4); color: #fb7185; padding: 2px 8px; font-size: 0.75rem;" title="คลิกเพื่อดูสลิปขาย">🧾 สลิปขาย</button>'
        else:
            slip_html = f'<span style="color: var(--text-muted); font-size: 0.78rem;">{fn_html}</span>'
            m_slip_btn = '<span style="color: var(--text-muted); font-size: 0.74rem;">-</span>'

        o_sh = float(o.get("shares", 0.0))
        o_pr = float(o.get("price_usd", 0.0))
        o_amt = float(o.get("amt_usd", 0.0))
        gross_usd = round(o_sh * o_pr, 2)
        fees_val = o.get("fees_usd")
        if fees_val is not None:
            fees_usd = float(fees_val)
        elif is_buy and o_amt > gross_usd:
            fees_usd = round(o_amt - gross_usd, 2)
        elif (not is_buy) and gross_usd > o_amt:
            fees_usd = round(gross_usd - o_amt, 2)
        else:
            fees_usd = 0.0

        if fees_usd > 0:
            fee_str = f'<span style="color: #fb7185; font-family: \'Inter\', sans-serif; font-weight: 500;">{money(fees_usd)}</span>'
        else:
            fee_str = '<span style="color: var(--text-muted); font-size: 0.78rem;">$0.00</span>'

        gross_str = money(gross_usd)
        net_str = money(o_amt)

        row_action_attr = "BUY" if is_buy else "SELL"
        order_rows += f"""
        <tr data-action="{row_action_attr}">
            <td style="text-align: center; color: var(--text-muted); font-family: 'Inter', sans-serif;">{idx+1:02d}</td>
            <td style="white-space: nowrap; font-size: 0.85rem; color: var(--text-secondary);">{escape(str(o.get('date', '-')))}</td>
            <td style="font-weight: 700; font-family: 'Inter', sans-serif; color: #60a5fa; white-space: nowrap;">{escape(str(o.get('ticker', '-')))}</td>
            <td style="text-align: center; white-space: nowrap;">
                {action_badge}
                <div style="margin-top: 3px;">{type_badge}</div>
            </td>
            <td style="text-align: center; white-space: nowrap;">{acc_badge}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 600; white-space: nowrap;">{o.get('shares', 0):.4f}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{money(o.get('price_usd', 0))}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap; color: #cbd5e1;">{gross_str}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{fee_str}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 700; color: #fff; white-space: nowrap;">{net_str}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{thb_str}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; color: var(--text-muted); white-space: nowrap;">{fx_str}</td>
            <td style="text-align: center; white-space: nowrap;">{slip_html}</td>
        </tr>
        """

        m_thb_row = f'<div style="font-size: 0.72rem; color: var(--text-muted); font-family: \'Inter\';">{thb_str}</div>' if thb_str != '-' else ''
        order_mobile_cards += f"""
        <div class="m-order-card" data-action="{row_action_attr}" style="background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px;">
            <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="display: flex; align-items: center; gap: 7px;">
                    {m_action_tag}
                    <span style="font-size: 1.15rem; font-weight: 800; font-family: 'Inter'; color: #fff;">{escape(str(o.get('ticker', '-')))}</span>
                    {type_badge}
                </div>
                <div style="text-align: right;">
                    <div style="font-size: 1.05rem; font-weight: 700; font-family: 'Inter'; color: {m_amt_color};">{m_amt_sign}{money(o.get('amt_usd', 0))}</div>
                    {m_thb_row}
                </div>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.82rem; color: var(--text-secondary); padding: 2px 0 6px 0; border-bottom: 1px solid rgba(255,255,255,0.04);">
                <div style="font-family: 'Inter'; color: #94a3b8;">{o.get('shares', 0):.4f} หุ้น @ {money(o.get('price_usd', 0))}</div>
                <div>{acc_badge}</div>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.76rem; color: var(--text-muted);">
                <div>มูลค่าหุ้น: <span style="font-family: 'Inter'; color: #cbd5e1;">{gross_str}</span></div>
                <div>ค่าธรรมเนียม: {fee_str}</div>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.76rem; color: var(--text-muted); padding-top: 2px; border-top: 1px solid rgba(255,255,255,0.04);">
                <div>🕒 {escape(str(o.get('date', '-')))}</div>
                <div>{m_slip_btn}</div>
            </div>
        </div>
        """

    # 2. Closed Trades Rows (Multi-tranche expand, sorted newest first by sell datetime)
    def _trade_sell_datetime_key(t):
        s_date = t.get("sell_date")
        if not s_date:
            slips = t.get("sell_slips")
            if slips and isinstance(slips, list) and len(slips) > 0 and slips[0].get("date"):
                s_date = slips[0].get("date")
        if not s_date:
            s_date = legacy_sell_slip(t).get("date")
        if not s_date:
            s_date = t.get("date", "")

        fn_str = str(t.get("sell_slip") or "")
        fn_num = int(re.sub(r"\D", "", fn_str)) if re.sub(r"\D", "", fn_str) else 0
        return (parse_thai_date(s_date), fn_num)

    sorted_closed_trades = sorted(
        closed_trades,
        key=_trade_sell_datetime_key,
        reverse=True
    )
    closed_rows = ""
    closed_mobile_cards = ""
    for idx, t in enumerate(sorted_closed_trades):
        c = "#10b981" if t.get("realized_pl_usd", 0) >= 0 else "#f43f5e"
        tranches = t.get("buy_tranches", [])
        tranche_count = len(tranches)
        trade_id = t.get("id", f"trade_{idx}").replace("-", "_")

        buy_date_str = re.sub(r"\s*\(\d+\s*ไม้\)", "", str(t.get("buy_date", "-")))
        t_ticker = escape(str(t.get("ticker", "")))
        days = t.get("holding_days", "-")
        days_str = f"{days} วัน" if isinstance(days, (int, float)) else str(days)

        display_sell_date = t.get("sell_date")
        if not display_sell_date:
            slips = t.get("sell_slips")
            if slips and isinstance(slips, list) and len(slips) > 0 and slips[0].get("date"):
                display_sell_date = slips[0].get("date")
        if not display_sell_date:
            display_sell_date = legacy_sell_slip(t).get("date")
        if not display_sell_date:
            display_sell_date = t.get("date", "-")

        sell_slips = t.get('sell_slips')
        sell_btns = []
        if sell_slips and isinstance(sell_slips, list):
            for s_idx, sl in enumerate(sell_slips):
                sl_fn = sl.get('file', '') if isinstance(sl, dict) else str(sl)
                sl_path = resolve_slip_relative_path(sl_fn)
                if sl_path:
                    s_tk = t.get("ticker", "")
                    s_sh = sl.get("shares", 0.0) if isinstance(sl, dict) else 0.0
                    s_pr = sl.get("price_usd", 0.0) if isinstance(sl, dict) else 0.0
                    s_net = sl.get("net_usd", 0.0) if isinstance(sl, dict) else 0.0
                    s_dt = str(sl.get("date", display_sell_date) if isinstance(sl, dict) else display_sell_date)
                    s_label = f"สลิป {s_sh:.2f} หุ้น" if s_sh else f"สลิปขาย #{s_idx+1}"
                    s_info = f"ขาย {s_sh:.4f} หุ้น @ {money(s_pr)} • รับเงิน {money(s_net)}" if s_sh else f"ขาย @ {money(s_pr)}"
                    sell_btns.append(f'<button type="button" onclick="{_slip_onclick(sl_path, sl_fn, s_tk, s_dt, s_info)}" class="slip-badge-btn" style="padding: 2px 7px; font-size: 0.74rem;" title="คลิกดูภาพสลิปคำสั่งขาย">🧾 {s_label}</button>')
        elif t.get('sell_slip') or legacy_sell_slip(t).get('fn'):
            sell_fn = t.get('sell_slip') or legacy_sell_slip(t).get('fn')
            sell_path = resolve_slip_relative_path(sell_fn) if sell_fn else ""
            if sell_path:
                s_tk = t.get("ticker", "")
                s_sh = t.get("shares", 0.0)
                s_pr = t.get("sell_price_usd", 0.0)
                s_dt = str(display_sell_date)
                s_info = f"ขาย {s_sh:.4f} หุ้น @ {money(s_pr)} • รับเงิน {money(t.get('net_revenue_usd', 0))}"
                sell_btns.append(f'<button type="button" onclick="{_slip_onclick(sell_path, sell_fn, s_tk, s_dt, s_info)}" class="slip-badge-btn" style="padding: 2px 7px; font-size: 0.74rem;" title="คลิกดูภาพสลิปคำสั่งขาย">🧾 สลิปขาย</button>')

        if sell_btns:
            sell_date_html = f'{escape(str(display_sell_date))}<div style="margin-top: 4px; display: flex; flex-direction: column; gap: 4px; align-items: center;">{" ".join(sell_btns)}</div>'
        else:
            sell_date_html = escape(str(display_sell_date))

        if tranche_count > 1:
            tranche_btn = f'<button onclick="toggleTranche(\'{trade_id}\')" style="background: rgba(139, 92, 246, 0.15); color: #c084fc; border: 1px solid rgba(139, 92, 246, 0.4); border-radius: 6px; padding: 2px 8px; font-size: 0.78rem; font-weight: 600; cursor: pointer; display: inline-flex; align-items: center; gap: 4px;">สะสม {tranche_count} ไม้ <span id="icon-{trade_id}">▼</span></button>'
            m_tranche_btn = f'<button onclick="toggleTranche(\'{trade_id}\')" style="background: rgba(139, 92, 246, 0.15); color: #c084fc; border: 1px solid rgba(139, 92, 246, 0.4); border-radius: 6px; padding: 3px 8px; font-size: 0.74rem; font-weight: 600; cursor: pointer; display: inline-flex; align-items: center; gap: 4px;">สะสม {tranche_count} ไม้ <span id="icon-m-{trade_id}">▼</span></button>'
        else:
            single_fn = tranches[0].get('file') if tranches else None
            single_path = resolve_slip_relative_path(single_fn) if single_fn else ""
            if single_path:
                t_tk = t.get("ticker", "")
                t_sh = t.get("shares", 0.0)
                t_pr = t.get("buy_price_usd", 0.0)
                t_info = f"{t_sh:.4f} หุ้น @ {money(t_pr)}"
                tranche_btn = f'<span class="badge badge-neutral" style="font-size: 0.76rem;">1 ไม้</span> <button type="button" onclick="{_slip_onclick(single_path, single_fn, t_tk, buy_date_str, t_info)}" class="slip-badge-btn" style="padding: 2px 7px; font-size: 0.74rem;" title="คลิกดูภาพสลิปคำสั่งซื้อ">🧾 สลิป</button>'
                m_tranche_btn = f'<button type="button" onclick="{_slip_onclick(single_path, single_fn, t_tk, buy_date_str, t_info)}" class="slip-badge-btn" style="padding: 2px 8px; font-size: 0.74rem;" title="คลิกดูภาพสลิปคำสั่งซื้อ">🧾 สลิปซื้อ</button>'
            else:
                tranche_btn = '<span class="badge badge-neutral" style="font-size: 0.76rem;">1 ไม้</span>'
                m_tranche_btn = ''

        t_gross = t.get('gross_revenue_usd', round(t.get('shares', 0) * t.get('sell_price_usd', 0), 2))
        t_fees = t.get('fees_usd', 0.0)
        if t_fees > 0:
            fee_cell = f'<span style="color: #fb7185; font-family: \'Inter\', sans-serif; font-weight: 500;">{money(t_fees)}</span>'
        else:
            fee_cell = '<span class="badge badge-success" style="font-size: 0.72rem; padding: 2px 6px;">ฟรีคอม</span>'

        closed_rows += f"""
        <tr style="border-bottom: 1px solid var(--border-subtle);">
            <td style="text-align: center; color: var(--text-muted); font-family: 'Inter', sans-serif;">{idx+1:02d}</td>
            <td style="text-align: center; white-space: nowrap;">
                <span class="badge" style="background: rgba(244, 63, 94, 0.18); color: #f43f5e; border: 1px solid rgba(244, 63, 94, 0.4); font-weight: 700; padding: 2px 8px; border-radius: 6px; font-size: 0.8rem; display: inline-block;">🔴 ขาย (SELL)</span>
            </td>
            <td style="white-space: nowrap; font-size: 0.85rem; color: #60a5fa; font-weight: 500;">{escape(buy_date_str)}</td>
            <td style="white-space: nowrap; font-size: 0.85rem; color: var(--text-secondary); text-align: center;">{sell_date_html}</td>
            <td style="text-align: center; font-size: 0.82rem; color: var(--text-muted); white-space: nowrap;">{days_str}</td>
            <td style="font-weight: 700; font-family: 'Inter', sans-serif; font-size: 1.05rem; color: #fff;">{t_ticker}</td>
            <td>
                <div>{escape(str(t.get('name') or '-'))}</div>
                <div style="margin-top: 4px;">{tranche_btn}</div>
            </td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{t.get('shares', 0):.4f}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{money(t.get('buy_price_usd', 0))}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 600; color: #fff; white-space: nowrap;">{money(t.get('sell_price_usd', 0))}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{money(t.get('total_cost_usd', 0))}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap; color: #cbd5e1;">{money(t_gross)}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{fee_cell}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 700; color: #fff; white-space: nowrap;">{money(t.get('net_revenue_usd', 0))}</td>
            <td style="text-align: right; color: {c}; font-family: 'Inter', sans-serif; font-weight: 700; white-space: nowrap;">{money(t.get('realized_pl_usd', 0), signed=True)}</td>
            <td style="text-align: right; color: {c}; font-family: 'Inter', sans-serif; font-weight: 600; white-space: nowrap;">{money(t.get('realized_pl_thb', 0), 'THB', signed=True)}</td>
            <td style="text-align: right; color: {c}; font-family: 'Inter', sans-serif; font-weight: 700; white-space: nowrap;">{pct(t.get('realized_pl_pct', 0), digits=2)}</td>
        </tr>
        """

        m_tranches_html = ""
        if tranches:
            tranche_subrows = ""
            for tr in tranches:
                t_thb_str = money(tr.get('amt_thb', 0), 'THB') if tr.get('amt_thb', 0) > 0 else "-"
                tr_fn = tr.get('file', '')
                tr_path = resolve_slip_relative_path(tr_fn)
                if tr_path:
                    tr_tk = t.get("ticker", "")
                    tr_dt = tr.get("date", "-")
                    tr_num = tr.get("tranche", 1)
                    tr_sh = tr.get("shares", 0.0)
                    tr_pr = tr.get("price_usd", 0.0)
                    tr_info = f"ไม้ที่ {tr_num} • {tr_sh:.4f} หุ้น @ {money(tr_pr)}"
                    slip_col = f'<button type="button" onclick="{_slip_onclick(tr_path, tr_fn, tr_tk, tr_dt, tr_info)}" class="slip-badge-btn" title="คลิกดูภาพสลิปคำสั่งซื้อ">🧾 {escape(str(tr_fn))}</button>'
                    m_tr_slip = f'<button type="button" onclick="{_slip_onclick(tr_path, tr_fn, tr_tk, tr_dt, tr_info)}" class="slip-badge-btn" style="padding: 1px 6px; font-size: 0.70rem;">🧾 สลิป</button>'
                else:
                    slip_col = f'<span style="color: var(--text-muted); font-size: 0.78rem;">{escape(str(tr_fn or "-"))}</span>'
                    m_tr_slip = ''

                tranche_subrows += f"""
                <tr style="background: rgba(0,0,0,0.3); border-bottom: 1px solid rgba(255,255,255,0.04); font-size: 0.82rem;">
                    <td style="text-align: center; color: #c084fc; font-weight: 700; white-space: nowrap;">ไม้ที่ {tr.get('tranche')}</td>
                    <td style="color: #60a5fa; font-family: 'Inter', sans-serif; white-space: nowrap;">{escape(str(tr.get('date')))}</td>
                    <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{tr.get('shares', 0):.4f} หุ้น</td>
                    <td style="text-align: right; font-family: 'Inter', sans-serif; white-space: nowrap;">{money(tr.get('price_usd', 0))}</td>
                    <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 600; color: #fff; white-space: nowrap;">{money(tr.get('amt_usd', 0))}</td>
                    <td style="text-align: right; font-family: 'Inter', sans-serif; color: var(--text-muted); white-space: nowrap;">{t_thb_str}</td>
                    <td style="color: var(--text-secondary);">{escape(str(tr.get('note', '-')))}</td>
                    <td style="text-align: center; white-space: nowrap;">{slip_col}</td>
                </tr>
                """

                m_tranches_html += f"""
                <div style="display: flex; justify-content: space-between; align-items: center; padding: 5px 0; border-bottom: 1px solid rgba(255,255,255,0.04); font-size: 0.74rem;">
                    <div>
                        <span style="color: #c084fc; font-weight: 700;">ไม้ที่ {tr.get('tranche')}:</span>
                        <span style="color: #60a5fa; font-family: 'Inter';">{escape(str(tr.get('date')))}</span>
                        <div style="color: var(--text-muted); font-size: 0.70rem;">{escape(str(tr.get('note', '-')))}</div>
                    </div>
                    <div style="text-align: right;">
                        <div style="font-family: 'Inter'; color: #fff;">{tr.get('shares', 0):.4f} หุ้น @ {money(tr.get('price_usd', 0))} ({money(tr.get('amt_usd', 0))})</div>
                        {m_tr_slip}
                    </div>
                </div>
                """

            closed_rows += f"""
            <tr id="details-{trade_id}" class="tranche-detail-row" style="display: none; background: rgba(139, 92, 246, 0.05);">
                <td colspan="17" style="padding: 12px 18px;">
                    <div style="background: #090e1a; border: 1px solid rgba(139, 92, 246, 0.3); border-radius: 8px; padding: 14px 18px;">
                        <div style="font-size: 0.85rem; font-weight: 700; color: #c084fc; margin-bottom: 10px; display: flex; align-items: center; gap: 8px;">
                            <span>🔍</span> รายละเอียดการเข้าซื้อทีละไม้ของ {t_ticker} (ทั้งหมด {tranche_count} ไม้ | ต้นทุนเฉลี่ย {money(t.get('buy_price_usd', 0))}):
                        </div>
                        <table style="width: 100%; border-collapse: collapse;">
                            <thead>
                                <tr style="border-bottom: 1px solid rgba(255,255,255,0.08); font-size: 0.78rem; color: var(--text-secondary);">
                                    <th style="text-align: center; width: 65px; background: transparent;">ไม้ที่</th>
                                    <th style="background: transparent;">วัน-เวลาที่เข้าซื้อ (Buy Date & Time)</th>
                                    <th style="text-align: right; background: transparent;">จำนวนหุ้น</th>
                                    <th style="text-align: right; background: transparent;">ราคาที่ซื้อ ($)</th>
                                    <th style="text-align: right; background: transparent;">ยอดลงทุน ($)</th>
                                    <th style="text-align: right; background: transparent;">ยอดเงินบาท (THB)</th>
                                    <th style="background: transparent;">หมายเหตุ / กลยุทธ์</th>
                                    <th style="text-align: center; background: transparent;">สลิปอ้างอิง</th>
                                </tr>
                            </thead>
                            <tbody>
                                {tranche_subrows}
                            </tbody>
                        </table>
                    </div>
                </td>
            </tr>
            """

        m_tranche_drawer = f"""
        <div id="details-m-{trade_id}" class="m-tranche-detail" style="display: none; margin-top: 8px; background: rgba(0,0,0,0.35); border: 1px solid rgba(139, 92, 246, 0.25); border-radius: 8px; padding: 10px 12px;">
            <div style="font-size: 0.78rem; font-weight: 700; color: #c084fc; margin-bottom: 6px;">
                🔍 รายละเอียดการเข้าซื้อ {tranche_count} ไม้ (ต้นทุนเฉลี่ย {money(t.get('buy_price_usd', 0))}):
            </div>
            {m_tranches_html}
        </div>
        """ if tranches else ""

        m_sell_btns_html = " ".join(sell_btns) if sell_btns else ""

        t_cost_usd = t.get('total_cost_usd', 0)
        t_cost_thb = t.get('cost_thb', 0)
        t_cost_thb_str = money(t_cost_thb, 'THB') if t_cost_thb > 0 else "-"
        m_fee_info = money(t_fees) if t_fees > 0 else "ฟรีค่าคอม"
        closed_mobile_cards += f"""
        <div class="m-trade-card" style="background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px;">
            <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="display: flex; align-items: center; gap: 6px;">
                    <span class="badge" style="background: rgba(244, 63, 94, 0.18); color: #f43f5e; border: 1px solid rgba(244, 63, 94, 0.4); font-weight: 700; padding: 2px 7px; border-radius: 6px; font-size: 0.72rem;">🔴 ขาย (SELL)</span>
                    <span style="font-size: 1.15rem; font-weight: 800; font-family: 'Inter'; color: #fff;">{t_ticker}</span>
                    <span class="badge badge-neutral" style="font-size: 0.70rem;">{days_str}</span>
                </div>
                <div style="text-align: right;">
                    <div style="font-size: 1.05rem; font-weight: 700; font-family: 'Inter'; color: {c};">{money(t.get('realized_pl_usd', 0), signed=True)}</div>
                    <div style="font-size: 0.74rem; font-weight: 600; color: {c};">{pct(t.get('realized_pl_pct', 0), digits=2)} ({money(t.get('realized_pl_thb', 0), 'THB', signed=True)})</div>
                </div>
            </div>
            <div style="font-size: 0.80rem; color: var(--text-muted);">{escape(str(t.get('name') or '-'))}</div>
            <div style="display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; background: rgba(0,0,0,0.25); padding: 8px 10px; border-radius: 8px; font-size: 0.78rem;">
                <div><span style="color: var(--text-muted);">ซื้อเฉลี่ย:</span> <strong style="font-family: 'Inter'; color: #cbd5e1;">{money(t.get('buy_price_usd', 0))}</strong></div>
                <div><span style="color: var(--text-muted);">ขายจริง:</span> <strong style="font-family: 'Inter'; color: #fff;">{money(t.get('sell_price_usd', 0))}</strong></div>
                <div><span style="color: var(--text-muted);">จำนวน:</span> <span style="font-family: 'Inter';">{t.get('shares', 0):.4f} หุ้น</span></div>
                <div><span style="color: var(--text-muted);">มูลค่าขายรวม:</span> <span style="font-family: 'Inter'; color: #cbd5e1;">{money(t_gross)}</span></div>
                <div><span style="color: var(--text-muted);">ซื้อสุทธิ (฿):</span> <span style="font-family: 'Inter'; color: #94a3b8;">{t_cost_thb_str}</span></div>
                <div><span style="color: var(--text-muted);">ค่าธรรมเนียม:</span> <span style="font-family: 'Inter'; color: #fb7185;">{m_fee_info}</span></div>
                <div style="border-top: 1px solid rgba(255,255,255,0.06); padding-top: 4px;"><span style="color: var(--text-muted);">ซื้อสุทธิ:</span> <strong style="font-family: 'Inter'; color: #38bdf8; font-size: 0.84rem;">{money(t_cost_usd)}</strong></div>
                <div style="border-top: 1px solid rgba(255,255,255,0.06); padding-top: 4px;"><span style="color: var(--text-muted);">รับสุทธิ:</span> <strong style="font-family: 'Inter'; color: #10b981; font-size: 0.84rem;">{money(t.get('net_revenue_usd', 0))}</strong></div>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 0.74rem; border-top: 1px solid rgba(255,255,255,0.05); padding-top: 6px;">
                <div>
                    <div><span style="color: var(--text-muted);">ซื้อ:</span> <span style="color: #60a5fa;">{escape(buy_date_str)}</span></div>
                    <div><span style="color: var(--text-muted);">ขาย:</span> <span style="color: var(--text-secondary);">{escape(str(display_sell_date))}</span></div>
                </div>
                <div style="display: flex; gap: 5px; align-items: center; flex-wrap: wrap; justify-content: flex-end;">
                    {m_tranche_btn}
                    {m_sell_btns_html}
                </div>
            </div>
            {m_tranche_drawer}
        </div>
        """

    # 3. Dividend Rows
    div_rows = ""
    div_mobile_cards = ""
    for d in dividends_list:
        div_gross_usd = d.get('amount_usd', 0)
        div_tax_usd = d.get('withholding_tax_usd', 0.0)
        div_amt_usd = dividend_net_usd(d)
        div_tax_cell = f"-{money(div_tax_usd)}" if div_tax_usd else "-"
        div_tax_mobile = (f'<div style="font-size: 0.7rem; color: var(--text-muted);">ก่อนภาษี {money(div_gross_usd)} • ภาษี {money(div_tax_usd)}</div>'
                          if div_tax_usd else "")
        div_rows += f"""
        <tr>
            <td style="text-align: center; color: var(--text-secondary); white-space: nowrap;">{escape(str(d.get('date', '-')))}</td>
            <td style="font-weight: 700; font-family: 'Inter', sans-serif; white-space: nowrap;">{escape(str(d.get('ticker', '-')))}</td>
            <td>{escape(str(d.get('rate', '-')))}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; color: var(--text-secondary); white-space: nowrap;">{money(div_gross_usd)}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; color: var(--rose); white-space: nowrap;">{div_tax_cell}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 700; color: #10b981; white-space: nowrap;">{money(div_amt_usd, signed=True)}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 600; color: #10b981; white-space: nowrap;">{money(dividend_thb(d, fx_rate), 'THB', signed=True)}</td>
        </tr>
        """
        div_mobile_cards += f"""
        <div style="background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 10px; padding: 10px 14px; display: flex; justify-content: space-between; align-items: center;">
            <div>
                <div style="font-size: 1.05rem; font-weight: 700; color: #fff; font-family: 'Inter';">{escape(str(d.get('ticker', '-')))}</div>
                <div style="font-size: 0.76rem; color: var(--text-muted);">{escape(str(d.get('date', '-')))} • {escape(str(d.get('rate', '-')))}</div>
            </div>
            <div style="text-align: right;">
                <div style="font-size: 1.02rem; font-weight: 700; color: #10b981; font-family: 'Inter';">+{money(div_amt_usd, signed=False)}</div>
                <div style="font-size: 0.74rem; color: #6ee7b7; font-family: 'Inter';">+{money(dividend_thb(d, fx_rate), 'THB', signed=False)}</div>
                {div_tax_mobile}
            </div>
        </div>
        """

    # 4. Cash Movements Rows
    cash_rows = ""
    cash_mobile_cards = ""
    for idx, c in enumerate(cash_movements):
        c_type = c.get("type", "")
        if "ฝากเงิน" in c_type:
            badge = '<span class="badge badge-success" style="font-weight: 600;">💵 ฝากเงินเข้าพอร์ต</span>'
            amt_color = "#10b981"
        elif "ดอกเบี้ย" in c_type:
            badge = '<span class="badge badge-info" style="font-weight: 600;">💰 ดอกเบี้ยรับ</span>'
            amt_color = "#60a5fa"
        elif "โอนเงินออก" in c_type:
            badge = '<span class="badge badge-rose" style="font-weight: 600;">📤 โอนเงินออก</span>'
            amt_color = "#f43f5e"
        elif "แลกเงิน" in c_type:
            badge = '<span class="badge badge-purple" style="font-weight: 600;">💱 แลกเงิน USD</span>'
            amt_color = "#a855f7"
        else:
            badge = '<span class="badge" style="background: rgba(16, 185, 129, 0.15); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.35); font-weight: 600;">🟢 ชำระค่าซื้อหุ้น</span>'
            amt_color = "#f43f5e"

        bal_str = money(c['balance_thb'], 'THB') if "balance_thb" in c else "-"
        ch_str = escape(str(c.get("channel", "Dime! Save")))
        ref_str = escape(str(c.get("ref", "-")))

        cash_rows += f"""
        <tr>
            <td style="text-align: center; color: var(--text-muted); font-family: 'Inter', sans-serif;">{idx+1:02d}</td>
            <td style="white-space: nowrap; font-size: 0.88rem; color: var(--text-secondary);">{escape(str(c.get('date_str', '-')))}</td>
            <td style="white-space: nowrap;">{badge}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 700; color: {amt_color}; white-space: nowrap;">{money(c.get('amount_thb', 0), 'THB', signed=True)}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; color: #fff; white-space: nowrap;">{bal_str}</td>
            <td style="text-align: center; font-family: 'Inter', sans-serif; font-size: 0.82rem; color: var(--text-muted); white-space: nowrap;">{ch_str}</td>
            <td style="text-align: center; font-family: 'Inter', sans-serif; font-size: 0.78rem; color: var(--text-muted); white-space: nowrap;">{ref_str}</td>
        </tr>
        """

        cash_mobile_cards += f"""
        <div style="background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 10px; padding: 10px 14px; display: flex; justify-content: space-between; align-items: center;">
            <div style="display: flex; flex-direction: column; gap: 4px;">
                <div>{badge}</div>
                <div style="font-size: 0.76rem; color: var(--text-muted);">{escape(str(c.get('date_str', '-')))} • {ch_str}</div>
            </div>
            <div style="text-align: right;">
                <div style="font-size: 1.02rem; font-weight: 700; color: {amt_color}; font-family: 'Inter';">{money(c.get('amount_thb', 0), 'THB', signed=True)}</div>
                <div style="font-size: 0.74rem; color: var(--text-muted); font-family: 'Inter';">คงเหลือ: {bal_str}</div>
            </div>
        </div>
        """

    # 5. Personal card spending (Dime! USD debit card), shown in its own tab and not in "all"
    card_spending = data.get("card_spending", [])
    card_total_usd = round(sum(float(c.get("amount_usd", 0)) for c in card_spending), 2)
    card_total_thb = round(sum(float(c.get("amount_thb", 0)) for c in card_spending), 2)
    card_total_foreign = {}
    card_rows = ""
    card_mobile_cards = ""
    for idx, c in enumerate(reversed(card_spending)):
        cur = escape(str(c.get("currency", "")))
        if c.get("amount_foreign") is not None:
            card_total_foreign[cur] = card_total_foreign.get(cur, 0.0) + float(c["amount_foreign"])
            foreign_str = f"{float(c['amount_foreign']):,.0f} {cur}"
        else:
            foreign_str = "-"
        rate_str = f"{float(c['fx_foreign_per_usd']):,.3f}" if c.get("fx_foreign_per_usd") is not None else "-"
        merchant = escape(str(c.get("merchant", "-")))
        date_str = escape(str(c.get("date_str", "-")))
        card_rows += f"""
        <tr>
            <td style="text-align: center; color: var(--text-muted); font-family: 'Inter', sans-serif;">{idx+1:02d}</td>
            <td style="white-space: nowrap; font-size: 0.88rem; color: var(--text-secondary);">{date_str}</td>
            <td style="font-weight: 600; color: #fff;">{merchant}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; color: var(--text-secondary); white-space: nowrap;">{foreign_str}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; color: var(--text-muted); white-space: nowrap;">{rate_str}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; font-weight: 700; color: #f43f5e; white-space: nowrap;">{money(-float(c.get('amount_usd', 0)), signed=True)}</td>
            <td style="text-align: right; font-family: 'Inter', sans-serif; color: #fb7185; white-space: nowrap;">{money(-float(c.get('amount_thb', 0)), 'THB', signed=True)}</td>
            <td style="text-align: center; font-size: 0.82rem; color: var(--text-muted); white-space: nowrap;">{escape(str(c.get('account', 'Dime! USD')))}</td>
        </tr>
        """
        card_mobile_cards += f"""
        <div style="background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 10px; padding: 10px 14px; display: flex; justify-content: space-between; align-items: center; gap: 10px;">
            <div style="min-width: 0;">
                <div style="font-size: 0.95rem; font-weight: 700; color: #fff; overflow-wrap: anywhere;">{merchant}</div>
                <div style="font-size: 0.76rem; color: var(--text-muted);">{date_str} • {foreign_str}</div>
            </div>
            <div style="text-align: right; flex-shrink: 0;">
                <div style="font-size: 1.02rem; font-weight: 700; color: #f43f5e; font-family: 'Inter';">{money(-float(c.get('amount_usd', 0)), signed=True)}</div>
                <div style="font-size: 0.74rem; color: #fb7185; font-family: 'Inter';">{money(-float(c.get('amount_thb', 0)), 'THB', signed=True)}</div>
            </div>
        </div>
        """
    card_foreign_str = " + ".join(f"{v:,.0f} {k}" for k, v in card_total_foreign.items()) or "-"
    card_fx_label = f"{float(card_spending[0].get('fx_rate', 0)):.2f}" if card_spending else "-"
    if not card_spending:
        card_rows = '<tr><td colspan="8" style="text-align: center; color: var(--text-muted); padding: 24px;">ยังไม่มีรายการใช้จ่ายผ่านบัตร</td></tr>'

    total_records = len(all_orders) + len(closed_trades) + len(dividends_list) + len(cash_movements)
    cash_caps = cash_flow_captions(cash_movements)
    gross_deposits = data.get('gross_deposits_thb', data.get('gross_promptpay_deposits_thb', 0.0))
    transfer_out = data.get('transfer_out_thb', 0.0)
    dime_save_cash = data.get('dime_save_cash_thb', 0.0)

    html = f"""<!DOCTYPE html>
<html lang="th">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>รายการซื้อขายและเดินบัญชีทั้งหมด - {escape(str(data.get('portfolio_name', 'Portfolio')))}</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=Prompt:wght@300;400;500;600;700&display=swap" rel="stylesheet">
    <style>
        :root {{
            --bg-body: #070b14;
            --bg-card: #0d1527;
            --bg-card-subtle: #111c34;
            --border-color: rgba(255, 255, 255, 0.08);
            --border-subtle: rgba(255, 255, 255, 0.04);
            --text-main: #f8fafc;
            --text-secondary: #94a3b8;
            --text-muted: #64748b;
            --emerald: #10b981;
            --rose: #f43f5e;
            --blue: #3b82f6;
            --amber: #f59e0b;
            --purple: #8b5cf6;
            --radius-sm: 8px;
            --radius-md: 14px;
            --radius-lg: 18px;
        }}
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            font-family: 'Prompt', 'Inter', sans-serif;
            background-color: var(--bg-body);
            color: var(--text-main);
            line-height: 1.6;
            padding: 24px;
            min-height: 100vh;
        }}
        .container {{ max-width: 1480px; margin: 0 auto; }}
        .header {{
            display: flex; justify-content: space-between; align-items: center;
            flex-wrap: wrap; gap: 16px; margin-bottom: 24px; padding-bottom: 20px;
            border-bottom: 1px solid var(--border-color);
        }}
        .meta-pill {{
            background: var(--bg-card); padding: 8px 16px; border-radius: var(--radius-sm);
            border: 1px solid var(--border-color); font-size: 0.88rem; color: var(--text-secondary);
        }}
        .grid-4-cols {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 18px; margin-bottom: 24px; }}
        .card {{
            background: var(--bg-card); border: 1px solid var(--border-color);
            border-radius: var(--radius-md); padding: 24px;
        }}
        .kpi-label {{ font-size: 0.82rem; color: var(--text-secondary); text-transform: uppercase; margin-bottom: 8px; letter-spacing: 0.5px; }}
        .kpi-value {{ font-size: 1.95rem; font-weight: 700; font-family: 'Inter', sans-serif; }}
        .kpi-subtext {{ font-size: 0.88rem; color: var(--text-muted); margin-top: 6px; }}
        .section-title {{
            font-size: 1.25rem; font-weight: 700; margin-bottom: 16px;
            display: flex; align-items: center; gap: 10px;
        }}
        .table-container {{
            overflow-x: auto;
            border-radius: var(--radius-md);
            border: 1px solid var(--border-color);
            background: var(--bg-card);
        }}
        table {{
            width: 100%; border-collapse: collapse; font-size: 0.90rem;
        }}
        th {{
            background: #0f192e; color: var(--text-secondary);
            padding: 12px 14px; text-align: left; font-weight: 600;
            border-bottom: 1px solid var(--border-color);
            position: sticky; top: 0; z-index: 10;
        }}
        td {{
            padding: 12px 14px; border-bottom: 1px solid var(--border-subtle);
        }}
        tr:hover td {{
            background: rgba(255, 255, 255, 0.02);
        }}
        .badge {{
            padding: 4px 10px; border-radius: 6px; font-size: 0.8rem; font-weight: 600; display: inline-block;
        }}
        .badge-success {{ background: rgba(16, 185, 129, 0.15); color: var(--emerald); }}
        .badge-rose {{ background: rgba(244, 63, 94, 0.15); color: var(--rose); }}
        .badge-info {{ background: rgba(59, 130, 246, 0.15); color: var(--blue); }}
        .badge-purple {{ background: rgba(139, 92, 246, 0.15); color: var(--purple); }}
        .badge-amber {{ background: rgba(245, 158, 11, 0.15); color: var(--amber); border: 1px solid rgba(245, 158, 11, 0.3); }}
        .badge-neutral {{ background: rgba(255, 255, 255, 0.08); color: var(--text-secondary); }}
        .ctrl-btn {{
            background: rgba(255, 255, 255, 0.05);
            border: 1px solid var(--border-color);
            border-radius: 6px;
            color: var(--text-secondary);
            font-family: 'Prompt', 'Inter', sans-serif;
            font-size: 0.82rem;
            padding: 4px 12px;
            cursor: pointer;
            transition: all 0.15s ease;
        }}
        .ctrl-btn:hover {{
            background: rgba(255, 255, 255, 0.1);
            color: #fff;
        }}
        .ctrl-btn.active {{
            background: rgba(59, 130, 246, 0.2);
            border-color: #3b82f6;
            color: #60a5fa;
            font-weight: 600;
        }}
        .sub-tab-bar {{
            display: flex;
            gap: 8px;
            margin-bottom: 24px;
            flex-wrap: wrap;
        }}
        .sub-tab-btn {{
            padding: 8px 16px;
            background: rgba(255, 255, 255, 0.03);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            color: var(--text-secondary);
            font-family: 'Prompt', 'Inter', -apple-system, sans-serif;
            font-size: 0.88rem;
            font-weight: 500;
            cursor: pointer;
            transition: all 0.15s ease;
        }}
        .sub-tab-btn:hover {{
            color: #fff;
            background: rgba(255, 255, 255, 0.08);
        }}
        .sub-tab-btn.active {{
            background: rgba(139, 92, 246, 0.2);
            border-color: #8b5cf6;
            color: #c084fc;
            font-weight: 600;
        }}
        .mobile-view {{
            display: none;
        }}
        @media (max-width: 768px) {{
            body {{
                padding: 12px 10px !important;
            }}
            .header {{
                margin-bottom: 16px !important;
                padding-bottom: 14px !important;
            }}
            .header h1 {{
                font-size: 1.45rem !important;
            }}
            .grid-4-cols {{
                grid-template-columns: repeat(2, 1fr) !important;
                gap: 8px !important;
                margin-bottom: 16px !important;
            }}
            .card {{
                padding: 14px !important;
                border-radius: var(--radius-sm) !important;
            }}
            .kpi-label {{
                font-size: 0.72rem !important;
                margin-bottom: 4px !important;
            }}
            .kpi-value {{
                font-size: 1.25rem !important;
            }}
            .kpi-subtext {{
                font-size: 0.74rem !important;
                margin-top: 4px !important;
            }}
            .sub-tab-bar {{
                flex-wrap: nowrap !important;
                overflow-x: auto !important;
                -webkit-overflow-scrolling: touch !important;
                padding-bottom: 6px !important;
                margin-bottom: 16px !important;
                gap: 6px !important;
            }}
            .sub-tab-btn {{
                white-space: nowrap !important;
                padding: 6px 12px !important;
                font-size: 0.80rem !important;
            }}
            .section-title {{
                font-size: 1.05rem !important;
                margin-bottom: 12px !important;
            }}
            .desktop-view {{
                display: none !important;
            }}
            .mobile-view {{
                display: flex !important;
                flex-direction: column;
                gap: 10px;
            }}
            .meta-pill {{
                font-size: 0.76rem !important;
                padding: 4px 10px !important;
            }}
        }}
    </style>
</head>
<body>
    <div class="container">
        {nav_bar_html('ledger')}

        <!-- HEADER -->
        <div class="header">
            <div>
                <h1 style="font-size: 2.1rem; font-weight: 800; letter-spacing: -0.5px;">
                    📑 รายการซื้อขายและเดินบัญชีทั้งหมด
                </h1>
                <p style="color: var(--text-secondary); font-size: 0.95rem; margin-top: 4px;">
                    พอร์ต: <strong style="color: #fff;">{escape(str(data.get('portfolio_name', 'ไม่รวยก็ซวยอ่ะค้าบ')))}</strong> | บันทึกประวัติคำสั่งซื้อ ปิดขายทำกำไร เงินปันผล และการเดินบัญชีครบวงจร
                </p>
            </div>
            <div style="display: flex; gap: 10px; align-items: center; flex-wrap: wrap;">
                <button onclick="toggleAllTranches()" style="background: rgba(139, 92, 246, 0.15); border: 1px solid rgba(139, 92, 246, 0.4); color: #c084fc; padding: 8px 16px; border-radius: 8px; font-size: 0.88rem; font-weight: 600; cursor: pointer; display: flex; align-items: center; gap: 6px;">
                    <span>🔍</span> <span id="toggleAllBtnText">คลี่ดูรายละเอียดทุกไม้ (Expand All)</span>
                </button>
                <span class="meta-pill">⚡ 1 USD = {fx_rate:.2f} THB{fx_badge_html}</span>
                <span class="meta-pill">🕒 ข้อมูล ณ: {now_str}</span>
            </div>
        </div>

        <!-- TRANSACTIONS KPI OVERVIEW (4-COLS) -->
        <div class="grid-4-cols">
            <div class="card">
                <div class="kpi-label" title="Net Capital">เงินต้นฝากสะสมสุทธิ</div>
                <div class="kpi-value" style="color: #60a5fa; white-space: nowrap;">{money(data.get('net_injected_capital_thb', 0), 'THB')}</div>
                <div class="kpi-subtext">ฝากรวม {money(gross_deposits, 'THB')} (โอนออก {money(-abs(transfer_out), 'THB')})</div>
            </div>
            <div class="card">
                <div class="kpi-label" title="Total Orders">ประวัติคำสั่งซื้อ-ขาย</div>
                <div class="kpi-value" style="color: #38bdf8; white-space: nowrap;">{len(all_orders)} ไม้</div>
                <div class="kpi-subtext">🟢 ซื้อ {len(buy_orders)} ไม้ ({money(total_buys_usd)}) • 🔴 ขาย {len(sell_orders)} ไม้ ({money(total_sells_usd)})</div>
            </div>
            <div class="card">
                <div class="kpi-label" title="Realized P&L">กำไรปิดรอบที่ขายแล้ว</div>
                <div class="kpi-value" style="color: {rz_color}; white-space: nowrap;">{money(trades_summary.get('total_realized_pl_thb', 0), 'THB', signed=True)}</div>
                <div class="kpi-subtext">~{money(trades_summary.get('total_realized_pl_usd', 0), signed=True)} USD • {format_win_rate_text(trades_summary.get('winning_trades', 0), trades_summary.get('total_trades', 0), trades_summary.get('win_rate_pct', 0))}</div>
            </div>
            <div class="card">
                <div class="kpi-label" title="Dividends">เงินปันผลรับสะสม</div>
                <div class="kpi-value" style="color: #10b981; white-space: nowrap;">{money(data.get('total_dividends_thb', 0), 'THB', signed=True)}</div>
                <div class="kpi-subtext">รับสุทธิ {money(data.get('total_dividends_usd', 0), signed=True)} USD ({len(dividends_list)} ครั้ง) • หักภาษี {money(data.get('total_dividends_tax_usd', 0))}</div>
            </div>
        </div>

        <!-- SUB-TAB BAR -->
        <div class="sub-tab-bar">
            <button id="btn-sub-all" class="sub-tab-btn active" onclick="switchSubTab('all')">ทั้งหมด ({total_records})</button>
            <button id="btn-sub-orders" class="sub-tab-btn" onclick="switchSubTab('orders')">📋 คำสั่งซื้อ-ขาย ({len(all_orders)})</button>
            <button id="btn-sub-sells" class="sub-tab-btn" onclick="switchSubTab('sells')">🏆 กำไรปิดรอบ ({len(closed_trades)})</button>
            <button id="btn-sub-divs" class="sub-tab-btn" onclick="switchSubTab('divs')">💵 เงินปันผล ({len(dividends_list)})</button>
            <button id="btn-sub-cash" class="sub-tab-btn" onclick="switchSubTab('cash')">🏦 เติมเงิน & เดินบัญชี ({len(cash_movements)})</button>
            <button id="btn-sub-card" class="sub-tab-btn" onclick="switchSubTab('card')">💳 FCD / บัตรไดม์เนิน ({len(card_spending)})</button>
        </div>

        <!-- SECTION 1: UNIFIED COMPLETE ORDERS HISTORY -->
        <div id="section-orders" class="sub-section" style="margin-bottom: 36px;">
            <div class="section-title" style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;">
                <div>
                    <span>📋</span> 1. ประวัติคำสั่งซื้อ-ขายหุ้นทั้งหมด (Complete Orders History: {len(all_orders)} ไม้)
                    <span class="badge" style="background: rgba(16, 185, 129, 0.2); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.4); font-weight: 700;">🟢 ซื้อ {len(buy_orders)} ไม้</span>
                    <span class="badge" style="background: rgba(244, 63, 94, 0.2); color: #fb7185; border: 1px solid rgba(244, 63, 94, 0.4); font-weight: 700;">🔴 ขาย {len(sell_orders)} ไม้</span>
                    <span class="badge badge-info">รวมทั้งซื้อและขายในตารางเดียว ไม่ต้องแยก เรียงตามวันเวลาจริง</span>
                </div>
                <div style="display: flex; gap: 8px; align-items: center;">
                    <button type="button" class="ctrl-btn active" id="btn-filter-all" onclick="filterOrderAction('ALL')">ทั้งหมด ({len(all_orders)})</button>
                    <button type="button" class="ctrl-btn" id="btn-filter-buy" onclick="filterOrderAction('BUY')">🟢 ซื้อ ({len(buy_orders)})</button>
                    <button type="button" class="ctrl-btn" id="btn-filter-sell" onclick="filterOrderAction('SELL')">🔴 ขาย ({len(sell_orders)})</button>
                </div>
            </div>
            <div class="desktop-view table-container">
                <table>
                    <thead>
                        <tr>
                            <th style="text-align: center; width: 45px;">#</th>
                            <th>วัน-เวลาสำเร็จ</th>
                            <th>Ticker</th>
                            <th style="text-align: center; width: 130px;">คำสั่ง / ประเภท</th>
                            <th style="text-align: center;">บัญชีที่ชำระ</th>
                            <th style="text-align: right;">จำนวนหุ้น</th>
                            <th style="text-align: right;">ราคาที่ได้จริง ($)</th>
                            <th style="text-align: right;" title="มูลค่าหุ้นจริง = จำนวนหุ้น x ราคาที่ได้จริง">มูลค่าหุ้น ($)</th>
                            <th style="text-align: right;" title="ค่าคอมมิชชันและภาษี">ค่าธรรมเนียม ($)</th>
                            <th style="text-align: right;" title="ยอดชำระจริง (ซื้อ) หรือเงินรับจริง (ขาย)">ยอดสุทธิ ($)</th>
                            <th style="text-align: right;">ยอดเงิน (฿)</th>
                            <th style="text-align: right;">FX Rate</th>
                            <th style="text-align: center;">สลิปอ้างอิง</th>
                        </tr>
                    </thead>
                    <tbody id="orders-tbody">
                        {order_rows}
                    </tbody>
                </table>
            </div>
            <div class="mobile-view" id="orders-mobile-list">
                {order_mobile_cards}
            </div>
        </div>

        <!-- SECTION 2: CLOSED TRADES TABLE -->
        <div id="section-sells" class="sub-section" style="margin-bottom: 36px;">
            <div class="section-title" style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;">
                <div>
                    <span>🔴</span> 2. ประวัติคำสั่งขายปิดรอบทำกำไร (Closed Sell Trades: {len(closed_trades)} ไม้)
                    <span class="badge" style="background: rgba(244, 63, 94, 0.2); color: #fb7185; border: 1px solid rgba(244, 63, 94, 0.4); font-weight: 700;">🔴 คำสั่งฝั่งขาย (SELL)</span>
                    <span class="badge badge-success">{format_win_rate_text(trades_summary.get('winning_trades', 0), trades_summary.get('total_trades', 0), trades_summary.get('win_rate_pct', 0))} (กำไรสะสม {money(trades_summary.get('total_realized_pl_thb', 0), 'THB', signed=True)})</span>
                </div>
            </div>
            <div class="desktop-view card" style="padding: 0; overflow-x: auto;">
                <table>
                    <thead>
                        <tr>
                            <th style="text-align: center; width: 45px;">#</th>
                            <th style="text-align: center; width: 110px;">คำสั่ง</th>
                            <th>วันที่ซื้อ (Buy Date)</th>
                            <th style="text-align: center;">วันที่ขาย</th>
                            <th style="text-align: center;">ระยะถือ</th>
                            <th>Ticker</th>
                            <th>ชื่อหุ้น / ไม้สะสม</th>
                            <th style="text-align: right;">จำนวนหุ้น</th>
                            <th style="text-align: right;">ราคาซื้อเฉลี่ย</th>
                            <th style="text-align: right;">ราคาขายจริง</th>
                            <th style="text-align: right;" title="ต้นทุนซื้อสุทธิรวมทั้งหมด">ซื้อสุทธิ ($)</th>
                            <th style="text-align: right;" title="มูลค่าขายรวมก่อนหักค่าธรรมเนียม = หุ้น x ราคาขาย">มูลค่าขายรวม ($)</th>
                            <th style="text-align: right;" title="ค่าคอมมิชชันและค่าธรรมเนียมตลาด">ค่าธรรมเนียม ($)</th>
                            <th style="text-align: right;" title="เงินรับสุทธิหลังหักค่าธรรมเนียม">รับสุทธิ ($)</th>
                            <th style="text-align: right;">กำไร ($)</th>
                            <th style="text-align: right;">กำไร (฿)</th>
                            <th style="text-align: right;">% ผลตอบแทน</th>
                        </tr>
                    </thead>
                    <tbody>
                        {closed_rows}
                    </tbody>
                </table>
            </div>
            <div class="mobile-view">
                {closed_mobile_cards}
            </div>
        </div>

        <!-- SECTION 3: DIVIDEND STREAM -->
        <div id="section-divs" class="sub-section" style="margin-bottom: 36px;">
            <div class="section-title">
                <span>💵</span> 3. ประวัติเงินปันผลรับสะสม (Dividends Received: {len(dividends_list)} ครั้ง)
                <span class="badge badge-success">รับสุทธิ {money(data.get('total_dividends_usd', 0), signed=True)} (~{money(data.get('total_dividends_thb', 0), 'THB')}) หลังหักภาษี {money(data.get('total_dividends_tax_usd', 0))}</span>
            </div>
            <div class="desktop-view card" style="padding: 0; overflow-x: auto;">
                <table>
                    <thead>
                        <tr>
                            <th style="text-align: center;">วันที่รับเงิน</th>
                            <th>Ticker</th>
                            <th>อัตราปันผลต่อหุ้น</th>
                            <th style="text-align: right;">ก่อนภาษี ($)</th>
                            <th style="text-align: right;">ภาษีหัก ณ ที่จ่าย ($)</th>
                            <th style="text-align: right;">รับสุทธิ ($)</th>
                            <th style="text-align: right;">รับสุทธิ (฿)</th>
                        </tr>
                    </thead>
                    <tbody>
                        {div_rows}
                    </tbody>
                </table>
            </div>
            <div class="mobile-view">
                {div_mobile_cards}
            </div>
        </div>

        <!-- SECTION 4: CAPITAL & CASH MOVEMENTS STATEMENT -->
        <div id="section-cash" class="sub-section" style="margin-bottom: 36px;">
            <div class="section-title">
                <span>🏦</span> 4. ข้อมูลการเติมเงินและการเคลื่อนไหวเงินสดในบัญชี (Complete Cash Flow & Deposit Ledger: {len(cash_movements)} รายการ)
                <span class="badge badge-info">KKP Official Statement & สลิป Dime! Save ตั้งแต่วันเปิดบัญชี 2 ก.พ. 69</span>
            </div>
            <!-- STATEMENT OVERVIEW CARDS -->
            <div class="card" style="margin-bottom: 20px;">
                <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; font-size: 0.95rem;">
                    <div>
                        <div style="color: var(--text-secondary); margin-bottom: 4px;">ยอดโอนเข้าจากต่างธนาคารรวม (PromptPay):</div>
                        <div style="font-size: 1.25rem; font-weight: 700; color: #fff;">{money(gross_deposits, 'THB')}</div>
                        <div style="color: var(--text-muted); font-size: 0.85rem;">{escape(cash_caps['deposits'])}</div>
                    </div>
                    <div>
                        <div style="color: var(--text-secondary); margin-bottom: 4px;">ยอดโอนเงินกลับออกไปต่างธนาคาร:</div>
                        <div style="font-size: 1.25rem; font-weight: 700; color: var(--rose);">{money(-abs(transfer_out), 'THB')}</div>
                        <div style="color: var(--text-muted); font-size: 0.85rem;">{escape(cash_caps['withdrawals'])}</div>
                    </div>
                    <div>
                        <div style="color: var(--text-secondary); margin-bottom: 4px;">ยอดเงินต้นสุทธิที่คงอยู่ใน Dime!:</div>
                        <div style="font-size: 1.25rem; font-weight: 700; color: #60a5fa;">{money(data.get('net_injected_capital_thb', 0), 'THB')}</div>
                        <div style="color: var(--text-muted); font-size: 0.85rem;">(ใช้เป็นฐานคำนวณผลตอบแทนรวมจริง 100%)</div>
                    </div>
                    <div>
                        <div style="color: var(--text-secondary); margin-bottom: 4px;">เงินสดคงเหลือในบัญชี Dime! Save:</div>
                        <div style="font-size: 1.25rem; font-weight: 700; color: var(--emerald);">{money(dime_save_cash, 'THB')}</div>
                        <div style="color: var(--text-muted); font-size: 0.85rem;">{escape(cash_caps['save_note'])}</div>
                    </div>
                </div>
            </div>

            <!-- DETAILED CASH MOVEMENTS TABLE -->
            <div class="desktop-view table-container">
                <table>
                    <thead>
                        <tr>
                            <th style="text-align: center; width: 45px;">#</th>
                            <th>วัน-เวลาที่ทำรายการ</th>
                            <th>ประเภทรายการ</th>
                            <th style="text-align: right;">จำนวนเงิน (บาท)</th>
                            <th style="text-align: right;">ยอดเงินคงเหลือ</th>
                            <th style="text-align: center;">ช่องทาง</th>
                            <th style="text-align: center;">แหล่งอ้างอิง</th>
                        </tr>
                    </thead>
                    <tbody>
                        {cash_rows}
                    </tbody>
                </table>
            </div>
            <div class="mobile-view">
                {cash_mobile_cards}
            </div>
        </div>

        <!-- SECTION 5: PERSONAL CARD SPENDING (separate tab, not part of "all") -->
        <div id="section-card" class="sub-section" style="margin-bottom: 36px; display: none;">
            <div class="section-title">
                <span>💳</span> 5. ค่าใช้จ่ายส่วนตัวผ่านบัตรไดม์เนิน (FCD / Card Spending: {len(card_spending)} รายการ)
                <span class="badge badge-rose">ตัดจาก Dime! USD และหักออกจากเงินต้นสุทธิ ไม่นับเป็นขาดทุนของพอร์ต</span>
            </div>
            <div class="card" style="margin-bottom: 20px;">
                <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; font-size: 0.95rem;">
                    <div>
                        <div style="color: var(--text-secondary); margin-bottom: 4px;">ยอดใช้จ่ายรวม (USD):</div>
                        <div style="font-size: 1.25rem; font-weight: 700; color: var(--rose);">{money(-card_total_usd, signed=True)}</div>
                    </div>
                    <div>
                        <div style="color: var(--text-secondary); margin-bottom: 4px;">ยอดสกุลเงินต่างประเทศ:</div>
                        <div style="font-size: 1.25rem; font-weight: 700; color: #fff;">{card_foreign_str}</div>
                    </div>
                    <div>
                        <div style="color: var(--text-secondary); margin-bottom: 4px;">หักออกจากเงินต้นสุทธิ (บาท):</div>
                        <div style="font-size: 1.25rem; font-weight: 700; color: #fb7185;">{money(-card_total_thb, 'THB', signed=True)}</div>
                        <div style="color: var(--text-muted); font-size: 0.85rem;">(คิดที่เรท {card_fx_label} บาท/USD)</div>
                    </div>
                </div>
            </div>
            <div class="desktop-view table-container">
                <table>
                    <thead>
                        <tr>
                            <th style="text-align: center; width: 45px;">#</th>
                            <th>วัน-เวลา</th>
                            <th>ร้านค้า</th>
                            <th style="text-align: right;">ยอดสกุลท้องถิ่น</th>
                            <th style="text-align: right;" title="สกุลท้องถิ่นต่อ 1 USD ตามหน้าบัตร">เรทต่อ 1 USD</th>
                            <th style="text-align: right;">ตัดเงิน ($)</th>
                            <th style="text-align: right;">เทียบบาท (฿)</th>
                            <th style="text-align: center;">บัญชีที่ตัด</th>
                        </tr>
                    </thead>
                    <tbody>
                        {card_rows}
                    </tbody>
                </table>
            </div>
            <div class="mobile-view">
                {card_mobile_cards}
            </div>
        </div>

    </div>
    <script>
    function toggleTranche(id) {{
        var row = document.getElementById('details-' + id);
        var icon = document.getElementById('icon-' + id);
        var mRow = document.getElementById('details-m-' + id);
        var mIcon = document.getElementById('icon-m-' + id);
        if (row) {{
            if (row.style.display === 'none' || row.style.display === '') {{
                row.style.display = 'table-row';
                if (icon) icon.innerHTML = '▲';
            }} else {{
                row.style.display = 'none';
                if (icon) icon.innerHTML = '▼';
            }}
        }}
        if (mRow) {{
            if (mRow.style.display === 'none' || mRow.style.display === '') {{
                mRow.style.display = 'block';
                if (mIcon) mIcon.innerHTML = '▲';
            }} else {{
                mRow.style.display = 'none';
                if (mIcon) mIcon.innerHTML = '▼';
            }}
        }}
    }}

    var allExpanded = false;
    function toggleAllTranches() {{
        var rows = document.querySelectorAll('.tranche-detail-row');
        var mRows = document.querySelectorAll('.m-tranche-detail');
        var btnText = document.getElementById('toggleAllBtnText');
        allExpanded = !allExpanded;
        rows.forEach(function(row) {{
            row.style.display = allExpanded ? 'table-row' : 'none';
            var id = row.id.replace('details-', '');
            var icon = document.getElementById('icon-' + id);
            if (icon) icon.innerHTML = allExpanded ? '▲' : '▼';
        }});
        mRows.forEach(function(mrow) {{
            mrow.style.display = allExpanded ? 'block' : 'none';
            var mid = mrow.id.replace('details-m-', '');
            var micon = document.getElementById('icon-m-' + mid);
            if (micon) micon.innerHTML = allExpanded ? '▲' : '▼';
        }});
        if (btnText) {{
            btnText.innerText = allExpanded ? 'หุบรายละเอียดทุกไม้ (Collapse All)' : 'คลี่ดูรายละเอียดทุกไม้ (Expand All)';
        }}
    }}

    function filterOrderAction(act) {{
        document.querySelectorAll('#btn-filter-all, #btn-filter-buy, #btn-filter-sell').forEach(function(b) {{
            b.classList.remove('active');
        }});
        var targetId = 'btn-filter-' + (act === 'ALL' ? 'all' : (act === 'BUY' ? 'buy' : 'sell'));
        var btn = document.getElementById(targetId);
        if (btn) btn.classList.add('active');
        document.querySelectorAll('#orders-tbody tr').forEach(function(row) {{
            var rowAct = row.getAttribute('data-action');
            if (act === 'ALL' || rowAct === act) {{
                row.style.display = '';
            }} else {{
                row.style.display = 'none';
            }}
        }});
        document.querySelectorAll('#orders-mobile-list .m-order-card').forEach(function(card) {{
            var cardAct = card.getAttribute('data-action');
            if (act === 'ALL' || cardAct === act) {{
                card.style.display = 'flex';
            }} else {{
                card.style.display = 'none';
            }}
        }});
    }}

    function switchSubTab(subName) {{
        document.querySelectorAll('.sub-tab-btn').forEach(function(b) {{ b.classList.remove('active'); }});
        var btn = document.getElementById('btn-sub-' + subName);
        if (btn) btn.classList.add('active');
        var sections = ['orders', 'sells', 'divs', 'cash', 'card'];
        sections.forEach(function(s) {{
            var el = document.getElementById('section-' + s);
            if (el) {{
                var inAll = subName === 'all' && s !== 'card';
                el.style.display = (inAll || subName === s || (subName === 'buys' && s === 'orders')) ? 'block' : 'none';
            }}
        }});
        if (window.history && window.history.replaceState) {{
            window.history.replaceState(null, null, '#' + subName);
        }}
    }}

    window.addEventListener('DOMContentLoaded', function() {{
        var hash = (window.location.hash || '').replace('#', '');
        if (['orders', 'buys', 'sells', 'divs', 'cash', 'card', 'all'].indexOf(hash) !== -1) {{
            switchSubTab(hash === 'buys' ? 'orders' : hash);
        }}
    }});
    </script>
    {get_chart_modal_component()}
    {get_slip_modal_component()}
</body>
</html>
"""
    return html


def main():
    print("Generating Unified Master Dashboard & Complete Ledger...", file=sys.stderr)
    data = generate_master_dashboard_data()

    # Save to reports/portfolio_master.html
    out_path = Path("reports/portfolio_master.html")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    html_content = generate_master_dashboard_html(data)
    out_path.write_text(html_content, encoding="utf-8")

    # Save to reports/trades_ledger.html (Complete Trading & Cash Ledger)
    trades_path = Path("reports/trades_ledger.html")
    trades_path.parent.mkdir(parents=True, exist_ok=True)
    trades_content = generate_master_ledger_html(data)
    trades_path.write_text(trades_content, encoding="utf-8")

    # Save JSON summary
    json_path = Path("data/account_summary.json")
    _atomic_write_many([(json_path, json.dumps(data, indent=2, ensure_ascii=False))])

    print_master_summary(data, out_path, json_path)


def print_master_summary(data, html_path, json_path):
    ts = data['trades_summary']
    print("==========================================================================")
    print("         MASTER WEALTH & PORTFOLIO SUMMARY (DIME! & KKP)")
    print("==========================================================================")
    print(f"Portfolio Name       : {data['portfolio_name']}")
    print(f"Total Net Worth (NAV): {money(data['total_net_worth_thb'], 'THB')} (~{money(data['total_net_worth_usd'])} USD)")
    print(f"Net Injected Capital : {money(data['net_injected_capital_thb'], 'THB')} (from KKP Statement)")
    print(f"All-Time Net Profit  : {money(data['all_time_profit_thb'], 'THB', signed=True)} ({pct(data['all_time_roi_pct'], digits=2)} All-Time ROI)")
    print(f"Total Idle Cash      : {money(data['total_cash_thb'], 'THB')} (Dime! Save: {money(data['dime_save_cash_thb'], 'THB')} | Dime! USD: {money(data['dime_usd_cash'])})")
    print(f"Active Stock Holdings: {len(data['positions'])} stocks | Market Val: {money(data['stock_market_val_usd'])} ({money(data['stock_market_val_thb'], 'THB')})")
    wr_text = format_win_rate_text(ts.get('winning_trades', 0), ts.get('total_trades', 0), ts.get('win_rate_pct', 0.0))
    print(f"Realized Trades P&L  : {money(ts['total_realized_pl_usd'], signed=True)} ({money(ts['total_realized_pl_thb'], 'THB', signed=True)}) | {wr_text}")
    print(f"Total Dividends Recv : {money(data['total_dividends_usd'], signed=True)} ({money(data['total_dividends_thb'], 'THB', signed=True)}) | {len(data['dividends_list'])} payments")
    print("==========================================================================")
    print(f"Master HTML Dashboard: {html_path.resolve()}")
    print(f"Account JSON File    : {json_path.resolve()}")


if __name__ == "__main__":
    main()
