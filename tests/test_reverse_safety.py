"""反手安全顺序的单元测试（2026-12-17 维护修复）。

背景：旧版 _eth_reverse/_doge_reverse 先 cancel_all_orders 撤掉旧仓的
止盈/止损、再市价平仓。平仓一旦失败（拒单/网络），仓位就失去全部自动
保护裸奔；市价平仓部分成交时还会带着残仓直接开新仓，净额打架。
修复后：先 reduceOnly 平仓 → 确认平干净（持仓归零）→ 才撤残单开新仓；
平仓失败、平后仍有残仓或持仓未知时中止开新仓，原止盈/止损继续保护。

不连网（place_market/get_position/cancel/open 全部 mock）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot

FILLED = {"orderId": 123, "status": "FILLED"}


class TestEthReverseSafety(unittest.TestCase):
    def setUp(self):
        p = mock.patch("rsi_bot_v3.time.sleep")
        p.start()
        self.addCleanup(p.stop)
        bot._eth_last_known_pos = 0.5

    def test_close_failure_keeps_protection(self):
        """平仓失败：不撤单、不开新仓，告警说明原保护仍在。"""
        with mock.patch.object(bot, "place_market", return_value=None), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_eth_open") as open_new, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_reverse(0.5, 10.0, "short", 90.0)
        cancel.assert_not_called()
        open_new.assert_not_called()
        self.assertIn("未撤销", tg.call_args[0][0])

    def test_close_success_flat_then_cancel_and_open(self):
        """平仓成功且已平干净：先平仓、再撤残单、最后开新仓（顺序不可乱）。"""
        manager = mock.Mock()
        with mock.patch.object(bot, "place_market", return_value=FILLED) as place, \
             mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_eth_open") as open_new, \
             mock.patch.object(bot, "send_tg"):
            manager.attach_mock(place, "place")
            manager.attach_mock(cancel, "cancel")
            manager.attach_mock(open_new, "open_new")
            bot._eth_reverse(0.5, 10.0, "short", 90.0)
        # cancel_all_orders 现返回成功标志，bool 判断会多记一笔 __bool__ 调用，只看三步本身
        order = [c[0] for c in manager.mock_calls
                 if c[0] in ("place", "cancel", "open_new")]
        self.assertEqual(order, ["place", "cancel", "open_new"])
        open_new.assert_called_once_with("short", 90.0, is_reversal=True)
        self.assertEqual(bot._eth_last_known_pos, 0.0)

    def test_residual_aborts_open_and_keeps_protection(self):
        """平仓部分成交仍有残仓：不撤单、不开新仓，持仓记忆更新为残仓。"""
        with mock.patch.object(bot, "place_market", return_value=FILLED), \
             mock.patch.object(bot, "get_position", return_value=(0.2, 3000.0, 1.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_eth_open") as open_new, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_reverse(0.5, 10.0, "short", 90.0)
        cancel.assert_not_called()
        open_new.assert_not_called()
        self.assertEqual(bot._eth_last_known_pos, 0.2)
        self.assertIn("未平干净", tg.call_args[0][0])

    def test_unknown_position_after_close_aborts(self):
        """平后持仓查询失败：不假设已平仓，不撤单、不开新仓。"""
        with mock.patch.object(bot, "place_market", return_value=FILLED), \
             mock.patch.object(bot, "get_position", return_value=None), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_eth_open") as open_new, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._eth_reverse(0.5, 10.0, "short", 90.0)
        cancel.assert_not_called()
        open_new.assert_not_called()
        self.assertIn("持仓未知", tg.call_args[0][0])


class TestDogeReverseSafety(unittest.TestCase):
    def setUp(self):
        p = mock.patch("rsi_bot_v3.time.sleep")
        p.start()
        self.addCleanup(p.stop)
        bot._doge_last_known_pos = 1000.0

    def test_close_failure_keeps_protection(self):
        with mock.patch.object(bot, "place_market", return_value=None), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_doge_open") as open_new, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._doge_reverse(1000.0, 5.0, "short", 90.0, 85.0)
        cancel.assert_not_called()
        open_new.assert_not_called()
        self.assertIn("未撤销", tg.call_args[0][0])

    def test_residual_aborts_open_and_keeps_protection(self):
        with mock.patch.object(bot, "place_market", return_value=FILLED), \
             mock.patch.object(bot, "get_position", return_value=(300.0, 0.3, 1.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_doge_open") as open_new, \
             mock.patch.object(bot, "send_tg") as tg:
            bot._doge_reverse(1000.0, 5.0, "short", 90.0, 85.0)
        cancel.assert_not_called()
        open_new.assert_not_called()
        self.assertEqual(bot._doge_last_known_pos, 300.0)
        self.assertIn("未平干净", tg.call_args[0][0])

    def test_close_success_flat_then_cancel_and_open(self):
        with mock.patch.object(bot, "place_market", return_value=FILLED), \
             mock.patch.object(bot, "get_position", return_value=(0.0, 0.0, 0.0)), \
             mock.patch.object(bot, "cancel_all_orders") as cancel, \
             mock.patch.object(bot, "_doge_open") as open_new, \
             mock.patch.object(bot, "send_tg"):
            bot._doge_reverse(-1000.0, -5.0, "long", 10.0, 15.0)
        cancel.assert_called_once()
        open_new.assert_called_once_with("long", 10.0, 15.0, is_reversal=True)
        self.assertEqual(bot._doge_last_known_pos, 0.0)


if __name__ == "__main__":
    unittest.main()
