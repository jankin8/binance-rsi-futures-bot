"""配置校验补全、数值有限性与撤单结果的单元测试（2026-12-21 维护修复）。

背景三处隐患：
1. 启动配置校验有缺口：RSI 阈值写成 150、指标周期为 0、K 线条数不够
   算 RSI、挂单重试为 0 次等配置都能通过校验“带病运行”——周期 0 会
   除零、K 线不够时 RSI 永远算不出（机器人看似在跑实际永不交易）、
   重试 0 次时止盈永远不尝试挂单还误报“连续失败”。
2. 数值解析不挡 NaN/Inf：float("NaN") 不抛错，但 NaN 的比较恒为
   False——持仓量 NaN 会被当作无仓放行开仓、余额 NaN 会绕过余额
   不足检查、价格 NaN 会污染指标。现解析层一律按查询失败处理。
3. 撤单不看结果：撤残单失败时仍宣称“已自动撤销”，反手/开仓还会
   带着旧的 closePosition 止损单开新仓，旧止损单触发时会误平新仓。
   现撤单失败如实告警，开新仓前撤单失败则中止开仓并进冷却。

不连网（接口全部 mock）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import math
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


def _cooldown_active(until) -> bool:
    return until is not None and until > bot.datetime.now()


class TestValidateConfigGaps(unittest.TestCase):
    def test_rsi_threshold_out_of_range(self):
        with mock.patch.object(bot, "BTC_RSI_BUY", 150):
            problems = bot.validate_config()
        self.assertTrue(any("BTC_RSI_BUY" in p for p in problems))

    def test_period_too_small(self):
        with mock.patch.object(bot, "ETH_RSI_PERIOD", 0):
            problems = bot.validate_config()
        self.assertTrue(any("ETH_RSI_PERIOD" in p for p in problems))

    def test_kline_limit_too_small(self):
        with mock.patch.object(bot, "RSI_KLINE_LIMIT", 10):
            problems = bot.validate_config()
        self.assertTrue(any("RSI_KLINE_LIMIT" in p for p in problems))

    def test_retry_must_be_at_least_one(self):
        with mock.patch.object(bot, "ETH_MAX_TP_RETRY", 0):
            problems = bot.validate_config()
        self.assertTrue(any("ETH_MAX_TP_RETRY" in p for p in problems))

    def test_negative_cooldown(self):
        with mock.patch.object(bot, "OPEN_FAIL_COOLDOWN", -5):
            problems = bot.validate_config()
        self.assertTrue(any("OPEN_FAIL_COOLDOWN" in p for p in problems))

    def test_atr_mult_must_be_positive(self):
        with mock.patch.object(bot, "DOGE_SL_ATR_MULT", 0):
            problems = bot.validate_config()
        self.assertTrue(any("DOGE_SL_ATR_MULT" in p for p in problems))

    def test_bad_interval_string(self):
        with mock.patch.object(bot, "BTC_INTERVAL", "15x"):
            problems = bot.validate_config()
        self.assertTrue(any("BTC_INTERVAL" in p for p in problems))

    def test_sane_defaults_still_pass(self):
        with mock.patch.object(bot, "BINANCE_API_KEY", "k"), \
             mock.patch.object(bot, "BINANCE_SECRET_KEY", "s"):
            self.assertEqual(bot.validate_config(), [])


class TestFiniteGuards(unittest.TestCase):
    def test_finite_float(self):
        self.assertEqual(bot._finite_float("1.5"), 1.5)
        self.assertIsNone(bot._finite_float("NaN"))
        self.assertIsNone(bot._finite_float("inf"))
        self.assertIsNone(bot._finite_float(None))
        self.assertIsNone(bot._finite_float("abc"))

    def test_position_nan_is_query_failure(self):
        resp = [{"symbol": "ETHUSDT", "positionAmt": "NaN",
                 "entryPrice": "3000", "unRealizedProfit": "0"}]
        with mock.patch.object(bot, "signed_request", return_value=resp):
            self.assertIsNone(bot.get_position("ETHUSDT"))

    def test_balance_inf_is_query_failure(self):
        resp = [{"asset": "USDT", "availableBalance": "inf"}]
        with mock.patch.object(bot, "signed_request", return_value=resp):
            self.assertIsNone(bot.get_usdt_balance())

    def test_mark_price_inf_is_none(self):
        with mock.patch.object(bot, "public_get", return_value={"markPrice": "inf"}):
            self.assertIsNone(bot.get_mark_price("ETHUSDT"))

    def test_fill_price_nan_is_zero(self):
        with mock.patch.object(bot, "signed_request",
                               return_value={"avgPrice": "NaN"}):
            self.assertEqual(bot.get_fill_price("ETHUSDT", 1), 0.0)

    def _fresh_klines(self, close="100"):
        now = bot._now_ms()
        return [[now - 60_000, "100", "101", "99", close, "1"],
                [now, "100", "101", "99", close, "1"]]

    def test_fetch_closes_rejects_nan(self):
        with mock.patch.object(bot, "public_get",
                               return_value=self._fresh_klines("nan")):
            self.assertIsNone(bot.fetch_closes("ETHUSDT", "15m"))

    def test_fetch_ohlcv_rejects_inverted_high_low(self):
        now = bot._now_ms()
        data = [[now, "100", "99", "101", "100", "1"]]
        with mock.patch.object(bot, "public_get", return_value=data):
            self.assertEqual(bot.fetch_ohlcv("ETHUSDT", "15m"), (None, None, None))

    def test_indicators_reject_nan_and_bad_period(self):
        closes = [100.0] * 20
        closes[5] = math.nan
        self.assertIsNone(bot.calc_rsi_wilder(closes))
        self.assertIsNone(bot.calc_rsi_ema(closes))
        self.assertIsNone(bot.calc_rsi_wilder([100.0] * 20, period=0))
        self.assertIsNone(bot.calc_atr([2.0] * 20, [1.0] * 20, [1.5] * 20, period=0))
        self.assertIsNone(bot.calc_atr([math.inf] * 20, [1.0] * 20, [1.5] * 20))

    def test_ema_flat_market_is_neutral_50(self):
        self.assertEqual(bot.calc_rsi_ema([100.0] * 30), 50.0)

    def test_formatting_non_finite_is_zero(self):
        self.assertEqual(bot.floor_qty(math.nan, 2), 0.0)
        self.assertEqual(bot.floor_qty(math.inf, 2), 0.0)
        self.assertEqual(bot.fmt_qty(math.nan, 2), "0.00")
        self.assertEqual(bot.fmt_price(math.nan, 2), "0.00")
        self.assertEqual(bot.fmt_price(math.inf, 0), "0")

    def test_atr_stop_loss_rejects_bad_fill_price(self):
        with mock.patch.object(bot, "send_tg") as tg, \
             mock.patch.object(bot, "place_stop_market") as place:
            ok, status = bot.place_atr_stop_loss(
                "ETHUSDT", "ETH", "SELL", "long", math.nan, "1.00",
                14, 2.0, 0.01, 0.03, 2, "15m", 3)
        self.assertFalse(ok)
        place.assert_not_called()
        tg.assert_called()


class TestCancelResult(unittest.TestCase):
    def setUp(self):
        p = mock.patch("rsi_bot_v3.time.sleep")
        p.start()
        self.addCleanup(p.stop)
        bot._btc_cooldown_until = None
        bot._eth_cooldown_until = None
        bot._doge_cooldown_until = None

    def test_cancel_returns_success_flag(self):
        # DELETE 成功后还要回读挂单列表确认撤净（第二次 signed_request 为回读）
        with mock.patch.object(bot, "signed_request",
                               side_effect=[{"code": 200}, []]):
            self.assertTrue(bot.cancel_all_orders("ETHUSDT"))
        with mock.patch.object(bot, "signed_request", return_value=None):
            self.assertFalse(bot.cancel_all_orders("ETHUSDT"))

    def test_zero_detection_reports_cancel_failure_honestly(self):
        bot._eth_last_known_pos = 0.5
        with mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders", return_value=False), \
             mock.patch.object(bot, "send_tg") as tg:
            bot.check_eth()
        msg = tg.call_args[0][0]
        self.assertIn("撤销失败", msg)
        self.assertNotIn("已自动撤销残留挂单", msg)
        self.assertTrue(_cooldown_active(bot._eth_cooldown_until))

    def test_eth_reverse_aborts_when_cancel_fails(self):
        with mock.patch.object(bot, "place_market",
                               return_value={"orderId": 1, "status": "FILLED"}), \
             mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders", return_value=False), \
             mock.patch.object(bot, "_eth_open") as open_new, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_reverse(0.5, 10.0, "short", 90.0)
        open_new.assert_not_called()
        self.assertIn("中止开新仓", tg.call_args[0][0])
        self.assertTrue(_cooldown_active(bot._eth_cooldown_until))

    def test_eth_open_aborts_when_cancel_fails(self):
        with mock.patch.object(bot, "get_usdt_balance", return_value=100000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=3000.0), \
             mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders", return_value=False), \
             mock.patch.object(bot, "place_market") as place, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_open("long", 10.0)
        place.assert_not_called()
        self.assertIn("开仓中止", tg.call_args[0][0])
        self.assertTrue(_cooldown_active(bot._eth_cooldown_until))

    def test_btc_open_cancels_stale_orders_first(self):
        with mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "get_usdt_balance", return_value=1000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=100000.0), \
             mock.patch.object(bot, "cancel_all_orders", return_value=False) as cancel, \
             mock.patch.object(bot, "place_market") as place, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._btc_open("BUY", 15.0)
        cancel.assert_called_once_with(bot.BTC_SYMBOL)
        place.assert_not_called()
        self.assertIn("开仓中止", tg.call_args[0][0])
        self.assertTrue(_cooldown_active(bot._btc_cooldown_until))


if __name__ == "__main__":
    unittest.main()
