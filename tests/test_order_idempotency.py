"""下单幂等保护的单元测试（2026-12-16 维护修复）。

背景：旧版 signed_request 对下单 POST 遇 5xx/断网直接重试。若订单其实
已被币安执行、只是响应丢了，重试会再下一单 → 重复开仓（仓位翻倍）。
修复：下单自动带 newClientOrderId（同一笔逻辑订单的重试共用）；
5xx/断网这类“结果未知”的失败后，重试前先凭该 ID 查单——
查到订单直接返回（不再重发）；币安明确 -2013 不存在才重发；
查单也失败则放弃本次下单，绝不盲目重发。429/418/-1021/业务拒单
都是币安明确未执行的响应，不触发查单、行为不变。

不连网（requests 用 mock 替代）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests as requests_lib

import rsi_bot_v3 as bot


class FakeResp:
    """最小化的 requests.Response 替身。"""

    def __init__(self, status_code, payload=None, text="", headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._payload


ORDER_OK = {"orderId": 12345, "status": "FILLED", "avgPrice": "100.0",
            "executedQty": "0.5"}
NOT_EXIST = FakeResp(400, {"code": -2013, "msg": "Order does not exist."},
                     text='{"code":-2013,"msg":"Order does not exist."}')


class TestOrderIdempotency(unittest.TestCase):
    def setUp(self):
        sleep_patch = mock.patch.object(bot.time, "sleep", lambda *_: None)
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)
        keys = mock.patch.multiple(bot, BINANCE_API_KEY="k", BINANCE_SECRET_KEY="s",
                                   DRY_RUN=False)
        keys.start()
        self.addCleanup(keys.stop)

    def test_client_order_id_format(self):
        cid = bot._new_client_order_id()
        self.assertLessEqual(len(cid), 36)
        self.assertRegex(cid, r"^[\.A-Z\:/a-z0-9_-]{1,36}$")
        self.assertNotEqual(cid, bot._new_client_order_id())

    def test_success_first_try_carries_client_id(self):
        with mock.patch.object(bot.requests, "post",
                               return_value=FakeResp(200, ORDER_OK)) as post, \
             mock.patch.object(bot.requests, "get") as get:
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"})
        self.assertEqual(res, ORDER_OK)
        post.assert_called_once()
        get.assert_not_called()  # 一次成功不查单
        self.assertIn("newClientOrderId", post.call_args.kwargs["params"])

    def test_ambiguous_then_found_returns_existing_order(self):
        # 断网（结果未知）→ 查单发现订单已执行 → 返回原订单，绝不重发
        with mock.patch.object(bot.requests, "post",
                               side_effect=requests_lib.ConnectionError("boom")) as post, \
             mock.patch.object(bot.requests, "get",
                               return_value=FakeResp(200, ORDER_OK)) as get:
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"})
        self.assertEqual(res, ORDER_OK)
        post.assert_called_once()
        get.assert_called_once()
        # 查单用的是下单时同一个幂等键
        cid = post.call_args.kwargs["params"]["newClientOrderId"]
        self.assertEqual(get.call_args.kwargs["params"]["origClientOrderId"], cid)

    def test_ambiguous_then_not_exist_resends_with_same_id(self):
        seq = [FakeResp(503, text="busy"), FakeResp(200, ORDER_OK)]
        with mock.patch.object(bot.requests, "post", side_effect=seq) as post, \
             mock.patch.object(bot.requests, "get", return_value=NOT_EXIST):
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"})
        self.assertEqual(res, ORDER_OK)
        self.assertEqual(post.call_count, 2)
        cids = [c.kwargs["params"]["newClientOrderId"] for c in post.call_args_list]
        self.assertEqual(cids[0], cids[1])

    def test_ambiguous_and_query_fails_abandons_without_resend(self):
        # 下单 5xx + 查单也 5xx（查不到结论）：放弃本次下单，POST 只发一次
        with mock.patch.object(bot.requests, "post",
                               return_value=FakeResp(503, text="busy")) as post, \
             mock.patch.object(bot.requests, "get",
                               return_value=FakeResp(503, text="busy")):
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"})
        self.assertIsNone(res)
        post.assert_called_once()
        self.assertIn("重复开仓", bot._last_api_error)

    def test_duplicate_rejection_recovers_original_order(self):
        # 查单说不存在（竞态）→ 重发被币安以 duplicate 拒 → 再查单拿回原订单
        dup = FakeResp(400, {"code": -4116, "msg": "Client order id is duplicate."},
                       text='{"code":-4116,"msg":"Client order id is duplicate."}')
        post_seq = [FakeResp(503, text="busy"), dup]
        get_seq = [NOT_EXIST, FakeResp(200, ORDER_OK)]
        with mock.patch.object(bot.requests, "post", side_effect=post_seq) as post, \
             mock.patch.object(bot.requests, "get", side_effect=get_seq) as get:
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"})
        self.assertEqual(res, ORDER_OK)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(get.call_count, 2)

    def test_business_reject_does_not_query(self):
        # 业务拒单是币安明确未执行：不查单、直接失败（行为与旧版一致）
        reject = FakeResp(400, {"code": -2019, "msg": "Margin is insufficient"},
                          text='{"code":-2019,"msg":"Margin is insufficient"}')
        with mock.patch.object(bot.requests, "post", return_value=reject) as post, \
             mock.patch.object(bot.requests, "get") as get:
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"})
        self.assertIsNone(res)
        post.assert_called_once()
        get.assert_not_called()

    def test_non_order_post_has_no_client_id_and_retries_directly(self):
        # 设置类 POST（杠杆）本身幂等：不带幂等键，5xx 直接重试、不查单
        seq = [FakeResp(503, text="busy"), FakeResp(200, {"leverage": 20})]
        with mock.patch.object(bot.requests, "post", side_effect=seq) as post, \
             mock.patch.object(bot.requests, "get") as get:
            res = bot.signed_request("POST", "/fapi/v1/leverage",
                                     {"symbol": "ETHUSDT", "leverage": 20})
        self.assertEqual(res, {"leverage": 20})
        self.assertEqual(post.call_count, 2)
        get.assert_not_called()
        for c in post.call_args_list:
            self.assertNotIn("newClientOrderId", c.kwargs["params"])

    def test_retries_exhausted_ambiguous_final_query_recovers(self):
        # 4 次下单全 5xx、期间查单均 -2013（竞态下订单最后才落库）：
        # 收尾查单确认订单存在 → 如实返回，不误报下单失败
        get_seq = [NOT_EXIST, NOT_EXIST, NOT_EXIST, FakeResp(200, ORDER_OK)]
        with mock.patch.object(bot.requests, "post",
                               return_value=FakeResp(503, text="busy")) as post, \
             mock.patch.object(bot.requests, "get", side_effect=get_seq):
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "ETHUSDT"})
        self.assertEqual(res, ORDER_OK)
        self.assertEqual(post.call_count, 4)


if __name__ == "__main__":
    unittest.main()
