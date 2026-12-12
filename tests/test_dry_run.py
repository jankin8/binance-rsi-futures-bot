"""dry-run 模拟模式单元测试：模拟成交数学、挂单触发、安全拦截。

不连网：标记价用 mock 注入。运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


class SimTestBase(unittest.TestCase):
    def setUp(self):
        bot._sim_reset(10_000.0)
        self.mark = {"ETHUSDT": 100.0, "BTCUSDT": 50000.0, "DOGEUSDT": 0.1}
        p = mock.patch.object(bot, "get_mark_price",
                              side_effect=lambda s: self.mark.get(s))
        p.start()
        self.addCleanup(p.stop)
        d = mock.patch.object(bot, "DRY_RUN", True)
        d.start()
        self.addCleanup(d.stop)


class TestSimMarketFills(SimTestBase):
    def test_open_long(self):
        res = bot.place_market("ETHUSDT", "BUY", "2")
        self.assertEqual(res["status"], "FILLED")
        qty, entry, upnl = bot.get_position("ETHUSDT")
        self.assertEqual((qty, entry, upnl), (2.0, 100.0, 0.0))
        # 手续费 2*100*0.05% = 0.1
        self.assertAlmostEqual(bot.get_usdt_balance(), 9999.9, places=6)

    def test_upnl_moves_with_mark(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        self.mark["ETHUSDT"] = 110.0
        _, _, upnl = bot.get_position("ETHUSDT")
        self.assertAlmostEqual(upnl, 20.0, places=6)

    def test_add_weighted_entry(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        self.mark["ETHUSDT"] = 120.0
        bot.place_market("ETHUSDT", "BUY", "2")
        qty, entry, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, 4.0)
        self.assertAlmostEqual(entry, 110.0, places=6)

    def test_close_realizes_pnl(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        self.mark["ETHUSDT"] = 110.0
        bot.place_market("ETHUSDT", "SELL", "2")
        qty, entry, _ = bot.get_position("ETHUSDT")
        self.assertEqual((qty, entry), (0.0, 0.0))
        # 已实现 +20；手续费 0.1 + 2*110*0.05%=0.11
        self.assertAlmostEqual(bot.get_usdt_balance(), 10019.79, places=6)

    def test_reverse_remainder_entry(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        self.mark["ETHUSDT"] = 90.0
        bot.place_market("ETHUSDT", "SELL", "3")
        qty, entry, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, -1.0)
        self.assertAlmostEqual(entry, 90.0, places=6)
        # 已实现 2*(90-100)=-20；手续费 0.1 + 3*90*0.05%=0.135
        self.assertAlmostEqual(bot.get_usdt_balance(), 9979.765, places=6)

    def test_short_pnl_sign(self):
        bot.place_market("ETHUSDT", "SELL", "2")
        self.mark["ETHUSDT"] = 90.0
        _, _, upnl = bot.get_position("ETHUSDT")
        self.assertAlmostEqual(upnl, 20.0, places=6)

    def test_reduce_only_caps_qty(self):
        bot.place_market("ETHUSDT", "BUY", "1")
        res = bot.place_market("ETHUSDT", "SELL", "5", reduce_only=True)
        self.assertEqual(float(res["executedQty"]), 1.0)
        qty, _, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, 0.0)

    def test_fill_price(self):
        res = bot.place_market("ETHUSDT", "BUY", "2")
        self.assertAlmostEqual(bot.get_fill_price("ETHUSDT", res["orderId"]), 100.0)


class TestSimPendingOrders(SimTestBase):
    def test_tp_limit_fills_at_limit_price(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        bot.place_limit_reduce("ETHUSDT", "SELL", "2", "105")
        self.mark["ETHUSDT"] = 104.0
        qty, _, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, 2.0)
        self.mark["ETHUSDT"] = 106.0
        qty, _, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, 0.0)
        # 已实现 2*(105-100)=10（按限价成交）；手续费 0.1 + 2*105*0.02%=0.042
        self.assertAlmostEqual(bot.get_usdt_balance(), 10009.858, places=6)

    def test_sl_stop_close_position(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        bot.place_stop_market("ETHUSDT", "SELL", "2", "98", close_position=True)
        self.mark["ETHUSDT"] = 99.0
        qty, _, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, 2.0)
        self.mark["ETHUSDT"] = 97.5
        qty, _, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, 0.0)
        # 已实现 2*(97.5-100)=-5；手续费 0.1 + 2*97.5*0.05%=0.0975
        self.assertAlmostEqual(bot.get_usdt_balance(), 9994.8025, places=6)

    def test_cancel_all(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        bot.place_limit_reduce("ETHUSDT", "SELL", "2", "105")
        self.assertEqual(len(bot.get_open_orders("ETHUSDT")), 1)
        bot.cancel_all_orders("ETHUSDT")
        self.assertEqual(bot.get_open_orders("ETHUSDT"), [])

    def test_orders_auto_cancel_on_flat(self):
        bot.place_market("ETHUSDT", "BUY", "2")
        bot.place_limit_reduce("ETHUSDT", "SELL", "2", "105")
        bot.place_stop_market("ETHUSDT", "SELL", "2", "98", close_position=True)
        self.assertEqual(len(bot.get_open_orders("ETHUSDT")), 2)
        bot.place_market("ETHUSDT", "SELL", "2")
        self.assertEqual(bot.get_open_orders("ETHUSDT"), [])

    def test_wrong_side_order_never_fills(self):
        # BUY 限价单对多头不是减仓方向：模拟必须撤销它，绝不能变成加仓
        bot.place_market("ETHUSDT", "BUY", "2")
        bot.place_limit_reduce("ETHUSDT", "BUY", "2", "90")
        self.mark["ETHUSDT"] = 85.0
        qty, _, _ = bot.get_position("ETHUSDT")
        self.assertEqual(qty, 2.0)
        self.assertEqual(bot.get_open_orders("ETHUSDT"), [])


class TestDryRunSafety(SimTestBase):
    def test_signed_request_hard_blocked(self):
        with mock.patch.object(bot.requests, "post") as post, \
             mock.patch.object(bot.requests, "get") as get, \
             mock.patch.object(bot.requests, "delete") as delete:
            self.assertIsNone(bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"}))
            self.assertIsNone(bot.signed_request("GET", "/fapi/v2/balance"))
            self.assertIsNone(bot.signed_request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": "ETHUSDT"}))
        post.assert_not_called()
        get.assert_not_called()
        delete.assert_not_called()

    def test_validate_config_needs_no_keys(self):
        with mock.patch.multiple(bot, BINANCE_API_KEY="", BINANCE_SECRET_KEY=""):
            self.assertEqual(bot.validate_config(), [])

    def test_validate_config_bad_sim_balance(self):
        with mock.patch.object(bot, "DRY_RUN_BALANCE", 0.0):
            problems = bot.validate_config()
        self.assertTrue(any("DRY_RUN_BALANCE" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
