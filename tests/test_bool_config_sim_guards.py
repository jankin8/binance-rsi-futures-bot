"""布尔开关防误读、模拟单数量校验与保护单防误认的测试（2026-12-26）。

背景几处隐患：
1. 代码里把布尔开关写成字符串：DOGE_ENABLE_TRADE="false" 是非空
   字符串、真值为 True，本意关掉 DOGE 自动交易却会照常下单；
   DRY_RUN="false" 则一直停在模拟模式。启动校验须直接指出。
   交易对/BASE_URL 写错同样照常启动、每轮请求恒失败。
2. 模拟市价单数量为 NaN 时 qty<=0 为 False，NaN 会成交进模拟持仓
   与资金、整个模拟账户被毒化；非数字字符串直接抛错。模拟止损单
   负数量也能挂进去。
3. 保护单状态确认：目标价无效（None）与缺字段挂单的 None==None
   会误认“保护单已挂出”，重试停止、仓位实际没有保护。
4. ETH 启动/战报文案把名义金额写死 $10,000，用户改了
   ETH_TRADE_USDT 后告警数字与实际下单不一致；心跳止损价为
   NaN/Inf 时会原样显示 nan/inf。

不连网（接口全部 mock）、不需要真实密钥（均为假值）。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


class TestBoolAndStringConfig(unittest.TestCase):
    def _problems(self, **overrides):
        patches = [mock.patch.object(bot, "DRY_RUN", True)]
        patches += [mock.patch.object(bot, k, v) for k, v in overrides.items()]
        for p in patches:
            p.start()
        try:
            return bot.validate_config()
        finally:
            for p in reversed(patches):
                p.stop()

    def test_doge_enable_trade_string_false_flagged(self):
        problems = self._problems(DOGE_ENABLE_TRADE="false")
        self.assertTrue(any("DOGE_ENABLE_TRADE" in p for p in problems), problems)

    def test_dry_run_and_enable_tg_strings_flagged(self):
        problems = self._problems(DRY_RUN="false", ENABLE_TG="off")
        self.assertTrue(any("DRY_RUN" in p for p in problems), problems)
        self.assertTrue(any("ENABLE_TG" in p for p in problems), problems)

    def test_bool_switches_pass(self):
        problems = self._problems(DOGE_ENABLE_TRADE=False, ENABLE_TG=False)
        self.assertEqual(problems, [])

    def test_empty_symbol_and_bad_base_url_flagged(self):
        problems = self._problems(BTC_SYMBOL="", BASE_URL="fapi.binance.com/")
        self.assertTrue(any("BTC_SYMBOL" in p for p in problems), problems)
        self.assertTrue(any("BASE_URL" in p for p in problems), problems)


class TestSimOrderQtyGuards(unittest.TestCase):
    def setUp(self):
        bot._sim_reset(10_000.0)

    def test_sim_market_rejects_nan_and_garbage_qty(self):
        with mock.patch.object(bot, "get_mark_price", return_value=100.0):
            self.assertIsNone(bot._sim_place_market("ETHUSDT", "BUY", "nan"))
            self.assertIsNone(bot._sim_place_market("ETHUSDT", "BUY", "inf"))
            self.assertIsNone(bot._sim_place_market("ETHUSDT", "BUY", "abc"))
            self.assertIsNone(bot._sim_place_market("ETHUSDT", "BUY", "-1"))
        self.assertEqual(bot._sim_balance, 10_000.0)
        self.assertEqual(bot._sim_positions, {})

    def test_sim_market_normal_qty_still_fills(self):
        with mock.patch.object(bot, "get_mark_price", return_value=100.0):
            res = bot._sim_place_market("ETHUSDT", "BUY", "1.5")
        self.assertTrue(bot.is_order_ok(res))
        self.assertEqual(bot._sim_positions["ETHUSDT"]["qty"], 1.5)

    def test_sim_stop_rejects_bad_qty_unless_close_position(self):
        self.assertIsNone(bot._sim_place_stop("ETHUSDT", "SELL", "-5", "90"))
        self.assertIsNone(bot._sim_place_stop("ETHUSDT", "SELL", "nan", "90"))
        self.assertIsNone(bot._sim_place_stop("ETHUSDT", "SELL", "0", "90"))
        # closePosition 全仓止损不看数量，0 数量合法（现有调用路径）
        self.assertIsNotNone(bot._sim_place_stop(
            "ETHUSDT", "SELL", "0", "90", close_position=True))


class TestProtectiveOrderState(unittest.TestCase):
    def test_invalid_target_price_never_matches(self):
        orders = [{"side": "SELL", "type": "STOP_MARKET"}]  # 缺 stopPrice
        with mock.patch.object(bot, "get_open_orders", return_value=orders):
            self.assertFalse(bot._protective_order_state(
                "ETHUSDT", "SELL", "STOP_MARKET", "stopPrice", "nan", None))

    def test_invalid_target_qty_never_matches(self):
        orders = [{"side": "SELL", "type": "LIMIT", "price": "100"}]
        with mock.patch.object(bot, "get_open_orders", return_value=orders):
            self.assertFalse(bot._protective_order_state(
                "ETHUSDT", "SELL", "LIMIT", "price", "100", "nan"))

    def test_valid_match_still_detected(self):
        orders = [{"side": "SELL", "type": "LIMIT",
                   "price": "100.00", "origQty": "1.5"}]
        with mock.patch.object(bot, "get_open_orders", return_value=orders):
            self.assertTrue(bot._protective_order_state(
                "ETHUSDT", "SELL", "LIMIT", "price", "100", "1.5"))


class TestHeartbeatAndAmountText(unittest.TestCase):
    def test_heartbeat_nan_stop_price_shown_as_unknown(self):
        sent = []
        orders = [{"type": "STOP_MARKET", "stopPrice": "nan"}]
        with mock.patch.object(bot, "get_usdt_balance", return_value=1000.0), \
             mock.patch.object(bot, "get_position",
                               return_value=(1.0, 3000.0, 0.0)), \
             mock.patch.object(bot, "get_open_orders", return_value=orders), \
             mock.patch.object(bot, "send_tg", side_effect=sent.append):
            bot._next_heartbeat = bot.datetime.min
            bot.maybe_heartbeat()
        self.assertEqual(len(sent), 1)
        self.assertIn("触发价未知", sent[0])
        self.assertNotIn("nan", sent[0])

    def test_eth_amount_text_follows_config(self):
        src = Path(bot.__file__).read_text(encoding="utf-8")
        self.assertNotIn("恒定 $10,000", src.split("def run()")[1])
        self.assertIn("${ETH_TRADE_USDT:,.0f}", src)


if __name__ == "__main__":
    unittest.main()
