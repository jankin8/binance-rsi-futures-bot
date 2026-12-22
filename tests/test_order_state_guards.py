"""订单状态确认的单元测试（2026-12-22 维护修复）。

背景三处隐患：
1. 查单误读旧错误：_query_order_by_client_id 靠 _last_api_error 里有
   没有 -2013 判断“订单确认不存在”；若本次查单返回结构异常的成功
   响应（不更新失败原因），上一笔残留的 -2013 会被误当成本次结论，
   放行重复下单。现查单前先清旧错误，签名请求成功也清旧失败原因。
2. TP/SL 重试可能重复挂单：上一笔可能其实已挂上、只是响应丢了或
   返回非成功状态，旧版直接重试会挂出第二张同价保护单，多出的单
   在仓位平掉后成孤儿单、可能误平日后的新仓。现重试前先查挂单
   列表：已存在确认成功、确认不存在才重试、查询失败停止重试告警。
3. 撤单只看 DELETE 返回：返回成功不等于真的撤净。现回读挂单列表
   确认，仍有残单或回读失败都按撤单失败处理（中止开新仓）。

不连网（接口全部 mock）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot

ORDER_OK = {"orderId": 12345, "status": "NEW"}
TP_ORDER = {"side": "SELL", "type": "LIMIT", "price": "3015.00",
            "origQty": "2.00"}


class FakeResp:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text
        self.headers = {}

    def json(self):
        return self._payload


class Base(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(bot.time, "sleep", lambda *_: None),
                  mock.patch.object(bot, "DRY_RUN", False)):
            p.start()
            self.addCleanup(p.stop)
        bot._last_api_error = ""
        self.addCleanup(setattr, bot, "_last_api_error", "")


class TestQueryOrderStaleError(Base):
    def test_stale_not_exist_error_not_reused(self):
        # 上一笔残留的 -2013 + 本次查单返回结构异常的成功响应（{}）：
        # 不能误判为“确认不存在”放行重发
        bot._last_api_error = 'HTTP 400 {"code":-2013,"msg":"Order does not exist."}'
        with mock.patch.object(bot, "signed_request", return_value={}):
            found, not_exist = bot._query_order_by_client_id("ETHUSDT", "rsiabc")
        self.assertIsNone(found)
        self.assertFalse(not_exist)

    def test_fresh_not_exist_still_recognized(self):
        def fake_signed(*a, **k):
            bot._last_api_error = 'HTTP 400 {"code":-2013}'
            return None
        with mock.patch.object(bot, "signed_request", side_effect=fake_signed):
            found, not_exist = bot._query_order_by_client_id("ETHUSDT", "rsiabc")
        self.assertIsNone(found)
        self.assertTrue(not_exist)

    def test_found_order_returned(self):
        with mock.patch.object(bot, "signed_request", return_value=ORDER_OK):
            found, not_exist = bot._query_order_by_client_id("ETHUSDT", "rsiabc")
        self.assertEqual(found, ORDER_OK)
        self.assertFalse(not_exist)

    def test_signed_success_clears_stale_error(self):
        bot._last_api_error = "HTTP 400 旧失败"
        with mock.patch.multiple(bot, BINANCE_API_KEY="k",
                                 BINANCE_SECRET_KEY="s"), \
             mock.patch.object(bot.requests, "post",
                               return_value=FakeResp(200, {"leverage": 20})):
            res = bot.signed_request("POST", "/fapi/v1/leverage",
                                     {"symbol": "ETHUSDT", "leverage": 20})
        self.assertEqual(res, {"leverage": 20})
        self.assertEqual(bot._last_api_error, "")


class TestProtectiveOrderState(Base):
    def state(self, orders):
        with mock.patch.object(bot, "get_open_orders", return_value=orders):
            return bot._protective_order_state(
                "ETHUSDT", "SELL", "LIMIT", "price", "3015.00", "2.00")

    def test_matching_order_exists(self):
        self.assertTrue(self.state([TP_ORDER]))

    def test_empty_means_absent(self):
        self.assertFalse(self.state([]))

    def test_query_failure_is_unknown(self):
        self.assertIsNone(self.state(None))

    def test_mismatched_price_qty_side_type_not_matched(self):
        for diff in ({"price": "3100.00"}, {"origQty": "1.00"},
                     {"side": "BUY"}, {"type": "STOP_MARKET"}):
            order = {**TP_ORDER, **diff}
            self.assertFalse(self.state([order]), diff)

    def test_malformed_entries_ignored(self):
        self.assertFalse(self.state(["junk", {"side": "SELL"}]))
        self.assertTrue(self.state(["junk", TP_ORDER]))


class TestProtectiveRetry(Base):
    def place(self, place_fn):
        return bot._place_protective_with_retry(
            "ETHUSDT", "ETH 止盈", "SELL", "LIMIT", "price",
            "3015.00", "2.00", 3, place_fn)

    def test_first_try_success_no_query(self):
        place = mock.Mock(return_value=ORDER_OK)
        with mock.patch.object(bot, "get_open_orders") as query:
            self.assertTrue(self.place(place))
        place.assert_called_once()
        query.assert_not_called()

    def test_retry_finds_existing_order_no_duplicate(self):
        # 第一笔响应丢失（返回 None）但其实已挂上：重试前查单确认，
        # 不再挂第二张
        place = mock.Mock(return_value=None)
        with mock.patch.object(bot, "get_open_orders", return_value=[TP_ORDER]):
            self.assertTrue(self.place(place))
        place.assert_called_once()

    def test_retry_unknown_state_stops(self):
        place = mock.Mock(return_value=None)
        with mock.patch.object(bot, "get_open_orders", return_value=None):
            self.assertFalse(self.place(place))
        place.assert_called_once()
        self.assertIn("防重复挂单", bot._last_api_error)

    def test_retry_absent_then_success(self):
        place = mock.Mock(side_effect=[None, ORDER_OK])
        with mock.patch.object(bot, "get_open_orders", return_value=[]):
            self.assertTrue(self.place(place))
        self.assertEqual(place.call_count, 2)

    def test_retry_exhausted(self):
        place = mock.Mock(return_value=None)
        with mock.patch.object(bot, "get_open_orders", return_value=[]):
            self.assertFalse(self.place(place))
        self.assertEqual(place.call_count, 3)

    def test_atr_stop_loss_no_duplicate_on_retry(self):
        # ATR 不可用降级用上限 3%：止损价 = 3000×0.97 = 2910.00
        sl_order = {"side": "SELL", "type": "STOP_MARKET",
                    "stopPrice": "2910.00", "closePosition": True}
        with mock.patch.object(bot, "fetch_ohlcv",
                               return_value=(None, None, None)), \
             mock.patch.object(bot, "place_stop_market",
                               return_value=None) as place, \
             mock.patch.object(bot, "get_open_orders", return_value=[sl_order]):
            ok, status = bot.place_atr_stop_loss(
                "ETHUSDT", "ETH", "SELL", "long", 3000.0, "2.00",
                14, 2.0, 0.01, 0.03, 2, "15m", 3)
        self.assertTrue(ok)
        self.assertIn("止损已挂出", status)
        place.assert_called_once()


class TestCancelVerification(Base):
    def test_cancel_verified_empty(self):
        with mock.patch.object(bot, "signed_request",
                               side_effect=[{"code": 200}, []]):
            self.assertTrue(bot.cancel_all_orders("ETHUSDT"))

    def test_cancel_with_remaining_orders_fails(self):
        with mock.patch.object(bot, "signed_request",
                               side_effect=[{"code": 200}, [TP_ORDER]]):
            self.assertFalse(bot.cancel_all_orders("ETHUSDT"))
        self.assertIn("未撤净", bot._last_api_error)

    def test_cancel_unverifiable_fails(self):
        # 回读查询失败（signed_request 返回 None → get_open_orders 为 None）
        with mock.patch.object(bot, "signed_request",
                               side_effect=[{"code": 200}, None]):
            self.assertFalse(bot.cancel_all_orders("ETHUSDT"))
        self.assertIn("无法确认", bot._last_api_error)


class TestBtcTpNoDuplicate(Base):
    def test_btc_open_tp_confirmed_via_query(self):
        # BTC 开仓后止盈第一笔响应丢失但已挂上：查单确认，不重复挂，
        # 战报如实显示止盈已挂出
        tp_order = {"side": "SELL", "type": "LIMIT", "price": "100500.0",
                    "origQty": "0.010"}
        with mock.patch.object(bot, "get_position",
                               side_effect=[(0.0, 0.0, 0.0),
                                            (0.010, 100000.0, 0.0)]), \
             mock.patch.object(bot, "get_usdt_balance", return_value=1000.0), \
             mock.patch.object(bot, "get_mark_price", return_value=100000.0), \
             mock.patch.object(bot, "cancel_all_orders", return_value=True), \
             mock.patch.object(bot, "place_market",
                               return_value={"orderId": 1, "status": "FILLED"}), \
             mock.patch.object(bot, "get_fill_price", return_value=100000.0), \
             mock.patch.object(bot, "place_limit_reduce",
                               return_value=None) as place_tp, \
             mock.patch.object(bot, "get_open_orders", return_value=[tp_order]), \
             mock.patch.object(bot, "send_tg") as tg:
            bot._btc_open("BUY", 15.0)
        place_tp.assert_called_once()
        self.assertIn("止盈已挂出", tg.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
