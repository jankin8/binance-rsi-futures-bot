"""查询失败与真实空状态严格区分的单元测试（2026-12-15 维护修复）。

背景：旧版 get_position 查询失败返回 (0,0,0)、get_usdt_balance 返回 0.0、
get_open_orders 返回 []，与“真实空仓/零余额/无挂单”无法区分：
- 持仓中查询失败 → 误判已平仓 → ETH/DOGE 撤销全部挂单（含保护性止损）；
- 空仓判断被污染 → 可能重复开仓；
- 余额查询失败 → 误报余额不足并进入 30 分钟冷却，错过信号窗口。
修复后三者失败一律返回 None，调用方本轮跳过：不撤单、不开仓、不进冷却。

不连网（signed_request 用 mock 替代）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


class TestQueryFailureReturnsNone(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(bot, "DRY_RUN", False)
        p.start()
        self.addCleanup(p.stop)

    def test_get_position_failure_is_none(self):
        with mock.patch.object(bot, "signed_request", return_value=None):
            self.assertIsNone(bot.get_position("ETHUSDT"))

    def test_get_position_empty_payload_is_none(self):
        with mock.patch.object(bot, "signed_request", return_value=[]):
            self.assertIsNone(bot.get_position("ETHUSDT"))

    def test_get_position_success(self):
        payload = [{"symbol": "ETHUSDT", "positionAmt": "0.500",
                    "entryPrice": "3000.0", "unRealizedProfit": "12.5"}]
        with mock.patch.object(bot, "signed_request", return_value=payload):
            self.assertEqual(bot.get_position("ETHUSDT"), (0.5, 3000.0, 12.5))

    def test_get_position_flat_is_zero_not_none(self):
        payload = [{"symbol": "ETHUSDT", "positionAmt": "0",
                    "entryPrice": "0", "unRealizedProfit": "0"}]
        with mock.patch.object(bot, "signed_request", return_value=payload):
            self.assertEqual(bot.get_position("ETHUSDT"), (0.0, 0.0, 0.0))

    def test_get_balance_failure_is_none(self):
        with mock.patch.object(bot, "signed_request", return_value=None):
            self.assertIsNone(bot.get_usdt_balance())

    def test_get_balance_success(self):
        payload = [{"asset": "USDT", "availableBalance": "1234.5"}]
        with mock.patch.object(bot, "signed_request", return_value=payload):
            self.assertEqual(bot.get_usdt_balance(), 1234.5)

    def test_get_open_orders_failure_is_none_but_empty_stays_empty(self):
        with mock.patch.object(bot, "signed_request", return_value=None):
            self.assertIsNone(bot.get_open_orders("ETHUSDT"))
        with mock.patch.object(bot, "signed_request", return_value=[]):
            self.assertEqual(bot.get_open_orders("ETHUSDT"), [])


class TestCheckSkipsOnQueryFailure(unittest.TestCase):
    """持仓查询失败时：不撤单、不发平仓通知、不动持仓记忆与冷却。"""

    def test_check_eth_skips(self):
        bot._eth_cooldown_until = None
        bot._eth_last_known_pos = 0.5
        with mock.patch.object(bot, "get_position", return_value=None), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "send_tg") as tg:
            bot.check_eth()
        cancel.assert_not_called()
        tg.assert_not_called()
        self.assertEqual(bot._eth_last_known_pos, 0.5)
        self.assertIsNone(bot._eth_cooldown_until)

    def test_check_btc_skips(self):
        bot._btc_cooldown_until = None
        bot._btc_last_known_pos = 0.01
        with mock.patch.object(bot, "get_position", return_value=None), \
             mock.patch.object(bot, "send_tg") as tg:
            bot.check_btc()
        tg.assert_not_called()
        self.assertEqual(bot._btc_last_known_pos, 0.01)
        self.assertIsNone(bot._btc_cooldown_until)

    def test_check_doge_skips(self):
        bot._doge_cooldown_until = None
        bot._doge_last_known_pos = 100.0
        with mock.patch.object(bot, "DOGE_ENABLE_TRADE", True), \
             mock.patch.object(bot, "fetch_closes", return_value=[100.0] * 30), \
             mock.patch.object(bot, "get_position", return_value=None), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "send_tg") as tg:
            bot.check_doge()
        cancel.assert_not_called()
        tg.assert_not_called()
        self.assertEqual(bot._doge_last_known_pos, 100.0)
        self.assertIsNone(bot._doge_cooldown_until)


class TestOpenSkipsOnQueryFailure(unittest.TestCase):
    """开仓前查询失败时：不开仓；余额查询失败不误报“余额不足”、不进冷却。"""

    def test_btc_open_skips_when_position_unknown(self):
        with mock.patch.object(bot, "get_position", return_value=None), \
             mock.patch.object(bot, "place_market") as place:
            bot._btc_open("BUY", 15.0)
        place.assert_not_called()

    def test_eth_open_skips_when_balance_unknown(self):
        bot._eth_cooldown_until = None
        with mock.patch.object(bot, "get_usdt_balance", return_value=None), \
             mock.patch.object(bot, "send_tg") as tg, \
             mock.patch.object(bot, "place_market") as place:
            bot._eth_open("long", 10.0)
        tg.assert_not_called()
        place.assert_not_called()
        self.assertIsNone(bot._eth_cooldown_until)

    def test_eth_open_real_insufficient_balance_still_alerts(self):
        bot._eth_cooldown_until = None
        with mock.patch.object(bot, "get_usdt_balance", return_value=1.0), \
             mock.patch.object(bot, "send_tg") as tg, \
             mock.patch.object(bot, "place_market") as place:
            bot._eth_open("long", 10.0)
        tg.assert_called_once()
        place.assert_not_called()
        self.assertIsNotNone(bot._eth_cooldown_until)
        bot._eth_cooldown_until = None

    def test_doge_open_skips_when_balance_unknown(self):
        bot._doge_cooldown_until = None
        with mock.patch.object(bot, "get_usdt_balance", return_value=None), \
             mock.patch.object(bot, "send_tg") as tg, \
             mock.patch.object(bot, "place_market") as place:
            bot._doge_open("long", 10.0, 20.0)
        tg.assert_not_called()
        place.assert_not_called()
        self.assertIsNone(bot._doge_cooldown_until)


class TestHeartbeatOnQueryFailure(unittest.TestCase):
    def test_heartbeat_reports_failure_not_flat(self):
        bot._next_heartbeat = bot.datetime.now() - bot.timedelta(hours=1)
        with mock.patch.object(bot, "get_usdt_balance", return_value=None), \
             mock.patch.object(bot, "get_position", return_value=None), \
             mock.patch.object(bot, "get_open_orders", return_value=None), \
             mock.patch.object(bot, "send_tg") as tg:
            bot.maybe_heartbeat()
        tg.assert_called_once()
        msg = tg.call_args[0][0]
        self.assertIn("查询失败", msg)
        self.assertNotIn("空仓", msg)


if __name__ == "__main__":
    unittest.main()
