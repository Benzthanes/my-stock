import json
import tempfile
import unittest
from pathlib import Path

import tests  # noqa: F401

from scripts.check_js_errors import TRAP_ATTR, inject_trap, read_trap
from scripts.generate_master_report import (build_all_orders, cash_flow_captions, dividend_net_usd, dividend_thb,
                                            generate_master_ledger_html, legacy_sell_slip)
from scripts.reconcile_cash import main as reconcile_main
from scripts.reconcile_cash import reconcile

MOVEMENTS = [
    {"date_str": "23/11/2026", "type": "ฝากเงิน (โอนเข้า Dime! Save)", "amount_thb": 40000.0,
     "channel": "PROMPTPAY", "ref": "trades.py deposit"},
    {"date_str": "14/10/2026 21:03 น.", "type": "ชำระค่าซื้อหุ้น APP", "amount_thb": -10001.0,
     "channel": "Dime! Save", "ref": "IMG_5684.webp"},
    {"date_str": "30/09/2026", "type": "ฝากเงิน (โอนเข้า Dime! Save)", "amount_thb": 10000.0,
     "channel": "PROMPTPAY", "ref": "KKP Statement (ทางการ)"},
    {"date_str": "03/02/2026", "type": "โอนเงินออกไปต่างธนาคาร", "amount_thb": -50000.0,
     "channel": "DIME", "ref": "KKP Statement (ทางการ)"},
    {"date_str": "02/02/2026", "type": "ฝากเงิน (โอนเข้า Dime! Save)", "amount_thb": 500000.0,
     "channel": "PROMPTPAY", "ref": "KKP Statement (ทางการ)"},
]


class CashCaptionTest(unittest.TestCase):
    def test_captions_count_deposits_and_name_withdrawal_and_latest(self):
        caps = cash_flow_captions(MOVEMENTS)
        self.assertEqual(caps["deposits"], "(3 รายการ จาก Statement 2 ครั้ง และสลิป 1 ครั้ง)")
        self.assertEqual(caps["withdrawals"], "(1 ครั้ง เมื่อวันที่ 03/02/2026)")
        self.assertEqual(caps["kpi"], "PromptPay 3 ครั้ง และถอนออก 1 ครั้ง")
        self.assertEqual(caps["save_note"], "(รายการล่าสุด ฝากเงิน (โอนเข้า Dime! Save) ฿40,000.00 เมื่อ 23/11/2026)")

    def test_captions_without_movements(self):
        caps = cash_flow_captions([])
        self.assertEqual((caps["withdrawals"], caps["save_note"], caps["kpi"]),
                         ("(ยังไม่มีรายการโอนออก)", "(ยังไม่มีรายการเคลื่อนไหว)", "PromptPay 0 ครั้ง และถอนออก 0 ครั้ง"))

    def test_ledger_page_uses_computed_captions(self):
        html = generate_master_ledger_html({"closed_trades": [], "buy_orders": [], "dividends_list": [],
                                            "cash_movements": MOVEMENTS, "trades_summary": {"total_trades": 0},
                                            "fx_rate": 33.62})
        self.assertIn("(3 รายการ จาก Statement 2 ครั้ง และสลิป 1 ครั้ง)", html)
        self.assertNotIn("19 รายการ", html)
        self.assertNotIn("4 ไม้ ฿35,001.63", html)


class LegacySellSlipTest(unittest.TestCase):
    def test_lookup_is_by_trade_id_not_ticker(self):
        self.assertEqual(legacy_sell_slip({"id": "TRD-20260728-MNST", "ticker": "MNST"})["fn"], "IMG_5568.webp")
        self.assertEqual(legacy_sell_slip({"id": "TRD-20261106-MNST", "ticker": "MNST"}), {})

    def test_later_sale_of_same_ticker_keeps_its_own_date(self):
        orders = build_all_orders([], [{"id": "TRD-20261123-SKHY", "ticker": "SKHY", "shares": 1.0,
                                        "sell_price_usd": 111.42, "net_revenue_usd": 111.23, "date": "2026-11-23"}])
        self.assertEqual((orders[0]["date"], orders[0]["fn"], orders[0]["order_type"]), ("2026-11-23", "", "Market"))


