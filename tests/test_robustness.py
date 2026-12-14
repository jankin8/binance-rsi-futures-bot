"""稳健性改进的单元测试：时间同步偏移、退避策略、启动配置校验、签名请求重试、SIGTERM 优雅停机。

不连网（requests 用 mock 替代）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot
from rsi_bot_v3 import _backoff_seconds, _calc_time_offset, validate_config


class FakeResp:
    """最小化的 requests.Response 替身。"""

    def __init__(self, status_code, payload=None, text="", headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._payload


class TestTimeOffset(unittest.TestCase):
    def test_midpoint_estimate(self):
        # 请求 9000 发出、9200 收到，服务器时刻 10000 → 偏移 900
        self.assertEqual(_calc_time_offset(10000, 9000, 9200), 900)

    def test_zero_rtt(self):
        self.assertEqual(_calc_time_offset(5000, 5000, 5000), 0)

    def test_local_clock_ahead(self):
        self.assertEqual(_calc_time_offset(9000, 10000, 10000), -1000)


class TestBackoff(unittest.TestCase):
    def test_429_grows_and_caps(self):
        self.assertEqual(_backoff_seconds(429, 0), 2.0)
        self.assertEqual(_backoff_seconds(429, 2), 8.0)
        self.assertEqual(_backoff_seconds(429, 10), 30.0)

    def test_418_waits_60(self):
        self.assertEqual(_backoff_seconds(418, 0), 60.0)

    def test_retry_after_wins_and_caps(self):
        self.assertEqual(_backoff_seconds(429, 0, retry_after=5), 5.0)
        self.assertEqual(_backoff_seconds(429, 0, retry_after=999), 120.0)

    def test_5xx_backoff(self):
        self.assertEqual(_backoff_seconds(503, 0), 1.0)
        self.assertEqual(_backoff_seconds(503, 1), 2.0)
        self.assertEqual(_backoff_seconds(503, 10), 8.0)


class TestValidateConfig(unittest.TestCase):
    def _patched(self, **kw):
        base = {"BINANCE_API_KEY": "k", "BINANCE_SECRET_KEY": "s"}
        base.update(kw)
        return mock.patch.multiple(bot, **base)

    def test_missing_keys_reported(self):
        with mock.patch.multiple(bot, BINANCE_API_KEY="", BINANCE_SECRET_KEY=""):
            problems = validate_config()
        self.assertTrue(any("BINANCE_API_KEY" in p for p in problems))
        self.assertTrue(any("BINANCE_SECRET_KEY" in p for p in problems))

    def test_sane_defaults_pass(self):
        with self._patched():
            self.assertEqual(validate_config(), [])

    def test_inverted_rsi_thresholds(self):
        with self._patched(BTC_RSI_BUY=90):
            problems = validate_config()
        self.assertTrue(any("BTC_RSI_BUY" in p for p in problems))

    def test_sl_range_inverted(self):
        with self._patched(ETH_SL_MIN_PCT=0.05):  # > ETH_SL_MAX_PCT=0.03
            problems = validate_config()
        self.assertTrue(any("ETH" in p and "止损" in p for p in problems))

    def test_bad_leverage(self):
        with self._patched(ETH_LEVERAGE=0):
            problems = validate_config()
        self.assertTrue(any("ETH_LEVERAGE" in p for p in problems))


class TestSignedRequestRetry(unittest.TestCase):
    def setUp(self):
        sleep_patch = mock.patch.object(bot.time, "sleep", lambda *_: None)
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)
        keys = mock.patch.multiple(bot, BINANCE_API_KEY="k", BINANCE_SECRET_KEY="s")
        keys.start()
        self.addCleanup(keys.stop)

    def test_5xx_then_success(self):
        seq = [FakeResp(503, text="busy"), FakeResp(200, {"ok": 1})]
        with mock.patch.object(bot.requests, "post", side_effect=seq) as post:
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "BTCUSDT"})
        self.assertEqual(res, {"ok": 1})
        self.assertEqual(post.call_count, 2)

    def test_minus_1021_resyncs_and_retries(self):
        seq = [FakeResp(400, {"code": -1021, "msg": "Timestamp outside recvWindow"}),
               FakeResp(200, {"ok": 2})]
        with mock.patch.object(bot.requests, "get", side_effect=seq) as get, \
             mock.patch.object(bot, "sync_server_time", return_value=True) as sync:
            res = bot.signed_request("GET", "/fapi/v2/account")
        self.assertEqual(res, {"ok": 2})
        self.assertEqual(get.call_count, 2)
        sync.assert_called_once()

    def test_business_reject_returns_none(self):
        seq = [FakeResp(400, {"code": -2019, "msg": "Margin is insufficient"})]
        with mock.patch.object(bot.requests, "post", side_effect=seq) as post:
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "BTCUSDT"})
        self.assertIsNone(res)
        self.assertEqual(post.call_count, 1)

    def test_fresh_timestamp_each_attempt(self):
        seq = [FakeResp(503, text="busy"), FakeResp(200, {"ok": 3})]
        stamps = []

        def fake_post(url, params=None, headers=None, timeout=None):
            stamps.append(params["timestamp"])
            return seq[len(stamps) - 1]

        # 用递增的假时钟（logging 内部也会调 time.time()，故不假设精确值，
        # 只断言两次尝试的时间戳不同且递增 —— 即每次尝试都重新签名）
        counter = [1000.0]

        def fake_time():
            counter[0] += 1.0
            return counter[0]

        with mock.patch.object(bot.requests, "post", side_effect=fake_post), \
             mock.patch.object(bot.time, "time", side_effect=fake_time):
            res = bot.signed_request("POST", "/fapi/v1/order", {"symbol": "BTCUSDT"})
        self.assertEqual(res, {"ok": 3})
        self.assertEqual(len(stamps), 2)
        self.assertGreater(stamps[1], stamps[0])


class TestGracefulShutdown(unittest.TestCase):
    """SIGTERM 优雅停机：信号只置标志位，分片睡眠可被打断，收尾发 TG 通知。"""

    def setUp(self):
        bot._stop_requested = False

    def tearDown(self):
        bot._stop_requested = False

    def test_sigterm_handler_sets_flag(self):
        self.assertFalse(bot._stop_requested)
        bot._handle_sigterm(15, None)
        self.assertTrue(bot._stop_requested)

    def test_sleep_returns_false_when_not_stopped(self):
        self.assertFalse(bot._sleep_interruptible(0.05))

    def test_sleep_interrupted_by_stop_flag(self):
        bot._stop_requested = True
        # 标志已置位时不应真的睡满 60 秒
        self.assertTrue(bot._sleep_interruptible(60))

    def test_shutdown_notifies_via_tg(self):
        with mock.patch.object(bot, "send_tg") as tg:
            bot._shutdown_gracefully()
        tg.assert_called_once()
        self.assertIn("SIGTERM", tg.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
