"""启动设置如实汇报、配置有限性补漏与 TG 长消息截断的测试（2026-12-23）。

背景三处隐患：
1. init() 的持仓模式/保证金模式切换走 quiet 且不看结果：账户停在
   双向持仓（有持仓/挂单时切不了）时机器人照常报“初始化完成”，
   之后每笔下单被 -4061 拒掉。现区分无害码（-4059/-4046=已是目标
   状态）与真失败，真失败当场打印+日志+TG 告警。
2. 配置校验仍有 NaN/Inf 漏网：NaN 比较恒假，能绕过范围检查——
   POLL_INTERVAL=NaN 主循环睡死、冷却=Inf 永远不再交易、
   BTC_DUST_QTY=Inf 把真实持仓恒判无仓而重复开仓；写成字符串则
   比较时直接抛错。现全部数值配置先过类型与有限性关。
3. Telegram 单条上限 4096 字符：异常拼出的长告警超限被整条拒收，
   Markdown 与纯文本降级都一样。现发送前截断并注明。

不连网（接口全部 mock）、不需要真实密钥。
运行：python -m unittest discover -s tests -v
"""
import math
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot


class TestSendTgTruncation(unittest.TestCase):
    def _send(self, msg):
        resp = mock.Mock(status_code=200, text="")
        with mock.patch.object(bot, "DRY_RUN", False), \
             mock.patch.object(bot, "ENABLE_TG", True), \
             mock.patch.object(bot, "TG_BOT_TOKEN", "t"), \
             mock.patch.object(bot, "TG_CHAT_ID", "1"), \
             mock.patch.object(bot.requests, "post", return_value=resp) as post:
            bot.send_tg(msg)
        return post

    def test_long_message_truncated_within_limit(self):
        post = self._send("x" * 9000)
        text = post.call_args.kwargs["json"]["text"]
        self.assertLessEqual(len(text), 4096)
        self.assertIn("已截断", text)

    def test_short_message_unchanged(self):
        post = self._send("hello")
        self.assertEqual(post.call_args.kwargs["json"]["text"], "hello")

    def test_missing_chat_id_sends_nothing(self):
        resp = mock.Mock(status_code=200, text="")
        with mock.patch.object(bot, "ENABLE_TG", True), \
             mock.patch.object(bot, "TG_BOT_TOKEN", "t"), \
             mock.patch.object(bot, "TG_CHAT_ID", ""), \
             mock.patch.object(bot.requests, "post", return_value=resp) as post:
            bot.send_tg("hello")
        post.assert_not_called()


class TestValidateFiniteConfig(unittest.TestCase):
    def _problems(self, **patches):
        ctx = [mock.patch.object(bot, "BINANCE_API_KEY", "k"),
               mock.patch.object(bot, "BINANCE_SECRET_KEY", "s")]
        ctx += [mock.patch.object(bot, k, v) for k, v in patches.items()]
        for c in ctx:
            c.start()
        try:
            return bot.validate_config()
        finally:
            for c in ctx:
                c.stop()

    def test_poll_interval_nan_blocked(self):
        problems = self._problems(POLL_INTERVAL=math.nan)
        self.assertTrue(any("POLL_INTERVAL" in p for p in problems))

    def test_cooldown_inf_blocked(self):
        problems = self._problems(ETH_TRADE_COOLDOWN=math.inf)
        self.assertTrue(any("ETH_TRADE_COOLDOWN" in p for p in problems))

    def test_dust_qty_inf_blocked(self):
        problems = self._problems(BTC_DUST_QTY=math.inf)
        self.assertTrue(any("BTC_DUST_QTY" in p for p in problems))

    def test_leverage_mult_nan_blocked(self):
        problems = self._problems(BTC_LEVERAGE_MULT=math.nan)
        self.assertTrue(any("BTC_LEVERAGE_MULT" in p for p in problems))

    def test_trade_usdt_inf_blocked(self):
        problems = self._problems(ETH_TRADE_USDT=math.inf)
        self.assertTrue(any("ETH_TRADE_USDT" in p for p in problems))

    def test_period_nan_and_retry_inf_blocked(self):
        problems = self._problems(ETH_RSI_PERIOD=math.nan,
                                  DOGE_MAX_TP_RETRY=math.inf)
        self.assertTrue(any("ETH_RSI_PERIOD" in p for p in problems))
        self.assertTrue(any("DOGE_MAX_TP_RETRY" in p for p in problems))

    def test_string_config_reported_not_crash(self):
        problems = self._problems(POLL_INTERVAL="2")
        self.assertTrue(any("POLL_INTERVAL" in p and "数字" in p
                            for p in problems))

    def test_sane_defaults_still_pass(self):
        self.assertEqual(self._problems(), [])


class TestInitSetupReporting(unittest.TestCase):
    def _init(self, failures):
        """failures: {endpoint关键字: 错误文本}，命中的签名请求返回 None。"""
        def fake_signed(method, endpoint, params=None, quiet=False):
            for key, err in failures.items():
                if key in endpoint:
                    bot._last_api_error = err
                    return None
            bot._last_api_error = ""
            return {"code": 200}
        with mock.patch.object(bot, "DRY_RUN", False), \
             mock.patch.object(bot, "public_get", return_value={}), \
             mock.patch.object(bot, "sync_server_time", return_value=True), \
             mock.patch.object(bot, "signed_request", side_effect=fake_signed), \
             mock.patch.object(bot, "send_tg") as tg:
            bot.init()
        return tg

    def test_benign_codes_no_warning(self):
        # -4059 已是单向、-4046 已是全仓：无害，不告警
        tg = self._init({
            "positionSide": 'HTTP 400 {"code":-4059,"msg":"No need"}',
            "marginType": 'HTTP 400 {"code":-4046,"msg":"No need"}',
        })
        tg.assert_not_called()

    def test_position_mode_failure_alerts(self):
        tg = self._init({
            "positionSide": 'HTTP 400 {"code":-4068,"msg":"exists position"}',
        })
        tg.assert_called_once()
        self.assertIn("持仓模式", tg.call_args.args[0])
        self.assertIn("-4061", tg.call_args.args[0])

    def test_margin_failure_alerts(self):
        tg = self._init({
            "marginType": 'HTTP 400 {"code":-4048,"msg":"exists quantity"}',
        })
        tg.assert_called_once()
        self.assertIn("保证金模式", tg.call_args.args[0])

    def test_all_ok_no_warning(self):
        tg = self._init({})
        tg.assert_not_called()

    def test_setup_ok_helper(self):
        with mock.patch.object(bot, "_last_api_error",
                               'HTTP 400 {"code":-4059}'):
            self.assertTrue(bot._setup_ok(None, ("-4059",)))
            self.assertFalse(bot._setup_ok(None, ("-4046",)))
        self.assertTrue(bot._setup_ok({"code": 200}, ()))


if __name__ == "__main__":
    unittest.main()
