"""开仓防护的单元测试（2026-12-18 维护修复）。

背景三处隐患：
1. 开仓/反手失败不进冷却：持久性拒单（保证金不足、名义太小、密钥失效）
   下，信号未变时每轮轮询（2 秒）都会重复下单并刷屏 TG，还锤接口权重。
   修复后失败进 OPEN_FAIL_COOLDOWN（5 分钟）冷却，TG 注明重试时间。
2. ETH/DOGE 开仓缺少防多开复查：check 阶段的持仓快照到真正下单之间
   隔着余额/价格查询，期间持仓变化（手动开仓、残仓浮现）会叠加仓位。
   修复后与 BTC 对齐：下单前最后一刻再查持仓，未知不开、已有仓拦截。
3. BTC 持仓归零检测不撤残单：残留 reduceOnly 止盈单会在日后手动开仓时
   误平新仓。修复后与 ETH/DOGE 对齐：归零时撤销残留挂单。

不连网（下单/查询全部 mock）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


def _cooldown_active(until) -> bool:
    return until is not None and until > bot.datetime.now()


class TestOpenFailureCooldown(unittest.TestCase):
    def setUp(self):
        p = mock.patch("rsi_bot_v3.time.sleep")
        p.start()
        self.addCleanup(p.stop)
        bot._btc_cooldown_until = None
        bot._eth_cooldown_until = None
        bot._doge_cooldown_until = None

    def test_btc_open_failure_sets_cooldown(self):
        with mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "get_usdt_balance", return_value=1000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=100000.0), \
             mock.patch.object(bot, "cancel_all_orders", return_value=True), \
             mock.patch.object(bot, "place_market", return_value=None), \
             mock.patch.object(bot, "send_tg") as tg:
            bot._btc_open("BUY", 15.0)
        self.assertTrue(_cooldown_active(bot._btc_cooldown_until))
        self.assertIn("分钟后重试", tg.call_args[0][0])

    def test_eth_open_failure_sets_cooldown(self):
        with mock.patch.object(bot, "get_usdt_balance", return_value=100000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=3000.0), \
             mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders"), \
             mock.patch.object(bot, "place_market", return_value=None), \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_open("long", 10.0)
        self.assertTrue(_cooldown_active(bot._eth_cooldown_until))
        self.assertIn("分钟后重试", tg.call_args[0][0])

    def test_doge_open_failure_sets_cooldown(self):
        with mock.patch.object(bot, "get_usdt_balance", return_value=100000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=0.3), \
             mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders"), \
             mock.patch.object(bot, "place_market", return_value=None), \
             mock.patch.object(bot, "send_tg") as tg:
            bot._doge_open("long", 10.0, 15.0)
        self.assertTrue(_cooldown_active(bot._doge_cooldown_until))
        self.assertIn("分钟后重试", tg.call_args[0][0])

    def test_eth_reverse_close_failure_sets_cooldown(self):
        with mock.patch.object(bot, "place_market", return_value=None), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_eth_open") as open_new, \
             mock.patch.object(bot, "send_tg"):
            bot._eth_reverse(0.5, 10.0, "short", 90.0)
        cancel.assert_not_called()
        open_new.assert_not_called()
        self.assertTrue(_cooldown_active(bot._eth_cooldown_until))

    def test_doge_reverse_residual_sets_cooldown(self):
        with mock.patch.object(bot, "place_market",
                               return_value={"orderId": 1, "status": "FILLED"}), \
             mock.patch.object(bot, "get_position", return_value=(300.0, 0.3, 1.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_doge_open") as open_new, \
             mock.patch.object(bot, "send_tg"):
            bot._doge_reverse(1000.0, 5.0, "short", 90.0, 85.0)
        cancel.assert_not_called()
        open_new.assert_not_called()
        self.assertTrue(_cooldown_active(bot._doge_cooldown_until))


class TestOpenRecheck(unittest.TestCase):
    """下单前复查：已有仓位拦截多开，持仓未知不开仓（均不撤单、不下单）。"""

    def setUp(self):
        p = mock.patch("rsi_bot_v3.time.sleep")
        p.start()
        self.addCleanup(p.stop)
        bot._eth_cooldown_until = None
        bot._doge_cooldown_until = None

    def test_eth_open_blocked_when_position_appears(self):
        with mock.patch.object(bot, "get_usdt_balance", return_value=100000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=3000.0), \
             mock.patch.object(bot, "get_position", return_value=(0.5, 3000.0, 1.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "place_market") as place, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_open("long", 10.0)
        place.assert_not_called()
        cancel.assert_not_called()
        self.assertIn("防爆拦截", tg.call_args[0][0])
        self.assertTrue(_cooldown_active(bot._eth_cooldown_until))
        self.assertEqual(bot._eth_last_known_pos, 0.5)

    def test_eth_open_skips_when_recheck_unknown(self):
        with mock.patch.object(bot, "get_usdt_balance", return_value=100000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=3000.0), \
             mock.patch.object(bot, "get_position", return_value=None), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "place_market") as place, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_open("long", 10.0)
        place.assert_not_called()
        cancel.assert_not_called()
        tg.assert_not_called()

    def test_doge_open_blocked_when_position_appears(self):
        with mock.patch.object(bot, "get_usdt_balance", return_value=100000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=0.3), \
             mock.patch.object(bot, "get_position", return_value=(-1000.0, 0.3, 1.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "place_market") as place, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._doge_open("long", 10.0, 15.0)
        place.assert_not_called()
        cancel.assert_not_called()
        self.assertIn("防爆拦截", tg.call_args[0][0])
        self.assertTrue(_cooldown_active(bot._doge_cooldown_until))


class TestBtcZeroDetectionCancels(unittest.TestCase):
    def test_btc_zero_detection_cancels_residual_orders(self):
        bot._btc_cooldown_until = None
        bot._btc_last_known_pos = 0.01
        with mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "send_tg") as tg:
            bot.check_btc()
        cancel.assert_called_once_with(bot.BTC_SYMBOL)
        self.assertIn("已自动撤销残留挂单", tg.call_args[0][0])
        self.assertEqual(bot._btc_last_known_pos, 0.0)
        self.assertTrue(_cooldown_active(bot._btc_cooldown_until))


if __name__ == "__main__":
    unittest.main()
