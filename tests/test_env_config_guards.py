"""环境变量防误读与接口异常值防御的测试（2026-12-25）。

背景几处隐患：
1. DRY_RUN 旧版只认 1/true/yes：写 DRY_RUN=on 的人本意开模拟模式，
   却会被当成实盘真金白银下单；ENABLE_TG=off 反而仍开启。现统一
   识别常见布尔写法，DRY_RUN 识别不了按模拟（安全侧）运行。
2. 密钥环境变量带首尾空白（复制粘贴常见）会被币安直接拒单。
3. RSI_KLINE_LIMIT 超过币安 klines 上限 1500 时请求恒被拒、永不交易。
4. exchangeInfo 精度为负/天文数字会让格式化抛错或生成垃圾数量串；
   服务器时间返回 0/秒级值会把时钟偏移算成天文数字，签名与 K 线
   新鲜度守卫全灭；乱序/重复 K 线算出的 RSI 毫无意义却能触发开仓。
5. 模拟限价/止损单价格为 0 会立刻以 0 价“成交”算出巨亏。

不连网（接口全部 mock）、不需要真实密钥（均为假值）。
运行：python -m unittest discover -s tests -v
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rsi_bot_v3 as bot

REPO = Path(__file__).resolve().parents[1]


def _import_with_env(env):
    """在子进程里带指定环境变量导入模块，返回打印的 DRY_RUN/ENABLE_TG/密钥。"""
    code = ("import rsi_bot_v3 as b; "
            "print(b.DRY_RUN, b.ENABLE_TG, repr(b.BINANCE_API_KEY))")
    full_env = {k: v for k, v in os.environ.items()
                if k not in ("DRY_RUN", "ENABLE_TG", "BINANCE_API_KEY",
                             "BINANCE_SECRET_KEY", "TG_BOT_TOKEN", "TG_CHAT_ID")}
    full_env.update(env)
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO,
                         env=full_env, capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip().splitlines()[-1]


class TestEnvBoolParsing(unittest.TestCase):
    def test_dry_run_on_means_simulation(self):
        # 旧版 DRY_RUN=on 会被当成实盘——这是本轮最危险的一处
        self.assertTrue(_import_with_env({"DRY_RUN": "on"}).startswith("True"))

    def test_dry_run_unrecognized_fails_safe_to_simulation(self):
        self.assertTrue(_import_with_env({"DRY_RUN": "banana"}).startswith("True"))

    def test_dry_run_explicit_off_is_live(self):
        self.assertTrue(_import_with_env({"DRY_RUN": "off"}).startswith("False"))

    def test_enable_tg_off_disables(self):
        self.assertIn("False", _import_with_env({"ENABLE_TG": "off"}).split()[1])

    def test_credential_whitespace_stripped(self):
        out = _import_with_env({"BINANCE_API_KEY": "  dummy-key-123\n"})
        self.assertIn("'dummy-key-123'", out)

    def test_env_bool_variants(self):
        for raw, expected in (("1", True), (" YES ", True), ("t", True),
                              ("0", False), ("No", False), ("f", False),
                              ("", None), ("maybe", None)):
            with mock.patch.dict(os.environ, {"X_FLAG": raw}):
                self.assertIs(bot._env_bool("X_FLAG"), expected, raw)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(bot._env_bool("X_FLAG"))


class TestConfigAndApiGuards(unittest.TestCase):
    def test_kline_limit_over_binance_cap_flagged(self):
        with mock.patch.object(bot, "DRY_RUN", True), \
             mock.patch.object(bot, "RSI_KLINE_LIMIT", 2000):
            problems = bot.validate_config()
        self.assertTrue(any("1500" in p for p in problems), problems)

    def test_valid_precision(self):
        self.assertEqual(bot._valid_precision(3), 3)
        self.assertEqual(bot._valid_precision("5"), 5)
        self.assertEqual(bot._valid_precision(0), 0)
        for bad in (-1, 99, 3.5, True, None, "x", [3]):
            self.assertIsNone(bot._valid_precision(bad), bad)

    def test_sync_server_time_rejects_absurd_value(self):
        resp = mock.Mock(status_code=200)
        resp.json.return_value = {"serverTime": 0}
        before = bot._server_time_offset_ms
        with mock.patch.object(bot.requests, "get", return_value=resp):
            self.assertFalse(bot.sync_server_time())
        self.assertEqual(bot._server_time_offset_ms, before)

    def test_sync_server_time_rejects_seconds_value(self):
        resp = mock.Mock(status_code=200)
        resp.json.return_value = {"serverTime": 1_767_000_000}  # 秒级误报
        with mock.patch.object(bot.requests, "get", return_value=resp):
            self.assertFalse(bot.sync_server_time())

    def _kline(self, open_ms, close="100"):
        return [open_ms, "100", "101", "99", close, "1"]

    def test_fetch_closes_rejects_shuffled_klines(self):
        now = bot._now_ms()
        step = 900_000
        data = [self._kline(now - step), self._kline(now - 2 * step),
                self._kline(now)]
        with mock.patch.object(bot, "public_get", return_value=data):
            self.assertIsNone(bot.fetch_closes("BTCUSDT", "15m"))

    def test_fetch_closes_rejects_duplicate_klines(self):
        now = bot._now_ms()
        step = 900_000
        data = [self._kline(now - step), self._kline(now - step),
                self._kline(now)]
        with mock.patch.object(bot, "public_get", return_value=data):
            self.assertIsNone(bot.fetch_closes("BTCUSDT", "15m"))

    def test_fetch_closes_accepts_ordered_klines(self):
        now = bot._now_ms()
        step = 900_000
        data = [self._kline(now - 2 * step), self._kline(now - step),
                self._kline(now)]
        with mock.patch.object(bot, "public_get", return_value=data):
            self.assertEqual(bot.fetch_closes("BTCUSDT", "15m"),
                             [100.0, 100.0, 100.0])

    def test_sim_limit_and_stop_reject_zero_price(self):
        bot._sim_reset(10_000.0)
        self.assertIsNone(bot._sim_place_limit("ETHUSDT", "SELL", "1", "0"))
        self.assertIsNone(bot._sim_place_limit("ETHUSDT", "SELL", "0", "100"))
        self.assertIsNone(bot._sim_place_stop("ETHUSDT", "SELL", "1", "0"))
        self.assertIsNotNone(bot._sim_place_limit("ETHUSDT", "SELL", "1", "100"))


if __name__ == "__main__":
    unittest.main()