class DividendNetTest(unittest.TestCase):
    def test_net_is_gross_minus_withholding(self):
        lly = {"amount_usd": 47.83, "withholding_tax_usd": 7.17, "fx_rate": 33.62}
        self.assertAlmostEqual(dividend_net_usd(lly), 40.66, places=9)
        self.assertAlmostEqual(dividend_thb(lly, 35.0), 40.66 * 33.62, places=6)
        self.assertEqual(dividend_net_usd({"amount_usd": 4.26}), 4.26)

    def test_ledger_table_shows_gross_tax_and_net(self):
        html = generate_master_ledger_html({
            "closed_trades": [], "buy_orders": [], "cash_movements": [], "trades_summary": {"total_trades": 0},
            "fx_rate": 33.62, "total_dividends_usd": 40.66, "total_dividends_tax_usd": 7.17,
            "dividends_list": [{"date": "10 ธ.ค. 69", "ticker": "LLY", "amount_usd": 47.83,
                                "withholding_tax_usd": 7.17, "fx_rate": 33.62, "rate": "1.73/หุ้น"}]})
        self.assertIn("ภาษีหัก ณ ที่จ่าย ($)", html)
        self.assertIn("-$7.17", html)
        self.assertIn("+$40.66", html)
        self.assertIn("฿1,366.99", html)


class ReconcileCashTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.ledger = tmp / "ledger.json"
        self.portfolio = tmp / "portfolio.json"
        self.ledger.write_text(json.dumps({"cash": {"dime_save_thb": 40000.59, "dime_usd": 3506.13}}), encoding="utf-8")
        self.portfolio.write_text(json.dumps({"holdings": [{"ticker": "LLY", "shares": 27.6477631},
                                                           {"ticker": "NOK", "shares": 208.867}]}), encoding="utf-8")
        self.addCleanup(self._tmp.cleanup)

    def test_reports_each_difference(self):
        before = (self.ledger.read_bytes(), self.portfolio.read_bytes())
        rows = reconcile(40000.59, 3506.20, {"LLY": 27.6477631, "BAC": 1.0},
                         ledger_path=str(self.ledger), portfolio_path=str(self.portfolio))
        got = {r["name"]: (r["diff"], r["ok"]) for r in rows}
        self.assertEqual(got, {"Dime! Save (THB)": (0.0, True), "Dime! USD": (0.07, False),
                               "BAC (หุ้น)": (1.0, False), "LLY (หุ้น)": (0.0, True), "NOK (หุ้น)": (-208.867, False)})
        self.assertEqual(before, (self.ledger.read_bytes(), self.portfolio.read_bytes()))

    def test_exit_code_zero_only_when_everything_matches(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"FILTER_STOCK_DATA_DIR": self._tmp.name}):
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(reconcile_main(["--save", "40000.59", "--usd", "3506.13"]), 0)
                self.assertEqual(reconcile_main(["--usd", "3506.20"]), 1)


class JsTrapTest(unittest.TestCase):
    def test_trap_goes_first_in_head_and_reads_back(self):
        page = inject_trap('<html><head><meta charset="utf-8"><script>x()</script></head></html>')
        self.assertTrue(page.startswith("<html><head><script>window.__jsErrs=[];"))
        self.assertLess(page.index("__jsErrs"), page.index("x()"))
        dom = f'<html {TRAP_ATTR}="[&quot;ReferenceError: x is not defined&quot;]"><head></head></html>'
        self.assertEqual(read_trap(dom), ["ReferenceError: x is not defined"])
        self.assertEqual(read_trap(f'<html {TRAP_ATTR}="[]">'), [])
        self.assertIsNone(read_trap("<html><head></head></html>"))


if __name__ == "__main__":
    unittest.main()
