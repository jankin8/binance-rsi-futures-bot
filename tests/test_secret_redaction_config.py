"""凭据脱敏与整数型配置校验的测试（2026-12-24）。

背景两处隐患：
1. requests 的连接异常会把完整 URL 拼进异常信息：TG 的 URL 里嵌着
   bot token（/bot<token>/sendMessage），签名请求 URL 里带 signature。
   旧版把异常原样打进日志文件与终端，日志被分享排查问题时 token
   等于公开。现异常进日志/终端/TG/_last_api_error 前统一脱敏。
2. 整数型配置写成小数能通过范围校验带病运行：指标周期 14.5 在 RSI
   切片时抛 TypeError（每轮异常、永不交易），杠杆/K 线条数/
   recvWindow/重试次数带小数会被币安拒单或 range 抛错；K 线周期
   写成 0m/-15m 换算出 0/负毫秒同样能通过校验。现启动时一并查清。

不连网（接口全部 mock）、不需要真实密钥（均为假值）。
运行：python -m unittest discover -s tests -v
"""
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot

DUMMY_TG_TOKEN = "123456:AAE-dummy-token-value-1234567890"
DUMMY_API_KEY = "dummy-api-key-1234567890"
DUMMY_SECRET = "dummy-secret-key-1234567890"


class TestRedactSecrets(unittest.TestCase):
    def test_configured_secrets_replaced(self):
        text = f"key={DUMMY_API_KEY} secret={DUMMY_SECRET} tg={DUMMY_TG_TOKEN}"
        with mock.patch.object(bot, "TG_BOT_TOKEN", DUMMY_TG_TOKEN), \
             mock.patch.object(bot, "BINANCE_API_KEY", DUMMY_API_KEY), \
             mock.patch.object(bot, "BINANCE_SECRET_KEY", DUMMY_SECRET):
            out = bot._redact_secrets(text)
        for secret in (DUMMY_TG_TOKEN, DUMMY_API_KEY, DUMMY_SECRET):
            self.assertNotIn(secret, out)
        self.assertIn("***", out)

    def test_bot_url_and_signature_patterns_redacted_unconfigured(self):
        # 即使当前配置里没填，也兜底抹掉两种形态
        text = (f"url: /bot{DUMMY_TG_TOKEN}/sendMessage "
                f"params signature={'a' * 64}&timestamp=1")
        with mock.patch.object(bot, "TG_BOT_TOKEN", ""), \
             mock.patch.object(bot, "BINANCE_API_KEY", ""), \
             mock.patch.object(bot, "BINANCE_SECRET_KEY", ""):
            out = bot._redact_secrets(text)
        self.assertNotIn(DUMMY_TG_TOKEN, out)
        self.assertNotIn("a" * 64, out)
        self.assertIn("bot***", out)
        self.assertIn("signature=***", out)

    def test_short_placeholder_not_replaced(self):
        # 短占位值（如测试里的 "t"）不替换，防误伤正常文本
        with mock.patch.object(bot, "TG_BOT_TOKEN", "t"), \
             mock.patch.object(bot, "BINANCE_API_KEY", "k"), \
             mock.patch.object(bot, "BINANCE_SECRET_KEY", "s"):
            self.assertEqual(bot._redact_secrets("test text"), "test text")

    def test_send_tg_exception_does_not_leak_token(self):
        buf = io.StringIO()
        exc = Exception(f"Max retries exceeded with url: /bot{DUMMY_TG_TOKEN}/sendMessage")
        with mock.patch.object(bot, "DRY_RUN", False), \
             mock.patch.object(bot, "ENABLE_TG", True), \
             mock.patch.object(bot, "TG_BOT_TOKEN", DUMMY_TG_TOKEN), \
             mock.patch.object(bot, "TG_CHAT_ID", "1"), \
             mock.patch.object(bot.requests, "post", side_effect=exc):
            with self.assertLogs(bot.logger, level="ERROR") as logs, \
                 redirect_stdout(buf):
                bot.send_tg("hi")
        self.assertNotIn(DUMMY_TG_TOKEN, buf.getvalue())
        self.assertNotIn(DUMMY_TG_TOKEN, "\n".join(logs.output))

    def test_signed_request_exception_redacted_in_last_error(self):
        exc = Exception(f"url: /fapi/v2/balance?signature={'b' * 64} key={DUMMY_API_KEY}")
        with mock.patch.object(bot, "DRY_RUN", False), \
             mock.patch.object(bot, "BINANCE_API_KEY", DUMMY_API_KEY), \
             mock.patch.object(bot, "BINANCE_SECRET_KEY", DUMMY_SECRET), \
             mock.patch.object(bot.requests, "get", side_effect=exc), \
             mock.patch.object(bot.time, "sleep"):
            with redirect_stdout(io.StringIO()):
                res = bot.signed_request("GET", "/fapi/v2/balance", quiet=True)
        self.assertIsNone(res)
        self.assertNotIn(DUMMY_API_KEY, bot._last_api_error)
        self.assertNotIn("b" * 64, bot._last_api_error)


class TestIntegerConfigValidation(unittest.TestCase):
    def _problems(self, **overrides):
        patches = [mock.patch.object(bot, "DRY_RUN", True)]
        patches += [mock.patch.object(bot, k, v) for k, v in overrides.items()]
        for p in patches:
            p.start()
        try:
            return bot.validate_config()
        finally:
            for p in patches:
                p.stop()

    def test_defaults_pass(self):
        self.assertEqual(self._problems(), [])

    def test_float_leverage_flagged(self):
        problems = self._problems(BTC_LEVERAGE=10.5)
        self.assertTrue(any("BTC_LEVERAGE" in p and "整数" in p for p in problems))

    def test_float_indicator_period_flagged(self):
        # 14.5 旧版能通过校验，运行中 RSI 切片抛 TypeError
        problems = self._problems(ETH_RSI_PERIOD=14.5)
        self.assertTrue(any("ETH_RSI_PERIOD" in p and "整数" in p for p in problems))

    def test_float_kline_limit_recv_window_retry_flagged(self):
        problems = self._problems(RSI_KLINE_LIMIT=250.0, RECV_WINDOW=10000.5,
                                  DOGE_MAX_TP_RETRY=3.0)
        for name in ("RSI_KLINE_LIMIT", "RECV_WINDOW", "DOGE_MAX_TP_RETRY"):
            self.assertTrue(any(name in p and "整数" in p for p in problems), name)

    def test_zero_and_negative_interval_flagged(self):
        for iv in ("0m", "-15m"):
            problems = self._problems(BTC_INTERVAL=iv)
            self.assertTrue(any("BTC_INTERVAL" in p for p in problems), iv)

    def test_interval_ms_non_positive_is_none(self):
        self.assertIsNone(bot._interval_ms("0m"))
        self.assertIsNone(bot._interval_ms("-15m"))
        self.assertEqual(bot._interval_ms("15m"), 900_000)


if __name__ == "__main__":
    unittest.main()
