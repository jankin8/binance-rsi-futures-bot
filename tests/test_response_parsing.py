"""接口响应解析防御的单元测试（2026-12-17 维护修复）。

背景：旧版 get_position/get_usdt_balance/get_fill_price/get_mark_price/
fetch_closes 等直接 float(resp["字段"])，接口返回结构异常（缺字段、
非数字、类型变化）时会抛 KeyError/ValueError/TypeError。异常若发生在
开仓成功之后、止盈/止损挂单之前，流程被打断，仓位可能没有止盈保护；
发生在 init() 里则启动直接崩溃。
修复后：解析失败一律按“查询失败”降级（返回 None / 0.0），与
test_query_failure.py 的语义一致，绝不抛错。

不连网（signed_request/public_get 用 mock 替代）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


class TestMalformedAccountQueries(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(bot, "DRY_RUN", False)
        p.start()
        self.addCleanup(p.stop)

    def test_get_position_dict_payload_is_none(self):
        with mock.patch.object(bot, "signed_request",
                               return_value={"code": -1000, "msg": "err"}):
            self.assertIsNone(bot.get_position("ETHUSDT"))

    def test_get_position_missing_fields_is_none(self):
        payload = [{"symbol": "ETHUSDT", "positionAmt": "0.5"}]
        with mock.patch.object(bot, "signed_request", return_value=payload):
            self.assertIsNone(bot.get_position("ETHUSDT"))

    def test_get_position_non_numeric_is_none(self):
        payload = [{"symbol": "ETHUSDT", "positionAmt": "abc",
                    "entryPrice": "3000", "unRealizedProfit": "0"}]
        with mock.patch.object(bot, "signed_request", return_value=payload):
            self.assertIsNone(bot.get_position("ETHUSDT"))

    def test_get_position_non_dict_entries_is_none(self):
        with mock.patch.object(bot, "signed_request", return_value=["ETHUSDT"]):
            self.assertIsNone(bot.get_position("ETHUSDT"))

    def test_get_balance_malformed_is_none(self):
        for payload in ({"asset": "USDT"},
                        [{"asset": "USDT"}],
                        [{"asset": "USDT", "availableBalance": "abc"}],
                        [{"asset": "USDT", "availableBalance": None}]):
            with mock.patch.object(bot, "signed_request", return_value=payload):
                self.assertIsNone(bot.get_usdt_balance(), payload)

    def test_get_fill_price_malformed_is_zero(self):
        for payload in ({"avgPrice": "abc"}, {"avgPrice": None}, [], "ok"):
            with mock.patch.object(bot, "signed_request", return_value=payload):
                self.assertEqual(bot.get_fill_price("ETHUSDT", 1), 0.0, payload)

    def test_get_open_orders_non_list_is_none(self):
        with mock.patch.object(bot, "signed_request",
                               return_value={"code": -1000}):
            self.assertIsNone(bot.get_open_orders("ETHUSDT"))


class TestMalformedMarketData(unittest.TestCase):
    def test_get_mark_price_malformed_is_none(self):
        for payload in ({}, {"markPrice": "abc"}, {"markPrice": "0"}, []):
            with mock.patch.object(bot, "public_get", return_value=payload):
                self.assertIsNone(bot.get_mark_price("ETHUSDT"), payload)

    def test_get_mark_price_valid(self):
        with mock.patch.object(bot, "public_get",
                               return_value={"markPrice": "3000.5"}):
            self.assertEqual(bot.get_mark_price("ETHUSDT"), 3000.5)

    def test_fetch_closes_malformed_is_none(self):
        for payload in ([["1", "2"]], [["1", "2", "3", "4", "abc"]], "err"):
            with mock.patch.object(bot, "public_get", return_value=payload):
                self.assertIsNone(bot.fetch_closes("ETHUSDT", "15m"), payload)

    def test_fetch_closes_valid(self):
        # 开盘时刻须足够新（行情新鲜度守卫会拦截过期 K 线，见
        # test_polling_guards.py）：最后一根为当前形成中的一根
        now_ms = bot._now_ms()
        rows = [[str(now_ms - 900_000), "10", "11", "9", "10.5"],
                [str(now_ms), "10", "12", "9", "11.5"]]
        with mock.patch.object(bot, "public_get", return_value=rows):
            self.assertEqual(bot.fetch_closes("ETHUSDT", "15m"), [10.5, 11.5])

    def test_fetch_ohlcv_malformed_is_none_tuple(self):
        with mock.patch.object(bot, "public_get", return_value=[["1"]]):
            self.assertEqual(bot.fetch_ohlcv("ETHUSDT", "15m"),
                             (None, None, None))

    def test_calc_atr_length_mismatch_is_none(self):
        self.assertIsNone(bot.calc_atr([1.0] * 20, [1.0] * 19, [1.0] * 20))
        self.assertIsNone(bot.calc_atr([1.0] * 20, None, [1.0] * 20))


class TestOrderOkAndHeartbeatParsing(unittest.TestCase):
    def test_is_order_ok_non_dict_is_false(self):
        for res in (None, [], "FILLED", 123):
            self.assertFalse(bot.is_order_ok(res), res)

    def test_heartbeat_stop_order_without_price_does_not_raise(self):
        bot._next_heartbeat = bot.datetime.now() - bot.timedelta(hours=1)
        orders = ["junk", {"type": "STOP_MARKET"}]
        with mock.patch.object(bot, "get_usdt_balance", return_value=100.0), \
             mock.patch.object(bot, "get_position",
                               return_value=(0.5, 3000.0, 1.0)), \
             mock.patch.object(bot, "get_open_orders", return_value=orders), \
             mock.patch.object(bot, "send_tg") as tg:
            bot.maybe_heartbeat()
        msg = tg.call_args[0][0]
        self.assertIn("止损单已挂（触发价未知）", msg)


if __name__ == "__main__":
    unittest.main()
