"""轮询守卫的单元测试（2026-12-20 维护改进）。

三项保护，均为纯防御、不改变策略参数与信号口径：
1. 单标的故障隔离（_run_guarded）：旧版主循环把三个标的检查串在同一个
   try 里，BTC 检查抛异常时 ETH/DOGE 本轮全部跳过，持久性故障会让
   另外两个标的的持仓监测陪绑停摆。现每标的单独兜底。
2. K 线新鲜度守卫（_klines_fresh）：交易所维护/代理缓存返回冻结旧
   K 线时，RSI 会停在历史极值上按过期信号开仓；过期数据本轮跳过。
3. 公共接口限流冷却（public_get 429/418）：旧版公共接口被限流只打印
   一行，主循环每 2 秒照常重试，在 IP 封禁期持续请求延长封禁；现
   进入全局冷却，冷却期内公共请求直接跳过。

不连网（requests/public_get 用 mock 替代）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


class TestRunGuarded(unittest.TestCase):
    def setUp(self):
        bot._loop_error_last_msg = ""
        bot._loop_error_last_alert_ts = 0.0

    def test_success_returns_true_no_alert(self):
        called = []
        with mock.patch.object(bot, "send_tg") as tg:
            ok = bot._run_guarded("BTC", lambda: called.append(1))
        self.assertTrue(ok)
        self.assertEqual(called, [1])
        tg.assert_not_called()

    def test_exception_returns_false_and_alerts_with_label(self):
        def boom():
            raise RuntimeError("kline shape changed")
        with mock.patch.object(bot, "send_tg") as tg:
            ok = bot._run_guarded("BTC", boom)
        self.assertFalse(ok)
        tg.assert_called_once()
        self.assertIn("BTC", tg.call_args[0][0])

    def test_one_symbol_failure_does_not_starve_others(self):
        # 模拟主循环一轮的组合：BTC 抛异常，ETH/DOGE 仍须被检查
        ran = []

        def boom():
            raise RuntimeError("boom")
        with mock.patch.object(bot, "send_tg"):
            bot._run_guarded("BTC", boom)
            bot._run_guarded("ETH", lambda: ran.append("ETH"))
            bot._run_guarded("DOGE", lambda: ran.append("DOGE"))
        self.assertEqual(ran, ["ETH", "DOGE"])

    def test_same_symbol_same_error_throttled(self):
        def boom():
            raise RuntimeError("boom")
        with mock.patch.object(bot, "send_tg") as tg:
            bot._run_guarded("BTC", boom)
            bot._run_guarded("BTC", boom)
        tg.assert_called_once()

    def test_different_symbol_error_alerts_separately(self):
        def boom():
            raise RuntimeError("boom")
        with mock.patch.object(bot, "send_tg") as tg:
            bot._run_guarded("BTC", boom)
            bot._run_guarded("ETH", boom)
        self.assertEqual(tg.call_count, 2)


class TestKlineFreshness(unittest.TestCase):
    NOW = 1_700_000_000_000  # 固定基准时刻，测试不依赖真实时钟

    def _rows(self, last_open_ms):
        return [[str(last_open_ms - 900_000), "10", "11", "9", "10.5"],
                [str(last_open_ms), "10", "12", "9", "11.5"]]

    def test_interval_parsing(self):
        self.assertEqual(bot._interval_ms("15m"), 900_000)
        self.assertEqual(bot._interval_ms("1h"), 3_600_000)
        self.assertEqual(bot._interval_ms("1d"), 86_400_000)
        self.assertIsNone(bot._interval_ms("bogus"))
        self.assertIsNone(bot._interval_ms(""))

    def test_forming_candle_is_fresh(self):
        # 最后一根为当前形成中的一根（开盘在 1 个周期内）
        self.assertTrue(bot._klines_fresh(self._rows(self.NOW - 60_000),
                                          "15m", self.NOW))

    def test_one_interval_behind_still_fresh(self):
        self.assertTrue(bot._klines_fresh(self._rows(self.NOW - 900_000),
                                          "15m", self.NOW))

    def test_stale_beyond_two_intervals_rejected(self):
        self.assertFalse(bot._klines_fresh(self._rows(self.NOW - 3 * 900_000),
                                           "15m", self.NOW))

    def test_future_dated_rejected(self):
        self.assertFalse(bot._klines_fresh(self._rows(self.NOW + 2 * 900_000),
                                           "15m", self.NOW))

    def test_malformed_open_time_rejected(self):
        self.assertFalse(bot._klines_fresh([["x", "1"]], "15m", self.NOW))
        self.assertFalse(bot._klines_fresh([], "15m", self.NOW))

    def test_unknown_interval_not_blocked(self):
        # 自定义周期无法解析时不拦截，避免守卫误伤正常数据
        self.assertTrue(bot._klines_fresh(self._rows(self.NOW - 10 ** 12),
                                          "bogus", self.NOW))

    def test_fetch_closes_stale_is_none(self):
        rows = self._rows(self.NOW - 10 * 900_000)
        with mock.patch.object(bot, "public_get", return_value=rows), \
             mock.patch.object(bot, "_now_ms", return_value=self.NOW):
            self.assertIsNone(bot.fetch_closes("ETHUSDT", "15m"))

    def test_fetch_closes_fresh_passes(self):
        rows = self._rows(self.NOW - 60_000)
        with mock.patch.object(bot, "public_get", return_value=rows), \
             mock.patch.object(bot, "_now_ms", return_value=self.NOW):
            self.assertEqual(bot.fetch_closes("ETHUSDT", "15m"), [10.5, 11.5])

    def test_fetch_ohlcv_stale_is_none_tuple(self):
        rows = self._rows(self.NOW - 10 * 900_000)
        with mock.patch.object(bot, "public_get", return_value=rows), \
             mock.patch.object(bot, "_now_ms", return_value=self.NOW):
            self.assertEqual(bot.fetch_ohlcv("ETHUSDT", "15m"),
                             (None, None, None))


class _FakeResp:
    def __init__(self, status_code, payload=None, headers=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._payload


class TestPublicRateLimitCooldown(unittest.TestCase):
    def setUp(self):
        bot._public_cooldown_until = 0.0

    def tearDown(self):
        bot._public_cooldown_until = 0.0

    def test_429_sets_cooldown_and_skips_next_requests(self):
        resp = _FakeResp(429, headers={"Retry-After": "30"}, text="rate limited")
        with mock.patch.object(bot.requests, "get", return_value=resp) as get:
            self.assertIsNone(bot.public_get("/fapi/v1/klines"))
            self.assertTrue(bot._public_cooldown_active())
            # 冷却期内后续公共请求不再发出（不锤接口延长封禁）
            self.assertIsNone(bot.public_get("/fapi/v1/premiumIndex"))
            self.assertEqual(get.call_count, 1)

    def test_418_sets_cooldown(self):
        resp = _FakeResp(418, text="banned")
        with mock.patch.object(bot.requests, "get", return_value=resp):
            self.assertIsNone(bot.public_get("/fapi/v1/klines"))
        self.assertTrue(bot._public_cooldown_active())

    def test_requests_resume_after_cooldown_expires(self):
        bot._public_cooldown_until = bot.time.time() - 1  # 已过期
        resp = _FakeResp(200, payload={"ok": True})
        with mock.patch.object(bot.requests, "get", return_value=resp) as get:
            self.assertEqual(bot.public_get("/fapi/v1/klines"), {"ok": True})
            get.assert_called_once()

    def test_cooldown_only_extends(self):
        bot._set_public_cooldown(100, now=1000.0)
        bot._set_public_cooldown(10, now=1000.0)
        self.assertEqual(bot._public_cooldown_until, 1100.0)

    def test_5xx_retry_unchanged(self):
        # 既有行为不变：5xx 退避重试一次，第二次成功则返回数据
        seq = [_FakeResp(503, text="unavailable"),
               _FakeResp(200, payload=[1, 2])]
        with mock.patch.object(bot.requests, "get", side_effect=seq), \
             mock.patch.object(bot.time, "sleep"):
            self.assertEqual(bot.public_get("/fapi/v1/klines"), [1, 2])
        self.assertFalse(bot._public_cooldown_active())


if __name__ == "__main__":
    unittest.main()
