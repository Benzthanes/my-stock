import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import tests  # noqa: F401

from src.trades import load_ledger, record_buy, record_deposit, record_dividend, record_sell, record_withdraw


def no_lookup(ticker):
    raise AssertionError(f"exchange lookup should not run for {ticker}")


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.portfolio = self.tmp / "portfolio.json"
        self.ledger = self.tmp / "ledger.json"
        self.trades = self.tmp / "trades.json"
        self.portfolio.write_text(json.dumps({"fx_rate_usd_thb": 33.0, "holdings": [
            {"ticker": "AAA", "exchange": "NASDAQ", "name": "Aaa Inc", "shares": 10.0,
             "avg_cost_usd": 40.0, "total_cost_usd": 400.0, "cost_thb": 13200.0, "buy_date": "2026-01-02"}]}), encoding="utf-8")
        shutil.copy(ROOT / "data" / "ledger.json", self.ledger)
        base_ledger = json.loads(self.ledger.read_text(encoding="utf-8"))
        self.base_capital = float(base_ledger.get("net_injected_capital_thb", 0.0))
        self.base_gross = float(base_ledger.get("gross_deposits_thb", 0.0))
        base_ledger["cash"] = {"dime_save_thb": 0.0, "dime_usd": 0.0}
        base_ledger["buy_orders"] = []
        self.ledger.write_text(json.dumps(base_ledger), encoding="utf-8")
        from unittest import mock
        fx_patch = mock.patch("src.fx.fetch_usdthb", return_value=None)
        self.fetch_fx = fx_patch.start()
        self.addCleanup(fx_patch.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def holding(self, ticker):
        holdings = json.loads(self.portfolio.read_text(encoding="utf-8"))["holdings"]
        return next(h for h in holdings if h["ticker"] == ticker)

    def buy(self, *args, **kw):
        kw.setdefault("portfolio_path", str(self.portfolio))
        kw.setdefault("ledger_path", str(self.ledger))
        kw.setdefault("exchange_resolver", no_lookup)
        return record_buy(*args, **kw)


class BuyTest(LedgerCase):
    def test_buy_into_existing_holding_averages_cost_and_deducts_thb(self):
        self.buy("AAA", 10, 50.0, fx_rate=34.0, trade_date="2026-10-15")
        h = self.holding("AAA")
        self.assertEqual((h["shares"], h["avg_cost_usd"], h["total_cost_usd"], h["cost_thb"]), (20.0, 45.0, 900.0, 30200.0))
        self.assertEqual(h["buy_date"], "2026-01-02")
        ledger = load_ledger(str(self.ledger))
        self.assertEqual(ledger["cash"], {"dime_save_thb": -17000.0, "dime_usd": 0.0})
        self.assertEqual(ledger["cash_movements"][-1], {
            "date_str": "15/10/2026", "type": "ชำระค่าซื้อหุ้น AAA", "amount_thb": -17000.0,
            "balance_thb": -17000.0, "channel": "Dime! Save", "ref": "trades.py buy"})
        self.assertEqual(ledger["buy_orders"], [{
            "fn": "CLI", "ticker": "AAA", "shares": 10.0, "price_usd": 50.0, "amt_usd": 500.0, "amt_thb": 17000.0,
            "fx_rate": 34.0, "date": "15 ต.ค. 69 - 12:00 น.", "order_type": "Market", "account": "Dime! Save (THB)"}])

    def test_buy_new_ticker_paid_in_usd_uses_resolver(self):
        from src.trades import save_ledger
        ledger = load_ledger(str(self.ledger))
        ledger["cash"]["dime_usd"] = 100.0
        save_ledger(ledger, str(self.ledger))
        res = self.buy("bbb", 2, 10.0, pay="usd", trade_date="2026-10-15", exchange_resolver=lambda t: ("NYSE", "Bbb Corp"))
        self.assertEqual(self.holding("BBB"), {"ticker": "BBB", "exchange": "NYSE", "name": "Bbb Corp", "shares": 2.0,
                                               "avg_cost_usd": 10.0, "total_cost_usd": 20.0, "cost_thb": 672.4,
                                               "buy_date": "2026-10-15"})
        self.assertEqual(load_ledger(str(self.ledger))["cash"], {"dime_save_thb": 0.0, "dime_usd": 80.0})
        self.assertEqual(res["warnings"], [])

    def test_buy_overspend_warns_without_blocking(self):
        res = self.buy("AAA", 10, 50.0, pay="usd", trade_date="2026-10-15")
        self.assertEqual(res["warnings"], ["Dime! USD cash is negative: $-500.00"])
        self.assertEqual(load_ledger(str(self.ledger))["cash"]["dime_usd"], -500.0)

    def test_buy_rejects_bad_input_and_dry_run_writes_nothing(self):
        with self.assertRaises(ValueError):
            self.buy("AAA", 0, 50.0)
        with self.assertRaises(ValueError):
            self.buy("AAA", 1, -1.0)
        before = (self.portfolio.read_text(encoding="utf-8"), self.ledger.read_text(encoding="utf-8"))
        res = self.buy("AAA", 10, 50.0, fx_rate=34.0, dry_run=True)
        self.assertEqual(res["holding"]["avg_cost_usd"], 45.0)
        self.assertEqual(before, (self.portfolio.read_text(encoding="utf-8"), self.ledger.read_text(encoding="utf-8")))


class CashTest(LedgerCase):
    def test_deposit_raises_capital_and_cash(self):
        record_deposit(20000.0, trade_date="2026-10-15", ledger_path=str(self.ledger))
        ledger = load_ledger(str(self.ledger))
        self.assertEqual(ledger["net_injected_capital_thb"], self.base_capital + 20000.0)
        self.assertEqual(ledger["gross_deposits_thb"], self.base_gross + 20000.0)
        self.assertEqual(ledger["cash"]["dime_save_thb"], 20000.0)
        self.assertEqual(ledger["cash_movements"][-1]["balance_thb"], 20000.0)
        self.assertEqual(ledger["cash_movements"][-1]["channel"], "PROMPTPAY")

    def test_withdraw_reverses_deposit(self):
        record_deposit(500.0, ledger_path=str(self.ledger))
        record_withdraw(500.0, ledger_path=str(self.ledger))
        ledger = load_ledger(str(self.ledger))
        self.assertEqual(ledger["net_injected_capital_thb"], self.base_capital)
        self.assertEqual(ledger["transfer_out_thb"], 50500.0)
        self.assertEqual(ledger["cash"]["dime_save_thb"], 0.0)
        self.assertEqual(ledger["cash_movements"][-1]["amount_thb"], -500.0)

    def test_dividend_raises_dime_usd(self):
        base_count = len(load_ledger(str(self.ledger))["dividends"])
        record_dividend("VOO", 1.5, fx_rate=34.0, rate="1.8/หุ้น", trade_date="2026-10-15", ledger_path=str(self.ledger))
        ledger = load_ledger(str(self.ledger))
        self.assertEqual(ledger["cash"]["dime_usd"], 1.5)
        self.assertEqual(ledger["dividends"][0], {"date": "15 ต.ค. 69", "ticker": "VOO", "amount_usd": 1.5,
                                                  "rate": "1.8/หุ้น", "amount_thb": 51.0, "fx_rate": 34.0})
        self.assertEqual(len(ledger["dividends"]), base_count + 1)

    def test_dividend_withholding_tax_lowers_cash_but_keeps_gross(self):
        record_dividend("LLY", 47.83, fx_rate=33.62, rate="1.73/หุ้น", trade_date="10 ธ.ค. 69",
                        ledger_path=str(self.ledger), tax_usd=7.17)
        ledger = load_ledger(str(self.ledger))
        self.assertEqual(ledger["cash"]["dime_usd"], 40.66)
        self.assertEqual(ledger["dividends"][0]["amount_usd"], 47.83)
        self.assertEqual(ledger["dividends"][0]["withholding_tax_usd"], 7.17)
        self.assertEqual(ledger["dividends"][0]["date"], "10 ธ.ค. 69")
        with self.assertRaises(ValueError):
            record_dividend("LLY", 5.0, tax_usd=5.0, fx_rate=33.62, ledger_path=str(self.ledger))
        with self.assertRaises(ValueError):
            record_dividend("LLY", 5.0, tax_usd=-1.0, fx_rate=33.62, ledger_path=str(self.ledger))

    def test_sell_credits_proceeds_to_dime_usd(self):
        record_sell("AAA", 50.0, shares=4, fees=1.0, fx_rate=34.0, trade_date="2026-10-15",
                    portfolio_path=str(self.portfolio), trades_path=str(self.trades), ledger_path=str(self.ledger))
        self.assertEqual(load_ledger(str(self.ledger))["cash"]["dime_usd"], 199.0)

    def _sell(self, *args, **kw):
        return record_sell(*args, portfolio_path=str(self.portfolio), trades_path=str(self.trades),
                           ledger_path=str(self.ledger), **kw)

    def test_sell_records_time_order_type_slip_and_id_from_trade_date(self):
        res = self._sell("AAA", 111.42, shares=1, fees=0.19, fx_rate=33.62, trade_date="23 พ.ย. 69 - 20:02 น.",
                         order_type="Limit", sell_slip="IMG_9001.webp")
        t = res["trade"]
        self.assertEqual((t["id"], t["date"], t["sell_date"], t["order_type"], t["sell_slip"], t["net_revenue_usd"]),
                         ("TRD-20261123-AAA", "2026-11-23", "23 พ.ย. 69 - 20:02 น.", "Limit", "IMG_9001.webp", 111.23))
        second = self._sell("AAA", 122.75, shares=0.5, fx_rate=33.62, trade_date="23 พ.ย. 69 - 21:35 น.")["trade"]
        self.assertEqual((second["id"], second["order_type"], second["sell_date"]),
                         ("TRD-20261123-AAA-2", "Market", "23 พ.ย. 69 - 21:35 น."))
        self.assertNotIn("sell_slip", second)

    def test_sell_without_time_keeps_date_only_and_rejects_bad_order_type(self):
        t = self._sell("AAA", 50.0, shares=1, fx_rate=34.0, trade_date="2026-10-15")["trade"]
        self.assertEqual(t["sell_date"], "15 ต.ค. 69")
        with self.assertRaises(ValueError):
            self._sell("AAA", 50.0, shares=1, fx_rate=34.0, order_type="Stop")

    def test_buy_records_order_type_slip_and_note(self):
        from src.trades import save_ledger
        ledger = load_ledger(str(self.ledger))
        ledger["cash"]["dime_usd"] = 1000.0
        save_ledger(ledger, str(self.ledger))
        self.buy("AAA", 6.4575912, 137.0, pay="usd", trade_date="5 ธ.ค. 69 - 04:45 น.", order_type="Limit",
                 slip="IMG_9002.webp", note="coupon")
        order = load_ledger(str(self.ledger))["buy_orders"][-1]
        self.assertEqual((order["fn"], order["order_type"], order["note"], order["amt_usd"], order["date"]),
                         ("IMG_9002.webp", "Limit", "coupon", 884.69, "5 ธ.ค. 69 - 04:45 น."))


class CardSpendTest(LedgerCase):
    ITEMS = [
        {"date": "29 พ.ย. 69 - 21:31 น.", "merchant": "Booking.com", "amount_usd": 250.94,
         "amount_foreign": 40000, "currency": "JPY", "fx_foreign_per_usd": 159.398},
        {"date": "21 พ.ย. 69 - 18:11 น.", "merchant": "HIGHWAYBUS.COM", "amount_usd": 27.78,
         "amount_foreign": 4400, "currency": "jpy", "fx_foreign_per_usd": 158.378},
    ]

    def setUp(self):
        super().setUp()
        from src.trades import save_ledger
        ledger = load_ledger(str(self.ledger))
        ledger["cash"]["dime_usd"] = 1000.0
        ledger.pop("card_spending", None)
        save_ledger(ledger, str(self.ledger))

    def test_card_spend_lowers_usd_cash_and_capital_and_sorts_by_date(self):
        from src.trades import record_card_spends
        res = record_card_spends(self.ITEMS, fx_rate=33.62, ledger_path=str(self.ledger))
        self.assertEqual((res["total_usd"], res["total_thb"]), (278.72, 9370.56))
        ledger = load_ledger(str(self.ledger))
        self.assertEqual(ledger["cash"]["dime_usd"], 721.28)
        self.assertEqual(ledger["net_injected_capital_thb"], round(self.base_capital - 9370.56, 2))
        self.assertEqual([e["merchant"] for e in ledger["card_spending"]], ["HIGHWAYBUS.COM", "Booking.com"])
        self.assertEqual(ledger["card_spending"][0], {
            "date_str": "21 พ.ย. 69 - 18:11 น.", "merchant": "HIGHWAYBUS.COM", "amount_usd": 27.78,
            "amount_thb": 933.96, "fx_rate": 33.62, "account": "Dime! USD",
            "category": "FCD / ค่าใช้จ่ายส่วนตัว (บัตรไดม์เนิน)",
            "amount_foreign": 4400.0, "currency": "JPY", "fx_foreign_per_usd": 158.378})

    def test_card_spend_rejects_duplicates_and_bad_amounts(self):
        from src.trades import record_card_spends
        record_card_spends(self.ITEMS[:1], fx_rate=33.62, ledger_path=str(self.ledger))
        before = self.ledger.read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            record_card_spends(self.ITEMS[:1], fx_rate=33.62, ledger_path=str(self.ledger))
        with self.assertRaises(ValueError):
            record_card_spends([dict(self.ITEMS[1], amount_usd=0)], fx_rate=33.62, ledger_path=str(self.ledger))
        with self.assertRaises(ValueError):
            record_card_spends([], ledger_path=str(self.ledger))
        self.assertEqual(before, self.ledger.read_text(encoding="utf-8"))

    def test_card_spend_dry_run_writes_nothing(self):
        from src.trades import record_card_spends
        before = self.ledger.read_text(encoding="utf-8")
        res = record_card_spends(self.ITEMS, ledger_path=str(self.ledger), dry_run=True)
        self.assertEqual(res["cash"]["dime_usd"], 721.28)
        self.assertEqual(res["added"][0]["fx_rate"], 33.62)
        self.assertEqual(before, self.ledger.read_text(encoding="utf-8"))

    def test_card_spend_item_fx_overrides_batch_rate(self):
        from src.trades import record_card_spends
        items = [dict(self.ITEMS[0], fx_rate=33.95), self.ITEMS[1]]
        res = record_card_spends(items, fx_rate=33.62, ledger_path=str(self.ledger))
        self.assertEqual([(e["merchant"], e["fx_rate"], e["amount_thb"]) for e in res["added"]],
                         [("Booking.com", 33.95, 8519.41), ("HIGHWAYBUS.COM", 33.62, 933.96)])
        self.assertEqual(res["total_thb"], 9453.37)
        with self.assertRaises(ValueError):
            record_card_spends([dict(self.ITEMS[0], date="1 ธ.ค. 69 - 10:00 น.", fx_rate=0)],
                               ledger_path=str(self.ledger))

    def test_ledger_page_shows_card_tab_outside_all(self):
        data = {
            "closed_trades": [], "buy_orders": [], "dividends_list": [], "cash_movements": [],
            "trades_summary": {"total_trades": 0}, "fx_rate": 33.62,
            "card_spending": [
                {"date_str": "21 พ.ย. 69 - 18:11 น.", "merchant": "HIGHWAYBUS.COM", "amount_usd": 27.78,
                 "amount_thb": 933.96, "fx_rate": 33.62, "account": "Dime! USD",
                 "amount_foreign": 4400.0, "currency": "JPY", "fx_foreign_per_usd": 158.378},
                {"date_str": "29 พ.ย. 69 - 21:31 น.", "merchant": "<Booking.com>", "amount_usd": 250.94,
                 "amount_thb": 8436.6, "fx_rate": 33.62, "account": "Dime! USD",
                 "amount_foreign": 40000.0, "currency": "JPY", "fx_foreign_per_usd": 159.398},
            ],
        }
        html = generate_master_ledger_html(data)
        self.assertIn("💳 FCD / บัตรไดม์เนิน (2)", html)
        self.assertIn('id="section-card"', html)
        self.assertIn("-$278.72", html)
        self.assertIn("-฿9,370.56", html)
        self.assertIn("44,400 JPY", html)
        self.assertIn("&lt;Booking.com&gt;", html)
        self.assertNotIn("<Booking.com>", html)
        self.assertIn("var inAll = subName === 'all' && s !== 'card';", html)
        self.assertIn("ทั้งหมด (0)", html)


from src.trades import resolve_slip_relative_path, get_slip_modal_component
from scripts.generate_master_report import generate_master_ledger_html


class SlipViewerTest(unittest.TestCase):
    def test_resolve_slip_relative_path_existing(self):
        rel = resolve_slip_relative_path("IMG_5526.webp", from_reports_dir=True)
        self.assertEqual(rel, "../data/screenshots/IMG_5526.webp")

    def test_resolve_slip_relative_path_empty_and_special(self):
        self.assertEqual(resolve_slip_relative_path(None), "")
        self.assertEqual(resolve_slip_relative_path(""), "")
        self.assertEqual(resolve_slip_relative_path("-"), "")
        self.assertEqual(resolve_slip_relative_path("CLI"), "")

    def test_slip_modal_component_markup(self):
        modal_html = get_slip_modal_component()
        self.assertIn('id="slipModal"', modal_html)
        self.assertIn('function openSlipModal(', modal_html)
        self.assertIn('function closeSlipModal(', modal_html)
        self.assertIn('.slip-badge-btn', modal_html)

    def test_ledger_html_includes_slip_modal_and_buttons(self):
        sample_data = {
            "portfolio_name": "Test Port",
            "buy_orders": [{
                "fn": "IMG_5526.webp", "ticker": "SPCX", "shares": 6.0, "price_usd": 150.0,
                "amt_usd": 900.0, "amt_thb": 30000.0, "fx_rate": 33.62, "date": "12 มิ.ย. 69 - 22:46 น.",
                "order_type": "Market", "account": "Dime! USD"
            }],
            "closed_trades": [{
                "id": "TRD-1", "ticker": "SPCX", "shares": 6.0, "buy_price_usd": 150.0, "sell_price_usd": 200.0,
                "total_cost_usd": 900.0, "net_revenue_usd": 1200.0, "realized_pl_usd": 300.0,
                "realized_pl_thb": 10000.0, "realized_pl_pct": 33.33, "buy_date": "12 มิ.ย. 69",
                "date": "17 มิ.ย. 69", "buy_tranches": [{
                    "tranche": 1, "date": "12 มิ.ย. 69", "shares": 6.0, "price_usd": 150.0,
                    "amt_usd": 900.0, "amt_thb": 0.0, "file": "IMG_5526.webp", "note": "buy"
                }]
            }],
            "dividends_list": [],
            "cash_movements": [],
            "trades_summary": {"total_trades": 1, "winning_trades": 1, "win_rate_pct": 100.0, "total_realized_pl_thb": 10000.0},
            "fx_rate": 33.62
        }
        html = generate_master_ledger_html(sample_data)
        self.assertIn('id="slipModal"', html)
        self.assertIn('openSlipModal(&quot;../data/screenshots/IMG_5526.webp&quot;', html)


if __name__ == "__main__":
    unittest.main()

